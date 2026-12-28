import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { I18nProvider } from "../i18n";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
} from "../lib/sessionReducer";
import { OverlayApp } from "../overlay/OverlayApp";
import {
  clearCustomOverlayAnchor,
  loadCustomOverlayAnchor,
  saveCustomOverlayAnchor,
} from "../overlay/overlayPlacement";

function makeRunningState(replyText = "Buy BKB next.") {
  let state = createInitialWatchSessionState();
  state = watchSessionReducer(state, {
    type: "sse_event",
    envelope: {
      event_id: 1,
      event_type: "session_status",
      timestamp_epoch: 1000,
      timestamp_iso: null,
      payload: { status: "running", reason: "started" },
    },
  });
  state = watchSessionReducer(state, {
    type: "sse_event",
    envelope: {
      event_id: 2,
      event_type: "reply_completed",
      timestamp_epoch: 1005,
      timestamp_iso: null,
      payload: {
        reply_id: 1,
        origin: "user_ask",
        question_id: 1,
        route: "tactical_advice",
        tier: "medium",
        frame_sequence: 10,
        model: "gemini-4-helium",
        text: replyText,
        media_count: 1,
        used_video_escalation: false,
        llm_ttft_seconds: 0.4,
        llm_total_seconds: 0.8,
        scene_age_at_start_seconds: 0.1,
        scene_to_first_text_seconds: 0.5,
        scene_to_done_seconds: 0.9,
        context_notes_markdown: "",
        tokens: {
          input_tokens: 10,
          output_tokens: 5,
          reasoning_tokens: 0,
          cached_tokens: 0,
          cache_write_tokens: 0,
          image_tokens: 0,
        },
      },
    },
  });
  return state;
}

describe("Stationary overlay anchor & interactive pin/drag (auto-dodge removed)", () => {
  beforeEach(() => {
    globalThis.localStorage?.clear();
  });

  it("stays strictly stationary at top-left (16px, 16px) by default with zero auto-dodge", () => {
    const state = makeRunningState();
    render(
      <I18nProvider initialLanguage="en">
        <OverlayApp state={state} nowEpochSeconds={1006} autoFadeSeconds={15} />
      </I18nProvider>,
    );
    const anchor = screen.getByTestId("overlay-hud-anchor");
    expect(anchor.style.left).toBe("16px");
    expect(anchor.style.top).toBe("16px");
  });

  it("honors manually dragged custom anchor per game and supports reset", () => {
    saveCustomOverlayAnchor("dota-2", {
      leftFraction: 0.42,
      topFraction: 0.18,
    });
    expect(loadCustomOverlayAnchor("dota-2")).toEqual({
      leftFraction: 0.42,
      topFraction: 0.18,
    });

    const state = {
      ...makeRunningState(),
      gameSlug: "dota-2",
    };
    render(
      <I18nProvider initialLanguage="en">
        <OverlayApp state={state} nowEpochSeconds={1006} autoFadeSeconds={15} />
      </I18nProvider>,
    );
    const anchor = screen.getByTestId("overlay-hud-anchor");
    expect(anchor.style.left).toBe("42%");
    expect(anchor.style.top).toBe("18%");

    clearCustomOverlayAnchor("dota-2");
    expect(loadCustomOverlayAnchor("dota-2")).toBeNull();
  });

  it("pauses 15s auto-fade and shows drag toolbar while interactive=true", () => {
    const state = makeRunningState();
    render(
      <I18nProvider initialLanguage="en">
        <OverlayApp
          state={state}
          nowEpochSeconds={1045}
          autoFadeSeconds={15}
          interactive
        />
      </I18nProvider>,
    );
    expect(screen.getByTestId("overlay-answer-card")).toBeInTheDocument();
    expect(
      screen.getByTestId("overlay-interactive-toolbar"),
    ).toBeInTheDocument();
  });
});
