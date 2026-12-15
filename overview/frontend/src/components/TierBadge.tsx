import type { TierKey } from "../types";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export const TIER_LABELS: Record<TierKey, string> = {
  prohibited:      "Prohibited Practice",
  high:            "High Risk AI System",
  "gpai-systemic": "GPAI with Systemic Risk",
  "gpai-standard": "GPAI Standard",
  transparency:    "AI System with Transparency Obligations",
  minimal_no:      "Minimal or No Risk AI System",
  pending:         "Pending",
};

const TIER_CLASSES: Record<TierKey, string> = {
  prohibited:      "bg-[#ffd5d5] text-[#8b0000]",
  high:            "bg-[#fde8d0] text-[#8b3a00]",
  "gpai-systemic": "bg-[#f0e8ff] text-[#4108A0]",
  "gpai-standard": "bg-[#f4edff] text-[#6C1AF4]",
  transparency:    "bg-[#e8f0fb] text-[#1147E9]",
  minimal_no:      "bg-[#d5f5e3] text-[#1a5c35]",
  pending:         "bg-[#eaecee] text-[#556b82]",
};

interface TierBadgeProps {
  tier: TierKey;
  workflowStatus?: string;
  transparency?: boolean;
}

/**
 * EU AI Act tier badge. The Art. 50 "Transparency Obligations" companion is
 * driven by a single `transparency` prop — the one source of truth being the
 * CO's binding decision (`co_issued_transparency`, set at issue time). It is
 * NOT re-derived from is_chatbot/generates_synthetic_content and does NOT gate
 * on tier === "high"; it stacks below the tier badge (#533, consistent with the
 * registry TierBadge).
 */
export function TierBadge({
  tier,
  workflowStatus,
  transparency,
}: TierBadgeProps) {
  const effectiveTier = workflowStatus === "draft" ? "pending" : tier;
  const label = TIER_LABELS[effectiveTier] ?? tier;
  const alsoTransparency = transparency === true;
  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Badge
        className={cn(
          "whitespace-nowrap rounded-full font-medium",
          TIER_CLASSES[effectiveTier] ?? TIER_CLASSES.minimal_no,
        )}
      >
        {label}
      </Badge>
      {alsoTransparency && (
        <Badge className={cn("whitespace-nowrap rounded-full font-medium", TIER_CLASSES.transparency)}>
          {TIER_LABELS.transparency}
        </Badge>
      )}
    </span>
  );
}
