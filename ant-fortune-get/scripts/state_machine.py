from __future__ import annotations

import sys
import time
import uuid
from datetime import datetime
from enum import Enum
from typing import Callable, Sequence

from cua_client import MirrorSession
from models import ExtractionMethod, QueryResult, QuerySpec, SkillError
from pinyin_convert import to_ascii_input
from vision_ocr import OcrItem, OcrResult


class ScreenState(Enum):
    CONNECTING = "connecting"
    PHONE_UNREACHABLE = "phone_unreachable"
    AUTH_REQUIRED = "auth_required"
    FORBIDDEN_TRANSACTION = "forbidden_transaction"
    MA_XIAOCAI_FRESH = "ma_xiaocai_fresh"
    MA_XIAOCAI_CHAT = "ma_xiaocai_chat"
    ANT_FORTUNE_HOME = "ant_fortune_home"
    ANT_FORTUNE_SUBPAGE = "ant_fortune_subpage"
    SPOTLIGHT = "spotlight"
    OTHER = "other"


_AUTH_MARKERS = (
    "触控 ID",
    "触控ID",
    "Touch ID",
    "输入密码",
    "使用密码",
    "解锁 iPhone",
    "解锁iPhone",
    "验证身份",
    "Authenticate",
    "Unlock iPhone",
)
_UNREACHABLE_MARKERS = (
    "已超时",
    "超时。",
    "Timed Out",
    "无法连接到",
    "未能连接",
    "Unable to Connect",
    "正在使用 iPhone",
    "正在使用iPhone",
    "iPhone 正在使用",
    "iPhone正在使用",
    "iPhone is in use",
    "再试一次",
    "Try Again",
)
_FORBIDDEN_TRANSACTION_MARKERS = (
    "确认买入",
    "立即买入",
    "确认申购",
    "买入金额",
    "确认卖出",
    "立即卖出",
    "确认赎回",
    "确认转出",
    "确认转账",
    "确认支付",
    "立即支付",
    "输入支付密码",
    "输入交易密码",
    "验证支付密码",
)
_CONNECTING_MARKERS = ("正在连接", "Connecting", "正在启动")
_STREAMING_MARKERS = ("思考中", "正在分析", "正在查询", "正在生成", "分析中", "查询中")
_COMPLETION_FOOTER_MARKERS = ("以上服务由蚂蚁", "基金销售有限公司提供")
_DEEP_ANALYSIS_MARKERS = ("深度分析",)
_CHROME_SKIP_SUBSTRINGS = (
    "蚂小财",
    "以上服务由蚂蚁",
    "基金销售有限公司提供",
    "深度分析",
    "AI陪我选",
    "AI 陪我选",
    "帮我盯",
    "持仓分析",
    "输入或按住说话",
    "输入文字",
    "部分内容由AI生成",
    "帮助与反馈",
    "换一换",
)


