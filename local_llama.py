# -*- coding: utf-8 -*-
"""本地 Qwen3.5-4B / llama.cpp（llama-server）内置托管、下载与导入模块。

设计目标：
1. **整合进项目、按需获取**：
   - 项目内标准目录为 ``runtime/llama/``（推理引擎）与 ``models/``（模型权重）；
   - 不强制在 ``install.bat`` 中检查或下载，而是在 GUI「AI服务配置」页置顶的独立卡片里
     按需选择推理模式、指定本地 GGUF、导入本机已有副本或一键在线下载（支持断点续传、
     镜像源回退与 SHA-256 校验）。
2. **显存友好**：仅加载纯文本权重（不加载视觉 ``mmproj``，节省约 641 MB 显存），
   开启 Flash Attention + Q8 KV 缓存；启动顺序自动降级：
   ``GPU 16K -> GPU 8K -> CPU 8K``（避免与其他显卡程序冲突直接崩溃）。
3. **生命周期安全**：按需静默启动（无黑窗），随机本机端口 + 随机密钥，
   5 分钟空闲自动卸载释放显存；软件退出时通过 ``atexit`` 与窗口 ``closeEvent``
   双重确保子进程退出；推理日志重定向到 ``logs/local_llama.log``，避免管道阻塞。
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import urlparse
import urllib.error
import urllib.request
import zipfile

from loguru import logger

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"

#: GUI / 配置中标识「托管本地 llama-server」的虚拟地址（port=0 表示自动分配本地端口，兼容 http:// 校验）
LOCAL_LLAMA_BASE_URL = "http://127.0.0.1:0/v1"
LOCAL_LLAMA_SERVICE_NAME = "本地 Qwen3.5-4B（离线内置）"
#: 旧版试用名称：加载配置时自动无缝迁移到新名称，保留用户选择与历史配置
LEGACY_LOCAL_LLAMA_SERVICE_NAMES = ("本地 Qwen3.5-4B（llama.cpp 试用）",)

LOCAL_MODEL_DIRECT = "qwen3.5-4b"
LOCAL_MODEL_THINKING = "qwen3.5-4b-thinking"

DEFAULT_CONTEXT_SIZE = 16384
FALLBACK_CONTEXT_SIZE = 8192
DEFAULT_IDLE_TIMEOUT = 300.0  # 5 分钟空闲自动释放显存
STARTUP_TIMEOUT_SECONDS = 90.0
LOCAL_LLM_TIMEOUT_SECONDS = 300.0
THINKING_REASONING_BUDGET = 768
THINKING_BUDGET_MESSAGE = "思考完成，现在直接按格式要求用中文输出最终纯文本总结。"

# 16K 上下文留足系统提示词(~2k tok) + 聊天输入(~7-9k tok) + 长文输出(最高 4096 tok) 余量；
# 8K 上下文相应收紧单块上限与输出上限，触发 map-reduce 自动分块避免超窗。
MAX_INPUT_CHARS_16K = 9500
MAX_INPUT_CHARS_8K = 4800
MAX_OUTPUT_TOKENS_16K = 4096
MAX_OUTPUT_TOKENS_8K_DIRECT = 2560
MAX_OUTPUT_TOKENS_8K_THINKING = 3072

#: 经真机实测与 SHA-256 锁定的推理引擎与模型下载规格
RUNTIME_SPEC: Dict[str, Any] = {
    "id": "runtime",
    "label": "llama-server 推理引擎（Vulkan GPU 加速）",
    "tag": "b10809",
    "filename": "llama-b10809-bin-win-vulkan-x64.zip",
    "sha256": "97e50b3ef0cdd2cb4d5afd446a9006b3496bee6c0d0ba7083d32f36075771870",
    "official_urls": (
        "https://github.com/ggml-org/llama.cpp/releases/download/b10809/llama-b10809-bin-win-vulkan-x64.zip",
    ),
    "mirror_urls": (
        "https://gh-proxy.org/https://github.com/ggml-org/llama.cpp/releases/download/b10809/llama-b10809-bin-win-vulkan-x64.zip",
        "https://hk.gh-proxy.org/https://github.com/ggml-org/llama.cpp/releases/download/b10809/llama-b10809-bin-win-vulkan-x64.zip",
        "https://github.com/ggml-org/llama.cpp/releases/download/b10809/llama-b10809-bin-win-vulkan-x64.zip",
    ),
}

MODEL_SPEC: Dict[str, Any] = {
    "id": "model",
    "label": "Qwen3.5-4B-Q4_K_M 模型权重",
    "filename": "Qwen3.5-4B-Q4_K_M.gguf",
    "size": 2740937888,
    "sha256": "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
    "official_urls": (
        "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
    ),
    "mirror_urls": (
        "https://hf-mirror.com/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
        "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
    ),
}

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
_STRAY_THINK_TAG_RE = re.compile(r"</?think\s*>", re.IGNORECASE)
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)


class DownloadCancelled(RuntimeError):
    """用户取消了本地模型/推理引擎下载或导入（断点进度已保留）。"""


# --------------------------------------------------------------------------- #
# 项目目录路径
# --------------------------------------------------------------------------- #


def project_runtime_dir(base_dir: Optional[Path] = None) -> Path:
    return (Path(base_dir) if base_dir is not None else BASE_DIR) / "runtime" / "llama"


def project_models_dir(base_dir: Optional[Path] = None) -> Path:
    return (Path(base_dir) if base_dir is not None else BASE_DIR) / "models"


def project_server_path(base_dir: Optional[Path] = None) -> Path:
    return project_runtime_dir(base_dir) / "llama-server.exe"


def project_model_path(base_dir: Optional[Path] = None) -> Path:
    return project_models_dir(base_dir) / str(MODEL_SPEC["filename"])


# --------------------------------------------------------------------------- #
# 通用工具函数（URL 识别 / 思考标签清理 / 推理参数）
# --------------------------------------------------------------------------- #


def is_local_llama_url(base_url: Optional[str]) -> bool:
    """判断配置是否指向本项目托管的本地 llama-server。"""
    text = str(base_url or "").strip().lower()
    if not text:
        return False
    if text.startswith("local-llama://"):
        return True
    try:
        parsed = urlparse(text)
    except Exception:
        return False
    return (
        parsed.scheme in ("http", "https")
        and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
        and parsed.port == 0
    )


def is_local_loopback_url(base_url: Optional[str]) -> bool:
    """判断 base_url 是否为本机服务（无需强制填写 API Key）。"""
    text = str(base_url or "").strip()
    if not text:
        return False
    if is_local_llama_url(text):
        return True
    try:
        parsed = urlparse(text)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def is_thinking_model(model_name: Optional[str]) -> bool:
    """模型名含 ``think``（如 ``qwen3.5-4b-thinking``）时开启有限预算思考模式。"""
    return "think" in str(model_name or "").lower()


def strip_thinking_tags(text: Optional[str]) -> str:
    """剥离模型输出中可能残留的 ``<think>...</think>`` 思考块，避免发到群聊。"""
    if not text:
        return ""
    cleaned = str(text)
    # 若前面只有闭合标签（某些模板把开头 <think> 放在 prompt 里），取最后一个 </think> 之后
    if "</think>" in cleaned.lower() and not re.search(r"<think\b", cleaned, re.IGNORECASE):
        cleaned = re.split(r"</think\s*>", cleaned, flags=re.IGNORECASE)[-1]
    cleaned = _THINK_BLOCK_RE.sub("", cleaned)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    cleaned = _STRAY_THINK_TAG_RE.sub("", cleaned)
    return cleaned.strip()


def recommended_max_input_chars(context_size: int) -> int:
    """根据当前实际启动的上下文大小返回安全的单块字符上限。"""
    if context_size >= 16384:
        return MAX_INPUT_CHARS_16K
    if context_size >= 12288:
        return 7200
    return MAX_INPUT_CHARS_8K


def build_request_options(
    model_name: Optional[str],
    *,
    context_size: int = DEFAULT_CONTEXT_SIZE,
) -> Dict[str, Any]:
    """返回传给 OpenAI 兼容接口的本地 Qwen3.5-4B 推荐参数。"""
    thinking = is_thinking_model(model_name)
    extra_body: Dict[str, Any] = {
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    if thinking:
        extra_body["reasoning_budget_tokens"] = THINKING_REASONING_BUDGET

    if context_size >= 16384:
        max_tokens = MAX_OUTPUT_TOKENS_16K
    else:
        max_tokens = MAX_OUTPUT_TOKENS_8K_THINKING if thinking else MAX_OUTPUT_TOKENS_8K_DIRECT

    return {
        "thinking": thinking,
        "temperature": 0.5 if thinking else 0.3,
        "max_tokens": max_tokens,
        "timeout": LOCAL_LLM_TIMEOUT_SECONDS,
        "max_input_chars": recommended_max_input_chars(context_size),
        "extra_body": extra_body,
    }


# --------------------------------------------------------------------------- #
# 自动发现本机 llama-server 与 Qwen3.5-4B 模型文件
# --------------------------------------------------------------------------- #


def _external_server_candidates() -> List[Path]:
    """在系统 PATH 中查找已安装的外部 llama-server（不依赖任何私有目录）。"""
    paths: List[Path] = []
    for exe in ("llama-server.exe", "llama-server"):
        found = shutil.which(exe)
        if found:
            paths.append(Path(found))
    return paths


def _external_model_candidates() -> List[Path]:
    """在标准 llama.cpp 用户缓存目录中查找已有的同名 GGUF 模型。"""
    filename = str(MODEL_SPEC["filename"])
    return [
        Path.home() / ".cache" / "llama.cpp" / filename,
    ]


def _is_under_dir(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except Exception:
        return False


def _first_existing_file(candidates: Sequence[Path], *, min_bytes: int = 1) -> Optional[Path]:
    for cand in candidates:
        try:
            if cand.is_file() and cand.stat().st_size >= min_bytes:
                return cand
        except OSError:
            continue
    return None


def discover_local_llama(
    *,
    server_path: Optional[str] = None,
    model_path: Optional[str] = None,
    base_dir: Optional[Path] = None,
    include_external: bool = True,
) -> Dict[str, Any]:
    """查找可用的 ``llama-server`` 与 ``Qwen3.5-4B`` GGUF 文件，并区分项目内置与外部副本。"""
    root = Path(base_dir) if base_dir is not None else BASE_DIR
    proj_rt_dir = project_runtime_dir(root)
    proj_md_dir = project_models_dir(root)

    # 1) 推理引擎候选：显式/环境变量 -> 项目内置 -> 本机外部副本
    explicit_servers: List[Path] = []
    for raw in (server_path, os.environ.get("WECHAT_SUMMARY_LLAMA_SERVER")):
        if raw and str(raw).strip():
            explicit_servers.append(Path(str(raw).strip()))

    proj_servers = [
        proj_rt_dir / "llama-server.exe",
        root / "runtime" / "win-x64" / "llama" / "llama-server.exe",
    ]
    ext_servers = _external_server_candidates() if include_external else []

    proj_server = _first_existing_file(proj_servers, min_bytes=1)
    ext_server = _first_existing_file(
        [p for p in ext_servers if not _is_under_dir(p, root)], min_bytes=1
    )
    found_server = _first_existing_file(explicit_servers, min_bytes=1) or proj_server or ext_server
    server_in_project = bool(found_server is not None and _is_under_dir(found_server, root))

    # 2) 模型文件候选：显式/环境变量 -> 项目内置 -> 本机外部副本
    min_model_bytes = 10 * 1024 * 1024
    explicit_models: List[Path] = []
    for raw in (model_path, os.environ.get("WECHAT_SUMMARY_LLAMA_MODEL")):
        if raw and str(raw).strip():
            explicit_models.append(Path(str(raw).strip()))

    proj_models = [proj_md_dir / str(MODEL_SPEC["filename"])]
    if proj_md_dir.is_dir():
        for gguf in sorted(proj_md_dir.glob("*.gguf")):
            if "mmproj" not in gguf.name.lower() and gguf not in proj_models:
                proj_models.append(gguf)

    ext_models = _external_model_candidates() if include_external else []

    proj_model = _first_existing_file(proj_models, min_bytes=min_model_bytes)
    ext_model = _first_existing_file(
        [p for p in ext_models if not _is_under_dir(p, root)], min_bytes=min_model_bytes
    )
    found_model = _first_existing_file(explicit_models, min_bytes=min_model_bytes) or proj_model or ext_model
    model_in_project = bool(found_model is not None and _is_under_dir(found_model, root))

    # 断点文件进度（便于 UI 提示可续传）
    part_path = (proj_md_dir / str(MODEL_SPEC["filename"])).with_name(
        f"{MODEL_SPEC['filename']}.part"
    )
    model_part_mb = 0.0
    try:
        if part_path.is_file():
            model_part_mb = round(part_path.stat().st_size / (1024 * 1024), 1)
    except OSError:
        model_part_mb = 0.0

    missing: List[str] = []
    if found_server is None:
        missing.append("llama-server.exe（请在「AI服务配置」顶部卡片点击下载）")
    if found_model is None:
        missing.append("Qwen3.5-4B-Q4_K_M.gguf（请在「AI服务配置」顶部卡片点击下载或选择本地模型）")

    size_mb = 0.0
    if found_model is not None:
        try:
            size_mb = round(found_model.stat().st_size / (1024 * 1024), 1)
        except OSError:
            size_mb = 0.0

    return {
        "ready": found_server is not None and found_model is not None,
        "fully_integrated": server_in_project and model_in_project,
        "server_path": str(found_server) if found_server else "",
        "server_in_project": server_in_project,
        "external_server_path": str(ext_server) if ext_server else "",
        "model_path": str(found_model) if found_model else "",
        "model_in_project": model_in_project,
        "external_model_path": str(ext_model) if ext_model else "",
        "model_name": found_model.name if found_model else "",
        "model_size_mb": size_mb,
        "model_part_mb": model_part_mb,
        "missing": missing,
    }


# --------------------------------------------------------------------------- #
# 下载、校验与项目内导入（支持断点续传、镜像回退、安全解压、取消）
# --------------------------------------------------------------------------- #


def _emit_progress(
    callback: Optional[Callable[[Dict[str, Any]], None]],
    **payload: Any,
) -> None:
    if callback is None:
        return
    try:
        callback(payload)
    except Exception:  # noqa: BLE001 - UI 回调不阻断下载
        pass


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("用户已取消下载（已完成部分进度已保留，下次可断点续传）")


def sha256_file(
    path: Path,
    *,
    cancel_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    item_label: str = "",
) -> str:
    """分块计算文件 SHA-256，支持取消与进度上报。"""
    digest = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    last_emit = 0.0
    with path.open("rb") as fh:
        while True:
            _check_cancel(cancel_event)
            chunk = fh.read(4 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            done += len(chunk)
            now = time.monotonic()
            if progress is not None and (now - last_emit >= 0.25 or done >= total):
                last_emit = now
                _emit_progress(
                    progress,
                    stage="verify",
                    item=item_label or path.name,
                    done=done,
                    total=total,
                    message=f"正在校验 {item_label or path.name} 完整性…",
                )
    return digest.hexdigest()


def download_file_resumable(
    urls: Sequence[str],
    dest_path: Path,
    *,
    expected_size: Optional[int] = None,
    expected_sha256: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    item_label: str = "",
    timeout: float = 30.0,
) -> Path:
    """支持断点续传、多源镜像回退与 SHA-256 校验的流式文件下载。"""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_name(dest_path.name + ".part")
    label = item_label or dest_path.name

    # 若目标已存在且满足大小与校验，直接复用
    if dest_path.is_file():
        size_ok = expected_size is None or dest_path.stat().st_size == expected_size
        if size_ok:
            if not expected_sha256:
                return dest_path
            if (
                sha256_file(
                    dest_path,
                    cancel_event=cancel_event,
                    progress=progress,
                    item_label=label,
                ).lower()
                == expected_sha256.lower()
            ):
                return dest_path

    last_errors: List[str] = []
    for idx, url in enumerate(urls, 1):
        _check_cancel(cancel_event)
        offset = 0
        if part_path.is_file():
            offset = part_path.stat().st_size
            if expected_size is not None and offset > expected_size:
                part_path.unlink(missing_ok=True)
                offset = 0

        # .part 已经下完（例如上次校验前中断），先直接校验免重下
        if expected_size is not None and offset == expected_size and part_path.is_file():
            if not expected_sha256 or (
                sha256_file(
                    part_path,
                    cancel_event=cancel_event,
                    progress=progress,
                    item_label=label,
                ).lower()
                == expected_sha256.lower()
            ):
                os.replace(part_path, dest_path)
                return dest_path
            part_path.unlink(missing_ok=True)
            offset = 0

        headers = {"User-Agent": "wechat-summary-assistant/1.0"}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"

        _emit_progress(
            progress,
            stage="connect",
            item=label,
            done=offset,
            total=expected_size or 0,
            message=f"正在连接下载源 ({idx}/{len(urls)})：{label}…",
        )

        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status == 206:
                    cr = resp.headers.get("Content-Range", "")
                    m = _CONTENT_RANGE_RE.match(cr.strip())
                    if not m or int(m.group(1)) != offset:
                        raise RuntimeError(f"服务器返回的断点范围不匹配：{cr!r}")
                    total = int(m.group(3)) if m.group(3).isdigit() else (expected_size or 0)
                    mode = "ab"
                elif status == 200:
                    offset = 0
                    cl = resp.headers.get("Content-Length")
                    total = int(cl) if (cl and cl.isdigit()) else (expected_size or 0)
                    mode = "wb"
                else:
                    raise RuntimeError(f"HTTP 状态码异常：{status}")

                t_start = time.monotonic()
                session_bytes = 0
                last_emit = 0.0
                with part_path.open(mode) as out_fh:
                    while True:
                        _check_cancel(cancel_event)
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        if expected_size is not None and offset + len(chunk) > expected_size:
                            raise RuntimeError("下载数据超出预期文件大小")
                        out_fh.write(chunk)
                        offset += len(chunk)
                        session_bytes += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.25:
                            last_emit = now
                            elapsed = max(0.05, now - t_start)
                            _emit_progress(
                                progress,
                                stage="download",
                                item=label,
                                done=offset,
                                total=total or expected_size or 0,
                                speed_bps=session_bytes / elapsed,
                                message=f"正在下载 {label}…",
                            )
                _emit_progress(
                    progress,
                    stage="download",
                    item=label,
                    done=offset,
                    total=total or expected_size or offset,
                    speed_bps=session_bytes / max(0.05, time.monotonic() - t_start),
                    message=f"{label} 下载完成，准备校验…",
                )

            if expected_size is not None and part_path.stat().st_size != expected_size:
                raise RuntimeError(
                    f"下载中断（已下载 {part_path.stat().st_size} / {expected_size} 字节，已保留续传进度）"
                )

            if expected_sha256:
                actual_hash = sha256_file(
                    part_path,
                    cancel_event=cancel_event,
                    progress=progress,
                    item_label=label,
                )
                if actual_hash.lower() != expected_sha256.lower():
                    part_path.unlink(missing_ok=True)
                    raise RuntimeError("SHA-256 校验失败，已清理损坏临时文件")

            _check_cancel(cancel_event)
            os.replace(part_path, dest_path)
            return dest_path

        except DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            # HTTP 416（Range 越界）清理 .part 避免卡死
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
                part_path.unlink(missing_ok=True)
            last_errors.append(f"源 {idx} 失败：{exc}")
            logger.warning("下载 {} 时源 {} 失败（{}），尝试下一个源…", label, idx, exc)

    raise RuntimeError(f"下载 {label} 失败（已尝试 {len(urls)} 个源）：\n" + "\n".join(last_errors))


def _safe_extract_llama_zip(
    zip_path: Path,
    target_dir: Path,
    *,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """安全解压 llama-server.exe 与依赖 DLL 到 ``runtime/llama/``（防 zip-slip）。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()
    extracted_server: Optional[Path] = None

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            _check_cancel(cancel_event)
            if info.is_dir():
                continue
            member_path = (target_dir / info.filename).resolve()
            if not _is_under_dir(member_path, target_root):
                raise ValueError(f"压缩包包含非法路径：{info.filename}")

            base = Path(info.filename).name
            lower = base.lower()
            # 仅提取运行 llama-server 所需的程序、DLL 与许可证，避免冗余压测工具占空间
            if not (lower == "llama-server.exe" or lower.endswith(".dll") or lower.startswith("license")):
                continue

            dest = target_dir / base
            with zf.open(info, "r") as src_fh, dest.open("wb") as dst_fh:
                shutil.copyfileobj(src_fh, dst_fh, length=1024 * 1024)
            if lower == "llama-server.exe":
                extracted_server = dest

    if extracted_server is None or not extracted_server.is_file():
        raise RuntimeError("压缩包中未找到 llama-server.exe")
    return extracted_server


