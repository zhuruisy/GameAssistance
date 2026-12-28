# GameAssistance

Guidance for AI coding agents working in this repository.

## The goal

Build a **game assistant**: desktop software that keeps you company while you play.

It watches the window of the game you are currently playing (through screen
capture or screen recording), uses what it sees as part of its information,
and then talks back to you. What it says can be:

- **Suggestions** — practical advice about what is happening in the game.
- **Companionship** — reactions that feel like a friend watching along,
  such as telling you that you did really well.
- **Normal conversation** — just chatting, with the game as shared context.

In technical terms: capture the game window, gather information from it, pass
that information to one or more AI models, and deliver the result as text or
voice.

That is the big picture and the ideal end state. How to get there is still open.

## What the interface should be like

The assistant needs a desktop interface, not only a terminal.

- **Light.** It runs next to a game while capturing the screen, so it must not
  take much memory or compete with the game.
- **Works well with agent frameworks.** Streaming answers and agent activity
  should be easy to show.
- **Feels like the Claude Code extension in VS Code.** A small chat panel with
  tasteful animation and text effects: not complicated, not bare.
- **Smart Overlay (zero-injection, anti-cheat safe):** decoupled Tauri v2
  transparent click-through overlay window (`WS_EX_LAYERED | WS_EX_TRANSPARENT |
  WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`) aligned to Borderless Windowed / Windowed
  game bounds via `DWMWA_EXTENDED_FRAME_BOUNDS`. Never inject DLLs, hook DirectX,
  or read game memory. Features a Discord-style persistent semi-transparent
  presence badge while watching, lighting up on PTT (`recording`) and switching
  immediately to `thinking` + live tool status on release; answer cards linger
  for 15 seconds auto-fade (temporary placeholder UX to refine later) and
  dismiss instantly on Cancel hotkey (`overlay_dismiss` SSE). Smart visual
  components (Phase B+) are shared between the Overlay and the main window's
  `ChatFeed`.

## The nature of this project

This is a side project. Much of the functionality is experimental, and learning
along the way is part of the point.

- Because it is a side project, the user is deliberately handing over more
  control than usual so the tech stack can be ambitious. Languages and tools
  the user has never used are welcome when they are the right fit. Do not
  steer away from an option only because it is harder to learn.
- Use existing libraries, frameworks and tools wherever they exist. Do not
  reinvent the wheel.
- Within the chosen stack, prefer the simplest approach that works.
- It is fine to try something, find out it does not work, and throw it away.
- Take small steps so each one is easy to understand and easy to undo.

## How we work together

- The agent writes most of the code in this project.
- After every small piece of work, the agent explains **where** the change was
  made (which files and which parts), **how** it works, and **why** it works.
  That includes how the language or framework itself behaves and why it is
  designed that way, because the user is learning the stack as the project
  grows. Do not leave changes unexplained.
- **Prefer inline visual diagrams over ASCII/text art:** whenever explaining
  architecture, module relationships, data flows, state machines, or
  concurrency, do not draw plain-text / ASCII box diagrams. Use an inline
  visualization widget (via the `generative_ui` skill's HTML/SVG artifact
  embedded inline with `<agent-embed>`, or a standalone artifact when the
  diagram is too large to fit compactly inline). Fall back to Mermaid only if
  the host environment does not support inline HTML widgets.

### Naming style

- **Use clear, full-word identifiers** instead of terse abbreviations:
  - Prefer `shared_memory`, `command_pipe`, `pipe_connection`, `frame_buffer`,
    `video_buffer`, `worker_process`, `process_context`, `sequence_before`,
    `sequence_after`, `payload_bytes`, `slot_index`, `source_bytes`,
    `destination_bytes`, `error`, `capture_session`.
  - Avoid `shm`, `conn`, `buf`, `proc`, `ctx`, `cmd`, `msg`, `src`, `dst`,
    `idx`, `exc`, `cap`, `st`, `cb_err`, `evt`, and stdlib aliases like
    `import multiprocessing as mp` (use `import multiprocessing`).
- **Use full unit suffixes for time and durations:** prefer `_seconds` and
  `_milliseconds` (`duration_seconds`, `timeout_seconds`, `uptime_seconds`,
  `interval_milliseconds`) over `_s` / `_ms` in code APIs, fields, and
  variables.
- **Avoid shadowing class or module names** by using descriptive role nouns
  (e.g., `shared_memory: SharedMemory`, `pipe_connection: Connection`,
  `frame_buffer: SharedFrameBuffer`) rather than truncating words.
- **Keep universally standard domain acronyms:** `fps`, `jpeg`, `mp4`, `png`,
  `bgr`, `bgra`, `pid`, `hwnd`, `wgc`, `rpc`, `api`, `tts`, `ocr`, `cli`,
  `url`, `id`, and idiomatic third-party aliases `import numpy as np` / `cv2`.

## Language

The user writes in either Chinese or English. Think and work in whichever
language gives the best result, but always write the final reply in Chinese,
whichever language the user wrote in.

The reply does not have to be pure Chinese. Keep technical terms, names and
short explanations in English where English is clearer, as long as the reply
is mostly Chinese.

## Git

Commit messages carry no Claude or AI attribution: no `Co-Authored-By` line
and no "Generated with" line. Commits should read exactly like the user's own.

The `tasks/` folder holds task files written for agents, with finished ones
archived in `tasks/done/`. It is git-ignored because it may contain sensitive
notes. Never commit it or copy its contents into committed files.

## Secrets

Secrets such as API keys live in `.env` at the repository root, which git
ignores. `.env.example` is the committed template: it lists the variable names
with empty values. When code first needs a new secret, add its name to
`.env.example`. Never commit `.env`, print its contents, or copy its values
anywhere.

## Tech stack

Decided on 2026-11-28. Three layers, built in this order:

1. **Python backend (FastAPI)** — the brain: screen capture, agent logic,
   model calls and voice. Python was chosen because the agent frameworks the
   user wants to try (LangChain / LangGraph, Google ADK, OpenAI Agents SDK)
   are all first-class in Python. Keep the agent framework swappable.
   It lives in `backend/`, is managed with uv, and pins Python 3.12 in
   `backend/.python-version`. 3.12 was the only version supported by the
   latest release of every library under consideration on 2026-11-28.
2. **React + TypeScript frontend** — the chat interface. Chosen for its
   ready-made libraries for streaming chat, animation and component effects.
   It runs in the browser during development.
3. **Tauri shell** — added last, and only when a standalone desktop window is
   needed.

The frontend will live in `frontend/`, and the Tauri shell in
`frontend/src-tauri/`.

Capture, voice and text-to-speech use whichever Python libraries or model
providers fit best. The text-to-speech provider may differ from the provider
of the main model, to get a more fitting voice.

Decided on 2026-12-23 for Task 012 (Outer Interactive Agent, Match Bootstrap &
On-Demand Local RapidOCR — Steps 12a–12d complete):

- **Outer agent layer standardized on LangChain v1 (`backend/app/agent/`, Step 12b):**
  narrow stateless `AgentBackend` / `AgentRuntimePort` protocols backed by
  **`LangChainAgentBackend`** (`langchain` 1.x `create_agent` driving Gemini
  `ChatGoogleGenerativeAI`, OpenRouter `ChatOpenAI`, and OpenAI
  `ChatOpenAI(store=False)` behind one `BaseChatModel` abstraction, zero
  `checkpointer`, zero LangSmith tracing upload), equipped with 8 idiomatic
  `@tool` + Pydantic v2 `args_schema` tools (zero-extra-key live web search
  via Gemini `google_search` grounding, automated `games/<slug>/wiki.md`
  creation, post-match review, live media inspection, Match Bootstrap, HUD OCR
  calibration, and privacy-safe `WatchSession` control without OS window
  enumeration). No secondary ADK or native loop backend is built since
  LangChain already unifies provider APIs cleanly.
