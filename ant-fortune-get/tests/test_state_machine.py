from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from models import QuerySpec, SkillError
from vision_ocr import OcrItem, OcrResult


def _ocr(*entries: tuple[str, float, float]) -> OcrResult:
    items = [
        OcrItem(text=t, confidence=1.0, x=cx - 30, y=cy - 9, width=60, height=18, cx=cx, cy=cy)
        for t, cx, cy in entries
    ]
    return OcrResult(width=388, height=853, items=items)


class ScriptedMirrorSession:
    def __init__(
        self,
        ocr_frames: list[OcrResult],
        *,
        copy_returns: list[str] | None = None,
    ) -> None:
        self.session_id = "test-session"
        self.pid = 4242
        self.window_id = 7001
        self.width = 388
        self.height = 853
        self._frames = list(ocr_frames)
        self._copy_returns = list(copy_returns or [])
        self._clipboard = ""
        self.events: list[tuple[str, Any]] = []

    def snapshot_ocr(self) -> OcrResult:
        self.events.append(("snapshot_ocr", None))
        if len(self._frames) > 1:
            return self._frames.pop(0)
        return self._frames[0]

    def click(self, x: float, y: float) -> dict[str, Any]:
        self.events.append(("click", (round(x, 1), round(y, 1))))
        # Simulate copy icon click populating Universal Clipboard when copy_returns provided
        if x < 100 and 200 < y < 700 and self._copy_returns:
            next_val = self._copy_returns.pop(0)
            if next_val:
                self._clipboard = next_val
        return {"ok": True}

    def invoke_menu(self, path: list[str]) -> dict[str, Any]:
        self.events.append(("invoke_menu", path))
        return {"ok": True}

    def scroll(self, x: float, y: float, direction: str, amount: int = 10) -> dict[str, Any]:
        self.events.append(("scroll", (x, y, direction, amount)))
        return {"ok": True}

    def drag(self, from_x: float, from_y: float, to_x: float, to_y: float) -> dict[str, Any]:
        self.events.append(("drag", (round(from_x, 1), round(from_y, 1), round(to_x, 1), round(to_y, 1))))
        return {"ok": True}

    def press_key(self, key: str) -> dict[str, Any]:
        self.events.append(("press_key", key))
        return {"ok": True}

    def type_ascii_keys(
        self,
        ascii_text: str,
        *,
        click_before: tuple[float, float] | None = None,
        click_after: tuple[float, float] | None = None,
        clear_backspaces: int = 0,
        press_return: bool = False,
    ) -> dict[str, Any]:
        self.events.append(("type_ascii_keys", ascii_text))
        return {"ok": True}

    def read_clipboard(self) -> str:
        return self._clipboard

    def write_clipboard(self, text: str) -> None:
        self._clipboard = text
        self.events.append(("write_clipboard", text))


def test_pinyin_converter_handles_chinese_and_english() -> None:
    from pinyin_convert import to_ascii_input

    result = to_ascii_input("黄金宝昨日收益是多少？")
    assert "huang" in result
    assert "jin" in result
    assert "shou" in result
    assert all(ch.isascii() for ch in result)

    mixed = to_ascii_input("QDII 纳斯达克100 收益率")
    assert "qdii" in mixed.lower()
    assert "100" in mixed


