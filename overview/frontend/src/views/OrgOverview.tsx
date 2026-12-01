import { useEffect, useState } from "react";
import { Navigate } from "react-router";
import { Download } from "lucide-react";
import { api, type MeResponse } from "../api/client";
import { usePermissions } from "../hooks/usePermissions";
import { Button } from "@/components/ui/button";
import { COMPLIANCE_OFFICER_ROLE } from "./ComplianceLanding";
import RiskClassificationBreakdown from "../components/org-overview/RiskClassificationBreakdown";
import SystemsByStatus from "../components/org-overview/SystemsByStatus";
import RiskAcrossBusinessAreas from "../components/org-overview/RiskAcrossBusinessAreas";
import { BUSINESS_AREA_COUNT, DATA_DATE, TOTAL_SYSTEMS } from "../components/org-overview/data";

/**
 * Compliance Officer "Organisation overview" dashboard (issue #398).
 *
 * A focused, MVP-scoped org view: risk-classification breakdown, systems by
 * workflow status, and a risk-across-business-areas matrix. Data is static
 * placeholder (see `components/org-overview/data.ts`) — no live integration yet.
 *
 * Route `#/dashboard`. Access is gated on the `assessments:approve` permission —
 * the *same* gate the shell nav uses (`shell/public/luigi-config.js`), so the
 * sidebar entry and the page agree and no one is shown a link that redirects.
 * Among built-in roles only the compliance officer holds it; anyone without it
 * is sent to the Landing Zone. Fail-closed (usePermissions returns false while
 * loading or on error).
 */
export default function OrgOverview() {
  const { can, loading } = usePermissions();
  const [me, setMe] = useState<MeResponse | null>(null);

  useEffect(() => {
    api
      .me()
      .then(setMe)
      .catch(() => setMe(null));
  }, []);

  if (loading) return <main className="min-h-screen bg-muted print:min-h-0 print:bg-white" />;
  if (!can("assessments:approve")) return <Navigate to="/overview" replace />;

  const name = [me?.firstName, me?.lastName].filter(Boolean).join(" ").trim();
  const isCO = (me?.roles ?? []).includes(COMPLIANCE_OFFICER_ROLE);
  // The CO is the normal (built-in) viewer → Figma eyebrow "Compliance Officer · Name".
  // A non-CO custom role holding assessments:approve falls back to its own name.
  const eyebrow = isCO
    ? `Compliance Officer${name ? ` · ${name}` : ""}`
    : name || "Organisation overview";

  return (
    <main className="min-h-screen bg-muted print:min-h-0 print:bg-white">
      <div className="flex w-full flex-col gap-6 px-6 py-8">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <span className="text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground">
              {eyebrow}
            </span>
            <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.02em] text-foreground">
              Organisation overview
            </h1>
            <p className="text-sm text-muted-foreground">
              {TOTAL_SYSTEMS} AI systems · {BUSINESS_AREA_COUNT} business areas · as of {DATA_DATE}
            </p>
          </div>
          <Button
            variant="outline"
            className="mt-7 self-start bg-card print:hidden"
            onClick={() => window.print()}
          >
            <Download /> Export overview
          </Button>
        </header>

        <RiskClassificationBreakdown />
        <SystemsByStatus />
        <RiskAcrossBusinessAreas />
      </div>
    </main>
  );
}
