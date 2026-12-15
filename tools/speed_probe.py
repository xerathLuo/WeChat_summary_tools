# -*- coding: utf-8 -*-
"""真机只读测速与 UIA 诊断探针（**不翻页、不调用 AI、不发送任何消息**）。

用途：
  1. 对比原始 ``GetChildren()`` 与可视区过滤后的条数，验证是否消除双倍 ``GetAllMessage()`` 误重试；
  2. 对比 ``wx.GetAllMessage()``、**精准提速模式**（保留发言人）与**超极速纯内容模式**的单屏耗时；
  3. 检查底部「跳转到最新消息」按钮识别（避免误判顶部未读条）与 ``ScrollPattern`` 可用性；
  4. 用 ``cProfile`` 打印 ``GetAllMessage()`` 耗时热点（Top 12）。

用法（请在已打开微信主窗口的桌面终端运行）::

    .venv\\Scripts\\python.exe tools\\speed_probe.py
    .venv\\Scripts\\python.exe tools\\speed_probe.py "文件传输助手"
"""

from __future__ import annotations

import cProfile
import io
import os
import pstats
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:  # pragma: no cover
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import wechat_summary as ws  # noqa: E402


def _short(text: str, limit: int = 16) -> str:
    clean = str(text or "").replace("\r", " ").replace("\n", "\\n").strip()
    if len(clean) <= limit:
        return clean
    return clean[:limit] + "…"


def _dump_redacted_tree(ctrl, depth: int = 0, max_depth: int = 3) -> None:
    if depth > max_depth:
        return
    rect = ws._rect_box(getattr(ctrl, "BoundingRectangle", None))
    rect_s = (
        f"({int(rect[0])},{int(rect[1])},{int(rect[2])},{int(rect[3])})"
        if rect
        else "None"
    )
    ctype = getattr(ctrl, "ControlTypeName", "")
    cls = getattr(ctrl, "ClassName", "")
    name = _short(getattr(ctrl, "Name", ""))
    print("  " * depth + f"[{ctype}] cls={cls!r} rect={rect_s} name={name!r}")
    fn = getattr(ctrl, "GetChildren", None)
    if callable(fn):
        for ch in fn() or []:
            _dump_redacted_tree(ch, depth + 1, max_depth)


