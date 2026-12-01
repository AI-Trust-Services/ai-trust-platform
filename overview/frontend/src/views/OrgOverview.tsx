import { useEffect, useState } from "react";
import { Navigate } from "react-router";
import { Download } from "lucide-react";
import { api, type MeResponse } from "../api/client";
import { Button } from "@/components/ui/button";
import { COMPLIANCE_OFFICER_ROLE } from "./ComplianceLanding";
import RiskClassificationBreakdown from "../components/org-overview/RiskClassificationBreakdown";
import SystemsByStatus from "../components/org-overview/SystemsByStatus";
import RiskAcrossBusinessAreas from "../components/org-overview/RiskAcrossBusinessAreas";
import { BUSINESS_AREA_COUNT, DATA_DATE, TOTAL_SYSTEMS } from "../components/org-overview/data";

type GuardState = "loading" | "allowed" | "denied";

/**
 * Compliance Officer "Organisation overview" dashboard (issue #398).
 *
 * A focused, MVP-scoped org view: risk-classification breakdown, systems by
 * workflow status, and a risk-across-business-areas matrix. Data is static
 * placeholder (see `components/org-overview/data.ts`) — no live integration yet.
 *
 * Route `#/dashboard`. Only the Compliance Officer role may view it; anyone
 * else is redirected to the Landing Zone. (Sidebar visibility is handled
 * separately in the shell's navigation config.)
 */
export default function OrgOverview() {
  const [state, setState] = useState<GuardState>("loading");
  const [me, setMe] = useState<MeResponse | null>(null);

  useEffect(() => {
    api
      .me()
      .then((res) => {
        setMe(res);
        setState(
          (res.roles ?? []).includes(COMPLIANCE_OFFICER_ROLE) ? "allowed" : "denied",
        );
      })
      // Fail closed: if we can't confirm the role, don't show the CO dashboard.
      .catch(() => setState("denied"));
  }, []);

  if (state === "loading") return <main className="min-h-screen bg-[#f6f7fb]" />;
  if (state === "denied") return <Navigate to="/overview" replace />;

  const name = [me?.firstName, me?.lastName].filter(Boolean).join(" ").trim();

  return (
    <main className="min-h-screen bg-[#f6f7fb]">
      <div className="flex w-full flex-col gap-6 px-6 py-8">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <span className="text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground">
              Compliance Officer{name ? ` · ${name}` : ""}
            </span>
            <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.02em] text-foreground">
              Organisation overview
            </h1>
            <p className="text-sm text-muted-foreground">
              {TOTAL_SYSTEMS} AI systems · {BUSINESS_AREA_COUNT} business areas · as of {DATA_DATE}
            </p>
          </div>
          <Button variant="outline" className="mt-7 self-start" onClick={() => window.print()}>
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
