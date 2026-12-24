<div align="center">

# GameAssistance

**一个轻量的 Windows 桌面 AI 游戏陪玩工具：放游戏旁边看你打，合适的时候开口搭话，也能随时语音或打字聊。**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#架构)

[English](README.md) | **简体中文**

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> 本项目在 [**Google Antigravity**](https://antigravity.google) 与 [**Gemini**](https://deepmind.google/technologies/gemini/) 的协助下完成。

## 这是什么

GameAssistance 就是一个摆在游戏旁边的深色独立窗口（没有游戏内覆盖层）。它用微软自带的 **Windows Graphics Capture** 抓取你选定的游戏窗口，没事的时候保持安静，打起来或者你开口问的时候再接话。

### 主要功能

- **基本不掉帧：** 截屏跑在独立子进程里，用共享内存传最新画面、内存环形缓冲存一小段视频，不抢游戏性能。
- **知道什么时候闭嘴：** 先在本地对比画面变化，再由 `gemini-decision-2` 判断要不要说话，大厅、菜单和发呆时会自动安静。开口时按情况分成随便聊两句（`fast`）、短提醒（`medium`）和宏观建议（`strong`），另外用单独的模型记局势笔记。
- **实时语音播报：** 通过 OpenRouter 调用 `bytedance-seed/seed-tts-3-0` 流式播报，走 **Windows WASAPI 共享模式**，和游戏声音正常混音。打断很快（约 20 ms），带 0%–150% 实时音量条，中英文都能直接念。
- **免切屏按键说话 & 全局快捷键：** 打游戏时按住 `F8` 就能直接问。快捷键用的是标准 Win32 `RegisterHotKey`，语音转文字用 `gemini-3.5-transcribe`，会自动带上当前对局里的英雄和装备名，减少听错。
- **可视化选窗口：** 点一下就能在缩略图列表里选游戏窗口。缩略图只在桌面端本地内存里临时生成，不存盘，也不会发给后端或 AI。
- **随时可聊 + 实用工具：** 赛前、局内、赛后都能直接聊天。自带 Google 搜索、自动整理本地游戏 `wiki.md`、开局锁定双方阵容（防止认错敌我）、按需本地 CPU 读 HUD 数字（`RapidOCR`）以及赛后复盘。
- **中英双语切换：** 顶栏点一下 **`中文 / EN`**，界面、AI 回复和语音试听会直接一起切，不用重启。

---

## API Key 配置（v0.1.0）

> [!TIP]
> 在 v0.1.0 里，打开 **设置 → API 密钥** 配好 **Google Gemini + OpenRouter** 就能用上全部功能：
>
> 1. **Google Gemini API Key**（[Google AI Studio](https://aistudio.google.com/apikey)）— *主力模型与语音输入*
>    - 负责闭嘴/路由判断（`gemini-decision-2`）、看图聊天（`gemini-3.6-flash` / `gemini-4-helium` / `gemini-4-neon`）、内置 Google 搜索以及按键说话转文字（`gemini-3.5-transcribe`）。
>    - **只配 Gemini 也能用：** 如果不想开语音，单配一个 Gemini Key 就能纯文字正常玩。
> 2. **OpenRouter API Key**（[OpenRouter](https://openrouter.ai/keys)）— *语音播报与换模型*
>    - 负责 **`Seed-TTS 3.0`** 实时中英语音播报，也可以在快答陪玩档位换用 Qwen、DeepSeek 等开源视觉模型。
> 3. **OpenAI API Key** *（可选）* — 可作为备用视觉和 Agent 引擎（`store=False`）。
>
> 在设置页里填的密钥会用 Windows **DPAPI** 加密存在 `%LOCALAPPDATA%\GameAssistance\settings.json`。

---

## 快速上手（Windows 免安装便携版）

不用装 Python、Node.js、`uv`，也不用走安装向导：

1. **下载并解压：** 去 [**GitHub Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) 下最新的 `GameAssistance-<version>-win64.zip`，解压到任意目录（比如 `D:\Apps\GameAssistance\`），保持 `GameAssistance.exe` 和同级 `runtime/` 文件夹在一起：
   - `GameAssistance/GameAssistance.exe` — 主程序
   - `GameAssistance/runtime/` — 内置独立 Python 3.12 和后端依赖
   - `GameAssistance/README-QUICKSTART.txt` — 离线快速上手说明
2. **双击运行 `GameAssistance.exe`：** 软件会在后台静默拉起自带的 Python 后端（如果 `:8000` 端口被别的程序占了，会自动换一个空闲端口并同步前端和热键），关窗口时自动清理进程，不留后台残留。
3. **填好密钥，选窗口开玩：**
   - 打开 **Settings / 设置 → API Keys（API 密钥）**，填入 **Google Gemini** 和/或 **OpenRouter** 密钥，点一下「测试连接」。
   - 顶栏点 **`中文 / EN`** 可以随时切换中英文。
   - 点 **选择游戏窗口**，在缩略图里点选你的游戏就行了。

> [!NOTE]
> - **更新版本：** 以后升级直接用新压缩包覆盖 `GameAssistance/` 目录就行。你的密钥设置、游戏 Wiki、OCR 配置和对局日志都单独存在 `%LOCALAPPDATA%\GameAssistance\`，不会被清掉。
> - **Windows SmartScreen 提示：** 开源软件没有商业代码签名，第一次打开可能会弹安全提醒，点 **更多信息 → 仍要运行** 即可（也可以用 `SHA256SUMS.txt` 校验文件）。
> - **显示模式：** 建议把游戏设为 **无边框窗口化** 或 **窗口化**，抓图最稳，放屏幕旁边也方便看。

---

## 全局快捷键

窗口化或无边框玩游戏时不用切屏，都能直接在 **设置 → 快捷键与语音** 里改键或清空禁用：

| 快捷键 | 作用 | 说明 |
| --- | --- | --- |
| `F8` | **按键说话** | 默认按住说话（可改成点一下开关），按下会直接打断当前语音 |
| `Alt+Shift+X` | **停止 / 闭嘴** | 立刻停掉当前回复、录音和语音播报（约 20 ms） |
| `Alt+Shift+M` | **静音开关** | 静音时不请求 TTS 省费用，文字照常显示 |
| `Alt+Shift+P` | **暂停 / 恢复** | 暂停主动搭话，画面采集还在，随时能问 |
| `Esc` *（应用聚焦时）* | **关闭 / 闭嘴** | 优先关设置页或弹窗，在聊天页按下直接闭嘴 |

*（Windows UIPI 说明：如果游戏是以管理员权限启动的，受系统限制，普通权限程序在游戏聚焦时收不到全局热键。）*

---

## 隐私与安全

- **不注入、无覆盖层：** 只用标准用户态 Windows API（**Windows Graphics Capture**、**`RegisterHotKey`**、**WASAPI 共享模式**），不 Hook DirectX/Vulkan，不读游戏内存，不在游戏画面上叠窗口。
- **选窗纯本地：** 扫描窗口和生成缩略图只在你点「选择游戏窗口」时由 Rust 在本地内存完成，不落盘，也不会传给后端或 AI。
- **无状态调用：** 聊天记录只留在本地；关闭 LangSmith 云端追踪，OpenAI 请求固定带 `store=False`。
- **本地加密保存密钥：** 应用里填写的密钥走 Windows **DPAPI**（`CryptProtectData`）加密，绑定当前系统用户。

---

## 架构

```mermaid
flowchart LR
    UI["Tauri v2 桌面壳 (Rust + WebView2)<br/>React 19 · Tailwind v4 · 本地选窗 · 全局快捷键"]
    API["FastAPI 本地后端 (localhost)<br/>SessionController · DPAPI 配置 · JSON SSE"]
    WATCH["观战循环 (asyncio)<br/>画面差分 · Decision 2 · 阵容锁定 · RapidOCR"]
    CAP["独立采集子进程<br/>Windows Graphics Capture · 共享内存 · 视频环缓"]
    AGENT["交互式 Agent<br/>LangChain v1 · Google 搜索 · 自动 Wiki"]
    AUDIO["语音收发 (WASAPI Shared)<br/>Seed-TTS 3.0 输出 · Gemini 3.5 Transcribe 输入"]

    UI <-->|"REST + SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## 本地开发

### 环境准备

- **Windows 10 / 11 (x64)**（含系统自带 Edge WebView2）
- **Python 3.12**（通过 [`uv`](https://docs.astral.sh/uv/) 管理）
- **Node.js 22+**（`npm`）
- **Rust**（`stable-x86_64-pc-windows-msvc`）+ Visual Studio C++ Build Tools *（仅编译 Tauri 时需要）*

### 启动运行

```powershell
# 1. 克隆并安装依赖
git clone https://github.com/zhuruisy/GameAssistance.git
cd GameAssistance
uv --directory backend sync
npm --prefix frontend install

# 2. 可选：配置 .env（也可以启动后直接在「设置 → API 密钥」里填）
Copy-Item .env.example .env

# 3a. 启动 Tauri 桌面开发模式（会自动拉起或复用本地后端）
npm --prefix frontend run tauri dev

# 3b. 或者在浏览器里前后端分开跑
uv --directory backend run uvicorn app.main:app --reload
npm --prefix frontend run dev
```

### 测试与打包

```powershell
# 后端单测
uv --directory backend run python -m unittest discover -s tests

# 前端单测与构建
npm --prefix frontend test
npm --prefix frontend run build

# Rust 单测与独立 exe 编译
cargo test --manifest-path frontend/src-tauri/Cargo.toml
npm --prefix frontend run tauri build -- --no-bundle

# 打包便携版 .zip + SHA256SUMS.txt（输出到 dist-release/）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.1.0
```

---

## 开源协议

本项目基于 [**MIT License**](LICENSE) 开源。
