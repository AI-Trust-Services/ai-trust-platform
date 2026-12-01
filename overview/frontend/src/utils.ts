import type { TierKey } from "./types";

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  try { return new Date(iso).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }); }
  catch { return iso; }
}

/** Single source for value-based chart/bar/progress coloring (governed status ramp). */
export function statusColor(pct: number): string {
  return pct >= 80 ? "var(--success)" : pct >= 50 ? "var(--warning)" : "var(--destructive)";
}

export const TIER_LABELS: Record<TierKey, string> = {
  prohibited:       "Prohibited Practice",
  high:             "High Risk",
  "gpai-systemic":  "GPAI with Systemic Risk",
  "gpai-standard":  "GPAI Standard",
  limited:          "Transparency Obligations",
  minimal:          "Minimal or No Risk",
  pending:          "Pending Classification",
};
