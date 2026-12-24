import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { EventSourceLike } from "../hooks/useWatchSession";
import {
  APP_LANGUAGE_STORAGE_KEY,
  enMessages,
  zhCNMessages,
} from "../i18n";
import type {
  AppLanguage,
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

function makeSettings(language: AppLanguage): AppSettingsViewPayload {
  return {
    settings_path: "C:\\Users\\Test\\AppData\\Local\\GameAssistance\\settings.json",
    dpapi_supported: true,
    has_any_llm_key: true,
    active_session_running: false,
    api_keys: {
      gemini_api_key: {
        configured: true,
        source: "user_settings",
        masked_preview: "AIza...1234",
        storage_protection: "dpapi",
        has_env_fallback: false,
      },
      openrouter_api_key: {
        configured: true,
        source: "env",
        masked_preview: "sk-o...9999",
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
      app_language: language,
      default_pacing: "auto",
      default_video_mode: "dual_frame",
      enable_session_log_default: true,
    },
    overridden_fields: [],
    presets: {
      languages: [
        { id: "en", label: "English" },
        { id: "zh-CN", label: "简体中文" },
      ],
      tts_models: [],
      tts_voices: [],
      llm_models: {
        gemini: {},
        openrouter: {},
        openai: {},
      },
    },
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

function extractPlaceholders(template: string): string[] {
  const matches = template.match(/\{[a-zA-Z0-9_]+\}/g) ?? [];
  return [...new Set(matches)].sort();
}

describe("Bilingual i18n support (Task 018 Step 18b)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  afterEach(() => {
    window.localStorage.clear();
  });

  it("maintains strict 1:1 key and interpolation placeholder parity between en and zh-CN dictionaries", () => {
    const enKeys = Object.keys(enMessages).sort();
    const zhKeys = Object.keys(zhCNMessages).sort();
    expect(zhKeys).toEqual(enKeys);

    for (const key of enKeys) {
      const typedKey = key as keyof typeof enMessages;
      expect(enMessages[typedKey].trim().length).toBeGreaterThan(0);
      expect(zhCNMessages[typedKey].trim().length).toBeGreaterThan(0);
      expect(extractPlaceholders(zhCNMessages[typedKey])).toEqual(
        extractPlaceholders(enMessages[typedKey]),
      );
    }
  });

  it("defaults to English, toggles live to Simplified Chinese via Header and back via Settings General, syncs <html lang>, and patches /api/settings", async () => {
    const sources: MockEventSource[] = [];
    const patchPayloads: Array<Record<string, unknown>> = [];
    let currentLanguage: AppLanguage = "en";

    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/settings") && method === "GET") {
          return new Response(JSON.stringify(makeSettings(currentLanguage)), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.endsWith("/api/settings") && method === "PATCH") {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<
            string,
            unknown
          >;
          patchPayloads.push(parsed);
          if (parsed.app_language === "en" || parsed.app_language === "zh-CN") {
            currentLanguage = parsed.app_language;
          }
          return new Response(
            JSON.stringify({
              settings: makeSettings(currentLanguage),
              hot_reload: {
                volume_applied_live: false,
                tts_config_applied: false,
                language_applied_live: true,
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

    // Starts in English with <html lang="en"> and English activity pulse & controls.
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByText("No game window connected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start Watching" })).toBeInTheDocument();

    // One-click Header toggle switches to Simplified Chinese immediately & patches backend.
    const toZhButton = screen.getByRole("button", {
      name: "Switch interface and AI replies to 中文",
    });
    fireEvent.click(toZhButton);

    await waitFor(() => {
      expect(document.documentElement.lang).toBe("zh-CN");
      expect(patchPayloads).toContainEqual({ app_language: "zh-CN" });
    });
    expect(window.localStorage.getItem(APP_LANGUAGE_STORAGE_KEY)).toBe("zh-CN");
    expect(screen.getByText("尚未连接游戏窗口")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始观战" })).toBeInTheDocument();

    // Open Settings -> General -> switch back to English via RadioPills.
    fireEvent.click(screen.getByRole("button", { name: "应用设置" }));
    fireEvent.click(await screen.findByRole("button", { name: "常规默认" }));
    fireEvent.click(screen.getByRole("radio", { name: /English/ }));

    await waitFor(() => {
      expect(document.documentElement.lang).toBe("en");
      expect(patchPayloads).toContainEqual({ app_language: "en" });
    });
    expect(screen.getByText("General & Defaults")).toBeInTheDocument();
  });

  it("hydrates saved zh-CN preference from localStorage immediately on first paint before SSE connects", () => {
    window.localStorage.setItem(APP_LANGUAGE_STORAGE_KEY, "zh-CN");

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => new MockEventSource(url),
        }}
      />,
    );

    expect(document.documentElement.lang).toBe("zh-CN");
    expect(screen.getByText("正在连接本地服务...")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始观战" })).toBeInTheDocument();
  });
});
