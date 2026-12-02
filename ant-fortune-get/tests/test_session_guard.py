from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from models import SkillError
from vision_ocr import OcrItem, OcrResult


class FakeCuaDriver:
    def __init__(
        self,
        *,
        accessibility: bool = True,
        screen_recording: bool = True,
        initial_clipboard: str = "user-secret-note",
        virtual_display_ok: bool = True,
    ) -> None:
        self.accessibility = accessibility
        self.screen_recording = screen_recording
        self.clipboard_text = initial_clipboard
        self.virtual_display_ok = virtual_display_ok
        self.quit_gracefully = False
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def check_permissions(self) -> dict[str, Any]:
        return {
            "accessibility": self.accessibility,
            "screen_recording": self.screen_recording,
        }

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, dict(args)))
        if tool == "start_session":
            return {"active": True, "session": args.get("session", "")}
        if tool == "agent_display":
            if args["action"] == "create":
                if not self.virtual_display_ok:
                    raise RuntimeError("virtual display unsupported")
                return {"display_id": 9, "x": -1280.0, "y": 0.0, "width": 1280.0, "height": 1000.0}
            return {"display_id": args.get("display_id")}
        if tool == "launch_app":
            return {
                "pid": 4242,
                "bundle_id": args["bundle_id"],
                "self_activation_suppressed": True,
                "windows": [
                    {
                        "window_id": 7001,
                        "pid": 4242,
                        "title": "iPhone镜像",
                        "is_on_screen": True,
                        "bounds": {"x": 200.0, "y": 80.0, "width": 388.0, "height": 853.0},
                    }
                ],
            }
        if tool == "list_windows":
            if self.quit_gracefully:
                return {"windows": []}
            return {
                "windows": [
                    {
                        "window_id": 7001,
                        "pid": 4242,
                        "title": "iPhone镜像",
                        "is_on_screen": True,
                        "bounds": {"x": -1200.0, "y": 50.0, "width": 388.0, "height": 853.0},
                    }
                ]
            }
        if tool == "invoke_menu":
            path = args.get("path") or []
            if any("退出" in str(seg) or "Quit" in str(seg) for seg in path):
                self.quit_gracefully = True
            return {"ok": True}
        if tool == "set_window_frame":
            return {"effect": "confirmed"}
        if tool == "clipboard_read":
            return {"supported": True, "text": self.clipboard_text, "types": ["public.utf8-plain-text"]}
        if tool == "clipboard_write":
            self.clipboard_text = str(args.get("text", ""))
            return {"supported": True}
        if tool == "get_window_state":
            out_file = args.get("screenshot_out_file")
            if isinstance(out_file, str):
                Path(out_file).write_bytes(b"\x89PNG\r\n\x1a\nfake")
            return {
                "pid": 4242,
                "window_id": 7001,
                "screenshot_file_path": out_file,
                "screenshot_width": 388,
                "screenshot_height": 853,
            }
        if tool in {
            "kill_app",
            "end_session",
            "click",
            "press_key",
            "invoke_menu",
            "scroll",
            "run_script",
            "set_agent_cursor_enabled",
        }:
            return {"ok": True}
        raise AssertionError(f"Unexpected tool call: {tool}({args})")


def test_preflight_fails_with_cua_unavailable_when_permissions_missing() -> None:
    from cua_client import ImplicitSessionGuard

    driver = FakeCuaDriver(accessibility=False, screen_recording=True)
    guard = ImplicitSessionGuard(driver=driver, ocr_fn=lambda p: OcrResult(388, 853, []))

    with pytest.raises(SkillError) as exc_info:
        with guard:
            pass
    assert exc_info.value.code == "cua_unavailable"


def test_session_guard_isolates_window_restores_clipboard_and_tears_down_on_error() -> None:
    from cua_client import ImplicitSessionGuard

    driver = FakeCuaDriver(initial_clipboard="important-work-clipboard")
    captured_paths: list[Path] = []

    def fake_ocr(path: Path) -> OcrResult:
        captured_paths.append(path)
        assert path.exists()
        return OcrResult(
            width=388,
            height=853,
            items=[OcrItem("蚂小财", 1.0, 70, 105, 50, 18, 95, 114)],
        )

    guard = ImplicitSessionGuard(driver=driver, ocr_fn=fake_ocr, keep_session=False)

    with pytest.raises(RuntimeError, match="mid-run boom"):
        with guard as session:
            assert session.pid == 4242
            assert session.window_id == 7001
            ocr = session.snapshot_ocr()
            assert ocr.find_first("蚂小财") is not None
            # Mutate clipboard internally as part of copy flow
            session.write_clipboard("temporary-sentinel")
            assert driver.clipboard_text == "temporary-sentinel"
            raise RuntimeError("mid-run boom")

    # Clipboard must be restored even after mid-run crash
    assert driver.clipboard_text == "important-work-clipboard"
    # Temporary screenshot must be deleted immediately
    assert len(captured_paths) == 1
    assert not captured_paths[0].exists()

    called_tools = [name for name, _ in driver.calls]
    # Default mode must NOT create virtual displays (prevents macOS display flicker)
    assert "agent_display" not in called_tools
    assert any(
        name == "set_agent_cursor_enabled" and args.get("enabled") is False
        for name, args in driver.calls
    )
    assert any(
        name == "invoke_menu" and any("退出" in str(seg) for seg in (args.get("path") or []))
        for name, args in driver.calls
    )
    assert "kill_app" not in called_tools
    assert "end_session" in called_tools


def test_select_mirror_window_accepts_compact_initial_window() -> None:
    from cua_client import _select_mirror_window

    win = _select_mirror_window(
        [
            {"window_id": 100, "pid": 1, "title": "欢迎使用iPhone镜像", "is_on_screen": False, "bounds": {"width": 640, "height": 662}},
            {"window_id": 101, "pid": 1, "title": "iPhone镜像", "is_on_screen": True, "bounds": {"width": 40, "height": 130}},
        ],
        pid=1,
    )
    assert win is not None
    assert win.window_id == 101


def test_session_guard_optional_virtual_display_is_removed_on_teardown() -> None:
    from cua_client import ImplicitSessionGuard

    driver = FakeCuaDriver()
    guard = ImplicitSessionGuard(
        driver=driver,
        ocr_fn=lambda p: OcrResult(388, 853, []),
        use_virtual_display=True,
    )
    with guard:
        pass

    assert any(
        name == "agent_display" and args.get("action") == "remove" and args.get("display_id") == 9
        for name, args in driver.calls
    )


def test_session_guard_keep_session_preserves_mirroring_process() -> None:
    from cua_client import ImplicitSessionGuard

    driver = FakeCuaDriver()
    guard = ImplicitSessionGuard(
        driver=driver,
        ocr_fn=lambda p: OcrResult(388, 853, []),
        keep_session=True,
    )
    with guard:
        pass

    called_tools = [name for name, _ in driver.calls]
    assert "kill_app" not in called_tools
    assert "end_session" in called_tools


def test_snapshot_ocr_deletes_temp_screenshot_even_when_ocr_raises() -> None:
    from cua_client import ImplicitSessionGuard

    driver = FakeCuaDriver()
    seen: list[Path] = []

    def failing_ocr(path: Path) -> OcrResult:
        seen.append(path)
        raise RuntimeError("ocr decode error")

    guard = ImplicitSessionGuard(driver=driver, ocr_fn=failing_ocr)
    with guard as session:
        with pytest.raises(RuntimeError, match="ocr decode error"):
            session.snapshot_ocr()

    assert len(seen) == 1
    assert not seen[0].exists()
