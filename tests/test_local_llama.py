# -*- coding: utf-8 -*-
"""本地 Qwen3.5-4B / llama-server 托管与免 Key 适配回归测试（100% 离线，不启动真实进程）。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import local_llama as ll
import wechat_summary as core

FAILED = []


def check(label: str, condition: bool, extra: object = "") -> None:
    mark = "  PASS  " if condition else "  FAIL  "
    tail = f"   -> {extra!r}" if (extra != "" and not condition) else ""
    print(mark + label + tail)
    if not condition:
        FAILED.append(label)


def main() -> int:
    print("=== 1) URL 判定与思考标签剥离 ===")
    check("识别默认托管标记 http://127.0.0.1:0/v1", ll.is_local_llama_url("http://127.0.0.1:0/v1"))
    check("识别兼容别名 local-llama://auto", ll.is_local_llama_url("local-llama://auto"))
    check("固定端口 127.0.0.1:8080 不误判为托管", not ll.is_local_llama_url("http://127.0.0.1:8080/v1"))
    check("云端地址不是 local-llama", not ll.is_local_llama_url("https://api.deepseek.com"))
    check("localhost 免 Key", ll.is_local_loopback_url("http://localhost:11434/v1"))
    check("127.0.0.1 免 Key", ll.is_local_loopback_url("http://127.0.0.1:8080/v1"))
    check("IPv6 ::1 免 Key", ll.is_local_loopback_url("http://[::1]:8000/v1"))
    check("托管标记属于本机免 Key", ll.is_local_loopback_url(ll.LOCAL_LLAMA_BASE_URL))
    check("云端 https 需要 Key", not ll.is_local_loopback_url("https://api.openai.com/v1"))

    check("剥离成对 <think> 块",
          ll.strip_thinking_tags("<think>内部推演\n第二行</think>\n一、总结内容") == "一、总结内容")
    check("剥离未闭合 <think>",
          ll.strip_thinking_tags("前言<think>被截断的思考") == "前言")
    check("剥离前置孤立 </think>",
          ll.strip_thinking_tags("前置推演内容</think>\n最终正文") == "最终正文")
    check("正常纯文本不受影响",
          ll.strip_thinking_tags("一、今日纪要\n· 要点 A") == "一、今日纪要\n· 要点 A")

    print()
    print("=== 2) 请求参数与上下文分块阈值 ===")
    opt_direct = ll.build_request_options("qwen3.5-4b", context_size=16384)
    opt_think = ll.build_request_options("qwen3.5-4b-thinking", context_size=16384)
    opt_8k = ll.build_request_options("qwen3.5-4b", context_size=8192)
    opt_8k_think = ll.build_request_options("qwen3.5-4b-thinking", context_size=8192)

    check("直出模式关闭 enable_thinking",
          opt_direct["thinking"] is False
          and opt_direct["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False,
          opt_direct)
    check("思考模式开启 enable_thinking",
          opt_think["thinking"] is True
          and opt_think["extra_body"]["chat_template_kwargs"]["enable_thinking"] is True,
          opt_think)
    check("16K 上下文输出上限提升至 >= 4096 且超时充足",
          opt_direct["max_tokens"] >= 4096
          and opt_think["max_tokens"] >= 4096
          and opt_direct["timeout"] >= 300.0,
          (opt_direct["max_tokens"], opt_think["max_tokens"], opt_direct["timeout"]))
    check("8K 降级上下文保留合理输出上限",
          opt_8k_think["max_tokens"] > opt_8k["max_tokens"] >= 2560,
          (opt_8k["max_tokens"], opt_8k_think["max_tokens"]))
    check("16K 上下文分块上限大于 8K",
          opt_direct["max_input_chars"] > opt_8k["max_input_chars"] >= 4000,
          (opt_direct["max_input_chars"], opt_8k["max_input_chars"]))

    print()
    print("=== 3) 自动发现（显式路径 / 缺失提示） ===")
    with tempfile.TemporaryDirectory(prefix="wxsum_ll_") as td:
        tmp = Path(td)
        fake_srv = tmp / "llama-server.exe"
        fake_srv.write_bytes(b"MZ")
        fake_mdl = tmp / "Qwen3.5-4B-Q4_K_M.gguf"
        with open(fake_mdl, "wb") as fh:
            fh.truncate(12 * 1024 * 1024)

        disc_ok = ll.discover_local_llama(server_path=str(fake_srv), model_path=str(fake_mdl))
        check("显式有效文件可被发现",
              disc_ok["ready"] is True
              and disc_ok["server_path"] == str(fake_srv)
              and disc_ok["model_path"] == str(fake_mdl)
              and disc_ok["model_size_mb"] >= 11.9,
              disc_ok)

    print()
    print("=== 4) LocalLlamaManager 生命周期：降级、复用、取消与空闲卸载 ===")

    class _FakeProc:
        def __init__(self, pid=4242):
            self.pid = pid
            self._rc = None
            self.terminated = False

        def poll(self):
            return self._rc

        def terminate(self):
            self.terminated = True
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0
            return 0

        def kill(self):
            self.terminated = True
            self._rc = -9

    mgr = ll.LocalLlamaManager(idle_timeout=10.0)
    mgr._idle_timeout = 0.25  # 缩短空闲卸载时间便于单测验证

    launch_attempts = []
    fake_proc = _FakeProc()
    orig_disc = ll.discover_local_llama
    orig_health = ll._check_health
    try:
        ll.discover_local_llama = lambda **_: {
            "ready": True,
            "server_path": "C:/fake/llama-server.exe",
            "model_path": "C:/fake/Qwen3.5-4B-Q4_K_M.gguf",
            "model_name": "Qwen3.5-4B-Q4_K_M.gguf",
            "model_size_mb": 2614.0,
            "missing": [],
        }
        ll._check_health = lambda port, key, timeout=1.5: fake_proc.poll() is None

        def _fake_launch(srv, mdl, *, ngl, ctx_size, kv_quant, cancel=None):
            launch_attempts.append((ngl, ctx_size, kv_quant))
            if len(launch_attempts) == 1:
                raise RuntimeError("模拟 GPU 16K 显存不足")
            if len(launch_attempts) == 2:
                raise RuntimeError("模拟 GPU 8K 显存不足")
            return fake_proc, None, 54321, "secret-key"

        mgr._launch_once = _fake_launch  # type: ignore[method-assign]

        with mgr.lease() as ep1:
            check("GPU 失败后自动降级到 CPU/8K",
                  launch_attempts == [("auto", 16384, True), ("auto", 8192, True), ("0", 8192, False)],
                  launch_attempts)
            check("首次启动返回 cold_started=True", ep1["cold_started"] is True and ep1["device"] == "CPU/8K", ep1)
            # 租用期内不应被空闲计时器误杀
            time.sleep(0.35)
            check("推理进行中不会被空闲卸载", mgr.is_running() is True)

        with mgr.lease() as ep2:
            check("二次租用直接复用常驻进程", ep2["cold_started"] is False and len(launch_attempts) == 3, ep2)

        # 退出 lease 后等待空闲超时，进程应自动卸载
        time.sleep(0.45)
        check("空闲超时后自动停止进程释放显存", mgr.is_running() is False and fake_proc.terminated is True)

        # 取消信号应立刻中断，不做降级重试
        cancel_attempts = []

        def _cancel_launch(srv, mdl, *, ngl, ctx_size, kv_quant, cancel=None):
            cancel_attempts.append((ngl, ctx_size))
            raise core.JobCancelled("测试取消启动")

        mgr._launch_once = _cancel_launch  # type: ignore[method-assign]
        try:
            mgr.ensure_running()
            check("启动阶段取消应抛 JobCancelled", False, "未抛异常")
        except core.JobCancelled:
            check("启动阶段取消立刻中止不重试降级", len(cancel_attempts) == 1, cancel_attempts)
    finally:
        ll.discover_local_llama = orig_disc
        ll._check_health = orig_health
        mgr.stop()

    print()
    print("=== 5) wechat_summary 核心接线：免 Key、分块字符串修复与思考剥离 ===")
    check("local-llama 配置免 Key 通过校验",
          core._has_valid_ai_config({"base_url": ll.LOCAL_LLAMA_BASE_URL, "model": "qwen3.5-4b"}))
    check("Ollama localhost 配置免 Key 通过校验",
          core._has_valid_ai_config({"base_url": "http://localhost:11434/v1", "model": "qwen3:8b"}))
    check("云端空 Key 仍被拦截",
          not core._has_valid_ai_config({"base_url": "https://api.deepseek.com", "api_key": ""}))
    check("fetch_available_models 对 local-llama 返回内置双模式",
          core.fetch_available_models("", ll.LOCAL_LLAMA_BASE_URL) == ["qwen3.5-4b", "qwen3.5-4b-thinking"])

    seen_calls = []

    class _FakeOpenAI:
        def __init__(self, **kwargs):
            self.init_kwargs = kwargs
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kwargs):
            seen_calls.append(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="<think>草稿思考</think>\n一、要点\n· 正常内容")
                    )
                ]
            )

    class _FakeMgr:
        def is_running(self):
            return False

        def lease(self, **kwargs):
            from contextlib import contextmanager

            @contextmanager
            def _cm():
                yield {
                    "base_url": "http://127.0.0.1:59999/v1",
                    "api_key": "ephemeral",
                    "context_size": 8192,
                    "device": "GPU/8K",
                    "cold_started": True,
                }

            return _cm()

    orig_openai = core.OpenAI
    orig_get_mgr = core._get_local_llama_manager
    progress_events = []
    try:
        core.OpenAI = _FakeOpenAI  # type: ignore[assignment]
        core._get_local_llama_manager = lambda: _FakeMgr()  # type: ignore[assignment]

        # 造一段超过 8K 分块上限(4800字符)的消息列表，验证多块压缩传的是 str 而非 list
        big_lines = [f"成员{i % 5}: 第{i}条讨论记录，包含测试内容和进度说明。" * 3 for i in range(90)]
        out = core._summarize(
            big_lines,
            {"base_url": ll.LOCAL_LLAMA_BASE_URL, "model": "qwen3.5-4b-thinking"},
            "测试模板",
            progress=lambda info: progress_events.append(info),
        )
        check("输出已剥离 <think> 且保留正文",
              "<think>" not in out and "草稿思考" not in out and "正常内容" in out, out)
        check("触发了多块压缩 + 最终合并（>= 3 次调用）", len(seen_calls) >= 3, len(seen_calls))
        check("所有分块请求 user content 均为 str（非 list）",
              all(isinstance(c["messages"][1]["content"], str) for c in seen_calls))
        check("中间分块关闭思考、最终合并开启思考",
              seen_calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
              and seen_calls[-1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is True,
              [c.get("extra_body") for c in seen_calls])
        stages = [e.get("stage") for e in progress_events]
        check("进度回调包含 local_boot / local_infer / chunk",
              "local_boot" in stages and "local_infer" in stages and "chunk" in stages,
              stages)

        # 思考模式若只输出空正文，应自动降级直出重试一次
        fb_calls = []

        class _EmptyThinkingOpenAI:
            def __init__(self, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def _create(self, **kwargs):
                fb_calls.append(kwargs)
                if kwargs.get("extra_body", {}).get("chat_template_kwargs", {}).get("enable_thinking"):
                    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=""))])
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="一、降级直出成功"))])

        core.OpenAI = _EmptyThinkingOpenAI  # type: ignore[assignment]
        fb_out = core._summarize(
            ["张三: 测试内容"],
            {"base_url": ll.LOCAL_LLAMA_BASE_URL, "model": "qwen3.5-4b-thinking"},
            "测试模板",
        )
        check("思考模式空正文时自动降级直出重试",
              len(fb_calls) == 2
              and fb_calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is True
              and fb_calls[1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
              and "降级直出成功" in fb_out,
              (len(fb_calls), fb_out))

        # 5b) finish_reason == "length" 自动续写与接缝去重
        check("半词无缝拼接",
              core._merge_continuation("张三 Alex 说 exam", "ple 项目质量高") == "张三 Alex 说 example 项目质量高")
        check("接缝重叠自动去重",
              core._merge_continuation("张三 Alex 说 exam", "Alex 说 example 项目质量高")
              == "张三 Alex 说 example 项目质量高")
        check("结构行首自动补换行",
              core._merge_continuation("二、分主题深挖\n【工具讨论】", "· 起因：讨论工具选型")
              == "二、分主题深挖\n【工具讨论】\n· 起因：讨论工具选型")

        cont_calls = []
        cont_progress = []

        class _TruncatedThenStopOpenAI:
            def __init__(self, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def _create(self, **kwargs):
                cont_calls.append(kwargs)
                if len(cont_calls) == 1:
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                finish_reason="length",
                                message=SimpleNamespace(content="二、分主题深挖\n· 主要观点：张三 Alex 说 exam"),
                            )
                        ]
                    )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content="说 example 项目质量高。\n\n三、决议与共识\n· 结论已确认。"),
                        )
                    ]
                )

        core.OpenAI = _TruncatedThenStopOpenAI  # type: ignore[assignment]
        cont_out = core._summarize(
            ["张三: 讨论工具选型"],
            {"base_url": ll.LOCAL_LLAMA_BASE_URL, "model": "qwen3.5-4b-thinking"},
            "测试模板",
            progress=lambda info: cont_progress.append(info),
        )
        check("finish_reason=length 自动续写并去重接缝",
              len(cont_calls) == 2
              and "张三 Alex 说 example 项目质量高。" in cont_out
              and "三、决议与共识" in cont_out
              and "仍触及模型输出上限" not in cont_out,
              cont_out)
        check("续写轮自动关闭思考模式且触发 continue 进度",
              cont_calls[1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
              and any(e.get("stage") == "continue" for e in cont_progress),
              (cont_calls[1].get("extra_body"), cont_progress))

        # 持续触及上限耗尽续写次数时，末尾应附带醒目提示
        class _AlwaysLengthOpenAI:
            def __init__(self, **kwargs):
                self.n = 0
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def _create(self, **kwargs):
                self.n += 1
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="length",
                            message=SimpleNamespace(content=f"第{self.n}段超长内容。"),
                        )
                    ]
                )

        core.OpenAI = _AlwaysLengthOpenAI  # type: ignore[assignment]
        still_long_out = core._summarize(
            ["张三: 极长讨论"],
            {"base_url": ll.LOCAL_LLAMA_BASE_URL, "model": "qwen3.5-4b"},
            "测试模板",
        )
        check("耗尽续写次数仍截断时附加末尾提示",
              "第1段超长内容。" in still_long_out
              and "第3段超长内容。" in still_long_out
              and "仍触及模型输出上限" in still_long_out,
              still_long_out)
    finally:
        core.OpenAI = orig_openai
        core._get_local_llama_manager = orig_get_mgr

    print()
    print("=== 6) 断点续传下载、SHA-256 校验、安全解压与本机导入（纯本地 HTTP 回环） ===")
    import hashlib
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import json
    import threading
    import zipfile

    with tempfile.TemporaryDirectory(prefix="wxsum_dl_") as td:
        tmp_root = Path(td)
        # 1) 构造本地测试 zip（含 llama-server.exe、ggml-vulkan.dll、多余压测程序）
        zip_path = tmp_root / "fake_llama.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("llama-server.exe", b"FAKE-SERVER-BIN")
            zf.writestr("ggml-vulkan.dll", b"FAKE-VULKAN-DLL")
            zf.writestr("llama-bench.exe", b"SKIP-ME")
        zip_bytes = zip_path.read_bytes()
        zip_sha = hashlib.sha256(zip_bytes).hexdigest()

        # 2) 构造测试模型载荷（测试 206 断点续传 + SHA-256 校验）
        model_bytes = (b"GGUF-TEST-PAYLOAD-" * 4096)  # ~73 KB
        model_sha = hashlib.sha256(model_bytes).hexdigest()

        files_map = {
            "/llama.zip": zip_bytes,
            "/model.gguf": model_bytes,
            "/bad.gguf": b"CORRUPTED-DATA",
        }
        range_hits = []

        class _RangeHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt, *_args):
                return

            def do_GET(self):
                data = files_map.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    start = int(rng.split("=", 1)[1].split("-", 1)[0])
                    range_hits.append(start)
                    body = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

        srv = HTTPServer(("127.0.0.1", 0), _RangeHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            proj = tmp_root / "proj"
            # 先写入一半 .part，验证 206 断点续传
            dst_m = proj / "models" / "test.gguf"
            dst_m.parent.mkdir(parents=True, exist_ok=True)
            half = len(model_bytes) // 2
            dst_m.with_name(dst_m.name + ".part").write_bytes(model_bytes[:half])

            out_m = ll.download_file_resumable(
                [f"http://127.0.0.1:{port}/bad.gguf", f"http://127.0.0.1:{port}/model.gguf"],
                dst_m,
                expected_size=len(model_bytes),
                expected_sha256=model_sha,
                item_label="测试模型",
            )
            check("坏源失败后自动回退好源并完成下载", out_m == dst_m and dst_m.read_bytes() == model_bytes)
            check("触发了 HTTP 206 Range 断点续传", half in range_hits, range_hits)

            # 取消下载应抛 DownloadCancelled 且保留 .part
            ev = threading.Event()
            ev.set()
            dst_cancel = proj / "models" / "cancel.gguf"
            dst_cancel.with_name(dst_cancel.name + ".part").write_bytes(b"PARTIAL")
            try:
                ll.download_file_resumable(
                    [f"http://127.0.0.1:{port}/model.gguf"],
                    dst_cancel,
                    expected_size=len(model_bytes),
                    cancel_event=ev,
                )
                check("取消下载应抛 DownloadCancelled", False, "未抛异常")
            except ll.DownloadCancelled:
                check("取消下载抛 DownloadCancelled 且保留断点文件",
                      dst_cancel.with_name(dst_cancel.name + ".part").is_file())

            # 解压 zip：仅提 llama-server.exe 与 .dll，跳过无关压测程序
            zip_dl = ll.download_file_resumable(
                [f"http://127.0.0.1:{port}/llama.zip"],
                proj / "runtime" / "dl.zip",
                expected_sha256=zip_sha,
            )
            rt_dir = proj / "runtime" / "llama"
            srv_bin = ll._safe_extract_llama_zip(zip_dl, rt_dir)
            check("安全解压提取 llama-server.exe 与 dll 且跳过 bench",
                  srv_bin.is_file()
                  and (rt_dir / "ggml-vulkan.dll").is_file()
                  and not (rt_dir / "llama-bench.exe").exists())

            # 防 zip-slip 路径穿越
            evil_zip = tmp_root / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.dll", b"EVIL")
            try:
                ll._safe_extract_llama_zip(evil_zip, rt_dir)
                check("防 zip-slip 应拦截非法路径", False, "未拦截")
            except ValueError:
                check("防 zip-slip 正确拦截路径穿越", True)

            # 本机外部副本导入到项目目录
            ext_dir = tmp_root / "ext"
            (ext_dir / "rt").mkdir(parents=True)
            (ext_dir / "rt" / "llama-server.exe").write_bytes(b"EXT-SRV")
            (ext_dir / "rt" / "ggml-vulkan.dll").write_bytes(b"EXT-DLL")
            ext_mdl = ext_dir / "Qwen3.5-4B-Q4_K_M.gguf"
            with ext_mdl.open("wb") as fh:
                fh.truncate(12 * 1024 * 1024)

            proj2 = tmp_root / "proj2"
            imp = ll.import_existing_to_project(
                source_server_path=str(ext_dir / "rt" / "llama-server.exe"),
                source_model_path=str(ext_mdl),
                base_dir=proj2,
            )
            check("本机已有副本可免网络导入到项目目录",
                  imp["fully_integrated"] is True
                  and (proj2 / "runtime" / "llama" / "llama-server.exe").is_file()
                  and (proj2 / "models" / "Qwen3.5-4B-Q4_K_M.gguf").is_file(),
                  imp)
        finally:
            srv.shutdown()

    # 确认 install.bat / setup_env.ps1 不强制检测或下载 Qwen3.5-4B
    setup_ps1 = (ll.BASE_DIR / "tools" / "setup_env.ps1").read_text(encoding="utf-8-sig")
    install_bat = (ll.BASE_DIR / "install.bat").read_text(encoding="utf-8")
    check("install.bat 与 setup_env.ps1 不强制检测 Qwen3.5-4B",
          "qwen3.5" not in setup_ps1.lower() and "qwen3.5" not in install_bat.lower())

    print()
    print("=== 7) GUI 集成冒烟：置顶独立卡片、旧配置迁移与进度展示（离屏） ===")
    import wechat_summary_gui as gui
    from PySide6.QtWidgets import QApplication

    with tempfile.TemporaryDirectory(prefix="wxsum_gui_ll_") as td:
        gui.CONFIG_DIR = Path(td)
        # 写入旧版试用名称，验证自动平滑迁移且无重复卡片
        (Path(td) / "ai_config.json").write_text(
            json.dumps(
                {
                    "services": {
                        "本地 Qwen3.5-4B（llama.cpp 试用）": {
                            "api_key": "",
                            "base_url": "http://127.0.0.1:0/v1",
                            "model": "qwen3.5-4b-thinking",
                        }
                    },
                    "last_service": "本地 Qwen3.5-4B（llama.cpp 试用）",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        app = QApplication.instance() or QApplication(sys.argv)
        _ = app
        win = gui.MainWindow()
        service_keys = list(gui.AIServiceConfig.SERVICES.keys())
        check("AIServiceConfig 中 Qwen3.5-4B 置顶第 1 位",
              service_keys[0] == ll.LOCAL_LLAMA_SERVICE_NAME, service_keys[:3])
        check("主界面服务下拉框中 Qwen3.5-4B 置顶第 1 位",
              win.service_combo.itemText(0) == ll.LOCAL_LLAMA_SERVICE_NAME,
              win.service_combo.itemText(0))
        first_card = win.scroll_layout.itemAt(0).widget()
        check("AI 服务配置页第 1 张卡片为独立 LocalLlamaConfigCard",
              isinstance(first_card, gui.LocalLlamaConfigCard), type(first_card).__name__)
        check("旧版试用名称平滑迁移到正式名称且选中一致",
              win.ai_config.last_service == ll.LOCAL_LLAMA_SERVICE_NAME
              and "本地 Qwen3.5-4B（llama.cpp 试用）" not in win.ai_config.configs
              and win.local_llama_card.model_combo.currentText() == "qwen3.5-4b-thinking",
              (win.ai_config.last_service, win.local_llama_card.model_combo.currentText()))

        # 验证卡片下载进度条更新与保存配置
        win.local_llama_card._on_install_progress(
            {
                "stage": "download",
                "item": "Qwen3.5-4B",
                "done": 524 * 1024 * 1024,
                "total": 2614 * 1024 * 1024,
                "speed_bps": 15.5 * 1024 * 1024,
            }
        )
        check("下载卡片进度条与速率文案正确更新",
              win.local_llama_card.progress_bar.value() == 20
              and "15.5 MB/s" in win.local_llama_card.progress_label.text(),
              (win.local_llama_card.progress_bar.value(), win.local_llama_card.progress_label.text()))

        check("本地 Qwen3.5-4B 标记免 API Key",
              gui.AIServiceConfig.requires_api_key(ll.LOCAL_LLAMA_SERVICE_NAME) is False)
        check("Ollama 也标记免 API Key",
              gui.AIServiceConfig.requires_api_key("Ollama（本地）") is False)
        check("DeepSeek 仍要求 API Key",
              gui.AIServiceConfig.requires_api_key("DeepSeek") is True)
        dcfg = gui.AIServiceConfig.default_config(ll.LOCAL_LLAMA_SERVICE_NAME)
        check("默认配置可直接开箱使用",
              dcfg["base_url"] == ll.LOCAL_LLAMA_BASE_URL and dcfg["model"] == ll.LOCAL_MODEL_DIRECT,
              dcfg)

        emitted = []
        w = gui.SummaryWorker("测试群", dcfg, "模板")
        w.progress.connect(lambda m: emitted.append(m))
        w._on_progress({"stage": "local_boot", "mode": "local-llama"})
        w._on_progress({"stage": "local_infer", "device": "GPU/16K", "thinking": False})
        w._on_progress({"stage": "chunk", "chunk_index": 1, "chunk_total": 3})
        check("SummaryWorker 正确格式化本地模型进度文案",
              len(emitted) == 3
              and "启动本地 Qwen3.5-4B" in emitted[0]
              and "GPU/16K" in emitted[1]
              and "1/3" in emitted[2],
              emitted)

    print()
    if FAILED:
        print(f"RESULT: {len(FAILED)} FAILED -> {FAILED}")
        return 1
    print("RESULT: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
