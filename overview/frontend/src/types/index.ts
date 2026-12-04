export type TierKey = "prohibited" | "gpai-systemic" | "gpai-standard" | "high" | "transparency" | "minimal_no" | "pending";
export type LifecycleKey = "development" | "testing" | "prod_ready" | "market" | "service" | "updated" | "decommissioned";

export interface RecentSystem {
  id: string;
  name: string;
  tier: TierKey;
  lifecycle: LifecycleKey;
  compliance: number;
  created_at: string | null;
}
