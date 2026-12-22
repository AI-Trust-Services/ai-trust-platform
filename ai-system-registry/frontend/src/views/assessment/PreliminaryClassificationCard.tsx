import type { TierKey, SourceDocumentRef, ResolveResponse } from "../../types";
import { TIER_META } from "../../utils";
import { orgRoleLabel } from "../../constants/orgRoles";

/** Preliminary (AI-generated, not final) risk-classification card shown on the
 * "Submit to Compliance Officer" screen (issue #475). Mirrors the start-page
 * classification card: a dedicated, display-only presentation. The tier +
 * transparency companion come from the live solver result (same source as the
 * start-page SolverPanel) so the two screens agree — the GET /state snapshot's
 * `transparency` is the CO's *post-issue* decision (co_issued_transparency) and
 * is false before issue, which would wrongly hide the companion here. org_role
 * and the document citations come from the /state snapshot. When the solver has
 * not resolved yet, the card falls back to the /state tier + transparency so it
 * still renders something sensible. The four segments are read-only indicators
 * (the owner cannot change the tier here; only the CO issues the final one). */

/** Solver label ids (e.g. HIGH_RISK) → our TierKey. Mirrors CoIssueView. */
function labelToTier(labelId: string | undefined): TierKey | null {
  if (labelId === "HIGH_RISK") return "high";
  if (labelId === "PROHIBITED") return "prohibited";
  if (labelId === "MINIMAL") return "minimal_no";
  return null;
}

// Mockup wording for the three tiers the segment selector covers. Off-mockup
// tiers (limited/GPAI/pending) fall back to TIER_META for the title.
const TITLE_LABEL: Partial<Record<TierKey, string>> = {
  minimal_no: "Minimal or no risk",
  high: "High-risk",
  prohibited: "Prohibited practice",
};

// The four read-only segments, in mockup order. "Transparency obligations" is
// spliced between "Minimal" and "High-risk".
const SEGMENTS: { key: "minimal_no" | "transparency" | "high" | "prohibited"; label: string }[] = [
  { key: "minimal_no", label: "Minimal or no risk" },
  { key: "transparency", label: "Transparency Obligations" },
  { key: "high", label: "High-risk" },
  { key: "prohibited", label: "Prohibited practice" },
];

/** Which tier segment the current tier maps onto. GPAI/pending map to no
 * active tier segment (transparency may still light up independently). */
function activeTierSegment(tier: TierKey): "minimal_no" | "high" | "prohibited" | null {
  if (tier === "prohibited") return "prohibited";
  if (tier === "high") return "high";
  if (tier === "minimal_no") return "minimal_no";
  return null;
}

function title(tier: TierKey, transparency: boolean): string {
  const base = TITLE_LABEL[tier] ?? TIER_META[tier]?.label ?? tier;
  // The transparency companion is only an additional label, never the tier
  // itself — so "transparency" (transparency-only) renders just its base label.
  return transparency && tier !== "transparency"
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
  /** Live solver result (POST /classification/resolve) — authoritative source of
   * the pre-issue tier + transparency companion. Null while still resolving. */
  solverResult: ResolveResponse | null;
  /** /state fallbacks used when the solver has not resolved yet. */
  stateTier: TierKey;
  stateTransparency: boolean;
  orgRole: string | null;
  sourceDocuments: SourceDocumentRef[];
}

export function PreliminaryClassificationCard({
  solverResult,
  stateTier,
  stateTransparency,
  orgRole,
  sourceDocuments,
}: Props) {
  // Prefer the live solver (matches the start-page card); fall back to the
  // /state snapshot before it resolves.
  const tier = labelToTier(solverResult?.risk?.labelId) ?? stateTier;
  const transparency = solverResult ? !!solverResult.transparency?.result : stateTransparency;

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
