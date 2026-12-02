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


def _find_secondary_display_origins() -> list[tuple[float, float]]:
    """Return candidate top-left desktop coordinates on all existing secondary physical displays.

    Trying each existing secondary display avoids creating a virtual display (no macOS display
    flicker) and bypasses displays where Stage Manager immediately collapses background windows.
    """
    origins: list[tuple[float, float]] = []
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
                    "print(Int(f.origin.x + min(300, max(120, f.size.width * 0.25))), Int(topY + 120)) }"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.strip().splitlines():
                parts = line.split()
                if len(parts) == 2:
                    origins.append((float(parts[0]), float(parts[1])))
    except Exception:
        pass
    return origins


@dataclass
class WindowGeometry:
    pid: int
    window_id: int
    width: int
    height: int


def _select_mirror_window(windows: list[dict[str, Any]], pid: int) -> WindowGeometry | None:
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
    return WindowGeometry(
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
        window: WindowGeometry,
        mark_clipboard_dirty: Callable[[], None],
    ) -> None:
        self._driver = driver
        self._ocr_fn = ocr_fn
        self.session_id = session_id
        self.pid = window.pid
        self.window_id = window.window_id
        self.width = window.width
        self.height = window.height
        self._mark_clipboard_dirty = mark_clipboard_dirty

    def _window_call(self, tool: str, extra: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "pid": self.pid,
            "window_id": self.window_id,
            "session": self.session_id,
        }
        payload.update(extra)
        return self._driver.call(tool, payload)

    def snapshot_ocr(self) -> OcrResult:
        fd, raw_path = tempfile.mkstemp(prefix="afg-ocr-", suffix=".png")
        os.close(fd)
        tmp_path = Path(raw_path)
        try:
            res: dict[str, Any] = {}
            last_err: Exception | None = None
            for attempt in range(3):
                try:
                    res = self._window_call(
                        "get_window_state",
                        {
                            "include_accessibility_tree": False,
                            "screenshot_out_file": str(tmp_path),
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
        return self._window_call("click", {"x": round(x, 1), "y": round(y, 1)})

    def invoke_menu(self, path: list[str]) -> dict[str, Any]:
        return self._window_call("invoke_menu", {"path": path})

    def drag(self, from_x: float, from_y: float, to_x: float, to_y: float) -> dict[str, Any]:
        return self._window_call(
            "drag",
            {
                "from_x": round(from_x, 1),
                "from_y": round(from_y, 1),
                "to_x": round(to_x, 1),
                "to_y": round(to_y, 1),
            },
        )

    def press_key(self, key: str) -> dict[str, Any]:
        return self._window_call("press_key", {"key": key})

    def type_ascii_keys(
        self,
        ascii_text: str,
        *,
        click_before: tuple[float, float] | None = None,
        click_after: tuple[float, float] | None = None,
        clear_backspaces: int = 0,
        press_return: bool = False,
    ) -> dict[str, Any]:
        """Type ASCII keys in a single background Cua Driver run_script call."""
        keys = ["backspace"] * clear_backspaces + [
            "space" if ch == " " else ch for ch in ascii_text if ch == " " or ch.isalnum()
        ]
        sid_json = json.dumps(self.session_id)
        lines: list[str] = []
        if click_before is not None:
            bx, by = round(click_before[0], 1), round(click_before[1], 1)
            lines.append(
                f"await cua.call('click', {{pid: {self.pid}, window_id: {self.window_id}, x: {bx}, y: {by}, session: {sid_json}}});"
            )
            lines.append("await cua.sleep(500);")
        lines.append(f"const keys = {json.dumps(keys)};")
        lines.append(
            f"for (const k of keys) {{ "
            f"await cua.call('press_key', {{pid: {self.pid}, window_id: {self.window_id}, key: k, post_action_wait: 'none', session: {sid_json}}}); }}"
        )
        if click_after is not None:
            ax, ay = round(click_after[0], 1), round(click_after[1], 1)
            lines.append("await cua.sleep(350);")
            lines.append(
                f"await cua.call('click', {{pid: {self.pid}, window_id: {self.window_id}, x: {ax}, y: {ay}, session: {sid_json}}});"
            )
        if press_return:
            lines.append("await cua.sleep(250);")
            lines.append(
                f"await cua.call('press_key', {{pid: {self.pid}, window_id: {self.window_id}, key: 'return', session: {sid_json}}});"
            )
        lines.append("return 'ok';")
        return self._driver.call(
            "run_script",
            {
                "script": " ".join(lines),
                "timeout_ms": 60000,
                "max_calls": max(100, len(keys) + 20),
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
        debug_trace: bool = False,
        window_wait_s: float = 12.0,
    ) -> None:
        self._driver = driver
        self._ocr_fn = ocr_fn
        self._keep_session = keep_session
        self._debug_trace = debug_trace
        self._window_wait_s = window_wait_s

        self._session_id = f"afg-{uuid.uuid4().hex[:8]}"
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

            if window.width < 150 or window.height < 300:
                for sx, sy in _find_secondary_display_origins():
                    try:
                        self._driver.call(
                            "set_window_frame",
                            {
                                "pid": window.pid,
                                "window_id": window.window_id,
                                "x": sx,
                                "y": sy,
                                "width": 388,
                                "height": 853,
                                "session": self._session_id,
                            },
                        )
                        time.sleep(0.5)
                        listed = self._driver.call(
                            "list_windows",
                            {"pid": window.pid, "session": self._session_id},
                        )
                        updated = _select_mirror_window(list(listed.get("windows") or []), window.pid)
                        if updated is not None and updated.width >= 200 and updated.height >= 400:
                            window.width = updated.width
                            window.height = updated.height
                            self._trace(
                                f"expanded Stage-Manager-collapsed window onto secondary display ({sx:.0f}, {sy:.0f}) -> {window.width}x{window.height}"
                            )
                            break
                        self._trace(
                            f"display ({sx:.0f}, {sy:.0f}) re-collapsed window; trying next display"
                        )
                    except Exception as exc:
                        self._trace(f"secondary display ({sx:.0f}, {sy:.0f}) skipped: {exc}")

            session = MirrorSession(
                driver=self._driver,
                ocr_fn=self._ocr_fn,
                session_id=self._session_id,
                window=window,
                mark_clipboard_dirty=self._mark_clipboard_dirty,
            )
            self._ensure_crisp_window_size(session)
            return session
        except Exception:
            self._teardown()
            raise

    def _ensure_crisp_window_size(self, session: MirrorSession) -> None:
        """Ensure iPhone Mirroring is at Larger size so local OCR stays sharp."""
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
        """Prefer graceful menu Quit so iOS releases the Continuity session cleanly."""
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
        if self._session_started:
            try:
                self._driver.call("end_session", {"session": self._session_id})
            except Exception:
                pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._teardown()
