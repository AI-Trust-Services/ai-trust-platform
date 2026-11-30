import type { TierKey, SourceDocumentRef } from "../../types";
import { TIER_META } from "../../utils";
import { orgRoleLabel } from "../../constants/orgRoles";

/** Preliminary (AI-generated, not final) risk-classification card shown on the
 * "Submit to Compliance Officer" screen (issue #475). Mirrors the start-page
 * classification card but is a dedicated, display-only presentation sourced
 * entirely from the GET /state snapshot — tier, transparency, org_role, and the
 * document+page citations. The four segments are read-only indicators (the owner
 * cannot change the tier here; only the CO issues the final one). */

// Mockup wording for the three tiers the segment selector covers. Off-mockup
// tiers (limited/GPAI/pending) fall back to TIER_META for the title.
const TITLE_LABEL: Partial<Record<TierKey, string>> = {
  minimal: "Minimal or no risk",
  high: "High-risk",
  prohibited: "Prohibited practice",
};

// The four read-only segments, in mockup order. "Transparency obligations" is
// spliced between "Minimal" and "High-risk".
const SEGMENTS: { key: "minimal" | "transparency" | "high" | "prohibited"; label: string }[] = [
  { key: "minimal", label: "Minimal or no risk" },
  { key: "transparency", label: "Transparency Obligations" },
  { key: "high", label: "High-risk" },
  { key: "prohibited", label: "Prohibited practice" },
];

/** Which tier segment the current tier maps onto. limited/GPAI/pending map to no
 * active tier segment (transparency may still light up independently). */
function activeTierSegment(tier: TierKey): "minimal" | "high" | "prohibited" | null {
  if (tier === "prohibited") return "prohibited";
  if (tier === "high") return "high";
  if (tier === "minimal") return "minimal";
  return null;
}

function title(tier: TierKey, transparency: boolean): string {
  const base = TITLE_LABEL[tier] ?? TIER_META[tier]?.label ?? tier;
  // The transparency companion is only an additional label, never the tier
  // itself — so "limited" (transparency-only) renders just its base label.
  return transparency && tier !== "limited"
    ? `${base} with transparency obligations`
    : base;
}

/** "Based on A (p. 3) and B (p. 14)." — generic lead-in (we don't know which
 * field a doc informed), page suffix only when a page is present. */
function citationLead(docs: SourceDocumentRef[]): string | null {
  if (docs.length === 0) return null;
  const parts = docs.map((d) => (d.page != null ? `${d.name} (p. ${d.page})` : d.name));
  const joined =
    parts.length === 1
      ? parts[0]
      : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return `Based on ${joined}.`;
}

interface Props {
  tier: TierKey;
  transparency: boolean;
  orgRole: string | null;
  sourceDocuments: SourceDocumentRef[];
}

export function PreliminaryClassificationCard({ tier, transparency, orgRole, sourceDocuments }: Props) {
  const activeTier = activeTierSegment(tier);
  const lead = citationLead(sourceDocuments);

  return (
    <div className="rounded-xl border border-border bg-card p-6">
      <div className="flex items-start justify-between gap-4">
        <span className="rounded-full bg-[#eaecee] px-3 py-1 text-xs font-medium text-[#556b82]">
          AI-generated · not final
        </span>
        <p className="text-xs text-muted-foreground">
          Role: <span className="font-medium text-foreground">{orgRoleLabel(orgRole)}</span>
        </p>
      </div>

      <h2 className="mt-4 text-lg font-semibold">Preliminary Risk Classification:</h2>
      <p className="mt-0.5 text-xl font-bold text-[#d97706]">{title(tier, transparency)}</p>

      <div className="mt-4 grid grid-cols-4 gap-2">
        {SEGMENTS.map((s) => {
          const active = s.key === "transparency" ? transparency : s.key === activeTier;
          // SolverPanel convention: active tier = blue, active transparency = orange.
          const activeCls =
            s.key === "transparency"
              ? "border-[#d97706] font-semibold text-[#d97706]"
              : "border-[#1147E9] font-semibold text-[#1147E9]";
          return (
            <div
              key={s.key}
              className={
                "rounded-md border px-3 py-2 text-center text-sm break-words hyphens-auto " +
                (active ? activeCls : "border-border text-muted-foreground")
              }
            >
              {s.label}
            </div>
          );
        })}
      </div>

      <p className="mt-4 text-sm text-muted-foreground">
        {lead ? `${lead} ` : ""}The classification becomes final once you confirm your answers.
      </p>
    </div>
  );
}
