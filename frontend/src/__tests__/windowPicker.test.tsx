import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EventSourceLike } from "../hooks/useWatchSession";
import type {
  BackendStatusSnapshot,
  CapturableWindowInfo,
  WindowThumbnailResult,
} from "../lib/tauriDesktop";

const mockInvoke = vi.fn();
const mockIsAlwaysOnTop = vi.fn();
const mockSetAlwaysOnTop = vi.fn();
const mockSetSize = vi.fn();
const mockGetCurrentWindow = vi.fn(() => ({
  isAlwaysOnTop: mockIsAlwaysOnTop,
  setAlwaysOnTop: mockSetAlwaysOnTop,
  setSize: mockSetSize,
}));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => mockInvoke(...args),
}));

vi.mock("@tauri-apps/api/window", () => ({
  getCurrentWindow: () => mockGetCurrentWindow(),
  LogicalSize: class MockLogicalSize {
    readonly width: number;
    readonly height: number;
    constructor(width: number, height: number) {
      this.width = width;
      this.height = height;
    }
  },
}));

import { App } from "../App";
import {
  ConnectWindowCard,
  RECENT_WINDOWS_STORAGE_KEY,
} from "../components/ConnectWindowCard";
import {
  captureDesktopWindowThumbnail,
  listDesktopCapturableWindows,
} from "../lib/tauriDesktop";

const FAKE_DOTA_PREVIEW_URL = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/";

const SAMPLE_WINDOWS: CapturableWindowInfo[] = [
  {
    hwnd: 196840,
    title: "Dota 2",
    process_name: "dota2.exe",
    process_id: 4201,
    width: 2560,
    height: 1440,
    is_minimized: false,
    is_likely_utility: false,
  },
  {
    hwnd: 288120,
    title: "VALORANT",
    process_name: null,
    process_id: 5110,
    width: 1920,
    height: 1080,
    is_minimized: false,
    is_likely_utility: false,
  },
  {
    hwnd: 312904,
    title: "Dota 2 Wiki - Google Chrome",
    process_name: "chrome.exe",
    process_id: 6220,
    width: 1600,
    height: 900,
    is_minimized: false,
    is_likely_utility: true,
  },
  {
    hwnd: 410512,
    title: "The Bazaar",
    process_name: "TheBazaar.exe",
    process_id: 7300,
    width: 2560,
    height: 1440,
    is_minimized: true,
    is_likely_utility: false,
  },
];

function makeSampleThumbnailMock() {
  return vi.fn(async (hwnd: number): Promise<WindowThumbnailResult> => {
    if (hwnd === 196840) {
      return {
        hwnd,
        status: "ok",
        data_url: FAKE_DOTA_PREVIEW_URL,
        width: 360,
        height: 203,
      };
    }
    if (hwnd === 288120) {
      return {
        hwnd,
        status: "blank_frame",
        data_url: null,
        width: 360,
        height: 203,
      };
    }
    return {
      hwnd,
      status: "unavailable",
      data_url: null,
      width: 0,
      height: 0,
    };
  });
}

class StubEventSource implements EventSourceLike {
  readonly url: string;
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  constructor(url: string) {
    this.url = url;
  }

  addEventListener(): void {}
  removeEventListener(): void {}
  close(): void {}

  emitOpen(): void {
    this.onopen?.(new Event("open"));
  }
}

