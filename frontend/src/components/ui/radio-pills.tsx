import { cn } from "../../lib/cn";

export interface RadioPillOption<TValue extends string> {
  value: TValue;
  label: string;
  hint?: string;
  disabled?: boolean;
}

export interface RadioPillsProps<TValue extends string> {
  name: string;
  legend: string;
  value: TValue;
  options: readonly RadioPillOption<TValue>[];
  onChange: (nextValue: TValue) => void;
  disabled?: boolean;
  compact?: boolean;
  className?: string;
}

export function RadioPills<TValue extends string>({
  name,
  legend,
  value,
  options,
  onChange,
  disabled = false,
  compact = false,
  className,
}: RadioPillsProps<TValue>) {
  return (
    <fieldset
      disabled={disabled}
      className={cn(
        "relative m-0 flex flex-wrap gap-1.5 border-0 p-0",
        className,
      )}
    >
      <legend className="sr-only">{legend}</legend>
      {options.map((option) => {
        const isOptionDisabled = disabled || Boolean(option.disabled);
        return (
          <label
            key={option.value}
            className={cn(
              "relative inline-flex select-none items-center gap-1 rounded-md border border-border bg-input/70 text-muted-foreground transition-colors",
              compact
                ? "min-h-7 px-2 py-1 text-[11px]"
                : "min-h-8 px-2.5 py-1 text-xs",
              isOptionDisabled
                ? "cursor-not-allowed opacity-45"
                : "cursor-pointer hover:border-border/90 hover:bg-muted/70 hover:text-foreground",
              "has-[:checked]:border-primary/70 has-[:checked]:bg-primary/18 has-[:checked]:text-foreground has-[:checked]:font-medium",
              "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-primary",
            )}
          >
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={value === option.value}
              disabled={isOptionDisabled}
              onChange={() => onChange(option.value)}
              className="sr-only"
            />
            <span>{option.label}</span>
            {option.hint &&
            option.hint.toLowerCase() !== option.label.toLowerCase() ? (
              <span className="font-mono text-[10px] text-muted-foreground">
                {option.hint}
              </span>
            ) : null}
          </label>
        );
      })}
    </fieldset>
  );
}
