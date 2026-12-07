import type { TierKey, LifecycleKey, OrgRole } from "../types";
import { TIER_META, LIFECYCLE_LABELS, fmtDate } from "../utils";
import { orgRoleLabel } from "../constants/orgRoles";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

// Identity color maps — these hues encode meaning (risk tier / lifecycle /
// model type), so they keep their existing values rather than moving onto the
// governed status ramp.
const TIER_CLASSES: Record<TierKey, string> = {
  prohibited: "bg-[#ffd5d5] text-[#8b0000]",
  high: "bg-[#fde8d0] text-[#8b3a00]",
  "gpai-systemic": "bg-[#f0e8ff] text-[#4108A0]",
  "gpai-standard": "bg-[#f4edff] text-[#6C1AF4]",
  limited: "bg-[#e8f0fb] text-[#1147E9]",
  minimal: "bg-[#d5f5e3] text-[#1a5c35]",
  pending: "bg-[#eaecee] text-[#556b82]",
};

const LIFECYCLE_CLASSES: Record<LifecycleKey, string> = {
  development:    "bg-[#eff6ff] text-[#1147E9]",
  testing:        "bg-[#fff3c4] text-[#7a5900]",
  prod_ready:     "bg-[#fde8d0] text-[#8b3a00]",
  market:         "bg-[#d5f5e3] text-[#1a5c35]",
  service:        "bg-[#c8f0d8] text-[#0d4a28]",
  updated:        "bg-[#e8f0fb] text-[#1147E9]",
  decommissioned: "bg-[#eeeeee] text-[#666666]",
};

export function TierBadge({
  tier,
  workflowStatus,
  isChatbot: _isChatbot,
  generatesSyntheticContent: _generatesSyntheticContent,
  transparency,
}: {
  tier: TierKey;
  workflowStatus?: string;
  isChatbot?: boolean;
  generatesSyntheticContent?: boolean;
  transparency?: boolean;
}) {
  const effectiveTier = workflowStatus !== undefined && workflowStatus !== "approved" ? "pending" : tier;
  const meta = TIER_META[effectiveTier] || { label: tier };
  const alsoTransparency = transparency === true;
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Badge className={cn("rounded-full font-medium", TIER_CLASSES[effectiveTier] ?? TIER_CLASSES.minimal)}>
        {meta.label}
      </Badge>
      {alsoTransparency && (
        <Badge className={cn("rounded-full font-medium", TIER_CLASSES.limited)}>
          {TIER_META.limited.label}
        </Badge>
      )}
    </span>
  );
}

// EU AI Act organisation-role badge. Renders the role it is GIVEN — any
// pending-masking (e.g. "hold until approved" on the systems list) is the
// caller's decision, passed in as the resolved role. The detail-page
// assessment table deliberately shows the *preliminary* role for submitted
// cycles, so it must not be masked here (#529).
export function RoleBadge({ role }: { role: OrgRole | string | null | undefined }) {
  const effective = role || "pending";
  const cls =
    effective === "provider" ? "bg-[#e8f0fb] text-[#1147E9]"
    : effective === "deployer" ? "bg-[#d5f5e3] text-[#1a5c35]"
    : "bg-[#eaecee] text-[#556b82]";
  return <Badge className={cn("rounded-full font-medium", cls)}>{orgRoleLabel(effective)}</Badge>;
}

export function LifecycleBadge({ lc }: { lc: LifecycleKey }) {
  return (
    <Badge className={cn("rounded-full font-medium", LIFECYCLE_CLASSES[lc])}>
      {LIFECYCLE_LABELS[lc] || lc}
    </Badge>
  );
}

export function ComplianceBar({ pct = 0 }: { pct?: number }) {
  const color = pct >= 100 ? "#1a7a3c" : pct >= 60 ? "#e9a922" : "#bb0000";
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-[90px] overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full transition-[width]" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="min-w-[34px] text-xs tabular-nums text-muted-foreground">{pct.toFixed(0)}%</span>
    </div>
  );
}

export function FormattedDate({ iso }: { iso: string | null | undefined }) {
  return <span>{fmtDate(iso)}</span>;
}
