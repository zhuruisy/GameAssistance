import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { EventSourceLike } from "../hooks/useWatchSession";
import type {
  AppSettingsViewPayload,
  ControllerSnapshotPayload,
  TypedSSEEnvelope,
} from "../types/events";

class MockEventSource implements EventSourceLike {
  readonly url: string;
  readonly listeners = new Map<
    string,
    Set<(event: MessageEvent<string>) => void>
  >();
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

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

  close(): void {}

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

function makeSettingsView(
  overrides: Partial<AppSettingsViewPayload> = {},
): AppSettingsViewPayload {
  return {
    settings_path: "C:\\Users\\Test\\AppData\\Local\\GameAssistance\\settings.json",
    dpapi_supported: true,
    has_any_llm_key: true,
    active_session_running: false,
    api_keys: {
      gemini_api_key: {
        configured: true,
        source: "user_settings",
        masked_preview: "AIza...9xQp",
        storage_protection: "dpapi",
        has_env_fallback: false,
      },
      openrouter_api_key: {
        configured: true,
        source: "env",
        masked_preview: "sk-o...8888",
        storage_protection: null,
        has_env_fallback: true,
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
    },
    overridden_fields: [],
    presets: {
      tts_models: [
        {
          id: "bytedance-seed/seed-tts-3-0",
          label: "Seed-TTS 3.0（推荐 · 中文自然）",
          default_voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
        },
        {
          id: "minimax/speech-2.8-turbo",
          label: "MiniMax Speech 2.8 Turbo",
          default_voice: "female-shaonv",
        },
      ],
      tts_voices: [
        {
          id: "multi_female_kailangjiejie_v3_uranus_bigtts",
          label: "开朗姐姐 v3（默认推荐）",
          model: "bytedance-seed/seed-tts-3-0",
        },
        {
          id: "female-shaonv",
          label: "少女音色（MiniMax）",
          model: "minimax/speech-2.8-turbo",
        },
      ],
      llm_models: {
        gemini: {
          fast: ["gemini-3.6-flash", "qwen/qwen3-vl-235b-a22b-instruct"],
          medium: ["gemini-4-helium"],
          strong: ["gemini-4-neon"],
          utility: ["gemini-4-helium"],
          agent: ["gemini-4-helium"],
        },
        openrouter: {
          fast: ["qwen/qwen3-vl-30b-a3b-instruct"],
          medium: ["qwen/qwen3-vl-235b-a22b-instruct"],
          strong: ["qwen/qwen3-vl-235b-a22b-instruct"],
          utility: ["qwen/qwen3-vl-30b-a3b-instruct"],
          agent: ["qwen/qwen3-vl-235b-a22b-instruct"],
        },
        openai: {
          fast: ["gpt-6-luna"],
          medium: ["gpt-6.2-sol"],
          strong: ["gpt-6.2-sol"],
          agent: ["gpt-6.2-sol"],
        },
      },
    },
    ...overrides,
  };
}

function makeIdleSnapshot(): ControllerSnapshotPayload {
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
      volume: 1.0,
      output_device: null,
      stats: null,
    },
    session: null,
    chat_history: [],
  };
}