- **Match Bootstrap & On-Demand Local `RapidOCR` (`Step 12a`, implemented):**
  lock durable match anchors (e.g. 5v5 allied/enemy rosters & player identity)
  once at match start via strong-tier structured JSON into `StateSource.BOOTSTRAP`
  (priority `4`, protected from lower sources), and run local CPU
  `rapidocr-onnxruntime` (`HudOcrRuntime` per-box pixel-delta skipping +
  `use_det=False` + regex anti-dirty-read) from `games/<slug>/hud_regions.json`
  calibrated by `calibrate_hud_regions()`. Leave `decision_questions.json`
  dynamic decision-prompt rewriting out of scope so L1 4-route calibration
  remains stable.
- **Always-on narrow chat UI (`Steps 12c–12d`, implemented):** keep
  `QuestionComposer` always enabled when connected (`IDLE` shows an
  auto-collapsing Radix `ConnectWindowCard`; in-game keeps direct low-latency
  `fast`/`medium`/`strong` alongside tool-equipped `agent` mode), streaming
  live `tool_activity` pills over the same persistent `GET /api/events` SSE
  stream (`13` event types total).

Decided on 2026-12-23 for the Tauri v2 standalone desktop shell (Task 013,
prioritized ahead of Task 012; global hotkeys intentionally deferred):

- **Standalone desktop shell (`frontend/src-tauri/`):** `Tauri v2` (`Rust` Core
  + OS `Microsoft Edge WebView2` Runtime, no bundled Chromium), configured as a
  standard native dark desktop window (`420×780`, min `360×520`,
  `decorations: true`, `theme: "Dark"`, `transparent: false` strictly obeying
  the No-Overlay rule). Capabilities (`capabilities/default.json`) follow
  least-privilege ACL granting only `core:default`,
  `core:window:allow-set-always-on-top`, and
  `core:window:allow-is-always-on-top` (no `tauri-plugin-global-shortcut`).
- **Smart local Python backend supervisor (`src/backend.rs`):** on startup,
  probes `http://127.0.0.1:8000/api/health` in a background thread so the
  window opens immediately, verifying JSON `status == "ok"` and
  `session_status`:
  - **Reuse mode (`managed_by_tauri = false`):** reuses an already-running
    local backend (e.g. developer `uvicorn --reload`) without spawning a second
    server or stopping/killing it on window close.
  - **Managed spawn mode (`managed_by_tauri = true`):** locates workspace
    `backend/` (`GAME_ASSISTANCE_BACKEND_DIR` -> `current_exe()` ancestors ->
    `current_dir()` -> `CARGO_MANIFEST_DIR`) and spawns `uv --directory
    <backend> run uvicorn app.main:app --host 127.0.0.1 --port 8000` with
    Windows `CREATE_NO_WINDOW` (`0x08000000`, zero flashing console) bound to a
    Win32 **Job Object** (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, no breakaway).
  - **Zero-orphan exit:** on window close / exit, sends a short-timeout
    graceful `POST http://127.0.0.1:8000/api/session/stop` (flushing
    `SessionRecorder` JSON and closing WASAPI audio), closes the Job handle so
    the Windows kernel terminates `uv.exe -> python.exe -> ProcessCapture`, and
    keeps a silent `taskkill /T /F` fallback.
- **Windows WebView2 origin, CORS & desktop UI integration:** `backend/app/main.py`
  extends `LOCAL_CORS_ORIGIN_REGEX` to allow `https?://tauri\.localhost`;
  `frontend/src/lib/apiClient.ts` automatically resolves Tauri runtimes
  (`tauri.localhost`, `tauri:`, or `window.__TAURI_INTERNALS__`) to
  `http://127.0.0.1:8000` while keeping browser Vite proxy (`""`) unchanged;
  `frontend/src/lib/tauriDesktop.ts` isolates `@tauri-apps/api` so plain
  browser mode and Vitest remain unaffected while the desktop shell renders an
  Always-on-Top (`Pin`) toggle in `SessionHeader` and `get_backend_status`
  startup/error feedback banners in `App.tsx`.

Decided on 2026-12-22 for the frontend UI stack, web platform guidance
boundaries, and browser support policy (Task 011):

- **Frontend UI stack:** `Vite` + `React 19` + `TypeScript` (managed with `npm`
  in `frontend/`), `Tailwind CSS v4` (`@tailwindcss/vite`), `shadcn/ui`
  (Radix UI primitives such as `@radix-ui/react-collapsible` + `lucide-react`
  icons, with thin purpose-built chat components over our native JSON SSE
  stream rather than `@ai-sdk/react` / `AI Elements` wrappers), `Streamdown`
  (`streamdown/core` + `streamdown/styles.css`) for flicker-free streaming
  Markdown, and `Motion` (`motion/react` using `LazyMotion` with
  `domAnimation` + `AnimatePresence`) for mount/unmount and micro-animations.
- **Library vs. `modern-web-guidance` boundaries (do not reinvent the wheel):**
  - Stateful interactive primitives (collapsibles, overlays, menus, focus
    management) and React component mount/unmount or layout animations belong to
    `shadcn/ui` (Radix) and `Motion` (`LazyMotion` + `AnimatePresence`);
    streaming Markdown belongs to `Streamdown`. Never replace mature React
    libraries with experimental raw DOM APIs or hand-rolled DOM lifecycle /
    unmount-delay glue code merely to reduce dependencies.
  - Use `modern-web-guidance` strictly for React-lifecycle-orthogonal CSS
    layout and theming properties (`field-sizing: content`, `color-scheme`,
    `@container`, `scrollbar-color`), form & IME ergonomics (`<form>` +
    `requestSubmit()`, IME-safe `Enter` handling, `:user-invalid`, disabling
    spellcheck/autocorrect on identifier fields, flat Radio Pills for 2–5
    mutually exclusive options), and accessibility (`role="toolbar"`,
    `aria-pressed`, keeping `aria-live` off high-frequency status text).
- **Browser Support Policy:** target modern desktop browsers on Windows 10/11
  and Tauri v2 (`Edge WebView2`, evergreen Chromium). Rely on native graceful
  degradation when adopting progressive-enhancement CSS features, without
  bundling heavy legacy-browser JavaScript polyfills.

Decided on 2026-12-22 for the frontend-to-backend protocol and FastAPI layer
(Task 010):

- **Native JSON SSE (`text/event-stream`):** external UI clients subscribe to a
  single persistent `GET /api/events` endpoint (no Vercel AI SDK wire adapter or
  AG-UI wrapper; React UI in Task 011 can still freely use `shadcn/ui`,
  `AI Elements`, `Streamdown`, and `Motion`). Outbound events share one envelope
  (`event_id`, `event_type`, `timestamp_epoch`, `timestamp_iso`, `payload`)
  framed as single-line UTF-8 JSON with `allow_nan=False` and 15 s
  `: keepalive\n\n` comments.
- **Backend-owned local TTS by default:** FastAPI sessions reuse Task 008's
  `SpeechConsumer` + Windows WASAPI Shared local playback by default, degrading
  cleanly to text-only if `OPENROUTER_API_KEY` or audio hardware is absent, and
  exposing remote `POST /api/session/mute` (broadcasting `tts_status` SSE to
  all connected clients) and unified `POST /api/session/cancel`.
- **Privacy & local-only surface:** no open-window enumeration endpoint (callers
  supply `window_name` or `window_hwnd` explicitly); CORS restricted via regex
  to `http://localhost:*`, `http://127.0.0.1:*`, `tauri://localhost`, and
  `http(s)://tauri.localhost`; API keys are scrubbed from error responses before
  returning HTTP 400/502.

Decided on 2026-11-28 for the first version:

- Capture uses `windows-capture` (Python package), a wrapper around the
  Windows Graphics Capture API. Confirmed on 2026-11-28 by capturing The
  Bazaar in maximized windowed mode, the only display mode tested.
