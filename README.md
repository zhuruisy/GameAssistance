<div align="center">

# GameAssistance

**A lightweight Windows desktop AI companion that sits next to your game, watches along, and chats back by text or voice.**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#architecture)

**English** | [简体中文](README.zh-CN.md)

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> Built with the assistance of [**Google Antigravity**](https://antigravity.google) and [**Gemini**](https://deepmind.google/technologies/gemini/).

## What It Does

GameAssistance runs beside your game in a plain dark desktop window (no in-game overlay). It watches the game window via **Windows Graphics Capture**, stays quiet when nothing is going on, and chimes in when something happens or when you ask.

### Features

- **Low overhead:** Screen capture runs in its own background process with a shared-memory frame buffer and a short rolling video buffer, so it stays out of your game's way.
- **Knows when to stay quiet:** Checks for frame changes locally, then asks `gemini-decision-2` whether to speak, so it stays silent in lobbies, menus, and idle screens. When it talks, it chooses between quick reactions (`fast`), short tactical reminders (`medium`), or macro advice (`strong`), while keeping separate match notes in the background.
- **Real-time voice:** Streams speech via OpenRouter (`bytedance-seed/seed-tts-3-0`) through **Windows WASAPI Shared Mode**, mixing cleanly with game audio. Supports fast interruption (~20 ms), a live 0%–150% volume slider, and both English and Chinese.
- **Push-to-talk & global hotkeys:** Hold `F8` to ask a question without alt-tabbing. Uses standard Win32 `RegisterHotKey` hotkeys and `gemini-3.5-transcribe`, fed with current match hero/item terms so game names get recognized accurately.
- **Visual window picker:** Pick your game from a local thumbnail grid instead of typing titles. Previews live in desktop RAM only, never touch disk, and are never sent to the backend or AI.
- **Always-on chat & tools:** Chat before, during, or after a match. Includes Google Search grounding, auto-generated local `wiki.md` files per game, start-of-match roster tracking (so it doesn't mix up allies and enemies), optional CPU-only HUD OCR (`RapidOCR`), and post-match log review.
- **English & Simplified Chinese:** Click **`中文 / EN`** in the header to switch the UI, AI replies, and voice preview right away without restarting.

---

## API Keys (v0.1.0)

> [!TIP]
> For v0.1.0, configuring **Google Gemini + OpenRouter** in **Settings → API Keys** gives you the full setup:
>
> 1. **Google Gemini API Key** ([Google AI Studio](https://aistudio.google.com/apikey)) — *Main models & voice input*
>    - Handles silence/routing (`gemini-decision-2`), vision chat (`gemini-3.6-flash` / `gemini-4-helium` / `gemini-4-neon`), built-in Google Search, and push-to-talk transcription (`gemini-3.5-transcribe`).
>    - **Text-only works fine:** You can use Gemini by itself if you don't need voice output.
> 2. **OpenRouter API Key** ([OpenRouter](https://openrouter.ai/keys)) — *Voice output & model swapping*
>    - Handles streaming **`Seed-TTS 3.0`** voice output (English & Chinese) and lets you swap in open-source vision models (like Qwen or DeepSeek) for the fast reaction slot.
> 3. **OpenAI API Key** *(Optional)* — Supported as an alternative vision/agent engine (`store=False`).
>
> Keys saved in Settings are encrypted on Windows with **DPAPI** inside `%LOCALAPPDATA%\GameAssistance\settings.json`.

---

## Quick Start (Portable Windows `.zip`)

No Python, Node.js, `uv`, or installer needed:

1. **Download & unzip** `GameAssistance-<version>-win64.zip` from [**GitHub Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) anywhere (for example `D:\Apps\GameAssistance\`). Keep `GameAssistance.exe` and the `runtime/` folder together:
   - `GameAssistance/GameAssistance.exe` — desktop app
   - `GameAssistance/runtime/` — bundled Python 3.12 and backend packages
   - `GameAssistance/README-QUICKSTART.txt` — offline quick-start notes
2. **Run `GameAssistance.exe`** — it starts the bundled backend silently in the background (if `:8000` is already taken, it automatically picks a free port for the backend, UI, and hotkeys) and cleans everything up when you close the window.
3. **Add keys & pick a game:**
   - Open **Settings → API Keys**, paste your **Google Gemini** and/or **OpenRouter** key, and click **Test Connection**.
   - Click **Choose Game Window**, pick your running game, and play.
   - Use **`中文 / EN`** in the top bar anytime to switch languages.

> [!NOTE]
> - **Upgrading:** Just replace the `GameAssistance/` folder with the newer zip. Your settings, game wikis, OCR regions, and session logs live in `%LOCALAPPDATA%\GameAssistance\`, so nothing gets wiped.
> - **Windows SmartScreen:** Since releases aren't code-signed, Windows may warn you on first launch. Click **More info → Run anyway** (you can verify the file against `SHA256SUMS.txt`).
> - **Display mode:** **Borderless Windowed** or **Windowed** works best for Windows Graphics Capture and side-by-side viewing.

---

## Global Shortcuts

Works while playing windowed or borderless games. You can rebind or clear any shortcut in **Settings → Shortcuts & Voice**:

| Shortcut | Action | Notes |
| --- | --- | --- |
| `F8` | **Push-to-Talk** | Hold to speak (or switch to toggle); cuts off current speech immediately |
| `Alt+Shift+X` | **Stop / Cancel** | Stops the current reply, recording, and voice playback (~20 ms) |
| `Alt+Shift+M` | **Mute / Unmute** | Skips TTS calls while muted to save API cost; text still streams |
| `Alt+Shift+P` | **Pause / Resume** | Pauses proactive comments while keeping capture active for Q&A |
| `Esc` *(in-app)* | **Close / Stop** | Closes Settings/dialogs first, or stops speech when focused in chat |

*(Windows UIPI note: if a game runs as Administrator, Windows blocks non-elevated apps from catching global hotkeys while that game is focused.)*

---

## Privacy & Anti-Cheat

- **No injection, no overlay:** Only uses standard user-mode Windows APIs (**Windows Graphics Capture**, **`RegisterHotKey`**, **WASAPI Shared Mode**). It never hooks DirectX/Vulkan, never reads game memory, and never draws on top of the game.
- **Local window picker:** Window listing and thumbnails run in Rust only when you click **Choose Game Window**, stay in RAM, and are never saved or sent to the backend/AI.
- **Stateless API calls:** Chat history stays local. LangSmith tracing is off, and OpenAI calls pass `store=False`.
- **Encrypted keys:** API keys entered in the UI are encrypted with Windows **DPAPI** (`CryptProtectData`) for your Windows user account.

---

## Architecture

```mermaid
flowchart LR
    UI["Tauri v2 Shell (Rust + WebView2)<br/>React 19 · Tailwind v4 · Window Picker · Global Hotkeys"]
    API["FastAPI Backend (localhost)<br/>SessionController · DPAPI Settings · JSON SSE"]
    WATCH["Watch Loop (asyncio)<br/>Motion Gate · Decision 2 · Roster Lock · RapidOCR"]
    CAP["Capture Worker Process<br/>Windows Graphics Capture · Shared Memory · Video Ring"]
    AGENT["Interactive Agent<br/>LangChain v1 · Google Search · Auto Wiki"]
    AUDIO["Voice I/O (WASAPI Shared)<br/>Seed-TTS 3.0 Out · Gemini 3.5 Transcribe In"]

    UI <-->|"REST + SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## Development

### Prerequisites

- **Windows 10 / 11 (x64)** with Edge WebView2 Runtime
- **Python 3.12** via [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22+** (`npm`)
- **Rust** (`stable-x86_64-pc-windows-msvc`) + Visual Studio C++ Build Tools *(only needed for Tauri builds)*

### Run Locally

```powershell
# 1. Clone and install dependencies
git clone https://github.com/zhuruisy/GameAssistance.git
cd GameAssistance
uv --directory backend sync
npm --prefix frontend install

# 2. Optional: copy .env (or just enter keys in Settings -> API Keys)
Copy-Item .env.example .env

# 3a. Run the desktop app in dev mode (reuses or auto-starts the local backend)
npm --prefix frontend run tauri dev

# 3b. Or run backend and browser frontend separately
uv --directory backend run uvicorn app.main:app --reload
npm --prefix frontend run dev
```

### Tests & Packaging

```powershell
# Backend tests
uv --directory backend run python -m unittest discover -s tests

# Frontend tests & build
npm --prefix frontend test
npm --prefix frontend run build

# Rust tests & standalone exe
cargo test --manifest-path frontend/src-tauri/Cargo.toml
npm --prefix frontend run tauri build -- --no-bundle

# Build portable .zip + SHA256SUMS.txt into dist-release/
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.1.0
```

---

## License

Released under the [**MIT License**](LICENSE).
