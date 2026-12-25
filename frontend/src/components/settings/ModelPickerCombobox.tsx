import { Check, ChevronDown, Eye, Search, Sparkles } from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type { ApiKeyProvider, DiscoveredModelPayload } from "../../types/events";

export interface SpecialModelOption {
  readonly value: string;
  readonly label: string;
  readonly hint?: string;
}

interface FlatOptionEntry {
  readonly key: string;
  readonly value: string;
  readonly isSpecial?: boolean;
  readonly isCustom?: boolean;
  readonly model?: DiscoveredModelPayload;
}

export interface ModelPickerComboboxProps {
  id?: string;
  value: string;
  onChange: (nextValue: string) => void;
  models: readonly DiscoveredModelPayload[];
  providerLabels: Record<ApiKeyProvider, string>;
  specialOption?: SpecialModelOption;
  recommendedSpec?: string | null;
  defaultVisionOnly?: boolean;
  allowCustomInput?: boolean;
  emptyHint?: string;
  disabled?: boolean;
  placeholder?: string;
  ariaLabel?: string;
}

export function ModelPickerCombobox({
  id,
  value,
  onChange,
  models,
  providerLabels,
  specialOption,
  recommendedSpec,
  defaultVisionOnly = true,
  allowCustomInput = true,
  emptyHint,
  disabled = false,
  placeholder,
  ariaLabel,
}: ModelPickerComboboxProps) {
  const { t } = useI18n();
  const generatedId = useId();
  const inputId = id ?? `${generatedId}-input`;
  const listboxId = `${generatedId}-listbox`;
  const containerReference = useRef<HTMLDivElement | null>(null);
  const inputReference = useRef<HTMLInputElement | null>(null);

  const [isOpen, setIsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [visionOnly, setVisionOnly] = useState(defaultVisionOnly);
  const [highlightedIndex, setHighlightedIndex] = useState(0);

  const selectedCatalogModel = useMemo(
    () => models.find((item) => item.spec === value) ?? null,
    [models, value],
  );

  const displayValue = useMemo(() => {
    if (specialOption && value === specialOption.value) {
      return specialOption.label;
    }
    if (selectedCatalogModel) {
      return selectedCatalogModel.spec;
    }
    return value;
  }, [selectedCatalogModel, specialOption, value]);

  // Outside pointer-down closes the open dropdown cleanly.
  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const handlePointerDown = (event: PointerEvent) => {
      if (
        containerReference.current &&
        !containerReference.current.contains(event.target as Node)
      ) {
        setIsOpen(false);
        setSearchQuery("");
      }
    };
    document.addEventListener("pointerdown", handlePointerDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
    };
  }, [isOpen]);

  const normalizedQuery = searchQuery.trim().toLowerCase();
  const hasAnyVisionModel = useMemo(
    () => models.some((item) => item.supports_vision),
    [models],
  );
  const effectiveVisionOnly = visionOnly && hasAnyVisionModel;

  const filteredModels = useMemo(() => {
    return models.filter((item) => {
      if (effectiveVisionOnly && !item.supports_vision) {
        return false;
      }
      if (!normalizedQuery) {
        return true;
      }
      return (
        item.spec.toLowerCase().includes(normalizedQuery) ||
        item.id.toLowerCase().includes(normalizedQuery) ||
        item.label.toLowerCase().includes(normalizedQuery) ||
        item.vendor_group.toLowerCase().includes(normalizedQuery) ||
        providerLabels[item.provider].toLowerCase().includes(normalizedQuery)
      );
    });
  }, [effectiveVisionOnly, models, normalizedQuery, providerLabels]);

  const groupedSections = useMemo(() => {
    const groups = new Map<string, DiscoveredModelPayload[]>();
    for (const model of filteredModels) {
      const groupTitle = `${providerLabels[model.provider]} · ${model.vendor_group}`;
      const existing = groups.get(groupTitle);
      if (existing) {
        existing.push(model);
      } else {
        groups.set(groupTitle, [model]);
      }
    }
    return Array.from(groups.entries()).map(([title, items]) => ({
      title,
      items,
    }));
  }, [filteredModels, providerLabels]);

  const trimmedQuery = searchQuery.trim();
  const exactMatchExists = useMemo(() => {
    if (!trimmedQuery) {
      return true;
    }
    const lowered = trimmedQuery.toLowerCase();
    if (specialOption && specialOption.value.toLowerCase() === lowered) {
      return true;
    }
    return models.some(
      (item) =>
        item.spec.toLowerCase() === lowered ||
        item.id.toLowerCase() === lowered,
    );
  }, [models, specialOption, trimmedQuery]);

  const flatOptions = useMemo<FlatOptionEntry[]>(() => {
    const entries: FlatOptionEntry[] = [];
    if (specialOption) {
      entries.push({
        key: `special:${specialOption.value}`,
        value: specialOption.value,
        isSpecial: true,
      });
    }
    for (const section of groupedSections) {
      for (const item of section.items) {
        entries.push({
          key: `model:${item.spec}`,
          value: item.spec,
          model: item,
        });
      }
    }
    if (allowCustomInput && trimmedQuery && !exactMatchExists) {
      entries.push({
        key: `custom:${trimmedQuery}`,
        value: trimmedQuery,
        isCustom: true,
      });
    }
    return entries;
  }, [allowCustomInput, exactMatchExists, groupedSections, specialOption, trimmedQuery]);

  useEffect(() => {
    if (isOpen) {
      setHighlightedIndex(0);
    }
  }, [isOpen, normalizedQuery, effectiveVisionOnly]);

  const commitSelection = (nextValue: string) => {
    onChange(nextValue);
    setIsOpen(false);
    setSearchQuery("");
  };

  const handleOpen = () => {
    if (disabled) {
      return;
    }
    setIsOpen(true);
    setSearchQuery("");
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") {
      if (isOpen) {
        // Prevent App.tsx's window-level Escape listener from closing Settings.
        event.preventDefault();
        event.stopPropagation();
        event.nativeEvent.stopImmediatePropagation();
        setIsOpen(false);
        setSearchQuery("");
      }
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!isOpen) {
        handleOpen();
        return;
      }
      if (flatOptions.length > 0) {
        setHighlightedIndex((previous) => (previous + 1) % flatOptions.length);
      }
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen) {
        handleOpen();
        return;
      }
      if (flatOptions.length > 0) {
        setHighlightedIndex((previous) =>
          previous <= 0 ? flatOptions.length - 1 : previous - 1,
        );
      }
      return;
    }
    if (event.key === "Enter") {
      if (!isOpen) {
        return;
      }
      event.preventDefault();
      const targetOption = flatOptions[highlightedIndex];
      if (targetOption) {
        commitSelection(targetOption.value);
      } else if (trimmedQuery) {
        commitSelection(trimmedQuery);
      }
    }
  };

  const optionIndexByKey = useMemo(() => {
    const indexMap = new Map<string, number>();
    flatOptions.forEach((entry, index) => {
      indexMap.set(entry.key, index);
    });
    return indexMap;
  }, [flatOptions]);

  return (
    <div ref={containerReference} className="relative">
      <div className="relative flex items-center">
        <Search
          className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground"
          aria-hidden="true"
        />
        <input
          ref={inputReference}
          id={inputId}
          type="text"
          role="combobox"
          aria-label={ariaLabel}
          aria-expanded={isOpen}
          aria-controls={isOpen ? listboxId : undefined}
          aria-autocomplete="list"
          disabled={disabled}
          value={isOpen ? searchQuery : displayValue}
          placeholder={
            isOpen
              ? t("settings.providers.searchPlaceholder")
              : (placeholder ?? t("settings.providers.comboboxPlaceholder"))
          }
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="none"
          spellCheck={false}
          onFocus={handleOpen}
          onChange={(changeEvent) => {
            if (!isOpen) {
              setIsOpen(true);
            }
            setSearchQuery(changeEvent.target.value);
          }}
          onKeyDown={handleKeyDown}
          className={cn(
            "w-full rounded-md border border-border bg-input py-2 pl-8 pr-8 font-mono text-xs text-foreground placeholder:font-sans placeholder:text-muted-foreground/75 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary",
            disabled && "cursor-not-allowed opacity-60",
          )}
        />
        <button
          type="button"
          tabIndex={-1}
          aria-hidden="true"
          disabled={disabled}
          onClick={() => {
            if (isOpen) {
              setIsOpen(false);
              setSearchQuery("");
            } else {
              handleOpen();
              inputReference.current?.focus();
            }
          }}
          className="absolute right-2 inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground hover:text-foreground cursor-pointer"
        >
          <ChevronDown
            className={cn(
              "h-3.5 w-3.5 transition-transform duration-150",
              isOpen && "rotate-180",
            )}
          />
        </button>
      </div>

      {/* Render the scrollable listbox ONLY while open to keep SettingsView single-scroller. */}
      {isOpen ? (
        <div
          className="absolute z-40 mt-1 w-full rounded-md border border-border bg-card shadow-lg"
        >
          <div className="flex items-center justify-between gap-2 border-b border-border/70 px-2.5 py-1.5 text-[11px] text-muted-foreground">
            <span className="truncate">
              {models.length === 0
                ? (emptyHint ?? t("settings.providers.emptyCatalogHint"))
                : `${filteredModels.length} / ${models.length}`}
            </span>
            {hasAnyVisionModel ? (
              <label className="inline-flex shrink-0 select-none items-center gap-1.5 cursor-pointer hover:text-foreground">
                <input
                  type="checkbox"
                  checked={visionOnly}
                  onChange={(changeEvent) =>
                    setVisionOnly(changeEvent.target.checked)
                  }
                  className="h-3 w-3 rounded border-border"
                />
                <Eye className="h-3 w-3" aria-hidden="true" />
                <span>{t("settings.providers.visionOnly")}</span>
              </label>
            ) : null}
          </div>

          <div
            id={listboxId}
            role="listbox"
            className="max-h-72 overflow-y-auto overscroll-contain p-1 space-y-1"
          >
            {specialOption ? (
              <button
                type="button"
                role="option"
                aria-selected={value === specialOption.value}
                onMouseEnter={() =>
                  setHighlightedIndex(
                    optionIndexByKey.get(`special:${specialOption.value}`) ?? 0,
                  )
                }
                onClick={() => commitSelection(specialOption.value)}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded px-2.5 py-1.5 text-left text-xs cursor-pointer",
                  highlightedIndex ===
                    (optionIndexByKey.get(`special:${specialOption.value}`) ?? 0)
                    ? "bg-primary/15 text-foreground"
                    : "hover:bg-muted/70 text-foreground",
                )}
              >
                <div className="min-w-0">
                  <div className="font-medium truncate">
                    {specialOption.label}
                  </div>
                  {specialOption.hint ? (
                    <div className="text-[11px] text-muted-foreground truncate">
                      {specialOption.hint}
                    </div>
                  ) : null}
                </div>
                {value === specialOption.value ? (
                  <Check
                    className="h-3.5 w-3.5 shrink-0 text-primary"
                    aria-hidden="true"
                  />
                ) : null}
              </button>
            ) : null}

            {groupedSections.map((section) => (
              <div key={section.title} className="space-y-0.5 pt-1">
                <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                  {section.title}
                </div>
                {section.items.map((item) => {
                  const optionKey = `model:${item.spec}`;
                  const index = optionIndexByKey.get(optionKey) ?? -1;
                  const isSelected = value === item.spec;
                  const isRecommended = recommendedSpec === item.spec;
                  return (
                    <button
                      key={optionKey}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onMouseEnter={() => setHighlightedIndex(index)}
                      onClick={() => commitSelection(item.spec)}
                      className={cn(
                        "flex w-full items-center justify-between gap-2 rounded px-2.5 py-1.5 text-left text-xs cursor-pointer",
                        highlightedIndex === index
                          ? "bg-primary/15 text-foreground"
                          : "hover:bg-muted/70 text-foreground",
                      )}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate font-mono text-[11px]">
                            {item.id}
                          </span>
                          {isRecommended ? (
                            <span className="inline-flex items-center gap-0.5 rounded bg-primary/15 px-1.5 py-0.2 text-[10px] font-medium text-primary">
                              <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                              {t("settings.providers.recommendedTag")}
                            </span>
                          ) : null}
                          {item.is_decision_specialist ? (
                            <span className="rounded bg-success/15 px-1.5 py-0.2 text-[10px] font-medium text-success">
                              {t("settings.providers.decisionTag")}
                            </span>
                          ) : null}
                          {item.supports_vision && !item.is_decision_specialist ? (
                            <span className="rounded bg-muted px-1.5 py-0.2 text-[10px] text-muted-foreground">
                              {t("settings.providers.visionTag")}
                            </span>
                          ) : null}
                        </div>
                        {item.label !== item.id ? (
                          <div className="truncate text-[11px] text-muted-foreground">
                            {item.label}
                          </div>
                        ) : null}
                      </div>
                      {isSelected ? (
                        <Check
                          className="h-3.5 w-3.5 shrink-0 text-primary"
                          aria-hidden="true"
                        />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            ))}

            {groupedSections.length === 0 && !specialOption && !trimmedQuery ? (
              <div className="px-2.5 py-3 text-center text-xs text-muted-foreground">
                {t("settings.providers.noModelsMatch")}
              </div>
            ) : null}

            {allowCustomInput && trimmedQuery && !exactMatchExists ? (
              <button
                type="button"
                role="option"
                aria-selected={value === trimmedQuery}
                onMouseEnter={() =>
                  setHighlightedIndex(
                    optionIndexByKey.get(`custom:${trimmedQuery}`) ?? 0,
                  )
                }
                onClick={() => commitSelection(trimmedQuery)}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded border-t border-border/60 px-2.5 py-2 text-left text-xs cursor-pointer",
                  highlightedIndex ===
                    (optionIndexByKey.get(`custom:${trimmedQuery}`) ?? 0)
                    ? "bg-primary/15 text-primary"
                    : "hover:bg-muted/70 text-primary",
                )}
              >
                <span className="truncate font-mono">
                  {t("settings.providers.useCustomModel", { value: trimmedQuery })}
                </span>
              </button>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
