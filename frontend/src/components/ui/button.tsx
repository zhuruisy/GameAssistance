import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "../../lib/cn";

export const buttonVariants = cva(
  "inline-flex select-none items-center justify-center gap-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:pointer-events-none disabled:opacity-45 cursor-pointer",
  {
    variants: {
      variant: {
        primary:
          "bg-primary text-primary-foreground hover:bg-primary/90 active:bg-primary/80",
        secondary:
          "bg-muted text-foreground border border-border hover:bg-muted/80",
        ghost:
          "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
        outline:
          "border border-border bg-transparent text-foreground hover:bg-muted/60",
        destructive:
          "bg-destructive text-destructive-foreground hover:bg-destructive/90",
        dangerSoft:
          "border border-destructive/45 bg-destructive/15 text-destructive hover:bg-destructive/25",
      },
      size: {
        sm: "h-7 min-w-7 px-2.5 text-xs",
        md: "h-8 min-w-8 px-3 text-xs",
        lg: "h-9 min-w-9 px-3.5 text-sm",
        icon: "h-8 w-8 p-0",
      },
    },
    defaultVariants: {
      variant: "secondary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export function Button({
  className,
  variant,
  size,
  type = "button",
  ...restProps
}: ButtonProps) {
  return (
    <button
      type={type}
      className={cn(buttonVariants({ variant, size }), className)}
      {...restProps}
    />
  );
}
