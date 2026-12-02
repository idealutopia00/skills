---
status: accepted
---

# Use Cua Driver background window delivery with local Apple Vision OCR

We drive the **iPhone Mirroring Session** through the local `cua-driver` daemon (using background `launch_app`, disabled session cursor overlay, SkyLight per-pid pixel input, and clipboard management—without creating virtual displays by default) paired with a local macOS Apple Vision OCR helper, rather than running a step-by-step multimodal LLM Computer Use loop.

## Considered Options

- **Multimodal LLM vision loop**: Take screenshots and ask an LLM to pick coordinates on every UI step. Rejected because every run takes 30–90 seconds and consumes heavy image-token quota, violating the speed and low-quota requirements.
- **Standalone Quartz/CGEvent/AppleScript**: Write raw macOS automation scripts without `cua-driver`. Rejected because standard macOS `open` / `CGEventPost` steals focus or warps the physical cursor, breaking **Implicit Execution**, whereas `cua-driver` already provides `FocusRestoreGuard` and SkyLight per-pid delivery.
- **Dynamic virtual display (`agent_display`) by default**: Tested on macOS 27.2.1 and rejected as default because dynamically creating and removing `CGVirtualDisplay` instances triggers macOS display-topology reconfiguration, causing visible physical monitor flickering on every run (and downgrades screenshots from Retina 2x to 1x). Keeping `iPhone Mirroring` behind the user's active window via background z-order + `set_agent_cursor_enabled(false)` achieves zero flicker and sharper Retina OCR.
- **Cua Driver + `cua-perception` extension**: Rejected for now because `cua-perception` requires installing an external signed model bundle, while macOS built-in Apple Vision OCR (`VNRecognizeTextRequest`) needs zero external downloads, supports Simplified Chinese natively, and runs in ~100ms.

## Consequences

- The happy path spends **0 LLM vision tokens** and runs at local script speed.
- The skill requires the local `cua-driver` daemon with macOS Accessibility and Screen Recording permissions granted.
- **Empirical macOS `ScreenContinuity` workarounds**:
  - Background `type_text` (Unicode CGEvent) and background `Cmd+V` are ignored by `ScreenContinuity`; therefore Chinese prompts are converted locally via macOS CoreFoundation (`CFStringTransform`) to ASCII Pinyin and injected via batched `cua-driver` `press_key` events, which **Ma Xiaocai** interprets accurately while replying in full Chinese Markdown.
  - When macOS Stage Manager collapses a freshly launched `iPhone Mirroring` window to a narrow sidebar strip, the runner queries existing secondary physical screens via AppKit (`NSScreen`) and expands the window onto an existing secondary screen via `set_window_frame`, avoiding virtual-display flicker.
- If an unexpected UI change, auth prompt, unreachable phone, or transactional screen is encountered, the script fails fast with structured diagnostics so the calling agent can inform the user without disrupting foreground work.
