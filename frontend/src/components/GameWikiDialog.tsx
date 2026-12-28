import { BookOpen, Eye, Loader2, Pencil, Save, Sparkles } from "lucide-react";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Streamdown } from "streamdown/core";
import { useI18n } from "../i18n";
import {
  buildGameWiki,
  fetchGameWiki,
  updateGameWiki,
} from "../lib/apiClient";
import { cn } from "../lib/cn";
import type {
  GameWikiViewPayload,
  PacingMode,
} from "../types/events";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "./ui/dialog";

export interface GameWikiDialogProps {
  open: boolean;
  onOpenChange: (nextOpen: boolean) => void;
  activeGameSlug?: string | null;
  apiBaseUrl?: string;
  fetchImplementation?: typeof fetch;
}

export function GameWikiDialog({
  open,
  onOpenChange,
  activeGameSlug,
  apiBaseUrl,
  fetchImplementation,
}: GameWikiDialogProps) {
  const { t } = useI18n();
  const gameNameInputId = useId();
  const focusTopicInputId = useId();
  const editorTextareaId = useId();

  const [wikiView, setWikiView] = useState<GameWikiViewPayload | null>(null);
  const [gameNameInput, setGameNameInput] = useState("");
  const [focusTopicInput, setFocusTopicInput] = useState("");
  const [draftMarkdown, setDraftMarkdown] = useState("");
  const [draftPacing, setDraftPacing] = useState<PacingMode>("balanced");
  const [activeMode, setActiveMode] = useState<"preview" | "edit">("preview");
  const [isLoading, setIsLoading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isBuilding, setIsBuilding] = useState(false);
  const [statusMessage, setStatusMessage] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  const loadWiki = useCallback(
    async (requestedGameName?: string | null) => {
      setIsLoading(true);
      setStatusMessage(null);
      try {
        const result = await fetchGameWiki(requestedGameName, {
          apiBaseUrl,
          fetchImplementation,
        });
        setWikiView(result);
        setGameNameInput(result.game_name || result.game_slug);
        setDraftMarkdown(result.wiki_markdown);
        setDraftPacing(result.pacing);
      } catch (error) {
        setStatusMessage({
          kind: "error",
          text:
            error instanceof Error && error.message
              ? error.message
              : t("wiki.loadError"),
        });
      } finally {
        setIsLoading(false);
      }
    },
    [apiBaseUrl, fetchImplementation, t],
  );

  useEffect(() => {
    if (!open) {
      return;
    }
    setActiveMode("preview");
    void loadWiki(activeGameSlug ?? null);
  }, [open, activeGameSlug, loadWiki]);

  const handleLoadSubmit = (formEvent: FormEvent<HTMLFormElement>) => {
    formEvent.preventDefault();
    const cleaned = gameNameInput.trim();
    if (!cleaned) {
      return;
    }
    void loadWiki(cleaned);
  };

  const handleSelectProfile = (gameSlug: string) => {
    void loadWiki(gameSlug);
  };

  const handleSaveWiki = async () => {
    const targetName = (gameNameInput.trim() || wikiView?.game_name || wikiView?.game_slug || "").trim();
    if (!targetName || isSaving || isBuilding) {
      return;
    }
    setIsSaving(true);
    setStatusMessage(null);
    try {
      const updated = await updateGameWiki(
        {
          game_name: targetName,
          wiki_markdown: draftMarkdown,
          pacing: draftPacing,
        },
        { apiBaseUrl, fetchImplementation },
      );
      setWikiView(updated);
      setGameNameInput(updated.game_name || updated.game_slug);
      setDraftMarkdown(updated.wiki_markdown);
      setDraftPacing(updated.pacing);
      setStatusMessage({
        kind: "success",
        text: t("wiki.savedSuccess"),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("wiki.saveError"),
      });
    } finally {
      setIsSaving(false);
    }
  };

  const handleBuildWiki = async () => {
    const targetName = (gameNameInput.trim() || wikiView?.game_name || wikiView?.game_slug || "").trim();
    if (!targetName || isBuilding || isSaving) {
      return;
    }
    setIsBuilding(true);
    setStatusMessage(null);
    try {
      const built = await buildGameWiki(
        {
          game_name: targetName,
          focus_topic: focusTopicInput.trim(),
        },
        { apiBaseUrl, fetchImplementation },
      );
      setWikiView(built);
      setGameNameInput(built.game_name || built.game_slug);
      setDraftMarkdown(built.wiki_markdown);
      setDraftPacing(built.pacing);
      setActiveMode("preview");
      setStatusMessage({
        kind: "success",
        text: t("wiki.builtSuccess", {
          model: built.build_summary?.model || "AI",
          sources: built.build_summary?.grounded_sources_count ?? 0,
        }),
      });
    } catch (error) {
      setStatusMessage({
        kind: "error",
        text:
          error instanceof Error && error.message
            ? error.message
            : t("wiki.buildError"),
      });
    } finally {
      setIsBuilding(false);
    }
  };

  const isBusy = isLoading || isSaving || isBuilding;
  const hasMarkdown = draftMarkdown.trim().length > 0;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl h-[82vh]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <BookOpen className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>{t("wiki.title")}</span>
          </DialogTitle>
          <DialogDescription>{t("wiki.description")}</DialogDescription>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden px-4 py-3">
          {/* Profile selector + manual game lookup */}
          <form
            onSubmit={handleLoadSubmit}
            className="flex shrink-0 flex-wrap items-end gap-2"
          >
            <div className="min-w-[180px] flex-1 space-y-1">
              <label
                htmlFor={gameNameInputId}
                className="block text-[11px] font-medium text-muted-foreground"
              >
                {t("wiki.gameNameLabel")}
              </label>
              <input
                id={gameNameInputId}
                type="text"
                value={gameNameInput}
                spellCheck={false}
                placeholder={t("wiki.gameNamePlaceholder")}
                onChange={(changeEvent) =>
                  setGameNameInput(changeEvent.target.value)
                }
                className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-primary"
              />
            </div>
            <Button
              type="submit"
              variant="secondary"
              size="sm"
              disabled={isBusy || !gameNameInput.trim()}
              className="h-8"
            >
              {t("wiki.loadButton")}
            </Button>
          </form>

          {wikiView && wikiView.available_games.length > 0 ? (
            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-muted-foreground">
                {t("wiki.availableGames")}:
              </span>
              {wikiView.available_games.map((profile) => {
                const isSelected = profile.game_slug === wikiView.game_slug;
                return (
                  <button
                    key={profile.game_slug}
                    type="button"
                    onClick={() => handleSelectProfile(profile.game_slug)}
                    className={cn(
                      "rounded-full border px-2.5 py-0.5 text-[11px] transition-colors cursor-pointer",
                      isSelected
                        ? "border-primary/60 bg-primary/15 text-primary font-medium"
                        : "border-border bg-background/60 text-muted-foreground hover:text-foreground hover:bg-muted/50",
                    )}
                  >
                    {profile.game_name}
                    {profile.has_custom_wiki ? " ●" : ""}
                  </button>
                );
              })}
            </div>
          ) : null}

          {/* Badges + AI Rebuild Strip */}
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-lg border border-border/80 bg-background/50 p-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge
                variant={wikiView?.has_custom_wiki ? "success" : "muted"}
                className="font-mono text-[10px]"
              >
                {wikiView?.has_custom_wiki
                  ? t("wiki.badgeCustom")
                  : t("wiki.badgeDefault")}
              </Badge>
              <Badge variant="muted" className="font-mono text-[10px]">
                {draftPacing}
              </Badge>
              <Badge variant="muted" className="font-mono text-[10px]">
                {t("wiki.badgeOcr", {
                  count: wikiView?.hud_regions_count ?? 0,
                })}
              </Badge>
              {wikiView?.updated_at_iso ? (
                <span className="font-mono text-[10px] text-muted-foreground">
                  {t("wiki.badgeUpdated", {
                    time: wikiView.updated_at_iso.slice(0, 16).replace("T", " "),
                  })}
                </span>
              ) : null}
            </div>

            <div className="flex flex-1 flex-wrap items-center justify-end gap-2 min-w-[220px]">
              <input
                id={focusTopicInputId}
                type="text"
                value={focusTopicInput}
                aria-label={t("wiki.focusLabel")}
                placeholder={t("wiki.focusPlaceholder")}
                onChange={(changeEvent) =>
                  setFocusTopicInput(changeEvent.target.value)
                }
                className="h-7 min-w-[160px] flex-1 rounded-md border border-border bg-background px-2 text-[11px] text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-primary"
              />
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={isBusy || !gameNameInput.trim()}
                onClick={() => void handleBuildWiki()}
                className="h-7 shrink-0 px-2.5"
              >
                {isBuilding ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin"
                    aria-hidden="true"
                  />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {isBuilding ? t("wiki.building") : t("wiki.buildButton")}
              </Button>
            </div>
          </div>

          {statusMessage ? (
            <div
              role={statusMessage.kind === "error" ? "alert" : "status"}
              className={
                statusMessage.kind === "error"
                  ? "shrink-0 rounded-md border border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
                  : "shrink-0 rounded-md border border-success/40 bg-success/10 px-3 py-2 text-xs text-success"
              }
            >
              {statusMessage.text}
            </div>
          ) : null}

          {/* Mode Toggle: Preview / Edit */}
          <div className="flex shrink-0 items-center justify-between gap-2">
            <div className="inline-flex rounded-md border border-border bg-background/60 p-0.5">
              <button
                type="button"
                aria-pressed={activeMode === "preview"}
                onClick={() => setActiveMode("preview")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                  activeMode === "preview"
                    ? "bg-primary/15 text-primary"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                {t("wiki.tabPreview")}
              </button>
              <button
                type="button"
                aria-pressed={activeMode === "edit"}
                onClick={() => setActiveMode("edit")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                  activeMode === "edit"
                    ? "bg-primary/15 text-primary"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                {t("wiki.tabEdit")}
              </button>
            </div>

            {activeMode === "edit" ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={isBusy || !gameNameInput.trim()}
                onClick={() => void handleSaveWiki()}
                className="h-7 px-3"
              >
                {isSaving ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin"
                    aria-hidden="true"
                  />
                ) : (
                  <Save className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {isSaving ? t("wiki.saving") : t("wiki.saveButton")}
              </Button>
            ) : null}
          </div>

          {/* Scrollable content body */}
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain rounded-lg border border-border bg-background/60 p-3">
            {isLoading ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
                <Loader2
                  className="h-4 w-4 animate-spin text-primary"
                  aria-hidden="true"
                />
                <span>{t("wiki.loading")}</span>
              </div>
            ) : activeMode === "edit" ? (
              <textarea
                id={editorTextareaId}
                value={draftMarkdown}
                onChange={(changeEvent) =>
                  setDraftMarkdown(changeEvent.target.value)
                }
                spellCheck={false}
                className="h-full min-h-[260px] w-full resize-none bg-transparent font-mono text-xs leading-relaxed text-foreground focus:outline-none"
              />
            ) : hasMarkdown ? (
              <div className="prose-chat text-xs leading-relaxed text-foreground/95">
                <Streamdown>{draftMarkdown}</Streamdown>
              </div>
            ) : (
              <div className="flex h-full items-center justify-center px-6 text-center text-xs text-muted-foreground">
                {t("wiki.emptyBody")}
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
