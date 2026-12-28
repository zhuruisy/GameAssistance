import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { RECENT_WINDOWS_STORAGE_KEY } from "../components/ConnectWindowCard";
import type { EventSourceLike } from "../hooks/useWatchSession";
import type {
  ControllerSnapshotPayload,
  TypedSSEEnvelope,
} from "../types/events";

class TestEventSource implements EventSourceLike {
  readonly url: string;
  readonly listeners = new Map<
    string,
    Set<(event: MessageEvent<string>) => void>
  >();
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
  }

  addEventListener(
    type: string,
    listener: (event: MessageEvent<string>) => void,
  ): void {
    const set = this.listeners.get(type) ?? new Set();
    set.add(listener);
    this.listeners.set(type, set);
  }

  removeEventListener(
    type: string,
    listener: (event: MessageEvent<string>) => void,
  ): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.closed = true;
  }

  emitOpen(): void {
    this.onopen?.(new Event("open"));
  }

  emitNamedEvent(envelope: TypedSSEEnvelope): void {
    const handlers = this.listeners.get(envelope.event_type);
    if (!handlers) {
      return;
    }
    const messageEvent = new MessageEvent("message", {
      data: JSON.stringify(envelope),
    });
    for (const handler of handlers) {
      handler(messageEvent);
    }
  }
}

function makeSnapshot(
  overrides: Partial<ControllerSnapshotPayload> = {},
): ControllerSnapshotPayload {
  return {
    active: false,
    status: "idle",
    session_id: null,
    target_label: null,
    game_slug: null,
    pacing_mode: null,
    engine: null,
    models: {},
    dry_run: false,
    session_log_path: null,
    subscribers_count: 1,
    last_event_id: 1,
    tts: {
      enabled: false,
      status_reason: "idle",
      muted: false,
      model: null,
      voice: null,
      speed: null,
      stats: null,
    },
    session: null,
    chat_history: [],
    ...overrides,
  };
}

function makeActiveSnapshot(
  overrides: Partial<ControllerSnapshotPayload> = {},
): ControllerSnapshotPayload {
  return makeSnapshot({
    active: true,
    status: "running",
    session_id: 1,
    target_label: "Dota 2",
    game_slug: "dota-2",
    pacing_mode: "fast",
    engine: "gemini",
    tts: {
      enabled: true,
      status_reason: "active",
      muted: false,
      model: "bytedance-seed/seed-tts-3-0",
      voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
      speed: 1.12,
      stats: {
        sentences_enqueued: 1,
        sentences_synthesized: 1,
        sentences_cancelled: 0,
        interrupts_count: 0,
        errors_count: 0,
        bytes_played: 16000,
        last_ttfa_seconds: 0.48,
        is_speaking: false,
        is_muted: false,
      },
    },
    session: {
      status: "running",
      game_slug: "dota-2",
      pacing_mode: "fast",
      started_at_epoch: 1766430000,
      started_at_iso: "2026-12-22T20:00:00.000-05:00",
      ticks_completed: 2,
      ticks_skipped: 0,
      motion_ticks_skipped: 0,
      decisions_made: 2,
      replies_completed: 1,
      replies_cancelled: 0,
      routes_downgraded: 0,
      video_escalations: 0,
      state_updates_completed: 1,
      errors_count: 0,
      last_frame_sequence: 142,
      last_reply_age_seconds: 4.2,
      last_decision: null,
      recent_turns: [],
      match_state: {
        game_slug: "dota-2",
        max_notes_chars: 260,
        structured_fields: {
          gameplay_active: {
            value: true,
            label: "对局中",
            source: "decision",
            priority: 2,
            frame_sequence: 142,
            confidence: 0.99,
            updated_at_epoch: 1766430010,
            updated_at_iso: "2026-12-22T20:00:10-05:00",
            age_seconds: 2,
            has_previous_value: false,
            previous_value: null,
          },
        },
        notes: {
          markdown: "- **英雄**：天辉风暴之灵\n- **核心装**：紫苑",
          frame_sequence: 142,
          updated_at_epoch: 1766430010,
          updated_at_iso: "2026-12-22T20:00:10-05:00",
          age_seconds: 2,
        },
      },
      context_markdown: "# Current Match State",
    },
    chat_history: [
      {
        item_id: "r-1",
        kind: "assistant",
        reply_id: 1,
        origin: "proactive",
        question_id: null,
        route: "tactical_advice",
        tier: "medium",
        frame_sequence: 140,
        text: "上路有一大波空线，顺路收掉很肥。",
        status: "completed",
        model: "gemini-4-helium",
        used_video_escalation: false,
        scene_to_first_text_seconds: 2.15,
        llm_total_seconds: 2.8,
        timestamp_epoch: 1766430005,
        timestamp_iso: "2026-12-22T20:00:05.000-05:00",
      },
      {
        item_id: "r-2",
        kind: "assistant",
        reply_id: 2,
        origin: "proactive",
        question_id: null,
        route: "fast_companion",
        tier: "fast",
        frame_sequence: 141,
        text: "",
        status: "cancelled",
        model: null,
        used_video_escalation: false,
        scene_to_first_text_seconds: null,
        llm_total_seconds: null,
        timestamp_epoch: 1766430008,
        timestamp_iso: "2026-12-22T20:00:08.000-05:00",
      },
    ],
    ...overrides,
  });
}