def test_state_machine_happy_path_navigates_and_copies_full_reply() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # 1. Initial iPhone Home screen
        _ocr(("电池", 194, 460), ("搜索", 194, 697)),
        # 2. After Spotlight menu: Siri Suggestions shows 蚂蚁财富
        _ocr(("Siri建议", 50, 114), ("蚂蚁财富", 68, 215), ("搜索", 100, 785)),
        # 3. Ant Fortune home screen
        _ocr(("复盘每日持仓", 90, 460), ("当前点位适合入手这只基金么?", 155, 734), ("基金", 100, 810), ("我的", 345, 810)),
        # 4. Ma Xiaocai fresh chat screen
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # 5. Right after submitting prompt: streaming in progress
        _ocr(("蚂小财", 95, 114), ("正在分析您的持仓", 150, 200), ("输入或按住说话…", 130, 773)),
        # 6. Completed analysis near top (stabilizes with embedded ↓ icon, triggers centered ↓ click)
        _ocr(
            ("蚂小财", 95, 114),
            ("已完成分析，查询2个数据源", 130, 151),
            ("总持仓金额：38,644.72元，昨日收益+60.56元", 180, 298),
            ("相出↓红利", 180, 680),
        ),
        _ocr(
            ("蚂小财", 95, 114),
            ("已完成分析，查询2个数据源", 130, 151),
            ("总持仓金额：38,644.72元，昨日收益+60.56元", 180, 298),
            ("相出↓红利", 180, 680),
        ),
        # 7. After scroll-to-bottom: completion footer & 深度分析 aligned with copy button
        _ocr(
            ("蚂小财", 95, 114),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
            ("输入或按住说话…", 130, 773),
        ),
    ]
    full_md = "总持仓金额：38,644.72 元\n昨日收益：+60.56 元"
    session = ScriptedMirrorSession(frames, copy_returns=[full_md])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=10.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert len(results) == 1
    assert results[0].extraction_method == "clipboard"
    assert results[0].reply == full_md
    assert ("click", (194.0, 680.0)) in session.events
    assert any(ev[0] == "invoke_menu" and ev[1] == ["显示", "聚焦"] for ev in session.events)


def test_state_machine_raises_auth_required_without_clicking_through() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [_ocr(("使用触控 ID 或密码解锁 iPhone 镜像", 194, 420))]
    session = ScriptedMirrorSession(frames)
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(SkillError) as exc_info:
        machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert exc_info.value.code == "auth_required"
    assert not any(ev[0] == "click" for ev in session.events)


def test_state_machine_falls_back_to_ocr_when_copy_clipboard_stays_sentinel() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Already on Ma Xiaocai fresh chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # After submit: reply already finished on screen
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("昨日收益：+60.56元", 120, 335),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
            ("输入或按住说话…", 130, 773),
        ),
    ]
    # Copy click never updates clipboard (empty copy_returns)
    session = ScriptedMirrorSession(frames, copy_returns=[])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert len(results) == 1
    assert results[0].extraction_method == "ocr_fallback"
    assert "38,644.72" in results[0].reply
    assert "以上服务由蚂蚁" not in results[0].reply


@pytest.mark.parametrize(
    "tx_frame",
    [
        _ocr(("确认买入", 194, 720), ("买入金额", 120, 320)),
        _ocr(("确认赎回", 194, 720), ("国泰黄金ETF", 150, 260)),
        _ocr(("输入支付密码", 194, 380)),
    ],
)
def test_state_machine_hard_aborts_on_forbidden_transaction_screen(tx_frame: OcrResult) -> None:
    from state_machine import AntFortuneStateMachine

    session = ScriptedMirrorSession([tx_frame])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(SkillError) as exc_info:
        machine.run_queries(
            [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan")]
        )
    assert exc_info.value.code == "read_only_blocked"
    assert not any(ev[0] in ("click", "invoke_menu", "type_ascii_keys", "press_key") for ev in session.events)


@pytest.mark.parametrize(
    "unreachable_frame",
    [
        _ocr(("已超时", 194, 380), ("iPhone 镜像连接", 194, 410), ("超时。", 194, 430), ("连接", 194, 470)),
        _ocr(("无法连接到 iPhone 15", 194, 410), ("再试一次", 194, 470)),
        _ocr(("iPhone 正在使用中", 194, 410)),
    ],
)
def test_state_machine_fails_fast_with_phone_unreachable_when_mirroring_cannot_reach_phone(
    unreachable_frame: OcrResult,
) -> None:
    from state_machine import AntFortuneStateMachine

    session = ScriptedMirrorSession([unreachable_frame])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(SkillError) as exc_info:
        machine.run_queries(
            [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan")]
        )
    assert exc_info.value.code == "phone_unreachable"
    # Must abort immediately without clicking or invoking Spotlight
    assert not any(ev[0] in ("click", "invoke_menu", "type_ascii_keys") for ev in session.events)


def test_state_machine_raises_reply_timeout_when_streaming_never_finishes() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        _ocr(("蚂小财", 95, 114), ("正在分析您的持仓", 150, 200), ("输入或按住说话…", 130, 773)),
    ]
    session = ScriptedMirrorSession(frames)
    ticks = iter([0.0, 1.0, 2.0, 6.0])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
        clock_fn=lambda: next(ticks, 10.0),
    )

    with pytest.raises(SkillError) as exc_info:
        machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert exc_info.value.code == "reply_timeout"


