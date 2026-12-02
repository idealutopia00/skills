# 05: `ant-fortune-get` SKILL.md, live E2E verification, and latency optimization

**What to build:** The concise, agent-ready `SKILL.md` for `ant-fortune-get` (following `writing-for-agents`), end-to-end live verification against the real **Ant Fortune** / **Ma Xiaocai** app on this Mac, iterative calibration and latency tuning until real personal **Data Snapshot** retrieval succeeds cleanly and implicitly, and a final two-axis code review.

**Blocked by:** 04: Ant Fortune & Ma Xiaocai navigation, streaming completion, and copy/OCR extraction

**Status:** resolved

- [x] `ant-fortune-get/SKILL.md` follows `writing-for-agents` (model-invoked trigger description, single-command happy path, structured error fallback guidance, zero sprawl)
- [x] Live end-to-end run successfully retrieves a real **Data Snapshot** from **Ma Xiaocai** via `cua-driver` and local Apple Vision OCR
- [x] Verified invariants during live run: user's active window keeps focus, clipboard is restored, no temp screenshots remain, and iPhone Mirroring + virtual display are torn down cleanly
- [x] End-to-end latency and reliability are tuned based on real live-run measurements
- [x] Full test suite and strict static typecheck pass, followed by two-axis `code-review` (Standards + Spec)

## Comments

- Live E2E runs #10 and #11 retrieved real personal **Ant Fortune** snapshots (`38,644.72元`, `+60.56元`, `-439.91元`, holdings breakdown) with zero monitor flicker, preserved user focus and clipboard, zero leftover screenshots, and clean teardown.
- Live out-of-range test (with user's iPhone physically moved away from the Mac) verified fail-fast `phone_unreachable` detection in ~12.6s.
- Two-axis `code-review` (Standards + Spec) completed; all hard violations, spec gaps, and code smells were resolved and verified by 48 passing unit tests and `mypy --strict`.
