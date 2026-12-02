from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from models import SkillError
from vision_ocr import OcrItem, OcrResult

IPHONE_MIRRORING_BUNDLE_ID = "com.apple.ScreenContinuity"
OcrFn = Callable[[Path], OcrResult]


class CuaDriverProtocol(Protocol):
    def check_permissions(self) -> dict[str, Any]: ...

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...


class SubprocessCuaDriver:
    def __init__(self, binary: str = "cua-driver") -> None:
        self._binary = binary

    def _ensure_binary(self) -> str:
        resolved = shutil.which(self._binary)
        if not resolved:
            raise SkillError(
                "cua_unavailable",
                f"`{self._binary}` CLI not found on PATH.",
                hint="Install Cua Driver and ensure `cua-driver` is on PATH, then run `cua-driver permissions grant`.",
            )
        return resolved

    def check_permissions(self) -> dict[str, Any]:
        binary = self._ensure_binary()
        proc = subprocess.run(
            [binary, "permissions", "status", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise SkillError(
                "cua_unavailable",
                f"Failed to check Cua Driver permissions: {proc.stderr.strip() or proc.stdout.strip()}",
                hint="Start Cua Driver (`cua-driver permissions grant`) and verify `cua-driver status`.",
            )
        data: dict[str, Any] = json.loads(proc.stdout)
        return data

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        binary = self._ensure_binary()
        proc = subprocess.run(
            [binary, "call", tool, json.dumps(args, ensure_ascii=False)],
            capture_output=True,
            text=True,
            check=False,
        )
        raw_out = proc.stdout.strip()
        if proc.returncode != 0:
            detail = proc.stderr.strip() or raw_out
            if "background_unavailable" in detail:
                raise SkillError(
                    "background_unavailable",
                    f"Cua Driver refused background action `{tool}`: {detail}",
                    hint="Confirm with the user before retrying with foreground input.",
                )
            raise RuntimeError(f"cua-driver call {tool} failed: {detail}")
        if not raw_out:
            return {}
        try:
            parsed: dict[str, Any] = json.loads(raw_out)
            return parsed
        except json.JSONDecodeError:
            return {"raw": raw_out}


def _find_secondary_display_origin() -> tuple[float, float] | None:
    """Return a top-left desktop coordinate on an existing secondary physical display, if any.

    Moving a Stage-Manager-collapsed window onto an existing secondary display expands it
    without creating a virtual display (avoiding macOS display-topology flicker).
    """
    try:
        proc = subprocess.run(
            [
                "swift",
                "-e",
                (
                    "import AppKit; "
                    "guard NSScreen.screens.count > 1 else { exit(0) }; "
                    "let primaryH = NSScreen.screens[0].frame.height; "
                    "for s in NSScreen.screens.dropFirst() { "
                    "let f = s.frame; "
                    "let topY = primaryH - (f.origin.y + f.size.height); "
                    "print(Int(f.origin.x + 54), Int(topY + 120)); break }"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = proc.stdout.strip().split()
            if len(parts) == 2:
                return (float(parts[0]), float(parts[1]))
    except Exception:
        pass
    return None


@dataclass
class MirrorWindow:
    pid: int
    window_id: int
    width: int
    height: int


def _select_mirror_window(windows: list[dict[str, Any]], pid: int) -> MirrorWindow | None:
    candidates: list[dict[str, Any]] = []
    for win in windows:
        title = str(win.get("title", ""))
        if "欢迎使用" in title or "Welcome" in title:
            continue
        bounds = win.get("bounds") or {}
        w = int(round(float(bounds.get("width", 0))))
        h = int(round(float(bounds.get("height", 0))))
        if w <= 0 or h <= 0:
            continue
        candidates.append(win)

    if not candidates:
        return None

    # Prefer on-screen main mirroring windows with portrait aspect ratio
    candidates.sort(
        key=lambda win: (
            bool(win.get("is_on_screen")),
            str(win.get("title", "")) in ("iPhone镜像", "iPhone Mirroring"),
            float((win.get("bounds") or {}).get("height", 0))
            > float((win.get("bounds") or {}).get("width", 0)),
        ),
        reverse=True,
    )
    chosen = candidates[0]
    bounds = chosen.get("bounds") or {}
    return MirrorWindow(
        pid=int(chosen.get("pid", pid)),
        window_id=int(chosen["window_id"]),
        width=int(round(float(bounds.get("width", 388)))),
        height=int(round(float(bounds.get("height", 853)))),
    )


class MirrorSession:
    def __init__(
        self,
        *,
        driver: CuaDriverProtocol,
        ocr_fn: OcrFn,
        session_id: str,
        window: MirrorWindow,
        mark_clipboard_dirty: Callable[[], None],
        debug_trace: bool = False,
    ) -> None:
        self._driver = driver
        self._ocr_fn = ocr_fn
        self.session_id = session_id
        self.pid = window.pid
        self.window_id = window.window_id
        self.width = window.width
        self.height = window.height
        self._mark_clipboard_dirty = mark_clipboard_dirty
        self._debug_trace = debug_trace

    def _trace(self, message: str) -> None:
        if self._debug_trace:
            print(f"[ant-fortune-get] {message}", file=sys.stderr)

    def snapshot_ocr(self) -> OcrResult:
        fd, raw_path = tempfile.mkstemp(prefix="afg-ocr-", suffix=".png")
        os.close(fd)
        tmp_path = Path(raw_path)
        try:
            res: dict[str, Any] = {}
            last_err: Exception | None = None
            for attempt in range(3):
                try:
                    res = self._driver.call(
                        "get_window_state",
                        {
                            "pid": self.pid,
                            "window_id": self.window_id,
                            "include_accessibility_tree": False,
                            "screenshot_out_file": str(tmp_path),
                            "session": self.session_id,
                        },
                    )
                    if tmp_path.exists() and tmp_path.stat().st_size > 0:
                        last_err = None
                        break
                except RuntimeError as exc:
                    last_err = exc
                time.sleep(0.35 * (attempt + 1))
            if last_err is not None:
                raise last_err
            ocr = self._ocr_fn(tmp_path)
            shot_w = int(res.get("screenshot_width") or ocr.width)
            shot_h = int(res.get("screenshot_height") or ocr.height)
            self.width = shot_w
            self.height = shot_h
            if ocr.width > 0 and ocr.height > 0 and (ocr.width != shot_w or ocr.height != shot_h):
                sx = shot_w / ocr.width
                sy = shot_h / ocr.height
                scaled = [
                    OcrItem(
                        text=item.text,
                        confidence=item.confidence,
                        x=round(item.x * sx, 2),
                        y=round(item.y * sy, 2),
                        width=round(item.width * sx, 2),
                        height=round(item.height * sy, 2),
                        cx=round(item.cx * sx, 2),
                        cy=round(item.cy * sy, 2),
                    )
                    for item in ocr.items
                ]
                return OcrResult(width=shot_w, height=shot_h, items=scaled)
            return ocr
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def click(self, x: float, y: float) -> dict[str, Any]:
        return self._driver.call(
            "click",
            {
                "pid": self.pid,
                "window_id": self.window_id,
                "x": round(x, 1),
                "y": round(y, 1),
                "session": self.session_id,
            },
        )

    def invoke_menu(self, path: list[str]) -> dict[str, Any]:
        return self._driver.call(
            "invoke_menu",
            {
                "pid": self.pid,
                "window_id": self.window_id,
                "path": path,
                "session": self.session_id,
            },
        )

    def scroll(self, x: float, y: float, direction: str, amount: int = 10) -> dict[str, Any]:
        return self._driver.call(
            "scroll",
            {
                "pid": self.pid,
                "window_id": self.window_id,
                "x": round(x, 1),
                "y": round(y, 1),
                "direction": direction,
                "amount": amount,
                "session": self.session_id,
            },
        )

    def drag(self, from_x: float, from_y: float, to_x: float, to_y: float) -> dict[str, Any]:
        return self._driver.call(
            "drag",
            {
                "pid": self.pid,
                "window_id": self.window_id,
                "from_x": round(from_x, 1),
                "from_y": round(from_y, 1),
                "to_x": round(to_x, 1),
                "to_y": round(to_y, 1),
                "session": self.session_id,
            },
        )

    def press_key(self, key: str, *, fast: bool = False) -> dict[str, Any]:
        args: dict[str, Any] = {
            "pid": self.pid,
            "window_id": self.window_id,
            "key": key,
            "session": self.session_id,
        }
        if fast:
            args["post_action_wait"] = "none"
        return self._driver.call("press_key", args)

    def run_script(self, script: str, *, timeout_ms: int = 30000, max_calls: int = 200) -> dict[str, Any]:
        return self._driver.call(
            "run_script",
            {
                "script": script,
                "timeout_ms": timeout_ms,
                "max_calls": max_calls,
                "session": self.session_id,
            },
        )

    def read_clipboard(self) -> str:
        res = self._driver.call(
            "clipboard_read",
            {"include_text": True, "session": self.session_id},
        )
        return str(res.get("text", "") or "")

    def write_clipboard(self, text: str) -> None:
        self._mark_clipboard_dirty()
        self._driver.call(
            "clipboard_write",
            {"text": text, "session": self.session_id},
        )


class ImplicitSessionGuard:
    def __init__(
        self,
        *,
        driver: CuaDriverProtocol,
        ocr_fn: OcrFn,
        keep_session: bool = False,
        use_virtual_display: bool = False,
        debug_trace: bool = False,
        window_wait_s: float = 12.0,
    ) -> None:
        self._driver = driver
        self._ocr_fn = ocr_fn
        self._keep_session = keep_session
        self._use_virtual_display = use_virtual_display
        self._debug_trace = debug_trace
        self._window_wait_s = window_wait_s

        self._session_id = f"afg-{uuid.uuid4().hex[:8]}"
        self._display_id: int | None = None
        self._pid: int | None = None
        self._window_id: int | None = None
        self._saved_clipboard: str | None = None
        self._clipboard_dirty = False
        self._session_started = False

    def _trace(self, message: str) -> None:
        if self._debug_trace:
            print(f"[ant-fortune-get] {message}", file=sys.stderr)

    def _mark_clipboard_dirty(self) -> None:
        self._clipboard_dirty = True

    def _preflight(self) -> None:
        perms = self._driver.check_permissions()
        if not perms.get("accessibility") or not perms.get("screen_recording"):
            raise SkillError(
                "cua_unavailable",
                "Cua Driver lacks required macOS Accessibility or Screen Recording permissions.",
                hint="Run `cua-driver permissions grant` and enable both Accessibility and Screen Recording.",
            )

    def _backup_clipboard(self) -> None:
        try:
            res = self._driver.call(
                "clipboard_read",
                {"include_text": True, "session": self._session_id},
            )
            if isinstance(res.get("text"), str):
                self._saved_clipboard = res["text"]
        except Exception:
            self._saved_clipboard = None

    def _restore_clipboard(self) -> None:
        if not self._clipboard_dirty or self._saved_clipboard is None:
            return
        try:
            self._driver.call(
                "clipboard_write",
                {"text": self._saved_clipboard, "session": self._session_id},
            )
        except Exception:
            pass

    def __enter__(self) -> MirrorSession:
        self._preflight()
        self._driver.call("start_session", {"session": self._session_id})
        self._session_started = True

        try:
            try:
                self._driver.call(
                    "set_agent_cursor_enabled",
                    {"session": self._session_id, "enabled": False},
                )
            except Exception:
                pass
            self._backup_clipboard()

            display_bounds: dict[str, Any] | None = None
            if self._use_virtual_display:
                try:
                    display_bounds = self._driver.call(
                        "agent_display",
                        {
                            "action": "create",
                            "width": 1600,
                            "height": 1200,
                            "name": "AntFortuneVirtual",
                            "session": self._session_id,
                        },
                    )
                    if display_bounds.get("display_id") is not None:
                        self._display_id = int(display_bounds["display_id"])
                        self._trace(f"created virtual display id={self._display_id}")
                except Exception as exc:
                    self._trace(f"virtual display unavailable, continuing off-focus: {exc}")

            launch_res = self._driver.call(
                "launch_app",
                {"bundle_id": IPHONE_MIRRORING_BUNDLE_ID, "session": self._session_id},
            )
            pid = int(launch_res.get("pid", 0))
            if pid <= 0:
                raise SkillError(
                    "app_not_found",
                    "Failed to launch macOS iPhone Mirroring (com.apple.ScreenContinuity).",
                )
            self._pid = pid

            windows = list(launch_res.get("windows") or [])
            window = _select_mirror_window(windows, pid)
            deadline = time.monotonic() + self._window_wait_s
            while window is None and time.monotonic() < deadline:
                time.sleep(0.4)
                listed = self._driver.call(
                    "list_windows",
                    {"pid": pid, "session": self._session_id},
                )
                window = _select_mirror_window(list(listed.get("windows") or []), pid)

            if window is None:
                raise SkillError(
                    "app_not_found",
                    "iPhone Mirroring launched but no usable mirroring window appeared.",
                    hint="Verify iPhone Mirroring is paired with your iPhone and unlocked.",
                )
            self._window_id = window.window_id

            if display_bounds is not None and self._display_id is not None:
                target_x = float(display_bounds.get("x", -1280.0)) + 80.0
                target_y = float(display_bounds.get("y", 0.0)) + 50.0
                try:
                    self._driver.call(
                        "set_window_frame",
                        {
                            "pid": window.pid,
                            "window_id": window.window_id,
                            "x": target_x,
                            "y": target_y,
                            "width": max(window.width, 356),
                            "height": max(window.height, 784),
                            "session": self._session_id,
                        },
                    )
                    self._trace("moved iPhone Mirroring window onto virtual display")
                except Exception as exc:
                    self._trace(f"set_window_frame skipped: {exc}")
            elif window.width < 150 or window.height < 300:
                secondary_origin = _find_secondary_display_origin()
                if secondary_origin is not None:
                    sx, sy = secondary_origin
                    try:
                        self._driver.call(
                            "set_window_frame",
                            {
                                "pid": window.pid,
                                "window_id": window.window_id,
                                "x": sx,
                                "y": sy,
                                "width": 356,
                                "height": 784,
                                "session": self._session_id,
                            },
                        )
                        window.width = 356
                        window.height = 784
                        self._trace(f"expanded Stage-Manager-collapsed window onto secondary display ({sx:.0f}, {sy:.0f})")
                        time.sleep(0.5)
                    except Exception as exc:
                        self._trace(f"secondary display expansion skipped: {exc}")

            session = MirrorSession(
                driver=self._driver,
                ocr_fn=self._ocr_fn,
                session_id=self._session_id,
                window=window,
                mark_clipboard_dirty=self._mark_clipboard_dirty,
                debug_trace=self._debug_trace,
            )
            self._ensure_crisp_window_size(session)
            return session
        except Exception:
            self._teardown()
            raise

    def _ensure_crisp_window_size(self, session: MirrorSession) -> None:
        """Ensure iPhone Mirroring is at Larger size (~388x853) so 1x virtual-display OCR stays sharp."""
        if session.width >= 360:
            return
        for menu_path in (["显示", "实际大小"], ["View", "Actual Size"]):
            try:
                session.invoke_menu(menu_path)
                break
            except Exception:
                continue
        for menu_path in (["显示", "放大"], ["View", "Larger"]):
            try:
                session.invoke_menu(menu_path)
                self._trace("enlarged iPhone Mirroring window for sharp OCR")
                time.sleep(0.4)
                break
            except Exception:
                continue

    def _graceful_quit_mirroring(self) -> None:
        """Prefer graceful menu Quit so iOS releases the Continuity session cleanly instead of timing out."""
        if self._pid is None:
            return
        quit_invoked = False
        if self._window_id is not None:
            for path in (
                ["iPhone镜像", "退出iPhone镜像"],
                ["iPhone镜像", "退出“iPhone镜像”"],
                ["iPhone Mirroring", "Quit iPhone Mirroring"],
            ):
                try:
                    self._driver.call(
                        "invoke_menu",
                        {
                            "pid": self._pid,
                            "window_id": self._window_id,
                            "path": path,
                            "session": self._session_id,
                        },
                    )
                    quit_invoked = True
                    break
                except Exception:
                    continue
        if quit_invoked:
            # Allow a brief moment for graceful Continuity disconnect before fallback kill
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                try:
                    listed = self._driver.call(
                        "list_windows",
                        {"pid": self._pid, "session": self._session_id},
                    )
                    if not (listed.get("windows") or []):
                        return
                except Exception:
                    return
                time.sleep(0.25)
        try:
            self._driver.call(
                "kill_app",
                {"pid": self._pid, "session": self._session_id},
            )
        except Exception:
            pass

    def _teardown(self) -> None:
        self._restore_clipboard()
        if not self._keep_session and self._pid is not None:
            self._graceful_quit_mirroring()
        if self._display_id is not None:
            try:
                self._driver.call(
                    "agent_display",
                    {
                        "action": "remove",
                        "display_id": self._display_id,
                        "session": self._session_id,
                    },
                )
            except Exception:
                pass
        if self._session_started:
            try:
                self._driver.call("end_session", {"session": self._session_id})
            except Exception:
                pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._teardown()