def detect_screen(ocr: OcrResult) -> ScreenState:
    if not ocr.items:
        return ScreenState.CONNECTING
    full = ocr.full_text()
    if any(marker in full for marker in _FORBIDDEN_TRANSACTION_MARKERS):
        return ScreenState.FORBIDDEN_TRANSACTION
    if any(marker in full for marker in _AUTH_MARKERS) and len(ocr.items) <= 12:
        return ScreenState.AUTH_REQUIRED
    if any(marker in full for marker in _UNREACHABLE_MARKERS) and len(ocr.items) <= 12:
        return ScreenState.PHONE_UNREACHABLE
    if any(marker in full for marker in _CONNECTING_MARKERS) and len(ocr.items) <= 6:
        return ScreenState.CONNECTING

    has_ma_title = any("蚂小财" in item.text and item.cy < ocr.height * 0.22 for item in ocr.items)
    has_chat_chrome = any(
        key in full
        for key in (
            "输入或按住说话",
            "输入文字",
            "部分内容由AI生成",
            "今天有什么可以帮到你",
            "以上服务由蚂蚁",
            "已完成分析",
        )
    )
    if has_ma_title and has_chat_chrome:
        if "今天有什么可以帮到你" in full:
            return ScreenState.MA_XIAOCAI_FRESH
        return ScreenState.MA_XIAOCAI_CHAT

    bottom_tabs = sum(
        1
        for item in ocr.items
        if item.cy > ocr.height * 0.88
        and any(lbl in item.text for lbl in ("基金", "股票", "自选", "社区", "我的"))
    )
    if (
        any(key in full for key in ("复盘每日持仓", "盯市场", "当前点位适合入手"))
        or bottom_tabs >= 2
        or ("基金" in full and "我的" in full and "自选" in full)
    ):
        return ScreenState.ANT_FORTUNE_HOME

    if any(key in full for key in ("帮我盯", "帮我町", "添加盯盘任务", "持仓分析", "查看完整分析")):
        return ScreenState.ANT_FORTUNE_SUBPAGE

    if any(key in full for key in ("Siri建议", "Siri 建议")):
        return ScreenState.SPOTLIGHT

    return ScreenState.OTHER


def _extract_ocr_reply(ocr: OcrResult) -> str:
    lines: list[str] = []
    min_y = ocr.height * 0.14
    max_y = ocr.height * 0.78
    for item in ocr.items:
        if item.cy < min_y or item.cy > max_y:
            continue
        text = item.text.strip()
        if not text:
            continue
        if any(skip in text for skip in _CHROME_SKIP_SUBSTRINGS):
            continue
        if "已完成分析" in text:
            continue
        lines.append(text)
    return "\n".join(lines).strip()


def _clean_reply(text: str) -> str:
    cleaned_lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    return "\n".join(cleaned_lines).strip()