describe("App interactive workflow", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    window.localStorage.clear();
    // Exercise the narrow (< 840px) companion single-column collapsible drawer layout.
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    });
  });

  afterEach(() => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: originalMatchMedia,
    });
  });

  it("renders collapsible ConnectWindowCard and enabled IDLE Agent composer, persists recent windows in localStorage, and starts session", async () => {
    window.localStorage.setItem(
      RECENT_WINDOWS_STORAGE_KEY,
      JSON.stringify(["The Bazaar"]),
    );

    const sources: TestEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/settings")) {
          return new Response("{}", { status: 200 });
        }
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchCalls.push({ url, body });
        if (url.endsWith("/api/session/start")) {
          return new Response(JSON.stringify(makeActiveSnapshot()), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response("{}", { status: 200 });
      },
    ) as unknown as typeof fetch;

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => {
            const source = new TestEventSource(url);
            sources.push(source);
            return source;
          },
          fetchImplementation: mockFetch,
        }}
      />,
    );

    act(() => {
      sources[0].emitOpen();
      sources[0].emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeSnapshot(),
      });
    });

    // ConnectWindowCard starts expanded when there are no chat messages yet.
    const connectTrigger = screen.getByRole("button", {
      name: /Connect Game Window/,
    });
    expect(connectTrigger).toHaveAttribute("aria-expanded", "true");

    // Recent window chip loaded from localStorage.
    expect(screen.getByRole("button", { name: "The Bazaar" })).toBeInTheDocument();

    // Composer is enabled in IDLE with no 4-tier ask-mode selector or pacing selector.
    const composerTextarea = screen.getByLabelText(
      "Send a message to your game companion",
    );
    expect(composerTextarea).toBeEnabled();
    expect(
      screen.queryByRole("group", { name: "Select reply mode or model tier" }),
    ).toBeNull();
    expect(
      screen.queryByRole("group", { name: "Select game pacing preset" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: /Advanced Options/ }),
    ).toBeNull();

    // Enter a new window title and start watching directly.
    const windowInput = screen.getByLabelText("Game Window Title Keyword");
    fireEvent.change(windowInput, { target: { value: "Dota 2" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Watching" }));

    await waitFor(() => {
      expect(fetchCalls).toHaveLength(1);
    });
    expect(fetchCalls[0].url).toBe("/api/session/start");
    expect(fetchCalls[0].body).toEqual({
      window_name: "Dota 2",
    });

    // Session transitioned into active ChatFeed view after startSession resolved.
    expect(
      await screen.findByText("上路有一大波空线，顺路收掉很肥。"),
    ).toBeInTheDocument();
    expect(screen.getByText("[Interrupted before speaking]")).toBeInTheDocument();

    // Saved to localStorage (deduplicated, newest first).
    const storedRecent = JSON.parse(
      window.localStorage.getItem(RECENT_WINDOWS_STORAGE_KEY) ?? "[]",
    );
    expect(storedRecent).toEqual(["Dota 2", "The Bazaar"]);
  });

  it("enforces Chinese IME triple guards on Enter, submits via /api/chat with 4 in-game mode pills, and cancels via button & Escape", async () => {
    const sources: TestEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/settings")) {
          return new Response("{}", { status: 200 });
        }
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchCalls.push({ url, body });
        if (url.endsWith("/api/chat")) {
          return new Response(
            JSON.stringify({
              question_id: 1,
              reply_id: 3,
              mode: (body as { mode?: string } | undefined)?.mode ?? "strong",
              origin: "user_ask",
              frame_sequence: 142,
              cancelled: false,
              text: "先出 BKB 最稳。",
              model: "gemini-4-neon",
              tool_activities: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/session/cancel")) {
          return new Response(
            JSON.stringify({ reply_cancelled: true, tts_interrupted: true }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("{}", { status: 200 });
      },
    ) as unknown as typeof fetch;

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => {
            const source = new TestEventSource(url);
            sources.push(source);
            return source;
          },
          fetchImplementation: mockFetch,
        }}
      />,
    );

    act(() => {
      sources[0].emitOpen();
      sources[0].emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeActiveSnapshot(),
      });
    });

    const textarea = screen.getByLabelText(
      "Send a message to your game companion",
    );
    expect(textarea).toBeEnabled();

    // No 4-tier ask pills exist in the streamlined composer; all asks route via mode="agent".
    expect(
      screen.queryByRole("group", { name: "Select reply mode or model tier" }),
    ).toBeNull();

    // Typing never calls /api/session/cancel.
    fireEvent.change(textarea, { target: { value: "先出BKB还是林肯？" } });
    expect(fetchCalls).toHaveLength(0);

    // Guard 1: Enter with isComposing === true must NOT submit.
    const composingEnter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(composingEnter, "isComposing", { value: true });
    act(() => {
      textarea.dispatchEvent(composingEnter);
    });
    expect(fetchCalls).toHaveLength(0);

    // Guard 2: Enter with keyCode === 229 must NOT submit.
    const keyCode229Enter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(keyCode229Enter, "keyCode", { value: 229 });
    act(() => {
      textarea.dispatchEvent(keyCode229Enter);
    });
    expect(fetchCalls).toHaveLength(0);

    // Guard 3: Enter within < 50ms of compositionend timestamp must NOT submit.
    const compEndEvent = new CompositionEvent("compositionend", {
      bubbles: true,
      data: "？",
    });
    Object.defineProperty(compEndEvent, "timeStamp", { value: 1000 });
    const postCompEnter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(postCompEnter, "timeStamp", { value: 1030 });
    act(() => {
      textarea.dispatchEvent(compEndEvent);
      textarea.dispatchEvent(postCompEnter);
    });
    expect(fetchCalls).toHaveLength(0);

    // Clean Enter (> 50ms after compositionend) submits automatically via mode="agent".
    const cleanEnter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(cleanEnter, "timeStamp", { value: 1200 });
    act(() => {
      textarea.dispatchEvent(cleanEnter);
    });

    await waitFor(() => {
      expect(fetchCalls).toHaveLength(1);
    });
    expect(fetchCalls[0]).toEqual({
      url: "/api/chat",
      body: { text: "先出BKB还是林肯？", mode: "agent" },
    });

    // Submitting a second message via Send button also uses mode="agent".
    fireEvent.change(textarea, { target: { value: "帮我锁一下开局阵容" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(2);
    });
    expect(fetchCalls[1]).toEqual({
      url: "/api/chat",
      body: { text: "帮我锁一下开局阵容", mode: "agent" },
    });

    // Click "Silence" button -> triggers POST /api/session/cancel.
    fireEvent.click(screen.getByRole("button", { name: /Silence/ }));
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(3);
    });
    expect(fetchCalls[2].url).toBe("/api/session/cancel");

    // Window-level Escape shortcut -> triggers POST /api/session/cancel.
    const escapeEvent = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
    });
    act(() => {
      window.dispatchEvent(escapeEvent);
    });
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(4);
    });
    expect(fetchCalls[3].url).toBe("/api/session/cancel");

    // Escape during IME composition is ignored.
    const composingEscape = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
    });
    Object.defineProperty(composingEscape, "isComposing", { value: true });
    act(() => {
      window.dispatchEvent(composingEscape);
    });
    expect(fetchCalls).toHaveLength(4);
  });

  it("toggles MatchStateDrawer via Radix Collapsible and SessionHeader aria-pressed Telemetry & Mute buttons", async () => {
    const sources: TestEventSource[] = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/session/mute")) {
        return new Response(
          JSON.stringify({
            enabled: true,
            status_reason: "active",
            muted: true,
            model: "bytedance-seed/seed-tts-3-0",
            voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
            speed: 1.12,
            stats: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    }) as unknown as typeof fetch;

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => {
            const source = new TestEventSource(url);
            sources.push(source);
            return source;
          },
          fetchImplementation: mockFetch,
        }}
      />,
    );

    act(() => {
      sources[0].emitOpen();
      sources[0].emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeActiveSnapshot(),
      });
    });

    // MatchStateDrawer starts collapsed and expands on click.
    const drawerTrigger = screen.getByRole("button", { name: /Match Memory/ });
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(drawerTrigger);
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/天辉风暴之灵/)).toBeInTheDocument();
    expect(screen.getByText(/对局中:/)).toBeInTheDocument();
    fireEvent.click(drawerTrigger);
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "false");

    // Telemetry & Language buttons were moved out of SessionHeader into Settings -> General.
    expect(screen.queryByRole("button", { name: "Toggle telemetry" })).toBeNull();
    expect(
      screen.queryByRole("button", {
        name: "Switch interface and AI replies to 中文",
      }),
    ).toBeNull();
    expect(screen.queryByText("gemini-4-helium")).not.toBeInTheDocument();

    // Enabling show_telemetry via settings_updated reveals model & frame telemetry.
    act(() => {
      sources[0].emitNamedEvent({
        event_id: 2,
        event_type: "settings_updated",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: {
          settings_path: "settings.json",
          dpapi_supported: false,
          has_any_llm_key: true,
          api_keys: {
            gemini_api_key: {
              configured: true,
              source: "user_settings",
              masked_preview: "AIza...1234",
              storage_protection: "plain",
              has_env_fallback: false,
            },
            openrouter_api_key: {
              configured: false,
              source: "none",
              masked_preview: null,
              storage_protection: null,
              has_env_fallback: false,
            },
            openai_api_key: {
              configured: false,
              source: "none",
              masked_preview: null,
              storage_protection: null,
              has_env_fallback: false,
            },
          },
          values: {
            tts_volume: 1.0,
            tts_output_device: null,
            tts_enabled_default: true,
            tts_model: "bytedance-seed/seed-tts-3-0",
            tts_voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
            tts_speed: 1.12,
            tts_instructions: null,
            engine: "gemini",
            gemini_model: "gemini-3.6-flash",
            gemini_utility_model: "gemini-4-helium",
            gemini_medium_model: "gemini-4-helium",
            gemini_strong_model: "gemini-4-neon",
            gemini_decision_model: "gemini-decision-2",
            openrouter_model: "qwen/qwen3-vl-30b-a3b-instruct",
            openrouter_utility_model: null,
            openrouter_medium_model: "qwen/qwen3-vl-235b-a22b-instruct",
            openrouter_strong_model: "qwen/qwen3-vl-235b-a22b-instruct",
            openrouter_reasoning_enabled: false,
            openai_model: "gpt-6-luna",
            openai_medium_model: null,
            openai_strong_model: "gpt-6.2-sol",
            agent_model: null,
            default_pacing: "auto",
            default_video_mode: "dual_frame",
            enable_session_log_default: true,
            proactive_commentary_enabled: false,
            show_telemetry: true,
          },
          overridden_fields: ["show_telemetry"],
          presets: { tts_models: [], tts_voices: [], llm_models: { gemini: {}, openrouter: {}, openai: {} } },
        },
      });
    });
    expect(screen.getByText("gemini-4-helium")).toBeInTheDocument();
    expect(screen.getByText("TTFT 2.15s")).toBeInTheDocument();

    // Mute toggle calls /api/session/mute and updates aria-pressed to true.
    const muteButton = screen.getByRole("button", { name: "Mute voice" });
    expect(muteButton).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(muteButton);
    await waitFor(() => {
      expect(muteButton).toHaveAttribute("aria-pressed", "true");
    });
  });

  it("auto-collapses ConnectWindowCard on IDLE chat, renders live tool_activity pills, supports IDLE cancel & clearChat, and highlights bootstrap/OCR fields in MatchStateDrawer", async () => {
    const sources: TestEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/settings")) {
          return new Response("{}", { status: 200 });
        }
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchCalls.push({ url, body });
        if (url.endsWith("/api/chat")) {
          return new Response(
            JSON.stringify({
              question_id: 1,
              reply_id: 1,
              mode: "agent",
              origin: "agent_chat",
              frame_sequence: null,
              cancelled: false,
              text: "已帮你联网整理好 Dota 2 Wiki！",
              model: "gemini-4-helium",
              tool_activities: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/session/cancel")) {
          return new Response(
            JSON.stringify({ reply_cancelled: true, tts_interrupted: false }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/chat/clear")) {
          return new Response(
            JSON.stringify({ cleared: true, chat_history: [] }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("{}", { status: 200 });
      },
    ) as unknown as typeof fetch;

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => {
            const source = new TestEventSource(url);
            sources.push(source);
            return source;
          },
          fetchImplementation: mockFetch,
        }}
      />,
    );

    act(() => {
      sources[0].emitOpen();
      sources[0].emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeSnapshot({ agent_backend: "langchain" }),
      });
    });

    const connectTrigger = screen.getByRole("button", {
      name: /Connect Game Window/,
    });
    expect(connectTrigger).toHaveAttribute("aria-expanded", "true");

    // Send IDLE chat message -> posts to /api/chat with mode="agent".
    const textarea = screen.getByLabelText(
      "Send a message to your game companion",
    );
    fireEvent.change(textarea, {
      target: { value: "帮我联网建一个 Dota 2 wiki" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => {
      expect(fetchCalls).toHaveLength(1);
    });
    expect(fetchCalls[0]).toEqual({
      url: "/api/chat",
      body: { text: "帮我联网建一个 Dota 2 wiki", mode: "agent" },
    });

    // Stream user_message + reply_started + tool_activity(started -> completed) + reply_completed.
    act(() => {
      sources[0].emitNamedEvent({
        event_id: 2,
        event_type: "user_message",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "帮我联网建一个 Dota 2 wiki",
          tier: "agent",
          frame_sequence: null,
        },
      });
      sources[0].emitNamedEvent({
        event_id: 3,
        event_type: "reply_started",
        timestamp_epoch: 1001.1,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          origin: "agent_chat",
          question_id: 1,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 0,
          scene_age_at_start_seconds: null,
          media_count: 0,
          used_video_escalation: false,
        },
      });
      sources[0].emitNamedEvent({
        event_id: 4,
        event_type: "tool_activity",
        timestamp_epoch: 1001.2,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          question_id: 1,
          call_id: "call-wiki-1",
          tool_name: "build_or_update_game_wiki",
          status: "started",
          arguments_summary: "game_name=Dota 2",
          result_summary: null,
          latency_seconds: null,
        },
      });
    });

    // ConnectWindowCard auto-collapsed to 1-line bar as soon as first message arrived!
    expect(connectTrigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("Build / Update Game Wiki")).toBeInTheDocument();
    expect(screen.getByText("game_name=Dota 2")).toBeInTheDocument();

    // Can still manually expand/collapse the connect bar in 1 click.
    fireEvent.click(connectTrigger);
    expect(connectTrigger).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(connectTrigger);
    expect(connectTrigger).toHaveAttribute("aria-expanded", "false");

    // Complete tool & reply, plus stream bootstrap/ocr match_state.
    act(() => {
      sources[0].emitNamedEvent({
        event_id: 5,
        event_type: "tool_activity",
        timestamp_epoch: 1002.6,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          question_id: 1,
          call_id: "call-wiki-1",
          tool_name: "build_or_update_game_wiki",
          status: "completed",
          arguments_summary: "game_name=Dota 2",
          result_summary: "已写入 games/dota-2/wiki.md",
          latency_seconds: 1.42,
        },
      });
      sources[0].emitNamedEvent({
        event_id: 6,
        event_type: "reply_completed",
        timestamp_epoch: 1003.0,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          origin: "agent_chat",
          question_id: 1,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 0,
          model: "gemini-4-helium",
          text: "已帮你联网整理好 Dota 2 Wiki！",
          media_count: 0,
          used_video_escalation: false,
          llm_ttft_seconds: 0.3,
          llm_total_seconds: 1.9,
          scene_age_at_start_seconds: null,
          scene_to_first_text_seconds: null,
          scene_to_done_seconds: null,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 300,
            output_tokens: 20,
            reasoning_tokens: 0,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 0,
          },
        },
      });
      sources[0].emitNamedEvent({
        event_id: 7,
        event_type: "state_updated",
        timestamp_epoch: 1004.0,
        timestamp_iso: null,
        payload: {
          frame_sequence: 20,
          notes_markdown: "- 阵容已锁定",
          markdown_path: "games/dota-2/current_state.md",
          latency_seconds: 1.1,
          input_tokens: 500,
          output_tokens: 30,
          match_state: {
            game_slug: "dota-2",
            max_notes_chars: 260,
            structured_fields: {
              allied_heroes: {
                value: ["风暴之灵", "水晶室女"],
                label: "我方阵容",
                source: "bootstrap",
                priority: 4,
                frame_sequence: 20,
                confidence: 0.99,
                updated_at_epoch: 1004,
                updated_at_iso: null,
                age_seconds: 0,
                has_previous_value: false,
                previous_value: null,
              },
              gold: {
                value: 2450,
                label: "当前金钱",
                source: "ocr",
                priority: 3,
                frame_sequence: 20,
                confidence: 0.98,
                updated_at_epoch: 1004,
                updated_at_iso: null,
                age_seconds: 0,
                has_previous_value: false,
                previous_value: null,
              },
            },
            notes: {
              markdown: "- 阵容已锁定",
              frame_sequence: 20,
              updated_at_epoch: 1004,
              updated_at_iso: null,
              age_seconds: 0,
            },
          },
        },
      });
    });

    expect(screen.getByText("已写入 games/dota-2/wiki.md")).toBeInTheDocument();
    expect(screen.getByText("已帮你联网整理好 Dota 2 Wiki！")).toBeInTheDocument();

    // Turning on show_telemetry via settings_updated reveals raw tool name and latency.
    act(() => {
      sources[0].emitNamedEvent({
        event_id: 8,
        event_type: "settings_updated",
        timestamp_epoch: 1005.0,
        timestamp_iso: null,
        payload: {
          settings_path: "settings.json",
          dpapi_supported: false,
          has_any_llm_key: true,
          api_keys: {
            gemini_api_key: {
              configured: true,
              source: "user_settings",
              masked_preview: "AIza...1234",
              storage_protection: "plain",
              has_env_fallback: false,
            },
            openrouter_api_key: {
              configured: false,
              source: "none",
              masked_preview: null,
              storage_protection: null,
              has_env_fallback: false,
            },
            openai_api_key: {
              configured: false,
              source: "none",
              masked_preview: null,
              storage_protection: null,
              has_env_fallback: false,
            },
          },
          values: {
            tts_volume: 1.0,
            tts_output_device: null,
            tts_enabled_default: true,
            tts_model: "bytedance-seed/seed-tts-3-0",
            tts_voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
            tts_speed: 1.12,
            tts_instructions: null,
            engine: "gemini",
            gemini_model: "gemini-3.6-flash",
            gemini_utility_model: "gemini-4-helium",
            gemini_medium_model: "gemini-4-helium",
            gemini_strong_model: "gemini-4-neon",
            gemini_decision_model: "gemini-decision-2",
            openrouter_model: "qwen/qwen3-vl-30b-a3b-instruct",
            openrouter_utility_model: null,
            openrouter_medium_model: "qwen/qwen3-vl-235b-a22b-instruct",
            openrouter_strong_model: "qwen/qwen3-vl-235b-a22b-instruct",
            openrouter_reasoning_enabled: false,
            openai_model: "gpt-6-luna",
            openai_medium_model: null,
            openai_strong_model: "gpt-6.2-sol",
            agent_model: null,
            default_pacing: "auto",
            default_video_mode: "dual_frame",
            enable_session_log_default: true,
            proactive_commentary_enabled: false,
            show_telemetry: true,
          },
          overridden_fields: ["show_telemetry"],
          presets: { tts_models: [], tts_voices: [], llm_models: { gemini: {}, openrouter: {}, openai: {} } },
        },
      });
    });
    expect(screen.getByText("build_or_update_game_wiki")).toBeInTheDocument();
    expect(screen.getByText("1.42s")).toBeInTheDocument();

    // Expand MatchStateDrawer to verify bootstrap array formatting & OCR source pills.
    fireEvent.click(screen.getByRole("button", { name: /Match Memory/ }));
    expect(screen.getByText("风暴之灵 / 水晶室女")).toBeInTheDocument();
    expect(screen.getByText("[Roster]")).toBeInTheDocument();
    expect(screen.getByText("2450")).toBeInTheDocument();
    expect(screen.getByText("[OCR]")).toBeInTheDocument();

    // Escape in IDLE triggers POST /api/session/cancel.
    act(() => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      );
    });
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(2);
    });
    expect(fetchCalls[1].url).toBe("/api/session/cancel");

    // Clicking "Clear chat" calls POST /api/chat/clear and re-expands ConnectWindowCard.
    fireEvent.click(screen.getByRole("button", { name: "Clear chat" }));
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(3);
      expect(connectTrigger).toHaveAttribute("aria-expanded", "true");
    });
    expect(fetchCalls[2].url).toBe("/api/chat/clear");
  });
});
