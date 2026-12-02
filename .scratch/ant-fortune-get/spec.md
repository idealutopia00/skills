# Spec: `ant-fortune-get` Personal Data Retrieval Skill

Status: ready-for-agent

## Problem Statement

The user tracks personal investments and daily returns in **Ant Fortune** on their iPhone, which has no public API or desktop web client for querying personal account data. Manually picking up the phone, unlocking it, opening **Ant Fortune**, asking **Ma Xiaocai**, and copying the response interrupts desktop work, while driving the GUI through a step-by-step multimodal LLM Computer Use loop is slow (tens of seconds to minutes), disruptive (stealing focus and cursor), and burns excessive model token quota.

## Solution

Provide a self-contained **Skill** (`ant-fortune-get`) that retrieves personal financial information from **Ma Xiaocai** inside **Ant Fortune** through a background **iPhone Mirroring Session** driven by the local `cua-driver` daemon and local macOS Apple Vision OCR.

On the happy path, a deterministic local automation runner executes the entire workflow in **Implicit Execution** mode—launching iPhone Mirroring in the background with the session cursor overlay hidden (avoiding dynamic virtual-display creation by default so macOS never flickers physical monitors, while expanding Stage-Manager-collapsed windows onto an existing secondary display when present), navigating to **Ant Fortune** and **Ma Xiaocai**, sending one or more **Query Preset** or **Custom Query** prompts, detecting completion locally via Apple Vision OCR, copying the reply while preserving the user's system clipboard, gracefully quitting the **iPhone Mirroring Session**, and returning a clean **Data Snapshot** directly to the caller with **zero LLM vision tokens**.

## User Stories

1. As a user, I want to invoke the `ant-fortune-get` **Skill** with no custom prompt, so that I immediately receive a default **Data Snapshot** of my personal asset summary (`summary` **Query Preset**) without writing a prompt each time.
2. As a user, I want to invoke `ant-fortune-get` with the `holdings` **Query Preset**, so that I can fetch a detailed breakdown of my current fund and wealth holdings and their returns.
3. As a user, I want to pass multiple **Query Preset** names or prompts in a single invocation, so that one **iPhone Mirroring Session** answers all of them sequentially without paying the connection setup cost multiple times.
4. As a user, I want to pass a **Custom Query** string to `ant-fortune-get`, so that I can ask **Ma Xiaocai** any ad-hoc read-only question about my account.
5. As an agent orchestrating downstream analysis, I want `ant-fortune-get` to output a clean **Data Snapshot** (cleaned Markdown/plain text with timestamp and prompt metadata) directly to stdout, so that I can parse or summarize it without paying extra formatting token costs inside the skill.
6. As a user, I want an optional output-file flag on the runner, so that I can explicitly save a **Data Snapshot** to disk when I choose to, while keeping financial data off disk by default.
7. As a user working on my Mac, I want **Implicit Execution** during the entire retrieval flow, so that my active editor keeps keyboard focus and my physical mouse cursor never jumps.
8. As a user working on my Mac, I want **Implicit Execution** without physical monitor flickering or floating agent cursors (avoiding dynamic virtual display hot-plug by default, hiding the session cursor overlay, and expanding Stage-Manager-collapsed windows cleanly), so that my visual workspace remains undisturbed.
9. As a user who copies and pastes constantly while working, I want my system clipboard saved before any internal copy/paste action and reliably restored afterward (even on errors), so that my clipboard contents are never clobbered.
10. As a user, I want the automation to run at local script speed using local Apple Vision OCR rather than per-step LLM screenshot calls, so that retrieval finishes quickly and consumes zero LLM vision token quota on the happy path.
11. As a user with a live financial account in **Ant Fortune**, I want a **Read-Only Guardrail** that strictly confines the skill to **Ma Xiaocai** home-screen chat—rejecting any **Custom Query** expressing transactional intent before touching the UI, forbidding navigation into other **Ant Fortune** sections (基金/股票/自选/社区/我的/交易页), and hard-aborting immediately if any transaction or payment screen is detected—so that automation can never enter or mutate my finances.
12. As a user concerned about financial privacy, I want every temporary screenshot captured for local OCR deleted immediately after recognition (including on failure), so that no screenshots of my balances remain on disk.
13. As a user concerned about financial privacy, I want the skill to omit financial content from diagnostic logs by default, so that balances and holdings are not leaked into log files.
14. As a user, I want the **iPhone Mirroring Session** to close and the virtual display to be removed automatically when retrieval ends (including on error or timeout), so that my physical iPhone is released immediately and never stays locked in mirroring mode.
15. As a user, I want the skill to pause and return a clear, actionable status rather than silently stealing foreground focus whenever macOS or iPhone Mirroring requires manual Touch ID/password authentication or foreground interaction, so that my typing is never disrupted without consent.
16. As a user, I want **Ma Xiaocai** queried in a clean turn (starting a fresh conversation when available, or clearly isolating the newest reply), so that prior chat history does not contaminate the retrieved **Data Snapshot**.
17. As a user, I want the runner to detect when **Ma Xiaocai** finishes streaming its answer via local OCR stability and completion cues (such as a copy action appearing or text stabilizing), so that it neither truncates an in-progress reply nor wastes time on long fixed sleeps.
18. As a user, I want the runner to prefer copying **Ma Xiaocai**'s full reply via the in-app copy action (which preserves full multi-screen text), with OCR text extraction as a clean fallback if the copy button cannot be triggered, so that long responses are never truncated by the viewport height.
19. As a calling agent, I want structured error codes and concise diagnostics (e.g., `cua_unavailable`, `phone_unreachable`, `auth_required`, `read_only_blocked`, `app_not_found`, `reply_timeout`, `background_unavailable`) when deterministic execution cannot proceed, so that I know whether to inform the user or perform targeted fallback recovery.
20. As a user maintaining a personal skills repository, I want `ant-fortune-get` to follow the repository's kebab-case self-contained **Skill** layout with concise, pruned agent instructions, so that it triggers reliably across agent clients with minimal context load.

