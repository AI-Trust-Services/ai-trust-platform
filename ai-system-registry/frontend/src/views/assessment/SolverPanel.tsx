import type { ResolveResponse } from "../../types";

const BAND_CLS: Record<string, string> = {
  High: "text-[#1a9d5c] bg-[#f0fdf4] border-[#bbf7d0]",
  Medium: "text-[#b57e00] bg-[#fffbeb] border-[#fde68a]",
  Low: "text-[#d14343] bg-[#fef2f2] border-[#fecaca]",
};

const CLASSIFICATION_TABS = [
  { key: "minimal", label: "Minimal or no risk" },
  { key: "high", label: "High-risk" },
  { key: "prohibited", label: "Prohibited practice" },
];

// Colour for the #498 heading, keyed off the resolved risk tier.
const TIER_HEADING_CLS: Record<string, string> = {
  minimal: "text-[#1a9d5c]",
  high: "text-[#d97706]",
  prohibited: "text-[#d14343]",
};

const ROLE_LABELS: Record<string, string> = {
  provider: "Provider",
  deployer: "Deployer",
  both: "Provider & Deployer",
  importer: "Importer",
  distributor: "Distributor",
  authorised_representative: "Authorised representative",
  pending: "Not yet resolved",
};

function roleDisplay(role: string): string {
  return ROLE_LABELS[role] ?? labelDisplay(role);
}

/** Human-readable combined headline, e.g. "High-risk with transparency obligations". */
function headingLabel(solverResult: ResolveResponse): string {
  const tier = activeTab(solverResult.risk.labelId);
  const base = CLASSIFICATION_TABS.find((t) => t.key === tier)?.label ?? "Minimal or no risk";
  // Transparency is orthogonal and never applies to a prohibited practice.
  if (tier !== "prohibited" && solverResult.transparency?.result) {
    return `${base} with transparency obligations`;
  }
  return base;
}

function labelDisplay(labelId: string): string {
  return labelId.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** No real answers yet: solver returns MINIMAL with confidenceBand=null as a fallback default. */
export function hasClassificationSignal(r: ResolveResponse): boolean {
  return r.risk.confidenceBand !== null || r.risk.source === "user";
}

/** Map a solver risk labelId to the CO-issuable tier string. Shared so the sidebar
 * badge, the start page and the CO issue page all derive the preliminary tier the
 * same way (#498 consistency). The solver always returns one of the risk labels;
 * MINIMAL is the no-risk winner, so an unmatched label maps to "minimal". */
export function solverTier(labelId: string): "minimal" | "high" | "prohibited" {
  if (labelId.includes("PROHIBITED")) return "prohibited";
  if (labelId.includes("HIGH_RISK")) return "high";
  return "minimal";
}

function activeTab(labelId: string): string {
  return solverTier(labelId);
}

interface SolverPanelProps {
  solverResult: ResolveResponse | null;
  pending?: boolean;
  // #498 — on the CO issue page, show a "Preliminary Risk Classification: <label>"
  // heading and the resolved role. Off by default so the owner start page is unchanged.
  heading?: boolean;
  role?: string | null;
}

export function SolverPanel({ solverResult, pending, heading, role }: SolverPanelProps) {
  // Pending until the solver has landed AND produced a real signal — a MINIMAL
  // fallback (confidenceBand=null) is noise, not a classification (#474), so it
  // reads as "Pending" rather than a premature "Minimal". No spinner: the heading
  // itself stays and flips its label to "Pending" (#5d9c6ca8).
  const isPending =
    pending || !solverResult || !hasClassificationSignal(solverResult);
  const tab = isPending ? null : activeTab(solverResult.risk.labelId);
  return (
    <div className="rounded-xl border border-border bg-card p-6">
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-full bg-[#eaecee] px-3 py-1 text-xs font-medium text-[#556b82]">
            AI-generated · not final
          </span>
          {!heading && (
            <span className="rounded-full bg-[#eef3ff] px-3 py-1 text-xs font-medium text-[#1147E9]">
              Rule-based · updates on each confirm
            </span>
          )}
        </div>
        {heading && role && (
          <p className="shrink-0 text-sm text-muted-foreground">
            <span className="font-medium text-foreground">Role:</span> {roleDisplay(role)}
          </p>
        )}
      </div>

      {heading ? (
        <div className="mt-4">
          <p className="text-lg font-semibold">Preliminary Risk Classification:</p>
          <p
            className={
              "text-2xl font-bold " +
              (isPending
                ? "text-[#1147E9]"
                : (TIER_HEADING_CLS[activeTab(solverResult!.risk.labelId)] ?? "text-foreground"))
            }
          >
            {isPending ? "Pending" : headingLabel(solverResult!)}
          </p>
        </div>
      ) : (
        <h2 className="mt-4 text-lg font-bold">
          {"Preliminary Risk Classification: "}
          <span className="text-[#1147E9]">
            {isPending ? "Pending" : labelDisplay(solverResult!.risk.labelId)}
          </span>
        </h2>
      )}

      <div className="mt-3 grid grid-cols-4 gap-2">
        {CLASSIFICATION_TABS.slice(0, 1).map((t) => (
          <div
            key={t.key}
            className={
              "rounded-md border px-3 py-2 text-center text-xs break-words hyphens-auto " +
              (tab === t.key
                ? "border-[#1147E9] font-semibold text-[#1147E9]"
                : "border-border text-muted-foreground")
            }
          >
            {t.label}
          </div>
        ))}
        <div
          className={
            "rounded-md border px-3 py-2 text-center text-xs break-words hyphens-auto " +
            (!isPending && solverResult?.transparency?.result
              ? "border-[#d97706] font-semibold text-[#d97706]"
              : "border-border text-muted-foreground")
          }
        >
          Transparency obligations
        </div>
        {CLASSIFICATION_TABS.slice(1).map((t) => (
          <div
            key={t.key}
            className={
              "rounded-md border px-3 py-2 text-center text-xs break-words hyphens-auto " +
              (tab === t.key
                ? "border-[#1147E9] font-semibold text-[#1147E9]"
                : "border-border text-muted-foreground")
            }
          >
            {t.label}
          </div>
        ))}
      </div>

      {/* Confidence band, override badge, verbose rule explanation and role pills
          are hidden in the CO issue-page variant (heading) — the heading already
          states the derived label and role, and the long LLM rule-trace is noise
          there. The owner start page (no heading prop) keeps them. Suppressed while
          pending — there is no real signal to annotate yet (#474). */}
      {!heading && !isPending && (
        <>
          <div className="mt-3 flex items-center gap-3">
            {solverResult!.risk.confidenceBand && (
              <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${BAND_CLS[solverResult!.risk.confidenceBand] ?? ""}`}>
                {solverResult!.risk.confidenceBand} confidence
              </span>
            )}
            {solverResult!.risk.source === "user" && (
              <span className="rounded-full border border-[#c4b5fd] bg-[#f5f3ff] px-2.5 py-0.5 text-xs font-medium text-[#6d28d9]">
                override
              </span>
            )}
          </div>
          {solverResult!.risk.explanation && (
            <p className="mt-3 text-sm text-muted-foreground">{solverResult!.risk.explanation}</p>
          )}
          {solverResult!.roles.filter((r) => r.result).length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {solverResult!.roles.filter((r) => r.result).map((r) => (
                <span
                  key={r.labelId}
                  className={`rounded-full border px-2.5 py-0.5 text-xs ${
                    r.source === "user" ? "border-[#c4b5fd] text-[#6d28d9]" : "border-border text-muted-foreground"
                  }`}
                >
                  {labelDisplay(r.labelId)}
                </span>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