def main() -> int:
    group = sys.argv[1] if len(sys.argv) > 1 else None
    print("=" * 68)
    print("微信群聊总结助手 —— 真机只读测速与 UIA 诊断探针")
    print("=" * 68)

    t0 = time.perf_counter()
    wx = ws._create_wechat()
    print(f"[1] 连接微信耗时：{time.perf_counter() - t0:.3f}s")

    if group:
        t_sw = time.perf_counter()
        if not ws._switch_to(wx, group):
            print(f"[FAIL] 无法切换到会话：{group!r}")
            return 1
        print(f"[2] 切换到「{group}」耗时：{time.perf_counter() - t_sw:.3f}s")

    try:
        info = wx.ChatInfo()
        print(f"    当前会话：{info}")
    except Exception as exc:
        print(f"    读取 ChatInfo 失败：{exc}")

    lc = ws._find_message_list(wx)
    if lc is None:
        print("[FAIL] 未找到 chat_message_list 控件")
        return 1

    box = ws._rect_box(getattr(lc, "BoundingRectangle", None))
    print(f"[3] 列表区域：{box}")
    jump_btn = ws._find_jump_button(lc)
    print(
        "    底部跳转条检测："
        + (f"发现 {getattr(jump_btn, 'ClassName', '')!r} name={_short(getattr(jump_btn, 'Name', ''))!r}" if jump_btn else "无（当前已在最新底部）")
    )

    # 检查 ScrollPattern（不实际滚动）
    auto = ws._uia()
    sp_id = getattr(getattr(auto, "PatternId", None), "ScrollPattern", 10004)
    try:
        sp = lc.GetPattern(sp_id)
        if sp is not None:
            print(
                "    ScrollPattern：可用 "
                f"(VerticallyScrollable={getattr(sp, 'VerticallyScrollable', None)}, "
                f"VerticalScrollPercent={getattr(sp, 'VerticalScrollPercent', None)}, "
                f"VerticalViewSize={getattr(sp, 'VerticalViewSize', None)})"
            )
        else:
            print("    ScrollPattern：不支持（None，将 0ms 跳过）")
    except Exception as exc:
        print(f"    ScrollPattern 检测异常：{exc}")

    # 测原始 GetChildren vs 完整可见项
    t_ch0 = time.perf_counter()
    children = list(lc.GetChildren() or [])
    visible = ws._visible_list_children(lc)
    t_ch = time.perf_counter() - t_ch0
    print(
        f"[4] GetChildren()：{t_ch * 1000:.1f} ms（原始 {len(children)} 个，完整可见 {len(visible)} 个）"
    )

    # 测 GetAllMessage + cProfile
    profiler = cProfile.Profile()
    t_all0 = time.perf_counter()
    profiler.enable()
    raw_msgs = list(wx.GetAllMessage() or [])
    profiler.disable()
    t_all = time.perf_counter() - t_all0
    truth = [ws.classify_message(m) for m in raw_msgs]
    print(f"[5] wx.GetAllMessage()：{t_all * 1000:.1f} ms（共 {len(truth)} 条记录）")

    # 测精准提速模式（保留发言人）
    reader = ws._FastUiaReader(enabled=True, content_only=False)
    my_nick = str(getattr(wx, "nickname", "") or "")
    t_cal0 = time.perf_counter()
    ok = reader.calibrate(lc, truth, my_nickname=my_nick, raw_messages=raw_msgs, wx=wx)
    t_cal = time.perf_counter() - t_cal0
    print(
        f"[6] 精准提速自校验（保留发言人）：{'PASS' if ok else 'FALLBACK'}"
        f"（{t_cal * 1000:.1f} ms，strategy={reader.strategy}）—— {reader.last_calibration_reason}"
    )

    if ok:
        # 清空重叠缓存测一次整屏，再保留重叠测一次模拟相邻屏
        saved_sig = reader._last_sig
        reader._last_sig = ()
        t_full0 = time.perf_counter()
        full_recs = reader.read_records(lc)
        t_full = time.perf_counter() - t_full0
        ratio_full = (t_all / t_full) if t_full > 0 else 0.0
        print(
            f"    -> 整屏新消息读取：{t_full * 1000:.1f} ms（{len(full_recs or [])} 条，"
            f"跳过时间/撤回 {reader.skipped_non_human_items} 条，单条解析 {reader.parsed_human_items} 条，提速约 {ratio_full:.1f}x）"
        )
        reader._last_sig = saved_sig
    else:
        print("\n--- 精准提速自校验未通过，输出前 4 个可见子控件的脱敏 UIA 结构 ---")
        for i, ch in enumerate(visible[:4]):
            print(f"  -- visible[{i}] --")
            _dump_redacted_tree(ch, depth=1, max_depth=3)

    # 测超极速纯内容模式（不提取发言人）
    co_reader = ws._FastUiaReader(enabled=True, content_only=True)
    co_ok = co_reader.activate_content_only(lc)
    if co_ok:
        t_co0 = time.perf_counter()
        co_recs = co_reader.read_records(lc)
        t_co = time.perf_counter() - t_co0
        ratio_co = (t_all / t_co) if t_co > 0 else 0.0
        print(
            f"[7] 超极速纯内容模式（不提取发言人）：{t_co * 1000:.1f} ms（{len(co_recs or [])} 条，"
            f"相比 GetAllMessage 提速约 {ratio_co:.1f}x）"
        )
    else:
        print(f"[7] 超极速纯内容模式未激活：{co_reader.last_calibration_reason}")

    buf = io.StringIO()
    pstats.Stats(profiler, stream=buf).sort_stats("cumtime").print_stats(12)
    print("\n=== GetAllMessage cProfile 耗时热点 Top 12 ===")
    print(buf.getvalue())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
