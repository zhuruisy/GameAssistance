import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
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
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("renders ConnectWindowCard when idle, persists recent windows in localStorage, switches pacing pills in one click, and starts session", async () => {
    window.localStorage.setItem(
      RECENT_WINDOWS_STORAGE_KEY,
      JSON.stringify(["The Bazaar"]),
    );

    const sources: TestEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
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

    // Recent window chip loaded from localStorage.
    expect(screen.getByRole("button", { name: "The Bazaar" })).toBeInTheDocument();

    // Composer is disabled with friendly helper when idle.
    const composerTextarea = screen.getByLabelText("向陪玩助手看图提问");
    expect(composerTextarea).toBeDisabled();

    // Enter a new window title and switch pacing to "快节奏" in one click.
    const windowInput = screen.getByLabelText("游戏窗口标题关键字");
    fireEvent.change(windowInput, { target: { value: "Dota 2" } });
    fireEvent.click(screen.getByRole("radio", { name: /快节奏/ }));
    fireEvent.click(screen.getByRole("button", { name: "开始观战" }));

    await waitFor(() => {
      expect(fetchCalls).toHaveLength(1);
    });
    expect(fetchCalls[0].url).toBe("/api/session/start");
    expect(fetchCalls[0].body).toMatchObject({
      window_name: "Dota 2",
      pacing: "fast",
      video_mode: "dual_frame",
      enable_tts: true,
      dry_run: false,
    });

    // Session transitioned into active ChatFeed view after startSession resolved.
    expect(
      await screen.findByText("上路有一大波空线，顺路收掉很肥。"),
    ).toBeInTheDocument();
    expect(screen.getByText("[开口前已打断]")).toBeInTheDocument();

    // Saved to localStorage (deduplicated, newest first).
    const storedRecent = JSON.parse(
      window.localStorage.getItem(RECENT_WINDOWS_STORAGE_KEY) ?? "[]",
    );
    expect(storedRecent).toEqual(["Dota 2", "The Bazaar"]);
  });

  it("enforces Chinese IME triple guards on Enter, submits with selected Ask Tier pill without cancelling on typing, and cancels via button & Escape", async () => {
    const sources: TestEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchCalls.push({ url, body });
        if (url.endsWith("/api/session/ask")) {
          return new Response(
            JSON.stringify({
              question_id: 1,
              reply_id: 3,
              frame_sequence: 142,
              tier: "strong",
              cancelled: false,
              text: "先出 BKB 最稳。",
              model: "gemini-4-neon",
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

    const textarea = screen.getByLabelText("向陪玩助手看图提问");
    expect(textarea).toBeEnabled();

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

    // Switch Ask Tier to "教练 Neon" ("strong") in one click, then press clean Enter (> 50ms later).
    fireEvent.click(screen.getByRole("radio", { name: /教练/ }));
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
      url: "/api/session/ask",
      body: { text: "先出BKB还是林肯？", tier: "strong" },
    });

    // Click "■ 闭嘴" button -> triggers POST /api/session/cancel.
    fireEvent.click(screen.getByRole("button", { name: /闭嘴/ }));
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(2);
    });
    expect(fetchCalls[1].url).toBe("/api/session/cancel");

    // Window-level Escape shortcut -> triggers POST /api/session/cancel.
    const escapeEvent = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
    });
    act(() => {
      window.dispatchEvent(escapeEvent);
    });
    await waitFor(() => {
      expect(fetchCalls).toHaveLength(3);
    });
    expect(fetchCalls[2].url).toBe("/api/session/cancel");

    // Escape during IME composition is ignored.
    const composingEscape = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
    });
    Object.defineProperty(composingEscape, "isComposing", { value: true });
    act(() => {
      window.dispatchEvent(composingEscape);
    });
    expect(fetchCalls).toHaveLength(3);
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
    const drawerTrigger = screen.getByRole("button", { name: /局势记忆/ });
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(drawerTrigger);
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/天辉风暴之灵/)).toBeInTheDocument();
    expect(screen.getByText(/对局中:/)).toBeInTheDocument();
    fireEvent.click(drawerTrigger);
    expect(drawerTrigger).toHaveAttribute("aria-expanded", "false");

    // Telemetry toggle flips aria-pressed and reveals model & frame telemetry.
    const telemetryButton = screen.getByRole("button", { name: "显示遥测信息" });
    expect(telemetryButton).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByText("gemini-4-helium")).not.toBeInTheDocument();
    fireEvent.click(telemetryButton);
    expect(telemetryButton).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("gemini-4-helium")).toBeInTheDocument();
    expect(screen.getByText("首字 2.15s")).toBeInTheDocument();

    // Mute toggle calls /api/session/mute and updates aria-pressed to true.
    const muteButton = screen.getByRole("button", { name: "语音静音" });
    expect(muteButton).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(muteButton);
    await waitFor(() => {
      expect(muteButton).toHaveAttribute("aria-pressed", "true");
    });
  });
});
