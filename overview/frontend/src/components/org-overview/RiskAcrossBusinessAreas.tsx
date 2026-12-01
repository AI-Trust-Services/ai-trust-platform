import { Card } from "@/components/ui/card";
import {
  BUSINESS_AREAS,
  MATRIX_COLUMNS,
  RISK_META,
  type BusinessAreaRow,
  type RiskKey,
} from "./data";

function rowTotal(row: BusinessAreaRow): number {
  return MATRIX_COLUMNS.reduce((sum, key) => sum + row[key], 0);
}

function MatrixCell({ riskKey, count }: { riskKey: RiskKey; count: number }) {
  if (count === 0) {
    return <span className="text-center text-muted-foreground/40">·</span>;
  }
  // Absolute scale: the more systems in a cell, the stronger the fill — the same
  // count reads the same colour across every column. Steps are wide (20 pts) so
  // 1 → 2 → 3 is clearly distinguishable; text flips to white on the strongest fill.
  const intensity = Math.min(92, 30 + count * 20); // 1→50, 2→70, 3→90 %
  // Mix toward the card surface (not a hard `white`) so cells fade into the
  // background in both light and dark mode instead of washing out to near-white
  // on a dark card. Strong fills (≥85%) carry white text; weaker tints use the
  // card foreground, which inverts with the theme.
  const bg = `color-mix(in srgb, ${RISK_META[riskKey].color} ${intensity}%, var(--card))`;
  const strong = intensity >= 85;
  return (
    <div
      className="flex h-8 items-center justify-center rounded-lg text-sm font-semibold tabular-nums"
      style={{ background: bg, color: strong ? "#ffffff" : "var(--card-foreground)" }}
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