## Implementation Decisions

- **Driver and OCR architecture (ADR-0001)**: All GUI lifecycle, virtual-display isolation, background pixel input, window capture, and clipboard operations are mediated through the local `cua-driver` CLI daemon. Screen text and UI anchor detection run locally via a compiled macOS Apple Vision OCR helper supporting Simplified Chinese and English, keeping the happy path at zero LLM vision tokens.
- **Single orchestration boundary**: A single local runner CLI exposes the skill's public interface (`--preset`, `--query`, `--out`, `--format`, `--keep-session`, `--timeout`, `--debug-trace`) and orchestrates four cohesive internal components:
  1. **Query planner and Read-Only Guardrail**: Resolves **Query Preset** names (`summary`, `holdings`) or validates a **Custom Query** against strict read-only rules before launching any UI session.
  2. **Session and environment guard**: Manages `cua-driver` preflight checks, clipboard snapshot/restore, optional virtual-display creation/teardown, background launch of iPhone Mirroring, and guaranteed cleanup in a `finally` path.
  3. **Vision OCR adapter**: Wraps the compiled Apple Vision helper to convert a captured window image into normalized text lines with bounding boxes in window-pixel coordinates, deleting temporary screenshot files immediately after each parse.
  4. **Ant Fortune / Ma Xiaocai state machine**: Drives iPhone Mirroring from any starting state (authentication check → iPhone home/Spotlight → open **Ant Fortune** → dismiss splash/ads if present → navigate to **Ma Xiaocai** → start clean turn / focus input → submit prompt → poll OCR until streaming completes → trigger copy or fall back to OCR capture → clean reply text).
- **Clipboard hygiene**: Before sending any prompt via paste or reading copied replies, the runner snapshots the user's current plain-text clipboard via `cua-driver` (when plain text is present) and restores it unconditionally during teardown. When typing prompts, if pasting via clipboard is needed for Chinese text input into iPhone Mirroring, the clipboard guard wraps the entire run and verifies that copied reply text actually differs from the pasted prompt before accepting it.
- **No-foreground contract**: The runner never calls macOS `open`, `osascript activate`, or foreground `delivery_mode` without explicit caller opt-in. If `cua-driver` reports `background_unavailable`, authentication prompt detection, or an unresponsive background click on iPhone Mirroring, the runner exits cleanly with a structured status explaining the exact blocker so the agent can ask the user.
- **Prompt presets**:
  - `summary`: asks **Ma Xiaocai** for current total assets, today's estimated/settled P&L, and cumulative P&L in concise bullet format.
  - `holdings`: asks **Ma Xiaocai** to list current holdings by category/fund with holding amount, today's P&L, and cumulative return rate.
  - `custom`: forwards the caller's validated read-only question verbatim.
