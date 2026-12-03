---
status: accepted
---

# Use Cua Driver temporary offscreen virtual display with local Apple Vision OCR

We drive the **iPhone Mirroring Session** through the local `cua-driver` daemon (using a freshly created temporary `agent_display` repositioned to an unobtrusive outer monitor corner, background `launch_app`, disabled session cursor overlay, SkyLight per-pid pixel/wheel input, and clipboard management) paired with a local macOS Apple Vision OCR helper, rather than running a step-by-step multimodal LLM Computer Use loop.

## Considered Options

- **Multimodal LLM vision loop**: Take screenshots and ask an LLM to pick coordinates on every UI step. Rejected because every run takes 30–90 seconds and consumes heavy image-token quota, violating the speed and low-quota requirements.
- **Standalone Quartz/CGEvent/AppleScript**: Write raw macOS automation scripts without `cua-driver`. Rejected because standard macOS `open` / `CGEventPost` steals focus or warps the physical cursor, breaking **Implicit Execution**, whereas `cua-driver` already provides `FocusRestoreGuard` and SkyLight per-pid delivery.
- **Background window on existing physical displays**: Avoids display-topology flicker, but leaves personal financial balances visibly displayed on the user's physical monitor and occupies desktop space. Kept only as an explicit opt-in escape hatch (`--no-virtual-display`).
- **Inactive macOS Space (`com.apple.spaces app-bindings`)**: Tested on macOS 27.2.1 with Stage Manager enabled; rejected because macOS ignores `app-bindings` under Stage Manager and forcibly switches the target monitor out of fullscreen Spaces when moving the window.
- **Persistent `agent_display` keep-alive daemon**: Tested and rejected because after a sleep/session cycle macOS Stage Manager caches a sidebar strip (`Gesture Blocking Overlay`, `27×98`) on the persistent virtual display and traps newly moved background `iPhone Mirroring` windows in the sidebar, whereas a freshly created temporary virtual display always starts with a clean Space.
- **Cua Driver + `cua-perception` extension**: Rejected for now because `cua-perception` requires installing an external signed model bundle, while macOS built-in Apple Vision OCR (`VNRecognizeTextRequest`) needs zero external downloads, supports Simplified Chinese natively, and runs in ~100ms.

## Consequences

- The happy path spends **0 LLM vision tokens**, runs at local script speed, and keeps Ant Fortune financial data off all physical monitors.
- Each run creates and tears down a fresh temporary virtual display; no persistent virtual display remains afterward.
- Immediately after `agent_display(action="create")`, session-scoped CoreGraphics `CGConfigureDisplayOrigin` restores all physical monitors to their pre-run coordinates and places the virtual display at a non-overlapping outer corner (touching only a 16px corner) so mouse transitions between physical displays are never disrupted.
- During teardown, `iPhone Mirroring` is gracefully quit **before** the virtual display is removed so the window never bounces back onto a physical display.
- **Empirical macOS `ScreenContinuity` workarounds**:
  - Background `type_text` (Unicode CGEvent) and background `Cmd+V` are ignored by `ScreenContinuity`; therefore Chinese prompts are converted locally via macOS CoreFoundation (`CFStringTransform`) to ASCII Pinyin and injected via batched `cua-driver` `press_key` events, which **Ma Xiaocai** interprets accurately while replying in full Chinese Markdown.
  - Because `agent_display` renders at 1:1 non-Retina scale, the runner creates a `1440x1440` virtual display and enlarges `iPhone Mirroring` via `显示 -> 放大` (`View -> Larger`) without shrinking first, preserving crisp Chinese OCR and reliable copy-button detection.
- If an unexpected UI change, auth prompt, unreachable phone, or transactional screen is encountered, the script fails fast with structured diagnostics so the calling agent can inform the user without disrupting foreground work.
