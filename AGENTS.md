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
- **No overlay for now.** Showing information on top of the game is set aside
  as scope creep. Do not design for it or let it influence technical choices
  until the user brings it back.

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

Still open, to be decided with the user when each is first needed: the UI
component libraries, and the protocol between frontend and backend. Candidates
found in research so far, none of them decided:

- UI: Tailwind CSS with shadcn/ui and AI Elements, Streamdown for streaming
  markdown, Motion for animation.
- Frontend-to-backend streaming: the Vercel AI SDK stream protocol over SSE,
  or AG-UI.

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

Decided on 2026-12-02 and updated on 2026-12-18 for the Gemini pipeline (exact
state schema and decision questions are still open):

- **Decision / routing model:** `gemini-decision-2` (upgraded from
  `gemini-decision-1` on 2026-12-18: same $0.10/1M input & 0 output tokens,
  ~8% fewer input tokens, faster average latency ~537 ms, sharper calibration
  on A/B state switches and desktop-overlay suppression) via the Gemini
  Decisions API (`v1beta`, `client.decisions.create`).
- **Main generation models:** `gemini-4-helium` for everyday / companion tasks
  (upgraded from `gemini-4-hydrogen` on 2026-12-18: same $1.50/$7.50 pricing,
  2–5× lower latency, supports `minimal`..`xhigh`, defaults to `low` with
  `media_resolution="high"` for Neon-grade visual detail in ~1.9–4.8 s), and
  `gemini-4-neon` for complex analysis / advice (`media_resolution="high"` or
  `"ultra_high"`).
- **Encoding:** `backend/app/encode.py` keeps default `max_side = 1280` and
  `quality = 80` (verified on 2026-12-02: `1920` gives the same Gemini image
  token count with higher upload latency and no clear accuracy gain).
- **Future extensibility:** keep the pipeline modular so smaller LLMs or
  local OCR models can be added later for fast state extraction and HUD
  number reading.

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

The backend skeleton exists and the server starts, but it has no endpoints
yet. Start it with:

    uv --directory backend run uvicorn app.main:app --reload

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
2026-12-18 / 2026-12-21 decisions: `ENGINE=gemini`,
`GEMINI_MODEL=gemini-4-helium` (`fast` tier), `GEMINI_STRONG_MODEL=gemini-4-neon`
(`strong` tier), `GEMINI_DECISION_MODEL=gemini-decision-2`, `high` media
resolution, and optional `TTS_MODEL` / `TTS_VOICE` / `TTS_FORMAT` / `TTS_SPEED`
/ `TTS_INSTRUCTIONS` (`bytedance-seed/seed-tts-3-0`,
`multi_female_kailangjiejie_v3_uranus_bigtts`, `pcm`, speed `1.0`).

`backend/app/engines/base.py` defines the provider-agnostic async `Engine`
protocol (`stream(request) -> AsyncIterator[EngineEvent]` and `aclose()`),
shared types (`EngineRequest`, `Turn`, `ReplyResult`, `TextDelta`,
`ReplyDone`, `EngineError`, and `Tier = Literal["fast", "strong", "utility"]`),
and `collect_stream`. All engines are stateless: history is text-only and
passed in on every call. `backend/app/engines/__init__.py` exposes
`create_engine(settings)`, which lazily imports only the configured provider.

`backend/app/engines/gemini.py` implements `GeminiEngine` (async streaming via
`client.aio.models.generate_content_stream`, mapping `"fast"` to
`gemini-4-helium` `low`, `"utility"` to `gemini-4-helium` `minimal` for fast
state extraction, and `"strong"` to `gemini-4-neon` `low`; plus `decide(...)`
via the `v1beta` Decisions API on the same client).
`backend/app/engines/openai_responses.py` implements `OpenAIResponsesEngine`
on `AsyncOpenAI` (Responses API, `store=False`). Both modules contain
production engine code only; manual smoke-test commands live in
`backend/experiments/check_engine.py`:

    uv --directory backend run python -m experiments.check_engine
    uv --directory backend run python -m experiments.check_engine --list-models
    uv --directory backend run python -m experiments.check_engine captures/<file>.png
    uv --directory backend run python -m experiments.check_engine captures/<file>.png --tier strong
    uv --directory backend run python -m experiments.check_engine --engine openai