- The first model provider is OpenAI, called directly through the official
  `openai` Python SDK and its Responses API, with the key read from `.env`.
  This replaced Google (Gemini) on 2026-11-30, because the user had OpenAI
  API credit that was about to expire. On 2026-12-02 that credit expired,
  and Gemini became the engine in use: the official `google-genai` SDK
  calling the Gemini Developer API (`generate_content`) with a Google AI
  Studio API key from `.env`. The OpenAI engine stays in the code. No agent
  framework yet: the OpenAI Agents SDK, ADK and the others come later as
  alternative engines.
- The first working version is timed proactive commentary: the assistant
  looks at the game on a timer and comments on its own. Answering the user's
  questions comes after that.

Decided on 2026-12-02 and updated on 2026-12-18 / 2026-12-22 for the 4-tier
pipeline:

- **Decision / routing model:** `gemini-decision-2` (upgraded from
  `gemini-decision-1` on 2026-12-18: same $0.10/1M input & 0 output tokens,
  ~8% fewer input tokens, faster average latency ~537 ms, sharper calibration
  on A/B state switches and desktop-overlay suppression) via the Gemini
  Decisions API (`v1beta`, `client.decisions.create`), returning calibrated
  4-way `ChoiceAnswer.probabilities` consumed by cumulative L1 gating.
- **4-tier generation models (`Tier = Literal["utility", "fast", "medium", "strong"]`):**
  - `utility` (match notes): `gemini-4-helium` (`minimal` thinking,
    `max_output_tokens=4096` raised from `1024` on 2026-12-23 after live 89-min
    Dota 2 telemetry showed hidden thinking + output hitting 1024 on dense
    teamfights, plus cooldown backoff on failure) — deliberately decoupled from
    `fast` (`--fast-model`) so fast/open-source companion overrides never poison
    `current_state.md`.
  - `fast` (`fast_companion`): pure emotional-value companion persona (0%
    instructions, 100% hype/comfort/teammate banter, 14–32 chars); defaults to
    `gemini-3.6-flash` (`minimal`, `max_output_tokens=120`) and supports
    swapping to OpenRouter VLMs (e.g. `qwen/qwen3-vl-235b-a22b-instruct`,
    `deepseek/deepseek-v4.1-flash`) via `--engine openrouter` or hybrid
    `--fast-model <vendor/model>` without editing `.env`.
  - `medium` (`tactical_advice`): `gemini-4-helium` (`low` thinking,
    `media_resolution="high"`, single-frame to avoid dual-frame thinking spikes)
    for 1–2 min practical in-game tips (25–55 chars).
  - `strong` (`strong_advice`): `gemini-4-neon` (`low` thinking,
    `media_resolution="high"`, single-frame) for 3–5 min macro coaching
    (40–80 chars).
- **Encoding:** `backend/app/encode.py` keeps default `max_side = 1280` and
  `quality = 80` (verified on 2026-12-02: `1920` gives the same Gemini image
  token count with higher upload latency and no clear accuracy gain).
- **Future extensibility:** keep the pipeline modular so Match Bootstrap
  (strong-model start-of-match roster/state lock) and local `RapidOCR`
  (`use_det=False`, validated 10/10 at 5.26 ms/box in `experiments/bench_hud_ocr.py`,
  kept out of `pyproject.toml` for Task 009) can plug cleanly into
  `MatchState.structured_fields` (`StateSource.OCR`) in Task 012.

Decided on 2026-12-18 for TTS and prioritized as **Task 008** on 2026-12-21
(ahead of gating/UI so live voice companionship works in the terminal first and
informs subsequent silence/cost tuning):

- **Separate TTS layer:** keep speech synthesis in its own swappable module
  (separate from LLM `engines/` and `session/`) so brain and voice providers
  can be mixed independently and audio playback/cancellation stays decoupled
  from LLM streaming.
- **Consumer & concurrency model (agreed 2026-12-21):** subscribe to
  `WatchSession.events()` as an independent parallel consumer alongside
  `cli.py` / future FastAPI. Split into two collaborating `asyncio` tasks on
  the main event loop (Task A: non-blocking event listener & sentence chunker
  watching `ReplyCancelledEvent`; Task B: sequential OpenRouter streaming
  synthesis) feeding a native low-level audio callback thread (Windows WASAPI)
  so cancellation clears the queue, cancels in-flight HTTP, and mutes playback
  within ~20 ms without blocking the main loop.
- **Initial provider, model, format, and playback (implemented in Task 008,
  2026-12-21):** OpenRouter's unified speech endpoint
  (`POST https://openrouter.ai/api/v1/audio/speech`, using `OPENROUTER_API_KEY`
  from `.env`) with **`bytedance-seed/seed-tts-3-0`**, default voice
  `multi_female_kailangjiejie_v3_uranus_bigtts`, and raw streaming **`pcm`**
  (`24000 Hz`, `1 ch`, `int16` little-endian, dynamically parsed from
  `Content-Type`, zero decode latency, ~0.56 s warm TTFA, RTF ~0.29×). Uses
  `httpx2.AsyncClient` keep-alive streaming (`chunk_size=None` for zero
  client-side buffering) and `sounddevice` `RawOutputStream` in **Windows
  WASAPI Shared Mode** (`exclusive=False, auto_convert=True`, `blocksize=480`
  / 20 ms) with a 5 ms linear fade-out ramp on interrupt so game audio is never
  muted or popped. Backups on the same OpenRouter endpoint:
  `microsoft/mai-voice-2.1-flash` (~345 ms TTFA) and
  `minimax/speech-2.8-turbo` (~334 ms TTFA).

The planned module layout and the step-by-step task list are in
`tasks/roadmap.md`, a local file that git ignores. Read it before working on
the backend.

## Current status

The standalone Tauri v2 desktop companion window (auto-spawning or reusing the
local Python backend automatically) runs via:

    .\frontend\src-tauri\target\release\game-assistance-desktop.exe
    npm --prefix frontend run tauri dev
    npm --prefix frontend run tauri build -- --no-bundle
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/package-portable.ps1 -Version v0.3.0

Or run the React + TypeScript interface and FastAPI backend separately in a
browser during development:

    uv --directory backend run uvicorn app.main:app --reload
    npm --prefix frontend run dev

Verification commands:

    cargo test --manifest-path frontend/src-tauri/Cargo.toml
    npm --prefix frontend test
    npm --prefix frontend run build
    uv --directory backend run python -m unittest discover -s tests

`frontend/src-tauri/` (Tasks 013, 015, 016, 017 & 019, `Tauri v2` + `Rust 2021` + `windows-sys 0.61` + `tauri-plugin-global-shortcut 2.4` + `jpeg-encoder 0.6` + `base64 0.22`):

- `Cargo.toml`, `build.rs`, `tauri.conf.json`, `capabilities/default.json`:
  minimal desktop crate with Rust-managed `tauri-plugin-global-shortcut`
  (`global-hotkey 0.8`, Win32 `RegisterHotKey`, anti-cheat safe, no extra
  WebView shortcut permissions), native dark `1080×720` window (`center: true`,
  `min 380×520`, `decorations: true`, `transparent: false`), and least-privilege
  ACL granting `core:default`, `core:window:allow-{set,is}-always-on-top`, plus
  `core:window:allow-{set-size,inner-size,scale-factor}` for the one-click
  Standard (`1080×720`) ↔ Companion Narrow (`420×780`) layout toggle.
