import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EventSourceLike } from "../hooks/useWatchSession";
import type { BackendStatusSnapshot } from "../lib/tauriDesktop";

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
  DESKTOP_LAYOUT_MODE_STORAGE_KEY,
  fetchDesktopBackendStatus,
  fetchDesktopShortcutStatuses,
  isTauriDesktopRuntime,
  readWindowAlwaysOnTop,
  setDesktopShortcutsSuspended,
  setWindowAlwaysOnTop,
  syncDesktopGlobalShortcuts,
} from "../lib/tauriDesktop";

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

describe("tauriDesktop integration", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
    mockInvoke.mockReset();
    mockIsAlwaysOnTop.mockReset();
    mockSetAlwaysOnTop.mockReset();
    mockSetSize.mockReset();
    mockGetCurrentWindow.mockClear();
  });

  afterEach(() => {
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
  });

  it("acts as a clean no-op in plain browser mode and hides the Always-on-Top Pin button", async () => {
    expect(isTauriDesktopRuntime()).toBe(false);
    expect(await readWindowAlwaysOnTop()).toBe(false);
    expect(await setWindowAlwaysOnTop(true)).toBe(false);
    expect(await fetchDesktopBackendStatus()).toBeNull();
    expect(
      await syncDesktopGlobalShortcuts({
        shortcut_ptt: "F8",
        shortcut_cancel: "Alt+Shift+X",
        shortcut_mute: "Alt+Shift+M",
        shortcut_pause: "Alt+Shift+P",
        voice_trigger_mode: "hold",
      }),
    ).toEqual([]);
    expect(await fetchDesktopShortcutStatuses()).toEqual([]);
    expect(await setDesktopShortcutsSuspended(true)).toBe(false);
    expect(mockGetCurrentWindow).not.toHaveBeenCalled();
    expect(mockInvoke).not.toHaveBeenCalled();

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => new StubEventSource(url),
        }}
      />,
    );

    expect(screen.queryByRole("button", { name: "Always on top" })).toBeNull();
    expect(
      screen.queryByRole("button", {
        name: "Toggle Standard and Compact companion layout",
      }),
    ).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("renders Always-on-Top Pin and Standard/Compact window layout toggle inside Tauri desktop shell", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    mockIsAlwaysOnTop.mockResolvedValue(false);
    mockSetAlwaysOnTop.mockResolvedValue(undefined);
    mockSetSize.mockResolvedValue(undefined);
    mockInvoke.mockResolvedValue({
      mode: "managed",
      base_url: "http://127.0.0.1:8000",
      managed_by_tauri: true,
      detail: "已自动启动本地 Python 后端",
    } satisfies BackendStatusSnapshot);

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => new StubEventSource(url),
        }}
      />,
    );

    const pinButton = screen.getByRole("button", { name: "Always on top" });
    expect(pinButton).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(pinButton);
    await waitFor(() => {
      expect(mockSetAlwaysOnTop).toHaveBeenCalledWith(true);
      expect(pinButton).toHaveAttribute("aria-pressed", "true");
    });

    fireEvent.click(pinButton);
    await waitFor(() => {
      expect(mockSetAlwaysOnTop).toHaveBeenCalledWith(false);
      expect(pinButton).toHaveAttribute("aria-pressed", "false");
    });

    const layoutButton = screen.getByRole("button", {
      name: "Toggle Standard and Compact companion layout",
    });
    expect(layoutButton).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(layoutButton);
    await waitFor(() => {
      expect(mockSetSize).toHaveBeenCalledWith(
        expect.objectContaining({ width: 420, height: 780 }),
      );
      expect(layoutButton).toHaveAttribute("aria-pressed", "true");
    });
    expect(window.localStorage.getItem(DESKTOP_LAYOUT_MODE_STORAGE_KEY)).toBe(
      "compact",
    );

    fireEvent.click(layoutButton);
    await waitFor(() => {
      expect(mockSetSize).toHaveBeenCalledWith(
        expect.objectContaining({ width: 1080, height: 720 }),
      );
      expect(layoutButton).toHaveAttribute("aria-pressed", "false");
    });
  });

  it("surfaces desktop backend supervisor starting and failed banners cleanly", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    mockIsAlwaysOnTop.mockResolvedValue(false);

    // Case 1: Backend reports "starting", then SSE connects -> banner disappears.
    const sources: StubEventSource[] = [];
    mockInvoke.mockResolvedValue({
      mode: "starting",
      base_url: "http://127.0.0.1:8000",
      managed_by_tauri: true,
      detail: "正在自动启动本地 Python 后端...",
    } satisfies BackendStatusSnapshot);

    const { unmount } = render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => {
            const source = new StubEventSource(url);
            sources.push(source);
            return source;
          },
        }}
      />,
    );

    expect(
      await screen.findByText("正在自动启动本地 Python 后端..."),
    ).toBeInTheDocument();

    act(() => {
      sources[0].emitOpen();
    });

    await waitFor(() => {
      expect(
        screen.queryByText("正在自动启动本地 Python 后端..."),
      ).not.toBeInTheDocument();
    });
    unmount();

    // Case 2: Backend reports "failed" (e.g. uv missing) -> surfaces alert banner.
    mockInvoke.mockResolvedValue({
      mode: "failed",
      base_url: "http://127.0.0.1:8000",
      managed_by_tauri: false,
      detail: "未找到 uv 可执行文件，请确认已安装 uv 并加入系统 PATH",
    } satisfies BackendStatusSnapshot);

    render(
      <App
        sessionOptions={{
          apiBaseUrl: "",
          eventSourceFactory: (url) => new StubEventSource(url),
        }}
      />,
    );

    const alertBanner = await screen.findByRole("alert");
    expect(alertBanner).toHaveTextContent("[backend_supervisor]");
    expect(alertBanner).toHaveTextContent("未找到 uv 可执行文件");
  });

  it("invokes Tauri global shortcut sync and suspend commands inside desktop runtime", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    mockInvoke.mockResolvedValueOnce([
      {
        action: "push_to_talk",
        shortcut: "F8",
        state: "registered",
        detail: "已注册全局热键 F8",
      },
    ]);
    mockInvoke.mockResolvedValueOnce(undefined);

    const statuses = await syncDesktopGlobalShortcuts({
      shortcut_ptt: "F8",
      shortcut_cancel: "Alt+Shift+X",
      shortcut_mute: "Alt+Shift+M",
      shortcut_pause: "Alt+Shift+P",
      voice_trigger_mode: "hold",
    });
    expect(statuses).toHaveLength(1);
    expect(statuses[0].state).toBe("registered");
    expect(mockInvoke).toHaveBeenCalledWith("sync_global_shortcuts", {
      request: {
        shortcut_ptt: "F8",
        shortcut_cancel: "Alt+Shift+X",
        shortcut_mute: "Alt+Shift+M",
        shortcut_pause: "Alt+Shift+P",
        voice_trigger_mode: "hold",
      },
    });

    expect(await setDesktopShortcutsSuspended(true)).toBe(true);
    expect(mockInvoke).toHaveBeenCalledWith("set_global_shortcuts_suspended", {
      suspended: true,
    });
  });

  it("reconnects SSE and routes REST requests to a dynamic relocated backend port reported by Tauri", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ =
      {};
    mockIsAlwaysOnTop.mockResolvedValue(false);
    mockInvoke.mockResolvedValue({
      mode: "managed",
      base_url: "http://127.0.0.1:54321",
      managed_by_tauri: true,
      detail: "已自动启动本地 Python 后端 (127.0.0.1:54321)",
    } satisfies BackendStatusSnapshot);

    const openedEventSources: StubEventSource[] = [];
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => "{}",
    }));

    render(
      <App
        sessionOptions={{
          eventSourceFactory: (url) => {
            const source = new StubEventSource(url);
            openedEventSources.push(source);
            return source;
          },
          fetchImplementation: fetchMock as unknown as typeof fetch,
        }}
      />,
    );

    await waitFor(() => {
      expect(
        openedEventSources.some(
          (source) => source.url === "http://127.0.0.1:54321/api/events",
        ),
      ).toBe(true);
    });

    const relocatedSource = openedEventSources.find(
      (source) => source.url === "http://127.0.0.1:54321/api/events",
    );
    expect(relocatedSource).toBeDefined();

    act(() => {
      relocatedSource?.emitOpen();
    });

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "http://127.0.0.1:54321/api/settings",
        expect.objectContaining({ method: "GET" }),
      );
    });
  });
});
