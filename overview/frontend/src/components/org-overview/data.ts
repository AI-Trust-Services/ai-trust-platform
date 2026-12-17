import type { LucideIcon } from "lucide-react";
import { Ban, ClipboardList, Clock, PencilLine, ShieldCheck } from "lucide-react";

/**
 * Static placeholder dataset for the MVP Compliance Officer "Organisation
 * overview" dashboard (issue #398). The MVP has no live data integration — the
 * numbers below mirror the Figma reference and are internally consistent:
 *   • 4 risk categories sum to 18 systems (9 classified + 9 not yet classified)
 *   • 5 workflow statuses sum to 18
 *   • the business-area matrix column totals equal the risk breakdown counts
 * Swap these for a `/api/overview` fetch when the backend is wired up.
 */

/**
 * "Data date" shown in the header context line. Dynamic — reflects the day the
 * dashboard is opened (the MVP has no backend snapshot to date against yet).
 */
export const DATA_DATE = new Date().toLocaleDateString("en-GB", {
  day: "2-digit",
  month: "short",
  year: "numeric",
});
export const TOTAL_SYSTEMS = 18;

export type RiskKey = "minimal_no" | "high" | "prohibited" | "unclassified";

/**
 * Label + chart color per risk category. `label` is the full form (breakdown
 * legend); `short` is the compact form used in the business-area matrix.
 * Colors map to the governed status ramp.
 */
export const RISK_META: Record<RiskKey, { label: string; short: string; color: string }> = {
  minimal_no: { label: "Minimal or no risk", short: "Minimal", color: "var(--success)" },
  high: { label: "High risk", short: "High risk", color: "var(--warning)" },
  prohibited: { label: "Prohibited practice", short: "Prohibited", color: "var(--destructive)" },
  unclassified: { label: "Not yet classified", short: "Not yet classified", color: "#94a3b8" },
};

/** Legend / donut order follows the Figma (row-wise: minimal_no, high, prohibited, unclassified). */
export const RISK_ORDER: RiskKey[] = ["minimal_no", "high", "prohibited", "unclassified"];

export const RISK_COUNTS: Record<RiskKey, number> = {
  minimal_no: 5,
  high: 3,
  prohibited: 1,
  unclassified: 9,
};

/** Systems with a risk classification issued (everything except "not yet classified"). */
export const CLASSIFIED_COUNT =
  RISK_COUNTS.minimal_no + RISK_COUNTS.high + RISK_COUNTS.prohibited;

/** Article 50 transparency obligations progress (shown as a callout in the breakdown card). */
export const TRANSPARENCY = {
  label: "Transparency obligations",
  detail: "Article 50, on top of the risk class",
  done: 2,
  total: 9,
};

export interface StatusCard {
  key: string;
  count: number;
  label: string;
  sub: string;
  icon: LucideIcon;
  color: string;
}

export const STATUS_CARDS: StatusCard[] = [
  {
    key: "not_started",
    count: 4,
    label: "Not started",
    sub: "Registered, no assessment yet",
    icon: ClipboardList,
    color: "#94a3b8",
  },
  {
    key: "in_progress",
    count: 3,
    label: "Assessment in progress",
    sub: "Owners are answering the questionnaire",
    icon: PencilLine,
    color: "#6d70ff",
  },
  {
    key: "under_review",
    count: 2,
    label: "Under review",
    sub: "Submitted to compliance",
    icon: Clock,
    color: "var(--brand)",
  },
  {
    key: "classified",
    count: 8,
    label: "Classified",
    sub: "Risk classification issued",
    icon: ShieldCheck,
    color: "var(--success)",
  },
  {
    key: "prohibited",
    count: 1,
    label: "Prohibited practice",
    sub: "Must not be placed on the EU market",
    icon: Ban,
    color: "var(--destructive)",
  },
];

export interface BusinessAreaRow {
  area: string;
  prohibited: number;
  high: number;
  minimal_no: number;
  unclassified: number;
}

export const BUSINESS_AREAS: BusinessAreaRow[] = [
  { area: "Customer Service", prohibited: 1, high: 0, minimal_no: 1, unclassified: 1 },
  { area: "Digital Channels", prohibited: 0, high: 1, minimal_no: 0, unclassified: 0 },
  { area: "Engineering", prohibited: 0, high: 0, minimal_no: 0, unclassified: 1 },
  { area: "Finance", prohibited: 0, high: 0, minimal_no: 0, unclassified: 1 },
  { area: "Insurance", prohibited: 0, high: 2, minimal_no: 0, unclassified: 0 },
  { area: "Marketing", prohibited: 0, high: 0, minimal_no: 2, unclassified: 1 },
  { area: "Operations", prohibited: 0, high: 0, minimal_no: 1, unclassified: 0 },
  { area: "People & HR", prohibited: 0, high: 0, minimal_no: 0, unclassified: 3 },
  { area: "Retail Lending", prohibited: 0, high: 0, minimal_no: 0, unclassified: 2 },
  { area: "Risk", prohibited: 0, high: 0, minimal_no: 1, unclassified: 0 },
];

export const BUSINESS_AREA_COUNT = BUSINESS_AREAS.length;

/** Risk categories shown as matrix columns, left-to-right (a "Total" column is appended). */
export const MATRIX_COLUMNS: RiskKey[] = ["prohibited", "high", "minimal_no", "unclassified"];
