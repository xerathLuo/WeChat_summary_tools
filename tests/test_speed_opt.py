# -*- coding: utf-8 -*-
"""读取提速优化（直读 UIA 极速解析 / 智能滚动 / 内存增量缓存）离线测试。

不接触真实微信，不移动真实光标，全部使用模拟 UIA 树与模拟会话。
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:  # pragma: no cover
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import wechat_summary as core  # noqa: E402

core.USE_GLOBAL_MOUSE_EVENTS = False

FAILED = []


def check(label: str, condition: bool, extra: object = "") -> None:
    mark = "  PASS  " if condition else "  FAIL  "
    tail = ("   -> " + repr(extra)) if (extra != "" and not condition) else ""
    print(mark + label + tail)
    if not condition:
        FAILED.append(label)


def rect(l: int, t: int, r: int, b: int):
    return SimpleNamespace(left=l, top=t, right=r, bottom=b)


class MockUiaNode:
    def __init__(self, control_type: str, class_name: str, name: str, bounds, children=None):
        self.ControlTypeName = control_type
        self.ClassName = class_name
        self.Name = name
        self.BoundingRectangle = bounds
        self._children = list(children or [])

    def GetChildren(self):
        return list(self._children)


class FakeMsg:
    def __init__(self, attr: str, mtype: str, content: str, sender: str = "", time_val=None):
        self.attr = attr
        self.type = mtype
        self.content = content
        self.sender = sender
        self.time = time_val


def make_uia_item(msg: FakeMsg, layout: str = "avatar_button", broken_sender: bool = False) -> MockUiaNode:
    """把 FakeMsg 渲染成逼真的微信 4.x mmui::RecyclerListView 子项。"""
    if msg.attr == "system":
        return MockUiaNode(
            "ListItemControl",
            "mmui::ChatItemView",
            msg.content,
            rect(0, 0, 600, 30),
            children=[MockUiaNode("TextControl", "mmui::TextView", msg.content, rect(220, 4, 380, 26))],
        )

    is_self = msg.attr == "self"
    avatar_rect = rect(540, 10, 580, 50) if is_self else rect(20, 10, 60, 50)
    bubble_rect = rect(300, 15, 530, 55) if is_self else rect(70, 25, 360, 65)
    cls = "mmui::ChatImageItemView" if msg.type == "image" else "mmui::ChatTextItemView"
    item_name = "" if (msg.type == "image" and msg.content == "[图片]") else msg.content

    if broken_sender and not is_self:
        # 故意构造无法提取好友发言人的控件，触发该屏回退 GetAllMessage
        return MockUiaNode(
            "ListItemControl",
            cls,
            msg.content,
            rect(0, 0, 600, 70),
            children=[MockUiaNode("ButtonControl", "mmui::Avatar", "", avatar_rect)],
        )

    if layout == "first_text" and not is_self:
        children = [
            MockUiaNode("ButtonControl", "mmui::Avatar", "", avatar_rect),
            MockUiaNode("TextControl", "mmui::Nickname", msg.sender, rect(70, 4, 180, 22)),
            MockUiaNode("TextControl", "mmui::Bubble", msg.content, bubble_rect),
        ]
    else:
        avatar_name = msg.sender if not is_self else (msg.sender or "Me")
        children = [
            MockUiaNode("ButtonControl", "mmui::Avatar", avatar_name, avatar_rect),
            MockUiaNode("TextControl", "mmui::Bubble", msg.content, bubble_rect),
        ]
    return MockUiaNode("ListItemControl", cls, item_name, rect(0, 0, 600, 70), children=children)


class RichMockWx:
    def __init__(self, log, viewport=10, step_size=6):
        self.log = list(log)
        self.viewport = viewport
        self.step_size = step_size
        self.pos = len(self.log)
        self.reads = 0
        self.nickname = "Me"

    def current_window(self):
        start = max(0, self.pos - self.viewport)
        return self.log[start : self.pos]

    def GetAllMessage(self):
        self.reads += 1
        return list(self.current_window())

    def move_up(self, delta: int):
        self.pos = max(self.viewport, self.pos - delta)

    def move_down(self, delta: int):
        self.pos = min(len(self.log), self.pos + delta)


class RichMockList:
    BoundingRectangle = rect(0, 0, 600, 800)

    def __init__(
        self,
        wx: RichMockWx,
        *,
        layout: str = "avatar_button",
        scroll_pattern_works: bool = False,
        pageup_works: bool = True,
        wheel_works: bool = True,
        wheel_scale: float = 1.0,
        broken_indices=None,
    ):
        self.wx = wx
        self.layout = layout
        self.scroll_pattern_works = scroll_pattern_works
        self.pageup_works = pageup_works
        self.wheel_works = wheel_works
        self.wheel_scale = wheel_scale
        self.broken_indices = set(broken_indices or ())
        self.calls = []
        self.wheel_times_history = []
        self.wheel_down_calls = 0

    def GetPattern(self, pattern_id):
        if pattern_id != 10004 or not self.scroll_pattern_works:
            return None
        owner = self

        class _SP:
            VerticallyScrollable = True

            def Scroll(self, h_amt, v_amt):
                owner.calls.append(("scroll_pattern", h_amt, v_amt))
                if v_amt == 0:
                    owner.wx.move_up(owner.wx.step_size)
                elif v_amt == 3:
                    owner.wx.move_down(owner.wx.step_size)

        return _SP()

    def SendKeys(self, text, interval=0.02, waitTime=0.2):
        self.calls.append(text)
        if text == "{PageUp}" and self.pageup_works:
            self.wx.move_up(self.wx.step_size)

    def WheelUp(self, wheelTimes=4, interval=0.04, waitTime=0.15):
        self.calls.append(("wheel_up", wheelTimes))
        self.wheel_times_history.append(wheelTimes)
        if self.wheel_works:
            delta = max(1, int(round(wheelTimes * self.wheel_scale)))
            self.wx.move_up(delta)

    def WheelDown(self, wheelTimes=4, interval=0.04, waitTime=0.15):
        self.calls.append(("wheel_down", wheelTimes))
        self.wheel_down_calls += 1
        if self.wheel_works:
            delta = max(1, int(round(wheelTimes * self.wheel_scale)))
            self.wx.move_down(delta)

    def GetChildren(self):
        start = max(0, self.wx.pos - self.wx.viewport)
        items = []
        for offset, msg in enumerate(self.wx.log[start : self.wx.pos]):
            abs_idx = start + offset
            items.append(
                make_uia_item(
                    msg,
                    layout=self.layout,
                    broken_sender=(abs_idx in self.broken_indices),
                )
            )
        return items

    def GetParentControl(self):
        return SimpleNamespace(ClassName="mmui::MessageView", GetChildren=lambda: [self])


def build_rich_log():
    base = dt.datetime(2026, 12, 10, 9, 0, 0)
    log = [FakeMsg("system", "time", "2026-12-10 09:00:00", time_val=base)]
    for i in range(8):
        log.append(FakeMsg("friend", "text", f"早间消息{i}", "Alice"))

    log.append(FakeMsg("system", "time", "2026-12-10 12:00:00", time_val=dt.datetime(2026, 12, 10, 12, 0, 0)))
    for i in range(10):
        if i == 3:
            log.append(FakeMsg("self", "text", "我发的消息", "Me"))
        elif i == 5:
            log.append(FakeMsg("friend", "image", "[图片]", "Bob"))
        elif i == 7:
            log.append(FakeMsg("system", "text", "Bob撤回了一条消息"))
        else:
            log.append(FakeMsg("friend", "text", f"午间消息{i}", "Bob"))

    log.append(FakeMsg("system", "time", "2026-12-10 14:00:00", time_val=dt.datetime(2026, 12, 10, 14, 0, 0)))
    for i in range(10):
        log.append(FakeMsg("friend", "text", f"下午消息{i}", "Carol"))
    return log


START = dt.datetime(2026, 12, 10, 11, 0, 0)


def main() -> int:
    log = build_rich_log()

    print("=== 1) 直读 UIA 极速解析：首屏自校验 + 后续 0 次 GetAllMessage ===")
    wx1 = RichMockWx(log)
    lst1 = RichMockList(wx1, layout="avatar_button")
    meta1 = {}
    recs1 = core._collect_messages(
        wx1, START, 50, 0, list_control=lst1, focus=False, fast_read=True, meta_out=meta1
    )
    check("开启了 UIA 极速模式", meta1.get("mode") == "uia-tree", meta1)
    check("仅首屏调用 1 次 GetAllMessage", wx1.reads == 1, wx1.reads)
    check("后续翻页全走 UIA 直读（>= 3 次）", meta1.get("fast_reads", 0) >= 3, meta1)
    check("抓全所有午间与下午消息", sum(1 for r in recs1 if r.kind in ("friend", "self")) == 19, len(recs1))
    check("图片占位保留", any(r.content == "[图片]" and r.sender == "Bob" for r in recs1))
    check("撤回消息分类正确", any(r.kind == "recall" for r in recs1))
    check("自己消息分类正确", any(r.kind == "self" and r.sender == "Me" for r in recs1))

    print("\n=== 2) 直读 UIA 自动适配 first_text 发言人布局 ===")
    wx2 = RichMockWx(log)
    lst2 = RichMockList(wx2, layout="first_text")
    meta2 = {}
    recs2 = core._collect_messages(
        wx2, START, 50, 0, list_control=lst2, focus=False, fast_read=True, meta_out=meta2
    )
    check("first_text 布局自校验通过", meta2.get("mode") == "uia-tree", meta2)
    check("first_text 仅调用 1 次 GetAllMessage", wx2.reads == 1, wx2.reads)
    check("first_text 发言人与结果与标准版完全一致",
          [(r.kind, r.sender, r.content) for r in recs2] == [(r.kind, r.sender, r.content) for r in recs1])

    print("\n=== 3) 翻页途中遇到未知控件自动单屏回退 GetAllMessage ===")
    # 索引 12 位于午间消息段，不在首屏，翻到那一屏时触发单屏回退
    wx3 = RichMockWx(log)
    lst3 = RichMockList(wx3, broken_indices={12})
    meta3 = {}
    recs3 = core._collect_messages(
        wx3, START, 50, 0, list_control=lst3, focus=False, fast_read=True, meta_out=meta3
    )
    check("单屏异常触发回退读取", meta3.get("fallback_reads", 0) >= 1, meta3)
    check("其余正常屏仍走 UIA 极速读取", meta3.get("fast_reads", 0) >= 1, meta3)
    check("回退后结果零丢失、与真值一致",
          [(r.kind, r.sender, r.content) for r in recs3] == [(r.kind, r.sender, r.content) for r in recs1])

    print("\n=== 4) 画面未变化预检：失效 PageUp 不再白白调用 GetAllMessage ===")
    wx4 = RichMockWx(log)
    lst4 = RichMockList(wx4, pageup_works=False, wheel_works=True, wheel_scale=1.0)
    meta4 = {}
    recs4 = core._collect_messages(
        wx4, START, 50, 0, list_control=lst4, focus=False, fast_read=False, meta_out=meta4
    )
    check("跳过失效 PageUp 的无变化读屏", meta4.get("skipped_unchanged", 0) >= 1, meta4)
    check("自动切换到滚轮并完整拿到消息",
          any(isinstance(c, tuple) and c[0] == "wheel_up" for c in lst4.calls)
          and len(recs4) == len(recs1),
          (lst4.calls[:10], len(recs4)))

    print("\n=== 5) UIA ScrollPattern 优先（不抢鼠标、不发键盘） ===")
    wx5 = RichMockWx(log)
    lst5 = RichMockList(wx5, scroll_pattern_works=True)
    meta5 = {}
    recs5 = core._collect_messages(
        wx5, START, 50, 0, list_control=lst5, focus=False, fast_read=True, meta_out=meta5
    )
    check("使用 ScrollPattern 翻页", any(isinstance(c, tuple) and c[0] == "scroll_pattern" for c in lst5.calls), lst5.calls)
    check("未调用 SendKeys", "{PageUp}" not in lst5.calls, lst5.calls)
    check("未调用 WheelUp", not any(isinstance(c, tuple) and c[0] == "wheel_up" for c in lst5.calls), lst5.calls)
    check("ScrollPattern 抓全全部消息", len(recs5) == len(recs1), len(recs5))

    print("\n=== 6) 自适应滚轮步长：步幅过小自动放大 + 滚过头 0 重叠自动回滚防漏 ===")
    # 6a: 小步幅 (wheel_scale=0.4 -> 6*0.4=2 条新消息, 重叠=8 >= 4) -> 步长应自动增大
    wx6a = RichMockWx(log, viewport=10)
    lst6a = RichMockList(wx6a, pageup_works=False, wheel_works=True, wheel_scale=0.4)
    core._collect_messages(wx6a, START, 50, 0, list_control=lst6a, focus=False, fast_read=True)
    check("小步幅时滚轮步长自动放大",
          len(lst6a.wheel_times_history) >= 2 and max(lst6a.wheel_times_history) > core.WHEEL_STEP_INITIAL,
          lst6a.wheel_times_history)

    # 6b: 大步幅滚过头 (wheel_scale=2.2 -> 6*2.2=13 > viewport 10 -> 0 重叠) -> 自动回滚防漏
    wx6b = RichMockWx(log, viewport=10)
    lst6b = RichMockList(wx6b, pageup_works=False, wheel_works=True, wheel_scale=2.2)
    recs6b = core._collect_messages(wx6b, START, 50, 0, list_control=lst6b, focus=False, fast_read=True)
    check("0 重叠时触发自动向下回滚", lst6b.wheel_down_calls >= 1, lst6b.wheel_down_calls)
    check("回滚后滚轮步长自动缩小",
          any(t < core.WHEEL_STEP_INITIAL for t in lst6b.wheel_times_history),
          lst6b.wheel_times_history)
    check("滚过头回滚后一条消息都没漏",
          [(r.kind, r.sender, r.content) for r in recs6b] == [(r.kind, r.sender, r.content) for r in recs1],
          (len(recs6b), len(recs1)))

    print("\n=== 7) 进程内内存增量缓存：换模板 0 秒命中 + 增量早停 + 强制重抓 ===")
    core.clear_session_cache()
    # 7a: 增量早停（在 _collect_messages 层面验证）
    cached_slice = [core.classify_message(m) for m in log[:-3]]
    core._resolve_times(cached_slice)
    wx7 = RichMockWx(log, viewport=10)
    lst7 = RichMockList(wx7)
    meta7 = {}
    recs7 = core._collect_messages(
        wx7,
        START,
        50,
        0,
        list_control=lst7,
        focus=False,
        fast_read=True,
        cached_records=cached_slice,
        cached_covers_start=True,
        meta_out=meta7,
    )
    check("首屏命中缓存锚点，未额外翻页", len(lst7.calls) == 0, lst7.calls)
    check("成功拼接缓存中的更早消息", meta7.get("cache_spliced", 0) > 0, meta7)
    check("增量拼接后结果与全量抓取一致",
          [(r.kind, r.sender, r.content) for r in recs7] == [(r.kind, r.sender, r.content) for r in recs1])

    # 7b: get_wechat_messages 纯缓存命中（0 次连接微信）与 use_cache=False 强制重抓
    core.clear_session_cache()
    orig_create = core._create_wechat
    orig_switch = core._switch_to
    orig_collect = core._collect_messages
    orig_summarize = core._summarize
    calls_counter = {"wechat": 0, "summarize": 0}
    progress_events = []

    fake_records_full = [core.classify_message(m) for m in log]
    core._resolve_times(fake_records_full)

    def _mock_create():
        calls_counter["wechat"] += 1
        return SimpleNamespace(nickname="Me")

    def _mock_switch(_wx, _g):
        return True

    def _mock_collect(_wx, st, _r, *, end_time=None, meta_out=None, **_kw):
        if meta_out is not None:
            meta_out["raw_acc"] = [core._clone_record(r) for r in fake_records_full]
            meta_out["reached_top"] = True
        return core._finalize([core._clone_record(r) for r in fake_records_full], st, end_time, True)

    def _mock_summarize(_msgs, _cfg, sys_prompt, **_kw):
        calls_counter["summarize"] += 1
        return "SUMMARY:" + sys_prompt[:20]

    try:
        core._create_wechat = _mock_create
        core._switch_to = _mock_switch
        core._collect_messages = _mock_collect
        core._summarize = _mock_summarize

        s1 = core.get_wechat_messages(
            "极速测试群",
            ai_config={"api_key": "dummy"},
            prompt="模板A",
            start_time=START,
            end_time=dt.datetime(2026, 12, 10, 15, 0, 0),
        )
        check("首次抓取连接了 1 次微信", calls_counter["wechat"] == 1 and bool(s1))
        check("内存缓存已建立", core.get_session_cache_info("极速测试群") is not None)

        # 第二次换模板重总结 -> 必须命中缓存，0 次连接微信
        s2 = core.get_wechat_messages(
            "极速测试群",
            ai_config={"api_key": "dummy"},
            prompt="模板B",
            start_time=START,
            end_time=dt.datetime(2026, 12, 10, 15, 0, 0),
            progress=lambda info: progress_events.append(info),
        )
        check("换模板重总结命中内存缓存（不连微信）", calls_counter["wechat"] == 1 and bool(s2), calls_counter)
        check("进度回调标记 mode=cache", any(e.get("mode") == "cache" for e in progress_events), progress_events)

        # 第三次强制重抓 (use_cache=False) -> 必须重新连接微信
        core.get_wechat_messages(
            "极速测试群",
            ai_config={"api_key": "dummy"},
            prompt="模板B",
            start_time=START,
            end_time=dt.datetime(2026, 12, 10, 15, 0, 0),
            use_cache=False,
        )
        check("use_cache=False 强制重抓生效", calls_counter["wechat"] == 2, calls_counter)

        core.clear_session_cache("极速测试群")
        check("clear_session_cache 清空生效", core.get_session_cache_info("极速测试群") is None)
    finally:
        core._create_wechat = orig_create
        core._switch_to = orig_switch
        core._collect_messages = orig_collect
        core._summarize = orig_summarize
        core.clear_session_cache()

    print("\n=== 8) loguru 日志格式规范检查（无遗留 %s 占位符） ===")
    src = Path(core.__file__).read_text(encoding="utf-8")
    # 排除日期格式里的 %Y-%m-%d，只检查日志调用里的 %s 误用
    bad_logs = re.findall(r"logger\.(?:debug|info|warning|error|exception)\([^)]*%s[^)]*\)", src)
    check("wechat_summary.py 的 logger 调用无 %s 误用", len(bad_logs) == 0, bad_logs)

    print("\n=== 9) 微信 4.2.1.11 真机模型：裁切边过滤 + 无子控件 uia-selective 增量解析 ===")
    fake_chatbox = SimpleNamespace(name="FakeChatBox")

    class WeChat42MockWx:
        def __init__(self, items, viewport=7, step_size=5):
            self.log = list(items)
            self.viewport = viewport
            self.step_size = step_size
            self.pos = len(self.log)
            self.reads = 0
            self.nickname = "Me"

        def visible_slice(self):
            start = max(0, self.pos - self.viewport)
            return self.log[start : self.pos]

        def GetAllMessage(self):
            self.reads += 1
            out = []
            for m in self.visible_slice():
                cp = FakeMsg(m.attr, m.type, m.content, m.sender, m.time)
                cp.parent = fake_chatbox
                out.append(cp)
            return out

        def move_up(self, delta: int):
            self.pos = max(self.viewport, self.pos - delta)

        def move_down(self, delta: int):
            self.pos = min(len(self.log), self.pos + delta)

    class WeChat42MockList:
        """精确模拟探针测到的微信 4.2.1.11：上下各多出 1 条裁切边项，且所有项无 UIA 子控件。"""

        BoundingRectangle = rect(460, 184, 1181, 1883)

        def __init__(self, wx: WeChat42MockWx):
            self.wx = wx
            self.calls = []

        def SendKeys(self, text, interval=0.02, waitTime=0.2):
            self.calls.append(text)
            # 模拟 4.2.1.11 上 PageUp 失效

        def WheelUp(self, wheelTimes=6, interval=0.04, waitTime=0.15):
            self.calls.append(("wheel_up", wheelTimes))
            self.wx.move_up(self.wx.step_size)

        def WheelDown(self, wheelTimes=6, interval=0.04, waitTime=0.15):
            self.calls.append(("wheel_down", wheelTimes))
            self.wx.move_down(self.wx.step_size)

        def GetChildren(self):
            vis = self.wx.visible_slice()
            nodes = []
            # 顶部裁切项 (top=148 < 184)
            nodes.append(MockUiaNode("ListItemControl", "mmui::ChatTextItemView", "顶部裁切项", rect(460, 148, 1181, 350)))
            y = 351
            for m in vis:
                cls = "mmui::ChatItemView" if m.attr == "system" else (
                    "mmui::ChatImageItemView" if m.type == "image" else "mmui::ChatTextItemView"
                )
                node = MockUiaNode("ListItemControl", cls, m.content, rect(460, y, 1181, y + 120))
                node._msg_ref = m
                nodes.append(node)
                y += 125
            # 底部裁切项 (bottom=1950 > 1883)
            nodes.append(MockUiaNode("ListItemControl", "mmui::ChatTextItemView", "底部裁切项", rect(460, 1820, 1181, 1950)))
            return nodes

        def GetParentControl(self):
            return SimpleNamespace(ClassName="mmui::MessageView", GetChildren=lambda: [self])

    parse_calls = []

    def mock_parse_msg(ctrl, parent):
        assert parent is fake_chatbox
        m = getattr(ctrl, "_msg_ref", None)
        parse_calls.append(m.content if m else "")
        return m

    wx42 = WeChat42MockWx(log, viewport=7, step_size=5)
    lst42 = WeChat42MockList(wx42)
    check("可见项过滤准确排除上下裁切项（9 -> 7）", len(core._visible_list_children(lst42)) == 7)
    meta42 = {}
    recs42 = core._collect_messages(
        wx42,
        START,
        50,
        0,
        list_control=lst42,
        focus=False,
        fast_read=True,
        parse_msg_fn=mock_parse_msg,
        meta_out=meta42,
    )
    check("激活了 uia-selective 增量模式", meta42.get("mode") == "uia-selective", meta42)
    check("仅首屏调用 1 次 GetAllMessage（无双倍误重试）", wx42.reads == 1, wx42.reads)
    check("失效 PageUp 仅尝试 1 次即秒切 wheel", lst42.calls.count("{PageUp}") == 1, lst42.calls)
    check("窗口高度 1699px 自动以大步长起步（>= 10）",
          any(isinstance(c, tuple) and c[0] == "wheel_up" and c[1] >= 10 for c in lst42.calls),
          lst42.calls[:6])
    check("复用了邻屏重叠消息（reused_overlap_items > 0）", meta42.get("reused_overlap_items", 0) > 0, meta42)
    check("撤回消息与时间条未交给 parse_msg（零 10x 重试风暴）",
          not any("撤回" in c or c.startswith("2026-") for c in parse_calls),
          parse_calls)
    check("uia-selective 抓全消息且与真值 100% 一致",
          [(r.kind, r.sender, r.content) for r in recs42] == [(r.kind, r.sender, r.content) for r in recs1])

    print("\n=== 10) 超极速纯内容模式（1ms UIA 直读、0 次 GetAllMessage、防缓存污染） ===")
    wx_co = WeChat42MockWx(log, viewport=7, step_size=5)
    lst_co = WeChat42MockList(wx_co)
    meta_co = {}
    recs_co = core._collect_messages(
        wx_co,
        START,
        50,
        0,
        list_control=lst_co,
        focus=False,
        content_only=True,
        meta_out=meta_co,
    )
    check("激活了 content-only 超极速模式", meta_co.get("mode") == "content-only", meta_co)
    check("全程 0 次调用 GetAllMessage", wx_co.reads == 0, wx_co.reads)
    check("抓全全部正文与时间条",
          [r.content for r in recs_co] == [r.content for r in recs1],
          (len(recs_co), len(recs1)))
    _, co_lines = core._render(recs_co)
    check("纯内容渲染不带冗余发言人前缀", all(not ln.startswith(": ") for ln in co_lines), co_lines[:4])

    # 验证纯内容缓存不会污染后续「需要发言人」的请求
    core.clear_session_cache()
    core._store_group_cache("纯内容缓存测试群", recs_co, dt.datetime.now(), reached_top=True, has_senders=False)
    orig_create = core._create_wechat
    orig_switch = core._switch_to
    orig_collect = core._collect_messages
    orig_summarize = core._summarize
    co_calls = {"wechat": 0, "prompts": []}
    try:
        core._create_wechat = lambda: (co_calls.__setitem__("wechat", co_calls["wechat"] + 1) or SimpleNamespace(nickname="Me"))
        core._switch_to = lambda _wx, _g: True
        core._collect_messages = lambda _wx, st, _r, *, end_time=None, meta_out=None, **_kw: (
            (meta_out.update({"raw_acc": list(recs1), "reached_top": True, "mode": "uia-selective"}) if meta_out is not None else None)
            or list(recs1)
        )
        core._summarize = lambda _msgs, _cfg, sp, **_kw: (co_calls["prompts"].append(sp) or "OK")

        # 1) 再用 content_only=True -> 命中纯内容缓存，0 次连微信，且提示词含防编造发言人说明
        core.get_wechat_messages(
            "纯内容缓存测试群",
            ai_config={"api_key": "dummy"},
            start_time=START,
            end_time=dt.datetime(2026, 12, 10, 15, 0, 0),
            content_only=True,
        )
        check("纯内容模式命中纯内容缓存（0 次连微信）", co_calls["wechat"] == 0, co_calls)
        check("纯内容提示词注入防编造发言人提示",
              co_calls["prompts"] and "严禁编造发言人" in co_calls["prompts"][-1])

        # 2) 切回 content_only=False -> 不得复用无发言人缓存，必须重抓
        core.get_wechat_messages(
            "纯内容缓存测试群",
            ai_config={"api_key": "dummy"},
            start_time=START,
            end_time=dt.datetime(2026, 12, 10, 15, 0, 0),
            content_only=False,
        )
        check("切回完整发言人模式时不复用无发言人缓存", co_calls["wechat"] == 1, co_calls)
    finally:
        core._create_wechat = orig_create
        core._switch_to = orig_switch
        core._collect_messages = orig_collect
        core._summarize = orig_summarize
        core.clear_session_cache()

    print("\n=== 11) 底部跳转条精准识别：排除顶部未读条 + 卡死早停 ===")
    top_unread = SimpleNamespace(
        Name="28条新消息",
        ClassName="mmui::UnreadBarView",
        BoundingRectangle=rect(900, 200, 1100, 240),
    )
    bottom_jump = SimpleNamespace(
        Name="跳转到最新消息",
        ClassName="mmui::UnreadBarView",
        BoundingRectangle=rect(900, 1750, 1100, 1800),
    )
    ctrl_with_top_unread = SimpleNamespace(
        BoundingRectangle=rect(460, 184, 1181, 1883),
        GetChildren=lambda: [],
        GetParentControl=lambda: SimpleNamespace(GetChildren=lambda: [top_unread]),
    )
    check("顶部「28条新消息」不被误判为底部跳转条", core._find_jump_button(ctrl_with_top_unread) is None)

    ctrl_with_bottom_jump = SimpleNamespace(
        BoundingRectangle=rect(460, 184, 1181, 1883),
        GetChildren=lambda: [],
        GetParentControl=lambda: SimpleNamespace(GetChildren=lambda: [top_unread, bottom_jump]),
    )
    check("底部「跳转到最新消息」能被准确找到", core._find_jump_button(ctrl_with_bottom_jump) is bottom_jump)

    # 即使底部条一直不消失，画面连续 2 次不动也必须立刻跳出（绝不空转 40 轮）
    stuck_calls = {"clicks": 0}
    stuck_bar = SimpleNamespace(
        Name="跳转到最新消息",
        ClassName="mmui::UnreadBarView",
        BoundingRectangle=rect(900, 1750, 1100, 1800),
        Click=lambda: stuck_calls.__setitem__("clicks", stuck_calls["clicks"] + 1),
    )
    stuck_ctrl = SimpleNamespace(
        BoundingRectangle=rect(460, 184, 1181, 1883),
        GetChildren=lambda: [SimpleNamespace(ClassName="mmui::ChatTextItemView", Name="固定消息")],
        GetParentControl=lambda: SimpleNamespace(GetChildren=lambda: [stuck_bar]),
        SendKeys=lambda *_a, **_k: None,
    )
    core._scroll_to_latest(None, stuck_ctrl, max_steps=40)
    check("底部条失效时最多试 2 次即早停（不空转 40 轮）", stuck_calls["clicks"] <= 3, stuck_calls)

    print("\n=== 12) 历史区间快进：跳过晚于 end_time 的屏幕 ===")
    hist_end = dt.datetime(2026, 12, 10, 13, 30, 0)
    wx_hist = WeChat42MockWx(log, viewport=7, step_size=5)
    lst_hist = WeChat42MockList(wx_hist)
    meta_hist = {}
    recs_hist = core._collect_messages(
        wx_hist,
        START,
        50,
        0,
        end_time=hist_end,
        list_control=lst_hist,
        focus=False,
        fast_read=True,
        parse_msg_fn=mock_parse_msg,
        meta_out=meta_hist,
    )
    check("历史区间快进跳过了晚于 end_time 的屏幕", meta_hist.get("skipped_after_end", 0) >= 1, meta_hist)
    check("区间外 14:00 之后的消息全部被排除",
          not any(r.content.startswith("下午消息") for r in recs_hist))
    check("区间内 12:00 午间消息一条不漏",
          sum(1 for r in recs_hist if r.content.startswith("午间消息")) == 7,
          [r.content for r in recs_hist])

    print()
    if FAILED:
        print(f"RESULT: {len(FAILED)} FAILED -> {FAILED}")
        return 1
    print("RESULT: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
