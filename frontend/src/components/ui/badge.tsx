import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";
import { cn } from "../../lib/cn";

export const badgeVariants = cva(
  "inline-flex select-none items-center gap-1 rounded px-1.5 py-0.5 text-[11px] leading-tight font-medium whitespace-nowrap border",
  {
    variants: {
      variant: {
        default: "border-border bg-muted/80 text-foreground",
        muted: "border-border/80 bg-muted/40 text-muted-foreground",
        companion:
          "border-amber-500/35 bg-amber-500/12 text-amber-200",
        tactical:
          "border-sky-400/35 bg-sky-500/12 text-sky-200",
        coach:
          "border-violet-400/40 bg-violet-500/15 text-violet-200",
        ask:
          "border-primary/45 bg-primary/15 text-primary",
        agent:
          "border-emerald-400/40 bg-emerald-500/14 text-emerald-200",
        bootstrap:
          "border-teal-400/45 bg-teal-500/15 text-teal-200",
        ocr:
          "border-cyan-400/40 bg-cyan-500/14 text-cyan-200",
        user:
          "border-border bg-card text-foreground",
        success:
          "border-success/40 bg-success/12 text-success",
        warning:
          "border-warning/40 bg-warning/15 text-warning",
        destructive:
          "border-destructive/45 bg-destructive/15 text-destructive",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...restProps }: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ variant }), className)} {...restProps} />
  );
}
