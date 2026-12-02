---
name: ant-fortune-get
description: Fetch personal Ant Fortune (蚂蚁财富) financial data—asset summary, holdings breakdown, or a read-only custom question—by querying Ma Xiaocai (蚂小财) through an implicit background iPhone Mirroring session. Use when the user asks to check their Ant Fortune assets, daily P&L, fund holdings, or ask Ma Xiaocai a read-only question.
---

# ant-fortune-get

Retrieve a **Data Snapshot** from **Ma Xiaocai** inside **Ant Fortune** in a single local command—zero LLM vision tokens, zero-flicker background execution (no virtual display creation, session cursor overlay hidden), automatic clipboard restore, and graceful session teardown.

## Run

Resolve this skill's directory and run the bundled script directly:

```bash
# Default asset summary (总资产 / 昨日收益 / 累计收益)
python3 scripts/ant_fortune_get.py

# Holdings or trade history presets (repeatable in one session)
python3 scripts/ant_fortune_get.py --preset summary --preset holdings --preset trades

# Custom read-only question (including querying buy/sell trade records)
python3 scripts/ant_fortune_get.py --query "查询我当日的买入卖出交易记录明细"

# Machine-readable JSON output
python3 scripts/ant_fortune_get.py --preset summary --format json
```

Run `python3 scripts/ant_fortune_get.py --help` for optional flags (`--out`, `--timeout`, `--keep-session`, `--debug-trace`).

## Guardrails

- **Strict scope — Ma Xiaocai home chat only**: This skill may **only** obtain data by conversing with **Ma Xiaocai** (蚂小财) from the **Ant Fortune** home screen. Never navigate into other Ant Fortune tabs/sections (基金/股票/自选/社区/我的/交易页) to scrape, browse, or act, even during fallback troubleshooting.
- **Strictly read-only**: Only informational asset/holdings/returns queries are allowed. Both query validation and live screen checks abort immediately with `read_only_blocked` if transactional intent or any buy/sell/redeem/payment screen is detected.
- **Implicit execution**: Let the script handle background launching, Stage Manager window expansion, clipboard restore, and graceful cleanup. Keep the user's active window untouched; never run `open -a "iPhone Mirroring"` or pass foreground flags unless the user explicitly approves.
- **Privacy**: Return the **Data Snapshot** directly in your response. Persist to disk with `--out` only when the user asks to save it.

## Handle structured errors

When the script exits non-zero, read its `[ant-fortune-get:<code>]` error and act by branch:

| Error code | Action |
| --- | --- |
| `cua_unavailable` | Ask the user to start Cua Driver and grant Accessibility + Screen Recording via `cua-driver permissions grant`. |
| `phone_unreachable` | Stop immediately and tell the user iPhone Mirroring cannot reach their iPhone (out of range, connection timed out, or phone currently in use); ask them to place the locked iPhone near the Mac and retry. |
| `auth_required` | Ask the user to unlock/authenticate iPhone Mirroring once (or enable automatic authentication in iPhone Mirroring Settings), then re-run. |
| `read_only_blocked` | Inform the user this skill is strictly read-only and refuse the transactional request. |
| `background_unavailable` | Stop and report the macOS background restriction; ask the user before taking any foreground action. |
| `reply_timeout` / `ui_navigation_failed` / `app_not_found` | Re-run once with `--debug-trace`; if it still fails, inspect the stage trace and ask the user before escalating to interactive `cua-driver` debugging. |

## Completion criterion

The task is done when the command exits `0` with a non-empty **Data Snapshot** (or stops cleanly with one of the actionable error branches above) and you present the retrieved figures faithfully to the user.
