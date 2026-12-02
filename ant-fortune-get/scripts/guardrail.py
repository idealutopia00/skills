from __future__ import annotations

import json
import re
from typing import Sequence

from models import OutputFormat, QueryResult, QuerySpec, SkillError

PRESETS: dict[str, QuerySpec] = {
    "summary": QuerySpec(
        label="summary",
        prompt="用要点汇总我的总资产、昨日收益和累计收益",
        input_ascii="wodezongzichan zuorishouyi he leijishouyi",
    ),
    "holdings": QuerySpec(
        label="holdings",
        prompt="按类型列出我当前所有持仓明细、持仓金额、昨日收益和累计收益率",
        input_ascii="wode suoyou chicang mingxi jine he shouyilv",
    ),
    "trades": QuerySpec(
        label="trades",
        prompt="列出我当日和近期的买入卖出交易记录明细",
        input_ascii="wode dangri he jinqi mairu maichu jiaoyi jilu",
    ),
}

# Read-only informational contexts where mentioning buy/sell/redeem refers to historical records or analysis
_READ_ONLY_CONTEXT_PATTERN = re.compile(
    r"(记录|明细|历史|账单|流水|列表|清单|汇总|统计|回顾|成本|均价|价格|时间|状态|进度|结果|数据|情况|笔数|多少|哪些|哪几笔|什么|有没有|是否|why|history|record|records|log|logs|detail|details|list|summary|status|cost)",
    re.IGNORECASE,
)

# Always-blocked explicit execution / plan-mutation commands regardless of surrounding wording
_ALWAYS_BLOCKED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(帮我|请|立刻|马上|现在|直接|给我|执行|提交|确认)\s*(买入|购买|申购|加仓|建仓|卖出|赎回|清仓|减仓|转入|转出|提现|充值|转账|支付|付款|下单|委托|撤单)"
    ),
    re.compile(r"(修改定投|取消定投|暂停定投|开启定投|调整定投|定投金额改为|定投金额为)"),
    re.compile(r"(把\s*\d+|将\s*\d+).{0,10}(转入|转出|提现|转账|支付|付款|买入|购买|卖出|赎回)"),
    re.compile(
        r"\b(please\s+(buy|purchase|sell|redeem|liquidate|transfer|withdraw|deposit|pay)|place\s+order|cancel\s+order|modify\s+auto[\s-]?invest|(buy|purchase|sell|transfer|withdraw|deposit|invest|pay)\s+\d+)\b",
        re.IGNORECASE,
    ),
)

# Imperative transactional verbs blocked unless clearly framed as a read-only record/history query
_CONTEXTUAL_TX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(买入|购买|申购|加仓|建仓|卖出|赎回|清仓|减仓|转入|转出|提现|充值|转账|支付|付款|下单|委托|撤单|买进|卖掉|赎出|买\s*\d+|卖\s*\d+)"
    ),
    re.compile(
        r"\b(buy|purchase|sell|redeem|liquidate|transfer|withdraw|deposit|pay)\b",
        re.IGNORECASE,
    ),
)


def validate_read_only(prompt: str) -> None:
    stripped = prompt.strip()
    if not stripped:
        raise SkillError("invalid_arguments", "Query prompt must not be empty.")
    for pattern in _ALWAYS_BLOCKED_PATTERNS:
        match = pattern.search(stripped)
        if match:
            raise SkillError(
                "read_only_blocked",
                f"Blocked by Read-Only Guardrail: transactional execution intent detected ('{match.group(0)}').",
                hint="Only informational queries about assets, holdings, returns, or historical trade records are permitted.",
            )
    if _READ_ONLY_CONTEXT_PATTERN.search(stripped):
        return
    for pattern in _CONTEXTUAL_TX_PATTERNS:
        match = pattern.search(stripped)
        if match:
            raise SkillError(
                "read_only_blocked",
                f"Blocked by Read-Only Guardrail: transactional intent detected ('{match.group(0)}').",
                hint="To query historical buy/sell records, phrase it explicitly as a read-only record lookup (e.g. '查询今日买入卖出交易记录').",
            )


def plan_queries(presets: Sequence[str], custom_queries: Sequence[str]) -> list[QuerySpec]:
    planned: list[QuerySpec] = []
    if not presets and not custom_queries:
        planned.append(PRESETS["summary"])
        return planned

    for name in presets:
        if name not in PRESETS:
            valid = ", ".join(sorted(PRESETS))
            raise SkillError(
                "invalid_arguments",
                f"Unknown preset '{name}'. Valid presets: {valid}.",
            )
        planned.append(PRESETS[name])

    for raw in custom_queries:
        validate_read_only(raw)
        planned.append(QuerySpec(label="custom", prompt=raw.strip()))

    return planned


def format_snapshots(results: Sequence[QueryResult], fmt: OutputFormat) -> str:
    if fmt == "json":
        return json.dumps(
            {"ok": True, "snapshots": [r.to_dict() for r in results]},
            ensure_ascii=False,
            indent=2,
        )

    sections: list[str] = []
    for item in results:
        sections.append(
            "\n".join(
                [
                    f"## Ant Fortune Data Snapshot (`{item.label}`)",
                    f"- **Retrieved at**: {item.retrieved_at}",
                    f"- **Prompt**: {item.prompt}",
                    f"- **Extraction**: `{item.extraction_method}`",
                    "",
                    item.reply.strip(),
                ]
            )
        )
    return "\n\n---\n\n".join(sections)


def format_error(error: SkillError, fmt: OutputFormat) -> str:
    if fmt == "json":
        return json.dumps({"ok": False, "error": error.to_dict()}, ensure_ascii=False, indent=2)
    lines = [f"[ant-fortune-get:{error.code}] {error.message}"]
    if error.hint:
        lines.append(f"Hint: {error.hint}")
    return "\n".join(lines)
