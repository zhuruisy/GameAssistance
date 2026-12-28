import { describe, expect, it } from "vitest";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
} from "../sessionReducer";
import type {
  ControllerSnapshotPayload,
  DecisionEventPayload,
  TypedSSEEnvelope,
} from "../../types/events";

function makeSnapshotPayload(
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

function makeDecisionPayload(
  overrides: Partial<DecisionEventPayload> = {},
): DecisionEventPayload {
  return {
    frame_sequence: 18,
    effective_route: "none_silent",
    route_reason: "decision_silent",
    frame_age_at_decision_seconds: 0.45,
    context_notes_markdown: "- 第 1 天商店",
    outcome: {
      gameplay_active: true,
      gameplay_active_confidence: 0.98,
      notable_event: false,
      notable_event_confidence: 0.85,
      needs_state_update: false,
      needs_state_update_confidence: 0.2,
      requested_route: "none_silent",
      requested_route_confidence: 0.9,
      route_probabilities: {
        none_silent: 0.9,
        fast_companion: 0.06,
        tactical_advice: 0.03,
        strong_advice: 0.01,
      },
      cumulative_confidence: {
        strong_advice: 0.01,
        tactical_advice: 0.04,
        fast_companion: 0.1,
      },
      needs_video: false,
      needs_video_confidence: 0.12,
      latency_seconds: 0.51,
      input_tokens: 610,
      image_tokens: 527,
      used_decision_api: true,
    },
    ...overrides,
  };
}

describe("watchSessionReducer", () => {
  it("hydrates structured chat_history from snapshot and falls back to recent_turns when empty", () => {
    const initialState = createInitialWatchSessionState();
    const activeSnapshot = makeSnapshotPayload({
      active: true,
      status: "running",
      session_id: 4,
      target_label: "Dota 2",
      game_slug: "dota-2",
      pacing_mode: "fast",
      engine: "gemini",
      models: { fast: "gemini-3.5-flash", strong: "gemini-4-neon" },
      last_event_id: 25,
      tts: {
        enabled: true,
        status_reason: "active",
        muted: false,
        model: "bytedance-seed/seed-tts-3-0",
        voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
        speed: 1.12,
        stats: {
          sentences_enqueued: 2,
          sentences_synthesized: 2,
          sentences_cancelled: 0,
          interrupts_count: 0,
          errors_count: 0,
          bytes_played: 32000,
          last_ttfa_seconds: 0.49,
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
        ticks_completed: 5,
        ticks_skipped: 2,
        motion_ticks_skipped: 1,
        decisions_made: 5,
        replies_completed: 1,
        replies_cancelled: 1,
        routes_downgraded: 0,
        video_escalations: 0,
        state_updates_completed: 1,
        errors_count: 0,
        last_frame_sequence: 42,
        last_reply_age_seconds: 8.5,
        last_decision: null,
        recent_turns: [
          { role: "user", text: "先出 BKB 还是分身？" },
          { role: "assistant", text: "优先 BKB 稳很多。" },
        ],
        match_state: {
          game_slug: "dota-2",
          max_notes_chars: 260,
          structured_fields: {
            gameplay_active: {
              value: true,
              label: "Gameplay Active",
              source: "decision",
              priority: 2,
              frame_sequence: 42,
              confidence: 0.99,
              updated_at_epoch: 1766430010,
              updated_at_iso: "2026-12-22T20:00:10-05:00",
              age_seconds: 2,
              has_previous_value: false,
              previous_value: null,
            },
          },
          notes: {
            markdown: "- 天辉风暴之灵，中期刷钱\n- 核心装：紫苑",
            frame_sequence: 40,
            updated_at_epoch: 1766430008,
            updated_at_iso: "2026-12-22T20:00:08-05:00",
            age_seconds: 4,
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
          route: "fast_companion",
          tier: "fast",
          frame_sequence: 38,
          text: "这波反杀",
          status: "cancelled",
          model: null,
          used_video_escalation: false,
          scene_to_first_text_seconds: null,
          llm_total_seconds: null,
          timestamp_epoch: 1766430005,
          timestamp_iso: "2026-12-22T20:00:05.000-05:00",
        },
        {
          item_id: "q-1",
          kind: "user",
          question_id: 1,
          text: "先出 BKB 还是分身？",
          tier: "strong",
          frame_sequence: 42,
          timestamp_epoch: 1766430009,
          timestamp_iso: "2026-12-22T20:00:09.000-05:00",
        },
        {
          item_id: "r-2",
          kind: "assistant",
          reply_id: 2,
          origin: "user_ask",
          question_id: 1,
          route: "strong_advice",
          tier: "strong",
          frame_sequence: 42,
          text: "优先 BKB 稳很多。",
          status: "completed",
          model: "gemini-4-neon",
          used_video_escalation: false,
          scene_to_first_text_seconds: 2.34,
          llm_total_seconds: 3.12,
          timestamp_epoch: 1766430010,
          timestamp_iso: "2026-12-22T20:00:10.000-05:00",
        },
      ],
    });

    const hydrated = watchSessionReducer(initialState, {
      type: "sse_event",
      envelope: {
        event_id: 25,
        event_type: "snapshot",
        timestamp_epoch: 1766430012,
        timestamp_iso: "2026-12-22T20:00:12.000-05:00",
        payload: activeSnapshot,
      },
    });

    expect(hydrated.hasReceivedSnapshot).toBe(true);
    expect(hydrated.active).toBe(true);
    expect(hydrated.gameSlug).toBe("dota-2");
    expect(hydrated.pacingMode).toBe("fast");
    expect(hydrated.notesMarkdown).toContain("天辉风暴之灵");
    expect(hydrated.lastStateUpdateFrame).toBe(40);
    expect(hydrated.chatMessages).toHaveLength(3);
    expect(hydrated.chatMessages[0]).toMatchObject({
      itemId: "r-1",
      kind: "assistant",
      status: "cancelled",
      text: "这波反杀",
    });
    expect(hydrated.chatMessages[2]).toMatchObject({
      itemId: "r-2",
      origin: "user_ask",
      questionId: 1,
      status: "completed",
      model: "gemini-4-neon",
    });
    expect(hydrated.isReplyStreaming).toBe(false);

    // Fallback to session.recent_turns when chat_history is empty.
    const fallbackSnapshot = makeSnapshotPayload({
      ...activeSnapshot,
      session_id: 5,
      chat_history: [],
    });
    const fallbackHydrated = watchSessionReducer(createInitialWatchSessionState(), {
      type: "apply_snapshot",
      payload: fallbackSnapshot,
    });
    expect(fallbackHydrated.chatMessages).toHaveLength(2);
    expect(fallbackHydrated.chatMessages[0]).toMatchObject({
      kind: "user",
      text: "先出 BKB 还是分身？",
    });
    expect(fallbackHydrated.chatMessages[1]).toMatchObject({
      kind: "assistant",
      text: "优先 BKB 稳很多。",
    });
  });

  it("handles tick_skipped and decision updates in activityPulse without adding chat messages", () => {
    let state = createInitialWatchSessionState();

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 2,
        event_type: "tick_skipped",
        timestamp_epoch: 1766430001,
        timestamp_iso: null,
        payload: { reason: "low_motion", frame_sequence: 12 },
      },
    });
    expect(state.chatMessages).toHaveLength(0);
    expect(state.activityPulse).toContain("Scene still");
    expect(state.lastFrameSequence).toBe(12);

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "decision",
        timestamp_epoch: 1766430002,
        timestamp_iso: null,
        payload: makeDecisionPayload({
          frame_sequence: 18,
          effective_route: "none_silent",
        }),
      },
    });
    expect(state.chatMessages).toHaveLength(0);
    expect(state.lastFrameSequence).toBe(18);
    expect(state.activityPulse).toBe("Watching · staying quiet (#18)");
    expect(state.lastDecision?.outcome.gameplay_active).toBe(true);
  });

  it("streams proactive reply, handles preemptive cancellation + user ask, state_updated, tts_status, and errors", () => {
    const envelopes: TypedSSEEnvelope[] = [
      {
        event_id: 10,
        event_type: "reply_started",
        timestamp_epoch: 100,
        timestamp_iso: null,
        payload: {
          reply_id: 1,
          origin: "proactive",
          question_id: null,
          route: "fast_companion",
          tier: "fast",
          frame_sequence: 20,
          scene_age_at_start_seconds: 0.6,
          media_count: 1,
          used_video_escalation: false,
        },
      },
      {
        event_id: 11,
        event_type: "reply_delta",
        timestamp_epoch: 100.2,
        timestamp_iso: null,
        payload: { reply_id: 1, text: "哇这波操作" },
      },
      {
        event_id: 12,
        event_type: "reply_cancelled",
        timestamp_epoch: 100.4,
        timestamp_iso: null,
        payload: { reply_id: 1, partial_text: "哇这波操作" },
      },
      {
        event_id: 13,
        event_type: "user_message",
        timestamp_epoch: 100.5,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "蓝鸟值得买吗？",
          tier: "medium",
          frame_sequence: 21,
        },
      },
      {
        event_id: 14,
        event_type: "reply_started",
        timestamp_epoch: 100.6,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "user_ask",
          question_id: 1,
          route: "tactical_advice",
          tier: "medium",
          frame_sequence: 21,
          scene_age_at_start_seconds: 0.2,
          media_count: 1,
          used_video_escalation: false,
        },
      },
      {
        event_id: 15,
        event_type: "reply_delta",
        timestamp_epoch: 101.0,
        timestamp_iso: null,
        payload: { reply_id: 2, text: "2 金拿下" },
      },
      {
        event_id: 16,
        event_type: "reply_delta",
        timestamp_epoch: 101.2,
        timestamp_iso: null,
        payload: { reply_id: 2, text: "非常赚！" },
      },
      {
        event_id: 17,
        event_type: "reply_completed",
        timestamp_epoch: 101.5,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "user_ask",
          question_id: 1,
          route: "tactical_advice",
          tier: "medium",
          frame_sequence: 21,
          model: "gemini-4-helium",
          text: "2 金拿下非常赚！",
          media_count: 1,
          used_video_escalation: false,
          llm_ttft_seconds: 0.4,
          llm_total_seconds: 0.9,
          scene_age_at_start_seconds: 0.2,
          scene_to_first_text_seconds: 0.6,
          scene_to_done_seconds: 1.1,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 1200,
            output_tokens: 18,
            reasoning_tokens: 4,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 1100,
          },
        },
      },
      {
        event_id: 18,
        event_type: "state_updated",
        timestamp_epoch: 102.0,
        timestamp_iso: "2026-12-22T20:01:42.000-05:00",
        payload: {
          frame_sequence: 21,
          notes_markdown: "- 商店：已入手蓝鸟",
          markdown_path: "games/the-bazaar/current_state.md",
          latency_seconds: 1.1,
          input_tokens: 900,
          output_tokens: 40,
        },
      },
      {
        event_id: 19,
        event_type: "tts_status",
        timestamp_epoch: 102.1,
        timestamp_iso: null,
        payload: {
          enabled: true,
          status_reason: "active",
          muted: true,
          model: "bytedance-seed/seed-tts-3-0",
          voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
          speed: 1.12,
          stats: null,
        },
      },
      {
        event_id: 20,
        event_type: "session_error",
        timestamp_epoch: 102.5,
        timestamp_iso: "2026-12-22T20:01:42.500-05:00",
        payload: {
          stage: "tts",
          message: "TTS transient timeout",
          recoverable: true,
        },
      },
    ];

    let state = createInitialWatchSessionState();
    for (const envelope of envelopes) {
      state = watchSessionReducer(state, { type: "sse_event", envelope });
    }

    expect(state.chatMessages).toHaveLength(3);
    expect(state.chatMessages[0]).toMatchObject({
      itemId: "r-1",
      kind: "assistant",
      status: "cancelled",
      text: "哇这波操作",
    });
    expect(state.chatMessages[1]).toMatchObject({
      itemId: "q-1",
      kind: "user",
      text: "蓝鸟值得买吗？",
      tier: "medium",
      frameSequence: 21,
    });
    expect(state.chatMessages[2]).toMatchObject({
      itemId: "r-2",
      kind: "assistant",
      origin: "user_ask",
      questionId: 1,
      status: "completed",
      text: "2 金拿下非常赚！",
      model: "gemini-4-helium",
      sceneToFirstTextSeconds: 0.6,
    });
    expect(state.isReplyStreaming).toBe(false);
    expect(state.activeReplyId).toBeNull();
    expect(state.notesMarkdown).toBe("- 商店：已入手蓝鸟");
    expect(state.lastStateUpdateFrame).toBe(21);
    expect(state.tts.muted).toBe(true);
    expect(state.lastError).toMatchObject({
      stage: "tts",
      message: "TTS transient timeout",
      recoverable: true,
    });

    const dismissed = watchSessionReducer(state, { type: "dismiss_error" });
    expect(dismissed.lastError).toBeNull();
  });

  it("keeps chatMessages continuous across window_closed -> Session #2 start while resetting match state, and clears via clear_chat", () => {
    let state = createInitialWatchSessionState();
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 1,
        event_type: "user_message",
        timestamp_epoch: 100,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "第一局问题",
          tier: "fast",
          frame_sequence: 5,
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 2,
        event_type: "state_updated",
        timestamp_epoch: 101,
        timestamp_iso: null,
        payload: {
          frame_sequence: 5,
          notes_markdown: "- 第一局局势笔记",
          markdown_path: "games/dota-2/current_state.md",
          latency_seconds: 0.9,
          input_tokens: 400,
          output_tokens: 20,
        },
      },
    });
    expect(state.chatMessages).toHaveLength(1);
    expect(state.notesMarkdown).toBe("- 第一局局势笔记");

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "session_status",
        timestamp_epoch: 105,
        timestamp_iso: null,
        payload: { status: "stopped", reason: "window_closed" },
      },
    });
    expect(state.active).toBe(false);
    expect(state.status).toBe("stopped");
    expect(state.activityPulse).toBe("Game window closed — watch ended automatically");
    expect(state.chatMessages).toHaveLength(1);

    // Session #2 starts on the same persistent stream -> match state resets, chat history persists.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 4,
        event_type: "session_status",
        timestamp_epoch: 110,
        timestamp_iso: null,
        payload: { status: "running", reason: "started" },
      },
    });
    expect(state.active).toBe(true);
    expect(state.status).toBe("running");
    expect(state.chatMessages).toHaveLength(1);
    expect(state.notesMarkdown).toBe("");
    expect(state.matchState).toBeNull();
    expect(state.lastFrameSequence).toBeNull();

    // Explicit clear_chat empties controller-lifetime history cleanly.
    state = watchSessionReducer(state, { type: "clear_chat" });
    expect(state.chatMessages).toHaveLength(0);
    expect(state.isReplyStreaming).toBe(false);
  });

  it("streams IDLE agent_chat with tool_activity pills, preserves streaming across control_watch_session start, hydrates F5 idle tool history, and syncs bootstrap/ocr match_state", () => {
    let state = createInitialWatchSessionState();

    // F5 refresh in IDLE restores persisted chat_history including tool_activities.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeSnapshotPayload({
          active: false,
          status: "idle",
          agent_backend: "langchain",
          chat_history: [
            {
              item_id: "q-1",
              kind: "user",
              question_id: 1,
              text: "帮我查一下新版本装备",
              tier: "agent",
              frame_sequence: null,
              timestamp_epoch: 990,
              timestamp_iso: null,
            },
            {
              item_id: "r-1",
              kind: "assistant",
              reply_id: 1,
              origin: "agent_chat",
              question_id: 1,
              route: "tactical_advice",
              tier: "agent",
              frame_sequence: 0,
              text: "已经帮你查完。",
              status: "completed",
              model: "gemini-4-helium",
              used_video_escalation: false,
              scene_to_first_text_seconds: null,
              llm_total_seconds: 1.5,
              tool_activities: [
                {
                  call_id: "call-prev-1",
                  tool_name: "web_search_game_info",
                  status: "completed",
                  arguments_summary: "Dota 2 新版本装备",
                  result_summary: "找到 3 条来源",
                  latency_seconds: 0.92,
                },
              ],
              timestamp_epoch: 991,
              timestamp_iso: null,
            },
          ],
        }),
      },
    });
    expect(state.agentBackend).toBe("langchain");
    expect(state.chatMessages).toHaveLength(2);
    expect(state.chatMessages[1]).toMatchObject({
      itemId: "r-1",
      origin: "agent_chat",
      toolActivities: [
        expect.objectContaining({
          call_id: "call-prev-1",
          tool_name: "web_search_game_info",
          status: "completed",
        }),
      ],
    });

    // Next agent_chat turn starts in IDLE and calls control_watch_session(start) mid-turn.
    const liveEnvelopes: TypedSSEEnvelope[] = [
      {
        event_id: 2,
        event_type: "user_message",
        timestamp_epoch: 1005,
        timestamp_iso: null,
        payload: {
          question_id: 2,
          text: "连上 Dota 2 开始观战",
          tier: "agent",
          frame_sequence: null,
        },
      },
      {
        event_id: 3,
        event_type: "reply_started",
        timestamp_epoch: 1005.1,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "agent_chat",
          question_id: 2,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 0,
          scene_age_at_start_seconds: null,
          media_count: 0,
          used_video_escalation: false,
        },
      },
      {
        event_id: 4,
        event_type: "tool_activity",
        timestamp_epoch: 1005.2,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          question_id: 2,
          call_id: "call-start-1",
          tool_name: "control_watch_session",
          status: "started",
          arguments_summary: "action=start, window_name=Dota 2",
          result_summary: null,
          latency_seconds: null,
        },
      },
      {
        event_id: 5,
        event_type: "session_status",
        timestamp_epoch: 1005.5,
        timestamp_iso: null,
        payload: { status: "running", reason: "started" },
      },
      {
        event_id: 6,
        event_type: "tool_activity",
        timestamp_epoch: 1005.8,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          question_id: 2,
          call_id: "call-start-1",
          tool_name: "control_watch_session",
          status: "completed",
          arguments_summary: "action=start, window_name=Dota 2",
          result_summary: "已连接到 Dota 2",
          latency_seconds: 0.6,
        },
      },
      {
        event_id: 7,
        event_type: "reply_delta",
        timestamp_epoch: 1006.0,
        timestamp_iso: null,
        payload: { reply_id: 2, text: "已连上 Dota 2，开看！" },
      },
      {
        event_id: 8,
        event_type: "reply_completed",
        timestamp_epoch: 1006.2,
        timestamp_iso: null,
        payload: {
          reply_id: 2,
          origin: "agent_chat",
          question_id: 2,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 0,
          model: "gemini-4-helium",
          text: "已连上 Dota 2，开看！",
          media_count: 0,
          used_video_escalation: false,
          llm_ttft_seconds: 0.2,
          llm_total_seconds: 1.1,
          scene_age_at_start_seconds: null,
          scene_to_first_text_seconds: null,
          scene_to_done_seconds: null,
          context_notes_markdown: "",
          tokens: {
            input_tokens: 400,
            output_tokens: 12,
            reasoning_tokens: 0,
            cached_tokens: 0,
            cache_write_tokens: 0,
            image_tokens: 0,
          },
        },
      },
    ];

    for (const envelope of liveEnvelopes) {
      state = watchSessionReducer(state, { type: "sse_event", envelope });
      if (envelope.event_id === 5) {
        // Mid-turn session_status(started) must keep the agent turn streaming & messages intact.
        expect(state.active).toBe(true);
        expect(state.isReplyStreaming).toBe(true);
        expect(state.activeReplyId).toBe(2);
      }
    }

    expect(state.chatMessages).toHaveLength(4);
    expect(state.lastFrameSequence).toBeNull();
    expect(state.chatMessages[3]).toMatchObject({
      itemId: "r-2",
      origin: "agent_chat",
      status: "completed",
      text: "已连上 Dota 2，开看！",
      toolActivities: [
        {
          call_id: "call-start-1",
          tool_name: "control_watch_session",
          status: "completed",
          result_summary: "已连接到 Dota 2",
          latency_seconds: 0.6,
        },
      ],
    });

    // state_updated with full match_state hydrates bootstrap & ocr structured_fields directly.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 9,
        event_type: "state_updated",
        timestamp_epoch: 1010,
        timestamp_iso: null,
        payload: {
          frame_sequence: 15,
          notes_markdown: "- 开局对线期",
          markdown_path: "games/dota-2/current_state.md",
          latency_seconds: 1.2,
          input_tokens: 700,
          output_tokens: 55,
          match_state: {
            game_slug: "dota-2",
            max_notes_chars: 260,
            structured_fields: {
              allied_heroes: {
                value: ["风暴之灵", "水晶室女"],
                label: "我方阵容",
                source: "bootstrap",
                priority: 4,
                frame_sequence: 15,
                confidence: 0.98,
                updated_at_epoch: 1010,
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
                frame_sequence: 15,
                confidence: 0.99,
                updated_at_epoch: 1010,
                updated_at_iso: null,
                age_seconds: 0,
                has_previous_value: false,
                previous_value: null,
              },
            },
            notes: {
              markdown: "- 开局对线期",
              frame_sequence: 15,
              updated_at_epoch: 1010,
              updated_at_iso: null,
              age_seconds: 0,
            },
          },
        },
      },
    });

    expect(state.matchState?.structured_fields.allied_heroes.source).toBe(
      "bootstrap",
    );
    expect(state.matchState?.structured_fields.gold.value).toBe(2450);
    expect(state.lastStateUpdateFrame).toBe(15);
  });

  it("tracks voice_status SSE transitions and tags voice user_message inputSource", () => {
    let state = createInitialWatchSessionState();
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 10,
        event_type: "voice_status",
        timestamp_epoch: 1020,
        timestamp_iso: null,
        payload: {
          state: "recording",
          trigger_mode: "hold",
          input_device: "USB Gaming Mic",
          started_at_epoch: 1020,
          duration_seconds: null,
          rms_level: null,
          last_transcript: null,
          last_stt_latency_seconds: null,
          last_stt_model: null,
          error_message: null,
        },
      },
    });
    expect(state.voice.state).toBe("recording");
    expect(state.activityPulse).toContain("Listening");

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 11,
        event_type: "voice_status",
        timestamp_epoch: 1022,
        timestamp_iso: null,
        payload: {
          state: "transcribing",
          trigger_mode: "hold",
          input_device: "USB Gaming Mic",
          started_at_epoch: null,
          duration_seconds: 2.1,
          rms_level: 0.14,
          last_transcript: null,
          last_stt_latency_seconds: null,
          last_stt_model: null,
          error_message: null,
        },
      },
    });
    expect(state.voice.state).toBe("transcribing");
    expect(state.activityPulse).toContain("Transcribing");

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 12,
        event_type: "user_message",
        timestamp_epoch: 1023,
        timestamp_iso: null,
        payload: {
          question_id: 88,
          text: "对面幽鬼出 BKB 了吗？",
          tier: "medium",
          frame_sequence: 120,
          input_source: "voice",
        },
      },
    });
    expect(state.chatMessages).toHaveLength(1);
    expect(state.chatMessages[0]).toMatchObject({
      kind: "user",
      questionId: 88,
      inputSource: "voice",
      text: "对面幽鬼出 BKB 了吗？",
    });
  });

  it("tracks target_hwnd from snapshot and updates lastOverlayDismissEpoch on overlay_dismiss", () => {
    let state = watchSessionReducer(createInitialWatchSessionState(), {
      type: "apply_snapshot",
      payload: makeSnapshotPayload({
        active: true,
        status: "running",
        session_id: 9,
        target_label: "Dota 2",
        target_hwnd: 98765,
      }),
    });
    expect(state.targetHwnd).toBe(98765);
    expect(state.lastOverlayDismissEpoch).toBeNull();

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 20,
        event_type: "overlay_dismiss",
        timestamp_epoch: 1200.5,
        timestamp_iso: null,
        payload: { reason: "hotkey_cancel" },
      },
    });
    expect(state.lastOverlayDismissEpoch).toBe(1200.5);

    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 21,
        event_type: "user_message",
        timestamp_epoch: 1201,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "Buy BKB?",
          tier: "medium",
          frame_sequence: 10,
        },
      },
    });
    expect(state.lastOverlayDismissEpoch).toBeNull();
  });
});
