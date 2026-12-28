import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  calculateReconnectDelayMilliseconds,
  useWatchSession,
  type EventSourceLike,
} from "../useWatchSession";
import {
  ALL_SSE_EVENT_TYPES,
  type ControllerSnapshotPayload,
  type SSEEventType,
  type TypedSSEEnvelope,
} from "../../types/events";

class MockEventSource implements EventSourceLike {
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
    const existing = this.listeners.get(type) ?? new Set();
    existing.add(listener);
    this.listeners.set(type, existing);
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

  emitError(): void {
    this.onerror?.(new Event("error"));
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

function makeIdleSnapshot(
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

describe("useWatchSession", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("computes exponential reconnect backoff capped at 10000ms", () => {
    expect(calculateReconnectDelayMilliseconds(1)).toBe(1000);
    expect(calculateReconnectDelayMilliseconds(2)).toBe(2000);
    expect(calculateReconnectDelayMilliseconds(3)).toBe(4000);
    expect(calculateReconnectDelayMilliseconds(4)).toBe(8000);
    expect(calculateReconnectDelayMilliseconds(5)).toBe(10000);
    expect(calculateReconnectDelayMilliseconds(8)).toBe(10000);
  });

  it("registers all 13 named SSE listeners, streams tool_activity & preemptive user_ask, keeps history across window_closed -> Session #2, exposes sendChat/clearChat, and backs off on reconnect", async () => {
    vi.useFakeTimers();
    const createdSources: MockEventSource[] = [];
    const fetchCalls: Array<{ url: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        fetchCalls.push({
          url,
          body: init?.body ? JSON.parse(String(init.body)) : undefined,
        });
        if (url.endsWith("/api/chat")) {
          return new Response(
            JSON.stringify({
              question_id: 2,
              reply_id: 3,
              mode: "agent",
              origin: "agent_chat",
              frame_sequence: null,
              cancelled: false,
              text: "收到。",
              model: "gemini-4-helium",
              tool_activities: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({ cleared: true, chat_history: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      },
    ) as unknown as typeof fetch;

    const eventSourceFactory = (url: string): EventSourceLike => {
      const source = new MockEventSource(url);
      createdSources.push(source);
      return source;
    };

    const { result, unmount } = renderHook(() =>
      useWatchSession({
        apiBaseUrl: "http://127.0.0.1:8000",
        eventSourceFactory,
        fetchImplementation: mockFetch,
        initialReconnectDelayMilliseconds: 1000,
        maxReconnectDelayMilliseconds: 10000,
      }),
    );

    expect(createdSources).toHaveLength(1);
    const firstSource = createdSources[0];
    expect(firstSource.url).toBe("http://127.0.0.1:8000/api/events");
    expect(result.current.state.connectionState).toBe("connecting");

    // Verify all 18 named SSE event listeners (including reply_phase, overlay_scene & overlay_dismiss) were registered explicitly.
    expect(ALL_SSE_EVENT_TYPES).toHaveLength(18);
    for (const eventType of ALL_SSE_EVENT_TYPES) {
      expect(firstSource.listeners.has(eventType as SSEEventType)).toBe(true);
    }

    // Open connection and hydrate initial idle snapshot.
    act(() => {
      firstSource.emitOpen();
      firstSource.emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: "2026-12-22T20:00:00.000-05:00",
        payload: makeIdleSnapshot(),
      });
    });

    expect(result.current.state.connectionState).toBe("connected");
    expect(result.current.state.hasReceivedSnapshot).toBe(true);
    expect(result.current.state.active).toBe(false);

    // Session #1 starts, streams proactive reply, gets preempted by user_ask, then window_closed.
    act(() => {
      firstSource.emitNamedEvent({
        event_id: 2,
        event_type: "session_status",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: { status: "running", reason: "started" },
      });
      firstSource.emitNamedEvent({
        event_id: 3,
        event_type: "reply_started",
        timestamp_epoch: 1002,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          origin: "proactive",
          question_id: null,
          route: "fast_companion",
          tier: "fast",
          frame_sequence: 10,
          scene_age_at_start_seconds: 0.3,
          media_count: 1,
          used_video_escalation: false,
        },
      });
      firstSource.emitNamedEvent({
        event_id: 4,
        event_type: "reply_delta",
        timestamp_epoch: 1002.1,
        timestamp_iso: null,
        payload: { reply_id: 1, text: "这波" },
      });
      firstSource.emitNamedEvent({
        event_id: 5,
        event_type: "reply_cancelled",
        timestamp_epoch: 1002.2,
        timestamp_iso: null,
        payload: { reply_id: 1, partial_text: "这波" },
      });
      firstSource.emitNamedEvent({
        event_id: 6,
        event_type: "user_message",
        timestamp_epoch: 1002.3,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "买什么过渡装？",
          tier: "medium",
          frame_sequence: 11,
        },
      });
      firstSource.emitNamedEvent({
        event_id: 7,
        event_type: "reply_started",
        timestamp_epoch: 1002.4,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "user_ask",
          question_id: 1,
          route: "tactical_advice",
          tier: "medium",
          frame_sequence: 11,
          scene_age_at_start_seconds: 0.2,
          media_count: 1,
          used_video_escalation: false,
        },
      });
      firstSource.emitNamedEvent({
        event_id: 8,
        event_type: "reply_delta",
        timestamp_epoch: 1002.7,
        timestamp_iso: null,
        payload: { reply_id: 2, text: "先补魔棒和假腿。" },
      });
      firstSource.emitNamedEvent({
        event_id: 9,
        event_type: "reply_completed",
        timestamp_epoch: 1003.0,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "user_ask",
          question_id: 1,
          route: "tactical_advice",
          tier: "medium",
          frame_sequence: 11,
          model: "gemini-4-helium",
          text: "先补魔棒和假腿。",
          media_count: 1,
          used_video_escalation: false,
          llm_ttft_seconds: 0.3,
          llm_total_seconds: 0.6,
          scene_age_at_start_seconds: 0.2,
          scene_to_first_text_seconds: 0.5,
          scene_to_done_seconds: 0.8,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 1000,
            output_tokens: 14,
            reasoning_tokens: 0,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 900,
          },
        },
      });
    });

    expect(result.current.state.active).toBe(true);
    expect(result.current.state.chatMessages).toHaveLength(3);
    expect(result.current.state.chatMessages[0]).toMatchObject({
      itemId: "r-1",
      status: "cancelled",
      text: "这波",
    });
    expect(result.current.state.chatMessages[2]).toMatchObject({
      itemId: "r-2",
      origin: "user_ask",
      status: "completed",
      text: "先补魔棒和假腿。",
    });

    // Window closes -> Session #2 starts on the exact same persistent SSE stream.
    act(() => {
      firstSource.emitNamedEvent({
        event_id: 10,
        event_type: "session_status",
        timestamp_epoch: 1010,
        timestamp_iso: null,
        payload: { status: "stopped", reason: "window_closed" },
      });
    });
    expect(result.current.state.active).toBe(false);
    expect(result.current.state.activityPulse).toBe(
      "Game window closed — watch ended automatically",
    );

    act(() => {
      firstSource.emitNamedEvent({
        event_id: 11,
        event_type: "session_status",
        timestamp_epoch: 1015,
        timestamp_iso: null,
        payload: { status: "running", reason: "started" },
      });
    });
    expect(result.current.state.active).toBe(true);
    expect(result.current.state.chatMessages).toHaveLength(3);

    // sendChat & clearChat actions work directly against /api/chat and /api/chat/clear.
    await act(async () => {
      await result.current.actions.sendChat({ text: "复盘一下刚才那波", mode: "agent" });
    });
    expect(fetchCalls[0]).toEqual({
      url: "http://127.0.0.1:8000/api/chat",
      body: { text: "复盘一下刚才那波", mode: "agent" },
    });

    await act(async () => {
      await result.current.actions.clearChat();
    });
    expect(fetchCalls[1].url).toBe("http://127.0.0.1:8000/api/chat/clear");
    expect(result.current.state.chatMessages).toHaveLength(0);

    // Simulate backend restart -> exponential backoff 1000ms -> 2000ms -> reconnect succeeds.
    act(() => {
      firstSource.emitError();
    });
    expect(firstSource.closed).toBe(true);
    expect(result.current.state.connectionState).toBe("reconnecting");
    expect(result.current.state.reconnectAttempt).toBe(1);

    act(() => {
      vi.advanceTimersByTime(999);
    });
    expect(createdSources).toHaveLength(1);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(createdSources).toHaveLength(2);
    const secondSource = createdSources[1];

    // Second attempt fails -> waits 2000ms before creating third EventSource.
    act(() => {
      secondSource.emitError();
    });
    expect(secondSource.closed).toBe(true);
    expect(result.current.state.reconnectAttempt).toBe(2);

    act(() => {
      vi.advanceTimersByTime(1999);
    });
    expect(createdSources).toHaveLength(2);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(createdSources).toHaveLength(3);
    const thirdSource = createdSources[2];

    act(() => {
      thirdSource.emitOpen();
      thirdSource.emitNamedEvent({
        event_id: 12,
        event_type: "snapshot",
        timestamp_epoch: 1020,
        timestamp_iso: null,
        payload: makeIdleSnapshot({ active: true, status: "running", session_id: 2 }),
      });
    });
    expect(result.current.state.connectionState).toBe("connected");
    expect(result.current.state.reconnectAttempt).toBe(0);
    expect(result.current.state.sessionId).toBe(2);

    unmount();
    expect(thirdSource.closed).toBe(true);
  });
});
