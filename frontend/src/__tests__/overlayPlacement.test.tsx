import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
} from "../lib/sessionReducer";
import { OverlayApp } from "../overlay/OverlayApp";
import {
  applyOverlayAnchorPreset,
  clearCustomOverlayAnchor,
  detectOverlayAnchorPreset,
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

  it("shows 340px card footprint preview while unlocked in idle mode", () => {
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
    const onLockInteractive = vi.fn();
    render(
      <I18nProvider initialLanguage="en">
        <OverlayApp
          state={state}
          nowEpochSeconds={1001}
          interactive
          toggleShortcutLabel="Alt+Shift+O"
          onLockInteractive={onLockInteractive}
        />
      </I18nProvider>,
    );
    expect(
      screen.getByTestId("overlay-card-footprint-preview"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("overlay-idle-badge")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onLockInteractive).toHaveBeenCalledTimes(1);
  });

  it("supports dragging directly from the card surface and snaps inward on right/bottom edges", () => {
    Object.defineProperty(window, "innerWidth", {
      writable: true,
      configurable: true,
      value: 1000,
    });
    Object.defineProperty(window, "innerHeight", {
      writable: true,
      configurable: true,
      value: 800,
    });

    const state = {
      ...makeRunningState(),
      gameSlug: "dota-2",
    };
    render(
      <I18nProvider initialLanguage="en">
        <OverlayApp state={state} nowEpochSeconds={1006} interactive />
      </I18nProvider>,
    );

    const anchor = screen.getByTestId("overlay-hud-anchor");
    anchor.getBoundingClientRect = () =>
      ({
        left: 16,
        top: 16,
        width: 240,
        height: 100,
        right: 256,
        bottom: 116,
        x: 16,
        y: 16,
        toJSON: () => ({}),
      }) as DOMRect;

    const card = screen.getByTestId("overlay-answer-card");
    fireEvent.pointerDown(card, { clientX: 50, clientY: 50, pointerId: 1 });
    fireEvent.pointerMove(window, { clientX: 760, clientY: 700, pointerId: 1 });
    fireEvent.pointerUp(window, { clientX: 760, clientY: 700, pointerId: 1 });

    const saved = loadCustomOverlayAnchor("dota-2");
    expect(saved).not.toBeNull();
    expect(saved?.alignX).toBe("right");
    expect(saved?.alignY).toBe("bottom");
    expect(anchor.style.right).not.toBe("");
    expect(anchor.style.bottom).not.toBe("");

    // Toolbar preset buttons snap immediately without initiating drag.
    fireEvent.click(screen.getByRole("button", { name: "Top Right" }));
    expect(detectOverlayAnchorPreset(loadCustomOverlayAnchor("dota-2"))).toBe(
      "top_right",
    );
    expect(anchor.style.right).toBe("1.5%");
    expect(anchor.style.top).toBe("2%");

    // Helper preset reset clears back to default top-left (16px, 16px).
    expect(applyOverlayAnchorPreset("dota-2", "top_left")).toBeNull();
    expect(loadCustomOverlayAnchor("dota-2")).toBeNull();
  });
});
