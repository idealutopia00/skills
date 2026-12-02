# 01: Local Apple Vision OCR helper with top-left coordinate mapping

**What to build:** A fast, zero-dependency local macOS OCR utility powered by Apple Vision that reads a screenshot PNG, recognizes Simplified Chinese and English UI text, and emits structured JSON with text strings, confidence scores, and bounding boxes converted into top-left window-pixel coordinates. The utility compiles and caches its native binary automatically on first use so subsequent calls complete in ~100ms with zero LLM tokens.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Recognizes Simplified Chinese and English UI labels accurately from PNG images
- [x] Converts Apple Vision bottom-left normalized coordinates into top-left pixel coordinates matching window screenshot geometry
- [x] Automatically compiles and caches the native binary so repeated invocations avoid recompilation overhead
- [x] Returns clean structured JSON output and non-zero exit code on missing/unreadable images
- [x] Verified with automated tests against Chinese UI image fixtures
