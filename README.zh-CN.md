<div align="center">

# GameAssistance

**轻量级 Windows 桌面实时 AI 游戏陪玩助手：实时看懂你的游戏画面，像坐旁边的朋友一样陪聊吐槽、分享战术与大局思路，并支持低延迟语音播报与局内按键语音提问。**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](https://github.com/zhuruisy/GameAssistance)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#架构总览)

[English](README.md) | **简体中文**

</div>

---

## 这是什么

GameAssistance 是一个与游戏并排运行的轻量化暗色原生桌面软件（**不注入游戏、不弹遮罩覆盖层**）。它通过微软官方 **Windows Graphics Capture API** 低占用采集你指定的游戏窗口，判断**何时保持安静、何时开口搭话**，并用自然口语语音陪玩、免切屏按键语音提问或联网查资料陪你打完每一局。

### 核心特性

- **零拖帧独立双缓冲采集：** 采集进程独立运行，通过无锁共享内存环形帧缓冲（Seqlock）与内存短视频环形缓冲实时供图，不影响游戏帧率与延迟。
- **懂闭嘴的 4 档智能路由：** 本地像素差分门控 + **`gemini-decision-2`** 四路概率路由——大厅、菜单、静止画面自动闭嘴，实战高光按场景精准分流：
  - **陪玩快答（`fast`）**：100% 纯情绪价值好友陪看（夸夸、安慰、帮吐槽队友，绝不教玩）。
  - **战术建议（`medium`）**：平视口吻的 1–2 分钟局内观察与节奏提醒。
  - **宏观教练（`strong`）**：趁发育/商店/团战收尾窗口探讨 3–5 分钟大局与出装路线。
  - **局势笔记（`utility`）**：与陪玩档解耦的低频状态记忆，防止轻模型污染局势记录。
- **实时流式语音播报（TTS）：** 接入 OpenRouter **`bytedance-seed/seed-tts-3-0`** 原生流式 PCM 与 **Windows WASAPI 共享模式**，与游戏音频平滑混音；支持 ~20 ms 瞬时打断、0%–150% 实时滑动调音，默认音色原生支持中英双语。
- **游戏内免切屏按键说话 & 全局快捷键：** 采用反作弊安全的 Win32 `RegisterHotKey`（由 Rust 原生直连分发，免疫 WebView2 后台节流），搭配 **`gemini-3.5-transcribe`** 语音转写并自动注入当前局内英雄/术语词表。
- **Discord 风格本地可视化选窗器：** 仅在点击「选择游戏窗口」时于桌面端本地内存中即时生成缩略图网格，绝不落盘、绝不上传后端或 AI 模型。
- **全时段 LangChain v1 交互式 Agent：** 赛前闲聊、内置 Google 联网检索（零额外搜索 Key）、一键自动生成本地游戏 `wiki.md`、**开局阵容锚点锁死（Match Bootstrap）**、按需本地 CPU **RapidOCR** 精准读 HUD 数字与赛后复盘。
- **完整中英双语（零重启热切换）：** 顶栏或设置中心一键点击 **`中文 / EN`**，整套桌面界面、AI 主动陪玩/教练/Agent 回复与默认语音试听立即同步切换，无需重启。

---

## 推荐 API Key 配置（v0.1.0）

> [!TIP]
> 为了在 v0.1.0 获得最完整丝滑的体验，推荐在 **设置 → API 密钥** 中配置 **Google Gemini + OpenRouter** 黄金组合：
>
> 1. **Google Gemini API Key**（[前往 Google AI Studio 获取](https://aistudio.google.com/apikey)）— *推荐核心大脑*
>    - 驱动 `gemini-decision-2` 静音与 4 档路由、多档看图陪玩与教练（`gemini-3.6-flash` / `gemini-4-helium` / `gemini-4-neon`）、内置 Google 联网检索以及 `gemini-3.5-transcribe` 语音提问转写。
>    - **仅配 Gemini 也可用：** 若暂不需要语音播报，单独配置 Gemini Key 即可在纯文字模式下完整运行。
> 2. **OpenRouter API Key**（[前往 OpenRouter 获取](https://openrouter.ai/keys)）— *推荐语音与模型混搭*
>    - 驱动低延迟中英双语 **`Seed-TTS 3.0`** 实时语音播报，同时支持在陪玩档混搭 Qwen / DeepSeek 等高性价比开源视觉模型。
> 3. **OpenAI API Key** *（可选备用）* — 可作为备选视觉与外层 Agent 引擎（`store=False`）。
>
> 在应用内填写的所有密钥均通过 Windows 系统 **DPAPI**（当前登录用户范围）加密保存在本地 `%LOCALAPPDATA%\GameAssistance\settings.json`，绝不随仓库提交，也不会向前端回传明文。

---

## 三步快速上手（Windows 免安装便携版）

无需安装 Python、Node.js 或任何运行库，解压即用：

1. **下载并解压：** 前往 [**GitHub Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) 下载最新的 Windows 便携版 `.zip` 压缩包，解压到任意目录（例如 `D:\Apps\GameAssistance\`）。
2. **双击运行 `GameAssistance.exe`：** 桌面端会自动在后台无黑框拉起内置 Python 服务，关闭窗口时自动清理全部子进程、零后台残留。
3. **填入密钥并开始观战：**
   - 打开 **Settings / 设置 → API Keys（API 密钥）**，填入 **Google Gemini** 与 **OpenRouter** 密钥（可点击「测试连接」验证）。
   - 点击顶栏 **`中文 / EN`** 可随时一键切换简体中文 / 英文界面与 AI 回复语言。
   - 点击 **选择游戏窗口**，在缩略图卡片中点选或双击正在运行的游戏即可开始陪玩！

> [!NOTE]
> - **Windows SmartScreen 提示：** 开源软件默认不含商业代码签名证书，首次启动时 Windows 可能弹出「Windows 已保护你的电脑」提示。点击 **更多信息 → 仍要运行** 即可（也可对照 Release 中的 `SHA256SUMS.txt` 校验文件哈希）。
> - **游戏显示模式：** 建议将游戏设为 **无边框窗口化（Borderless Windowed）** 或 **窗口化（Windowed）**，以获得最佳 Windows Graphics Capture 采集稳定性与并排观战体验。

---

## 默认全局快捷键

所有热键均支持在常规窗口化/无边框游戏中免切屏触发，可在 **设置 → 快捷键与语音** 中自由改键或清空禁用：

| 快捷键 | 功能 | 说明 |
| --- | --- | --- |
| `F8` | **按键说话 / 语音提问** | 默认按住说话（可切轻按开关），按下瞬间打断当前播报并收音 |
| `Alt+Shift+X` | **立即闭嘴 / 打断回复** | ~20 ms 内中止当前 AI 生成、录音与语音播报尾音 |
| `Alt+Shift+M` | **静音 / 恢复语音播报** | 静音期间跳过云端 TTS 合成节省费用，文字仍实时流式显示 |
| `Alt+Shift+P` | **暂停 / 恢复自动观战** | 暂停定时主动开口，保持画面采集且随时可语音/文字看图提问 |
| `Esc` *（应用聚焦时）* | **退出设置 / 立即闭嘴** | 优先关闭设置页或弹窗，在聊天界面按下立即打断当前发言 |

*（Windows UIPI 说明：若某款游戏以管理员权限运行，受 Windows 安全隔离机制限制，普通权限桌面应用在游戏聚焦时无法接收全局热键。）*

---

## 隐私与反作弊安全

- **零注入、零覆盖层：** 仅使用微软标准用户态 API（**Windows Graphics Capture**、**`RegisterHotKey`**、**WASAPI 共享模式**），绝不 Hook DirectX/Vulkan、绝不读取游戏内存、绝不绘制游戏内覆盖层。
- **纯本地选窗与预览：** 窗口扫描与缩略图抓取仅在用户主动点击「选择游戏窗口」时由 Rust 端在本地内存完成，绝不落盘、绝不上报后端或任何大模型。
- **无状态模型调用：** 对话历史仅保存在本地内存与本地会话日志；LangChain 关闭云端追踪（零 LangSmith 上传），OpenAI 使用 `store=False`。
- **本机加密密钥：** 应用内填写的 API Key 经 Windows **DPAPI**（`CryptProtectData`）加密落盘，仅当前系统账号可解密。

---

## 架构总览

```mermaid
flowchart LR
    UI["Tauri v2 桌面壳 (Rust + WebView2)<br/>React 19 · Tailwind v4 · 本地选窗器 · 全局快捷键"]
    API["FastAPI 本地后端 (:8000)<br/>SessionController · DPAPI 配置 · 原生 JSON SSE"]
    WATCH["内层 Watch Loop (asyncio)<br/>L0 差分门控 · Decision 2 · 开局建档 · 本地 RapidOCR"]
    CAP["独立采集子进程<br/>Windows Graphics Capture · Seqlock 共享内存 · 视频环缓"]
    AGENT["外层交互式 Agent<br/>LangChain v1 · Google 联网搜索 · 自动 Wiki 建档"]
    AUDIO["语音收发 (WASAPI Shared)<br/>Seed-TTS 3.0 流式播报 · Gemini 3.5 Transcribe 语音提问"]

    UI <-->|"REST + 常驻 SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## 本地开发与构建

### 环境要求

- **Windows 10 / 11 (x64)**（含系统自带 Microsoft Edge WebView2 Runtime）
- **Python 3.12**（通过 [`uv`](https://docs.astral.sh/uv/) 管理）
- **Node.js 20+**（`npm`）
- **Rust 工具链**（`stable-x86_64-pc-windows-msvc`）+ Visual Studio C++ Build Tools *（仅编译 Tauri 桌面壳时需要）*

### 克隆与运行

```powershell
# 1. 克隆仓库并安装依赖
git clone https://github.com/zhuruisy/GameAssistance.git
cd GameAssistance
uv --directory backend sync
npm --prefix frontend install

# 2. 可选：配置 .env（也可启动后直接在「设置 → API 密钥」填写）
Copy-Item .env.example .env

# 3a. 启动完整 Tauri 桌面开发模式（自动拉起或复用本地 Python 后端）
npm --prefix frontend run tauri dev

# 3b. 或在浏览器中前后端分开运行
uv --directory backend run uvicorn app.main:app --reload
npm --prefix frontend run dev
```

### 自动化测试与编译

```powershell
# Python 后端单元测试
uv --directory backend run python -m unittest discover -s tests

# React + TypeScript 单元测试与生产构建
npm --prefix frontend test
npm --prefix frontend run build

# Rust / Tauri 单元测试与独立 Release 可执行文件构建
cargo test --manifest-path frontend/src-tauri/Cargo.toml
npm --prefix frontend run tauri build -- --no-bundle
```

---

## 开源协议

本项目基于 **MIT License** 开源。