- `src/backend.rs`, `src/shortcuts.rs`, `src/windows.rs`, `src/lib.rs`, `src/main.rs`:
  `#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]` release
  entry point, background `BackendSupervisor` (`std::net::TcpStream` JSON
  `/api/health` probe for Reuse vs Managed spawn vs foreign-port dynamic
  localhost relocation via `TcpListener::bind("127.0.0.1:0")`, portable
  `runtime/python/python.exe` launcher injecting `PYTHONPATH`, `PYTHONUTF8=1`,
  `PYTHONNOUSERSITE=1`, and `GAME_ASSISTANCE_DATA_DIR=%LOCALAPPDATA%\GameAssistance`
  ahead of dev `uv` fallback, `CREATE_NO_WINDOW`, Win32 `WindowsJobObject` with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, idempotent `shutdown()` sending
  `POST /api/session/stop` before kernel Job reap and `taskkill /T /F`
  fallback), `GlobalShortcutController` (binding validation/dedup, Hold/Toggle
  PTT + Cancel/Mute/TogglePause with OS auto-repeat filtering, key-capture
  suspension, and dedicated worker thread dispatching direct localhost HTTP
  POSTs resolved dynamically via `BackendSupervisor::current_address()` immune
  to WebView2 background throttling), local-only click-triggered Win32 window
  enumerator & RAII GDI thumbnailer (`windows.rs`: `EnumWindows` Z-order +
  `DWMWA_CLOAKED` + `PROCESS_QUERY_LIMITED_INFORMATION` + `GetWindowPlacement`
  + `PrintWindow(PW_RENDERFULLCONTENT)` → `StretchBlt(HALFTONE)` → in-memory
  JPEG data URL with blank-frame detection, never written to disk or exposed to
  Python/LLMs), Tauri commands (`get_backend_status`, `list_capturable_windows`,
  `capture_window_thumbnail`, `sync_global_shortcuts`,
  `get_global_shortcut_statuses`, `set_global_shortcuts_suspended`), and **16**
  Rust unit tests (`cargo test`).

`frontend/` (Tasks 011, 012, 013, 015, 016, 017, 018 & 019, `Vite 8` + `React 19` + `TypeScript` +
`Tailwind CSS v4` + `@radix-ui/react-collapsible` + `@radix-ui/react-dialog` +
`Streamdown` + `Motion` `LazyMotion` + `@tauri-apps/api`):

- `vite.config.ts`, `index.html`, `src/index.css`: dev proxy `/api -> http://127.0.0.1:8000`
  (`strictPort: true`, `clearScreen: false`, `watch.ignored: ["**/src-tauri/**"]`),
  default `<html lang="en" class="dark">`, dark-first `<meta name="color-scheme">`
  + OKLCH tokens, `overflow: clip` viewport shell, Tailwind v4 +
  `streamdown/styles.css` + `@source "../node_modules/streamdown/dist/*.js"`,
  native `field-sizing: content`, `.range-slider` native accessible sliders,
  `:user-invalid`, `@container`, and accessible `scrollbar-color`.
- `src/i18n/` (`en.ts`, `zhCN.ts`, `types.ts`, `I18nProvider.tsx`, `index.ts`):
  lightweight compile-time type-safe bilingual i18n (`"en"` default, `"zh-CN"`
  Simplified Chinese) with `Record<TranslationKey, string>` key parity,
  zero-flash `localStorage` hydration, bidirectional sync with backend
  `app_language`, and automatic `document.documentElement.lang` &
  `document.title` updates.
- `src/types/events.ts`, `src/lib/apiClient.ts`, `src/lib/tauriDesktop.ts`,
  `src/lib/sessionReducer.ts`, `src/hooks/useWatchSession.ts`,
  `src/hooks/useAppSettings.ts`, `src/hooks/useMediaQuery.ts`: 1:1 TypeScript
  wire contracts for all **15** named SSE events (`ALL_SSE_EVENT_TYPES`,
  including `"tool_activity"`, `"settings_updated"`, and `"voice_status"`),
  full Settings (including `app_language`) / Audio Output+Input Devices / TTS
  Preview / Voice PTT & Test / Key Test contracts, typed `fetch` client
  (`GET`/`POST`/`PATCH`, Tauri auto-targeting `http://127.0.0.1:8000`),
  runtime-guarded Tauri desktop bridge (Pin + Standard/Compact `LogicalSize`
  resizing + `get_backend_status` + local visual window enumeration & thumbnail
  capture + global shortcut sync/suspend), deterministic reducer with
  structured translatable `activityPulseDescriptor`, throttled live volume &
  settings hook, and persistent `EventSource` hook (`1s -> 10s`).
- `src/components/` & `src/App.tsx`: full-size responsive dark desktop shell
  (`>= 840px` left workbench sidebar housing Connect card with desktop Discord-style
  `WindowPickerDialog` thumbnail grid & exact `window_hwnd` handoff or active
  session controls + inline live TTS volume slider + permanent
  `[Roster]`/`[OCR]` Match State Inspector, right `max-w-3xl` `ChatFeed` +
  `QuestionComposer` with Hold/Toggle Microphone PTT button, live
  recording/transcribing status bar, and voice-origin `Mic` message badges;
  `< 840px` collapsing cleanly back into the compact single-column companion
  layout), `SessionHeader` with one-click **`中文 / EN`** language switcher,
  Settings toggle and desktop-only Standard ↔ Companion Narrow toggle,
  missing-key onboarding banner, automatic Tauri global shortcut sync, and
  single-scroller main-pane full-page 5-section `components/settings/`
  (`SettingsView`, `ApiKeysSection`, `VoiceAudioSection`,
  `ShortcutsVoiceSection`, `ModelsSection`, `GeneralSection`; **33** Vitest
  tests, including dynamic relocated backend `base_url` SSE/REST handoff).

The FastAPI backend exposes REST session lifecycle controls, unified always-on
chat (`POST /api/chat` & `POST /api/chat/clear`), Push-to-Talk voice capture &
STT (`POST /api/voice/ptt/{start,stop,toggle,cancel}` & `POST /api/voice/test`),
persistent DPAPI-protected App Settings / WASAPI Output+Input Audio Devices /
Voice Preview / Key Test endpoints, legacy screenshot-grounded Q&A
(`POST /api/session/ask`), and a persistent native JSON SSE event stream
(Tasks 010, 011, 012, 015 & 016):

- `backend/app/voice/` (PEP 562 lazy-loaded package, zero third-party imports
  on bare `import app.voice`, zero new Python dependencies):
  - `base.py`: pure-stdlib `AudioInputDevice`, `RecordedAudio`,
    `TranscriptionRequest`, `TranscriptionResult`, `VoiceError`,
    `AudioRecorder` / `SpeechToTextProvider` protocols, and
    `extract_custom_vocabulary_from_match_state()` harvesting live locked
    heroes/items/game terms for ASR biasing.
  - `cues.py`: pure-stdlib `math.sin` in-memory ~38–65 ms audio cues
    (`ptt_start`, `ptt_stop`, `ptt_error`, `hotkey_ack`) played asynchronously
    via WASAPI Shared honoring user volume & output device.
  - `recorder.py`: dual-lock deadlock-free `SoundDeviceRecorder` (Windows
    WASAPI Shared `16 kHz` mono with automatic native-rate/stereo fallback +
    `numpy` resampling into in-memory WAV, zero disk temp files, max-duration
    timer), `compute_pcm_levels()`, and `list_audio_input_devices()`.
  - `transcriber.py`: `GeminiSpeechToTextProvider` (default
    `gemini-3.5-transcribe` via `v1beta` `interactions.create` + inline
    `audio/wav` + `mode="smart"` + dynamic `custom_vocabulary`, plus
    `gemini-3.6-flash` `generate_content` support),
    `OpenRouterSpeechToTextProvider` (`openai/gpt-4o-mini-transcribe`),
    `OpenAISpeechToTextProvider` (`gpt-4o-mini-transcribe`), secret redaction,
    and `auto` precedence factory (`gemini -> openrouter -> openai`).