def _copy_file_with_progress(
    src: Path,
    dst: Path,
    *,
    cancel_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    item_label: str = "",
) -> Path:
    """流式复制大文件到项目目录（写 .part 后原子替换，支持进度与取消）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dst.resolve():
        return dst
    part = dst.with_name(dst.name + ".part")
    total = src.stat().st_size
    done = 0
    t0 = time.monotonic()
    last_emit = 0.0
    label = item_label or dst.name

    try:
        with src.open("rb") as rfh, part.open("wb") as wfh:
            while True:
                _check_cancel(cancel_event)
                buf = rfh.read(4 * 1024 * 1024)
                if not buf:
                    break
                wfh.write(buf)
                done += len(buf)
                now = time.monotonic()
                if now - last_emit >= 0.2 or done >= total:
                    last_emit = now
                    _emit_progress(
                        progress,
                        stage="copy",
                        item=label,
                        done=done,
                        total=total,
                        speed_bps=done / max(0.05, now - t0),
                        message=f"正在导入 {label} 到项目目录…",
                    )
        _check_cancel(cancel_event)
        os.replace(part, dst)
        return dst
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def import_existing_to_project(
    *,
    source_server_path: Optional[str] = None,
    source_model_path: Optional[str] = None,
    base_dir: Optional[Path] = None,
    cancel_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """把本机其他目录已有的 llama-server 与 Qwen3.5-4B 副本复制到本项目内目录（免网络）。"""
    root = Path(base_dir) if base_dir is not None else BASE_DIR
    disc = discover_local_llama(
        server_path=source_server_path,
        model_path=source_model_path,
        base_dir=root,
    )

    if base_dir is None:
        stop_local_llama()

    # 1) 导入推理引擎目录
    if not disc["server_in_project"]:
        src_srv_raw = source_server_path or disc["external_server_path"] or disc["server_path"]
        if src_srv_raw and Path(src_srv_raw).is_file():
            src_srv = Path(src_srv_raw)
            target_rt = project_runtime_dir(root)
            target_rt.mkdir(parents=True, exist_ok=True)
            files = [
                f
                for f in src_srv.parent.iterdir()
                if f.is_file()
                and (
                    f.name.lower() == "llama-server.exe"
                    or f.suffix.lower() == ".dll"
                    or f.name.lower().startswith("license")
                )
            ]
            total_bytes = sum(f.stat().st_size for f in files)
            copied = 0
            for f in files:
                _check_cancel(cancel_event)
                dst = target_rt / f.name
                if f.resolve() != dst.resolve():
                    shutil.copy2(f, dst)
                copied += f.stat().st_size
                _emit_progress(
                    progress,
                    stage="copy",
                    item=str(RUNTIME_SPEC["label"]),
                    done=copied,
                    total=total_bytes,
                    message="正在导入 llama-server 推理引擎到项目目录…",
                )

    # 2) 导入模型文件
    if not disc["model_in_project"]:
        src_mdl_raw = source_model_path or disc["external_model_path"] or disc["model_path"]
        if src_mdl_raw and Path(src_mdl_raw).is_file():
            src_mdl = Path(src_mdl_raw)
            dst_mdl = project_models_dir(root) / src_mdl.name
            _copy_file_with_progress(
                src_mdl,
                dst_mdl,
                cancel_event=cancel_event,
                progress=progress,
                item_label=src_mdl.name,
            )

    return discover_local_llama(base_dir=root)


def install_local_components(
    *,
    source: str = "mirror",
    install_runtime: bool = True,
    install_model: bool = True,
    force: bool = False,
    base_dir: Optional[Path] = None,
    cancel_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    runtime_urls: Optional[Sequence[str]] = None,
    model_urls: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """在线下载并校验安装 ``llama-server`` 与 ``Qwen3.5-4B-Q4_K_M.gguf`` 到本项目目录。"""
    root = Path(base_dir) if base_dir is not None else BASE_DIR
    use_mirror = str(source or "mirror").strip().lower() != "official"
    disc = discover_local_llama(base_dir=root, include_external=False)

    # 1) 下载并解压推理引擎
    if install_runtime and (force or not disc["server_in_project"]):
        if base_dir is None:
            stop_local_llama()
        rt_urls = list(runtime_urls) if runtime_urls is not None else list(
            RUNTIME_SPEC["mirror_urls"] if use_mirror else RUNTIME_SPEC["official_urls"]
        )
        zip_cache = project_runtime_dir(root).parent / str(RUNTIME_SPEC["filename"])
        downloaded_zip = download_file_resumable(
            rt_urls,
            zip_cache,
            expected_sha256=str(RUNTIME_SPEC["sha256"]),
            cancel_event=cancel_event,
            progress=progress,
            item_label=str(RUNTIME_SPEC["label"]),
        )
        _emit_progress(
            progress,
            stage="extract",
            item=str(RUNTIME_SPEC["label"]),
            done=0,
            total=0,
            message="正在解压 llama-server 到 runtime/llama/…",
        )
        _safe_extract_llama_zip(
            downloaded_zip,
            project_runtime_dir(root),
            cancel_event=cancel_event,
        )
        try:
            downloaded_zip.unlink(missing_ok=True)
        except OSError:
            pass

    # 2) 下载并校验 Qwen3.5-4B GGUF
    if install_model and (force or not disc["model_in_project"]):
        md_urls = list(model_urls) if model_urls is not None else list(
            MODEL_SPEC["mirror_urls"] if use_mirror else MODEL_SPEC["official_urls"]
        )
        dst_model = project_model_path(root)
        download_file_resumable(
            md_urls,
            dst_model,
            expected_size=int(MODEL_SPEC["size"]),
            expected_sha256=str(MODEL_SPEC["sha256"]),
            cancel_event=cancel_event,
            progress=progress,
            item_label=str(MODEL_SPEC["label"]),
        )

    return discover_local_llama(base_dir=root)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _check_health(port: int, api_key: str, timeout: float = 1.5) -> bool:
    url = f"http://127.0.0.1:{port}/health"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 生命周期托管器：按需启动 + 自动降级 + 空闲卸载 + 退出清理
# --------------------------------------------------------------------------- #


class LocalLlamaManager:
    """线程安全的本地 ``llama-server`` 生命周期管理器。"""

    def __init__(self, idle_timeout: float = DEFAULT_IDLE_TIMEOUT) -> None:
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._log_file: Optional[Any] = None
        self._port: int = 0
        self._api_key: str = ""
        self._context_size: int = 0
        self._device: str = ""
        self._server_path: str = ""
        self._model_path: str = ""
        self._idle_timeout: float = max(10.0, float(idle_timeout))
        self._idle_timer: Optional[threading.Timer] = None
        self._active_requests: int = 0

    # -- 对外状态 ------------------------------------------------------------

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def status(self, *, model_path: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            return {
                "running": running,
                "pid": self._proc.pid if running and self._proc is not None else None,
                "port": self._port if running else 0,
                "context_size": self._context_size if running else 0,
                "device": self._device if running else "",
                "model_path": self._model_path if running else "",
                "active_requests": self._active_requests,
                "idle_timeout": self._idle_timeout,
                "discovery": discover_local_llama(model_path=model_path),
            }

    # -- 启动与复用 ----------------------------------------------------------

    def _cancel_idle_timer_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _schedule_idle_timer_locked(self) -> None:
        self._cancel_idle_timer_locked()
        if self._proc is None or self._proc.poll() is not None:
            return
        if self._active_requests > 0:
            return
        timer = threading.Timer(self._idle_timeout, self._on_idle_timeout)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _on_idle_timeout(self) -> None:
        with self._lock:
            if self._active_requests > 0:
                return
            if self._proc is None or self._proc.poll() is not None:
                return
            logger.info(
                "本地 Qwen3.5-4B 已空闲超过 {:.0f} 秒，自动卸载进程以释放显存",
                self._idle_timeout,
            )
            self._stop_locked()

    def _build_launch_profiles(
        self,
        preferred_ctx: Optional[int],
    ) -> List[Tuple[str, int, bool, str]]:
        ctx_main = int(preferred_ctx) if preferred_ctx else DEFAULT_CONTEXT_SIZE
        profiles: List[Tuple[str, int, bool, str]] = [
            ("auto", ctx_main, True, f"GPU/{ctx_main // 1024}K"),
        ]
        if ctx_main > FALLBACK_CONTEXT_SIZE:
            profiles.append(
                ("auto", FALLBACK_CONTEXT_SIZE, True, f"GPU/{FALLBACK_CONTEXT_SIZE // 1024}K")
            )
        profiles.append(
            (
                "0",
                min(ctx_main, FALLBACK_CONTEXT_SIZE),
                False,
                f"CPU/{min(ctx_main, FALLBACK_CONTEXT_SIZE) // 1024}K",
            )
        )
        return profiles

    def _launch_once(
        self,
        server_path: Path,
        model_path: Path,
        *,
        ngl: str,
        ctx_size: int,
        kv_quant: bool,
        cancel: Optional[Any] = None,
    ) -> Tuple[subprocess.Popen, Any, int, str]:
        port = _find_free_port()
        api_key = secrets.token_hex(24)
        cmd = [
            str(server_path),
            "-m", str(model_path),
            "-c", str(ctx_size),
            "-fa", "on",
            "-ngl", ngl,
            "--host", "127.0.0.1",
            "--port", str(port),
            "--offline",
            "--parallel", "1",
            "--no-webui",
            "--no-context-shift",
            "--reasoning-format", "deepseek",
            "--reasoning-budget-message", THINKING_BUDGET_MESSAGE,
            "--chat-template-kwargs", '{"enable_thinking":false}',
        ]
        if kv_quant:
            cmd.extend(["-ctk", "q8_0", "-ctv", "q8_0"])

        env = dict(os.environ)
        env["LLAMA_API_KEY"] = api_key

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOG_DIR / "local_llama.log"
        log_fh = open(log_path, "a", encoding="utf-8", errors="replace")
        log_fh.write(
            f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] launch ngl={ngl} ctx={ctx_size} port={port}\n"
        )
        log_fh.flush()

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(server_path.parent),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log_fh,
                creationflags=creationflags,
            )
        except Exception:
            log_fh.close()
            raise

        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        try:
            while time.monotonic() < deadline:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                if proc.poll() is not None:
                    raise RuntimeError(f"llama-server 提前退出（code={proc.returncode}）")
                if _check_health(port, api_key, timeout=1.5):
                    return proc, log_fh, port, api_key
                time.sleep(0.25)
            raise TimeoutError(f"llama-server 启动超过 {STARTUP_TIMEOUT_SECONDS:.0f} 秒未就绪")
        except BaseException:
            self._terminate_proc(proc, log_fh)
            raise

    @staticmethod
    def _terminate_proc(proc: Optional[subprocess.Popen], log_fh: Optional[Any]) -> None:
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2.0)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"停止 llama-server 时忽略异常：{exc}")
        if log_fh is not None:
            try:
                log_fh.close()
            except Exception:  # noqa: BLE001
                pass

    def _stop_locked(self) -> bool:
        self._cancel_idle_timer_locked()
        had_proc = self._proc is not None and self._proc.poll() is None
        self._terminate_proc(self._proc, self._log_file)
        self._proc = None
        self._log_file = None
        self._port = 0
        self._api_key = ""
        self._context_size = 0
        self._device = ""
        self._server_path = ""
        self._model_path = ""
        return had_proc

    def stop(self) -> bool:
        """立即停止本地 llama-server 并释放显存。"""
        with self._lock:
            stopped = self._stop_locked()
            if stopped:
                logger.info("已停止本地 Qwen3.5-4B 推理进程并释放显存")
            return stopped

    def ensure_running(
        self,
        *,
        server_path: Optional[str] = None,
        model_path: Optional[str] = None,
        context_size: Optional[int] = None,
        cancel: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """确保本地 llama-server 已就绪；按需冷启动并在显存不足时自动降级。"""
        with self._lock:
            self._cancel_idle_timer_locked()
            info = discover_local_llama(server_path=server_path, model_path=model_path)

            # 若用户换了自定义 GGUF 模型路径，先重启以加载新权重（统一路径斜杠与大小写避免 Qt 路径误触发重启）
            if (
                self._proc is not None
                and self._proc.poll() is None
                and info["model_path"]
                and self._model_path
                and os.path.normcase(os.path.normpath(info["model_path"]))
                != os.path.normcase(os.path.normpath(self._model_path))
            ):
                logger.info("检测到本地模型路径变更，重启 llama-server 加载新模型…")
                self._stop_locked()

            if (
                self._proc is not None
                and self._proc.poll() is None
                and _check_health(self._port, self._api_key, timeout=1.5)
            ):
                return {
                    "base_url": f"http://127.0.0.1:{self._port}/v1",
                    "api_key": self._api_key,
                    "context_size": self._context_size,
                    "device": self._device,
                    "cold_started": False,
                }

            if self._proc is not None:
                self._stop_locked()

            if not info["ready"]:
                raise RuntimeError(
                    "尚未安装本地 Qwen3.5-4B 所需组件：\n· "
                    + "\n· ".join(info["missing"])
                    + "\n\n请切换到「AI服务配置」标签页，在顶部的「本地 Qwen3.5-4B（离线内置）」卡片中点击一键下载或导入。"
                )

            srv = Path(info["server_path"])
            mdl = Path(info["model_path"])
            profiles = self._build_launch_profiles(context_size)
            errors: List[str] = []

            for ngl, ctx, kv_quant, label in profiles:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                t0 = time.monotonic()
                logger.info("正在启动本地 Qwen3.5-4B（模式={}，模型={}）…", label, mdl.name)
                try:
                    proc, log_fh, port, api_key = self._launch_once(
                        srv,
                        mdl,
                        ngl=ngl,
                        ctx_size=ctx,
                        kv_quant=kv_quant,
                        cancel=cancel,
                    )
                except Exception as exc:  # noqa: BLE001
                    if exc.__class__.__name__ == "JobCancelled":
                        raise
                    errors.append(f"{label}: {exc}")
                    logger.warning("本地模型以 {} 启动失败（{}），尝试下一档降级…", label, exc)
                    continue

                elapsed = time.monotonic() - t0
                self._proc = proc
                self._log_file = log_fh
                self._port = port
                self._api_key = api_key
                self._context_size = ctx
                self._device = label
                self._server_path = str(srv)
                self._model_path = str(mdl)
                logger.info(
                    "本地 Qwen3.5-4B 已就绪（模式={}，耗时 {:.1f}s，端口={}）",
                    label,
                    elapsed,
                    port,
                )
                return {
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "api_key": api_key,
                    "context_size": ctx,
                    "device": label,
                    "cold_started": True,
                }

            raise RuntimeError(
                "本地 Qwen3.5-4B 启动失败（已尝试 GPU/CPU 所有档位）：\n"
                + "\n".join(errors)
                + f"\n详细日志见：{LOG_DIR / 'local_llama.log'}"
            )

    @contextmanager
    def lease(
        self,
        *,
        server_path: Optional[str] = None,
        model_path: Optional[str] = None,
        context_size: Optional[int] = None,
        cancel: Optional[Any] = None,
    ) -> Iterator[Dict[str, Any]]:
        """租用本地推理服务：调用期间冻结空闲计时，结束后重新开始 5 分钟空闲倒计时。"""
        endpoint = self.ensure_running(
            server_path=server_path,
            model_path=model_path,
            context_size=context_size,
            cancel=cancel,
        )
        with self._lock:
            self._active_requests += 1
            self._cancel_idle_timer_locked()
        try:
            yield endpoint
        finally:
            with self._lock:
                self._active_requests = max(0, self._active_requests - 1)
                if self._active_requests == 0:
                    self._schedule_idle_timer_locked()


# --------------------------------------------------------------------------- #
# 模块级单例与进程退出兜底
# --------------------------------------------------------------------------- #

_MANAGER: Optional[LocalLlamaManager] = None
_MANAGER_LOCK = threading.Lock()


def get_manager() -> LocalLlamaManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = LocalLlamaManager()
        return _MANAGER


def stop_local_llama() -> bool:
    """供 GUI 退出按钮 / closeEvent / atexit 调用的快捷释放入口。"""
    with _MANAGER_LOCK:
        mgr = _MANAGER
    if mgr is None:
        return False
    return mgr.stop()


atexit.register(stop_local_llama)
