# 05: `ant-fortune-get` SKILL.md, live E2E verification, and latency optimization

**What to build:** The concise, agent-ready `SKILL.md` for `ant-fortune-get` (following `writing-for-agents`), end-to-end live verification against the real **Ant Fortune** / **Ma Xiaocai** app on this Mac, iterative calibration and latency tuning until real personal **Data Snapshot** retrieval succeeds cleanly and implicitly, and a final two-axis code review.

**Blocked by:** 04: Ant Fortune & Ma Xiaocai navigation, streaming completion, and copy/OCR extraction

**Status:** ready-for-agent

- [ ] `ant-fortune-get/SKILL.md` follows `writing-for-agents` (model-invoked trigger description, single-command happy path, structured error fallback guidance, zero sprawl)
- [ ] Live end-to-end run successfully retrieves a real **Data Snapshot** from **Ma Xiaocai** via `cua-driver` and local Apple Vision OCR
- [ ] Verified invariants during live run: user's active window keeps focus, clipboard is restored, no temp screenshots remain, and iPhone Mirroring + virtual display are torn down cleanly
- [ ] End-to-end latency and reliability are tuned based on real live-run measurements
- [ ] Full test suite and strict static typecheck pass, followed by two-axis `code-review` (Standards + Spec)
