import type { TierKey, LifecycleKey } from "./types";

/**
 * Shared class for native <select> elements, re-themed to match the shadcn
 * SelectTrigger look. Native selects are kept (rather than the Radix Select
 * primitive) because these controls use an empty-string sentinel value for
 * their placeholder option and rely on the native onChange/value data flow —
 * both of which Radix Select cannot express without changing behavior.
 */
export const SELECT_CLASS =
  "h-9 w-full rounded-md border border-border bg-card px-3 text-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-GB", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export const TIER_META: Record<TierKey, { label: string; cls: string }> = {
  "prohibited":    { label: "Prohibited Practice",                     cls: "badge-prohibited" },
  "high":          { label: "High Risk AI System",                     cls: "badge-high" },
  "gpai-systemic": { label: "GPAI with Systemic Risk",                 cls: "badge-gpai-systemic" },
  "gpai-standard": { label: "GPAI Standard",                           cls: "badge-gpai-standard" },
  "transparency":  { label: "AI System with Transparency Obligations", cls: "badge-limited" },
  "minimal_no":    { label: "Minimal or No Risk AI System",            cls: "badge-minimal" },
  "pending":       { label: "Pending",                                 cls: "badge-pending" },
};

export const LIFECYCLE_LABELS: Record<LifecycleKey, string> = {
  "development":    "Development",
  "testing":        "Testing",
  "prod_ready":     "Production Ready",
  "market":         "On Market",
  "service":        "In Service",
  "updated":        "Updated",
  "decommissioned": "Decommissioned",
};

/**
 * Copy text to the clipboard, resilient across browsers and contexts.
 *
 * Tries the async Clipboard API first (works on Chrome + secure contexts), then
 * falls back to the legacy execCommand("copy") path when writeText is missing or
 * rejects — e.g. Firefox/Safari clipboard-permission denials, or an unfocused
 * document. The fallback does not require the clipboard-write permission.
 */
export async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // fall through to legacy path
    }
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  try {
    if (!document.execCommand("copy")) throw new Error("execCommand copy failed");
  } finally {
    document.body.removeChild(ta);
  }
}
