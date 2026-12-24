import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  askQuestion,
  clearChat,
  DEFAULT_LOCAL_BACKEND_BASE_URL,
  getConfiguredApiBaseUrl,
  isTauriRuntimeWindow,
  resolveApiUrl,
  sendChat,
  startSession,
} from "../apiClient";

describe("apiClient", () => {
  afterEach(() => {
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
  });

  it("resolves same-origin relative URLs and custom Tauri/host base URLs", () => {
    expect(resolveApiUrl("/api/events", "")).toBe("/api/events");
    expect(resolveApiUrl("/api/events", "http://127.0.0.1:8000/")).toBe(
      "http://127.0.0.1:8000/api/events",
    );
    expect(resolveApiUrl("api/session/ask", "http://localhost:8000")).toBe(
      "http://localhost:8000/api/session/ask",
    );
  });

  it("targets local FastAPI automatically inside Tauri WebView while keeping browser Vite proxy default", () => {
    const browserWindow = {
      location: { protocol: "http:", hostname: "localhost" },
    };
    const tauriWindowsHttpWindow = {
      location: { protocol: "http:", hostname: "tauri.localhost" },
    };
    const tauriWindowsHttpsWindow = {
      location: { protocol: "https:", hostname: "tauri.localhost" },
    };
    const tauriCustomSchemeWindow = {
      location: { protocol: "tauri:", hostname: "localhost" },
    };
    const tauriDevInjectedWindow = {
      location: { protocol: "http:", hostname: "localhost" },
      __TAURI_INTERNALS__: {},
    };

    expect(isTauriRuntimeWindow(browserWindow)).toBe(false);
    expect(getConfiguredApiBaseUrl(undefined, browserWindow)).toBe("");

    for (const tauriWindow of [
      tauriWindowsHttpWindow,
      tauriWindowsHttpsWindow,
      tauriCustomSchemeWindow,
      tauriDevInjectedWindow,
    ]) {
      expect(isTauriRuntimeWindow(tauriWindow)).toBe(true);
      expect(getConfiguredApiBaseUrl(undefined, tauriWindow)).toBe(
        DEFAULT_LOCAL_BACKEND_BASE_URL,
      );
      expect(getConfiguredApiBaseUrl("", tauriWindow)).toBe("");
      expect(
        getConfiguredApiBaseUrl("http://127.0.0.1:9000/", tauriWindow),
      ).toBe("http://127.0.0.1:9000");
    }

    // End-to-end check against jsdom global window when Tauri runtime injects __TAURI_INTERNALS__.
    expect(resolveApiUrl("/api/events")).toBe("/api/events");
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    expect(resolveApiUrl("/api/events")).toBe("http://127.0.0.1:8000/api/events");
    expect(resolveApiUrl("/api/events", "")).toBe("/api/events");
  });

  it("extracts FastAPI string and Pydantic 422 validation error details cleanly", async () => {
    const mockFetch400 = vi.fn(
      async () =>
        new Response(
          JSON.stringify({ detail: "Failed to find window: Missing" }),
          { status: 400, headers: { "Content-Type": "application/json" } },
        ),
    ) as unknown as typeof fetch;

    await expect(
      startSession(
        { window_name: "Missing" },
        { apiBaseUrl: "", fetchImplementation: mockFetch400 },
      ),
    ).rejects.toMatchObject({
      name: "ApiClientError",
      statusCode: 400,
      detail: "Failed to find window: Missing",
    });

    const mockFetch422 = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            detail: [
              { loc: ["body", "text"], msg: "Value error, text must not be empty." },
            ],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
    ) as unknown as typeof fetch;

    try {
      await askQuestion(
        { text: "" },
        { apiBaseUrl: "", fetchImplementation: mockFetch422 },
      );
      expect.unreachable("Expected ApiClientError");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      const clientError = error as ApiClientError;
      expect(clientError.statusCode).toBe(422);
      expect(clientError.detail).toContain("text:");
    }
  });

  it("posts always-on chat messages to /api/chat and clears history via /api/chat/clear", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const mockFetch = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push({
          url,
          method: init?.method ?? "GET",
          body: init?.body ? JSON.parse(String(init.body)) : undefined,
        });
        if (url.endsWith("/api/chat")) {
          return new Response(
            JSON.stringify({
              question_id: 3,
              reply_id: 4,
              mode: "agent",
              origin: "agent_chat",
              frame_sequence: null,
              cancelled: false,
              text: "已整理好 Dota 2 Wiki。",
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

    const chatResult = await sendChat(
      { text: "帮我建 Dota 2 Wiki", mode: "agent", speak_tts: true },
      { apiBaseUrl: "http://127.0.0.1:8000", fetchImplementation: mockFetch },
    );
    expect(chatResult.origin).toBe("agent_chat");
    expect(chatResult.reply_id).toBe(4);

    const clearResult = await clearChat({
      apiBaseUrl: "http://127.0.0.1:8000",
      fetchImplementation: mockFetch,
    });
    expect(clearResult).toEqual({ cleared: true, chat_history: [] });

    expect(requests).toEqual([
      {
        url: "http://127.0.0.1:8000/api/chat",
        method: "POST",
        body: { text: "帮我建 Dota 2 Wiki", mode: "agent", speak_tts: true },
      },
      {
        url: "http://127.0.0.1:8000/api/chat/clear",
        method: "POST",
        body: undefined,
      },
    ]);
  });
});
