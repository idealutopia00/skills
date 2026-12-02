# 04: Ant Fortune & Ma Xiaocai navigation, streaming completion, and copy/OCR extraction

**What to build:** The deterministic GUI state machine driving **Ant Fortune** and **Ma Xiaocai** inside an **iPhone Mirroring Session**. Starting from any iPhone state, it detects authentication blockers (returning `auth_required` without stealing focus), opens **Ant Fortune**, handles splash/popup overlays, navigates to **Ma Xiaocai**, starts a clean turn when available, submits each prompt safely (including Chinese text), polls local Apple Vision OCR until streaming finishes, extracts the full reply via the in-app copy button (verifying it differs from the sent prompt) with OCR text fallback, and reuses the open session for multiple queries.

**Blocked by:** 01: Local Apple Vision OCR helper with top-left coordinate mapping, 03: Implicit Execution session lifecycle, virtual display, and clipboard guard

**Status:** resolved

- [x] Detects iPhone Mirroring authentication/unlock screens or unavailable background input and exits cleanly with `auth_required` or `background_unavailable` without stealing focus
- [x] Navigates deterministically from iPhone Mirroring into **Ant Fortune** and into **Ma Xiaocai** using local OCR anchors and keyboard/menu shortcuts
- [x] Submits Chinese and English prompts reliably into **Ma Xiaocai**'s input field
- [x] Detects streaming completion via local OCR signals (completion controls and text stabilization) without truncating replies or relying on long fixed sleeps
- [x] Prefers the in-app copy action to capture full multi-screen replies, verifies clipboard contents changed from the sent prompt, and falls back to OCR extraction if copy fails
- [x] Reuses one **iPhone Mirroring Session** across multiple queries in a single invocation
- [x] Verified with state-machine tests covering happy path, multi-query, auth block, reply timeout, and copy-to-OCR fallback