- `backend/app/settings_store.py` (zero FastAPI imports): sparse user settings
  store (`%LOCALAPPDATA%\GameAssistance\settings.json`, overridable via
  `GAME_ASSISTANCE_SETTINGS_PATH`) merging `settings.json > .env/env > defaults`,
  zero-dependency Windows DPAPI encryption (`ctypes` `CryptProtectData` /
  `CryptUnprotectData` + `LocalFree`) for API keys (`dpapi:<base64>`),
  atomic writes, tri-state key update/clear, 10 nullable/resettable global
  shortcut & voice input settings, curated presets, and secret-free
  `build_public_view()`.
- `backend/app/events.py` (zero FastAPI imports): `OutboundSSEEvent` frozen
  envelope, **15** named SSE event types (`KNOWN_SSE_EVENT_TYPES`, adding
  `"tool_activity"`, `"settings_updated"`, and `"voice_status"`), 1:1
  serializers for all 10 `WatchSession` events (with `input_source` on
  `user_message`), uniform `build_controller_snapshot_payload` (including
  `"voice"`), `build_tts_status_payload`, `build_voice_status_payload`, and
  RFC/WHATWG-compliant `format_sse_event` / `format_sse_keepalive`.
- `backend/app/api/` package (PEP 562 lazy route exports so importing `schemas`
  / `controller` never loads FastAPI):
  - `schemas.py` (zero FastAPI imports): Pydantic v2 `SessionStartRequest`,
    `MuteRequest`, `HotkeyActionRequest`, `SessionAskRequest`, `ChatRequest`,
    `SettingsUpdateRequest` (using `model_fields_set` + `reset_fields`),
    `TTSPreviewRequest`, `TestApiKeyRequest`, `VoicePttStartRequest`, and
    `VoiceTestRequest`.
  - `controller.py` (zero FastAPI imports): server-lifetime unified
    `SessionController` coordinator backed by `UserSettingsStore` (Push-to-Talk
    mic recording with immediate TTS interrupt, `<0.25s` tap & RMS silence
    guardrails, warm cached STT provider with live `MatchState` vocabulary,
    cancellable async STT -> `chat()` dispatch, diagnostic 3s mic test, atomic
    `toggle_pause`, live TTS volume/voice/speed/device hot-reload, WASAPI
    output & input device enumeration, isolated voice preview, zero-token API
    key probe, dual locks, controller-lifetime `chat_history` &
    `conversation_turns`, dual-track `chat()`, and `SessionRecorder`).
  - `routes.py` (only FastAPI submodule in `app/api/`): thin
    `router = APIRouter(prefix="/api")` serving **23** endpoints:
    `GET /api/health`, `GET /api/session`, `GET /api/events`,
    `POST /api/chat`, `POST /api/chat/clear`,
    `POST /api/session/{start,stop,pause,resume,toggle-pause,cancel,ask,mute}`,
    `GET /api/settings`, `PATCH /api/settings`, `POST /api/settings/test-key`,
    `GET /api/audio/devices`, `POST /api/tts/preview`,
    `POST /api/voice/ptt/{start,stop,toggle,cancel}`, and `POST /api/voice/test`.
- `backend/app/main.py`: `create_app(controller=None)` with FastAPI `lifespan`
  teardown (`await controller.shutdown()`), localhost-only `CORSMiddleware`, and
  default `app = create_app()`.
- `backend/experiments/check_api_stream.py`: minimal `httpx2.AsyncClient` SSE
  and REST control CLI for inspecting live streams:

    uv --directory backend run python -m experiments.check_api_stream
    uv --directory backend run python -m experiments.check_api_stream --start "<part of the window title>" --dry-run
    uv --directory backend run python -m experiments.check_api_stream --action pause

`backend/app/capture/` is the continuous dual-buffer window capture package
(upgraded from single-frame `capture.py` in Task 006):

- `base.py`: `CaptureSource` protocol, `CaptureConfig`, `CapturedFrame`,
  `EncodedFrame`, `ClipResult`, and `CaptureError`.
- `buffers.py`: `SharedFrameBuffer` (lock-free 3-slot Seqlock ring buffer in
  OS `SharedMemory`, ~0.3–0.6 ms reads) and `VideoRingBuffer` (worker-private
  thread-safe compressed JPEG ring buffer with PyAV in-memory H.264 MP4 export
  preserving millisecond variable-frame-rate PTS).
- `worker.py` & `process.py`: independent `multiprocessing` (`spawn`) worker
  process with `ProcessCapture` async controller, serialized `Pipe` RPC, and
  dedicated cross-process `window_closed` event.
- `__main__.py`: supports both one-shot PNG capture and continuous `--watch`
  diagnostics with optional `--save` and `--save-mp4`:

    uv --directory backend run python -m app.capture "<part of the window title>"
    uv --directory backend run python -m app.capture --watch "<part of the window title>" --duration 10 --save --save-mp4

`backend/app/encode.py` shrinks a frame and returns it as JPEG bytes in
memory. Its defaults (longer side 1280 px, quality 80) were confirmed on
2026-12-02 for Gemini vision calls. To compare several sizes on the newest
capture, run:

    uv --directory backend run python -m app.encode

`backend/app/config.py` reads settings and secrets from `.env` at the
repository root. `GEMINI_API_KEY`, `OPENAI_API_KEY`, and `OPENROUTER_API_KEY`
are all optional, so each provider runs without the others' keys (the module
that needs a key checks for it when instantiated). Defaults match the
2026-12-23 updates: `ENGINE=gemini` (also supports `openrouter` and
`openai`), `GEMINI_MODEL=gemini-3.6-flash` (`fast` tier),
`GEMINI_UTILITY_MODEL=gemini-4-helium` (`utility` notes tier),
`GEMINI_MEDIUM_MODEL=gemini-4-helium` (`medium` tactical tier),
`GEMINI_STRONG_MODEL=gemini-4-neon` (`strong` macro coach tier),
`GEMINI_DECISION_MODEL=gemini-decision-2`, `high` media resolution, OpenRouter
VLM defaults (`qwen/qwen3-vl-30b-a3b-instruct` / `qwen/qwen3-vl-235b-a22b-instruct`,
`OPENROUTER_REASONING_ENABLED=false`, caching models that reject `reasoning` so
400 fallback never repeats), and TTS defaults
(`bytedance-seed/seed-tts-3-0`, `multi_female_kailangjiejie_v3_uranus_bigtts`,
`pcm`, speed `1.12`, no instructions).

`backend/app/engines/base.py` defines the provider-agnostic async `Engine`
protocol (`stream(request) -> AsyncIterator[EngineEvent]` and `aclose()`),
optional `StructuredJsonCapable` (`generate_json(request, *,
response_json_schema=None)`), shared types (`EngineRequest` with optional
`max_output_tokens`, `Turn`, `ReplyResult`, `TextDelta`, `ReplyDone`,
`EngineError`, and 4-tier `Tier = Literal["utility", "fast", "medium",
"strong"]`), and `collect_stream`.
All engines are stateless: history is text-only and passed in on every call.
`backend/app/engines/__init__.py` exposes `create_engine(settings)`,
`describe_configured_models(settings)`, and `CompositeRoutingEngine` (enabling
pure OpenRouter, OpenRouter + `Decision 2` routing when `GEMINI_API_KEY` is
present, or per-tier `vendor/model` hybrid overrides from CLI/env, delegating
both `stream()` and `generate_json()`).

`backend/app/engines/gemini.py` implements `GeminiEngine` (async streaming via
`client.aio.models.generate_content_stream`, structured JSON output via
`generate_json()` with `response_mime_type="application/json"` +
`response_json_schema`, omitting per-part `media_resolution` automatically for
`gemma-*` models, plus `decide(...)` via the `v1beta` Decisions API on the same
client).
`backend/app/engines/openrouter.py` implements `OpenRouterEngine` on persistent
`httpx2.AsyncClient` SSE Chat Completions with multimodal base64 media,
0-thinking `reasoning` flag + automatic 400 fallback retry, and secret-redacted
errors.
`backend/app/engines/openai_responses.py` implements `OpenAIResponsesEngine`
on `AsyncOpenAI` (Responses API, `store=False`). Manual smoke-test commands
live in `backend/experiments/check_engine.py`:

    uv --directory backend run python -m experiments.check_engine
    uv --directory backend run python -m experiments.check_engine --list-models
    uv --directory backend run python -m experiments.check_engine captures/<file>.png
    uv --directory backend run python -m experiments.check_engine captures/<file>.png --tier strong
    uv --directory backend run python -m experiments.check_engine captures/<file>.png --engine openrouter
    uv --directory backend run python -m experiments.check_engine --engine openai

