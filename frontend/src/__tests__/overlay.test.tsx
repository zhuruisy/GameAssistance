import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { I18nProvider } from "../i18n";
import { enMessages } from "../i18n/en";
import { zhCNMessages } from "../i18n/zhCN";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
  type WatchSessionState,
} from "../lib/sessionReducer";
import { isOverlayWindowUrl } from "../lib/tauriDesktop";
import { OverlayApp } from "../overlay/OverlayApp";
import {
  DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  deriveOverlayHudState,
} from "../overlay/overlayState";

function makeActiveWatchingState(
  overrides: Partial<WatchSessionState> = {},
): WatchSessionState {
  const base = createInitialWatchSessionState();
  return {
    ...base,
    connectionState: "connected",
    hasReceivedSnapshot: true,
    active: true,
    status: "running",
    sessionId: 1,
    targetLabel: "Dota 2",
    targetHwnd: 54321,
    gameSlug: "dota-2",
    ...overrides,
  };
}

describe("Smart Overlay Phase A (URL routing, 4-state HUD & 15s auto-fade)", () => {
  it("detects overlay mode strictly from ?window=overlay", () => {
    expect(isOverlayWindowUrl("?window=overlay")).toBe(true);
    expect(isOverlayWindowUrl("?foo=bar&window=overlay")).toBe(true);
    expect(isOverlayWindowUrl("?window=main")).toBe(false);
    expect(isOverlayWindowUrl("")).toBe(false);
  });

  it("exposes matching bilingual overlay.* i18n keys", () => {
    const enOverlayKeys = Object.keys(enMessages)
      .filter((key) => key.startsWith("overlay."))
      .sort();
    const zhOverlayKeys = Object.keys(zhCNMessages)
      .filter((key) => key.startsWith("overlay."))
      .sort();
    expect(enOverlayKeys.length).toBeGreaterThanOrEqual(8);
    expect(zhOverlayKeys).toEqual(enOverlayKeys);
  });

  it("transitions cleanly: hidden -> idle -> recording -> thinking (tool) -> card (TTS hold -> 15s fade) -> overlay_dismiss", () => {
    expect(DEFAULT_OVERLAY_AUTO_FADE_SECONDS).toBe(15);

    // 1. Inactive watch session hides the overlay completely.
    const hiddenHud = deriveOverlayHudState(createInitialWatchSessionState(), {
      nowEpochSeconds: 1000,
    });
    expect(hiddenHud.mode).toBe("hidden");

    // 2. Active session with no recent turn shows subtle idle presence badge.
    let state = makeActiveWatchingState();
    expect(
      deriveOverlayHudState(state, { nowEpochSeconds: 1000 }).mode,
    ).toBe("idle");

    // 3. PTT recording lights up recording pill with elapsed timer.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 2,
        event_type: "voice_status",
        timestamp_epoch: 1002,
        timestamp_iso: null,
        payload: {
          state: "recording",
          trigger_mode: "hold",
          input_device: "USB Mic",
          started_at_epoch: 1000,
          duration_seconds: null,
          rms_level: 0.25,
          last_transcript: null,
          last_stt_latency_seconds: null,
          last_stt_model: null,
          error_message: null,
        },
      },
    });
    const recordingHud = deriveOverlayHudState(state, {
      nowEpochSeconds: 1002.4,
    });
    expect(recordingHud.mode).toBe("recording");
    expect(recordingHud.recordingElapsedSeconds).toBeCloseTo(2.4, 2);

    // 4. Key release enters transcribing -> thinking immediately.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "voice_status",
        timestamp_epoch: 1003,
        timestamp_iso: null,
        payload: {
          state: "transcribing",
          trigger_mode: "hold",
          input_device: "USB Mic",
          started_at_epoch: null,
          duration_seconds: 2.5,
          rms_level: 0.1,
          last_transcript: "下一件出什么装备？",
          last_stt_latency_seconds: null,
          last_stt_model: null,
          error_message: null,
        },
      },
    });
    expect(
      deriveOverlayHudState(state, { nowEpochSeconds: 1003.2 }).mode,
    ).toBe("thinking");

    // 5. User question + reply_started (no text yet) + running tool stays in thinking.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 4,
        event_type: "voice_status",
        timestamp_epoch: 1003.4,
        timestamp_iso: null,
        payload: {
          state: "idle",
          trigger_mode: "hold",
          input_device: "USB Mic",
          started_at_epoch: null,
          duration_seconds: 2.5,
          rms_level: 0,
          last_transcript: "下一件出什么装备？",
          last_stt_latency_seconds: 0.4,
          last_stt_model: "gemini-3.5-transcribe",
          error_message: null,
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 5,
        event_type: "user_message",
        timestamp_epoch: 1003.5,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "下一件出什么装备？",
          tier: "agent",
          frame_sequence: 120,
          input_source: "voice",
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 6,
        event_type: "reply_started",
        timestamp_epoch: 1003.6,
        timestamp_iso: null,
        payload: {
          reply_id: 10,
          origin: "agent_chat",
          question_id: 1,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 120,
          scene_age_at_start_seconds: 0.2,
          media_count: 1,
          used_video_escalation: false,
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 7,
        event_type: "tool_activity",
        timestamp_epoch: 1003.8,
        timestamp_iso: null,
        payload: {
          reply_id: 10,
          question_id: 1,
          call_id: "call-1",
          tool_name: "web_search_game_info",
          status: "started",
          arguments_summary: 'query="Dota 2 PA item build"',
          result_summary: null,
          latency_seconds: null,
        },
      },
    });
    const thinkingToolHud = deriveOverlayHudState(state, {
      nowEpochSeconds: 1004.0,
    });
    expect(thinkingToolHud.mode).toBe("thinking");
    expect(thinkingToolHud.activeTool?.tool_name).toBe("web_search_game_info");
    expect(thinkingToolHud.questionText).toBe("下一件出什么装备？");

    // 6. Reply completes with TTS still speaking -> holds card open without expiring.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 8,
        event_type: "reply_completed",
        timestamp_epoch: 1005.0,
        timestamp_iso: null,
        payload: {
          reply_id: 10,
          origin: "agent_chat",
          question_id: 1,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 120,
          model: "gemini-4-helium",
          text: "先出黑皇杖，防对面硬控。",
          media_count: 1,
          used_video_escalation: false,
          llm_ttft_seconds: 0.9,
          llm_total_seconds: 1.4,
          scene_age_at_start_seconds: 0.2,
          scene_to_first_text_seconds: 1.1,
          scene_to_done_seconds: 1.6,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 100,
            output_tokens: 20,
            reasoning_tokens: 0,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 0,
          },
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "apply_tts_status",
      payload: {
        enabled: true,
        status_reason: "active",
        muted: false,
        model: "seed-tts",
        voice: "default",
        speed: 1.12,
        stats: {
          sentences_enqueued: 1,
          sentences_synthesized: 1,
          sentences_cancelled: 0,
          interrupts_count: 0,
          errors_count: 0,
          bytes_played: 1024,
          last_ttfa_seconds: 0.4,
          is_speaking: true,
          is_muted: false,
        },
      },
    });
    const speakingHud = deriveOverlayHudState(state, {
      nowEpochSeconds: 1030,
    });
    expect(speakingHud.mode).toBe("card");
    expect(speakingHud.isSpeaking).toBe(true);

    // 7. Once TTS finishes, card lingers through 15s countdown then returns to idle.
    state = watchSessionReducer(state, {
      type: "apply_tts_status",
      payload: {
        ...state.tts,
        stats: state.tts.stats ? { ...state.tts.stats, is_speaking: false } : null,
      },
    });
    const lingeringHud = deriveOverlayHudState(state, {
      nowEpochSeconds: 1010,
    });
    expect(lingeringHud.mode).toBe("card");
    expect(lingeringHud.remainingFadeSeconds).toBeLessThanOrEqual(15);
    expect(lingeringHud.remainingFadeSeconds).toBeGreaterThan(0);

    const fadedHud = deriveOverlayHudState(state, {
      nowEpochSeconds: 1021,
    });
    expect(fadedHud.mode).toBe("idle");

    // 8. Instant Cancel hotkey (overlay_dismiss SSE) collapses lingering card immediately.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 9,
        event_type: "overlay_dismiss",
        timestamp_epoch: 1008,
        timestamp_iso: null,
        payload: { reason: "hotkey_cancel" },
      },
    });
    expect(
      deriveOverlayHudState(state, { nowEpochSeconds: 1008.1 }).mode,
    ).toBe("idle");
  });

  it("renders idle presence badge, recording pill, thinking tool pill, and answer card", async () => {
    const baseState = makeActiveWatchingState();
    const { rerender } = render(
      <I18nProvider syncedLanguage="en">
        <OverlayApp state={baseState} nowEpochSeconds={1000} />
      </I18nProvider>,
    );
    expect(screen.getByTestId("overlay-idle-badge")).toBeInTheDocument();
    expect(screen.getByText("Watching")).toBeInTheDocument();

    const recordingState = watchSessionReducer(baseState, {
      type: "apply_voice_status",
      payload: {
        state: "recording",
        trigger_mode: "hold",
        input_device: null,
        started_at_epoch: 998.5,
        duration_seconds: null,
        rms_level: 0.2,
        last_transcript: null,
        last_stt_latency_seconds: null,
        last_stt_model: null,
        error_message: null,
      },
    });
    rerender(
      <I18nProvider syncedLanguage="en">
        <OverlayApp state={recordingState} nowEpochSeconds={1000} />
      </I18nProvider>,
    );
    expect(
      await screen.findByTestId("overlay-recording-pill"),
    ).toBeInTheDocument();
    expect(screen.getByText("Listening...")).toBeInTheDocument();

    let thinkingState = watchSessionReducer(baseState, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "reply_started",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "agent_chat",
          question_id: null,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 50,
          scene_age_at_start_seconds: 0.1,
          media_count: 1,
          used_video_escalation: false,
        },
      },
    });
    thinkingState = watchSessionReducer(thinkingState, {
      type: "sse_event",
      envelope: {
        event_id: 4,
        event_type: "tool_activity",
        timestamp_epoch: 1000.2,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          question_id: null,
          call_id: "call-search",
          tool_name: "web_search_game_info",
          status: "started",
          arguments_summary: 'query="The Bazaar meta"',
          result_summary: null,
          latency_seconds: null,
        },
      },
    });
    rerender(
      <I18nProvider syncedLanguage="en">
        <OverlayApp state={thinkingState} nowEpochSeconds={1000.5} />
      </I18nProvider>,
    );
    expect(
      await screen.findByTestId("overlay-thinking-pill"),
    ).toBeInTheDocument();
    expect(screen.getByText("Web Search Game Info")).toBeInTheDocument();

    const completedState = watchSessionReducer(thinkingState, {
      type: "sse_event",
      envelope: {
        event_id: 5,
        event_type: "reply_completed",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "agent_chat",
          question_id: null,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 50,
          model: "gemini-4-helium",
          text: "Pick Black King Bar next.",
          media_count: 1,
          used_video_escalation: false,
          llm_ttft_seconds: 0.6,
          llm_total_seconds: 1.0,
          scene_age_at_start_seconds: 0.1,
          scene_to_first_text_seconds: 0.7,
          scene_to_done_seconds: 1.1,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 50,
            output_tokens: 10,
            reasoning_tokens: 0,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 0,
          },
        },
      },
    });
    rerender(
      <I18nProvider syncedLanguage="en">
        <OverlayApp state={completedState} nowEpochSeconds={1004} />
      </I18nProvider>,
    );
    expect(
      await screen.findByTestId("overlay-answer-card"),
    ).toBeInTheDocument();
    expect(screen.getByText("Pick Black King Bar next.")).toBeInTheDocument();
  });
});
