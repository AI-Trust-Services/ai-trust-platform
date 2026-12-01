import { Card } from "@/components/ui/card";
import {
  BUSINESS_AREAS,
  MATRIX_COLUMNS,
  RISK_META,
  type BusinessAreaRow,
  type RiskKey,
} from "./data";

/** Largest count in each risk column — drives the heatmap pill intensity. */
const COLUMN_MAX: Record<RiskKey, number> = MATRIX_COLUMNS.reduce(
  (acc, key) => {
    acc[key] = Math.max(...BUSINESS_AREAS.map((r) => r[key]), 1);
    return acc;
  },
  {} as Record<RiskKey, number>,
);

function rowTotal(row: BusinessAreaRow): number {
  return MATRIX_COLUMNS.reduce((sum, key) => sum + row[key], 0);
}

function MatrixCell({ riskKey, count }: { riskKey: RiskKey; count: number }) {
  if (count === 0) {
    return <span className="text-center text-muted-foreground/40">·</span>;
  }
  // Tint the category color toward white; denser cells read darker. Gray
  // "not yet classified" pills flip to white text once dark enough for contrast.
  const intensity = 32 + Math.round((count / COLUMN_MAX[riskKey]) * 38); // 32–70 %
  const bg = `color-mix(in srgb, ${RISK_META[riskKey].color} ${intensity}%, white)`;
  const light = riskKey === "unclassified" && intensity >= 60;
  return (
    <div
      className="flex h-8 items-center justify-center rounded-lg text-sm font-semibold tabular-nums"
      style={{ background: bg, color: light ? "#ffffff" : "#1f242f" }}
    >
      {count}
    </div>
  );
}

export default function RiskAcrossBusinessAreas() {
  // area | 4 risk columns | total
  const gridTemplate = "minmax(140px,1.6fr) repeat(4,1fr) 56px";

  return (
    <Card className="p-6">
      <div className="mb-5 flex flex-col gap-0.5">
        <h2 className="text-base font-semibold tracking-[-0.01em] text-foreground">
          Risk across business areas
        </h2>
        <p className="text-sm text-muted-foreground">
          Where high-risk and unclassified systems concentrate
        </p>
      </div>

      <div className="grid items-center gap-x-3 gap-y-2" style={{ gridTemplateColumns: gridTemplate }}>
        {/* Header */}
        <div className="text-xs font-medium text-muted-foreground">Business area</div>
        {MATRIX_COLUMNS.map((key) => (
          <div key={key} className="text-center text-xs font-medium text-muted-foreground">
            {RISK_META[key].short}
          </div>
        ))}
        <div className="text-right text-xs font-medium text-muted-foreground">Total</div>

        {/* Rows */}
        {BUSINESS_AREAS.map((row) => (
          <div key={row.area} className="contents">
            <div className="truncate text-sm font-medium text-foreground">{row.area}</div>
            {MATRIX_COLUMNS.map((key) => (
              <MatrixCell key={key} riskKey={key} count={row[key]} />
            ))}
            <div className="text-right text-sm font-semibold tabular-nums text-foreground">
              {rowTotal(row)}
            </div>
          </div>
        ))}
      </div>

      {/* Legend */}
      <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2">
        {MATRIX_COLUMNS.map((key) => (
          <span key={key} className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="size-2.5 rounded-full" style={{ background: RISK_META[key].color }} />
            {RISK_META[key].short}
          </span>
        ))}
      </div>
    </Card>
  );
}
