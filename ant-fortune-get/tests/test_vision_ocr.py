from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
OCR_WRAPPER = SCRIPTS_DIR / "vision_ocr.py"


def _render_chinese_fixture_png(out_path: Path) -> None:
    """Render a deterministic PNG with top and bottom Chinese labels using macOS AppKit."""
    swift_code = f"""
import AppKit
let width = 400
let height = 300
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: width,
    pixelsHigh: height,
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!
NSGraphicsContext.saveGraphicsState()
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = ctx
NSColor.white.setFill()
NSRect(x: 0, y: 0, width: width, height: height).fill()

let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 28, weight: .semibold),
    .foregroundColor: NSColor.black,
]
// Note: AppKit NSBitmapImageRep coordinates are bottom-left origin.
// Top label (near y=240 in bottom-left => y ~ 30..60 in top-left)
("蚂小财总资产" as NSString).draw(at: NSPoint(x: 40, y: 230), withAttributes: attrs)
// Bottom label (near y=40 in bottom-left => y ~ 225..260 in top-left)
("输入文字" as NSString).draw(at: NSPoint(x: 40, y: 40), withAttributes: attrs)

NSGraphicsContext.restoreGraphicsState()
let png = rep.representation(using: .png, properties: [:])!
try png.write(to: URL(fileURLWithPath: "{out_path}"))
"""
    subprocess.run(["swift", "-e", swift_code], check=True)


def test_vision_ocr_recognizes_chinese_and_uses_top_left_coordinates(tmp_path: Path) -> None:
    fixture = tmp_path / "fixture.png"
    _render_chinese_fixture_png(fixture)

    proc = subprocess.run(
        [sys.executable, str(OCR_WRAPPER), str(fixture)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"OCR failed: {proc.stderr}"

    payload = json.loads(proc.stdout)
    assert payload["width"] == 400
    assert payload["height"] == 300

    items = payload["items"]
    assert len(items) >= 2

    top_item = next((i for i in items if "蚂小财" in i["text"] or "总资产" in i["text"]), None)
    bottom_item = next((i for i in items if "输入" in i["text"]), None)
    assert top_item is not None, f"Top Chinese label missing in {items}"
    assert bottom_item is not None, f"Bottom Chinese label missing in {items}"

    # Verify top-left pixel coordinate system: top label has smaller y than bottom label
    assert top_item["y"] < 120, f"Expected top label near top of image, got {top_item}"
    assert bottom_item["y"] > 180, f"Expected bottom label near bottom of image, got {bottom_item}"
    assert top_item["cy"] < bottom_item["cy"]


def test_vision_ocr_errors_cleanly_on_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.png"
    proc = subprocess.run(
        [sys.executable, str(OCR_WRAPPER), str(missing)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
