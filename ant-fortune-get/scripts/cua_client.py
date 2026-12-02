from __future__ import annotations

import ctypes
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
PERSISTENT_DISPLAY_NAME = "Ant Fortune Offscreen"
PERSISTENT_DISPLAY_SESSION = "ant-fortune-display"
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


@dataclass(frozen=True)
class DisplayRect:
    display_id: int
    x: float
    y: float
    width: float
    height: float
    is_main: bool = False


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _load_coregraphics() -> ctypes.CDLL | None:
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGGetActiveDisplayList.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        cg.CGGetActiveDisplayList.restype = ctypes.c_int32
        cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        cg.CGDisplayBounds.restype = _CGRect
        cg.CGDisplayIsMain.argtypes = [ctypes.c_uint32]
        cg.CGDisplayIsMain.restype = ctypes.c_uint32
        cg.CGBeginDisplayConfiguration.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        cg.CGBeginDisplayConfiguration.restype = ctypes.c_int32
        cg.CGConfigureDisplayOrigin.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
        ]
        cg.CGConfigureDisplayOrigin.restype = ctypes.c_int32
        cg.CGCompleteDisplayConfiguration.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        cg.CGCompleteDisplayConfiguration.restype = ctypes.c_int32
        cg.CGCancelDisplayConfiguration.argtypes = [ctypes.c_void_p]
        cg.CGCancelDisplayConfiguration.restype = ctypes.c_int32
        return cg
    except Exception:
        return None


def _list_active_displays() -> list[DisplayRect]:
    cg = _load_coregraphics()
    if cg is None:
        return []
    count = ctypes.c_uint32(0)
    if cg.CGGetActiveDisplayList(0, None, ctypes.byref(count)) != 0 or count.value == 0:
        return []
    ids = (ctypes.c_uint32 * count.value)()
    if cg.CGGetActiveDisplayList(count.value, ids, ctypes.byref(count)) != 0:
        return []
    result: list[DisplayRect] = []
    for raw_id in ids[: count.value]:
        did = int(raw_id)
        bounds = cg.CGDisplayBounds(did)
        result.append(
            DisplayRect(
                display_id=did,
                x=float(bounds.origin.x),
                y=float(bounds.origin.y),
                width=float(bounds.size.width),
                height=float(bounds.size.height),
                is_main=bool(cg.CGDisplayIsMain(did)),
            )
        )
    return result


def _rects_overlap(
    ax: float,
    ay: float,
    aw: float,
    ah: float,
    bx: float,
    by: float,
    bw: float,
    bh: float,
) -> bool:
    return ax < (bx + bw) and (ax + aw) > bx and ay < (by + bh) and (ay + ah) > by


def compute_virtual_display_corner(
    physical_displays: list[DisplayRect],
    virt_width: float,
    virt_height: float,
    corner_touch_px: int = 16,
) -> tuple[int, int]:
    """Pick an unobtrusive outer corner for a temporary virtual display with zero overlap.

    Prefers the bottom-right corner of the main display (touching only `corner_touch_px`
    so normal mouse travel between left/top/main physical monitors is completely unaffected),
    and falls back to the outer bottom-right corner of the rightmost physical display.
    """
    if not physical_displays:
        return 1920, 0

    main = next((d for d in physical_displays if d.is_main), physical_displays[0])
    rightmost = max(physical_displays, key=lambda d: d.x + d.width)
    candidates = [
        (int(round(main.x + main.width)), int(round(main.y + main.height - corner_touch_px))),
        (int(round(rightmost.x + rightmost.width)), int(round(rightmost.y + rightmost.height - corner_touch_px))),
        (int(round(rightmost.x + rightmost.width)), int(round(rightmost.y))),
    ]
    for cx, cy in candidates:
        if not any(
            _rects_overlap(cx, cy, virt_width, virt_height, d.x, d.y, d.width, d.height)
            for d in physical_displays
        ):
            return cx, cy
    return int(round(rightmost.x + rightmost.width)), int(round(rightmost.y))


