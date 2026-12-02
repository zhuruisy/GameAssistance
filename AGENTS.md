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

Still open, to be decided with the user when each is first needed: the AI
models, the text-to-speech provider, the UI component libraries, and the
protocol between frontend and backend. Candidates found in research so far,
none of them decided:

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

The planned module layout and the step-by-step task list are in
`tasks/roadmap.md`, a local file that git ignores. Read it before working on
the backend.

## Current status

The backend skeleton exists and the server starts, but it has no endpoints
yet. Start it with:

    uv --directory backend run uvicorn app.main:app --reload

`backend/app/capture.py` saves one frame of a window as a PNG in
`backend/captures/`, which git ignores. Run it with part of the window title:

    uv --directory backend run python -m app.capture "<part of the window title>"

`backend/app/encode.py` shrinks a frame and returns it as JPEG bytes in
memory. Its defaults (longer side 1280 px, quality 80) are provisional until
task 005, when a model reads the picture. To compare several sizes on the
newest capture, run:

    uv --directory backend run python -m app.encode

`backend/app/config.py` reads settings and secrets from `.env` at the
repository root. `backend/app/engines/openai_responses.py` talks to OpenAI.
Its `ask_once` sends one streamed request, with or without one JPEG frame,
and returns the reply, the timings (time to first token and total) and the
token counts. When a call fails it raises `EngineError`; only the
command-line entry point turns that into an exit.

Run it without arguments to check the connection with one short sentence,
or give it a screenshot to send one frame with a fixed prompt. The image
path is relative to `backend/`:

    uv --directory backend run python -m app.engines.openai_responses
    uv --directory backend run python -m app.engines.openai_responses captures/<file>.png [model] [effort]

Both use `OPENAI_MODEL` from `.env` (default `gpt-6-luna`) unless a model
is given on the command line. When no effort is given, Luna and Terra use
`none` and the other models use `low`, the fastest setting each accepts.

`backend/app/engines/gemini.py` does the same for Gemini, with the same
`ask_once`, `ReplyResult` and `EngineError`. For now each engine has its
own copy of these; they will merge into `engines/base.py`. It reads
`GEMINI_API_KEY` and `GEMINI_MODEL` (default `gemini-3.5-flash-lite`) and
uses the lowest thinking level each model accepts. An image costs a fixed
number of tokens set by `--resolution`, not by its pixel size: on
`gemini-3.5-flash-lite`, the server default was 1100 tokens and `low` was
264. Run it without arguments to check the connection, with
`--list-models` to see which models the key can call, or with a
screenshot. Add `--help` to see the options:

    uv --directory backend run python -m app.engines.gemini
    uv --directory backend run python -m app.engines.gemini --list-models
    uv --directory backend run python -m app.engines.gemini captures/<file>.png

Both keys are optional in `config.py`, so either engine runs without the
other's key. The engine that needs a key reports it when it is missing.

Experiments that are not part of the assistant itself live in
`backend/experiments/`. `compare_models.py` there (OpenAI models only, for
now) sends the same screenshots to several models and writes a Markdown
report, with timings, token counts, estimated costs and every reply, to
`backend/captures/compare-<time>.md`.
Each combination is sent only once, because a repeated image hits OpenAI's
prompt cache and looks faster than real use. Add `--help` to see the options:

    uv --directory backend run python -m experiments.compare_models

Task 005 is under way. Sending one frame works, and the first comparison
narrowed the commentary model to `gpt-6-luna` and `gpt-6.2-sol` (effort
`low`). The remaining steps are in `tasks/roadmap.md`. Record further
decisions here as they are made.