`backend/app/state.py` (pure Python stdlib, zero capture/AI SDK imports) owns
cross-game static profiles, pacing inference, and live layered match state:

- `PacingMode(StrEnum)` (`fast` / `balanced` / `strategy`),
  `infer_default_pacing`, `resolve_pacing_mode`, `HudRegionSpec`,
  `parse_hud_regions_json`, `save_hud_regions_json`, `GameProfile` +
  `load_game_profile` + `slugify_game_name`: normalizes game names into ASCII
  directory slugs under git-ignored `games/<slug>/` and loads optional
  `wiki.md`, `state_template.md` (with slim 3-bullet anti-volatile default),
  `profile.json` (`pacing` plus optional per-game L0/L1/bootstrap/OCR `tuning`
  overrides), and `hud_regions.json` (gracefully degrading on corrupt JSON).
- `StateSource(StrEnum)` (`VISION(1) < DECISION(2) < OCR(3) < BOOTSTRAP(4) <
  LOG(5)`), immutable `StateField`, and mutable `MatchState`: combines a
  cross-game dynamic `structured_fields` map (protected by source-priority and
  `min_confidence` gates, with automatic `previous_value` change tracking)
  with length-capped `notes_markdown` (`DEFAULT_MAX_NOTES_CHARS = 320`),
  anti-anchoring `render_context_markdown()`, JSON-ready `to_dict()`, and
  Windows-safe atomic persistence (`save_match_state` writing
  `current_state.md` and `current_state.json`).

`backend/app/ocr/` is the PEP 562 lazy-loaded local CPU HUD OCR package (Task
012 Step 12a; `import app.ocr` loads zero OpenCV/ONNX modules eagerly):

- `types.py` (pure Python stdlib): `OcrCallable`, `DetectedTextBox`,
  `HudOcrReading`, and `HudCalibrationResult`.
- `runtime.py`: `HudOcrRuntime` (`read_changed_regions` with `<0.1 ms`
  per-region grayscale pixel-delta skipping, `RapidOCR(use_det=False)` ~5 ms
  recognition, regex extraction & `str`/`int`/`float` coercion, and
  anti-dirty-read rejection when tooltips occlude HUD boxes).
- `calibrator.py`: `detect_full_frame_text_boxes` (`use_det=True` numbered red
  box overlay) and `calibrate_hud_regions` (strong-tier structured JSON box
  claiming with horizontal padding, live regex self-check, and atomic
  `games/<slug>/hud_regions.json` persistence).

`backend/app/agent/` is the PEP 562 lazy-loaded Outer Interactive Agent package
standardized on `LangChain v1` (Task 012 Step 12b; `import app.agent` loads zero
`langchain` or `google-genai` modules eagerly):

- `base.py` (pure Python + `app.engines.base`): `ToolActivityEvent`,
  `AgentEvent`, `AgentRunRequest`, `AgentRuntimePort`, and `AgentBackend`
  stateless protocols.
- `wiki.py`: `GroundedWebSearcher` (Gemini native `google_search` grounding,
  zero extra search API key) and `build_game_wiki_files()` generating
  `games/<slug>/wiki.md` and `state_template.md`.
- `tools.py`: 8 idiomatic LangChain `@tool` + Pydantic v2 `args_schema` tools
  bound to `AgentRuntimePort` (`web_search_game_info`,
  `build_or_update_game_wiki`, `read_game_knowledge`,
  `get_watch_status_and_state`, `inspect_live_game_media`,
  `bootstrap_match_roster_and_state`, `calibrate_game_hud_ocr`,
  `control_watch_session`) plus `summarize_latest_session_log`.
- `langchain_backend.py`: `LangChainAgentBackend` driving `langchain` 1.x
  `create_agent` across `ChatGoogleGenerativeAI` and `ChatOpenAI`
  (OpenRouter/OpenAI with `store=False`), stateless with zero `checkpointer`
  and zero LangSmith upload, streaming `ToolActivityEvent` + `TextDelta` +
  `ReplyDone`.
- `__init__.py`: lazy `create_agent_backend` and `build_agent_tools` exports.

`backend/app/session/` is the inner-layer Watch Loop runtime package (Tasks
007, 009 & 012 Step 12a):

- `types.py`: `SessionStatus`, 4-route `ModelRoute`, `VideoEscalationMode`
  (`off` / `dual_frame` / `mp4`), `PacingPreset` / `PACING_PRESETS`, immutable
  `SessionConfig` (`for_pacing()`, L0/L1 cutoffs, `video_escalation_fast_only`,
  `enable_match_bootstrap`, `enable_hud_ocr`), `DecisionOutcome` (with full
  `model_route_probabilities` and `cumulative_route_confidence`),
  `SessionSnapshot` (including `bootstrap_completed`), the 10 immutable
  `SessionEvent` dataclasses (`StateUpdatedEvent` now carrying optional
  `match_state` dict for live UI structured-field updates), `DecisionCapable`,
  and `StructuredJsonCapable`.
- `bootstrap.py`: cross-game strong-tier `run_match_bootstrap()` locking 1–6
  durable match anchors (e.g. 5v5 `player_identity`, `allied_roster`,
  `enemy_roster`) via structured JSON into `StateSource.BOOTSTRAP`.
- `gating.py`: L0 `FrameMotionGate` (64×36 blurred grayscale pixel-delta gate
  with 30s heartbeat refresh) + L1 `resolve_effective_route` (cumulative 4-way
  probability thresholds, plurality split rescue, per-tier cooldowns, and
  cascade downgrade `strong -> tactical -> fast -> silent`) +
  `should_update_match_notes`.
- `prompts.py`: cross-game 4-route `UNIVERSAL_DECISION_QUESTIONS`, pure
  emotional-value `COMPANION_SYSTEM_PROMPT` (14–32 chars, 0% instructions),
  `TACTICAL_ADVICE_SYSTEM_PROMPT` (25–55 chars, 1–2 min horizon),
  `ADVICE_SYSTEM_PROMPT` (40–80 chars, 3–5 min macro coach), anti-volatile
  `STATE_UPDATER_SYSTEM_PROMPT` with topbar/healthbar ally-vs-enemy grounding,
  and stateless request builders.
- `runner.py`: `WatchSession` single-track serial heartbeat controller
  (`start`, `stop`, `pause`, `resume`, `cancel_reply`, `ask`,
  `bootstrap_match`, `reload_profile`, `snapshot`, injectable `monotonic_clock`
  and `ocr_callable`, multi-subscriber `events()` fan-out, and `async with`).
  Runs capture/dedup → off-thread L0 motion gate + JPEG encode + optional
  `HudOcrRuntime` → `Decision 2` + L1 route resolution → single-frame
  (`medium`/`strong`) or `dual_frame`/`mp4` (`fast`) reply-first streaming →
  automatic one-shot `bootstrap_match()` on first high-confidence gameplay tick
  → rate-limited `utility` notes refresh with atomic disk writes.
- `recorder.py`: crash-safe incremental `SessionRecorder` atomically
  checkpointing `backend/captures/sessions/session-<timestamp>-<game>.json`
  with per-reply `responding_to_frame_sequence`, full trigger decision
  probabilities, end-to-end scene latencies, and exact `state_seen_by_model`.
