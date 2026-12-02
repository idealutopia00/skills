#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cua_client import (
    PERSISTENT_DISPLAY_NAME,
    PERSISTENT_DISPLAY_SESSION,
    SubprocessCuaDriver,
    _list_active_displays,
    reposition_virtual_display_to_corner,
)

STATE_DIR = Path.home() / "Library" / "Caches" / "ant-fortune-get"
STATE_FILE = STATE_DIR / "offscreen-display.json"
LOG_FILE = STATE_DIR / "offscreen-display.log"
DEFAULT_WIDTH = 1440
DEFAULT_HEIGHT = 1440
HEARTBEAT_INTERVAL_S = 45.0


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_state() -> dict[str, Any] | None:
    if not STATE_FILE.exists():
        return None
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_state(payload: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_FILE)


def _clear_state() -> None:
    try:
        STATE_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _find_daemon_display(
    driver: SubprocessCuaDriver,
    session: str | None = None,
    expected_display_id: int | None = None,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {"action": "list"}
    if session:
        payload["session"] = session
    res = driver.call("agent_display", payload)
    displays = list(res.get("displays") or [])
    if expected_display_id is not None:
        for disp in displays:
            if disp.get("display_id") is not None and int(disp["display_id"]) == expected_display_id:
                return dict(disp)
    for disp in displays:
        if str(disp.get("name", "")) == PERSISTENT_DISPLAY_NAME:
            return dict(disp)
    if expected_display_id is None and displays:
        return dict(displays[0])
    return None


def _live_bounds(display_id: int) -> tuple[float, float, float, float] | None:
    for rect in _list_active_displays():
        if rect.display_id == display_id:
            return rect.x, rect.y, rect.width, rect.height
    return None


def _ensure_display(driver: SubprocessCuaDriver, width: int, height: int) -> dict[str, Any]:
    driver.call("start_session", {"session": PERSISTENT_DISPLAY_SESSION})
    try:
        driver.call(
            "set_agent_cursor_enabled",
            {"session": PERSISTENT_DISPLAY_SESSION, "enabled": False},
        )
    except Exception:
        pass

    existing = _find_daemon_display(driver, PERSISTENT_DISPLAY_SESSION)
    if existing is not None and existing.get("display_id") is not None:
        did = int(existing["display_id"])
        bounds = _live_bounds(did)
        if bounds is not None:
            return {
                "display_id": did,
                "x": bounds[0],
                "y": bounds[1],
                "width": bounds[2],
                "height": bounds[3],
            }

    physical_before = _list_active_displays()

    disp = driver.call(
        "agent_display",
        {
            "action": "create",
            "width": width,
            "height": height,
            "name": PERSISTENT_DISPLAY_NAME,
            "session": PERSISTENT_DISPLAY_SESSION,
        },
    )
    did = int(disp["display_id"])
    ox = float(disp.get("x", 0.0))
    oy = float(disp.get("y", 0.0))
    dw = float(disp.get("width", width))
    dh = float(disp.get("height", height))

    if physical_before:
        moved = reposition_virtual_display_to_corner(physical_before, did, dw, dh)
        if moved is not None:
            ox, oy = moved

    return {"display_id": did, "x": ox, "y": oy, "width": dw, "height": dh}


def _cleanup_display(driver: SubprocessCuaDriver, display_id: int | None) -> None:
    target_ids: list[int] = []
    if display_id is not None:
        target_ids.append(display_id)
    try:
        existing = _find_daemon_display(driver, None, expected_display_id=display_id)
        if existing is not None and existing.get("display_id") is not None:
            eid = int(existing["display_id"])
            if eid not in target_ids:
                target_ids.append(eid)
    except Exception:
        pass

    for did in target_ids:
        try:
            driver.call(
                "agent_display",
                {
                    "action": "remove",
                    "display_id": did,
                    "session": PERSISTENT_DISPLAY_SESSION,
                },
            )
        except Exception:
            pass
    try:
        driver.call("end_session", {"session": PERSISTENT_DISPLAY_SESSION})
    except Exception:
        pass


def _run_daemon(width: int, height: int, interval_s: float) -> int:
    stop_requested = False

    def _handle_signal(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    driver = SubprocessCuaDriver()
    display_id: int | None = None

    try:
        info = _ensure_display(driver, width, height)
        display_id = int(info["display_id"])
        _write_state(
            {
                "pid": os.getpid(),
                "session": PERSISTENT_DISPLAY_SESSION,
                "name": PERSISTENT_DISPLAY_NAME,
                "display_id": display_id,
                "x": info["x"],
                "y": info["y"],
                "width": info["width"],
                "height": info["height"],
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
        )
        print(
            f"[offscreen-display] active pid={os.getpid()} display_id={display_id} "
            f"origin=({info['x']:.0f}, {info['y']:.0f}) size={info['width']:.0f}x{info['height']:.0f}",
            flush=True,
        )

        next_beat = time.monotonic() + interval_s
        while not stop_requested:
            time.sleep(0.5)
            if stop_requested:
                break
            if time.monotonic() >= next_beat:
                next_beat = time.monotonic() + interval_s
                try:
                    driver.call("get_session", {"session": PERSISTENT_DISPLAY_SESSION})
                    current = _find_daemon_display(
                        driver,
                        PERSISTENT_DISPLAY_SESSION,
                        expected_display_id=display_id,
                    )
                    if current is None:
                        print("[offscreen-display] virtual display vanished; recreating", flush=True)
                        info = _ensure_display(driver, width, height)
                        display_id = int(info["display_id"])
                        _write_state(
                            {
                                "pid": os.getpid(),
                                "session": PERSISTENT_DISPLAY_SESSION,
                                "name": PERSISTENT_DISPLAY_NAME,
                                "display_id": display_id,
                                "x": info["x"],
                                "y": info["y"],
                                "width": info["width"],
                                "height": info["height"],
                                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            }
                        )
                except Exception as exc:
                    print(f"[offscreen-display] heartbeat warning: {exc}", flush=True)
    finally:
        print(f"[offscreen-display] shutting down display_id={display_id}", flush=True)
        _cleanup_display(driver, display_id)
        _clear_state()
    return 0


def cmd_start(width: int, height: int, interval_s: float) -> int:
    state = _read_state()
    if state is not None and _pid_alive(int(state.get("pid", 0))):
        did = int(state.get("display_id", 0))
        bounds = _live_bounds(did)
        if bounds is not None:
            print(
                f"Persistent offscreen virtual display is already running: "
                f"pid={state['pid']} display_id={did} origin=({bounds[0]:.0f}, {bounds[1]:.0f}) "
                f"size={bounds[2]:.0f}x{bounds[3]:.0f}"
            )
            return 0

    _clear_state()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_handle = LOG_FILE.open("a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "_daemon",
                "--width",
                str(width),
                "--height",
                str(height),
                "--interval",
                str(interval_s),
            ],
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=log_handle,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        log_handle.close()

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        st = _read_state()
        if st is not None and int(st.get("pid", 0)) == proc.pid:
            print(
                f"Started persistent offscreen virtual display: "
                f"pid={st['pid']} display_id={st['display_id']} "
                f"origin=({st['x']:.0f}, {st['y']:.0f}) size={st['width']:.0f}x{st['height']:.0f} "
                f"(log: {LOG_FILE})"
            )
            return 0
        if proc.poll() is not None:
            print(f"Failed to start offscreen virtual display daemon (exit={proc.returncode}). Check {LOG_FILE}", file=sys.stderr)
            return 1
        time.sleep(0.2)

    print(f"Timed out waiting for offscreen virtual display daemon to initialize. Check {LOG_FILE}", file=sys.stderr)
    return 1


def cmd_status() -> int:
    state = _read_state()
    expected_id = int(state["display_id"]) if state and state.get("display_id") is not None else None
    driver = SubprocessCuaDriver()
    try:
        live_disp = _find_daemon_display(
            driver,
            None,
            expected_display_id=expected_id,
        )
    except Exception:
        live_disp = None

    pid = int(state.get("pid", 0)) if state else 0
    alive = _pid_alive(pid)
    if alive and live_disp is not None:
        did = int(live_disp["display_id"])
        bounds = _live_bounds(did)
        bx, by, bw, bh = bounds if bounds is not None else (
            float(live_disp.get("x", 0.0)),
            float(live_disp.get("y", 0.0)),
            float(live_disp.get("width", 0.0)),
            float(live_disp.get("height", 0.0)),
        )
        print(
            f"running: pid={pid} display_id={did} name={PERSISTENT_DISPLAY_NAME!r} "
            f"origin=({bx:.0f}, {by:.0f}) size={bw:.0f}x{bh:.0f}"
        )
        return 0

    if live_disp is not None:
        print(f"orphan_display: display_id={live_disp.get('display_id')} (daemon not running; run `stop` to clean up)")
        return 1

    print("stopped")
    return 1


def cmd_stop() -> int:
    state = _read_state()
    pid = int(state.get("pid", 0)) if state else 0
    display_id = int(state["display_id"]) if state and state.get("display_id") is not None else None

    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.2)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    driver = SubprocessCuaDriver()
    _cleanup_display(driver, display_id)
    _clear_state()
    print("Stopped persistent offscreen virtual display.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="offscreen-display",
        description="Manage a persistent Cua Driver offscreen virtual display for zero-flicker ant-fortune-get runs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="Start the persistent offscreen virtual display daemon.")
    p_start.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    p_start.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    p_start.add_argument("--interval", type=float, default=HEARTBEAT_INTERVAL_S)

    sub.add_parser("status", help="Show persistent offscreen virtual display status.")
    sub.add_parser("stop", help="Stop the daemon and remove the virtual display.")

    p_daemon = sub.add_parser("_daemon", help=argparse.SUPPRESS)
    p_daemon.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    p_daemon.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    p_daemon.add_argument("--interval", type=float, default=HEARTBEAT_INTERVAL_S)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.command == "start":
        return cmd_start(int(args.width), int(args.height), float(args.interval))
    if args.command == "status":
        return cmd_status()
    if args.command == "stop":
        return cmd_stop()
    if args.command == "_daemon":
        return _run_daemon(int(args.width), int(args.height), float(args.interval))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
