import type { TierKey, LifecycleKey } from "../types";
import { TIER_LABELS, fmtDate, statusColor } from "../utils";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const TIER_CLASSES: Record<TierKey, string> = {
  prohibited:      "bg-[#fef2f2] text-[#b91c1c]",
  high:            "bg-[#fff7ed] text-[#c2410c]",
  "gpai-systemic": "bg-[#f0e8ff] text-[#4108A0]",
  "gpai-standard": "bg-[#f4edff] text-[#6C1AF4]",
  transparency:    "bg-[#fffbeb] text-[#b45309]",
  minimal_no:      "bg-[#f0fdf4] text-[#15803d]",
  pending:         "bg-[#f4f4f5] text-[#71717a]",
};

const LIFECYCLE_CLASSES: Record<LifecycleKey, string> = {
  development:   "bg-[#eff6ff] text-[#1147E9]",
  testing:       "bg-[#fffbeb] text-[#b45309]",
  prod_ready:    "bg-[#fff7ed] text-[#c2410c]",
  market:        "bg-[#f0fdf4] text-[#15803d]",
  service:       "bg-[#f0fdf4] text-[#166534]",
  updated:       "bg-[#fef9ee] text-[#92400e]",
  decommissioned: "bg-[#f4f4f5] text-[#71717a]",
};

const LIFECYCLE_LABELS: Record<LifecycleKey, string> = {
  development:   "Development",
  testing:       "Testing",
  prod_ready:    "Production Ready",
  market:        "On Market",
  service:       "In Service",
  updated:       "Updated",
  decommissioned: "Decommissioned",
};

export function TierBadge({ tier }: { tier: TierKey }) {
  return (
    <Badge className={cn("gap-1.5 font-semibold", TIER_CLASSES[tier])}>
      <span className="size-1.5 rounded-full bg-current opacity-70" />
      {TIER_LABELS[tier] ?? tier}
    </Badge>
  );
}

export function LifecycleBadge({ lc }: { lc: LifecycleKey }) {
  return (
    <Badge className={cn("gap-1.5 font-semibold", LIFECYCLE_CLASSES[lc])}>
      <span className="size-1.5 rounded-full bg-current opacity-70" />
      {LIFECYCLE_LABELS[lc] ?? lc}
    </Badge>
  );
}

// EU AI Act organisation-role display labels (mirrors the registry's
// constants/orgRoles). The compact form drops the article reference
// ("Provider (Art. 3(3))" → "Provider") for table badges.
const ORG_ROLE_LABELS: Record<string, string> = {
  pending: "Pending",
  provider: "Provider (Art. 3(3))",
  deployer: "Deployer (Art. 3(4))",
  both: "Both Provider and Deployer",
  importer: "Importer",
  distributor: "Distributor",
  authorised_representative: "Authorised Representative",
};

export function orgRoleLabel(role: string | null | undefined): string {
  if (!role) return "Pending";
  return (ORG_ROLE_LABELS[role] ?? role).replace(/\s*\(.*\)\s*$/, "");
}

// Organisation-role badge. Renders the role it is GIVEN — any pending-masking
// (e.g. "hold until CO approval" on the My AI Systems table) is the caller's
// decision, passed in as the resolved role (#531).
export function RoleBadge({ role }: { role: string | null | undefined }) {
  const effective = role || "pending";
  const cls =
    effective === "provider"
      ? "bg-[#e8f0fb] text-[#1147E9]"
      : effective === "deployer"
        ? "bg-[#d5f5e3] text-[#1a5c35]"
        : "bg-[#eaecee] text-[#556b82]";
  return (
    <Badge className={cn("rounded-full font-medium", cls)}>
      {orgRoleLabel(effective)}
    </Badge>
  );
}

export function ComplianceBar({ pct = 0 }: { pct?: number }) {
  const color = statusColor(pct);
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