- `__init__.py`: re-exports all public symbols cleanly (`from app.session import ...`).

`backend/app/tts/` is the independent, swappable TTS voice output layer (Task
008), cleanly decoupled from `session/` and `engines/`:

- `base.py` (pure Python stdlib): `AudioFormat`, `AudioSpec`, `TTSConfig`,
  `PcmAudioStream`, `TTSStats`, `TTSError`, and the `@runtime_checkable`
  `SpeechProvider` and `AudioPlayer` protocols.
- `chunker.py` (pure Python stdlib): `sanitize_text_for_speech` and stateful
  `SentenceChunker` (dual weak-punctuation thresholds 10 → 28 chars, 60-char
  hard split, decimal/version/ellipsis/abbreviation & quote boundary guards).
- `openrouter.py`: `OpenRouterSpeechProvider` on persistent `httpx2.AsyncClient`
  keep-alive (`chunk_size=None`), `parse_pcm_content_type`, `align_pcm_chunk`,
  `_AlignedPcmStream` (guaranteed response teardown even before first iteration),
  and secret-redacted error handling.
- `player.py`: pure-stdlib thread-safe `PcmRingQueue` (`threading.Lock`,
  `read_offset` byte pointer, `generation_id` stale-chunk fencing, 5 ms linear
  fade-out ramp) and `SoundDevicePlayer` (persistent Windows WASAPI Shared
  `RawOutputStream` with `auto_convert=True` and graceful default-host fallback).
- `consumer.py`: dual-coroutine `SpeechConsumer` subscribing directly to
  `WatchSession.events()` (Task A non-blocking listener/chunker + Task B
  sequential synthesizer with backpressure & per-sentence error isolation,
  triple-step ~20 ms `interrupt()`, and cost-saving `set_muted()` /
  `toggle_mute()`).
- `__init__.py` & `__main__.py`: lightweight lazy factories
  (`create_tts_config`, `create_speech_provider`, `create_audio_player`,
  `create_tts_consumer`) plus a standalone speaker smoke CLI:

    uv --directory backend run python -m app.tts "哇，这波操作太秀了！先别急着重掷，直接拿下蓝鸟很稳。"