describe("Visual Game Window Picker (Task 017)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
    mockInvoke.mockReset();
    mockIsAlwaysOnTop.mockReset();
    mockSetAlwaysOnTop.mockReset();
    mockSetSize.mockReset();
  });

  afterEach(() => {
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
  });

  it("keeps manual keyword flow in plain browser mode and treats desktop picker IPC as no-ops", async () => {
    expect(await listDesktopCapturableWindows()).toEqual([]);
    expect(await captureDesktopWindowThumbnail(196840)).toEqual({
      hwnd: 196840,
      status: "unavailable",
      data_url: null,
      width: 0,
      height: 0,
    });
    expect(mockInvoke).not.toHaveBeenCalled();

    const onStartSession = vi.fn().mockResolvedValue({});
    render(
      <ConnectWindowCard
        connectionState="connected"
        isDesktopShell={false}
        onStartSession={onStartSession}
      />,
    );

    expect(
      screen.queryByRole("button", { name: "Choose Game Window" }),
    ).not.toBeInTheDocument();

    const keywordInput = screen.getByLabelText("Game Window Title Keyword");
    fireEvent.change(keywordInput, { target: { value: "The Bazaar" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Watching" }));

    await waitFor(() => {
      expect(onStartSession).toHaveBeenCalledWith(
        expect.objectContaining({
          window_name: "The Bazaar",
        }),
      );
    });
    expect(onStartSession.mock.calls[0][0].window_hwnd).toBeUndefined();
  });

  it("enumerates and thumbnails non-minimized windows on click, shows blank/minimized placeholders, and fills card preview", async () => {
    const listWindows = vi
      .fn<() => Promise<CapturableWindowInfo[]>>()
      .mockResolvedValue(SAMPLE_WINDOWS);
    const captureThumbnail = makeSampleThumbnailMock();
    const onStartSession = vi.fn().mockResolvedValue({});

    render(
      <ConnectWindowCard
        connectionState="connected"
        isDesktopShell
        listCapturableWindows={listWindows}
        captureWindowThumbnail={captureThumbnail}
        onStartSession={onStartSession}
      />,
    );

    // Privacy check: never enumerates or captures thumbnails before explicit click.
    expect(listWindows).not.toHaveBeenCalled();
    expect(captureThumbnail).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Choose Game Window" }));

    await waitFor(() => {
      expect(listWindows).toHaveBeenCalledTimes(1);
    });

    expect(await screen.findByText("Dota 2")).toBeInTheDocument();
    expect(screen.getByText("dota2.exe")).toBeInTheDocument();
    expect(screen.getByText("Protected process")).toBeInTheDocument();
    expect(screen.getByText("App")).toBeInTheDocument();
    expect(screen.getByText("Minimized")).toBeInTheDocument();

    // Wait for async thumbnail pool to finish; minimized window (410512) must be skipped.
    await waitFor(() => {
      expect(captureThumbnail).toHaveBeenCalledTimes(3);
    });
    expect(captureThumbnail).not.toHaveBeenCalledWith(410512, expect.anything());
    expect(
      await screen.findByText("Preview unavailable for this renderer"),
    ).toBeInTheDocument();
    expect(screen.getByText("Minimized · Restore to preview")).toBeInTheDocument();

    const previewImages = document.querySelectorAll("img");
    expect(previewImages.length).toBeGreaterThanOrEqual(1);
    expect(previewImages[0].getAttribute("src")).toBe(FAKE_DOTA_PREVIEW_URL);

    // Search by process name narrows cards live.
    const searchInput = screen.getByLabelText("Filter by window title or process name");
    fireEvent.change(searchInput, { target: { value: "TheBazaar.exe" } });
    expect(screen.getByText("The Bazaar")).toBeInTheDocument();
    expect(screen.queryByText("VALORANT")).not.toBeInTheDocument();

    // Refresh calls enumerator and thumbnails again on demand.
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => {
      expect(listWindows).toHaveBeenCalledTimes(2);
    });

    // Clear search, select Dota 2 with loaded thumbnail, confirm selection -> carries preview into card.
    fireEvent.change(searchInput, { target: { value: "" } });
    fireEvent.click(await screen.findByRole("button", { name: /dota2\.exe/ }));
    fireEvent.click(screen.getByRole("button", { name: "Select Window" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(screen.getByText("HWND 196840")).toBeInTheDocument();
    const cardImage = document.querySelector("img");
    expect(cardImage?.getAttribute("src")).toBe(FAKE_DOTA_PREVIEW_URL);

    // User clicks Start Watching -> sends exact window_hwnd + game_name without window_name.
    fireEvent.click(screen.getByRole("button", { name: "Start Watching" }));

    await waitFor(() => {
      expect(onStartSession).toHaveBeenCalledWith(
        expect.objectContaining({
          window_hwnd: 196840,
          game_name: "Dota 2",
        }),
      );
    });
    expect(onStartSession.mock.calls[0][0].window_name).toBeUndefined();
    expect(
      JSON.parse(window.localStorage.getItem(RECENT_WINDOWS_STORAGE_KEY) ?? "[]"),
    ).toEqual(["Dota 2"]);
  });

  it("launches immediately on double-click inside the window picker dialog", async () => {
    const listWindows = vi.fn().mockResolvedValue(SAMPLE_WINDOWS);
    const captureThumbnail = makeSampleThumbnailMock();
    const onStartSession = vi.fn().mockResolvedValue({});

    render(
      <ConnectWindowCard
        connectionState="connected"
        isDesktopShell
        listCapturableWindows={listWindows}
        captureWindowThumbnail={captureThumbnail}
        onStartSession={onStartSession}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Choose Game Window" }));
    const dotaRow = await screen.findByRole("button", { name: /dota2\.exe/ });
    fireEvent.doubleClick(dotaRow);

    await waitFor(() => {
      expect(onStartSession).toHaveBeenCalledWith(
        expect.objectContaining({
          window_hwnd: 196840,
          game_name: "Dota 2",
        }),
      );
    });
    expect(onStartSession.mock.calls[0][0].window_name).toBeUndefined();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("switches cleanly back to manual window_name when clicking a recent chip or typing manually", async () => {
    window.localStorage.setItem(
      RECENT_WINDOWS_STORAGE_KEY,
      JSON.stringify(["Dota 2"]),
    );
    const listWindows = vi.fn().mockResolvedValue(SAMPLE_WINDOWS);
    const captureThumbnail = makeSampleThumbnailMock();
    const onStartSession = vi.fn().mockResolvedValue({});

    render(
      <ConnectWindowCard
        connectionState="connected"
        isDesktopShell
        listCapturableWindows={listWindows}
        captureWindowThumbnail={captureThumbnail}
        onStartSession={onStartSession}
      />,
    );

    // Pick a minimized window first and verify warning appears in card.
    fireEvent.click(screen.getByRole("button", { name: "Choose Game Window" }));
    fireEvent.click(await screen.findByRole("button", { name: /TheBazaar\.exe/ }));
    fireEvent.click(screen.getByRole("button", { name: "Select Window" }));
    expect(await screen.findByText("HWND 410512")).toBeInTheDocument();
    expect(
      screen.getByText(/This window is minimized\. Restore it first/),
    ).toBeInTheDocument();

    // Clicking recent chip clears selected HWND and expands manual keyword input.
    fireEvent.click(screen.getByRole("button", { name: "Dota 2" }));
    expect(screen.queryByText("HWND 410512")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Game Window Title Keyword")).toHaveValue("Dota 2");

    fireEvent.click(screen.getByRole("button", { name: "Start Watching" }));
    await waitFor(() => {
      expect(onStartSession).toHaveBeenCalledWith(
        expect.objectContaining({
          window_name: "Dota 2",
        }),
      );
    });
    expect(onStartSession.mock.calls[0][0].window_hwnd).toBeUndefined();
  });

  it("closes window picker dialog on Escape without firing POST /api/session/cancel", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    mockIsAlwaysOnTop.mockResolvedValue(false);
    mockInvoke.mockImplementation(async (command: string, args?: { hwnd?: number }) => {
      if (command === "get_backend_status") {
        return {
          mode: "managed",
          base_url: "http://127.0.0.1:8000",
          managed_by_tauri: true,
          detail: null,
        } satisfies BackendStatusSnapshot;
      }
      if (command === "list_capturable_windows") {
        return SAMPLE_WINDOWS;
      }
      if (command === "capture_window_thumbnail") {
        return {
          hwnd: args?.hwnd ?? 0,
          status: "ok",
          data_url: FAKE_DOTA_PREVIEW_URL,
          width: 360,
          height: 203,
        } satisfies WindowThumbnailResult;
      }
      if (command === "sync_global_shortcuts") {
        return [];
      }
      return null;
    });

    const fetchedUrls: string[] = [];
    const fetchStub: typeof fetch = async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      fetchedUrls.push(url);
      return new Response(JSON.stringify({}), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const sources: StubEventSource[] = [];
    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          fetchImplementation: fetchStub,
          eventSourceFactory: (url) => {
            const source = new StubEventSource(url);
            sources.push(source);
            return source;
          },
        }}
      />,
    );

    act(() => {
      sources[0].emitOpen();
    });

    fireEvent.click(screen.getByRole("button", { name: "Choose Game Window" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();

    fireEvent.keyDown(document.activeElement ?? document.body, {
      key: "Escape",
    });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(mockInvoke).toHaveBeenCalledWith("list_capturable_windows");
    expect(mockInvoke).toHaveBeenCalledWith(
      "capture_window_thumbnail",
      expect.objectContaining({ maxWidth: 360 }),
    );
    expect(
      fetchedUrls.some((url) => url.includes("/api/session/cancel")),
    ).toBe(false);
  });
});
