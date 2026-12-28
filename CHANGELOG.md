# Changelog

All notable changes to **GameAssistance** are documented in this file.

Unversioned pushes to `master` are recorded under **`[Unreleased]`** so every change stays tracked and rolls cleanly into the next tagged release.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

_No unreleased changes yet._

---

## [v0.3.0] - 2026-12-28

### Changed — Product Direction Pivot
- **From proactive companion to pull-first in-game helper & agent:** Previously, GameAssistance leaned toward an always-talking "AI companion" that commented proactively on a timer. After live playtesting, the project pivoted to focus on **on-demand functional help** — planning routes and situations, looking up items/events/builds/guides with live web and OpenData sources, translating in-game chat, and surfacing visual answers in-game. Companionship and speaking tone remain available as an **optional** toggle (**Settings → General → Allow occasional proactive companion remarks**, off by default).

### Added
- **Zero-Injection Smart Overlay HUD & Free-Drag Quadrant Anchoring:**
  - Decoupled Tauri v2 transparent click-through overlay window (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`) aligned to Windowed / Borderless Windowed game bounds via `DWMWA_EXTENDED_FRAME_BOUNDS` (never injects DLLs, hooks DirectX, or reads game memory).
  - Persistent semi-transparent presence badge (`idle` / `recording` / `thinking` + live tool status), auto-fade cards, and instant dismiss via `Alt+Shift+X`.
  - Shared smart visual components rendered inside both the Overlay and the main chat feed: 8 card types (item recommendations, affix diffs, recipe cost breakdown, win-condition assessment, threat priority, combo sequence, tactical quick card, objective timers) and 4 distortion-free `[0..1000]` spatial layers (annotations, animated minimap routes, danger/safe zones, and live chat translation overlays).
  - **Whole-HUD free dragging (`Alt+Shift+O`):** Grab anywhere on the badge or card to reposition freely (with toolbar buttons guarded by `data-no-drag`), 5 quick corner presets (`Top Left` / `Top Center` / `Top Right` / `Bottom Left` / `Bottom Right`) mirrored in **Settings → General**, a 340px dashed answer-card footprint preview while unlocked in idle mode, `Esc` quick re-lock, quadrant inward alignment (`right`/`bottom` edge anchoring so wide or tall cards never clip off-screen), cross-window `localStorage` sync, and a live **Unlock drag now** button in Settings.
  - Hardened Rust main-thread Win32 click-through sync (`reapply_interactive_window_styles` via `run_on_main_thread`) plus instant `overlay-interactive-changed` Tauri events eliminating style-flag races and polling lag.
- **Event-Driven Animated SVG Micro-Icons (`react-useanimations` v3):**
  - Added provider-neutral `ThinkingDelta` reasoning detection across Gemini (`include_thoughts`), OpenRouter, and OpenAI Responses streams (never spoken or rendered as visible reply text).
  - Added deduplicated `reply_phase` SSE events (`18` SSE event types total: `capturing_frame`, `escalating_video`, `routing`, `thinking`, `reasoning`, `synthesizing`, `streaming_text`) across both `WatchSession` and `LangChainAgentBackend`.
  - Added `AgentRuntimePort.report_tool_sub_step()` mid-tool bypass callbacks (`tool_activity` with `status="progress"` and `sub_step`) across all 9 outer-agent tools (web search, source verification, Wiki drafting/saving/reading, frame/clip inspection, roster locking, OCR box detection/calibration, and 1920px two-stage Overlay localization/zoom-refinement/hydration).
  - Built `AnimatedEventIcon` + `eventIconMap` covering 33 distinct animated states across the Main Window header, chat messages, tool pills, and Smart Overlay — using `--ua-knockout` dark-surface mask alignment and single-shot `loop={false}` resting states (0% CPU on completed rows).
- **6 Curated OKLCH Color Palettes:**
  - Replaced the single flat orange accent with 6 switchable dark OKLCH themes in **Settings → General**: **Nebula Indigo (`cyber_indigo`, new default)**, **Aurora Cyan**, **Emerald Jade**, **Amethyst Dusk**, **Crimson Rose**, and **Warm Amber (`amber_classic`)**.
  - Includes subtle two-tone radial ambient sheen (`app-shell-ambient`), zero-FOUC startup loading before React mounts, instant 0 ms cross-window sync between Main Window and Smart Overlay, and persistent `color_palette` backend storage (`Settings`, `settings_store.py`, `PATCH /api/settings`).
- **Entrance Decision Router & Two-Stage Fine Grounding:**
  - Added a fast `gemini-decision-2` entrance router before the outer agent tool loop: sends translation, timers, and quick state reads to **Fast Execution** (`gemini-4-helium`), while routing route planning, Wiki builds, and fine icon highlights to **Deep Planning** (`gemini-4-neon`).
  - Upgraded outer-agent vision capture to `1920px` with `MEDIA_RESOLUTION_HIGH`, two-stage zoom-crop refinement for small hero/item icon highlights, spatial coordinate memory across follow-up turns, and full `SessionRecorder` persistence of outer-agent turns and overlay payloads.
- **Game Knowledge Wiki & OpenData Dialog:**
  - Added in-app Wiki viewer, Markdown editor, and AI web-grounded builder (`GET/PATCH /api/wiki`, `POST /api/wiki/build`) covering game rules, HUD spatial layouts, and authoritative OpenData / lookup sources.

### Changed — UI & Settings Cleanup
- **Quiet-default watch sessions:** Added `proactive_commentary_enabled: bool = False` (with live hot-reload on active sessions via `WatchSession.set_proactive_reply_enabled`), keeping capture, Match Bootstrap roster lock, and local CPU HUD OCR active silently until the user asks via `F8` or chat.
- **Streamlined chat & window connection flow:**
  - Removed the manual 4-tier ask selector (`Fast / Tactical / Coach / Agent`) from `QuestionComposer` and collapsed it into a single row; all text and voice asks now route automatically through `mode="agent"`.
  - Removed redundant `[Fast/Tactical/Coach/Agent]` tier badges from `ChatMessageRow` headers.
  - Simplified `ConnectWindowCard` by removing Game Pacing presets and the Advanced Options collapsible (while retaining backend `SessionStartRequest` fields for CLI/API compatibility).
  - Moved the telemetry toggle (`show_telemetry`) out of `SessionHeader` into **Settings → General**, removed the header quick language toggle (available at the top of **Settings → General**), and hid `Pause / Resume` controls plus `Alt+Shift+P` registration when proactive remarks are off.
- **Streamlined Settings Center:**
  - Reduced **Providers & Models** role assignment from 6 slots to **3 core slots** (Deep Planning & Fine Visual, Fast Execution & Translation, Entrance Router) plus the Smart Agent Entrance Routing toggle. Saving aligns `fast_model_spec` to `medium_model_spec` and clears legacy `utility_model_spec` / `agent_model` overrides; disabling auto-routing falls back to the Deep Planning model when no explicit `agent_model` is set.
  - **Voice & Audio:** Kept **AI Personality & Speaking Tone** preset cards and textarea; removed the `tts_instructions` input and collapsed raw `tts_model` / `tts_voice` monospace inputs behind a **Custom Model / Voice ID** collapsible.
  - **Shortcuts & Voice:** Removed the legacy `In-Game Voice Question Mode` radio group (in-game `F8` PTT now defaults to and dispatches `"agent"`) and hid `shortcut_pause` unless proactive remarks are enabled.
  - **General:** Removed default pacing and video-escalation selectors; added `proactive_commentary_enabled` and `show_telemetry` toggles.
- **Documentation:** Rewrote `README.md` and `README.zh-CN.md` with a plain-language product description, updated shortcuts/architecture, inline changelog summary, and this `CHANGELOG.md`.

---

## [v0.2.0] - 2026-12-26

### Added
- **Multi-provider model discovery & live hot-reload:** Connect **Google Gemini**, **OpenRouter**, or any **OpenAI-compatible `/v1` endpoint** (SiliconFlow, DashScope, DeepSeek, Ollama, vLLM) with automatic `/models` fetching, grouped combobox pickers, native Decisions routing (`gemini-decision-2`, OpenRouter Decisions like `Jev`), Plan B `[SKIP]` fallback, and zero-restart engine hot-swapping mid-match.
- **Bilingual EN / 中文 interface & AI replies:** Full 1:1 English and Simplified Chinese UI dictionaries, live reply language switching, and localized default voice preview.
- **Visual Window Picker:** Local Rust RAM-only desktop thumbnail window selector with zero disk writes and zero window enumeration sent to the backend or AI.
- **Global Shortcuts & Push-to-Talk Voice Input:** Anti-cheat-safe Windows `RegisterHotKey` integration (`F8` hold/toggle PTT, `Alt+Shift+X` cancel, `Alt+Shift+M` mute, `Alt+Shift+P` pause), 3-provider STT fallback (`gemini-3.5-transcribe` primary with live match vocabulary), and live hotkey-safe key-capture UI.
- **Customizable AI Personality & Settings Center:** DPAPI-encrypted local API key store (`%LOCALAPPDATA%\GameAssistance\settings.json`), live 0%–150% TTS volume slider, WASAPI device selection, single-scroller Settings layout, and live hot-reloading `assistant_persona_prompt` preset cards.

### Fixed
- Reset `$LASTEXITCODE` after `gh release view` in the GitHub Actions Draft Release workflow (`75ce776`).
- Fixed CORS `PATCH` preflight allowance for local origins and single-scroller layout clipping in Settings.

---

## [v0.1.0] - 2026-12-25

### Added
- **Standalone Tauri v2 Desktop App & Portable Windows `.zip`:** Native dark shell (`Rust` + `WebView2`), automatic local Python backend supervisor with Reuse vs. Managed Win32 Job Object lifecycle, dynamic localhost port relocation, MIT license, and automated portable packaging (`scripts/package-portable.ps1` + GitHub Actions Draft Release workflow).
- **Isolated Screen Capture & Watch Loop:** Separate `windows-capture` worker process over shared memory (`Seqlock`), L0 perceptual motion gate, 4-tier routing pipeline (`utility` / `fast` / `medium` / `strong`), pacing presets, and incremental JSON session logging.
- **Real-Time Streaming Voice Output:** Decoupled OpenRouter TTS layer (`bytedance-seed/seed-tts-3-0`, raw streaming `pcm`, Windows WASAPI Shared mode) with ~20 ms fade-out interruption on cancel or new user speech.
- **Outer Interactive Agent & Match Awareness:** LangChain v1 outer agent (`create_agent`) with Google Search grounding, automated per-game `wiki.md` creation, start-of-match durable roster lock (`Match Bootstrap`), optional local CPU `RapidOCR`, always-on narrow chat UI, and FastAPI persistent JSON SSE stream.