def test_state_machine_resets_stale_chat_entered_from_home_before_asking() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Ant Fortune home
        _ocr(("复盘每日持仓", 90, 460), ("基金", 100, 810), ("我的", 345, 810)),
        # Clicking prompt pill opens stale chat with old footer -> must close & reopen fresh
        _ocr(
            ("蚂小财", 95, 114),
            ("旧对话内容", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
        ),
        # After closing stale chat -> back on Ant Fortune home
        _ocr(("复盘每日持仓", 90, 460), ("基金", 100, 810), ("我的", 345, 810)),
        # Second click opens fresh Ma Xiaocai chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # New reply completes
        _ocr(
            ("蚂小财", 95, 114),
            ("新对话结果", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["干净新对话结果"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert results[0].reply == "干净新对话结果"


def test_state_machine_clicks_send_on_noisy_ocr_prompt_text() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Initial fresh chat
        _ocr(
            ("蚂小财", 127, 170),
            ("今天有什么可以帮到你？", 225, 564),
            ("帮我盯", 235, 939),
            ("输入或按住说话…", 180, 1008),
            ("部分内容由AI生成", 251, 1061),
        ),
        # Poll 1: OCR introduced a dot in typed text ("Wo.dezongzichan...") on welcome screen
        _ocr(
            ("蚂小财", 127, 170),
            ("今天有什么可以帮到你？", 225, 564),
            ("帮我盯", 235, 939),
            ("Wo.dezongzichan he zuorishouyi", 222, 1008.6),
            ("部分内容由AI生成", 251, 1061),
        ),
        # Poll 2: reply completed
        _ocr(
            ("蚂小财", 127, 170),
            ("总持仓金额：38,644.72元", 200, 350),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 250, 620),
            ("深度分析", 410, 668),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["精准点发送后的完整汇总"])
    session.width = 502
    session.height = 1112
    for idx, frame in enumerate(frames):
        frames[idx] = OcrResult(width=502, height=1112, items=frame.items)

    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries(
        [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan he zuorishouyi")]
    )
    assert results[0].reply == "精准点发送后的完整汇总"
    # Verify send button was clicked at the exact y-row of the typed text (1008.6)
    assert any(
        ev[0] == "click" and ev[1][0] > 420 and abs(ev[1][1] - 1008.6) < 2.0
        for ev in session.events
    )


def test_state_machine_escapes_subpage_back_to_ant_fortune_home() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Stuck on 帮我盯 subpage inside Ant Fortune
        _ocr(("帮我盯", 80, 200), ("添加盯盘任务", 331, 857)),
        # After clicking top-left back button -> Ant Fortune home
        _ocr(("复盘每日持仓", 90, 460), ("当前点位适合入手这只基金么?", 155, 734), ("基金", 100, 810), ("我的", 345, 810)),
        # Fresh Ma Xiaocai chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # Reply done
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["子页面返回后成功获取"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries(
        [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan")]
    )
    assert results[0].reply == "子页面返回后成功获取"
    assert not any(ev[0] == "invoke_menu" for ev in session.events)


def test_state_machine_dismisses_service_tip_modal_over_ma_xiaocai() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Ant Fortune opens with half-sheet 服务提示 modal still visible over 蚂小财 header
        _ocr(("蚂小财", 95, 114), ("服务提示", 194, 300), ("我知道了", 194, 720)),
        # After dismissing modal -> fresh Ma Xiaocai chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # Reply done
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["弹窗关闭后正常回复"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries(
        [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan")]
    )
    assert results[0].reply == "弹窗关闭后正常回复"
    assert ("click", (194.0, 720.0)) in session.events


def test_state_machine_does_not_treat_welcome_screen_as_completed_reply() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Initial fresh chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # Poll 1..2: still on welcome screen with unsent prompt in input bar -> should click unfocused send, NOT scroll-to-bottom
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("wodezongzichan", 120, 773)),
        # Poll 3: streaming reply started
        _ocr(("蚂小财", 95, 114), ("正在分析您的资产", 150, 200), ("输入或按住说话…", 130, 773)),
        # Poll 4: completed reply with footer
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["完整汇总回复"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries(
        [QuerySpec(label="summary", prompt="总资产", input_ascii="wodezongzichan")]
    )
    assert results[0].reply == "完整汇总回复"
    assert results[0].extraction_method == "clipboard"


def test_state_machine_waits_through_blank_connecting_frames() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # 1. Connecting text
        _ocr(("正在连接", 194, 420)),
        # 2. Blank video transition frame (0 OCR items) must still be treated as connecting
        _ocr(),
        # 3. Actual connected screen: already on Ma Xiaocai fresh chat
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # 4. Reply done
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
            ("输入或按住说话…", 130, 773),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["Connected after blank frame"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries([QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan")])
    assert results[0].reply == "Connected after blank frame"
    assert not any(ev[0] == "invoke_menu" for ev in session.events)


def test_state_machine_reuses_session_for_multiple_queries() -> None:
    from state_machine import AntFortuneStateMachine

    frames = [
        # Query 1 starts on fresh Ma Xiaocai
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # Query 1 reply done
        _ocr(
            ("蚂小财", 95, 114),
            ("总持仓金额：38,644.72元", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
            ("输入或按住说话…", 130, 773),
        ),
        # Before Query 2: close X clicked -> back to Ant Fortune home -> open fresh Ma Xiaocai
        _ocr(("复盘每日持仓", 90, 460), ("当前点位适合入手这只基金么?", 155, 734), ("基金", 100, 810), ("我的", 345, 810)),
        _ocr(("蚂小财", 95, 114), ("今天有什么可以帮到你?", 170, 490), ("输入或按住说话…", 130, 773)),
        # Query 2 reply done
        _ocr(
            ("蚂小财", 95, 114),
            ("持仓明细如下", 120, 298),
            ("以上服务由蚂蚁（杭州）基金销售有限公司提供", 211, 465),
            ("深度分析", 322, 501),
            ("输入或按住说话…", 130, 773),
        ),
    ]
    session = ScriptedMirrorSession(frames, copy_returns=["Summary reply", "Holdings reply"])
    machine = AntFortuneStateMachine(
        session=session,  # type: ignore[arg-type]
        reply_timeout_s=5.0,
        poll_interval_s=0.0,
        sleep_fn=lambda _: None,
    )

    results = machine.run_queries(
        [
            QuerySpec(label="summary", prompt="总资产", input_ascii="zongzichan"),
            QuerySpec(label="holdings", prompt="持仓", input_ascii="chicang"),
        ]
    )
    assert [r.reply for r in results] == ["Summary reply", "Holdings reply"]
    # Never needed to re-invoke Spotlight for the second query
    assert not any(ev[0] == "invoke_menu" for ev in session.events)