class AntFortuneStateMachine:
    def __init__(
        self,
        *,
        session: MirrorSession,
        reply_timeout_s: float = 45.0,
        poll_interval_s: float = 0.7,
        debug_trace: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session
        self._reply_timeout_s = reply_timeout_s
        self._poll_interval_s = poll_interval_s
        self._debug_trace = debug_trace
        self._sleep = sleep_fn
        self._clock = clock_fn

    def _trace(self, message: str) -> None:
        if self._debug_trace:
            print(f"[ant-fortune-get] {message}", file=sys.stderr)

    def _observe(self) -> tuple[ScreenState, OcrResult]:
        """Capture OCR and enforce the hard Read-Only transaction-screen abort on every step."""
        ocr = self._session.snapshot_ocr()
        state = detect_screen(ocr)
        if state == ScreenState.FORBIDDEN_TRANSACTION:
            raise SkillError(
                "read_only_blocked",
                "Aborted immediately: detected a transactional/payment screen inside Ant Fortune.",
                hint="This skill is strictly restricted to read-only Ma Xiaocai home chat queries; close the transaction screen manually before retrying.",
            )
        return state, ocr

    def _wait_ready_screen(self) -> tuple[ScreenState, OcrResult]:
        """Stage 1 preflight: verify iPhone Mirroring can actually reach the iPhone before acting."""
        deadline = self._clock() + 15.0
        while True:
            state, ocr = self._observe()
            self._trace(f"connectivity_probe screen={state.value} items={len(ocr.items)}")
            if state == ScreenState.AUTH_REQUIRED:
                raise SkillError(
                    "auth_required",
                    "iPhone Mirroring requires authentication (Touch ID or Mac password).",
                    hint="Authenticate iPhone Mirroring once (or enable automatic authentication in Settings) and retry.",
                )
            if state == ScreenState.PHONE_UNREACHABLE:
                raise SkillError(
                    "phone_unreachable",
                    "iPhone Mirroring cannot reach your iPhone (connection timed out, phone out of range, or phone currently in use).",
                    hint="Bring your iPhone near this Mac, ensure it is locked with Wi-Fi and Bluetooth enabled, and retry.",
                )
            if state != ScreenState.CONNECTING:
                return state, ocr
            if self._clock() >= deadline:
                raise SkillError(
                    "phone_unreachable",
                    "Timed out waiting for iPhone Mirroring to connect to your iPhone.",
                    hint="Bring your iPhone near this Mac, ensure it is locked with Wi-Fi and Bluetooth enabled, and retry.",
                )
            self._sleep(0.6)

    def _go_home_screen(self) -> None:
        for menu_path in (["显示", "主屏幕"], ["View", "Home Screen"]):
            try:
                self._session.invoke_menu(menu_path)
                return
            except Exception:
                continue

    def _open_spotlight(self) -> None:
        for menu_path in (["显示", "聚焦"], ["View", "Spotlight"]):
            try:
                self._session.invoke_menu(menu_path)
                return
            except Exception:
                continue
        raise SkillError(
            "ui_navigation_failed",
            "Could not invoke Spotlight menu in iPhone Mirroring.",
        )

    def _is_ios_home_screen(self, ocr: OcrResult) -> bool:
        return any(
            "搜索" in item.text and (self._session.height * 0.78 < item.cy < self._session.height * 0.87)
            for item in ocr.items
        )

    def _back_out_unknown_screen(self, ocr: OcrResult) -> tuple[ScreenState, OcrResult]:
        """Safely back out of an unrecognized screen, returning to Home Screen if needed."""
        state = detect_screen(ocr)
        if self._is_ios_home_screen(ocr):
            return state, ocr

        for attempt in range(3):
            if self._dismiss_known_modals(ocr):
                state, ocr = self._observe()
            else:
                cancel_btn = ocr.find_first("取消", "关闭", "返回")
                if cancel_btn is not None:
                    self._trace(f"backing out via '{cancel_btn.text}' ({cancel_btn.cx:.1f}, {cancel_btn.cy:.1f})")
                    self._session.click(cancel_btn.cx, cancel_btn.cy)
                else:
                    # Alternate top-left back chevron and top-right close icon
                    bx = self._session.width * (0.085 if attempt % 2 == 0 else 0.89)
                    by = self._session.height * 0.125
                    self._trace(f"backing out of unknown screen via ({bx:.1f}, {by:.1f}) attempt={attempt + 1}")
                    self._session.click(bx, by)
                self._sleep(0.7)
                state, ocr = self._observe()

            if state in (
                ScreenState.ANT_FORTUNE_HOME,
                ScreenState.ANT_FORTUNE_SUBPAGE,
                ScreenState.MA_XIAOCAI_FRESH,
                ScreenState.MA_XIAOCAI_CHAT,
            ) or self._is_ios_home_screen(ocr):
                return state, ocr

        self._trace("unknown screen persisted; returning to iOS Home Screen")
        self._go_home_screen()
        self._sleep(0.7)
        return self._observe()

    def _dismiss_known_modals(self, ocr: OcrResult) -> bool:
        full = ocr.full_text()
        if "服务提示" in full:
            ack = ocr.find_first("我知道了", "知道了", "关闭", "同意")
            if ack is not None:
                self._trace(f"dismissing modal via button '{ack.text}'")
                self._session.click(ack.cx, ack.cy)
            else:
                self._trace("dismissing modal via top backdrop tap")
                self._session.click(self._session.width * 0.50, self._session.height * 0.18)
            self._sleep(0.6)
            return True
        skip_btn = ocr.find_first("跳过")
        if skip_btn is not None:
            self._trace("dismissing splash screen")
            self._session.click(skip_btn.cx, skip_btn.cy)
            self._sleep(0.6)
            return True
        return False

    def _open_ant_fortune_via_spotlight(self) -> tuple[ScreenState, OcrResult]:
        for spotlight_round in range(2):
            if spotlight_round > 0:
                self._trace("retrying Ant Fortune launch from iOS Home Screen")
                self._go_home_screen()
                self._sleep(0.6)
            self._open_spotlight()
            self._sleep(0.9)
            _, ocr = self._observe()
            ant_label = ocr.find_first("蚂蚁财富", "蚂蚁财", "蚁财富") if spotlight_round == 0 else None
            if ant_label is not None:
                self._trace(f"clicking 蚂蚁财富 icon above ({ant_label.cx}, {ant_label.cy})")
                self._session.click(ant_label.cx, max(40.0, ant_label.cy - (self._session.height * 0.042)))
            else:
                search_box = next(
                    (item for item in ocr.items if "搜索" in item.text and item.cy > self._session.height * 0.78),
                    None,
                )
                click_xy = (
                    (search_box.cx, search_box.cy)
                    if search_box is not None
                    else (self._session.width * 0.45, self._session.height * 0.90)
                )
                self._trace(f"focusing Spotlight search box at ({click_xy[0]:.1f}, {click_xy[1]:.1f}) and typing mayicaifu")
                self._session.type_ascii_keys("mayicaifu", click_before=click_xy, press_return=False)
                self._sleep(1.1)
                _, ocr = self._observe()
                ant_label = ocr.find_first("蚂蚁财富", "蚂蚁财", "蚁财富")
                if ant_label is not None:
                    # In Spotlight "最佳搜索结果", the icon sits directly above the label (same as Siri Suggestions)
                    tap_y = (
                        max(40.0, ant_label.cy - (self._session.height * 0.042))
                        if ant_label.cy < self._session.height * 0.45
                        else ant_label.cy
                    )
                    self._trace(f"clicking Spotlight result 蚂蚁财富 at ({ant_label.cx:.1f}, {tap_y:.1f})")
                    self._session.click(ant_label.cx, tap_y)
                else:
                    self._session.press_key("return")

            for _ in range(5):
                self._sleep(0.8)
                state, ocr = self._observe()
                if self._dismiss_known_modals(ocr):
                    continue
                if state in (
                    ScreenState.ANT_FORTUNE_HOME,
                    ScreenState.ANT_FORTUNE_SUBPAGE,
                    ScreenState.MA_XIAOCAI_FRESH,
                    ScreenState.MA_XIAOCAI_CHAT,
                ):
                    return state, ocr
            if state == ScreenState.OTHER and not self._is_ios_home_screen(ocr):
                state, ocr = self._back_out_unknown_screen(ocr)
                if state in (
                    ScreenState.ANT_FORTUNE_HOME,
                    ScreenState.ANT_FORTUNE_SUBPAGE,
                    ScreenState.MA_XIAOCAI_FRESH,
                    ScreenState.MA_XIAOCAI_CHAT,
                ):
                    return state, ocr

        raise SkillError(
            "app_not_found",
            "Could not reach Ant Fortune after launching via iPhone Mirroring Spotlight.",
            hint="Confirm Ant Fortune (蚂蚁财富) is installed on your iPhone.",
        )

    def _find_bottom_tab(self, ocr: OcrResult) -> OcrItem | None:
        candidates = [
            item
            for item in ocr.items
            if item.cy > self._session.height * 0.90
            and any(lbl in item.text for lbl in ("基金", "股票", "自选", "社区", "我的"))
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.cy)

    def _close_ma_xiaocai_chat(self, ocr: OcrResult) -> tuple[ScreenState, OcrResult]:
        ma_title = ocr.find_first("蚂小财")
        close_y = ma_title.cy if ma_title is not None else self._session.height * 0.155
        self._trace(f"closing current Ma Xiaocai chat via ({self._session.width * 0.875:.1f}, {close_y:.1f})")
        self._session.click(self._session.width * 0.875, close_y)
        self._sleep(0.8)
        return self._observe()

    def _settle_fresh_chat(self, ocr: OcrResult) -> OcrResult:
        """Wait for Ma Xiaocai's entry animation to finish so the input bar rests at its stable position."""
        if "输入文字" in ocr.full_text() and "输入或按住说话" not in ocr.full_text():
            self._trace("waiting for Ma Xiaocai entry animation to settle")
            self._sleep(0.9)
            _, ocr = self._observe()
        return ocr

    def _open_fresh_ma_xiaocai(self, state: ScreenState, ocr: OcrResult) -> OcrResult:
        if state == ScreenState.MA_XIAOCAI_FRESH:
            return self._settle_fresh_chat(ocr)

        if state == ScreenState.MA_XIAOCAI_CHAT:
            state, ocr = self._close_ma_xiaocai_chat(ocr)
            if state == ScreenState.MA_XIAOCAI_FRESH:
                return self._settle_fresh_chat(ocr)

        if state == ScreenState.OTHER:
            state, ocr = self._back_out_unknown_screen(ocr)
            if state == ScreenState.MA_XIAOCAI_FRESH:
                return self._settle_fresh_chat(ocr)
            if state == ScreenState.OTHER or state == ScreenState.SPOTLIGHT:
                state, ocr = self._open_ant_fortune_via_spotlight()
                if state == ScreenState.MA_XIAOCAI_FRESH:
                    return self._settle_fresh_chat(ocr)
                if state == ScreenState.MA_XIAOCAI_CHAT:
                    state, ocr = self._close_ma_xiaocai_chat(ocr)
                    if state == ScreenState.MA_XIAOCAI_FRESH:
                        return self._settle_fresh_chat(ocr)

        if state == ScreenState.ANT_FORTUNE_SUBPAGE:
            for attempt in range(3):
                title_item = ocr.find_first("帮我盯", "帮我町", "持仓分析", "全部持仓")
                close_y = title_item.cy if title_item is not None else self._session.height * 0.163
                close_x = self._session.width * (0.885 if attempt % 2 == 0 else 0.085)
                self._trace(f"exiting Ant Fortune subpage via ({close_x:.1f}, {close_y:.1f})")
                self._session.click(close_x, close_y)
                self._sleep(0.8)
                state, ocr = self._observe()
                if self._dismiss_known_modals(ocr):
                    state, ocr = self._observe()
                if state in (
                    ScreenState.ANT_FORTUNE_HOME,
                    ScreenState.MA_XIAOCAI_FRESH,
                    ScreenState.MA_XIAOCAI_CHAT,
                ):
                    break
            if state == ScreenState.MA_XIAOCAI_FRESH:
                return self._settle_fresh_chat(ocr)
            if state == ScreenState.MA_XIAOCAI_CHAT:
                state, ocr = self._close_ma_xiaocai_chat(ocr)
                if state == ScreenState.MA_XIAOCAI_FRESH:
                    return self._settle_fresh_chat(ocr)

        for _ in range(2):
            if state != ScreenState.ANT_FORTUNE_HOME:
                break
            tab_item = self._find_bottom_tab(ocr)
            if "盯市场" not in ocr.full_text() and "复盘每日持仓" not in ocr.full_text():
                tab_y = tab_item.cy if tab_item is not None else self._session.height * 0.94
                self._trace(f"switching to bottom-left Ma Xiaocai home tab at y={tab_y:.1f}")
                self._session.click(self._session.width * 0.11, tab_y)
                self._sleep(0.7)
                state, ocr = self._observe()
                tab_item = self._find_bottom_tab(ocr) or tab_item

            if tab_item is not None:
                pill_y = tab_item.cy - self._session.height * 0.082
                pill_text = next(
                    (
                        item
                        for item in ocr.items
                        if (tab_item.cy - self._session.height * 0.105)
                        < item.cy
                        < (tab_item.cy - self._session.height * 0.05)
                        and item.cx < self._session.width * 0.72
                        and not any(bad in item.text for bad in ("帮我盯", "帮我町", "限免"))
                    ),
                    None,
                )
                target_x = pill_text.cx if pill_text is not None else self._session.width * 0.35
                target_y = pill_text.cy if pill_text is not None else pill_y
            else:
                target_x = self._session.width * 0.35
                target_y = self._session.height * 0.865

            self._trace(f"clicking Ant Fortune home prompt pill at ({target_x:.1f}, {target_y:.1f})")
            self._session.click(target_x, target_y)
            for _ in range(6):
                self._sleep(0.6)
                state, ocr = self._observe()
                if self._dismiss_known_modals(ocr):
                    continue
                if state == ScreenState.MA_XIAOCAI_FRESH:
                    return self._settle_fresh_chat(ocr)
                if state == ScreenState.MA_XIAOCAI_CHAT:
                    # Avoid stale conversation history contaminating the new reply
                    state, ocr = self._close_ma_xiaocai_chat(ocr)
                    break

        raise SkillError(
            "ui_navigation_failed",
            f"Unable to navigate into a fresh Ma Xiaocai chat from screen state '{state.value}'.",
        )

    def _find_chat_input_draft(self, ocr: OcrResult) -> OcrItem | None:
        """Locate the bottom-most unsent ASCII Pinyin draft line inside the chat input box."""
        chips = ocr.find_first("AI 陪我选", "AI陪我选", "帮我盯", "持仓分析")
        disclaimer = ocr.find_first("部分内容由AI生成", "不构成投资建议")
        low_y = chips.cy + self._session.height * 0.025 if chips is not None else self._session.height * 0.87
        high_y = (
            disclaimer.cy - self._session.height * 0.015
            if disclaimer is not None
            else self._session.height * 0.945
        )
        matches = [
            item
            for item in ocr.items
            if low_y < item.cy < high_y
            and item.text.strip()
            and not any(ph in item.text for ph in ("输入", "按住", "说话"))
            and sum(1 for ch in item.text if ch.isascii() and ch.islower()) >= 4
        ]
        if not matches:
            return None
        return max(matches, key=lambda item: item.cy)

    def _submit_query(self, query: QuerySpec, ocr: OcrResult) -> None:
        ascii_prompt = to_ascii_input(query.prompt)
        if not ascii_prompt:
            raise SkillError("invalid_arguments", "Prompt could not be converted to ASCII input.")

        clear_backspaces = 0
        input_item = ocr.find_first("输入或按住说话", "输入文字")
        if input_item is not None and input_item.cy > self._session.height * 0.78:
            input_xy = (input_item.cx, input_item.cy)
            send_y = input_item.cy
        else:
            draft = self._find_chat_input_draft(ocr)
            if draft is not None:
                input_xy = (self._session.width * 0.72, draft.cy)
                clear_backspaces = min(60, len(draft.text.strip()) + 12)
                send_y = draft.cy
                self._trace(f"clearing stale draft ({clear_backspaces} backspaces) before typing")
            else:
                input_xy = (self._session.width * 0.36, self._session.height * 0.907)
                send_y = self._session.height * 0.907

        send_focused_xy = (self._session.width * 0.884, send_y)
        self._trace(
            f"submitting ascii prompt ({len(ascii_prompt)} chars) "
            f"input=({input_xy[0]:.1f},{input_xy[1]:.1f}) send=({send_focused_xy[0]:.1f},{send_focused_xy[1]:.1f})"
        )
        self._session.type_ascii_keys(
            ascii_prompt,
            click_before=input_xy,
            click_after=send_focused_xy,
            clear_backspaces=clear_backspaces,
        )

    def _scroll_reply_to_bottom(self, ocr: OcrResult, attempt: int) -> None:
        down_arrow = next(
            (
                item
                for item in ocr.items
                if any(ch in item.text for ch in ("↓", "⬇"))
                and self._session.height * 0.68 < item.cy < self._session.height * 0.88
            ),
            None,
        )
        if down_arrow is not None:
            tx = self._session.width * 0.50
            self._trace(f"clicking OCR-detected ↓ button at ({tx:.1f}, {down_arrow.cy:.1f})")
            self._session.click(tx, down_arrow.cy)
            return

        if attempt == 0:
            chips = ocr.find_first("AI 陪我选", "AI陪我选", "帮我盯", "持仓分析")
            scroll_y = (
                chips.cy - self._session.height * 0.052
                if chips is not None
                else self._session.height * 0.79
            )
            self._trace(f"clicking scroll-to-bottom button at y={scroll_y:.1f}")
            self._session.click(self._session.width * 0.50, scroll_y)
            return

        if attempt in (1, 2):
            self._trace(f"wheel-scrolling down to reveal reply footer (attempt={attempt})")
            self._session.scroll(self._session.width * 0.50, self._session.height * 0.50, "down", 14)
            return

        self._trace(f"swiping up to reveal reply footer (attempt={attempt})")
        self._session.drag(
            self._session.width * 0.50,
            self._session.height * 0.68,
            self._session.width * 0.50,
            self._session.height * 0.24,
        )

    def _wait_for_reply_completion(self, query: QuerySpec) -> OcrResult:
        deadline = self._clock() + self._reply_timeout_s
        last_text = ""
        stable_polls = 0
        scroll_attempts = 0
        send_retries = 0
        resubmit_retries = 0
        welcome_polls = 0
        saw_analysis_done = False

        while self._clock() < deadline:
            _, ocr = self._observe()
            full = ocr.full_text()

            if self._dismiss_known_modals(ocr):
                continue

            on_welcome = "今天有什么可以帮到你" in full
            if on_welcome:
                welcome_polls += 1
                draft = self._find_chat_input_draft(ocr)
                if send_retries < 2 and draft is not None:
                    send_retries += 1
                    self._trace(f"prompt visible in input bar at y={draft.cy:.1f}; clicking send")
                    self._session.click(self._session.width * 0.884, draft.cy)
                elif welcome_polls >= 2 and resubmit_retries < 1:
                    resubmit_retries += 1
                    welcome_polls = 0
                    self._trace("input remained empty on welcome screen; resubmitting prompt once")
                    self._submit_query(query, ocr)
                else:
                    self._trace("still on welcome screen; waiting for chat transition")
                self._sleep(max(self._poll_interval_s, 0.7))
                continue

            has_footer = any(m in full for m in _COMPLETION_FOOTER_MARKERS) or any(
                m in full for m in _DEEP_ANALYSIS_MARKERS
            )
            if has_footer:
                self._trace("reply completion footer detected")
                return ocr

            is_streaming = any(m in full for m in _STREAMING_MARKERS)
            has_analysis_done = "已完成分析" in full
            if not has_analysis_done and not is_streaming and send_retries < 2:
                unsent_draft = self._find_chat_input_draft(ocr)
                if unsent_draft is not None:
                    send_retries += 1
                    self._trace(f"unsent prompt visible in input bar at y={unsent_draft.cy:.1f}; clicking send")
                    self._session.click(self._session.width * 0.884, unsent_draft.cy)
                    self._sleep(max(self._poll_interval_s, 0.7))
                    continue
            if has_analysis_done and not saw_analysis_done:
                saw_analysis_done = True
                scroll_attempts = 0
            body = _extract_ocr_reply(ocr)
            self._trace(
                f"poll win={self._session.width}x{self._session.height} "
                f"streaming={is_streaming} analysis_done={has_analysis_done} body_len={len(body)} stable={stable_polls}"
            )

            if body and body == last_text and not is_streaming:
                stable_polls += 1
            else:
                stable_polls = 0
                last_text = body

            min_stable = 1 if (has_analysis_done or len(body) >= 60) else 3
            if stable_polls >= min_stable and len(body) >= 20 and not is_streaming and scroll_attempts < 4:
                self._scroll_reply_to_bottom(ocr, scroll_attempts)
                scroll_attempts += 1
                stable_polls = 0
                self._sleep(max(self._poll_interval_s, 0.7))
                continue

            if scroll_attempts >= 4 and stable_polls >= 1 and body:
                self._trace("reply stabilized without explicit footer; proceeding with extraction")
                return ocr

            self._sleep(self._poll_interval_s)

        raise SkillError(
            "reply_timeout",
            f"Timed out after {self._reply_timeout_s:.0f}s waiting for Ma Xiaocai to finish replying.",
        )

    def _extract_reply(self, ocr: OcrResult) -> tuple[str, ExtractionMethod]:
        deep_item = ocr.find_first(*_DEEP_ANALYSIS_MARKERS)
        footer_item = ocr.find_first(*_COMPLETION_FOOTER_MARKERS)

        copy_y: float | None = None
        if deep_item is not None:
            copy_y = deep_item.cy
        elif footer_item is not None:
            copy_y = footer_item.cy + (self._session.height * 0.0422)

        # If the copy row sits too close to the bottom chip bar, swipe up slightly so it is fully clickable
        if copy_y is not None and copy_y > self._session.height * 0.72:
            self._trace(f"copy row near bottom (y={copy_y:.1f}); swiping up slightly to expose icon")
            self._session.drag(
                self._session.width * 0.50,
                self._session.height * 0.65,
                self._session.width * 0.50,
                self._session.height * 0.42,
            )
            self._sleep(0.5)
            _, refreshed = self._observe()
            deep_item = refreshed.find_first(*_DEEP_ANALYSIS_MARKERS)
            footer_item = refreshed.find_first(*_COMPLETION_FOOTER_MARKERS)
            if deep_item is not None:
                copy_y = deep_item.cy
                ocr = refreshed
            elif footer_item is not None:
                copy_y = footer_item.cy + (self._session.height * 0.0422)
                ocr = refreshed

        if copy_y is not None:
            copy_x = self._session.width * 0.175
            sentinel = f"__AFG_SENTINEL_{uuid.uuid4().hex}__"
            for attempt in range(2):
                self._session.write_clipboard(sentinel)
                self._sleep(0.15)
                self._trace(f"clicking copy icon at ({copy_x:.1f}, {copy_y:.1f}) attempt={attempt + 1}")
                self._session.click(copy_x, copy_y)
                for _ in range(10):
                    self._sleep(0.25)
                    clip = self._session.read_clipboard().strip()
                    if clip and clip != sentinel:
                        return _clean_reply(clip), "clipboard"

        ocr_text = _extract_ocr_reply(ocr)
        if not ocr_text:
            raise SkillError(
                "ui_navigation_failed",
                "Ma Xiaocai reply could not be extracted via clipboard or OCR.",
            )
        return _clean_reply(ocr_text), "ocr_fallback"

    def run_queries(self, queries: Sequence[QuerySpec]) -> list[QueryResult]:
        state, ocr = self._wait_ready_screen()
        if self._dismiss_known_modals(ocr):
            state, ocr = self._observe()
        if state not in (
            ScreenState.ANT_FORTUNE_HOME,
            ScreenState.ANT_FORTUNE_SUBPAGE,
            ScreenState.MA_XIAOCAI_FRESH,
            ScreenState.MA_XIAOCAI_CHAT,
        ):
            state, ocr = self._open_ant_fortune_via_spotlight()

        results: list[QueryResult] = []
        for idx, query in enumerate(queries):
            if idx > 0:
                state, ocr = self._observe()
            chat_ocr = self._open_fresh_ma_xiaocai(state, ocr)
            self._submit_query(query, chat_ocr)
            self._sleep(min(0.8, self._poll_interval_s))
            done_ocr = self._wait_for_reply_completion(query)
            reply_text, method = self._extract_reply(done_ocr)
            results.append(
                QueryResult(
                    prompt=query.prompt,
                    reply=reply_text,
                    extraction_method=method,
                    retrieved_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                )
            )
            state = ScreenState.MA_XIAOCAI_CHAT
            ocr = done_ocr

        return results
