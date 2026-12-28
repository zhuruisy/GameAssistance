import {
  Coins,
  Compass,
  FlaskConical,
  RefreshCw,
  Shield,
  ShieldCheck,
  Sparkles,
  Swords,
  Wrench,
} from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "../../lib/cn";
import type { SemanticAssetCategory } from "../../types/events";

export interface SemanticCategoryIconProps {
  iconSrc?: string | null;
  category: SemanticAssetCategory;
  alt: string;
  sizeClassName?: string;
  surface?: "overlay" | "chat";
}

function getCategoryStyle(category: SemanticAssetCategory): {
  Icon: typeof Swords;
  containerClass: string;
  iconClass: string;
} {
  switch (category) {
    case "weapon":
      return {
        Icon: Swords,
        containerClass: "border-amber-400/40 bg-amber-500/15",
        iconClass: "text-amber-300",
      };
    case "armor":
      return {
        Icon: Shield,
        containerClass: "border-sky-400/40 bg-sky-500/15",
        iconClass: "text-sky-300",
      };
    case "magic":
      return {
        Icon: Sparkles,
        containerClass: "border-violet-400/40 bg-violet-500/15",
        iconClass: "text-violet-300",
      };
    case "consumable":
      return {
        Icon: FlaskConical,
        containerClass: "border-emerald-400/40 bg-emerald-500/15",
        iconClass: "text-emerald-300",
      };
    case "economy":
      return {
        Icon: Coins,
        containerClass: "border-yellow-400/40 bg-yellow-500/15",
        iconClass: "text-yellow-300",
      };
    case "reroll":
      return {
        Icon: RefreshCw,
        containerClass: "border-cyan-400/40 bg-cyan-500/15",
        iconClass: "text-cyan-300",
      };
    case "defense":
      return {
        Icon: ShieldCheck,
        containerClass: "border-indigo-400/40 bg-indigo-500/15",
        iconClass: "text-indigo-300",
      };
    case "quest":
      return {
        Icon: Compass,
        containerClass: "border-rose-400/40 bg-rose-500/15",
        iconClass: "text-rose-300",
      };
    default:
      return {
        Icon: Wrench,
        containerClass: "border-white/25 bg-white/10",
        iconClass: "text-white/85",
      };
  }
}

export function SemanticCategoryIcon({
  iconSrc,
  category,
  alt,
  sizeClassName = "h-11 w-11",
  surface = "chat",
}: SemanticCategoryIconProps) {
  const [imageFailed, setImageFailed] = useState(false);

  useEffect(() => {
    setImageFailed(false);
  }, [iconSrc]);

  const trimmedSource = typeof iconSrc === "string" ? iconSrc.trim() : "";
  const shouldShowImage =
    trimmedSource.startsWith("data:image/") && !imageFailed;

  if (shouldShowImage) {
    return (
      <div
        className={cn(
          "relative shrink-0 overflow-hidden rounded-lg border",
          surface === "overlay"
            ? "border-white/25 bg-black/50"
            : "border-border bg-muted/40",
          sizeClassName,
        )}
      >
        <img
          src={trimmedSource}
          alt={alt}
          className="h-full w-full object-cover"
          onError={() => setImageFailed(true)}
        />
      </div>
    );
  }

  const { Icon, containerClass, iconClass } = getCategoryStyle(category);
  return (
    <div
      data-testid={`semantic-badge-${category}`}
      role="img"
      aria-label={alt}
      className={cn(
        "flex shrink-0 items-center justify-center rounded-lg border",
        containerClass,
        sizeClassName,
      )}
    >
      <Icon className={cn("h-5 w-5", iconClass)} aria-hidden="true" />
    </div>
  );
}
