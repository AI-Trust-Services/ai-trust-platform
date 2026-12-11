import { useEffect, useState, type ChangeEvent, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router";
import { Save, XCircle, ChevronDown } from "lucide-react";
import { useAssessment } from "./AssessmentApp";
import { api } from "../../api/client";
import { cn } from "@/lib/utils";
import { SolverPanel, solverTier } from "./SolverPanel";
import { orgRoleLabel } from "../../constants/orgRoles";

function mapLabelToTier(labelId: string | undefined): string {
  // Shared with the sidebar/start-page preliminary badge so every surface derives the
  // tier identically (#498). Empty when no solver result (dropdown stays unset).
  return labelId ? solverTier(labelId) : "";
}

// Tiers the CO may issue (the dropdown options). gpai-* are not CO-issuable.
const ISSUABLE: { value: string; label: string }[] = [
  { value: "minimal_no", label: "Minimal or no risk" },
  { value: "high", label: "High-risk" },
  { value: "prohibited", label: "Prohibited practice" },
];

// Org roles the CO may confirm/adjust (#498). Must mirror ISSUABLE_ROLES in the
// backend schema (ai-system-registry/backend/app/schemas/assessment.py): exactly the
// roles the hierarchy solver emits (org_role_from_roles → provider/deployer/both) and
// that the governance layer generates obligations for. importer/distributor/
// authorised_representative are excluded — issuing one produces no obligation chain.
const ROLE_OPTIONS: { value: string; label: string }[] = [
  { value: "provider", label: "Provider" },
  { value: "deployer", label: "Deployer" },
  { value: "both", label: "Provider & Deployer" },
];

/** Native <select> restyled to the design's single chevron-down (not the browser's
 * default double-arrow): appearance-none hides the native indicator and a lucide
 * ChevronDown is overlaid on the right. Kept as a native select so the empty-string
 * placeholder sentinel + onChange/value flow are unchanged. */
function IssueSelect({
  value,
  onChange,
  disabled,
  children,
}: {
  value: string;
  onChange: (e: ChangeEvent<HTMLSelectElement>) => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="relative mt-2 w-full max-w-sm">
      <select
        className={cn(
          "h-10 w-full appearance-none rounded-md border border-border bg-background py-2 pl-3 pr-9 text-sm",
          "focus:outline-none focus:ring-2 focus:ring-ring",
          disabled && "cursor-not-allowed opacity-60",
        )}
        value={value}
        onChange={onChange}
        disabled={disabled}
      >
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
    </div>
  );
}

/** #348 / #498 — Compliance Officer "Issue a Risk Classification" end view. */
export default function CoIssueView() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { state, solverResult, coOverrides, basePath, flushCoSave } = useAssessment();

  const [tier, setTier] = useState<string>("");
  const [coTouched, setCoTouched] = useState(false);
  const [transparency, setTransparency] = useState(false);
  // Separate touched-guard for transparency (#504): it tracks the solver's Art. 50
  // recommendation independently of the tier, so a tier change never freezes or
  // clears it — the value stays path-independent.
  const [transparencyTouched, setTransparencyTouched] = useState(false);
  // Org role (#498). Separate touched-guard so the solver/state prefill doesn't
  // clobber a manual CO choice.
  const [orgRole, setOrgRole] = useState<string>("");
  const [roleTouched, setRoleTouched] = useState(false);

  // Prefill the dropdown from the solver once it arrives — but only if the CO
  // hasn't manually selected a tier yet. Once-Initializer can't do this because
  // solverResult is usually null at mount (async fetch hasn't landed yet).
  useEffect(() => {
    if (coTouched || !solverResult) return;
    const derived = solverResult.risk ? mapLabelToTier(solverResult.risk.labelId) : undefined;
    if (derived) setTier(derived);
  }, [solverResult, coTouched]);

  // Transparency is orthogonal to the risk tier (it tracks the solver's Art. 50
  // TRANSPARENCY recommendation, which depends on the chatbot/synthetic-content
  // flags, not on the tier). Mirror that recommendation until the CO changes the
  // transparency dropdown itself — guarded by its OWN touched flag so tier changes
  // never freeze or clear it, and the value re-syncs if the solver re-runs. The
  // prohibited case is handled purely by the read-time mask below (the value is
  // kept, just hidden/greyed), so it reappears when the CO leaves prohibited —
  // making step 3 identical regardless of the click path (#504).
  useEffect(() => {
    if (transparencyTouched || !solverResult) return;
    setTransparency(solverResult.transparency?.result ?? false);
  }, [solverResult, transparencyTouched]);

  // Prefill the role dropdown from the role resolved during prefill (state.org_role),
  // unless the CO has already chosen one. "pending"/null leaves it unselected so the
  // required-field gate forces a deliberate pick.
  useEffect(() => {
    if (roleTouched) return;
    const r = state.org_role;
    if (r && r !== "pending") setOrgRole(r);
  }, [state.org_role, roleTouched]);

  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Transparency is allowed for all tiers except prohibited.
  const transparencyAllowed = tier !== "" && tier !== "prohibited";

  // Role + tier are required; transparency is optional.
  const issueEnabled = !busy && !!tier && !!orgRole && confirmed;
  const rejectEnabled = !busy && note.trim().length > 0;

  const doIssue = async () => {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      // #504 — flush pending CO autosaves first so the server's persisted
      // co_draft_answers matches the co_answers we send for audit; the backend
      // rejects (409) a mismatch, and a failed save surfaces here instead of
      // silently issuing against stale answers.
      await flushCoSave();
      await api.issueClassification(id, {
        tier,
        transparency: transparencyAllowed && transparency,
        org_role: orgRole || undefined,
        // #481: the CO's per-question answer edits (deltas) — persisted into the
        // co_issued dossier bundle for audit traceability. Empty = no edits.
        co_answers: Object.keys(coOverrides).length ? coOverrides : undefined,
        note: note.trim() || undefined,
        confirmed,
      });
      navigate(`/systems/${id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Issue failed");
    } finally {
      setBusy(false);
    }
  };

  const doReject = async () => {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      await api.rejectAssessment(id, note.trim());
      navigate(`/systems/${id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Return failed");
    } finally {
      setBusy(false);
    }
  };

  // #481 — once issued, this screen becomes a read-only record of the final
  // classification (selection + the CO's comment), reachable via the "View issued
  // classification" button on the review page. Works for the live approved cycle and
  // for a historical ("View results") cycle (values come from the loaded state).
  if (state.status_label === "approved") {
    const tierLabel = ISSUABLE.find((o) => o.value === state.tier)?.label ?? state.tier;
    const roleLabel = state.org_role ? orgRoleLabel(state.org_role) : "—";
    const Row = ({ label, value }: { label: string; value: string }) => (
      <div className="flex items-baseline justify-between gap-4 border-b border-border py-2 last:border-0">
        <span className="text-sm text-muted-foreground">{label}</span>
        <span className="text-sm font-medium">{value}</span>
      </div>
    );
    return (
      <div className="mx-auto max-w-3xl px-8 py-8">
        <p className="text-sm text-muted-foreground">EU AI Act Compliance</p>
        <h1 className="mt-1 text-3xl font-bold">Issued risk classification</h1>
        <p className="mt-3 text-muted-foreground">
          The compliance officer has issued the final EU AI Act classification for this assessment.
        </p>

        <div className="mt-6 rounded-xl border border-border bg-card p-6">
          <span className="rounded-full bg-[#eaecee] px-3 py-1 text-xs font-medium text-[#556b82]">
            Compliance Officer
          </span>
          <div className="mt-4">
            <Row label="Risk classification" value={tierLabel} />
            <Row label="Organisation role" value={roleLabel} />
            <Row
              label="Transparency obligations"
              value={state.transparency ? "Issued" : "Not issued"}
            />
          </div>
          <div className="mt-4">
            <p className="text-sm font-medium">Comment</p>
            <p className="mt-1 whitespace-pre-wrap text-sm text-muted-foreground">
              {state.co_issued_note?.trim() || "No comment was left."}
            </p>
          </div>
        </div>

        <div className="mt-6 flex items-center justify-between">
          <button
            onClick={() => navigate(basePath)}
            className="text-sm text-muted-foreground hover:text-foreground"
          >
            Back to assessment
          </button>
          <button
            onClick={() => navigate(`/systems/${id}`)}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-4 py-2 text-sm hover:bg-accent"
          >
            <Save className="size-3.5" /> Save and close
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl px-8 py-8">
      <p className="text-sm text-muted-foreground">EU AI Act Compliance</p>
      <h1 className="mt-1 text-3xl font-bold">Issue a risk classification</h1>
      <p className="mt-3 text-muted-foreground">
        Once you have reviewed all questions and documentation, please issue a risk classification to the Owner and
        contributors of this AI System.
      </p>

      {/* Preliminary (solver) result — read-only for the CO, with the #498 heading + role. */}
      <div className="mt-6">
        <SolverPanel solverResult={solverResult} heading role={orgRole || state.org_role} />
      </div>

      {/* CO classification panel — "Confirm or adjust the assessment outcomes" (#498) */}
      <div className="mt-4 rounded-xl border border-border bg-card p-6">
        <span className="rounded-full bg-[#eaecee] px-3 py-1 text-xs font-medium text-[#556b82]">
          Compliance Officer
        </span>
        <h2 className="mt-4 text-xl font-bold">Confirm or adjust the assessment outcomes</h2>

        {/* Org role — required */}
        <label className="mt-5 block text-sm font-medium">
          Confirm the organization&rsquo;s role <span className="text-[var(--danger-fg)]">*</span>
        </label>
        <IssueSelect
          value={orgRole}
          onChange={(e) => {
            setRoleTouched(true);
            setOrgRole(e.target.value);
          }}
        >
          <option value="">Select a role</option>
          {ROLE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </IssueSelect>

        {/* Risk classification — required */}
        <label className="mt-5 block text-sm font-medium">
          Select a final risk classification to issue: <span className="text-[var(--danger-fg)]">*</span>
        </label>
        <IssueSelect
          value={tier}
          onChange={(e) => {
            setCoTouched(true);
            setTier(e.target.value);
          }}
        >
          <option value="">No risk classification</option>
          {ISSUABLE.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </IssueSelect>

        {/* Transparency obligations (Art. 50) — optional, not available for prohibited */}
        <label className="mt-5 block text-sm font-medium">Add transparency obligations (Optional)</label>
        <IssueSelect
          value={transparencyAllowed && transparency ? "transparency" : "none"}
          disabled={!transparencyAllowed}
          onChange={(e) => {
            setTransparencyTouched(true);
            setTransparency(e.target.value === "transparency");
          }}
        >
          <option value="none">No transparency obligations</option>
          <option value="transparency">Transparency Obligations</option>
        </IssueSelect>
        {!transparencyAllowed && tier === "prohibited" && (
          <p className="mt-1 text-xs text-muted-foreground">
            Transparency obligations cannot be issued alongside a prohibited practice.
          </p>
        )}

        {/* Covering note */}
        <label className="mt-5 block text-sm font-medium">Leave a comment (Optional)</label>
        <textarea
          className="mt-2 min-h-28 w-full rounded-md border border-border p-3 text-sm"
          placeholder="Enter your text here"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <p className="mt-1 text-xs text-muted-foreground">
          Optional when issuing — a comment is required to reject the assessment.
        </p>
      </div>

      {/* Confirmation checkbox — gates Issue */}
      <label className="mt-4 flex items-center gap-2 rounded-md border border-border p-4 text-sm">
        <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        <span>
          I confirm I have reviewed all assessment questions and that the issued risk classification accurately
          reflects the properties of this AI System.
        </span>
      </label>

      {error && <p className="mt-3 text-sm text-[var(--danger-fg)]">{error}</p>}

      {/* Bottom bar */}
      <p className="mt-6 text-sm font-medium text-muted-foreground">Assessment finalization actions:</p>
      <div className="mt-2 flex items-center justify-end">
        <div className="flex items-center gap-3">
          <button
            onClick={() => navigate(`/systems/${id}`)}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-4 py-2 text-sm hover:bg-accent"
          >
            <Save className="size-3.5" /> Save and close
          </button>
          <button
            onClick={doReject}
            disabled={!rejectEnabled}
            title={rejectEnabled ? undefined : "Add a comment above to reject"}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
          >
            <XCircle className="size-3.5" /> Reject with comments
          </button>
          <button
            onClick={doIssue}
            disabled={!issueEnabled}
            className={cn(
              "rounded-md px-5 py-2 text-sm font-semibold text-white",
              issueEnabled ? "bg-[#1147E9] hover:bg-[#0d39c4]" : "cursor-not-allowed bg-[#9db4f5]",
            )}
          >
            Issue risk classification
          </button>
        </div>
      </div>
    </div>
  );
}
