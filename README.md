<div align="center">

# GameAssistance

**An on-demand in-game AI helper and tactical agent for Windows PC games.**

GameAssistance runs quietly beside your game. Whenever you want to plan a farming route on the minimap, decide which item or affix to pick, look up current patch builds, event items, or guides, or translate foreign chat on screen, press **`F8`** to ask by voice (or type in the panel) without alt-tabbing. It reads your live game window, consults local game Wikis and live OpenData / web sources, draws visual cards, routes, and highlights onto a click-through **Smart Overlay**, and speaks a concise answer aloud — with optional light companionship available in Settings.

[![Latest Release](https://img.shields.io/github/v/release/zhuruisy/GameAssistance?display_name=tag&sort=semver&style=flat-square)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/zhuruisy/GameAssistance/releases/latest)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Stack](https://img.shields.io/badge/Stack-Tauri%20v2%20%C2%B7%20React%2019%20%C2%B7%20FastAPI-6366f1?style=flat-square)](#architecture)

**English** | [简体中文](README.zh-CN.md)

</div>

---

> <img src="https://antigravity.google/assets/image/antigravity-logo.png" alt="Google Antigravity" width="18" align="absmiddle" /> Built with [**Google Antigravity**](https://antigravity.google) and [**Gemini**](https://deepmind.google/technologies/gemini/).

## What It Helps You Do

- **Minimap Route & Situation Planning:** Ask where to farm safely or whether to take a fight — draws animated routes and danger zones directly over the game screen alongside win-condition and threat cards.
- **Item Builds, Affixes & Guide Lookup:** Ask what to buy next, how much gold is missing for a recipe, or whether to keep or reroll an affix — combines live screen reading with web search and OpenData stats to pop up visual item and affix cards.
- **Instant Screen Translation & Timers:** Translate foreign in-game chat right beside the chat box or start objective and cooldown timers through fast, low-latency routing.
- **Per-Game Knowledge Wiki & Quiet Background Awareness:** Builds and edits a local `wiki.md` (rules, HUD layout, OpenData endpoints) per game, locks match rosters and HUD numbers silently in the background, and stays **100% quiet by default** until you ask (optional proactive companion chatter toggle in Settings).
- **Live Event-Driven Animations & 6 Color Palettes:** Real-time animated SVG micro-icons (`react-useanimations`) mirror each exact backend thinking phase and tool sub-step (search, verify, Wiki draft, zoom-refine), paired with **6 switchable dark OKLCH color palettes** (default: Nebula Indigo) and a free-drag / 5-corner Smart Overlay (`Alt+Shift+O`).

---

## In Action

> Captured from real local recordings (`Dota 2` & `The Bazaar`) running through the live `SessionController`, `gemini-decision-2` router, `gemini-4-neon` / `gemini-4-helium`, and compiled React Smart Overlay UI.

### 1. Minimap Farming Route + Danger Zone (`2.6×` Smooth Zoom)

![Dota 2 minimap farming route and danger zone demo](docs/media/demo-minimap-route-zoom.gif)

*`F8` voice ask → live event-driven SVG phase icons (`routing` → `reasoning` → `hydrating_overlay`) → tactical advice card + animated curved route (`1 → 2 → 3 → 4`) and pulsing `No Vision` danger zone directly on the bottom-left minimap, zoomed in smoothly to `2.6×`.*

### 2. Item Recommendation + `1920px` Two-Stage Fine Grounding (`1.5×` Zoom)

![The Bazaar item recommendation and two-stage zoom highlight demo](docs/media/demo-item-zoom-grounding.gif)

*Runs `locating_targets` → `zoom_refining` → `hydrating_overlay` on a `1920px` shop frame, placing a pixel-accurate `Blue Burn Totem` highlight beside the Smart Overlay `Buy Now` item card.*

### 3. 6 OKLCH Color Palettes & Free-Drag Overlay (`Alt+Shift+O`)

![6 OKLCH color palettes and Alt+Shift+O overlay drag demo](docs/media/demo-palettes-and-drag.gif)

*Instant zero-reload switching across all 6 themes (**Nebula Indigo**, **Aurora Cyan**, **Emerald Jade**, **Amethyst Dusk**, **Crimson Rose**, **Warm Amber**), followed by unlocking and dragging the Smart Overlay to snap flush top-right with inward edge alignment.*

---

## Quick Start

### Option 1: Portable Windows `.zip` (`v0.3.0` Release — Recommended)

No Python, Node.js, or installer needed:

1. Download and unzip `GameAssistance-v0.3.0-win64.zip` from [**Releases**](https://github.com/zhuruisy/GameAssistance/releases/latest) (keep `GameAssistance.exe` next to `runtime/`).
2. Launch **`GameAssistance.exe`** — it starts the bundled backend silently (auto-relocating if port `8000` is busy) and cleans up on exit.
3. Open **Settings → Providers & Models**, paste an API key for any supported provider (optionally pick from **6 color palettes** or **Overlay corner presets** in **Settings → General**), click **Choose Game Window**, and press **`F8`** in-game whenever you need help — or press **`Alt+Shift+O`** to drag the Smart Overlay anywhere.

### Option 2: Run from Source

See [Development](#development) to run `npm --prefix frontend run tauri dev` from the latest `master` checkout.

> [!TIP]
> User settings, encrypted keys (DPAPI), game wikis, and logs live in `%LOCALAPPDATA%\GameAssistance\`, so upgrading the app folder keeps your data. Use **Borderless Windowed** or **Windowed** mode for capture and Smart Overlay alignment. (Releases are unsigned; click *More info → Run anyway* if SmartScreen prompts.)

---

## Providers & API Keys

Any single provider is enough to get started; combine them for the best cost and voice setup:

| Provider | What It Powers | Notes |
| --- | --- | --- |
| **Google Gemini** ([AI Studio](https://aistudio.google.com/apikey)) | Vision & planning (`gemini-4-neon`, `gemini-4-helium`), entrance router (`gemini-decision-2`), Google Search, `gemini-3.5-transcribe` STT | Best all-in-one text, vision, search & STT option |
| **OpenRouter** ([Keys](https://openrouter.ai/keys)) | Streaming voice output (`Seed-TTS 3.0`), multi-vendor VLMs, native Decisions (`Jev`, `Gemini Decision 2`) | Required for built-in voice output |
| **OpenAI / Compatible** | Official OpenAI or any `/v1` gateway (SiliconFlow, DashScope, DeepSeek, Ollama, vLLM) | Custom Base URL supported |

---

## In-Game Shortcuts

Rebind or disable any shortcut in **Settings → Shortcuts & Voice**:

| Shortcut | Action |
| --- | --- |
| `F8` | **Push-to-Talk** voice question (hold or toggle; interrupts current speech) |
| `Alt+Shift+X` | **Stop / Cancel** active reply, recording, voice output (~20 ms), and dismiss Smart Overlay card |
| `Alt+Shift+M` | **Mute / Unmute** voice output (skips TTS calls while muted) |
| `Alt+Shift+O` | **Unlock / Lock Smart Overlay HUD** to freely drag the badge or card anywhere (with 5 quick corner presets, 340px card footprint preview, and inward edge alignment; press again or `Esc` to restore click-through) |
| `Esc` *(in-app)* | Close dialogs / Settings or stop active speech |

*(An optional `Alt+Shift+P` Pause / Resume shortcut appears when **Allow occasional proactive companion remarks** is enabled in **Settings → General**.)*

*(Windows blocks non-elevated global hotkeys while an Administrator-elevated game window is focused.)*

---

## Privacy & Anti-Cheat Safety

- **Zero-injection, user-mode APIs only:** Uses standard **Windows Graphics Capture**, **`RegisterHotKey`**, **WASAPI Shared Mode**, and an external click-through transparent window (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`). Never injects DLLs, hooks DirectX, or reads game memory.
- **Local-only window picker:** Window thumbnails are captured in Rust RAM on click, never written to disk, and never sent to the backend or AI.
- **Stateless & encrypted:** Chat history stays local (`store=False` on official OpenAI, LangSmith disabled); API keys are encrypted at rest with Windows **DPAPI**.

---

## Changelog

Full commit-level history and versioned changes are tracked in [**`CHANGELOG.md`**](CHANGELOG.md).

### `v0.3.0` (2026-12-28) — Changes from `v0.2.0` to `v0.3.0`

- **Direction Pivot (Pull-First Quiet Helper):** Shifted from a talkative, proactive "AI companion" toward an **on-demand functional in-game AI helper & agent** — focused on route planning, item/event/guide lookup, translation, and visual overlay answers when asked. Companionship remains available as an optional toggle (**Settings → General**).
- **Zero-Injection Smart Overlay HUD & Free-Drag Anchoring:** Added a decoupled click-through overlay window aligned to game bounds with 8 shared visual card types, 4 spatial layers (annotations, animated minimap routes, danger zones, live chat translations), whole-badge/whole-card free dragging (`Alt+Shift+O`), 5 corner presets, 340px footprint preview in idle mode, `Esc` quick re-lock, quadrant inward alignment, and race-free main-thread Win32 hit-test syncing.
- **Entrance Decision Router & 1920px Two-Stage Fine Grounding:** Routes every `mode="agent"` question automatically between **Fast Execution** (`gemini-4-helium`) and **Deep Planning** (`gemini-4-neon`), with `1920px` two-stage zoom-crop refinement for small hero/item icon highlights and spatial coordinate memory across follow-up turns.
- **Game Wiki & OpenData Dialog:** Added in-app viewer, Markdown editor, and AI web-grounded builder for per-game `wiki.md` files (rules, HUD layout, and OpenData lookup sources).
- **Event-Driven Animated SVG Micro-Icons (`react-useanimations` v3):** Added provider-neutral `ThinkingDelta` reasoning detection, deduplicated `reply_phase` SSE events (`18` event types total), and mid-tool `sub_step` progress callbacks across all 9 outer-agent tools driving 33 distinct icon states in Main Window and Overlay (0% CPU when completed).
- **6 Curated OKLCH Color Palettes & 3-Role Settings Cleanup:** Replaced the single orange accent with **Nebula Indigo** (new default), **Aurora Cyan**, **Emerald Jade**, **Amethyst Dusk**, **Crimson Rose**, and **Warm Amber** with zero-FOUC load and instant cross-window sync; streamlined role selection to **3 core slots** while removing legacy composer/panel clutter.

### Earlier Releases

- **`v0.2.0` (2026-12-26):** Live multi-provider model discovery & mid-match hot-reload (Gemini, OpenRouter, OpenAI-compatible `/v1`), bilingual EN / 中文 UI & AI replies, visual Window Picker with local RAM thumbnails, global `F8` Push-to-Talk + 3-provider STT fallback, and customizable AI speaking persona.
- **`v0.1.0` (2026-12-25):** Standalone Tauri v2 desktop app & zero-install portable Windows `.zip`, isolated Windows Graphics Capture worker, streaming WASAPI Shared TTS (`Seed-TTS 3.0`), LangChain v1 outer agent with Google Search, start-of-match roster lock, and local CPU `RapidOCR`.

---

## Architecture

```mermaid
flowchart LR
    UI["Tauri v2 Shell (Rust + WebView2)<br/>Main Window · Window Picker · Global Hotkeys"]
    HUD["Smart Overlay Window (Click-Through)<br/>Presence Badge · Visual Cards · Routes & Highlights"]
    API["FastAPI Backend (localhost)<br/>SessionController · DPAPI Settings · SSE"]
    AGENT["Outer Agent & Entrance Router<br/>LangChain v1 · Decision 2 · Wiki & OpenData"]
    WATCH["Quiet Watch Loop (asyncio)<br/>Roster Lock · Local RapidOCR · Optional Chatter"]
    CAP["Capture Worker Process<br/>Windows Graphics Capture · Shared Memory"]
    AUDIO["Voice I/O (WASAPI Shared)<br/>OpenRouter TTS Out · 3-Provider STT In"]

    UI <-->|"REST + SSE"| API
    API -->|"overlay_scene SSE"| HUD
    API <--> AGENT
    API <--> WATCH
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
npm --prefix frontend run build
cargo test --manifest-path frontend/src-tauri/Cargo.toml

# Package portable zip into dist-release/
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.3.0
```

## License

[**MIT License**](LICENSE)
