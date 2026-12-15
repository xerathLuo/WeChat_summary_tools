# 来源与致谢（Attribution）

本项目（**WeChat_summary_tools**）是一个**二次开发版本（derivative work）**，在多个上游开源项目与社区实测成果的基础上持续演进。特此完整声明来源并致谢。

---

## 1. 上游开源项目

### 1.1 直接上游（微信 4.x / wxauto4 适配版）

| 项 | 内容 |
| --- | --- |
| 名称 | wechat-summary-assistant |
| 作者 | **Golden2002** |
| 仓库 | <https://github.com/Golden2002/wechat-summary-assistant> |

沿用与继承部分：微信 4.x 与 `wxauto4` 适配层、滚动收集引擎骨架、19 套场景化提示词模板、`wechat_text.py` 微信纯文本转换器、协作式中止机制、无障碍闸门热激活集成以及离线测试框架。

### 1.2 原始项目

| 项 | 内容 |
| --- | --- |
| 名称 | 微信群聊总结助手（wechat_summary） |
| 作者 | **Vita0519** |
| 仓库 | <https://github.com/Vita0519/wechat_summary> |

沿用部分：主界面的配色与三标签页结构、`SummaryWorker` 多线程模式、默认六节提示词框架、`get_wechat_messages` / `save_summary` / `send_summary` 接口风格与免责声明精神。

### 1.3 许可说明

截至改写时，原始项目仓库**未提供独立的开源 `LICENSE` 文件**。因此本项目不主张任何独立的商业授权，继续沿用原始项目 README 中「仅供学习和技术研究使用，不得用于任何商业或非法行为」的声明精神。

> **如需商业使用或再分发，请先联系原作者取得授权。**

---

## 2. 本仓库新增与重点改造

在直接上游基础上，**WeChat_summary_tools** 主要新增与改造了以下能力：

- **本地 Qwen3.5-4B 离线推理整合**（`local_llama.py` 与 AI 配置置顶独立卡片）：按需断点续传下载（支持国内镜像与 SHA-256 校验）、Vulkan GPU 自动降级、5 分钟空闲释放显存、直出/思考双模式及 `<think>` 剥离；
- **微信会话列表自动识别**：只读读取当前会话与左侧可见会话，升级为可搜索下拉框与历史记忆；
- **微信 4.2+ 读取提速**：可视区过滤、增量单条解析（精准提速）、超极速纯内容模式、自适应滚轮防漏、历史区间快进与进程内纯内存缓存；
- **长文总结防截断**：放宽输出上限并在核心层实现 `finish_reason == "length"` 自动无缝续写与接缝去重；
- **一键自愈安装与无黑窗启动**：`install.bat` + `tools/setup_env.ps1` 自动补齐环境、`run.bat` 无黑窗启动。

---

## 3. 核心依赖与本地推理组件

| 项目 | 用途 | 地址 |
| --- | --- | --- |
| **wxauto4**（Cluic） | 微信 4.x Windows UI 自动化库 | <https://pypi.org/project/wxauto4/> / <https://docs.wxauto.org/> |
| **llama.cpp**（ggml-org） | 本地 Vulkan GPU / CPU 推理引擎（`llama-server`） | <https://github.com/ggml-org/llama.cpp> |
| **Qwen3.5-4B / Unsloth GGUF** | 本地离线量化模型权重（`Qwen3.5-4B-Q4_K_M.gguf`） | <https://huggingface.co/unsloth/Qwen3.5-4B-GGUF> |
| **OpenAI Python SDK** | 调用云端与本地 OpenAI 兼容接口 | <https://github.com/openai/openai-python> |
| **PySide6（Qt for Python）** | 桌面图形界面 | <https://doc.qt.io/qtforpython-6/> |
| **loguru** | 结构化日志 | <https://github.com/Delgan/loguru> |
| **psutil** | 进程与客户端版本检测 | <https://github.com/giampaolo/psutil> |

---

## 4. 无障碍热激活方案来源

`wechat_uia_wake.py` 的无障碍闸门热激活思路来自公开社区实测与文章，特此致谢：

| 来源 | 提供了什么 | 地址 |
| --- | --- | --- |
| `wechatauto-replica`（`wechatauto/uia_driver.py`） | Qt accessibility 闸门字节、实测 RVA、DLL 特征扫描与校验回滚思路 | <https://github.com/fanyuantaier/wechatauto-replica> |
| 《关于 Weixin 4.1 以上版本 Qt 框架问题的研究》 | Qt 渲染/无障碍差异导致顶层窗口类名变化的现象解释 | <https://www.vidibot.com/2115.html> |
| 《微信 4.1.5.X、UIAutomation、UI 树恢复》 | 按需暴露 UI 树机制与 UIA 客户端思路 | <https://blog.csdn.net/WWW7530471/article/details/156270059> |
| 《微信 4.0 的主窗口类名变化和对策研究》 | 主窗口类名演变为 `Qt51514QWindowIcon` 的背景 | <https://www.vidibot.com/2129.html> |
| `wxrpa` | 相关开源参考项目 | <https://github.com/wymliuming/wxrpa> |
