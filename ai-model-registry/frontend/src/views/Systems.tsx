import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { useNavigate } from "react-router";
import { Eye, Trash2, RefreshCw, MoreVertical, Play, ArrowRight, ChevronDown, Search } from "lucide-react";
import { TierBadge, RoleBadge, FormattedDate } from "../components/Badges";
import InitialsAvatar from "../components/InitialsAvatar";
import { api } from "../api/client";
import { useToast, useModalControls } from "../App";
import type { AISystem, AssessmentRow, AssessmentAction, OrgRole } from "../types";
import { Input } from "@ai-trust/ui";
import { Button } from "@ai-trust/ui";
import { Card } from "@ai-trust/ui";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@ai-trust/ui";
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent,
  DropdownMenuItem, DropdownMenuCheckboxItem, DropdownMenuSeparator,
} from "@ai-trust/ui";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
  DialogDescription, DialogFooter, DialogClose,
} from "@ai-trust/ui";
import { cn } from "@/lib/utils";

// Systems fetched per infinite-scroll chunk; the backend caps a request at 200.
const PAGE_SIZE = 25;
const MAX_LIMIT = 200;
// Mirrors OWNER_MATCH_MAX in the registry backend (routers/systems.py).
const OWNER_MATCH_MAX = 50;
const NO_OWNER_MATCH: string[] = [];
const SEARCH_DEBOUNCE_MS = 300;

// Map the indexing worker's lifecycle to 5 even steps so a single document
// animates 20→40→60→80→100%. System percentage = average across documents.
const INDEX_STEP: Record<string, number> = { pending: 1, parsing: 2, embedding: 3, storing: 4, indexed: 5 };

function docProgress(status: string, stage: string | null): number {
  if (status === "indexed") return 1;
  if (status === "failed") return 0;
  if (status === "pending") return INDEX_STEP.pending / 5;
  if (status === "processing") return (INDEX_STEP[stage ?? "parsing"] ?? 2) / 5;
  return 0;
}

// "start"/"continue" open the single-page EU AI Act assessment app in the
// registry itself (/systems/:id/assessment). "view" opens the APPROVED cycle
// read-only in the registry's own per-system assessment view.
function goToAssessments(
  systemId: string,
  action: AssessmentAction,
  rows: AssessmentRow[],
  navigate: (path: string, opts?: { state?: unknown }) => void,
) {
  if (action === "start" || action === "continue") {
    if (action === "start") {
      // Thread the origin so the method page's Cancel returns to this list.
      navigate(`/systems/${systemId}/assessment/method`, { state: { from: "/systems" } });
    } else {
      navigate(`/systems/${systemId}/assessment`);
    }
    return;
  }
  const approved = rows.find((r) => r.status === "approved");
  navigate(approved ? `/systems/${systemId}/assessment/view/${approved.id}` : `/systems/${systemId}`);
}

const ACTION_LABEL: Record<AssessmentAction, string> = {
  start: "Start assessment",
  continue: "Continue last assessment",
  view: "View assessment",
};

// Hardcoded filter option lists — per issue #312 these mirror the spec exactly
// rather than the backend enums. GPAI tiers are intentionally absent from the
// risk filter. The org-role list shows only roles a system can actually be
// assigned today: the solver + CO issue produce provider / deployer / both
// (org_role_from_roles, ISSUABLE_ROLES), and "pending" = not yet assessed.
// importer / distributor / authorised_representative are valid DB values but no
// flow ever produces them (the solver discards them, the CO can't issue them,
// and generation.py has no obligation templates), so they'd filter to nothing.
const RISK_OPTIONS: { label: string; value: string }[] = [
  { label: "Pending", value: "pending" },
  { label: "Prohibited practice", value: "prohibited" },
  { label: "High risk", value: "high" },
  { label: "Transparency Obligations", value: "transparency" },
  { label: "Minimal or No Risk", value: "minimal_no" },
];
const ROLE_OPTIONS: { label: string; value: string }[] = [
  { label: "Pending", value: "pending" },
  { label: "Provider", value: "provider" },
  { label: "Deployer", value: "deployer" },
  { label: "Both Provider and Deployer", value: "both" },
];

