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
      openai_base_url: null,
      strong_model_spec: null,
      medium_model_spec: null,
      fast_model_spec: null,
      decision_model_spec: null,
      utility_model_spec: null,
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
      app_language: "en",
      default_pacing: "auto",
      default_video_mode: "dual_frame",
      enable_session_log_default: true,
      shortcut_ptt: "F8",
      shortcut_cancel: "Alt+Shift+X",
      shortcut_mute: "Alt+Shift+M",
      shortcut_pause: "Alt+Shift+P",
      voice_trigger_mode: "hold",
      voice_in_game_mode: "medium",
      voice_input_device: null,
      voice_stt_provider: "auto",
      voice_stt_model: null,
      voice_cue_enabled: true,
    },
    resolved_models: {
      strong: {
        provider: "gemini",
        model: "gemini-4-neon",
        spec: "gemini:gemini-4-neon",
        disabled: false,
      },
      medium: {
        provider: "gemini",
        model: "gemini-4-helium",
        spec: "gemini:gemini-4-helium",
        disabled: false,
      },
      fast: {
        provider: "gemini",
        model: "gemini-3.6-flash",
        spec: "gemini:gemini-3.6-flash",
        disabled: false,
      },
      decision: {
        provider: "gemini",
        model: "gemini-decision-2",
        spec: "gemini:gemini-decision-2",
        disabled: false,
      },
      utility: {
        provider: "gemini",
        model: "gemini-4-helium",
        spec: "gemini:gemini-4-helium",
        disabled: false,
      },
      agent: {
        provider: "gemini",
        model: "gemini-4-helium",
        spec: "gemini:gemini-4-helium",
        disabled: false,
      },
    },
    overridden_fields: [],
    presets: {
      openai_base_urls: [
        { url: "https://api.openai.com/v1", label: "OpenAI Official" },
        { url: "https://api.siliconflow.cn/v1", label: "SiliconFlow / 硅基流动" },
      ],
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
      stt_models: {
        gemini: [
          {
            id: "gemini-3.5-transcribe",
            label: "Gemini 3.5 Transcribe（推荐）",
          },
        ],
        openrouter: [
          {
            id: "openai/gpt-4o-mini-transcribe",
            label: "GPT-4o Mini Transcribe（OpenRouter）",
          },
        ],
        openai: [
          {
            id: "gpt-4o-mini-transcribe",
            label: "GPT-4o Mini Transcribe（OpenAI）",
          },
        ],
      },
      default_shortcuts: {
        shortcut_ptt: "F8",
        shortcut_cancel: "Alt+Shift+X",
        shortcut_mute: "Alt+Shift+M",
        shortcut_pause: "Alt+Shift+P",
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
    const workbench = screen.getByLabelText("Watch workbench");
    expect(workbench).toBeInTheDocument();
    const sidebarVolumeSlider = screen.getByLabelText("Quick Voice Volume");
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
        if (url.includes("/api/settings/provider-models")) {
          return new Response(
            JSON.stringify({
              catalog: {
                provider: "gemini",
                ok: true,
                latency_seconds: 0.08,
                detail: "Connected to Google Gemini (2 models loaded).",
                base_url: null,
                models_count: 2,
                cached: false,
                models: [
                  {
                    provider: "gemini",
                    id: "gemini-4-neon",
                    spec: "gemini:gemini-4-neon",
                    label: "Gemini 4 Neon",
                    vendor_group: "Google",
                    supports_vision: true,
                    is_decision_specialist: false,
                  },
                  {
                    provider: "gemini",
                    id: "gemini-decision-2",
                    spec: "gemini:gemini-decision-2",
                    label: "Gemini Decision 2",
                    vendor_group: "Google",
                    supports_vision: true,
                    is_decision_specialist: true,
                  },
                ],
              },
              providers: {
                gemini: {
                  provider: "gemini",
                  ok: true,
                  latency_seconds: 0.08,
                  detail: "Connected",
                  base_url: null,
                  models_count: 2,
                  cached: false,
                  models: [
                    {
                      provider: "gemini",
                      id: "gemini-4-neon",
                      spec: "gemini:gemini-4-neon",
                      label: "Gemini 4 Neon",
                      vendor_group: "Google",
                      supports_vision: true,
                      is_decision_specialist: false,
                    },
                    {
                      provider: "gemini",
                      id: "gemini-decision-2",
                      spec: "gemini:gemini-decision-2",
                      label: "Gemini Decision 2",
                      vendor_group: "Google",
                      supports_vision: true,
                      is_decision_specialist: true,
                    },
                  ],
                },
                openrouter: {
                  provider: "openrouter",
                  ok: false,
                  latency_seconds: 0,
                  detail: "Not configured",
                  base_url: null,
                  models_count: 0,
                  cached: false,
                  models: [],
                },
                openai: {
                  provider: "openai",
                  ok: false,
                  latency_seconds: 0,
                  detail: "Not configured",
                  base_url: null,
                  models_count: 0,
                  cached: false,
                  models: [],
                },
              },
              recommended: {
                strong: "gemini:gemini-4-neon",
                medium: "gemini:gemini-4-neon",
                fast: "gemini:gemini-4-neon",
                decision: "gemini:gemini-decision-2",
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
      name: "Configure API Keys",
    });
    fireEvent.click(onboardingButton);
    expect(screen.getByLabelText("App Settings")).toBeInTheDocument();

    // Fill Gemini API key, test connection, and save via DPAPI.
    const geminiInput = screen.getByPlaceholderText(/Google AI Studio API Key/);
    expect(geminiInput).toHaveAttribute("type", "password");
    fireEvent.click(
      screen.getByRole("button", { name: "Show Google Gemini key" }),
    );
    expect(geminiInput).toHaveAttribute("type", "text");

    fireEvent.change(geminiInput, { target: { value: "AIzaTestDraftKey7777" } });
    const testButtons = screen.getAllByRole("button", {
      name: "Test Connection",
    });
    fireEvent.click(testButtons[0]);
    expect(
      await screen.findByText(/Google Gemini 连接成功，密钥验证通过。/),
    ).toBeInTheDocument();

    const saveButtons = screen.getAllByRole("button", { name: "Save Key" });
    fireEvent.click(saveButtons[0]);
    expect(await screen.findByText("Encrypted (DPAPI)")).toBeInTheDocument();
    // Masked preview stays hidden by default until user clicks the eye toggle.
    expect(screen.queryByText("AIza...7777")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Show saved Google Gemini key preview" }),
    );
    expect(screen.getByText("AIza...7777")).toBeInTheDocument();
    expect(geminiInput).toHaveValue("");

    // Merged settings nav has exactly 4 tabs.
    const settingsNav = screen.getByLabelText("Settings sections");
    expect(settingsNav.querySelectorAll("button")).toHaveLength(4);
    expect(
      screen.getByRole("heading", { name: "1. API Connections" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "2. Role Model Assignment" }),
    ).toBeInTheDocument();

    // Switch to Voice & Audio tab -> loads WASAPI devices & triggers Voice Preview.
    fireEvent.click(screen.getByRole("button", { name: "Voice & Audio" }));
    expect(
      await screen.findByRole("option", { name: /USB Gaming Headset/ }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Preview Voice" }));
    expect(await screen.findByText(/Playing sample \(TTFA 420 ms/)).toBeInTheDocument();

    // Update LLM AI Personality & Speaking Tone and save (hot-reloads both Watch & Agent).
    const personaInput = screen.getByLabelText(/AI Personality & Speaking Tone/);
    fireEvent.change(personaInput, {
      target: { value: "Teasing, blunt friend who keeps tips super brief" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Save Audio Settings" }),
    );
    await waitFor(() => {
      expect(
        fetchLog.some(
          (entry) =>
            entry.url.endsWith("/api/settings") &&
            entry.method === "PATCH" &&
            (entry.body as Record<string, unknown>)
              ?.assistant_persona_prompt ===
              "Teasing, blunt friend who keeps tips super brief",
        ),
      ).toBe(true);
    });

    // Pressing Escape inside Settings closes Settings cleanly without calling /api/session/cancel.
    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(screen.queryByLabelText("App Settings")).not.toBeInTheDocument();
    expect(
      fetchLog.some((entry) => entry.url.endsWith("/api/session/cancel")),
    ).toBe(false);
  });

  it("supports custom OpenAI-compatible base URL, live model discovery, smart auto-match, grouped combobox, Plan B fallback, and Escape layering", async () => {
    const sources: MockEventSource[] = [];
    const patchBodies: Array<Record<string, unknown>> = [];
    let currentSettings = makeSettingsView({
      active_session_running: true,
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
      resolved_models: {
        strong: {
          provider: "gemini",
          model: "gemini-4-neon",
          spec: "gemini:gemini-4-neon",
          disabled: false,
        },
        medium: {
          provider: "gemini",
          model: "gemini-4-helium",
          spec: "gemini:gemini-4-helium",
          disabled: false,
        },
        fast: {
          provider: "gemini",
          model: "gemini-3.6-flash",
          spec: "gemini:gemini-3.6-flash",
          disabled: false,
        },
        decision: {
          provider: "gemini",
          model: "gemini-decision-2",
          spec: "gemini:gemini-decision-2",
          disabled: false,
        },
        utility: {
          provider: "gemini",
          model: "gemini-4-helium",
          spec: "gemini:gemini-4-helium",
          disabled: false,
        },
        agent: {
          provider: "gemini",
          model: "gemini-4-helium",
          spec: "gemini:gemini-4-helium",
          disabled: false,
        },
      },
    });

    const compatModels = [
      {
        provider: "openai" as const,
        id: "Qwen/Qwen3-VL-235B-A22B-Instruct",
        spec: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
        label: "Qwen/Qwen3-VL-235B-A22B-Instruct",
        vendor_group: "Qwen",
        supports_vision: true,
        is_decision_specialist: false,
      },
      {
        provider: "openai" as const,
        id: "Qwen/Qwen3-VL-30B-A3B-Instruct",
        spec: "openai:Qwen/Qwen3-VL-30B-A3B-Instruct",
        label: "Qwen/Qwen3-VL-30B-A3B-Instruct",
        vendor_group: "Qwen",
        supports_vision: true,
        is_decision_specialist: false,
      },
    ];

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(currentSettings), {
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
          currentSettings = {
            ...currentSettings,
            has_any_llm_key:
              currentSettings.has_any_llm_key ||
              Boolean(parsed.openai_api_key),
            api_keys: parsed.openai_api_key
              ? {
                  ...currentSettings.api_keys,
                  openai_api_key: {
                    configured: true,
                    source: "user_settings",
                    masked_preview: "sk-s...9999",
                    storage_protection: "dpapi",
                    has_env_fallback: false,
                  },
                }
              : currentSettings.api_keys,
            values: {
              ...currentSettings.values,
              ...(typeof parsed.openai_base_url === "string" ||
              parsed.openai_base_url === null
                ? { openai_base_url: parsed.openai_base_url as string | null }
                : {}),
              ...(typeof parsed.strong_model_spec === "string"
                ? { strong_model_spec: parsed.strong_model_spec }
                : {}),
              ...(typeof parsed.medium_model_spec === "string"
                ? { medium_model_spec: parsed.medium_model_spec }
                : {}),
              ...(typeof parsed.fast_model_spec === "string"
                ? { fast_model_spec: parsed.fast_model_spec }
                : {}),
              ...(typeof parsed.decision_model_spec === "string"
                ? { decision_model_spec: parsed.decision_model_spec }
                : {}),
            },
          };
          return new Response(
            JSON.stringify({
              settings: currentSettings,
              hot_reload: {
                volume_applied_live: false,
                tts_config_applied: false,
                requires_session_restart_for_models: Boolean(
                  parsed.strong_model_spec || parsed.decision_model_spec,
                ),
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.includes("/api/settings/provider-models") && method === "POST") {
          return new Response(
            JSON.stringify({
              catalog: {
                provider: "openai",
                ok: true,
                latency_seconds: 0.09,
                detail: "Connected",
                base_url: "https://api.siliconflow.cn/v1",
                models_count: compatModels.length,
                cached: false,
                models: compatModels,
              },
              recommended: {
                strong: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
                medium: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
                fast: "openai:Qwen/Qwen3-VL-30B-A3B-Instruct",
                decision: "disabled",
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.includes("/api/settings/provider-models") && method === "GET") {
          return new Response(
            JSON.stringify({
              providers: {
                gemini: {
                  provider: "gemini",
                  ok: false,
                  latency_seconds: 0,
                  detail: "Not configured",
                  base_url: null,
                  models_count: 0,
                  cached: false,
                  models: [],
                },
                openrouter: {
                  provider: "openrouter",
                  ok: true,
                  latency_seconds: 0.07,
                  detail: "Connected",
                  base_url: null,
                  models_count: 1,
                  cached: false,
                  models: [
                    {
                      provider: "openrouter",
                      id: "typesafe/jev-1.16",
                      spec: "openrouter:typesafe/jev-1.16",
                      label: "TypeSafe: Jev 1.16",
                      vendor_group: "TypeSafe",
                      supports_vision: true,
                      is_decision_specialist: true,
                    },
                  ],
                },
                openai: {
                  provider: "openai",
                  ok: true,
                  latency_seconds: 0.09,
                  detail: "Connected",
                  base_url: "https://api.siliconflow.cn/v1",
                  models_count: compatModels.length,
                  cached: false,
                  models: compatModels,
                },
              },
              recommended: {
                strong: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
                medium: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
                fast: "openai:Qwen/Qwen3-VL-30B-A3B-Instruct",
                decision: "disabled",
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

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(await screen.findByLabelText("App Settings")).toBeInTheDocument();
    expect(
      await screen.findByText(/Watch session is active: inner 4-tier model/),
    ).toBeInTheDocument();

    // Select SiliconFlow base URL preset + save OpenAI-compatible key -> auto-matches roles!
    fireEvent.click(
      screen.getByRole("button", { name: "SiliconFlow / 硅基流动" }),
    );
    const openaiKeyInput = screen.getByPlaceholderText("Paste API Key (sk-...)");
    fireEvent.change(openaiKeyInput, { target: { value: "sk-sf-test-9999" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Key / URL" }));

    await waitFor(() => {
      expect(patchBodies[0]).toMatchObject({
        openai_api_key: "sk-sf-test-9999",
        openai_base_url: "https://api.siliconflow.cn/v1",
      });
      expect(patchBodies[1]).toMatchObject({
        strong_model_spec: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
        medium_model_spec: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
        fast_model_spec: "openai:Qwen/Qwen3-VL-235B-A22B-Instruct",
        utility_model_spec: null,
        agent_model: null,
        decision_model_spec: "disabled",
      });
    });
    expect(
      await screen.findByText("Connected · 2 models"),
    ).toBeInTheDocument();

    // Closed comboboxes preserve the single-scroller invariant inside SettingsView.
    const settingsSection = screen.getByLabelText("App Settings");
    expect(settingsSection.querySelectorAll(".overflow-y-auto")).toHaveLength(1);

    // Open Deep Planning combobox, press Escape -> closes ONLY dropdown, NOT Settings!
    const deepCombobox = screen.getByRole("combobox", {
      name: /Deep Planning & Fine Visual Model/,
    });
    fireEvent.focus(deepCombobox);
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    expect(
      screen.getByText("OpenAI / Compatible · Qwen"),
    ).toBeInTheDocument();
    // Decision-only OpenRouter model must NOT appear inside chat generation pickers.
    expect(
      screen.queryByRole("option", { name: /typesafe\/jev-1\.16/ }),
    ).not.toBeInTheDocument();

    fireEvent.keyDown(deepCombobox, { key: "Escape", bubbles: true });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(screen.getByLabelText("App Settings")).toBeInTheDocument();

    // Open Fast Execution combobox and enter a custom unlisted model ID.
    const lightCombobox = screen.getByRole("combobox", {
      name: /Fast Execution & Translation Model/,
    });
    fireEvent.focus(lightCombobox);
    fireEvent.change(lightCombobox, {
      target: { value: "openai:my-custom-vlm" },
    });
    fireEvent.click(
      screen.getByRole("option", {
        name: /Use custom model: openai:my-custom-vlm/,
      }),
    );

    // Open Entrance Router combobox: regular VLMs are excluded; OpenRouter native Decision
    // model (typesafe/jev-1.16) and Keyword Fallback are both available.
    const decisionCombobox = screen.getByRole("combobox", {
      name: /Entrance Router Model/,
    });
    fireEvent.focus(decisionCombobox);
    expect(
      screen.queryByRole("option", { name: /Qwen\/Qwen3-VL-30B-A3B-Instruct/ }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: /typesafe\/jev-1\.16/ }),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("option", { name: /None — Use Keyword Fallback/ }),
    );

    fireEvent.click(
      screen.getByRole("button", { name: "Save Model Preferences" }),
    );
    await waitFor(() => {
      expect(patchBodies[patchBodies.length - 1]).toMatchObject({
        medium_model_spec: "openai:my-custom-vlm",
        fast_model_spec: "openai:my-custom-vlm",
        utility_model_spec: null,
        agent_model: null,
        decision_model_spec: "disabled",
      });
    });

    // General tab: toggle proactive commentary & telemetry checkboxes and save.
    fireEvent.click(screen.getByRole("button", { name: "General" }));
    expect(
      screen.queryByRole("group", { name: "Select default game pacing preset" }),
    ).toBeNull();
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: /Allow occasional proactive companion remarks/,
      }),
    );
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: /Show model & latency details on messages/,
      }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Save General Settings" }),
    );
    await waitFor(() => {
      expect(patchBodies[patchBodies.length - 1]).toMatchObject({
        proactive_commentary_enabled: true,
        show_telemetry: true,
        enable_session_log_default: true,
      });
    });
  });

  it("configures shortcuts & voice input tab, tests mic transcription, and supports composer hold-to-talk Mic button", async () => {
    const sources: MockEventSource[] = [];
    const fetchCalls: Array<{ method: string; url: string; body: unknown }> = [];
    const baseSettings = makeSettingsView();

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        fetchCalls.push({ method, url, body });

        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(baseSettings), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/audio/devices")) {
          return new Response(
            JSON.stringify({
              selected_device: null,
              selected_output_device: null,
              selected_input_device: null,
              devices: [],
              output_devices: [],
              input_devices: [
                {
                  name: "UGREEN USB MIC",
                  host_api: "Windows WASAPI",
                  is_default: true,
                  is_wasapi: true,
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          return new Response(
            JSON.stringify({
              settings: baseSettings,
              hot_reload: {
                volume_applied_live: false,
                tts_config_applied: false,
                requires_session_restart_for_models: false,
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/voice/test")) {
          return new Response(
            JSON.stringify({
              ok: true,
              device_name: "UGREEN USB MIC",
              duration_seconds: 3.0,
              rms_level: 0.12,
              peak_level: 0.45,
              silence_detected: false,
              transcript: "测试一下语音识别",
              stt_provider: "gemini",
              stt_model: "gemini-3.5-transcribe",
              stt_latency_seconds: 0.52,
              error: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/voice/ptt/start")) {
          return new Response(
            JSON.stringify({
              ok: true,
              already_recording: false,
              voice: {
                state: "recording",
                trigger_mode: "hold",
                input_device: "UGREEN USB MIC",
                started_at_epoch: 1001,
                duration_seconds: null,
                rms_level: null,
                last_transcript: null,
                last_stt_latency_seconds: null,
                last_stt_model: null,
                error_message: null,
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.endsWith("/api/voice/ptt/stop")) {
          return new Response(
            JSON.stringify({
              ok: true,
              accepted: true,
              reason: "transcribing",
              voice: {
                state: "transcribing",
                trigger_mode: "hold",
                input_device: "UGREEN USB MIC",
                started_at_epoch: null,
                duration_seconds: 1.5,
                rms_level: 0.1,
                last_transcript: null,
                last_stt_latency_seconds: null,
                last_stt_model: null,
                error_message: null,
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

    // Hold-to-talk Mic button in QuestionComposer calls /api/voice/ptt/start and /stop.
    const micButton = await screen.findByRole("button", {
      name: "Hold to speak voice question",
    });
    fireEvent.pointerDown(micButton, { button: 0, pointerId: 1 });
    expect(
      await screen.findByText(/Listening\.\.\. Release to transcribe and send/),
    ).toBeInTheDocument();

    fireEvent.pointerUp(micButton, { button: 0, pointerId: 1 });
    expect(await screen.findByText("Transcribing speech...")).toBeInTheDocument();

    // Emit voice-origin user_message -> renders Voice badge on user bubble.
    act(() => {
      sources[0].emitNamedEvent({
        event_id: 2,
        event_type: "user_message",
        timestamp_epoch: 1003,
        timestamp_iso: null,
        payload: {
          question_id: 1,
          text: "帮我查一下新版本装备",
          tier: "agent",
          frame_sequence: null,
          input_source: "voice",
        },
      });
    });
    expect(screen.getByTitle("Voice question")).toBeInTheDocument();

    // Open Settings -> Shortcuts & Voice tab.
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Shortcuts & Voice" }),
    );

    expect(
      await screen.findByRole("option", { name: /UGREEN USB MIC/ }),
    ).toBeInTheDocument();

    // Verify single-scroller layout & relative positioning on RadioPills so sr-only
    // inputs never escape into an outer document scrollbar.
    const settingsSection = screen.getByLabelText("App Settings");
    expect(settingsSection.className).toContain("overflow-clip");
    const verticalScrollers = settingsSection.querySelectorAll(".overflow-y-auto");
    expect(verticalScrollers).toHaveLength(1);
    expect(verticalScrollers[0].className).toContain("relative");
    expect(verticalScrollers[0].className).toContain("overscroll-contain");
    for (const fieldset of settingsSection.querySelectorAll("fieldset")) {
      expect(fieldset.className).toContain("relative");
    }
    for (const radioInput of settingsSection.querySelectorAll('input[type="radio"]')) {
      expect(radioInput.parentElement?.className).toContain("relative");
    }

    // Rebind PTT shortcut to F6 via key capture.
    const capturePttButton = screen.getByRole("button", {
      name: "Record shortcut for Push-to-Talk / Voice Question",
    });
    fireEvent.click(capturePttButton);
    act(() => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "F6", code: "F6", bubbles: true }),
      );
    });
    expect(capturePttButton).toHaveTextContent("F6");

    // In-game voice reply tier selector is removed; Pause shortcut is hidden when proactive commentary is off.
    expect(
      screen.queryByRole("group", { name: "Select in-game voice reply tier" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", {
        name: "Record shortcut for Pause / Resume Auto-Watch",
      }),
    ).toBeNull();

    // Save shortcuts (always dispatches voice_in_game_mode: "agent").
    fireEvent.click(
      screen.getByRole("button", { name: "Save Shortcuts & Voice" }),
    );
    await waitFor(() => {
      expect(
        fetchCalls.some(
          (call) =>
            call.url.endsWith("/api/settings") &&
            call.method === "PATCH" &&
            (call.body as Record<string, unknown>)?.shortcut_ptt === "F6" &&
            (call.body as Record<string, unknown>)?.voice_in_game_mode === "agent",
        ),
      ).toBe(true);
    });

    // Run 3-second mic & STT diagnostic test.
    fireEvent.click(
      screen.getByRole("button", { name: "Test Mic & STT (3s)" }),
    );
    expect(await screen.findByText("测试一下语音识别")).toBeInTheDocument();
  });

  it("lets users switch between 6 color palettes and pick overlay position presets in General Settings", async () => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });

    let capturedEventSource: MockEventSource | null = null;
    const fetchCalls: { url: string; method: string; body: unknown }[] = [];
    let currentSettings = makeSettingsView({
      values: {
        ...makeSettingsView().values,
        color_palette: "cyber_indigo",
        shortcut_overlay_toggle: "Alt+Shift+O",
      },
    });

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        const parsedBody =
          typeof init?.body === "string" ? JSON.parse(init.body) : null;
        fetchCalls.push({ url, method, body: parsedBody });

        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(currentSettings), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          const patch = parsedBody as Record<string, unknown>;
          currentSettings = {
            ...currentSettings,
            values: {
              ...currentSettings.values,
              ...(typeof patch.color_palette === "string"
                ? { color_palette: patch.color_palette as typeof currentSettings.values.color_palette }
                : {}),
            },
          };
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
        return new Response("{}", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      },
    ) as unknown as typeof fetch;

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "http://127.0.0.1:8000",
          fetchImplementation: mockFetch,
          eventSourceFactory: (url) => {
            capturedEventSource = new MockEventSource(url);
            return capturedEventSource;
          },
        }}
      />,
    );

    act(() => {
      capturedEventSource?.emitOpen();
      capturedEventSource?.emitNamedEvent({
        event_id: 1,
        event_type: "snapshot",
        timestamp_epoch: 1000,
        timestamp_iso: null,
        payload: makeIdleSnapshot(),
      });
    });

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(await screen.findByRole("button", { name: /General/i }));

    // All 6 curated color palettes render as radio options.
    const paletteRadios = await screen.findAllByRole("radio");
    expect(
      paletteRadios.filter((el) => el.hasAttribute("data-palette-option")),
    ).toHaveLength(6);

    const auroraOption = screen.getByRole("radio", { name: /Aurora Cyan/i });
    fireEvent.click(auroraOption);

    expect(document.documentElement.dataset.palette).toBe("aurora_cyan");
    await waitFor(() => {
      expect(
        fetchCalls.some(
          (call) =>
            call.url.endsWith("/api/settings") &&
            call.method === "PATCH" &&
            (call.body as Record<string, unknown>)?.color_palette ===
              "aurora_cyan",
        ),
      ).toBe(true);
    });

    // Overlay corner presets & hotkey drag hint appear in General Settings.
    expect(screen.getByText(/Alt\+Shift\+O/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Bottom Right" }));
    const savedAnchor = window.localStorage.getItem(
      "game_assistance.overlay_anchor.default",
    );
    expect(savedAnchor).toContain('"alignX":"right"');
    expect(savedAnchor).toContain('"alignY":"bottom"');
  });
});