`backend/app/cli.py` is the terminal Watch Loop runner (Tasks 007–009) with
UTF-8 Windows console setup, `--dry-run` / `--verbose` / `--engine`
(`gemini`/`openrouter`/`openai`) / `--fast-model` / `--utility-model` /
`--medium-model` / `--strong-model` / `--pacing` / `--video-mode` /
`--no-motion-gate` / `--cooldown` / `--tactical-cooldown` / `--strong-cooldown` /
`--fast-min-conf` / `--tactical-min-conf` / `--strong-min-conf` /
`--motion-ratio` / `--session-log` / `--no-session-log` / `--no-tts` /
`--tts-voice` / `--tts-speed` flags, inline streaming output with linked
`event=#` and `scene_ttft` / `scene_total`, automatic incremental JSON session
recording, default-on live voice output, clean `window_closed` & `Ctrl+C`
shutdown, and optional terminal-focus-only Windows `msvcrt` controls (`[`/`【`
pause/resume + silence tail, `]`/`】` unified cancel for active reply & voice
tail, `m`/`M` mute toggle, `\`/`、` print snapshot, `Esc`/`Ctrl+C` quit):

    uv --directory backend run python -m app.cli "<part of the window title>" --dry-run --verbose
    uv --directory backend run python -m app.cli "<part of the window title>" --verbose
    uv --directory backend run python -m app.cli "<part of the window title>" --fast-model qwen/qwen3-vl-235b-a22b-instruct --verbose
    uv --directory backend run python -m app.cli "<part of the window title>" --engine openrouter --verbose

Experiments that are not part of the assistant itself live in
`backend/experiments/`. `compare_models.py` there sends the same
screenshots to several models and writes a Markdown report, with timings,
token counts, estimated costs and every reply, to
`backend/captures/compare-<time>.md`. It picks the engine from each model's
name (`gpt-` for OpenAI, `gemini-` and `gemma-` for Gemini) and by default
compares every Gemini API model that reads images and writes text. Each
combination is sent only once, because a repeated image can hit the
provider's prompt cache and look faster than real use. Add `--help` to see
the options:

    uv --directory backend run python -m experiments.compare_models

Two Gemini-native experiment scripts also live in `backend/experiments/`:

- `bench_gemini_vision.py` compares Gemini `media_resolution` tiers
  (`low` / `medium` / `high` / `ultra_high`), JPEG sizes, and real roles
  (`read`, `companion`, `analyze`) on `gemini-4-hydrogen` and `gemini-4-neon`,
  writing reports to `backend/captures/gemini-vision-<time>.md`.
- `bench_gemini_decisions.py` tests `gemini-decision-1` (`v1beta` Decisions
  API) on real screenshots paired with simulated internal game states to
  evaluate parallel routing, state-update, urgency and capture-mode
  decisions, writing reports to `backend/captures/gemini-decisions-<time>.md`.
- `bench_decision2_boundaries.py` probes `gemini-decision-2` capability
  boundaries on the 12-second Dota 2 capture across full-frame `medium`/`high`,
  cropped minimap/topbar HUD regions, A/B combat-to-calm flips, and 12s inline
  MP4 vs 2-frame BEFORE/AFTER comparisons (writing reports to
  `backend/captures/decision2-boundaries-<time>.md`). Verified on 2026-12-19
  (70/83 checks, $0.00205): full-frame `medium` beats `high` on macro state,
  cooldowns, HP/mana buckets, 3D combat semantics, and spectator/stream
  detection (`is_spectator_or_stream_view`, P=0.99 — future product idea:
  auto-switch between "Companion Mode" and "Watch-Along / Caster Mode");
  cropping fixed HUD regions unlocks topbar dead counts (0.99) and minimap
  wards (0.72) / Roshan / Glyph (0.96–0.97); 2-frame BEFORE+AFTER (7/7, 419 ms)
  outperforms 12s MP4 (5/7, 1031 ms) on fine HUD deltas; exact minimap tower
  counting stays low-confidence (0.25–0.50) and is naturally filtered out by
  `min_confidence=0.70`.
- `bench_openrouter_tts.py` benchmarks TTS models on OpenRouter's unified
  `/api/v1/audio/speech` endpoint for streaming TTFA, total latency, PyAV audio
  duration/RTF/RMS, and live catalog pricing, writing a Markdown report and a
  side-by-side HTML listening player to `backend/captures/tts-bench-<time>/`.
- `bench_fast_companion.py`, `bench_tts_vibe.py`, `bench_hud_ocr.py`, and
  `replay_watch_session.py` (added in Task 009) benchmark 0-thinking &
  OpenRouter VLMs, short-colloquial TTS speed/tone, ephemeral CPU `RapidOCR`
  HUD box accuracy (`10/10` at `5.26 ms/box` with `use_det=False`), and
  virtual-clock recorded MP4 replay cost accounting across Dota 2, CS2,
  The Bazaar, and Non-Game Cute Dogs.

Tasks 006 (2026-12-18), 007 (2026-12-21), 008 (2026-12-21), 009 (2026-12-22),
010 (2026-12-22), 011 (2026-12-23), **Task 013** (Tauri v2 standalone dark
`420×780` desktop shell in `frontend/src-tauri/` + `8.63 MB` Release `.exe`),
**Task 012 (Steps 12a–12d)** (Match Bootstrap strong-model anchor lock under
`StateSource.BOOTSTRAP(4)` + PEP 562 lazy local CPU `RapidOCR` runtime &
`calibrate_hud_regions()` auto-calibrator + PEP 562 lazy `backend/app/agent/`
stateless `LangChain v1 create_agent` + 8 `@tool` tools + unified always-on
`SessionController` coordinator with `POST /api/chat`, `13` SSE event types
including `tool_activity`, and always-on narrow desktop/browser chat UI), and
**Task 014 (Steps 14a–14c)** (80 ms pre-roll jitter buffer + 4 ms underrun
micro-fade-out/fade-in + utterance-end flush in `PcmRingQueue`/`SpeechConsumer`,
24-char first-clause splitting + dangling weak-punctuation stripping +
speech-safe Markdown/path/identifier sanitization + spoken-friendly Outer Agent
guidance, rebalanced non-preachy companion/tactical/strong ratios & bidirectional
topic anti-repetition, two-stage post-draft Match Bootstrap with draft-anchor
cleanup & 150 s sustained-lobby multi-match reset, and automatic post-bootstrap
HUD OCR calibration + live `HudOcrRuntime` hot-mount with cross-game minimal-HUD
safety guards), and **Task 015 (Steps 15a–15c)** (full-size `1080×720` responsive two-column
desktop workbench with one-click `420×780` companion narrow toggle, Windows
DPAPI-protected `%LOCALAPPDATA%\GameAssistance\settings.json`, 15 ms smooth
real-time `0%–150%` TTS volume + WASAPI output device selection/preview/key
test, and 4-section App Settings Center), and **Task 016 (Steps 16a–16c)**
(anti-cheat-safe Rust-managed `tauri-plugin-global-shortcut 2.4` /
`global-hotkey 0.8` Win32 `RegisterHotKey` with direct non-blocking localhost
HTTP dispatch for `F8` Hold/Toggle Push-to-Talk + `Alt+Shift+{X,M,P}` Cancel /
Mute / Toggle-Pause, PEP 562 lazy `backend/app/voice/` WASAPI Shared 16 kHz WAV
capture + pure-stdlib soft audio cues + `gemini-3.5-transcribe` `mode="smart"`
with dynamic `MatchState` `custom_vocabulary` biasing and OpenRouter/OpenAI STT
fallback, 23 REST / 15 SSE including `voice_status`, 5-section Settings Center
with key-capture recorder & 3-second mic/STT diagnostic test, `QuestionComposer`
Mic button & voice status bar), **Task 017** (Discord-style local visual
`WindowPickerDialog` with Win32 `EnumWindows` + `PrintWindow` in-memory JPEG
thumbnails), and **Task 018 (Steps 18a–18c)** (full English / Simplified Chinese
bilingual desktop UI, live zero-restart AI/TTS language switching via
`app_language` defaulting to `"en"`, CJK-vs-Latin weighted `SentenceChunker`,
single-scroller Settings view fix, and GitHub bilingual `README.md` +
`README.zh-CN.md`), and **Task 019 (Steps 19a–19b)** (`GAME_ASSISTANCE_DATA_DIR`
writable user-data separation under `%LOCALAPPDATA%\GameAssistance\`,
`opencv-python-headless` with `[tool.uv] exclude-dependencies = ["opencv-python"]`,
Rust portable `runtime/python/python.exe` launcher + automatic `:8000` conflict
relocation synced to frontend SSE/REST & global shortcuts, shared
`scripts/package-portable.ps1`, MIT `LICENSE`, human-toned bilingual READMEs
with Google Antigravity + Gemini credit, and `.github/workflows/release.yml`
building and publishing **`v0.1.0`** public portable Windows `.zip`
(`164.64 MB`)), and **Task 020 (Steps 20a–20c + post-playtest polish)** (3-provider live model
catalog discovery `GET/POST /api/settings/provider-models` with OpenRouter
`/auth/key` guard, concurrent `?output_modalities=decisions` vision-decision
discovery & TTL cache, custom `openai_base_url` routing across
`/chat/completions`, LangChain outer agent without `store=False`, and OpenAI
STT, explicit `<provider>:<model>` role specs with key-aware single-provider
fallback, native-only Decisions API routing across Google Gemini
`gemini-decision-*` and OpenRouter `POST /api/v1/decisions`
(`OpenRouterDecisionClient`, e.g. `google/gemini-decision-2`,
`typesafe/jev-1.16`, `liquid/d1.3`, `microsoft/microsoft-decision-1.1`) +
`CompositeTierEngine` Plan B `[SKIP]` self-silence fallback, merged 4-tab
`Providers & Models` Settings UI with two-zone API Connections / Role Model
Assignment separation, hidden-by-default masked key previews, searchable
vendor-grouped `ModelPickerCombobox` strictly separating chat models from
native decision specialists, bilingual STT preset labels,
`.github/workflows/release.yml` duplicate-release skip guard + Node 24 opt-in,
plus post-playtest fixes: `GeminiEngine` `fast` tier defaulting to
`minimal_thinking_for` with thinking-safe `max_output_tokens` headroom so
`gemini-4-helium` runs cleanly on `fast` without empty `MAX_TOKENS`,
conclusion-first human-brevity prompts for `USER_ASK` & `OUTER_AGENT` plus
stronger kill-feed/skill-hit anti-hallucination, expanded `notes_markdown`
budget (`550` chars / 4 durable bullets including enemy threats), OCR
thousands-comma integer regex upgrade (`\d[\d,]*`), live `assistant_persona_prompt`
LLM personality/tone setting across both idle Agent and active Watch Loop, and
zero-disconnect live `WatchSession.replace_model_engine()` hot-reload; **298
backend tests + 33 frontend Vitest tests + 16 Rust tests** passing) are
complete (2026-12-25).
**Task 021 (Steps 21a–21f, merged 2026-12-27)** (Smart Overlay & Outer Agent
upgrades): secondary zero-injection click-through Tauri v2 `"overlay"` window
(`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`,
120 ms `DWMWA_EXTENDED_FRAME_BOUNDS` tracker in `src/overlay.rs`,
`Alt+Shift+O` local pin/drag unlock, stationary HUD with 15s auto-fade
placeholder, `"overlay_dismiss"` and `"overlay_scene"` bringing SSE events to
`17`); `11` shared dual-surface components under `frontend/src/components/smart/`
(`8` card types + `4` distortion-free `[0..1000]` screen-space layers: `zones`,
non-scaling SVG `paths`, `annotations`, `textOverlays`); `backend/app/overlay/`
(`schemas.py`, `vision.py`, 3-tier `IconAssetResolver` in `assets.py`, `1920px`
+ `MEDIA_RESOLUTION_HIGH` + 2-stage coarse-to-fine ROI zoom refinement in
`scene_builder.py`, multi-turn overlay coordinate memory in internal
`_conversation_turns`); `backend/app/agent/router.py` (`gemini-decision-2`
outer-agent entrance router `Helium ↔ Neon` + `needs_fine_grounding`,
`agent_auto_routing` default `True` with Settings toggle);
`GET/PATCH/POST /api/wiki` + `GameWikiDialog.tsx` & OpenData-enriched Wiki
prompt; and full `SessionRecorder` outer-agent/overlay telemetry (**316 backend
tests + 48 frontend Vitest tests + 20 Rust tests** passing).
**`v0.3.0` (2026-12-28):** Added event-driven `react-useanimations` v3 SVG
micro-icons (`ThinkingDelta` across Gemini/OpenRouter/OpenAI, deduplicated
`reply_phase` as the 18th SSE event, and mid-tool `report_tool_sub_step()`
progress callbacks across all 9 outer-agent tools driving 33 distinct states
with 0%-CPU completed resting state), whole-HUD draggable Smart Overlay with 5
corner presets, 340px idle footprint preview, `Esc` quick re-lock, quadrant
inward edge alignment, race-free Rust main-thread Win32 click-through sync plus
`overlay-interactive-changed` events, and 6 persistent OKLCH `color_palette`
themes defaulting to `cyber_indigo` with zero-FOUC load and live cross-window
sync (**323 backend tests + 54 frontend Vitest tests + 20 Rust tests** passing).
Future candidate items (`Task 022+`) are tracked in `tasks/roadmap.md`. Record
further decisions here as they are made.
