import { describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  askQuestion,
  resolveApiUrl,
  startSession,
} from "../apiClient";

describe("apiClient", () => {
  it("resolves same-origin relative URLs and custom Tauri/host base URLs", () => {
    expect(resolveApiUrl("/api/events", "")).toBe("/api/events");
    expect(resolveApiUrl("/api/events", "http://127.0.0.1:8000/")).toBe(
      "http://127.0.0.1:8000/api/events",
    );
    expect(resolveApiUrl("api/session/ask", "http://localhost:8000")).toBe(
      "http://localhost:8000/api/session/ask",
    );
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
});
