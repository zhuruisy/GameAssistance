import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChatMessageRow } from "../components/ChatMessageRow";
import { I18nProvider } from "../i18n";
import {
  resolveActivityPulseIconVariant,
  resolveAssistantPhaseIconVariant,
  resolveToolActivityIconVariant,
} from "../lib/eventIconMap";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
  type AssistantChatMessageItem,
  type WatchSessionState,
} from "../lib/sessionReducer";
import { OverlayApp } from "../overlay/OverlayApp";
import { ALL_SSE_EVENT_TYPES } from "../types/events";

describe("Event-driven animated SVG icons (useAnimations)", () => {
  it("registers reply_phase as the 18th named SSE event", () => {
    expect(ALL_SSE_EVENT_TYPES).toHaveLength(18);
    expect(ALL_SSE_EVENT_TYPES).toContain("reply_phase");
  });

  it("maps all 9 tools and granular sub-steps to distinct animated SVG variants and stops on completion", () => {
    const runningVariants = [
      resolveToolActivityIconVariant({ tool_name: "web_search_game_info", status: "started", sub_step: null }),
      resolveToolActivityIconVariant({ tool_name: "web_search_game_info", status: "progress", sub_step: "verifying_sources" }),
      resolveToolActivityIconVariant({ tool_name: "build_or_update_game_wiki", status: "progress", sub_step: "drafting_wiki" }),
      resolveToolActivityIconVariant({ tool_name: "read_game_knowledge", status: "started", sub_step: null }),
      resolveToolActivityIconVariant({ tool_name: "get_watch_status_and_state", status: "started", sub_step: null }),
      resolveToolActivityIconVariant({ tool_name: "inspect_live_game_media", status: "progress", sub_step: "analyzing_frame" }),
      resolveToolActivityIconVariant({ tool_name: "inspect_live_game_media", status: "progress", sub_step: "exporting_clip" }),
      resolveToolActivityIconVariant({ tool_name: "bootstrap_match_roster_and_state", status: "started", sub_step: null }),
      resolveToolActivityIconVariant({ tool_name: "calibrate_game_hud_ocr", status: "progress", sub_step: "detecting_ocr_boxes" }),
      resolveToolActivityIconVariant({ tool_name: "calibrate_game_hud_ocr", status: "progress", sub_step: "claiming_hud_regions" }),
      resolveToolActivityIconVariant({ tool_name: "control_watch_session", status: "started", sub_step: null }),
      resolveToolActivityIconVariant({ tool_name: "present_smart_overlay", status: "progress", sub_step: "locating_targets" }),
      resolveToolActivityIconVariant({ tool_name: "present_smart_overlay", status: "progress", sub_step: "zoom_refining" }),
    ];

    expect(new Set(runningVariants).size).toBe(runningVariants.length);

    expect(
      resolveToolActivityIconVariant({ tool_name: "web_search_game_info", status: "completed", sub_step: "verifying_sources" }),
    ).toBe("tool_completed");
    expect(
      resolveToolActivityIconVariant({ tool_name: "web_search_game_info", status: "failed", sub_step: null }),
    ).toBe("tool_failed");
  });

  it("updates ChatMessageRow and OverlayApp data-event-icon dynamically across reply_phase and tool_activity progress", async () => {
    let state: WatchSessionState = {
      ...createInitialWatchSessionState(),
      connectionState: "connected",
      hasReceivedSnapshot: true,
      active: true,
      status: "running",
      sessionId: 1,
      gameSlug: "dota-2",
      activityPulseDescriptor: { key: "pulse.watchingLive" },
    };

    // Idle companion watching badge uses watching_live.
    const { container, rerender } = render(
      <I18nProvider syncedLanguage="zh-CN">
        <OverlayApp state={state} nowEpochSeconds={1000} />
      </I18nProvider>,
    );
    expect(container.querySelector('[data-event-icon="watching_live"]')).not.toBeNull();
    expect(resolveActivityPulseIconVariant(state)).toEqual({
      variant: "watching_live",
      animating: true,
    });

    // Reply started + routing phase -> phase_routing icon.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 2,
        event_type: "reply_started",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: {
          reply_id: 7,
          origin: "agent_chat",
          question_id: 3,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 10,
          scene_age_at_start_seconds: 0.1,
          media_count: 1,
          used_video_escalation: false,
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "reply_phase",
        timestamp_epoch: 1001.1,
        timestamp_iso: null,
        payload: { reply_id: 7, question_id: 3, phase: "routing", detail: "" },
      },
    });
    rerender(
      <I18nProvider syncedLanguage="zh-CN">
        <OverlayApp state={state} nowEpochSeconds={1001.2} />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(container.querySelector('[data-event-icon="phase_routing"]')).not.toBeNull();
    });
    expect(screen.getByText("正在智能分流...")).toBeInTheDocument();

    // Deep reasoning phase -> phase_reasoning icon.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 4,
        event_type: "reply_phase",
        timestamp_epoch: 1001.3,
        timestamp_iso: null,
        payload: { reply_id: 7, question_id: 3, phase: "reasoning", detail: "" },
      },
    });
    rerender(
      <I18nProvider syncedLanguage="zh-CN">
        <OverlayApp state={state} nowEpochSeconds={1001.4} />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(container.querySelector('[data-event-icon="phase_reasoning"]')).not.toBeNull();
    });
    expect(screen.getByText("深度推理中...")).toBeInTheDocument();

    // Multi-stage tool activity progress: present_smart_overlay -> zoom_refining.
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 5,
        event_type: "tool_activity",
        timestamp_epoch: 1001.5,
        timestamp_iso: null,
        payload: {
          reply_id: 7,
          question_id: 3,
          call_id: "call-zoom",
          tool_name: "present_smart_overlay",
          status: "progress",
          sub_step: "zoom_refining",
          arguments_summary: "",
          result_summary: "Phantom Lancer",
          latency_seconds: null,
        },
      },
    });
    rerender(
      <I18nProvider syncedLanguage="zh-CN">
        <OverlayApp state={state} nowEpochSeconds={1001.6} />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(container.querySelector('[data-event-icon="tool_overlay_zoom"]')).not.toBeNull();
    });
    expect(screen.getByText("展示智能可视化卡片 · 局部放大精定位")).toBeInTheDocument();

    // ChatMessageRow renders the exact same sub-step icon and label.
    const assistantMessage = state.chatMessages[0] as AssistantChatMessageItem;
    expect(resolveAssistantPhaseIconVariant(assistantMessage)).toBe("tool_overlay_zoom");
    const { container: rowContainer } = render(
      <I18nProvider syncedLanguage="zh-CN">
        <ChatMessageRow item={assistantMessage} showTelemetry={false} />
      </I18nProvider>,
    );
    expect(rowContainer.querySelectorAll('[data-event-icon="tool_overlay_zoom"]').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("展示智能可视化卡片 · 局部放大精定位").length).toBeGreaterThanOrEqual(2);
  });
});
