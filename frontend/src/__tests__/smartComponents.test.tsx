import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChatMessageRow } from "../components/ChatMessageRow";
import { SmartVisualCardView } from "../components/smart/SmartVisualCardView";
import {
  SpatialAnnotationCanvas,
  buildSvgPathData,
} from "../components/smart/SpatialAnnotationCanvas";
import { I18nProvider } from "../i18n";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
} from "../lib/sessionReducer";
import { OverlayApp } from "../overlay/OverlayApp";
import type { OverlaySceneEventPayload } from "../types/events";

function renderWithI18n(node: React.ReactElement) {
  return render(<I18nProvider initialLanguage="en">{node}</I18nProvider>);
}

const SAMPLE_ITEM_SCENE: OverlaySceneEventPayload = {
  reply_id: 11,
  question_id: 4,
  game_slug: "dota-2",
  spoken_summary: "Buy BKB next.",
  card: {
    card_type: "item_recommendation",
    title: "Next Core Item",
    items: [
      {
        name: "Black King Bar",
        subtitle: "4050g",
        icon_src: "data:image/png;base64,iVBORw0KGgo=",
        asset_source: "catalog_cache",
        category: "defense",
        status: "buy_now",
        reason_tag: "Spell immunity",
        crop_box_2d: null,
      },
      {
        name: "Butterfly",
        subtitle: "5450g",
        icon_src: null,
        asset_source: "semantic_badge",
        category: "weapon",
        status: "next",
        reason_tag: "DPS & evasion",
        crop_box_2d: null,
      },
    ],
    why_tags: ["Heavy enemy lockdown"],
    source_label: "Dota 2 Catalog",
  },
  annotations: [
    {
      annotation_id: "shop-bkb",
      box_2d: [20, 880, 120, 960],
      label: "Click BKB",
      style: "pointer_arrow",
      tone: "recommend",
      step_number: 1,
    },
  ],
  preview_thumbnail_src: "data:image/jpeg;base64,/9j/4AAQ",
};

