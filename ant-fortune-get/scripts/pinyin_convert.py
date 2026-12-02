from __future__ import annotations

import ctypes
import re
import unicodedata

_CF = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_CF.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
_CF.CFStringCreateWithCString.restype = ctypes.c_void_p
_CF.CFStringCreateMutableCopy.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
_CF.CFStringCreateMutableCopy.restype = ctypes.c_void_p
_CF.CFStringTransform.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_bool,
]
_CF.CFStringTransform.restype = ctypes.c_bool
_CF.CFStringGetCString.argtypes = [
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_long,
    ctypes.c_uint32,
]
_CF.CFStringGetCString.restype = ctypes.c_bool
_CF.CFStringGetLength.argtypes = [ctypes.c_void_p]
_CF.CFStringGetLength.restype = ctypes.c_long
_CF.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
_CF.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
_CF.CFRelease.argtypes = [ctypes.c_void_p]
_CF.CFRelease.restype = None

_K_CF_STRING_ENCODING_UTF8 = 0x08000100
_TRANSFORM_TO_LATIN = ctypes.c_void_p.in_dll(_CF, "kCFStringTransformToLatin")
_TRANSFORM_STRIP_DIACRITICS = ctypes.c_void_p.in_dll(_CF, "kCFStringTransformStripDiacritics")


def _cf_transform(text: str) -> str:
    cf_src = _CF.CFStringCreateWithCString(None, text.encode("utf-8"), _K_CF_STRING_ENCODING_UTF8)
    if not cf_src:
        return text
    cf_mut = _CF.CFStringCreateMutableCopy(None, 0, cf_src)
    _CF.CFRelease(cf_src)
    if not cf_mut:
        return text
    try:
        _CF.CFStringTransform(cf_mut, None, _TRANSFORM_TO_LATIN, False)
        _CF.CFStringTransform(cf_mut, None, _TRANSFORM_STRIP_DIACRITICS, False)
        length = _CF.CFStringGetLength(cf_mut)
        buf_size = _CF.CFStringGetMaximumSizeForEncoding(length, _K_CF_STRING_ENCODING_UTF8) + 1
        buf = ctypes.create_string_buffer(buf_size)
        ok = _CF.CFStringGetCString(cf_mut, buf, buf_size, _K_CF_STRING_ENCODING_UTF8)
        if not ok:
            return text
        return buf.value.decode("utf-8", errors="ignore")
    finally:
        _CF.CFRelease(cf_mut)


def to_ascii_input(text: str) -> str:
    """Convert arbitrary Chinese/English query text into lowercase ASCII key-safe Pinyin."""
    transformed = _cf_transform(text)
    normalized = unicodedata.normalize("NFKD", transformed)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", ascii_only).strip()
    return cleaned
