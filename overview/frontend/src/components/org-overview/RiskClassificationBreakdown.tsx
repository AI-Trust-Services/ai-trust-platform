import { PieChart, Pie, Cell, Label, ResponsiveContainer } from "recharts";
import { Card } from "@/components/ui/card";
import { chartClass } from "@/components/ui/chart";
import {
  CLASSIFIED_COUNT,
  RISK_COUNTS,
  RISK_META,
  RISK_ORDER,
  TOTAL_SYSTEMS,
  TRANSPARENCY,
  type RiskKey,
} from "./data";

function pct(count: number): number {
  return Math.round((count / TOTAL_SYSTEMS) * 100);
}

function CenterLabel({ viewBox }: { viewBox?: { cx: number; cy: number } }) {
  const { cx = 0, cy = 0 } = viewBox ?? {};
  return (
    <>
      <text
        x={cx}
        y={cy - 8}
        textAnchor="middle"
        dominantBaseline="middle"
        style={{ fontSize: 26, fontWeight: 700, fill: "var(--foreground)" }}
      >
        {TOTAL_SYSTEMS}
      </text>
      <text
        x={cx}
        y={cy + 15}
        textAnchor="middle"
        dominantBaseline="middle"
        style={{ fontSize: 11, fill: "var(--muted-foreground)" }}
      >
        AI systems
      </text>
    </>
  );
}

function LegendItem({ riskKey }: { riskKey: RiskKey }) {
  const { label, color } = RISK_META[riskKey];
  const count = RISK_COUNTS[riskKey];
  return (
    <div className="flex items-center gap-2.5">
      <span className="size-2.5 shrink-0 rounded-full" style={{ background: color }} />
      <span className="truncate text-sm text-foreground">{label}</span>
      <span className="ml-auto text-sm font-semibold tabular-nums text-foreground">{count}</span>
      <span className="w-9 text-right text-sm tabular-nums text-muted-foreground">{pct(count)}%</span>
    </div>
  );
}

function TransparencyCallout() {
  const { label, detail, done, total } = TRANSPARENCY;
  const width = `${Math.round((done / total) * 100)}%`;
  return (
    <div className="rounded-xl border border-border bg-accent px-4 py-3.5">
      <div className="flex items-center gap-3">
        <span className="shrink-0 rounded-md bg-background px-2 py-1 text-xs font-medium text-accent-foreground shadow-[var(--shadow-xs)]">
          {label}
        </span>
        <span className="truncate text-xs text-muted-foreground">{detail}</span>
        <span className="ml-auto shrink-0 text-sm font-semibold tabular-nums text-foreground">
          {done} of {total}
        </span>
      </div>
      <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-primary/15">
        <div className="h-full rounded-full bg-primary" style={{ width }} />
      </div>
    </div>
  );
}

export default function RiskClassificationBreakdown() {
  const chartData = RISK_ORDER.map((key) => ({
    name: RISK_META[key].label,
    value: RISK_COUNTS[key],
    color: RISK_META[key].color,
  })).filter((d) => d.value > 0);

  return (
    <Card className="p-6">
      <div className="mb-5 flex flex-col gap-0.5">
        <h2 className="text-base font-semibold tracking-[-0.01em] text-foreground">
          Risk classification breakdown
        </h2>
        <p className="text-sm text-muted-foreground">
          {CLASSIFIED_COUNT} of {TOTAL_SYSTEMS} systems classified
        </p>
      </div>

      <div className="flex flex-col gap-6 xl:flex-row xl:items-center xl:gap-10">
        <div className="flex flex-col items-center gap-6 sm:flex-row">
          <div className={`${chartClass} shrink-0`}>
            <ResponsiveContainer width={168} height={168}>
              <PieChart>
                <Pie
                  data={chartData}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  startAngle={90}
                  endAngle={-270}
                  innerRadius={50}
                  outerRadius={72}
                  paddingAngle={2}
                  stroke="var(--card)"
                  strokeWidth={2}
                  isAnimationActive={false}
                >
                  {chartData.map((entry) => (
                    <Cell key={entry.name} fill={entry.color} />
                  ))}
                  <Label content={<CenterLabel />} position="center" />
                </Pie>
              </PieChart>
            </ResponsiveContainer>
          </div>

          <div className="grid min-w-[300px] grid-cols-2 gap-x-10 gap-y-3.5">
            {RISK_ORDER.map((key) => (
              <LegendItem key={key} riskKey={key} />
            ))}
          </div>
        </div>

        <div className="w-full xl:ml-auto xl:max-w-[560px]">
          <TransparencyCallout />
        </div>
      </div>
    </Card>
  );
}