def reposition_virtual_display_to_corner(
    physical_before: list[DisplayRect],
    virtual_display_id: int,
    virt_width: float,
    virt_height: float,
) -> tuple[float, float] | None:
    """Move a newly created virtual display to an unobtrusive outer corner while restoring physical displays."""
    if not physical_before:
        return None
    cg = _load_coregraphics()
    if cg is None:
        return None
    after = _list_active_displays()
    before_ids = {d.display_id for d in physical_before}
    target_id = virtual_display_id
    if not any(d.display_id == target_id for d in after):
        new_ids = [d.display_id for d in after if d.display_id not in before_ids]
        if len(new_ids) != 1:
            return None
        target_id = new_ids[0]

    tx, ty = compute_virtual_display_corner(physical_before, virt_width, virt_height)
    config = ctypes.c_void_p()
    if cg.CGBeginDisplayConfiguration(ctypes.byref(config)) != 0:
        return None
    try:
        for phys in physical_before:
            cg.CGConfigureDisplayOrigin(
                config,
                phys.display_id,
                int(round(phys.x)),
                int(round(phys.y)),
            )
        cg.CGConfigureDisplayOrigin(config, target_id, tx, ty)
        # kCGConfigureForSession = 1 (never modifies user's permanent display preferences)
        if cg.CGCompleteDisplayConfiguration(config, 1) != 0:
            cg.CGCancelDisplayConfiguration(config)
            return None
    except Exception:
        cg.CGCancelDisplayConfiguration(config)
        return None

    updated = cg.CGDisplayBounds(target_id)
    return float(updated.origin.x), float(updated.origin.y)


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

    def scroll(
        self,
        x: float,
        y: float,
        direction: str = "down",
        amount: int = 10,
    ) -> dict[str, Any]:
        return self._window_call(
            "scroll",
            {
                "x": round(x, 1),
                "y": round(y, 1),
                "direction": direction,
                "amount": amount,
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
        use_virtual_display: bool = True,
        reposition_virtual_display: bool = True,
        keep_session: bool = False,
        debug_trace: bool = False,
        window_wait_s: float = 12.0,
    ) -> None:
        self._driver = driver
        self._ocr_fn = ocr_fn
        self._use_virtual_display = use_virtual_display
        self._reposition_virtual_display = reposition_virtual_display
        self._keep_session = keep_session
        self._debug_trace = debug_trace
        self._window_wait_s = window_wait_s

        self._session_id = f"afg-{uuid.uuid4().hex[:8]}"
        self._display_id: int | None = None
        self._owns_display = False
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

    def _find_reusable_virtual_display(self) -> tuple[int, float, float] | None:
        try:
            listed = self._driver.call(
                "agent_display",
                {"action": "list", "session": self._session_id},
            )
        except Exception:
            return None
        displays = list(listed.get("displays") or [])
        if not displays:
            return None

        match: dict[str, Any] | None = None
        for disp in displays:
            if str(disp.get("name", "")) == PERSISTENT_DISPLAY_NAME and disp.get("display_id") is not None:
                match = disp
                break
        if match is None:
            for disp in displays:
                if (
                    disp.get("display_id") is not None
                    and float(disp.get("width", 0.0)) >= 800.0
                    and float(disp.get("height", 0.0)) >= 900.0
                ):
                    match = disp
                    break
        if match is None:
            return None

        did = int(match["display_id"])
        origin_x = float(match.get("x", 0.0))
        origin_y = float(match.get("y", 0.0))
        if self._reposition_virtual_display:
            for rect in _list_active_displays():
                if rect.display_id == did:
                    origin_x, origin_y = rect.x, rect.y
                    break
        return did, origin_x, origin_y

    def _create_virtual_display(self) -> tuple[float, float]:
        physical_before = _list_active_displays() if self._reposition_virtual_display else []
        virt_w, virt_h = 1440, 1440
        try:
            disp = self._driver.call(
                "agent_display",
                {
                    "action": "create",
                    "width": virt_w,
                    "height": virt_h,
                    "name": PERSISTENT_DISPLAY_NAME,
                    "session": self._session_id,
                },
            )
        except Exception as exc:
            raise SkillError(
                "cua_unavailable",
                f"Failed to create offscreen virtual display via Cua Driver: {exc}",
                hint="Ensure Cua Driver supports `agent_display`, or pass `--no-virtual-display` to explicitly allow using a physical monitor.",
            ) from exc

        display_id = disp.get("display_id")
        if display_id is None:
            raise SkillError(
                "cua_unavailable",
                f"Cua Driver `agent_display` did not return a display_id: {disp}",
                hint="Pass `--no-virtual-display` if you explicitly allow using a physical monitor.",
            )
        self._display_id = int(display_id)
        self._owns_display = True
        origin_x = float(disp.get("x", 0.0))
        origin_y = float(disp.get("y", 0.0))

        if self._reposition_virtual_display and physical_before:
            repositioned = reposition_virtual_display_to_corner(
                physical_before,
                self._display_id,
                float(disp.get("width", virt_w)),
                float(disp.get("height", virt_h)),
            )
            if repositioned is not None:
                origin_x, origin_y = repositioned
                self._trace(
                    f"repositioned virtual display id={self._display_id} to outer corner ({origin_x:.0f}, {origin_y:.0f})"
                )

        vx = origin_x + 120.0
        vy = origin_y + 60.0
        self._trace(
            f"created temporary virtual display id={self._display_id} "
            f"origin=({origin_x:.0f}, {origin_y:.0f}) target=({vx:.0f}, {vy:.0f})"
        )
        return vx, vy

    def _move_window_to_coords(self, window: WindowGeometry, target_x: float, target_y: float) -> bool:
        self._driver.call(
            "set_window_frame",
            {
                "pid": window.pid,
                "window_id": window.window_id,
                "x": target_x,
                "y": target_y,
                "width": 388,
                "height": 853,
                "session": self._session_id,
            },
        )
        time.sleep(0.4)
        listed = self._driver.call(
            "list_windows",
            {"pid": window.pid, "session": self._session_id},
        )
        updated = _select_mirror_window(list(listed.get("windows") or []), window.pid)
        if updated is not None and updated.width >= 200 and updated.height >= 400:
            window.width = updated.width
            window.height = updated.height
            return True
        return False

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

            virtual_origin: tuple[float, float] | None = None
            if self._use_virtual_display:
                reusable = self._find_reusable_virtual_display()
                if reusable is not None:
                    did, ox, oy = reusable
                    self._display_id = did
                    self._owns_display = False
                    virtual_origin = (ox + 120.0, oy + 60.0)
                    self._trace(
                        f"reusing persistent virtual display id={did} "
                        f"origin=({ox:.0f}, {oy:.0f}) target=({virtual_origin[0]:.0f}, {virtual_origin[1]:.0f})"
                    )
                else:
                    virtual_origin = self._create_virtual_display()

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

            if virtual_origin is not None:
                vx, vy = virtual_origin
                try:
                    moved = self._move_window_to_coords(window, vx, vy)
                    if not moved:
                        raise RuntimeError("window stayed collapsed after moving to virtual display")
                    self._trace(
                        f"isolated iPhone Mirroring window on virtual display ({vx:.0f}, {vy:.0f}) -> {window.width}x{window.height}"
                    )
                except Exception as exc:
                    raise SkillError(
                        "ui_navigation_failed",
                        f"Failed to isolate iPhone Mirroring onto virtual display: {exc}",
                        hint="Retry, or pass `--no-virtual-display` if you explicitly allow displaying iPhone Mirroring on a physical monitor.",
                    ) from exc
            elif window.width < 150 or window.height < 300:
                for sx, sy in _find_secondary_display_origins():
                    try:
                        if self._move_window_to_coords(window, sx, sy):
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
        """Ensure iPhone Mirroring is large enough for sharp local OCR (especially 1:1 virtual displays)."""
        min_width = 420 if self._display_id is not None else 360
        if session.width >= min_width:
            return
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
        if self._owns_display and not self._keep_session and self._display_id is not None:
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
            self._display_id = None
            self._owns_display = False
        if self._session_started:
            try:
                self._driver.call("end_session", {"session": self._session_id})
            except Exception:
                pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._teardown()
