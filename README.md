<div align="center">

# WeChat Summary Tools（微信群聊总结工具）

**面向 Windows 微信 4.x 的本地 / 云端双引擎群聊总结助手：自动读取指定时间段聊天记录，一键整理为可直接发回微信的纯文本结构化纪要。**

全程基于 Windows UI Automation 只读操作本机已登录的微信桌面客户端，不破解协议、不注入代码、不修改微信文件；支持 **内置本地 Qwen3.5-4B 离线模型** 与 **DeepSeek / Kimi / 通义千问等 13 家 AI 服务**。

[![Release](https://img.shields.io/github/v/release/xerathLuo/WeChat_summary_tools?style=flat-square&color=0066cc)](https://github.com/xerathLuo/WeChat_summary_tools/releases)
[![Stars](https://img.shields.io/github/stars/xerathLuo/WeChat_summary_tools?style=flat-square)](https://github.com/xerathLuo/WeChat_summary_tools/stargazers)
[![Last Commit](https://img.shields.io/github/last-commit/xerathLuo/WeChat_summary_tools?style=flat-square)](https://github.com/xerathLuo/WeChat_summary_tools/commits)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078d4?style=flat-square)](#环境要求)
[![Python](https://img.shields.io/badge/python-3.9%20~%203.13-3776ab?style=flat-square)](#环境要求)
[![Local LLM](https://img.shields.io/badge/Local%20LLM-Qwen3.5--4B%20%2F%20llama.cpp-10a37f?style=flat-square)](#本地离线模型qwen35-4b)
[![License](https://img.shields.io/badge/license-学习研究用途-lightgrey?style=flat-square)](#许可与免责)

</div>

---

## 界面预览

![微信群聊总结工具主界面](docs/演示截图.png)

---

## 核心特性

- 🧠 **置顶内置本地模型（Qwen3.5-4B · 离线免 API Key）**：
  - 在「AI服务配置」页顶部提供独立管理卡片（不强制在 `install.bat` 中检测或下载）；
  - 支持国内镜像（HF-Mirror / GitHub 镜像）与官方直连一键下载，内置 **HTTP 断点续传** 与 **SHA-256 完整性校验**，也可手动选择本机已有 `.gguf` 文件；
  - 纯文本加载（不占视觉投影显存），支持 Vulkan GPU 加速，按需静默启动并自动降级（`GPU/16K → GPU/8K → CPU/8K`），空闲 5 分钟自动卸载释放显存；
  - 提供 `qwen3.5-4b`（直出，推荐）与 `qwen3.5-4b-thinking`（限预算思考）双模式，自动剥离 `<think>` 标签防泄露。
- 🔎 **微信会话自动识别与可搜索下拉框**：
  - 启动时静默只读获取当前打开的聊天窗口与微信左侧可见会话（自动过滤公众号、服务通知、折叠栏等非聊天项），支持下拉点选、关键词模糊筛选、一键刷新与最近群聊持久化记忆。
- ⚡ **微信 4.x 极速滚动抓取引擎**：
  - 自动热激活微信 4.1+ 无障碍闸门（无需降级微信）；
  - 双读取模式：**精准提速**（增量去重、保留 100% 发言人、异常自动回退）与 **超极速纯内容**（1ms UIA 直读正文，零中键点击）；
  - 进程内纯内存增量缓存（绝不将聊天明文落盘，关闭软件即清空），切换提示词模板或横向对比云端/本地模型时可秒级复用；
  - 支持历史区间快进与自适应滚轮步长防漏；抓取途中随时按 `Esc` / `空格` 或点「中止」协作式停止。
- 📝 **长文总结防截断与自动无缝续写**：
  - 针对深度长文模板放宽输出上限（16K 本地档 `max_tokens=4096`），并在核心层检测 `finish_reason == "length"` 自动发起无缝续写与接缝去重，本地与云端模型通用。
- 🧩 **19 套场景化提示词模板 + 微信纯文本排版**：
  - 覆盖通用、私人社交、工作协作、学习与行业、社区与运营五类场景，内建防幻觉、防提示词注入、隐私脱敏规则；
  - `wechat_text.py` 在预览与发送前确定性移除 Markdown 符号，保证「预览所见 = 微信所发」。
- 🛠️ **一键自愈安装与无黑窗启动**：
  - 双击 `install.bat` 自动检测并补齐 Python 3.12（并行安装不改默认 PATH）、VC++ 运行库、`.venv` 虚拟环境（目录移动自动重建）与多源镜像依赖安装；
  - 双击 `run.bat` 默认使用 `pythonw.exe` 无黑窗启动（支持 `run.bat --console` 排障）。
- 🔌 **13 家 AI 服务预设（云端 + 本地）**：
  - 涵盖本地 Qwen3.5-4B、DeepSeek、Kimi、通义千问、智谱 GLM、豆包、MiniMax、腾讯 TokenHub、阶跃星辰、硅基流动、OpenRouter、OpenAI、Ollama，且支持任意免 Key 的本地 OpenAI 兼容端点（`localhost` / `127.0.0.1`）。
- 🧪 **7 套离线回归测试**：
  - 不接触真实微信与网络即可验证抓取引擎、读取提速、安装脚本、本地模型托管/续传/续写、Markdown 清洗与 GUI 交互。

---

## 快速开始

### 1. 获取源码

```bat
git clone https://github.com/xerathLuo/WeChat_summary_tools.git
cd WeChat_summary_tools
```

### 2. 一键安装环境

双击根目录的 `install.bat`（底层调用 `tools\setup_env.ps1`），脚本会自动完成：
1. 查找或并行安装兼容的 Python 3.12（`3.9 ~ 3.13`，跳过不兼容的 Python 3.14）；
2. 检测并补齐 Visual C++ 2015–2022 x64 运行库；
3. 创建或自动修复 `.venv` 虚拟环境；
4. 安装 `requirements.txt`（官方源 → 清华镜像 → 阿里云镜像自动回退）；
5. 检测本机微信桌面客户端并执行 `check_env.py` 自检。

> 常用参数：`install.bat --check-only`（仅检查环境）、`install.bat --rebuild`（强制重建 `.venv`）。  
> **说明**：`install.bat` **不会**强制检测或下载本地大模型，需要离线模型时在软件内按需下载即可。

### 3. 启动与使用

1. 确保 PC 版微信 4.x 已登录；
2. 双击 `run.bat` 启动图形界面（无黑窗；排障可执行 `run.bat --console`）；
3. 进入「**AI服务配置**」标签页：
   - **离线免费方案**：直接在最顶部的「**本地 Qwen3.5-4B（离线内置）**」卡片点「一键下载到项目」（或点「选择 GGUF…」指定本地模型）；
   - **云端方案**：为任意云端服务填入 API Key 并保存；
4. 回到「**群聊总结**」标签页，从下拉框选择群聊（首次测试建议选 **文件传输助手**）、选择时间范围与模板，点击「**获取群聊消息**」即可。

---

## 本地离线模型（Qwen3.5-4B）

| 指标 | 说明 |
| --- | --- |
| 默认模型 | `Qwen3.5-4B-Q4_K_M.gguf`（约 2.6 GB，SHA-256 锁定校验） |
| 推理引擎 | `llama.cpp` `b10809` Windows x64 Vulkan（约 40 MB，自动提取到 `runtime/llama/`） |
| 显存需求 | 6 GB 显存显卡（如 GTX 1660 SUPER）可完整运行 `GPU/16K` 档（显存增量约 +3.0 GB）；显存不足自动降级 `GPU/8K → CPU/8K` |
| 显存管理 | 总结时按需加载，空闲 5 分钟自动卸载，也可随时点击「立即释放显存」；软件退出必释放 |
| 自定义路径 | 支持卡片内「选择 GGUF…」，也支持环境变量 `WECHAT_SUMMARY_LLAMA_SERVER` / `WECHAT_SUMMARY_LLAMA_MODEL` |

---

## 项目结构

```text
WeChat_summary_tools/
├─ install.bat                  一键环境检查与自动安装入口
├─ run.bat                      无黑窗启动脚本（支持 --console 排障）
├─ wechat_summary_gui.py        PySide6 图形界面（主面板 / 置顶本地模型卡片 / 提示词管理）
├─ wechat_summary.py            核心逻辑：会话识别、极速翻页抓取、内存缓存、长文续写、发送与保存
├─ local_llama.py               本地 Qwen3.5-4B / llama-server 生命周期托管、断点下载与校验模块
├─ prompt_presets.py            19 套内置场景化提示词模板
├─ wechat_text.py               Markdown 到微信纯文本转换器（自带测试）
├─ wechat_uia_wake.py           微信 4.1+ 无障碍闸门热激活工具
├─ check_env.py                 环境自检脚本（支持 --live 真机测试）
├─ tools/
│  ├─ setup_env.ps1             自动环境检查与依赖安装脚本
│  ├─ speed_probe.py            真机只读测速与 UIA 结构诊断探针
│  └─ collect_probe.py          真机抓取验证脚本（不调 AI、不发消息）
├─ tests/                       7 套离线自动化回归测试
├─ docs/                        使用说明、排障实测、技术细节与来源致谢
├─ models/                      本地模型存放目录（运行时按需下载，已加入 .gitignore）
└─ runtime/                     本地推理引擎存放目录（运行时按需下载，已加入 .gitignore）
```

---

## 环境要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11（基于 Windows UI Automation，不支持 Linux / macOS） |
| Python | **3.9 ~ 3.13**，推荐 **3.12**（`wxauto4` 不支持 Python 3.14） |
| 微信 | PC 微信 4.x 客户端，已登录本人账号 |

---

## 文档与回归测试

| 文档 | 内容 |
| --- | --- |
| [docs/USAGE.md](docs/USAGE.md) | 详细使用说明、13 家 AI 服务与本地模型配置、时间范围、19 套模板、命令行用法 |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | 实测记录、无障碍闸门排障、兼容性矩阵与常见问题 |
| [docs/TECHNICAL.md](docs/TECHNICAL.md) | 架构设计、滚动抓取引擎、中止机制、提示词系统与测试策略 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |
| [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md) | 上游来源、依赖与致谢清单 |

运行全量离线回归测试（无需启动微信、无需网络）：

```bat
.venv\Scripts\python.exe wechat_text.py
.venv\Scripts\python.exe tests\test_core.py
.venv\Scripts\python.exe tests\test_gui_smoke.py
.venv\Scripts\python.exe tests\test_gui_smoke_v2.py
.venv\Scripts\python.exe tests\test_installer.py
.venv\Scripts\python.exe tests\test_speed_opt.py
.venv\Scripts\python.exe tests\test_local_llama.py
```

---

## 致谢

本项目基于以下开源项目与社区成果进行二次开发与增强，特此致谢（完整清单见 [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md)）：

- **[Golden2002/wechat-summary-assistant](https://github.com/Golden2002/wechat-summary-assistant)**：微信 4.x / `wxauto4` 适配、滚动收集引擎、19 套提示词模板与纯文本转换基础。
- **[Vita0519/wechat_summary](https://github.com/Vita0519/wechat_summary)**：原始项目的界面布局、交互结构与默认总结思路。
- **[wxauto4](https://pypi.org/project/wxauto4/)**（Cluic）：微信 4.x Windows UI 自动化库。
- **[llama.cpp](https://github.com/ggml-org/llama.cpp)** 与 **[Qwen3.5-4B / Unsloth GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF)**：本地离线推理引擎与量化模型权重。
- **[wechatauto-replica](https://github.com/fanyuantaier/wechatauto-replica)** 等社区实践：微信 4.1+ 无障碍闸门热激活思路。
- **OpenAI Python SDK**、**PySide6**、**loguru**、**psutil**。

---

## 许可与免责

- 本工具**仅供学习与技术研究使用**，不得用于任何商业用途或非法用途。
- 原始项目未提供独立的开源 LICENSE 文件，本项目不主张独立商业授权，沿用原始项目「仅供学习和技术研究使用」的声明精神；如需商业使用或再分发，请先联系原作者取得授权。
- 本工具与腾讯公司、微信官方无任何隶属或授权关系。
- 使用者应仅操作**本人有权控制的**设备、账号与会话，遵守微信服务协议，不得用于批量营销、骚扰或任何违法用途；使用自动化工具存在触发风控的可能，请保持低频并先在「文件传输助手」验证。
- 作者不对本工具的适用性、持续兼容性或使用产生的任何损失承担责任。另请参见 [wxauto 可接受使用政策](https://docs.wxauto.org/legal/acceptable-use)。
