import { ChevronRight } from "lucide-react";
import { Card } from "@/components/ui/card";
import { STATUS_CARDS } from "./data";

const MAX_COUNT = Math.max(...STATUS_CARDS.map((c) => c.count));

export default function SystemsByStatus() {
  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-base font-semibold tracking-[-0.01em] text-foreground">
        AI systems by status
      </h2>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        {STATUS_CARDS.map((card) => {
          const Icon = card.icon;
          // Bar length conveys relative volume; floor keeps single-system
          // statuses visible rather than a sliver.
          const width = `${Math.max(14, Math.round((card.count / MAX_COUNT) * 100))}%`;
          return (
            <Card key={card.key} className="flex min-h-[158px] flex-col p-5">
              <div className="flex items-start justify-between">
                <Icon className="size-5" style={{ color: card.color }} />
                <ChevronRight className="size-4 text-muted-foreground/50" />
              </div>
              <div className="mt-3 text-[28px] font-semibold leading-none tabular-nums text-foreground">
                {card.count}
              </div>
              <div className="mt-2">
                <div className="text-sm font-semibold text-foreground">{card.label}</div>
                <p className="mt-0.5 text-xs leading-snug text-muted-foreground">{card.sub}</p>
              </div>
              <div className="mt-auto pt-4">
                <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full"
                    style={{ width, background: card.color }}
                  />
                </div>
              </div>
            </Card>
          );
        })}
      </div>
    </section>
  );
}
