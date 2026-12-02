#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class OcrItem:
    text: str
    confidence: float
    x: float
    y: float
    width: float
    height: float
    cx: float
    cy: float


@dataclass(frozen=True)
class OcrResult:
    width: int
    height: int
    items: list[OcrItem]

    def full_text(self) -> str:
        return "\n".join(item.text for item in self.items)

    def find_first(self, *substrings: str) -> OcrItem | None:
        for item in self.items:
            if any(sub in item.text for sub in substrings):
                return item
        return None

    def find_all(self, *substrings: str) -> list[OcrItem]:
        return [item for item in self.items if any(sub in item.text for sub in substrings)]


SCRIPTS_DIR = Path(__file__).resolve().parent
SWIFT_SRC = SCRIPTS_DIR / "vision_ocr.swift"
BIN_DIR = SCRIPTS_DIR / ".bin"
BINARY_PATH = BIN_DIR / "vision-ocr"


def ensure_binary() -> Path:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    if BINARY_PATH.exists() and BINARY_PATH.stat().st_mtime >= SWIFT_SRC.stat().st_mtime:
        return BINARY_PATH
    tmp_bin = BIN_DIR / "vision-ocr.tmp"
    proc = subprocess.run(
        ["swiftc", "-O", str(SWIFT_SRC), "-o", str(tmp_bin)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile vision_ocr.swift: {proc.stderr.strip()}")
    tmp_bin.replace(BINARY_PATH)
    return BINARY_PATH


def run_ocr(image_path: Path) -> OcrResult:
    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")
    binary = ensure_binary()
    proc = subprocess.run(
        [str(binary), str(image_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"vision-ocr failed: {proc.stderr.strip()}")
    raw: dict[str, Any] = json.loads(proc.stdout)
    items = [
        OcrItem(
            text=str(entry["text"]),
            confidence=float(entry["confidence"]),
            x=float(entry["x"]),
            y=float(entry["y"]),
            width=float(entry["width"]),
            height=float(entry["height"]),
            cx=float(entry["cx"]),
            cy=float(entry["cy"]),
        )
        for entry in raw.get("items", [])
    ]
    return OcrResult(width=int(raw["width"]), height=int(raw["height"]), items=items)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: vision_ocr.py <image_path>", file=sys.stderr)
        return 2
    image_path = Path(argv[1])
    try:
        binary = ensure_binary()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    proc = subprocess.run([str(binary), str(image_path)], check=False)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