describe("Task 015 Full-Size Desktop Layout & App Settings Center", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: originalMatchMedia,
    });
  });

  it("renders two-column wide workbench (>= 840px) with permanent sidebar controls and live volume slider", async () => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes("840px"),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    });

    const sources: MockEventSource[] = [];
    const patchPayloads: unknown[] = [];
    const settingsView = makeSettingsView();

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(settingsView), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          const parsed = JSON.parse(String(init?.body ?? "{}"));
          patchPayloads.push(parsed);
          return new Response(
            JSON.stringify({
              settings: makeSettingsView({
                values: {
                  ...settingsView.values,
                  tts_volume: parsed.tts_volume ?? 1.0,
                },
              }),
              hot_reload: {
                volume_applied_live: true,
                tts_config_applied: true,
                requires_session_restart_for_models: false,
              },
            }),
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
            const source = new MockEventSource(url);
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
        payload: makeIdleSnapshot(),
      });
    });

    // Wide layout shows dedicated left workbench sidebar & permanent Connect form + quick volume slider.
    const workbench = screen.getByLabelText("观战工作台");
    expect(workbench).toBeInTheDocument();
    const sidebarVolumeSlider = screen.getByLabelText("快捷语音音量");
    expect(sidebarVolumeSlider).toBeEnabled();

    fireEvent.change(sidebarVolumeSlider, { target: { value: "70" } });
    fireEvent.pointerUp(sidebarVolumeSlider);

    await waitFor(() => {
      expect(patchPayloads).toContainEqual({ tts_volume: 0.7 });
    });
  });

  it("shows missing-key onboarding banner, navigates to Settings tabs, tests/saves DPAPI keys, previews voice, and exits on Escape without firing watch cancel", async () => {
    const sources: MockEventSource[] = [];
    const fetchLog: Array<{ method: string; url: string; body: unknown }> = [];
    let currentSettings = makeSettingsView({
      has_any_llm_key: false,
      api_keys: {
        gemini_api_key: {
          configured: false,
          source: "none",
          masked_preview: null,
          storage_protection: null,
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
    });

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchLog.push({ method, url, body });

        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(currentSettings), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          const patch = body as Record<string, unknown>;
          if (typeof patch.gemini_api_key === "string" && patch.gemini_api_key) {
            currentSettings = makeSettingsView({
              has_any_llm_key: true,
              api_keys: {
                ...currentSettings.api_keys,
                gemini_api_key: {
                  configured: true,
                  source: "user_settings",
                  masked_preview: "AIza...7777",
                  storage_protection: "dpapi",
                  has_env_fallback: false,
                },
              },
            });
          }
          return new Response(
            JSON.stringify({
              settings: currentSettings,
              hot_reload: {
                volume_applied_live: false,
                tts_config_applied: false,
                requires_session_restart_for_models: false,
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/settings/test-key")) {
          return new Response(
            JSON.stringify({
              provider: "gemini",
              ok: true,
              latency_seconds: 0.145,
              detail: "Google Gemini 连接成功，密钥验证通过。",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/audio/devices")) {
          return new Response(
            JSON.stringify({
              selected_device: null,
              devices: [
                {
                  name: "USB Gaming Headset",
                  host_api: "Windows WASAPI",
                  is_default: true,
                  is_wasapi: true,
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/tts/preview")) {
          return new Response(
            JSON.stringify({
              ok: true,
              model: "bytedance-seed/seed-tts-3-0",
              voice: "multi_female_kailangjiejie_v3_uranus_bigtts",
              speed: 1.12,
              volume: 1.0,
              output_device: "USB Gaming Headset",
              ttfa_seconds: 0.42,
            }),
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
            const source = new MockEventSource(url);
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
        payload: makeIdleSnapshot(),
      });
    });

    // Missing API key banner appears and jumps directly into Settings -> API Keys.
    const onboardingButton = await screen.findByRole("button", {
      name: "前往配置 API 密钥",
    });
    fireEvent.click(onboardingButton);
    expect(screen.getByLabelText("应用设置中心")).toBeInTheDocument();

    // Fill Gemini API key, test connection, and save via DPAPI.
    const geminiInput = screen.getByPlaceholderText(/Google AI Studio API Key/);
    expect(geminiInput).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "显示 Google Gemini 密钥" }));
    expect(geminiInput).toHaveAttribute("type", "text");

    fireEvent.change(geminiInput, { target: { value: "AIzaTestDraftKey7777" } });
    const testButtons = screen.getAllByRole("button", { name: "测试连接" });
    fireEvent.click(testButtons[0]);
    expect(
      await screen.findByText(/Google Gemini 连接成功，密钥验证通过。/),
    ).toBeInTheDocument();

    const saveButtons = screen.getAllByRole("button", { name: "保存密钥" });
    fireEvent.click(saveButtons[0]);
    expect(await screen.findByText("已加密保存 (DPAPI)")).toBeInTheDocument();
    expect(screen.getByText("AIza...7777")).toBeInTheDocument();
    expect(geminiInput).toHaveValue("");

    // Switch to Voice & Audio tab -> loads WASAPI devices & triggers Voice Preview.
    fireEvent.click(screen.getByRole("button", { name: "语音与声音" }));
    expect(
      await screen.findByRole("option", { name: /USB Gaming Headset/ }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "试听当前声音" }));
    expect(await screen.findByText(/正在试听（首包 420 ms/)).toBeInTheDocument();

    // Pressing Escape inside Settings closes Settings cleanly without calling /api/session/cancel.
    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(screen.queryByLabelText("应用设置中心")).not.toBeInTheDocument();
    expect(
      fetchLog.some((entry) => entry.url.endsWith("/api/session/cancel")),
    ).toBe(false);
  });

  it("switches to Models and General settings tabs, saves engine/model & watch defaults, and surfaces active-session restart hint", async () => {
    const sources: MockEventSource[] = [];
    const patchBodies: Array<Record<string, unknown>> = [];
    const baseSettings = makeSettingsView({ active_session_running: true });

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(baseSettings), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<
            string,
            unknown
          >;
          patchBodies.push(parsed);
          return new Response(
            JSON.stringify({
              settings: baseSettings,
              hot_reload: {
                volume_applied_live: false,
                tts_config_applied: false,
                requires_session_restart_for_models: Boolean(parsed.engine),
              },
            }),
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
            const source = new MockEventSource(url);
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
        payload: {
          ...makeIdleSnapshot(),
          active: true,
          status: "running",
          target_label: "Dota 2",
          game_slug: "dota-2",
        },
      });
    });

    // Open Settings via header gear button.
    fireEvent.click(screen.getByRole("button", { name: "应用设置" }));
    expect(await screen.findByLabelText("应用设置中心")).toBeInTheDocument();

    // Models tab: shows active-session notice & saves hybrid fast model.
    fireEvent.click(screen.getByRole("button", { name: "模型偏好" }));
    expect(
      await screen.findByText(/当前正在观战中：修改内层 4 档模型/),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "qwen/qwen3-vl-235b-a22b-instruct" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "保存模型偏好" }));
    await waitFor(() => {
      expect(patchBodies[0]).toMatchObject({
        engine: "gemini",
        gemini_model: "qwen/qwen3-vl-235b-a22b-instruct",
      });
    });

    // General tab: switch default pacing to fast and save.
    fireEvent.click(screen.getByRole("button", { name: "常规默认" }));
    fireEvent.click(screen.getByRole("radio", { name: /快节奏/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存常规设置" }));
    await waitFor(() => {
      expect(patchBodies[1]).toMatchObject({
        default_pacing: "fast",
        default_video_mode: "dual_frame",
        enable_session_log_default: true,
      });
    });
  });
});
