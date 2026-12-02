from __future__ import annotations

import json
import re
from typing import Sequence

from models import OutputFormat, QueryResult, QuerySpec, SkillError

PRESETS: dict[str, QuerySpec] = {
    "summary": QuerySpec(
        label="summary",
        prompt="我的总资产、昨日收益和累计收益",
        input_ascii="wodezongzichan he zuorishouyi",
    ),
    "holdings": QuerySpec(
        label="holdings",
        prompt="列出我当前所有持仓明细、金额和收益率",
        input_ascii="wode suoyou chicang mingxi",
    ),
}

_TRANSACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Chinese transactional verbs and plan-mutation phrases
    re.compile(
        r"(买入|申购|加仓|建仓|卖出|赎回|清仓|减仓|转入|转出|提现|充值|转账|下单|委托|撤单|定投金额|修改定投|取消定投|暂停定投|开启定投|买进|卖掉|赎出|买\s*\d+|卖\s*\d+)",
    ),
    # English transactional verbs
    re.compile(
        r"\b(buy|purchase|sell|redeem|liquidate|transfer|withdraw|deposit|invest\s+\d+|place\s+order|cancel\s+order|modify\s+auto[\s-]?invest)\b",
        re.IGNORECASE,
    ),
)


def validate_read_only(prompt: str) -> None:
    stripped = prompt.strip()
    if not stripped:
        raise SkillError("invalid_arguments", "Query prompt must not be empty.")
    for pattern in _TRANSACTION_PATTERNS:
        match = pattern.search(stripped)
        if match:
            raise SkillError(
                "read_only_blocked",
                f"Blocked by Read-Only Guardrail: transactional intent detected ('{match.group(0)}').",
                hint="Only informational queries about assets, holdings, or returns are permitted.",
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
