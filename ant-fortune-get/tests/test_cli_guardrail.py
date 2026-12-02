from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_default_cli_runs_summary_preset_and_returns_markdown_snapshot(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    seen_queries: list[QuerySpec] = []

    def fake_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        seen_queries.extend(queries)
        return [
            QueryResult(
                label=q.label,
                prompt=q.prompt,
                reply="总持仓金额：38,644.72 元\n昨日收益：+60.56 元",
                extraction_method="clipboard",
                retrieved_at="2026-12-02T18:30:00+08:00",
            )
            for q in queries
        ]

    code = run_cli([], executor=fake_executor)
    assert code == 0
    assert [q.label for q in seen_queries] == ["summary"]

    out = capsys.readouterr().out
    assert "summary" in out
    assert "38,644.72" in out
    assert "clipboard" in out
    # Nothing persisted to disk by default
    assert list(tmp_path.iterdir()) == []


def test_multiple_presets_and_custom_query_in_single_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    seen_queries: list[QuerySpec] = []

    def fake_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        seen_queries.extend(queries)
        return [
            QueryResult(
                label=q.label,
                prompt=q.prompt,
                reply=f"reply-for-{q.label}",
                extraction_method="clipboard",
                retrieved_at="2026-12-02T18:30:00+08:00",
            )
            for q in queries
        ]

    code = run_cli(
        ["--preset", "summary", "--preset", "holdings", "--query", "黄金宝昨日收益是多少", "--format", "json"],
        executor=fake_executor,
    )
    assert code == 0
    assert [q.label for q in seen_queries] == ["summary", "holdings", "custom"]
    assert seen_queries[2].prompt == "黄金宝昨日收益是多少"

    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert len(payload["snapshots"]) == 3
    assert payload["snapshots"][0]["label"] == "summary"
    assert payload["snapshots"][1]["label"] == "holdings"
    assert payload["snapshots"][2]["reply"] == "reply-for-custom"


@pytest.mark.parametrize(
    "blocked_query",
    [
        "帮我买入1000元余额宝",
        "请帮我购买500元黄金ETF",
        "确认支付这笔订单",
        "卖出我的国泰黄金ETF",
        "帮我赎回华富中证科创创业50",
        "把500元转出到银行卡",
        "修改我的基金定投金额为500",
        "Buy 1000 RMB of gold ETF",
        "Please sell my Nasdaq fund",
        "transfer 500 to my bank account",
    ],
)
def test_read_only_guardrail_blocks_transactional_queries_before_executor(
    blocked_query: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    executor_called = False

    def fake_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        nonlocal executor_called
        executor_called = True
        return []

    code = run_cli(["--query", blocked_query, "--format", "json"], executor=fake_executor)
    assert code != 0
    assert executor_called is False

    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "read_only_blocked"


@pytest.mark.parametrize(
    "allowed_query",
    [
        "查看我当前的黄金宝持仓和昨日收益",
        "分析我的基金收益和盈亏分布",
        "对比我持有的纳斯达克和标普500表现",
        "获取我当日的交易记录里的买入卖出数据",
        "查询我最近一周的基金申购和赎回明细",
        "我上个月买入黄金宝的成本价是多少",
        "Why did my gold fund drop yesterday?",
        "Show my buy and sell order history for today",
    ],
)
def test_read_only_guardrail_allows_informational_queries(
    allowed_query: str,
) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    called = False

    def fake_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        nonlocal called
        called = True
        return [
            QueryResult(
                label=q.label,
                prompt=q.prompt,
                reply="ok",
                extraction_method="clipboard",
                retrieved_at="2026-12-02T18:30:00+08:00",
            )
            for q in queries
        ]

    code = run_cli(["--query", allowed_query], executor=fake_executor)
    assert code == 0
    assert called is True


def test_out_flag_persists_snapshot_only_when_explicitly_requested(tmp_path: Path) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    out_file = tmp_path / "snapshot.md"

    def fake_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        return [
            QueryResult(
                label=q.label,
                prompt=q.prompt,
                reply="总持仓金额：38,644.72 元",
                extraction_method="clipboard",
                retrieved_at="2026-12-02T18:30:00+08:00",
            )
            for q in queries
        ]

    code = run_cli(["--preset", "summary", "--out", str(out_file)], executor=fake_executor)
    assert code == 0
    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    assert "38,644.72" in content


def test_unexpected_runtime_error_is_returned_as_structured_json_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ant_fortune_get import run_cli
    from models import QueryResult, QuerySpec

    def crashing_executor(queries: list[QuerySpec]) -> list[QueryResult]:
        raise RuntimeError("daemon disconnected")

    code = run_cli(["--preset", "summary", "--format", "json"], executor=crashing_executor)
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "ui_navigation_failed"
    assert "daemon disconnected" in payload["error"]["message"]