- **Output contract**: Returns a **Data Snapshot** on stdout (Markdown by default, optional JSON via `--format json`) containing timestamp, preset/query label, prompt text, extracted cleaned reply, and extraction method (`clipboard` or `ocr_fallback`). Nothing is persisted to disk unless `--out` is explicitly passed.
- **Skill instructions**: Follow `writing-for-agents` principles—model-invoked skill with sharp trigger description, concise steps pointing to the local runner CLI, explicit fallback rules for structured error codes, and zero duplication of CLI `--help` details.

## Testing Decisions

- **Pre-agreed testing seams**:
  1. **Runner CLI & Guardrail seam** (highest public seam): Invoke the runner's public entry point with an injected fake driver + fake OCR adapter to verify preset resolution, **Read-Only Guardrail** blocking of transactional queries, **Data Snapshot** formatting (Markdown and JSON), optional `--out` file writing, and zero-persistence default. *Catches*: CLI contract regressions, guardrail bypasses, output/schema bugs. *Misses*: live macOS / iPhone Mirroring quirks.
  2. **State Machine & Lifecycle seam**: Exercise the orchestration workflow against a scripted fake `cua-driver` + fake OCR sequence covering happy path (launch → virtual display → open Ant Fortune → open Ma Xiaocai → ask → streaming poll → copy → teardown), multi-query session reuse, authentication-required abort, reply timeout, copy-to-OCR fallback, clipboard save/restore on both success and mid-run failure, and ephemeral screenshot deletion. *Catches*: state-transition bugs, leaked sessions/virtual displays, clobbered clipboards, leaked temp screenshots, truncated streaming replies. *Misses*: real Apple Vision OCR accuracy and real iPhone Mirroring rendering behavior.
  3. **Apple Vision OCR seam**: Run the compiled Swift Vision OCR helper against real/synthetic PNG fixtures containing Chinese financial UI text and verify recognized strings and normalized bounding-box coordinates. *Catches*: Swift compilation errors, coordinate-space inversion bugs (Vision bottom-left vs window top-left), Chinese recognition regressions. *Misses*: live iPhone Mirroring window capture.
  4. **Live End-to-End verification seam**: Execute the real skill runner against live `cua-driver` + real `iPhone Mirroring` + real **Ant Fortune** / **Ma Xiaocai**, verifying actual retrieved data, latency, background non-interference, clipboard preservation, and clean teardown.
- **Good-test principles**: Tests assert external behavior through these seams using known-good literals and realistic fixtures—never mocking internal helper methods or asserting tautological outputs. Typecheck strictly (`mypy`) and run `pytest` on every vertical slice.

## Out of Scope

- Executing any financial transaction (buying, selling, redeeming, transferring, or modifying investment plans) in **Ant Fortune**.
- Supporting platforms other than macOS with Apple iPhone Mirroring.
- Reverse-engineering private **Ant Fortune** HTTP APIs or bypassing iOS app security.
- Long-term portfolio analytics, charting, or database storage (left to downstream skills that consume the **Data Snapshot**).
- Installing or managing external third-party OCR/VLM model weights (beyond macOS built-in Apple Vision).

## Further Notes

- Live probing of `com.apple.ScreenContinuity` via `cua-driver` is required before locking final UI coordinates/anchors, specifically to verify: (a) whether `agent_display` accepts `iPhone Mirroring` windows cleanly on macOS 27.2.1, (b) whether background `SLEventPostToPid` clicks and keyboard shortcuts (`Cmd+1`/`Cmd+3`/`Cmd+V`/`Cmd+C`) register inside the Continuity video stream, and (c) the exact Chinese UI labels inside the user's current version of **Ant Fortune** and **Ma Xiaocai**.
- If live probing reveals that macOS requires a specific quirk (for example, `agent_display` not being accepted by `ScreenContinuity` or a specific shortcut for Spotlight), the state machine and ADR should be updated to reflect the measured ground truth while preserving the no-silent-focus-steal contract.
