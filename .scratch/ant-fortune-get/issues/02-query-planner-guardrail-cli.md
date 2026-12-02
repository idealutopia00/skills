# 02: Query planner, Read-Only Guardrail, and Data Snapshot CLI contract

**What to build:** The public CLI entry point for `ant-fortune-get` that resolves **Query Preset** options (`summary`, `holdings`) and **Custom Query** arguments (including multiple queries in one invocation), enforces the **Read-Only Guardrail** before touching any GUI driver, formats retrieved replies into a **Data Snapshot** (Markdown by default, optional JSON), and writes to disk only when an explicit output path is provided.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Defaults to the `summary` **Query Preset** when invoked with no query flags
- [x] Supports `summary`, `holdings`, multiple presets/queries in one run, and arbitrary read-only **Custom Query** prompts
- [x] **Read-Only Guardrail** blocks Chinese and English transactional intents (buying, selling, redeeming, transferring, modifying auto-invest plans) with a structured `read_only_blocked` error before starting any session
- [x] Emits a clean **Data Snapshot** containing timestamp, query metadata, extraction method, and cleaned reply in Markdown or JSON format
- [x] Persists nothing to disk by default; writes the formatted snapshot only when `--out` is explicitly passed
- [x] Verified through automated tests at the public CLI/runner seam with strict static type checking
