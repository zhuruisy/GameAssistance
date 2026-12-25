<div align="center">

# 游戏助手

**轻量的 Windows 桌面 AI 游戏陪玩：放在游戏旁一起看、懂得闭嘴、随时语音或打字聊。**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#架构)

[English](README.md) | **简体中文**

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> 本项目在 [**Google Antigravity**](https://antigravity.google) 与 [**Gemini**](https://deepmind.google/technologies/gemini/) 的协助下完成。

## 核心特点

- **低占用、无覆盖层：** 独立深色桌面窗，截屏跑在独立子进程（**Windows Graphics Capture** + 共享内存），不抢游戏帧率。
- **懂得什么时候闭嘴：** 本地画面差分 + 原生决策路由（支持 Google Gemini 与 OpenRouter 决策模型）；不选决策模型时自动走零额外费用的 Plan B（`[SKIP]` 自沉默）。
- **三家服务商自由混搭（`v0.2.0`）：** 支持 **Google Gemini**、**OpenRouter** 及任意 **OpenAI 兼容 `/v1` 接口**（硅基流动、阿里云百炼、DeepSeek、Ollama、vLLM），自动拉取实时模型列表，观战途中换模型也能免断连热生效。
- **实时语音与自定义性格：** Windows WASAPI 共享模式流式播报（`Seed-TTS 3.0`，~20 ms 打断，0%–150% 实时音量）、按住 `F8` 免切屏语音提问（三家 STT 自动兜底），支持自定义 AI 性格与说话语气并即时热生效。
- **本地选窗与局内工具：** 内存缩略图可视化选窗、全时段对话（联网搜索、自动建游戏 `wiki.md`、开局阵容锚定、可选 CPU `RapidOCR`、赛后复盘）。
- **一键中英切换：** 顶栏点击 **`中文 / EN`**，界面、AI 回复与语音试听同步即时切换。

---

## 快速上手（Windows 便携版）

无需安装 Python、Node.js 或运行安装向导：

1. 前往 [**Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) 下载并解压 `GameAssistance-<version>-win64.zip`（保持 `GameAssistance.exe` 与 `runtime/` 同级）。
2. 双击运行 **`GameAssistance.exe`** — 后台静默拉起自带后端（`8000` 端口被占时自动换端口），关窗自动清理进程。
3. 打开 **设置 → 服务商与模型**，填入任意一家 API Key，再点击 **选择游戏窗口** 即可开始。

> [!NOTE]
> 设置、加密密钥（DPAPI）、游戏 Wiki 与对局日志均保存在 `%LOCALAPPDATA%\GameAssistance\`，日后直接覆盖程序目录升级不会丢失数据。建议游戏开启**无边框窗口化**或**窗口化**。（开源程序无代码签名，首次遇 SmartScreen 提示点 *更多信息 → 仍要运行* 即可。）

---

## 服务商与 API Key

任选一家即可开用，也可以自由组合搭配：

| 服务商 | 适用场景 | 说明 |
| --- | --- | --- |
| **Google Gemini**（[AI Studio](https://aistudio.google.com/apikey)） | 视觉主力、`gemini-decision-2`、Google 搜索、`gemini-3.5-transcribe` 语音转写 | 综合体验最全，单配即可纯文字 + 语音输入 |
| **OpenRouter**（[Keys](https://openrouter.ai/keys)） | 流式语音播报（`Seed-TTS 3.0`）、多厂商视觉模型、原生决策模型（`Jev`、`Gemini Decision 2`） | 开启实时语音播报所需 |
| **OpenAI / 兼容接口** | OpenAI 官方或任意 `/v1` 兼容服务（硅基流动、百炼、DeepSeek、Ollama、vLLM） | 支持自定义 Base URL |

---

## 全局快捷键

均可在 **设置 → 快捷键与语音** 自定义或清空禁用：

| 快捷键 | 功能 |
| --- | --- |
| `F8` | **按键说话**（按住或点按开关，按下立即打断当前播报） |
| `Alt+Shift+X` | **停止 / 闭嘴**（立刻取消回复、录音和语音播报，约 20 ms） |
| `Alt+Shift+M` | **静音开关**（静音期间不请求 TTS，节省费用） |
| `Alt+Shift+P` | **暂停 / 恢复**主动搭话（保留画面采集与随时提问） |
| `Esc` *（应用聚焦时）* | 优先关闭设置/弹窗，或在聊天页直接闭嘴 |

*（若游戏以管理员权限运行，受 Windows UIPI 限制，普通权限程序无法捕获全局热键。）*

---

## 隐私与安全

- **纯标准用户态 API：** 仅使用 **Windows Graphics Capture**、**`RegisterHotKey`** 与 **WASAPI 共享模式** — 不注入、不 Hook、无覆盖层。
- **选窗纯本地：** 缩略图仅在点击选窗时由 Rust 在内存中临时生成，不落盘，不上传。
- **无状态与本地加密：** 聊天记录仅存本地（官方 OpenAI 固定 `store=False`，关闭 LangSmith）；界面填写的 API Key 经 Windows **DPAPI** 加密保存。

---

## 架构

```mermaid
flowchart LR
    UI["Tauri v2 桌面壳 (Rust + WebView2)<br/>React 19 · 本地选窗 · 全局快捷键"]
    API["FastAPI 本地后端 (localhost)<br/>SessionController · DPAPI 配置 · SSE"]
    WATCH["观战循环 (asyncio)<br/>画面差分 · 原生决策 · 阵容锚定 · RapidOCR"]
    CAP["独立采集子进程<br/>Windows Graphics Capture · 共享内存"]
    AGENT["外层 Agent<br/>LangChain v1 · 联网搜索 · 自动 Wiki"]
    AUDIO["语音收发 (WASAPI Shared)<br/>OpenRouter TTS 输出 · 三家 STT 输入"]

    UI <-->|"REST + SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## 本地开发

环境要求：**Windows 10/11 (x64)**、**Python 3.12**（[`uv`](https://docs.astral.sh/uv/)）、**Node.js 22+**、**Rust + MSVC 编译工具**（仅打包 Tauri 时需要）。

```powershell
# 安装依赖
uv --directory backend sync
npm --prefix frontend install

# 启动桌面开发模式（也可前后端分开用 uvicorn + vite 启动）
npm --prefix frontend run tauri dev

# 运行测试
uv --directory backend run python -m unittest discover -s tests
npm --prefix frontend test
cargo test --manifest-path frontend/src-tauri/Cargo.toml

# 打包便携版 .zip（输出至 dist-release/）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.2.0
```

## 开源协议

[**MIT License**](LICENSE)
