<div align="center">

# GameAssistance

**A lightweight Windows desktop AI gaming companion that watches your game live, reacts like a friend, gives crisp tactical & macro reads, and talks back with low-latency voice.**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](https://github.com/zhuruisy/GameAssistance)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#architecture)

**English** | [简体中文](README.zh-CN.md)

</div>

---

## What It Does

GameAssistance runs beside your game as a lightweight native dark desktop window (no invasive in-game overlay). It captures your chosen game window through the **Windows Graphics Capture API**, decides **when to stay quiet and when to speak**, and responds with natural spoken commentary, hands-free voice Q&A, or tool-assisted research.

### Key Features

- **Low-Overhead Dual-Buffer Capture:** Runs Windows Graphics Capture inside an isolated worker process with a lock-free shared-memory frame ring buffer and an in-memory video clip ring buffer so your game FPS stays untouched.
- **Knows When to Stay Quiet (4-Tier Smart Routing):** Combines a local pixel-motion gate with **`gemini-decision-2`** 4-way probability gating — stays silent in lobbies, menus, or static scenes, and dispatches live moments across:
  - **Buddy (`fast`)**: 100% pure emotional companionship (hype, comfort, teammate banter — zero backseating).
  - **Tactical (`medium`)**: Peer-level 1–2 minute observations and timing notes.
  - **Macro Coach (`strong`)**: Calm-window 3–5 minute build paths and win-condition reads.
  - **Match Notes (`utility`)**: Low-frequency durable match memory decoupled from fast companion models.
- **Real-Time Low-Latency Voice Output (TTS):** Streams raw PCM via OpenRouter **`bytedance-seed/seed-tts-3-0`** into **Windows WASAPI Shared Mode** (mixes cleanly with game audio, ~20 ms instant interrupt, live 0%–150% volume slider, and bilingual English/Chinese speech out of the box).
- **Hands-Free Push-to-Talk & Global Hotkeys:** Anti-cheat-safe Win32 `RegisterHotKey` global shortcuts (immune to WebView2 background throttling) paired with **`gemini-3.5-transcribe`** speech-to-text boosted by live match hero/item vocabulary.
- **Discord-Style Local Window Picker:** Click-triggered visual thumbnail grid rendered strictly in local desktop memory — never written to disk, never exposed to the backend or AI.
- **Always-On LangChain v1 Agent:** Chat before, during, or after matches with live Google Search grounding, automated per-game `wiki.md` creation, **Match Bootstrap** (locks 5v5 rosters & player identity so fast models never mix up allies and enemies), on-demand local CPU **RapidOCR** HUD reading, and post-match log review.
- **Full Bilingual Support (English & Simplified Chinese):** One-click **`中文 / EN`** switching in the header or Settings immediately updates the entire desktop UI, AI commentary/Agent reply language, and voice preview without restarting.

---

## Recommended API Keys (v0.1.0)

> [!TIP]
> For the best v0.1.0 experience, we recommend configuring **both Google Gemini + OpenRouter** in **Settings → API Keys**:
>
> 1. **Google Gemini API Key** ([Get key at Google AI Studio](https://aistudio.google.com/apikey)) — *Recommended core brain*
>    - Powers `gemini-decision-2` smart silence/routing, multi-tier vision commentary (`gemini-3.6-flash` / `gemini-4-helium` / `gemini-4-neon`), native Google Search grounding (zero extra search key), and `gemini-3.5-transcribe` Push-to-Talk speech recognition.
>    - **Text-only ready:** Works cleanly on its own if you prefer text-only chat without voice output.
> 2. **OpenRouter API Key** ([Get key at OpenRouter](https://openrouter.ai/keys)) — *Recommended for voice & model mixing*
>    - Powers real-time streaming **`Seed-TTS 3.0`** bilingual voice output (English & Chinese) and optional hybrid open-source vision models (e.g., Qwen / DeepSeek) for the fast companion slot.
> 3. **OpenAI API Key** *(Optional)* — Available as an alternative vision/agent engine (`store=False`).
>
> All keys entered in Settings are encrypted at rest on Windows with **DPAPI** (current-user scope) inside `%LOCALAPPDATA%\GameAssistance\settings.json` and are never committed or returned in plaintext.

---

## Quick Start (Portable Windows `.zip`)

No Python, Node.js, or installer required — download, unzip, and play:

1. **Download & Unzip** the latest portable Windows `.zip` archive from [**GitHub Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) to any folder (e.g., `D:\Apps\GameAssistance\`).
2. **Launch `GameAssistance.exe`** — the desktop app automatically starts its local Python backend in the background (with zero console window) and shuts it down cleanly when you close the window.
3. **Add Your API Keys & Pick Your Game:**
   - Open **Settings → API Keys** and paste your **Google Gemini** and **OpenRouter** keys (use **Test Connection** to verify).
   - Click **Choose Game Window**, pick your running game (or double-click its preview card), and jump in!
   - Click **`中文 / EN`** in the top bar anytime to switch both the UI and AI reply language on the fly.

> [!NOTE]
> - **Windows SmartScreen:** Because open-source releases are unsigned, Windows may display *"Windows protected your PC"* on first launch. Click **More info → Run anyway** (you can verify the download against the release's `SHA256SUMS.txt`).
> - **Display Mode:** **Borderless Windowed** or **Windowed** mode is recommended for reliable Windows Graphics Capture and side-by-side companion viewing.

---

## Default Global Shortcuts

All shortcuts work without alt-tabbing out of windowed/borderless games and can be customized or disabled under **Settings → Shortcuts & Voice**:

| Shortcut | Action | Notes |
| --- | --- | --- |
| `F8` | **Push-to-Talk / Voice Question** | Hold to speak (or switch to Press-to-Toggle); interrupts current speech immediately |
| `Alt+Shift+X` | **Silence / Interrupt Reply** | Cancels active AI generation, voice recording, and voice playback within ~20 ms |
| `Alt+Shift+M` | **Mute / Unmute Voice** | Skips cloud TTS synthesis while muted to save cost; text still streams live |
| `Alt+Shift+P` | **Pause / Resume Auto-Watch** | Pauses proactive commentary while keeping capture alive for live voice/text Q&A |
| `Esc` *(in-app)* | **Close Settings / Silence** | Closes Settings/dialogs first, or interrupts active speech while focused in chat |

*(Windows UIPI note: if a game runs elevated as Administrator, Windows restricts non-elevated apps from receiving global hotkeys while that game is focused.)*

---

## Privacy & Anti-Cheat Safety

- **Zero Injection & Zero Overlay:** Uses only official user-mode Windows APIs (**Windows Graphics Capture** + **`RegisterHotKey`** + **WASAPI Shared Mode**). Never hooks DirectX/Vulkan, never reads game memory, and never injects overlays.
- **Local-Only Window Picker:** Desktop window enumeration and thumbnail previews run inside Rust strictly when you click **Choose Game Window**, stay purely in RAM, and are never written to disk or sent to Python/LLMs.
- **Stateless AI Calls:** Conversation history stays on your machine; LangChain runs with zero cloud tracing (`LANGSMITH_TRACING` off) and OpenAI calls use `store=False`.
- **Encrypted Local Secrets:** API keys saved through the UI are protected via Windows **DPAPI** (`CryptProtectData`) tied to your Windows user profile.

---

## Architecture

```mermaid
flowchart LR
    UI["Tauri v2 Shell (Rust + WebView2)<br/>React 19 · Tailwind v4 · Local Window Picker · Global Hotkeys"]
    API["FastAPI Backend (:8000)<br/>SessionController · DPAPI Settings · Native JSON SSE"]
    WATCH["Inner Watch Loop (asyncio)<br/>L0 Motion Gate · Decision 2 · Match Bootstrap · RapidOCR"]
    CAP["Isolated Capture Worker<br/>Windows Graphics Capture · Seqlock SharedMemory · Video Ring"]
    AGENT["Outer Interactive Agent<br/>LangChain v1 · Google Search Grounding · Auto Wiki"]
    AUDIO["Voice I/O (WASAPI Shared)<br/>Seed-TTS 3.0 PCM Out · Gemini 3.5 Transcribe PTT In"]

    UI <-->|"REST + Persistent SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## Local Development

### Prerequisites

- **Windows 10 / 11 (x64)** with Microsoft Edge WebView2 Runtime
- **Python 3.12** managed via [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** (`npm`)
- **Rust toolchain** (`stable-x86_64-pc-windows-msvc`) + Visual Studio C++ Build Tools *(only needed for building the Tauri desktop shell)*

### Setup & Run

```powershell
# 1. Clone and install dependencies
git clone https://github.com/zhuruisy/GameAssistance.git
cd GameAssistance
uv --directory backend sync
npm --prefix frontend install

# 2. Optional: configure .env (or paste keys directly in Settings -> API Keys)
Copy-Item .env.example .env

# 3a. Run full desktop app in dev mode (auto-manages or reuses local backend)
npm --prefix frontend run tauri dev

# 3b. Or run backend + web frontend separately in a browser
uv --directory backend run uvicorn app.main:app --reload
npm --prefix frontend run dev
```

### Build & Tests

```powershell
# Python backend unit tests
uv --directory backend run python -m unittest discover -s tests

# React + TypeScript tests & production bundle
npm --prefix frontend test
npm --prefix frontend run build

# Rust / Tauri unit tests & standalone Release executable
cargo test --manifest-path frontend/src-tauri/Cargo.toml
npm --prefix frontend run tauri build -- --no-bundle
```

---

## License

Released under the **MIT License**.
