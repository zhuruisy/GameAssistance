<div align="center">

# GameAssistance

**A lightweight Windows desktop AI companion that watches your game beside you and chats by text or voice.**

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#architecture)

**English** | [简体中文](README.zh-CN.md)

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> Built with [**Google Antigravity**](https://antigravity.google) and [**Gemini**](https://deepmind.google/technologies/gemini/).

## Highlights

- **Low overhead, no overlay:** Runs in a standalone dark window using an isolated **Windows Graphics Capture** process with shared memory.
- **Knows when to stay quiet:** Local motion gating plus native Decisions API routing (Google Gemini or OpenRouter) — or zero-extra-cost Plan B fallback (`[SKIP]`) when no decision model is selected.
- **Mix providers freely (`v0.2.0`):** Connect **Google Gemini**, **OpenRouter**, or any **OpenAI-compatible `/v1` endpoint** (SiliconFlow, DashScope, DeepSeek, Ollama, vLLM). Auto-fetches live model lists and hot-reloads model changes mid-match without reconnecting.
- **Real-time voice & custom tone:** Streaming WASAPI Shared TTS (`Seed-TTS 3.0`, ~20 ms interrupt, live 0%–150% volume), hold-`F8` push-to-talk with 3-provider STT fallback, and customizable AI personality/tone that hot-reloads immediately.
- **Visual window picker & match tools:** Local RAM-only thumbnail window picker, always-on chat with Google Search, auto-generated game `wiki.md`, start-of-match roster lock, optional CPU `RapidOCR`, and post-match review.
- **Instant EN / 中文 switch:** Click **`中文 / EN`** in the header to switch UI, AI replies, and voice preview live.

---

## Quick Start (Portable Windows `.zip`)

No Python, Node.js, or installer needed:

1. Download and unzip `GameAssistance-<version>-win64.zip` from [**Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) (keep `GameAssistance.exe` next to `runtime/`).
2. Launch **`GameAssistance.exe`** — it starts the bundled backend silently (auto-relocating if port `8000` is busy) and cleans up on exit.
3. Open **Settings → Providers & Models**, paste an API key for any supported provider, then click **Choose Game Window** to start.

> [!NOTE]
> User settings, keys (DPAPI-encrypted), game wikis, and logs live in `%LOCALAPPDATA%\GameAssistance\`, so replacing the app folder to upgrade preserves your data. Use **Borderless Windowed** or **Windowed** mode for best capture reliability. (Releases are unsigned; click *More info → Run anyway* if SmartScreen prompts.)

---

## Providers & API Keys

Any single provider is enough to get started; combine them for the best cost/voice setup:

| Provider | What It Powers | Notes |
| --- | --- | --- |
| **Google Gemini** ([AI Studio](https://aistudio.google.com/apikey)) | Vision tiers, `gemini-decision-2`, Google Search, `gemini-3.5-transcribe` STT | Best all-in-one text + STT option |
| **OpenRouter** ([Keys](https://openrouter.ai/keys)) | Streaming TTS (`Seed-TTS 3.0`), multi-vendor VLMs, native Decisions (`Jev`, `Gemini Decision 2`) | Required for built-in voice output |
| **OpenAI / Compatible** | Official OpenAI or any `/v1` gateway (SiliconFlow, DashScope, DeepSeek, Ollama, vLLM) | Custom Base URL supported |

---

## Global Shortcuts

Rebind or disable any shortcut in **Settings → Shortcuts & Voice**:

| Shortcut | Action |
| --- | --- |
| `F8` | **Push-to-Talk** (hold or toggle; interrupts current speech) |
| `Alt+Shift+X` | **Stop / Cancel** current reply, recording, and voice (~20 ms) |
| `Alt+Shift+M` | **Mute / Unmute** voice output (skips TTS calls while muted) |
| `Alt+Shift+P` | **Pause / Resume** proactive comments (Q&A stays active) |
| `Esc` *(in-app)* | Close Settings/dialogs or stop active speech |

*(Windows blocks non-elevated global hotkeys while an Administrator-elevated game window is focused.)*

---

## Privacy & Anti-Cheat

- **User-mode APIs only:** Uses standard **Windows Graphics Capture**, **`RegisterHotKey`**, and **WASAPI Shared Mode** — no injection, no hooks, no overlay.
- **Local-only window picker:** Thumbnails are captured in Rust RAM on click, never written to disk, and never sent to the backend or AI.
- **Stateless & encrypted:** Chat history stays local (`store=False` on official OpenAI, LangSmith off); API keys are encrypted with Windows **DPAPI**.

---

## Architecture

```mermaid
flowchart LR
    UI["Tauri v2 Shell (Rust + WebView2)<br/>React 19 · Window Picker · Global Hotkeys"]
    API["FastAPI Backend (localhost)<br/>SessionController · DPAPI Settings · SSE"]
    WATCH["Watch Loop (asyncio)<br/>Motion Gate · Native Decisions · Roster Lock · RapidOCR"]
    CAP["Capture Worker Process<br/>Windows Graphics Capture · Shared Memory"]
    AGENT["Outer Agent<br/>LangChain v1 · Web Search · Auto Wiki"]
    AUDIO["Voice I/O (WASAPI Shared)<br/>OpenRouter TTS Out · 3-Provider STT In"]

    UI <-->|"REST + SSE"| API
    API <--> WATCH
    API <--> AGENT
    WATCH <--> CAP
    API <--> AUDIO
```

---

## Development

Requires **Windows 10/11 (x64)**, **Python 3.12** ([`uv`](https://docs.astral.sh/uv/)), **Node.js 22+**, and **Rust + MSVC Build Tools** (for Tauri builds).

```powershell
# Install
uv --directory backend sync
npm --prefix frontend install

# Run desktop app in dev mode (or run uvicorn + vite separately)
npm --prefix frontend run tauri dev

# Tests & build
uv --directory backend run python -m unittest discover -s tests
npm --prefix frontend test
cargo test --manifest-path frontend/src-tauri/Cargo.toml

# Package portable zip into dist-release/
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.2.0
```

## License

[**MIT License**](LICENSE)
