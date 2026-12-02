---
name: ant-fortune-get
description: Fetch personal Ant Fortune (蚂蚁财富) financial data by interpreting the user's intent into concise read-only prompt(s) and querying Ma Xiaocai (蚂小财) through an implicit background iPhone Mirroring session. Use when the user asks to check their Ant Fortune assets, daily P&L, fund holdings, trade records, or any read-only personal account question.
---

# ant-fortune-get

Act as an intent-to-query relay for **Ma Xiaocai** inside **Ant Fortune**. You parse the user's request into concise read-only prompt(s); the bundled local script executes the entire iPhone Mirroring round-trip on a temporary offscreen virtual display (0 LLM vision tokens, zero physical-screen financial exposure, automatic clipboard restore, graceful teardown) and returns the copied reply.

## 1. Parse intent into concise prompt(s)

Before running the script, translate the user's request into 1–3 focused, read-only Chinese prompt(s):

- **Keep each prompt short (8–15 Chinese characters)** so background ASCII Pinyin entry stays fast and single-line (e.g., `"我的总资产和昨日收益"`, `"列出我所有持仓明细"`, `"今日买入卖出交易记录"`).
- **Split distinct intents** into separate `--query` flags so one **iPhone Mirroring Session** answers all of them sequentially in clean turns.
- **Include 6-digit fund codes** whenever the user names a specific fund and the code is known.
- **No explicit question given**: default to `--query "我的总资产和昨日收益"`.
- **Transactional intent**: refuse immediately without running the script.

## 2. Run the relay script

Resolve this skill's directory and run `scripts/ant_fortune_get.py`:

```bash
# Single query
python3 scripts/ant_fortune_get.py --query "我的总资产和昨日收益"

# Multiple queries in one iPhone Mirroring session
python3 scripts/ant_fortune_get.py --query "我的总资产和昨日收益" --query "列出我所有持仓明细"

# Historical/today's buy & sell records (read-only)
python3 scripts/ant_fortune_get.py --query "今日买入卖出交易记录明细"

# Machine-readable JSON output
python3 scripts/ant_fortune_get.py --query "列出我所有持仓明细" --format json
```

Run `python3 scripts/ant_fortune_get.py --help` for optional flags (`--out`, `--timeout`, `--keep-session`, `--no-virtual-display`, `--debug-trace`).

### Optional zero-flicker persistent offscreen display

To eliminate per-run macOS display reconfiguration (0 monitor flicker, 0 fullscreen Space jumps), start the bundled lightweight persistent virtual display helper once; `ant_fortune_get.py` automatically detects and reuses it without creating or removing displays per query:

```bash
python3 scripts/offscreen_display.py start
python3 scripts/offscreen_display.py status
python3 scripts/offscreen_display.py stop
```

## Guardrails

- **Strict scope — Ma Xiaocai home chat only**: Obtain data exclusively by conversing with **Ma Xiaocai** (蚂小财) from the **Ant Fortune** home screen. Never navigate into other Ant Fortune tabs/sections (基金/股票/自选/社区/我的/交易页) to scrape, browse, or act, even during troubleshooting.
- **Strictly read-only**: Only informational queries (assets, holdings, returns, historical/today's buy & sell records) are permitted. Both query validation and live screen checks abort immediately with `read_only_blocked` if transactional execution intent or any buy/sell/redeem/payment screen is detected.
- **Implicit offscreen execution**: By default the script reuses the persistent offscreen virtual display when running (or creates a temporary one placed at an unobtrusive outer corner of the user's monitor layout), quits `iPhone Mirroring` before any display teardown, and restores the clipboard. Keep the user's active window untouched; never run `open -a "iPhone Mirroring"` or pass `--no-virtual-display` unless the user explicitly approves.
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
| `reply_timeout` / `ui_navigation_failed` / `app_not_found` | Re-run once with `--debug-trace`; if it still fails, inspect the stage trace and ask the user before escalating. |

## Completion criterion

The task is done when the command exits `0` with a non-empty **Data Snapshot** (or stops cleanly with one of the actionable error branches above) and you present the retrieved figures faithfully to the user.