describe("Smart visual components & dual-surface rendering", () => {
  it("renders item recommendation cards and falls back cleanly on broken inline image", () => {
    renderWithI18n(
      <SmartVisualCardView scene={SAMPLE_ITEM_SCENE} surface="chat" />,
    );
    expect(
      screen.getByTestId("smart-card-item-recommendation"),
    ).toBeInTheDocument();
    expect(screen.getByText("Black King Bar")).toBeInTheDocument();
    expect(screen.getByText("Buy Now")).toBeInTheDocument();
    expect(screen.getByTestId("semantic-badge-weapon")).toBeInTheDocument();

    // Simulate broken base64 image -> falls back to defense semantic badge.
    const imageElement = screen.getByAltText("Black King Bar");
    fireEvent.error(imageElement);
    expect(screen.getByTestId("semantic-badge-defense")).toBeInTheDocument();
    expect(
      screen.getByTestId("smart-scene-annotation-summary"),
    ).toBeInTheDocument();
  });

  it("renders affix diff and tactical quick cards", () => {
    renderWithI18n(
      <>
        <SmartVisualCardView
          surface="chat"
          scene={{
            reply_id: 12,
            question_id: null,
            game_slug: "diablo-iv",
            spoken_summary: null,
            card: {
              card_type: "affix_diff",
              item_name: "Ancestral Blade",
              verdict_badge: "Reroll 1",
              icon_src: null,
              category: "weapon",
              rows: [
                {
                  action: "keep",
                  current_text: "+8% Crit Chance",
                  target_text: null,
                  note: "BIS",
                },
                {
                  action: "reroll",
                  current_text: "+12% Lightning Res",
                  target_text: "Vulnerable Dmg",
                  note: null,
                },
              ],
              source_label: null,
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
        <SmartVisualCardView
          surface="overlay"
          scene={{
            reply_id: 13,
            question_id: null,
            game_slug: "the-bazaar",
            spoken_summary: null,
            card: {
              card_type: "tactical_quick",
              headline: "Hold gold for Day 4 shop",
              bullets: [
                { text: "Sell spare bronze weapon", tone: "recommend" },
                { text: "Skip low-tempo reroll", tone: "warning" },
              ],
              source_label: "Live frame",
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
      </>,
    );

    expect(screen.getByTestId("smart-card-affix-diff")).toBeInTheDocument();
    expect(screen.getByText("Reroll")).toBeInTheDocument();
    expect(screen.getByText("Vulnerable Dmg")).toBeInTheDocument();
    expect(screen.getByTestId("smart-card-tactical-quick")).toBeInTheDocument();
    expect(screen.getByText("Hold gold for Day 4 shop")).toBeInTheDocument();
  });

  it("positions spatial annotations via CSS percentages and flips labels near top edge", () => {
    render(
      <SpatialAnnotationCanvas annotations={SAMPLE_ITEM_SCENE.annotations} />,
    );
    const annotationNode = screen.getByTestId("spatial-annotation-shop-bkb");
    expect(annotationNode.style.top).toBe("2%");
    expect(annotationNode.style.left).toBe("88%");
    expect(annotationNode.style.width).toBe("8%");
    expect(annotationNode.style.height).toBe("10%");
    const labelContainer = annotationNode.querySelector("[data-label-placement]");
    expect(labelContainer?.getAttribute("data-label-placement")).toBe("below");
  });

  it("renders the exact same overlay_scene in both OverlayApp and ChatMessageRow via reducer", () => {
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
        event_type: "reply_started",
        timestamp_epoch: 1001,
        timestamp_iso: null,
        payload: {
          reply_id: 11,
          origin: "agent_chat",
          question_id: 4,
          route: "tactical_advice",
          tier: "agent",
          frame_sequence: 10,
          scene_age_at_start_seconds: 0.2,
          media_count: 1,
          used_video_escalation: false,
        },
      },
    });
    state = watchSessionReducer(state, {
      type: "sse_event",
      envelope: {
        event_id: 3,
        event_type: "overlay_scene",
        timestamp_epoch: 1001.5,
        timestamp_iso: null,
        payload: SAMPLE_ITEM_SCENE,
      },
    });

    // Even before reply_delta text arrives, OverlayApp immediately renders the card & canvas!
    const { unmount } = renderWithI18n(
      <OverlayApp state={state} nowEpochSeconds={1002} />,
    );
    expect(screen.getByTestId("overlay-answer-card")).toBeInTheDocument();
    expect(screen.getByTestId("smart-visual-scene-overlay")).toBeInTheDocument();
    expect(screen.getByTestId("spatial-annotation-canvas")).toBeInTheDocument();
    unmount();

    // ChatMessageRow renders the matching chat surface with thumbnail summary.
    const assistantItem = state.chatMessages[0];
    renderWithI18n(
      <ChatMessageRow item={assistantItem} showTelemetry={false} />,
    );
    expect(screen.getByTestId("smart-visual-scene-chat")).toBeInTheDocument();
    expect(
      screen.getByTestId("smart-scene-annotation-summary"),
    ).toBeInTheDocument();
  });

  it("renders non-scaling SVG routes, translated text masks/bubbles, and danger zones", () => {
    expect(
      buildSvgPathData(
        [
          [850, 100],
          [780, 220],
        ],
        "straight",
      ),
    ).toBe("M 100 850 L 220 780");
    expect(
      buildSvgPathData(
        [
          [850, 100],
          [800, 160],
          [740, 130],
        ],
        "curve",
      ),
    ).toContain(" C ");

    render(
      <SpatialAnnotationCanvas
        annotations={[]}
        paths={[
          {
            path_id: "farm-route",
            points: [
              [860, 100],
              [820, 160],
              [780, 130],
            ],
            interpolation: "curve",
            line_style: "animated_flow",
            tone: "recommend",
            label: "Farm Loop",
            show_waypoints: true,
          },
        ]}
        textOverlays={[
          {
            overlay_id: "tx-cover",
            box_2d: [650, 30, 740, 280],
            placement: "cover",
            title: "Translation",
            lines: [{ speaker: "Enemy", text: "Push mid", tone: "enemy" }],
          },
          {
            overlay_id: "tx-beside",
            box_2d: [500, 40, 620, 300],
            placement: "beside",
            title: "Side Translation",
            lines: [{ speaker: "Ally", text: "Smoke Rosh", tone: "ally" }],
          },
        ]}
        zones={[
          {
            zone_id: "danger-fog",
            box_2d: [400, 460, 560, 620],
            shape: "ellipse",
            tone: "warning",
            label: "Dark Fog",
          },
        ]}
      />,
    );

    expect(screen.getByTestId("spatial-paths-svg")).toBeInTheDocument();
    expect(screen.getByTestId("spatial-path-farm-route")).toBeInTheDocument();
    expect(screen.getByText("Farm Loop")).toBeInTheDocument();
    expect(screen.getByTestId("spatial-text-tx-cover").getAttribute("data-text-placement")).toBe("cover");
    expect(screen.getByTestId("spatial-text-tx-beside").getAttribute("data-bubble-side")).toBe("right");
    expect(screen.getByTestId("spatial-zone-danger-fog")).toBeInTheDocument();
    expect(screen.getByText("Dark Fog")).toBeInTheDocument();
  });

  it("renders all 5 new smart visual cards (win condition, combo, threat, recipe, countdown timers)", () => {
    renderWithI18n(
      <>
        <SmartVisualCardView
          surface="overlay"
          scene={{
            reply_id: 21,
            question_id: null,
            game_slug: "dota-2",
            spoken_summary: null,
            card: {
              card_type: "win_condition",
              verdict: "farm_avoid",
              headline: "Avoid fights until BKB",
              advantage_score: -30,
              ally_edge_tags: ["Better late game"],
              enemy_risk_tags: ["Ravage ready"],
              source_label: "Live state",
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
        <SmartVisualCardView
          surface="chat"
          scene={{
            reply_id: 22,
            question_id: null,
            game_slug: "dota-2",
            spoken_summary: null,
            card: {
              card_type: "combo_sequence",
              title: "Blink Burst Combo",
              steps: [
                {
                  key_label: "Blink",
                  action_label: "Blink Dagger",
                  timing_note: "instant",
                  icon_src: null,
                  category: "utility",
                },
                {
                  key_label: "Q",
                  action_label: "Stun",
                  timing_note: null,
                  icon_src: null,
                  category: "magic",
                },
              ],
              summary_badge: "1100 burst",
              tip: "Check Lotus Orb first",
              source_label: null,
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
        <SmartVisualCardView
          surface="chat"
          scene={{
            reply_id: 23,
            question_id: null,
            game_slug: "dota-2",
            spoken_summary: null,
            card: {
              card_type: "threat_target",
              title: "Teamfight Targets",
              targets: [
                {
                  target_name: "Oracle",
                  priority: "kill_first",
                  action_hint: "Burst before False Promise",
                  danger_tags: ["False Promise"],
                },
              ],
              source_label: null,
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
        <SmartVisualCardView
          surface="chat"
          scene={{
            reply_id: 24,
            question_id: null,
            game_slug: "dota-2",
            spoken_summary: null,
            card: {
              card_type: "crafting_recipe",
              target_item_name: "Black King Bar",
              target_icon_src: null,
              target_category: "defense",
              total_cost_label: "4050g",
              deficit_label: "Need 820g",
              progress_percent: 78,
              components: [
                {
                  name: "Ogre Axe",
                  cost_label: "1000g",
                  owned: true,
                  icon_src: null,
                  category: "armor",
                },
                {
                  name: "Mithril Hammer",
                  cost_label: "1600g",
                  owned: false,
                  icon_src: null,
                  category: "weapon",
                },
              ],
              source_label: null,
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
        <SmartVisualCardView
          surface="overlay"
          nowEpochSeconds={2000}
          scene={{
            reply_id: 25,
            question_id: null,
            game_slug: "dota-2",
            spoken_summary: null,
            card: {
              card_type: "countdown_timers",
              title: "Objective Timers",
              timers: [
                {
                  timer_id: "rosh",
                  label: "Roshan Window",
                  duration_seconds: 120,
                  started_at_epoch: 1950,
                  tone: "warning",
                },
                {
                  timer_id: "ravage",
                  label: "Tide Ravage",
                  duration_seconds: 60,
                  started_at_epoch: 1900,
                  tone: "recommend",
                },
              ],
              source_label: null,
            },
            annotations: [],
            preview_thumbnail_src: null,
          }}
        />
      </>,
    );

    expect(screen.getByTestId("smart-card-win-condition")).toBeInTheDocument();
    expect(screen.getByText("FARM & AVOID")).toBeInTheDocument();
    expect(screen.getByTestId("smart-card-combo-sequence")).toBeInTheDocument();
    expect(screen.getByText("Blink Burst Combo")).toBeInTheDocument();
    expect(screen.getByTestId("smart-card-threat-target")).toBeInTheDocument();
    expect(screen.getByText("Oracle")).toBeInTheDocument();
    expect(screen.getByTestId("smart-card-crafting-recipe")).toBeInTheDocument();
    expect(screen.getByText("Need 820g")).toBeInTheDocument();
    expect(screen.getByTestId("smart-card-countdown-timers")).toBeInTheDocument();
    expect(screen.getByText("01:10")).toBeInTheDocument();
    expect(screen.getByText("READY")).toBeInTheDocument();
  });
});
