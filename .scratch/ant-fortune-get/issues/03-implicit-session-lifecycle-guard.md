# 03: Implicit Execution session lifecycle, virtual display, and clipboard guard

**What to build:** The `cua-driver` integration and session guard that verifies daemon health and permissions, launches the **iPhone Mirroring Session** in the background without stealing focus, moves the window onto a virtual display off the physical screen when supported, snapshots and unconditionally restores the user's system clipboard, immediately deletes every temporary OCR screenshot after recognition, and tears down both the mirroring session and virtual display on exit (including errors).

**Blocked by:** 02: Query planner, Read-Only Guardrail, and Data Snapshot CLI contract

**Status:** resolved

- [x] Preflight verifies `cua-driver` daemon availability and macOS Accessibility + Screen Recording permissions, returning `cua_unavailable` with actionable guidance when missing
- [x] Launches iPhone Mirroring via `cua-driver` background launch without ever calling foreground-activating shell commands
- [x] Creates a virtual display (`agent_display`) when supported, moves the mirroring window onto it, and always removes the virtual display during teardown
- [x] Saves the user's existing plain-text clipboard before any internal clipboard use and restores it in a guaranteed cleanup path even when mid-run errors occur
- [x] Deletes every temporary screenshot captured for local OCR immediately after parsing, leaving zero financial screenshots on disk
- [x] Closes the **iPhone Mirroring Session** automatically on teardown unless `--keep-session` is explicitly requested
- [x] Verified through automated lifecycle tests against a scripted fake `cua-driver` seam