// ── OPEN ITEM (issue #312): "Owner / Created By" field source is undecided. ──
// There is no created_by column. Defaulting to business_owners (a username
// resolved to a full name via userMap). The Owner column, the Owner filter and
// the owner search all route through ownerKey/ownerLabel, so switching to a
// different field later is a one-line change here.
function ownerKey(s: AISystem): string {
  return s.business_owners ?? "";
}

function toggle(set: Set<string>, value: string): Set<string> {
  const next = new Set(set);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

function filterLabel(defaultLabel: string, sel: Set<string>, options: { label: string; value: string }[]): string {
  if (sel.size === 0) return defaultLabel;
  if (sel.size === 1) return options.find((o) => o.value === [...sel][0])?.label ?? defaultLabel;
  return `${defaultLabel} (${sel.size})`;
}

// The EU AI Act organisation role is only determined by an assessment (like the
// risk tier), so until one is *completed* (workflow_status === "approved") the row
// shows "Pending" regardless of the stored value — mirroring TierBadge's pending
// mask, but held until approval (not merely until the system leaves "draft").
function effectiveOrgRole(role: OrgRole | null | undefined, workflowStatus?: string): OrgRole {
  if (workflowStatus !== "approved") return "pending";
  return role ?? "pending";
}

export default function Systems() {
  const navigate = useNavigate();
  const [systems, setSystems] = useState<AISystem[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [owners, setOwners] = useState<string[]>([]);
  const [userMap, setUserMap] = useState<Record<string, { firstName: string; lastName: string }>>({});
  const [assessmentsBySystem, setAssessmentsBySystem] = useState<Record<string, AssessmentRow[]>>({});
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [riskSel, setRiskSel] = useState<Set<string>>(new Set());
  const [roleSel, setRoleSel] = useState<Set<string>>(new Set());
  const [ownerSel, setOwnerSel] = useState<Set<string>>(new Set());
  const [refreshing, setRefreshing] = useState(false);
  const [indexing, setIndexing] = useState<Record<string, { pct: number; active: boolean; failed: boolean }>>({});
  const [deleteTarget, setDeleteTarget] = useState<AISystem | null>(null);
  const { mayWrite, mayApprove, username } = useModalControls();
  const showToast = useToast();
  // Ignore responses of superseded requests (fast typing / filter changes).
  const loadSeq = useRef(0);
  const sentinelRef = useRef<HTMLDivElement>(null);

  // Debounce the search box.
  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [search]);

  // Full names live in Keycloak, not Postgres: resolve the search term against
  // the user names already loaded for display and let the server match those
  // owners' usernames too. A very unspecific term is capped — name/username hits
  // still come from the server-side ILIKE.
  const ownerMatch = useMemo(() => {
    const q = debouncedSearch.trim().toLowerCase();
    if (!q) return NO_OWNER_MATCH;
    return Object.entries(userMap)
      .filter(([, u]) => `${u.firstName} ${u.lastName}`.toLowerCase().includes(q))
      .map(([username]) => username)
      .slice(0, OWNER_MATCH_MAX);
  }, [debouncedSearch, userMap]);

  // Per-system indexing progress (indexed documents / total), read directly from the
  // document-indexing service. Polls every 3s while any system still has documents
  // being indexed. ponytail: one status call per listed system; a batch status
  // endpoint is the upgrade path if the list grows large.
  // `merge` keeps existing entries (an infinite-scroll append queries only its new
  // slice); `isStale` drops the result if a newer list load superseded this one.
  const loadIndexing = useCallback(async (sys: AISystem[], merge = false, isStale?: () => boolean) => {
    const entries = await Promise.all(
      sys.map(async (s) => {
        try {
          const docs = await api.listIndexedDocuments(s.id);
          if (docs.length === 0) return null;
          const frac = docs.reduce((a, d) => a + docProgress(d.status, d.stage), 0) / docs.length;
          // active/failed drive the Processing column's color + tooltip (assessments are
          // no longer gated on indexing, #448); keep polling only while real work is in
          // flight; surface failures separately so a failed doc doesn't look like a
          // stalled percentage.
          const active = docs.some((d) => d.status === "pending" || d.status === "processing");
          const failed = docs.some((d) => d.status === "failed");
          return [s.id, { pct: Math.round(frac * 100), active, failed }] as const;
        } catch {
          return null;
        }
      }),
    );
    if (isStale?.()) return;
    const next = Object.fromEntries(entries.filter((e): e is NonNullable<typeof e> => e !== null));
    setIndexing((prev) => (merge ? { ...prev, ...next } : next));
  }, []);

  const hasFilters = debouncedSearch.trim() !== "" || riskSel.size > 0 || roleSel.size > 0 || ownerSel.size > 0;

  // Fetch one slice of systems (filters applied server-side) plus the
  // assessments of exactly those systems (issue #389 — no fixed-size "fetch
  // all" slices). `append` adds the slice below the rows already shown
  // (infinite scroll); otherwise it replaces the list (filter change/refresh).
  const fetchSlice = useCallback(async (offset: number, limit: number, append: boolean) => {
    const seq = append ? loadSeq.current : ++loadSeq.current;
    if (append) setLoadingMore(true);
    else {
      setRefreshing(true);
      // A reset supersedes any in-flight append, whose finally will be skipped.
      setLoadingMore(false);
    }
    try {
      const res = await api.getSystemsPage({
        limit,
        offset,
        search: debouncedSearch,
        ownerMatch,
        tier: [...riskSel],
        orgRole: [...roleSel],
        owner: [...ownerSel],
      });
      if (seq !== loadSeq.current) return;
      const assessments = await api
        .getAssessmentsForSystems(res.items.map((s) => s.id))
        .catch(() => [] as AssessmentRow[]);
      if (seq !== loadSeq.current) return;
      const byId: Record<string, AssessmentRow[]> = {};
      for (const row of assessments) (byId[row.ai_system_id] ??= []).push(row);
      if (append) {
        // Skip rows already shown — a system created meanwhile shifts offsets.
        setSystems((prev) => {
          const seen = new Set(prev.map((s) => s.id));
          return [...prev, ...res.items.filter((s) => !seen.has(s.id))];
        });
        setAssessmentsBySystem((prev) => ({ ...prev, ...byId }));
      } else {
        setSystems(res.items);
        setAssessmentsBySystem(byId);
      }
      setTotal(res.total);
      void loadIndexing(res.items, append, () => seq !== loadSeq.current);
    } catch (e) {
      if (seq === loadSeq.current) showToast(`Failed to load systems: ${(e as Error).message}`, true);
    } finally {
      if (seq === loadSeq.current) {
        if (append) setLoadingMore(false);
        else setRefreshing(false);
      }
    }
  }, [debouncedSearch, ownerMatch, riskSel, roleSel, ownerSel, showToast, loadIndexing]);

  // Filters changed → start over from the top.
  useEffect(() => { fetchSlice(0, PAGE_SIZE, false); }, [fetchSlice]);

  const hasMore = systems.length < total;
  const loadMore = useCallback(() => {
    if (refreshing || loadingMore || !hasMore) return;
    fetchSlice(systems.length, PAGE_SIZE, true);
  }, [refreshing, loadingMore, hasMore, systems.length, fetchSlice]);

  // Load the next slice when the sentinel below the table scrolls into view.
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore) return;
    const obs = new IntersectionObserver(
      (entries) => { if (entries[0]?.isIntersecting) loadMore(); },
      { rootMargin: "200px" },
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [hasMore, loadMore]);

  // Filter-independent data: owner options + user names for display.
  const loadMeta = useCallback(async () => {
    const [ownerList, allUsers] = await Promise.all([
      api.getSystemOwners().catch(() => [] as string[]),
      api.getAllUsers().catch(() => []),
    ]);
    const map: Record<string, { firstName: string; lastName: string }> = {};
    for (const u of allUsers) map[u.username] = { firstName: u.firstName, lastName: u.lastName };
    setOwners(ownerList);
    setUserMap(map);
  }, []);

  useEffect(() => { loadMeta(); }, [loadMeta]);

  // Reload everything currently loaded (keeps the scroll position).
  const refresh = useCallback(() => {
    fetchSlice(0, Math.min(MAX_LIMIT, Math.max(PAGE_SIZE, systems.length)), false);
    loadMeta();
  }, [fetchSlice, loadMeta, systems.length]);

  const ownerLabel = useCallback((s: AISystem) => {
    const key = ownerKey(s);
    if (!key) return "—";
    const u = userMap[key];
    const full = [u?.firstName, u?.lastName].filter(Boolean).join(" ");
    return full || key;
  }, [userMap]);

  const ownerOptions = useMemo(() => {
    return owners
      .map((value) => {
        const u = userMap[value];
        const label = [u?.firstName, u?.lastName].filter(Boolean).join(" ") || value;
        return { value, label };
      })
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [owners, userMap]);

  // Re-poll every loaded row while any document is still being indexed.
  useEffect(() => {
    const active = Object.values(indexing).some((v) => v.active);
    if (!active) return;
    const t = setInterval(() => loadIndexing(systems), 3000);
    return () => clearInterval(t);
  }, [indexing, systems, loadIndexing]);

  function assessmentAction(systemId: string): AssessmentAction {
    const rows = assessmentsBySystem[systemId] ?? [];
    if (rows.length === 0) return "start";
    if (rows.some((r) => r.status === "approved")) return "view";
    return "continue";
  }

  // Mirrors the backend: Owner only (no CO bypass), and only once every assessment
  // has been deleted.
  function canDelete(s: AISystem): boolean {
    return mayWrite && username === s.business_owners && (assessmentsBySystem[s.id] ?? []).length === 0;
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    try {
      await api.deleteSystem(deleteTarget.id);
      void api.deleteIndexedDocumentsForSystem(deleteTarget.id).catch(() => {});
      showToast("System deleted");
      setDeleteTarget(null);
      refresh();
    } catch (e) {
      showToast(`Delete failed: ${(e as Error).message}`, true);
    }
  }

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-card px-6 py-3">
        <div className="relative w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="text"
            className="w-full pl-9"
            placeholder="Search by system name or owner name"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <div className="flex-1" />

        <FilterDropdown
          label={filterLabel("All Risk Classifications", riskSel, RISK_OPTIONS)}
          options={RISK_OPTIONS}
          selected={riskSel}
          onToggle={(v) => setRiskSel((s) => toggle(s, v))}
        />
        <FilterDropdown
          label={filterLabel("All Organisation Roles", roleSel, ROLE_OPTIONS)}
          options={ROLE_OPTIONS}
          selected={roleSel}
          onToggle={(v) => setRoleSel((s) => toggle(s, v))}
        />
        <FilterDropdown
          label={filterLabel("All Owners", ownerSel, ownerOptions)}
          options={ownerOptions}
          selected={ownerSel}
          onToggle={(v) => setOwnerSel((s) => toggle(s, v))}
        />

        <Button variant="ghost" onClick={refresh} disabled={refreshing}>
          <RefreshCw className={cn(refreshing && "animate-spin")} /> Refresh
        </Button>
      </div>

      <div className="px-6 py-5">
        <Card className="overflow-x-auto p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="normal-case">System Name</TableHead>
                <TableHead className="normal-case">Owner / Created By</TableHead>
                <TableHead className="normal-case">Contributors</TableHead>
                <TableHead className="normal-case">Risk Classification</TableHead>
                <TableHead className="normal-case">Organisation Role</TableHead>
                <TableHead className="normal-case">Processing</TableHead>
                <TableHead className="normal-case">Registration Date</TableHead>
                <TableHead className="normal-case">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {systems.length === 0 ? (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={8} className="py-10 text-center text-muted-foreground">
                    {hasFilters ? "No systems match the current filters." : 'No systems registered yet. Click "Register System" to add one.'}
                  </TableCell>
                </TableRow>
              ) : systems.map((s) => {
                const action = assessmentAction(s.id);
                return (
                  <TableRow key={s.id} onClick={() => navigate(`/systems/${s.id}`)} className="cursor-pointer">
                    <TableCell>
                      <div className="max-w-[220px] truncate font-medium underline underline-offset-2" title={s.name}>{s.name}</div>
                      <div className="text-xs text-muted-foreground">{s.id} · v{s.version}</div>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <InitialsAvatar name={ownerLabel(s)} />
                        <span className="text-[13px]">{ownerLabel(s)}</span>
                      </div>
                    </TableCell>
                    <TableCell className="text-[13px] text-muted-foreground">
                      {s.contributors && s.contributors.length > 0 ? (
                        <span title={s.contributors.map((u) => { const usr = userMap[u]; return [usr?.firstName, usr?.lastName].filter(Boolean).join(" ") || u; }).join(", ")}>
                          {s.contributors.length} contributor{s.contributors.length > 1 ? "s" : ""}
                        </span>
                      ) : "—"}
                    </TableCell>
                    <TableCell><TierBadge tier={s.tier} workflowStatus={s.workflow_status} transparency={s.co_issued_transparency} /></TableCell>
                    <TableCell><RoleBadge role={effectiveOrgRole(s.org_role, s.workflow_status)} /></TableCell>
                    <TableCell className="text-[13px]">
                      {(() => {
                        const e = indexing[s.id];
                        if (!e) return <span className="text-muted-foreground">—</span>;
                        if (e.failed) return <span className="font-medium text-[var(--danger-fg)]" title="One or more documents failed to process">{e.pct}% · failed</span>;
                        const indexingTitle = e.active
                          ? "Documents are being processed. You can start the assessment now — processed documents are used to pre-fill the compliance questionnaire."
                          : "All documents processed. Processed documents are used to pre-fill the compliance questionnaire.";
                        return <span className={cn("font-medium", e.active ? "text-[var(--brand)]" : "text-[var(--success)]")} title={indexingTitle}>{e.pct}%</span>;
                      })()}
                    </TableCell>
                    <TableCell className="text-[13px] text-muted-foreground"><FormattedDate iso={s.created_at} /></TableCell>
                    <TableCell>
                      <div className="flex gap-1" onClick={(e) => e.stopPropagation()}>
                        <Button variant="outline" size="icon" className="size-8" title="View details" onClick={() => navigate(`/systems/${s.id}`)}>
                          <Eye />
                        </Button>
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button variant="outline" size="icon" className="size-8" title="More actions">
                              <MoreVertical />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem
                              disabled={action === "start" && mayApprove}
                              title={
                                action === "start" && mayApprove
                                  ? "Compliance Officers cannot start assessments"
                                  : undefined
                              }
                              onSelect={() => goToAssessments(s.id, action, assessmentsBySystem[s.id] ?? [], navigate)}>
                              {action === "start" ? <Play /> : <ArrowRight />}
                              {ACTION_LABEL[action]}
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem
                              variant="destructive"
                              disabled={!canDelete(s)}
                              onSelect={() => setDeleteTarget(s)}
                            >
                              <Trash2 /> Delete system
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
        {/* Infinite-scroll trigger: invisible until more systems are being fetched. */}
        <div ref={sentinelRef} className="flex justify-center py-3">
          {loadingMore && <RefreshCw className="size-4 animate-spin text-muted-foreground" />}
        </div>
      </div>



      <Dialog open={!!deleteTarget} onOpenChange={(open) => { if (!open) setDeleteTarget(null); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Delete {deleteTarget?.name}?</DialogTitle>
            <DialogDescription>This action cannot be undone. The system is permanently removed from the registry.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Cancel</Button>
            </DialogClose>
            <Button variant="destructive" onClick={confirmDelete}>Delete</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function FilterDropdown({
  label, options, selected, onToggle,
}: {
  label: string;
  options: { label: string; value: string }[];
  selected: Set<string>;
  onToggle: (value: string) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" className="gap-1">
          {label} <ChevronDown className="opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        {options.length === 0 ? (
          <div className="px-2 py-1.5 text-sm text-muted-foreground">No options</div>
        ) : options.map((o) => (
          <DropdownMenuCheckboxItem
            key={o.value}
            checked={selected.has(o.value)}
            onCheckedChange={() => onToggle(o.value)}
            onSelect={(e) => e.preventDefault()}
          >
            {o.label}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