`backend/app/state.py` (pure Python stdlib, zero capture/AI SDK imports) owns
cross-game static profiles and live layered match state (Step 7a):

- `GameProfile` + `load_game_profile` + `slugify_game_name`: normalizes game
  names into ASCII directory slugs under git-ignored `games/<slug>/` and loads
  optional `wiki.md` and `state_template.md` with a built-in universal
  fallback template (zero config needed to start on any game).
- `StateSource(StrEnum)` (`VISION(1) < DECISION(2) < OCR(3) < LOG(4)`),
  immutable `StateField`, and mutable `MatchState`: combines a cross-game
  dynamic `structured_fields` map (protected by source-priority and
  `min_confidence` gates, with automatic `previous_value` change tracking)
  with length-capped `notes_markdown` (`update_notes`), anti-anchoring
  `render_context_markdown()`, JSON-ready `to_dict()`, and Windows-safe atomic
  persistence (`save_match_state` writing `current_state.md` and
  `current_state.json`).

`backend/app/session/` is the inner-layer Watch Loop runtime package (Step 7b):

- `types.py`: `SessionStatus` and `ModelRoute` (`StrEnum`), immutable
  `SessionConfig`, `DecisionOutcome`, `SessionSnapshot`, the 9 immutable
  `SessionEvent` dataclasses, and the `@runtime_checkable` `DecisionCapable`
  protocol (decoupling `WatchSession` from Gemini/OpenAI).
- `prompts.py`: cross-game `UNIVERSAL_DECISION_QUESTIONS`, spoken-Chinese
  system prompts (free of Markdown for direct terminal/TTS output), safe
  `parse_decision_outcome` + fallback builder, and stateless request builders.
- `runner.py`: `WatchSession` single-track serial heartbeat controller
  (`start`, `stop`, `pause`, `resume`, `cancel_reply`, `snapshot`, multi-
  subscriber `events()` fan-out, and `async with` support). Runs capture/dedup
  → off-thread JPEG encode → `Decision 2` routing & high-confidence
  `gameplay_active` persistence → reply-first streaming (`fast`/`strong`) →
  on-demand `utility`-tier `notes_markdown` refresh with atomic disk writes,
  strictly before waiting `interval_seconds`.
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

`backend/app/cli.py` is the terminal Watch Loop runner (Task 007, extended with
parallel TTS in Task 008) with UTF-8 Windows console setup, `--dry-run` /
`--verbose` / `--engine` / `--hwnd` / `--game` / `--interval` / `--cooldown` /
`--no-tts` / `--tts-voice` / `--tts-speed` flags, inline streaming output,
default-on live voice output when `OPENROUTER_API_KEY` is present (with
graceful fallback to text-only if key or speaker is unavailable), clean
`window_closed` & `Ctrl+C` shutdown, and optional terminal-focus-only Windows
`msvcrt` controls (`[`/`【` pause/resume + silence tail, `]`/`】` unified cancel
for active reply & voice tail, `m`/`M` mute toggle, `\`/`、` print snapshot,
`Esc`/`Ctrl+C` quit):

    uv --directory backend run python -m app.cli "<part of the window title>" --dry-run --verbose
    uv --directory backend run python -m app.cli "<part of the window title>" --verbose
    uv --directory backend run python -m app.cli "<part of the window title>" --no-tts --verbose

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

Task 006 (2026-12-18), Task 007 (2026-12-21), and **Task 008** (`backend/app/tts/`
independent TTS voice layer + `cli.py` parallel integration, zero modifications
to `session/` or `engines/`, 161 automated unit/stress/smoke tests passing via
`uv --directory backend run python -m unittest discover -s tests -v`, plus live
verification on both a standalone Windows speaker smoke test and a full
60.6-minute Dota 2 match at 172 FPS with 0 errors, ~0.56 s warm TTS TTFA,
working `m` mute & WASAPI Shared mixing, and clean `window_closed` shutdown)
are complete (2026-12-21). Next up is **Task 009** (gating, routing/TTFT/brevity
and cost tuning, notes/OCR slimming, and video escalation). The remaining steps
are in `tasks/roadmap.md`. Record further decisions here as they are made.
