import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { GameWikiDialog } from "../components/GameWikiDialog";

describe("GameWikiDialog", () => {
  it("loads, previews, edits/saves, and AI-rebuilds a game wiki", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.startsWith("/api/wiki") && method === "GET") {
        return new Response(
          JSON.stringify({
            game_slug: "dota-2",
            game_name: "Dota 2",
            pacing: "fast",
            has_custom_wiki: true,
            hud_regions_count: 5,
            updated_at_iso: "2026-12-27T18:00:17-05:00",
            wiki_markdown: "# Dota 2\n\n- OpenDota API: `api.opendota.com`",
            state_template_markdown: "- **Side**: Radiant",
            available_games: [
              {
                game_slug: "dota-2",
                game_name: "Dota 2",
                pacing: "fast",
                has_custom_wiki: true,
                hud_regions_count: 5,
                updated_at_iso: "2026-12-27T18:00:17-05:00",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === "/api/wiki" && method === "PATCH") {
        return new Response(
          JSON.stringify({
            game_slug: "dota-2",
            game_name: "Dota 2",
            pacing: "fast",
            has_custom_wiki: true,
            hud_regions_count: 5,
            updated_at_iso: "2026-12-27T18:05:00-05:00",
            wiki_markdown: "# Dota 2\nUpdated notes",
            state_template_markdown: "- **Side**: Radiant",
            available_games: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === "/api/wiki/build" && method === "POST") {
        return new Response(
          JSON.stringify({
            game_slug: "dota-2",
            game_name: "Dota 2",
            pacing: "fast",
            has_custom_wiki: true,
            hud_regions_count: 5,
            updated_at_iso: "2026-12-27T18:06:00-05:00",
            wiki_markdown: "# Dota 2\nFresh OpenDota Guide",
            state_template_markdown: "- **Side**: Radiant",
            available_games: [],
            build_summary: {
              game_name: "Dota 2",
              game_slug: "dota-2",
              pacing: "fast",
              grounded_search_used: true,
              grounded_sources_count: 3,
              model: "gemini-4-helium",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("Not found", { status: 404 });
    });

    render(
      <GameWikiDialog
        open={true}
        onOpenChange={() => {}}
        activeGameSlug="dota-2"
        fetchImplementation={fetchMock as unknown as typeof fetch}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText(/api\.opendota\.com/i)).toBeInTheDocument();
    });

    // Switch to Edit mode and save.
    fireEvent.click(screen.getByRole("button", { name: /Edit Markdown/i }));
    const textarea = document.querySelector("textarea") as HTMLTextAreaElement;
    expect(textarea).toBeTruthy();
    fireEvent.change(textarea, { target: { value: "# Dota 2\nUpdated notes" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Wiki/i }));

    await waitFor(() => {
      expect(screen.getByText(/Saved and hot-reloaded/i)).toBeInTheDocument();
    });

    // Trigger AI rebuild.
    fireEvent.click(
      screen.getByRole("button", { name: /AI Build \/ Refresh Wiki/i }),
    );
    await waitFor(() => {
      expect(screen.getByText(/Fresh OpenDota Guide/i)).toBeInTheDocument();
    });
  });
});
