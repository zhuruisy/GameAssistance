<div align="center">

# GameAssistance（游戏助手）

**随叫随到的 Windows 游戏内 AI 帮手与战术 Agent。**

GameAssistance 平时安静地运行在你的游戏旁。当你需要在小地图上规划打钱路线、决定下一件装备或词条怎么选、查询当前版本出装/活动道具/攻略，或者翻译屏幕上的外语聊天时，直接按 **`F8`** 语音提问（或在侧栏打字），无需切屏。它会读取实时游戏画面，结合本地游戏 Wiki 与联网 OpenData / 网页资料，在穿透式 **Smart Overlay** 上直接弹出可视化卡片、路线与高亮标注，并用简短语音播报结论；轻度陪聊能力仍保留为设置中的可选开关。

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#架构)

[English](README.md) | **简体中文**

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> 本项目在 [**Google Antigravity**](https://antigravity.google) 与 [**Gemini**](https://deepmind.google/technologies/gemini/) 的协助下完成。

## 实机效果演示

> 以下 GIF 均基于真实本地游戏录屏（`Dota 2` 与 `The Bazaar`），经真实后端 `SessionController`、`gemini-decision-2` 路由、`gemini-4-neon` / `gemini-4-helium` 实测输出，并叠加真实编译后的 React Smart Overlay 界面录制。

### 1. 小地图打钱路线与危险区域（`2.6×` 平滑放大）

![Dota 2 小地图打钱路线与危险区演示](docs/media/demo-minimap-route-zoom.gif)

*按下 `F8` 语音提问 → 实时事件驱动 SVG 阶段微动效（`routing` → `reasoning` → `hydrating_overlay`）→ 在左下角小地图直接画出流动曲线路线（`1 → 2 → 3 → 4`）与红色 `No Vision` 危险区，并平滑放大至 `2.6×` 展示细节。*

### 2. 商店选装建议与 `1920px` 二阶段精细高亮（`1.5×` 放大）

![The Bazaar 选装建议与二阶段放大精定位演示](docs/media/demo-item-zoom-grounding.gif)

*实时上报 `locating_targets` → `zoom_refining` → `hydrating_overlay` 子步骤，在 `1920px` 高清画面上精准框出推荐物品 `Blue Burn Totem`，并同步弹出 `Buy Now` 装备推荐卡片。*

### 3. 6 套 OKLCH 配色主题与 `Alt+Shift+O` 自由拖拽

![6 套 OKLCH 配色主题与悬浮窗自由拖拽演示](docs/media/demo-palettes-and-drag.gif)

*主界面零闪烁实时切换全部 6 套主题（**星云靛蓝** / **极光冰青** / **翡翠幽林** / **暮光紫晶** / **绯红霓虹** / **暖曜琥珀**），并在游戏中解锁悬浮窗拖动至右上角自动向内对齐。*

---

## 它能帮你做什么

- **小地图路线与局势规划：** 问它「该去哪发育」或「这波团能不能接」，直接在屏幕上画出动态刷野/打钱路线与危险区域，并配胜算评估与威胁提示卡。
- **出装、词条与攻略查找：** 问它「下件出啥」「合成还差多少钱」或「这件装备该洗哪个词条」，结合实时画面、联网搜索与 OpenData 统计数据弹出装备/词条对比卡片。
- **实时画面翻译与计时器：** 通过低延迟快速路由，在聊天框旁直接显示外语译文遮盖/翻译卡，或帮你记下技能与资源刷新倒计时。
- **专属游戏 Wiki 与安静待命：** 支持为每款游戏联网生成和编辑本地 `wiki.md`（规则、HUD 空间布局、OpenData 数据源）；后台静默锁死阵容与 HUD 数值，**默认 100% 安静不碎碎念**，仅在你提问时响应（可在设置中按需开启主动陪聊）。
- **事件驱动微动效与 6 套配色主题：** 实时 SVG 微动效（`react-useanimations`）会随模型思考阶段与工具子步骤（搜网、核对、建 Wiki、放大精定位等）动态切换；内置 **6 套深色 OKLCH 配色**（默认星云靛蓝）以及支持 `Alt+Shift+O` 自由拖拽和五角预设的 Smart Overlay。

---

## 快速上手

### 方式一：下载 Windows 便携版（`v0.3.0` 正式包 · 推荐）

无需安装 Python、Node.js 或运行安装向导：

1. 前往 [**Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) 下载并解压 `GameAssistance-v0.3.0-win64.zip`（保持 `GameAssistance.exe` 与 `runtime/` 同级）。
2. 双击运行 **`GameAssistance.exe`** — 后台静默拉起自带后端（`8000` 端口被占时自动换端口），关窗自动清理进程。
3. 打开 **设置 → 服务商与模型**，填入任意一家 API Key（也可在 **设置 → 常规默认** 中切换 6 套配色主题与悬浮窗预设位置），点击 **选择游戏窗口**，进游戏后随时按 **`F8`** 提问，或按 **`Alt+Shift+O`** 解锁并自由拖拽悬浮窗。

### 方式二：从源码运行

参照下方 [本地开发](#本地开发) 运行 `npm --prefix frontend run tauri dev`，即可从最新 `master` 源码运行。

> [!TIP]
> 用户设置、加密密钥（DPAPI）、游戏 Wiki 与对局日志均保存在 `%LOCALAPPDATA%\GameAssistance\`，日后覆盖程序目录升级不会丢失数据。建议游戏使用**无边框窗口化**或**窗口化**以保证抓屏与 Overlay 对齐。（开源程序无代码签名，首次遇 SmartScreen 提示点 *更多信息 → 仍要运行* 即可。）

---

## 服务商与 API Key

任选一家即可开用，也可以自由组合搭配：

| 服务商 | 适用场景 | 说明 |
| --- | --- | --- |
| **Google Gemini**（[AI Studio](https://aistudio.google.com/apikey)） | 视觉与规划主力（`gemini-4-neon`、`gemini-4-helium`）、入口路由（`gemini-decision-2`）、Google 搜索、`gemini-3.5-transcribe` 语音转写 | 综合体验最全，单配即可完成看图、搜索与语音输入 |
| **OpenRouter**（[Keys](https://openrouter.ai/keys)） | 流式语音播报（`Seed-TTS 3.0`）、多厂商视觉模型、原生决策模型（`Jev`、`Gemini Decision 2`） | 开启实时语音播报所需 |
| **OpenAI / 兼容接口** | OpenAI 官方或任意 `/v1` 兼容服务（硅基流动、百炼、DeepSeek、Ollama、vLLM） | 支持自定义 Base URL |

---

## 游戏内快捷键

均可在 **设置 → 快捷键与语音** 自定义或清空禁用：

| 快捷键 | 功能 |
| --- | --- |
| `F8` | **按键说话**（按住或点按开关，按下立即打断当前播报） |
| `Alt+Shift+X` | **停止 / 闭嘴 / 关闭卡片**（立即中止回复、录音与语音播报，约 20 ms，并收起 Overlay 卡片） |
| `Alt+Shift+M` | **静音开关**（静音期间跳过云端 TTS 合成，节省费用） |
| `Alt+Shift+O` | **解锁 / 锁定 Smart Overlay**（直接按住徽章或卡片自由拖拽、五角快捷吸附、340px 占地预览与边缘自动向内展开，再按一次或按 `Esc` 恢复全穿透） |
| `Esc` *（应用聚焦时）* | 关闭设置/弹窗，或在聊天页直接闭嘴 |

*（在 **设置 → 常规默认** 中开启「允许 AI 偶尔主动搭话陪聊」后，会额外显示 `Alt+Shift+P` 暂停/恢复自动发言快捷键。）*

*（若游戏以管理员权限运行，受 Windows UIPI 限制，普通权限程序无法捕获全局热键。）*

---

## 隐私与反作弊安全

- **零注入、纯标准用户态 API：** 仅使用 **Windows Graphics Capture**、**`RegisterHotKey`**、**WASAPI 共享模式**，以及独立全穿透透明窗口（`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`）— 不注入 DLL、不 Hook DirectX、不读游戏内存。
- **选窗纯本地：** 缩略图仅在点击选窗时由 Rust 在内存中临时生成，不落盘，不上报给后端或 AI。
- **无状态与本地加密：** 聊天记录仅存本地（官方 OpenAI 固定 `store=False`，关闭 LangSmith）；界面填写的 API Key 经 Windows **DPAPI** 加密保存。

---

## 更新日志

完整的提交级变更记录见 [**`CHANGELOG.md`**](CHANGELOG.md)。

### `v0.3.0`（2026-12-28）— 从 `v0.2.0` 到 `v0.3.0` 的变化

- **项目方向转型（安静待命 · 随叫随到）：** 从原本偏重「主动开口陪玩（Companionship）」转向**随叫随到的游戏内功能型 AI 帮手与 Agent**——核心聚焦于路线规划、物品/事件/攻略查询、实时翻译与画面可视化提示；陪伴属性保留为可选开关（**设置 → 常规默认**）。
- **零注入 Smart Overlay HUD 与自由拖拽锚定：** 新增与游戏窗口自动对齐的透明穿透悬浮层，内置 8 种可视化卡片与 4 层空间标注（高亮箭头、小地图动态路线、危险/安全区、聊天翻译遮盖）；支持按 `Alt+Shift+O` 直接按住徽章或卡片自由拖拽、5 个角落预设一键吸附、340px 占地虚线预览、`Esc` 快速锁回穿透、边缘自动向内展开，以及 Rust 主线程防竞态穿透同步。
- **智能入口路由与 1920px 二阶段精细定位：** 所有 `mode="agent"` 提问在进入前自动分流至**快速执行**（`gemini-4-helium`）或**深度规划**（`gemini-4-neon`）；小图标定位启用 `1920px` 二阶段放大裁剪精修，并在多轮对话间记住上一次标注坐标。
- **游戏 Wiki 与 OpenData 弹窗：** 新增应用内 Wiki 查看、Markdown 编辑与联网构建弹窗，统一管理规则、HUD 空间布局与 OpenData 数据源指南。
- **事件驱动 SVG 微动效（`react-useanimations` v3）：** 新增跨三家模型的 `ThinkingDelta` 隐藏推理识别、去重后的 `reply_phase` 事件（SSE 扩展至 **18 类**）以及 9 个外层 Agent 工具运行中途的 `sub_step` 进度回调，驱动主窗与悬浮窗 33 种动态图标状态（完成后自动静止，0% CPU）。
- **6 套 OKLCH 配色主题与 3 槽设置精简：** 告别单一橘色，内置**星云靛蓝**（新默认）、**极光冰青**、**翡翠幽林**、**暮光紫晶**、**绯红霓虹**与**暖曜琥珀**，支持零闪烁加载与主窗/悬浮窗实时同步；模型设置从 6 槽精简为 **3 个核心槽位**，并精简输入框与连窗卡片。

### 历史版本

- **`v0.2.0`（2026-12-26）：** 三家服务商实时模型发现与局内免断连热切换（Gemini、OpenRouter、OpenAI 兼容 `/v1`）、中英双语界面与 AI 回复、本地内存缩略图可视化选窗、全局 `F8` 按键说话 + 三家 STT 兜底，以及自定义 AI 性格与说话语气。
- **`v0.1.0`（2026-12-25）：** 独立 Tauri v2 桌面端与免安装 Windows 便携版 `.zip`、隔离式 Windows Graphics Capture 采集子进程、WASAPI 共享流式 TTS（`Seed-TTS 3.0`）、LangChain v1 外层 Agent 与 Google 搜索、开局阵容锚定及本地 CPU `RapidOCR`。

---

## 架构

```mermaid
flowchart LR
    UI["Tauri v2 桌面壳 (Rust + WebView2)<br/>主窗口 · 本地选窗 · 全局快捷键"]
    HUD["Smart Overlay 透明穿透窗<br/>在线徽章 · 可视化卡片 · 路线与高亮"]
    API["FastAPI 本地后端 (localhost)<br/>SessionController · DPAPI 配置 · SSE"]
    AGENT["外层 Agent 与智能入口路由<br/>LangChain v1 · Decision 2 · Wiki & OpenData"]
    WATCH["安静待命循环 (asyncio)<br/>阵容锚定 · 本地 RapidOCR · 可选主动搭话"]
    CAP["独立采集子进程<br/>Windows Graphics Capture · 共享内存"]
    AUDIO["语音收发 (WASAPI Shared)<br/>OpenRouter TTS 输出 · 三家 STT 输入"]

    UI <-->|"REST + SSE"| API
    API -->|"overlay_scene SSE"| HUD
    API <--> AGENT
    API <--> WATCH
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

# 运行测试与构建
uv --directory backend run python -m unittest discover -s tests
npm --prefix frontend test
npm --prefix frontend run build
cargo test --manifest-path frontend/src-tauri/Cargo.toml

# 打包便携版 .zip（输出至 dist-release/）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.3.0
```

## 开源协议

[**MIT License**](LICENSE)
