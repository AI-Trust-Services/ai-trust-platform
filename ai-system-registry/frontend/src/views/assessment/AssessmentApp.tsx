import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { Outlet, useNavigate, useParams, useMatch, useLocation } from "react-router";
import { Loader2, Save } from "lucide-react";
import type { AssessmentState, ResolveResponse, TierKey } from "../../types";
import { api } from "../../api/client";
import { usePermissions } from "../../hooks/usePermissions";
import { isGated, isMultiselect, QUESTION_DEF_BY_ID, withCoOverrides } from "../../config/aiQuestionnaire";
import { AssessmentSidebar, ORDERED_QUESTION_KEYS } from "./AssessmentSidebar";
import { hasClassificationSignal } from "./SolverPanel";
import { ComplianceAdvisor } from "./ComplianceAdvisor";
import { solverTier } from "./SolverPanel";
import { ASSESSMENT_SECTIONS } from "./AssessmentSidebar";

interface AssessmentCtx {
  state: AssessmentState;
  reload: () => Promise<AssessmentState>;
  savedAt: number | null;
  markSaved: () => void;
  // Username → display name. Populated lazily on first QuestionView mount so
  // roles that never open a question (e.g. CO on CoIssueView) pay no cost.
  userMap: Record<string, { firstName: string; lastName: string }>;
  // Call once from QuestionView to trigger the fetch (idempotent — ref-guarded).
  ensureUserMap: () => void;
  // Base path for all nested links — `/systems/:id/assessment` for the live cycle,
  // or `/systems/:id/assessment/view/:assessmentId` for a read-only historical one,
  // so in-app navigation stays pinned to the cycle being viewed.
  basePath: string;
  // Hierarchy solver result — null until pipeline finishes and ≥1 answer is confirmed.
  solverResult: ResolveResponse | null;
  // Trigger a fresh solver call. Pass the fresh state from reload() to avoid stale refs.
  fetchSolverResult: (s?: AssessmentState) => Promise<boolean>;
  // #481 — Compliance-Officer per-question answer overrides, held session-local and
  // NEVER written to question_states (the cycle is locked for the CO). They feed the
  // resolver as `answers` overrides and are sent with the issue call for the dossier.
  coOverrides: Record<string, string[]>;
  setCoOverride: (questionKey: string, values: string[]) => void;
  // #498 — the question_keys the CO has confirmed this review (session state mirrored
  // to Assessment.co_confirmed_keys). Drives sidebar Complete/Incomplete + issue gate.
  coConfirmed: string[];
  // Confirm/unconfirm a question as the CO. Persists (best-effort) and re-solves.
  toggleCoConfirm: (questionKey: string, confirmed: boolean) => void;
  // Questions whose answer was changed AFTER being CO-confirmed: the previously
  // sufficient comment no longer counts, so a fresh comment is required before the CO
  // can re-confirm. Session-local (resets on a full reload). Cleared by markCoCommented.
  coStaleKeys: string[];
  // Clear a question's stale flag — a fresh comment satisfies the re-change gate.
  markCoCommented: (questionKey: string) => void;
  // Re-mark a question stale + unconfirm it — used when the CO deletes the comment that
  // justified a changed answer, so the justification must be re-provided.
  restaleCoQuestion: (questionKey: string) => void;
  // #504 — await the pending CO autosaves and persist the freshest answers; rejects
  // on a persistence failure. The issue flow calls this before issuing so the audited
  // answers match the server's persisted draft (and a failed save blocks the issue).
  flushCoSave: () => Promise<void>;
  // #498 — true once every applicable (non-gated) question is CO-confirmed: the gate
  // for the CO's "Issue a Risk Classification" action. Always false outside CO review.
  coAllConfirmed: boolean;
}

const Ctx = createContext<AssessmentCtx | null>(null);
export const useAssessment = () => {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAssessment must be used within AssessmentApp");
  return c;
};

function sectionForQuestion(questionKey?: string): string | undefined {
  if (!questionKey) return undefined;
  return ASSESSMENT_SECTIONS.find((s) => s.questionKeys.includes(questionKey))?.key;
}

const LABEL_TO_TIER: Record<string, TierKey> = {
  PROHIBITED: "prohibited",
  HIGH_RISK: "high",
  MINIMAL: "minimal",
};
function labelToTier(labelId: string): TierKey | undefined {
  return LABEL_TO_TIER[labelId];
}

/** Full-height single-page assessment app: loads/prefills state, renders the left
 * progress sidebar, the active screen (start page or question view via Outlet),
 * and the right advisor. */
export default function AssessmentApp() {
  const { id, assessmentId: viewAssessmentId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  // "View results": the /assessment/view/:assessmentId route opens that specific
  // (historical) cycle read-only, regardless of write permission.
  const { can, loading: permsLoading, username } = usePermissions();
  const [state, setState] = useState<AssessmentState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [userMap, setUserMap] = useState<
    Record<string, { firstName: string; lastName: string }>
  >({});
  const userMapLoaded = useRef(false);
  const [advisorExpanded, setAdvisorExpanded] = useState(false);

  // Lazily resolve usernames → display names. Called by QuestionView on first
  // mount so roles that never open a question (e.g. CO on CoIssueView) pay zero
  // Keycloak round-trips. The ref guard prevents a double-fetch when two question
  // navigations happen in quick succession.
  const ensureUserMap = useCallback(() => {
    if (userMapLoaded.current) return;
    userMapLoaded.current = true;
    api
      .getAllUsers()
      .then((users) => {
        const m: Record<string, { firstName: string; lastName: string }> = {};
        for (const u of users)
          m[u.username] = { firstName: u.firstName, lastName: u.lastName };
        setUserMap(m);
      })
      .catch(() => setUserMap({}));
  }, []);

  // A question can be active under either the editable base or the read-only
  // /view/:assessmentId base.
  const editMatch = useMatch("/systems/:id/assessment/q/:questionKey");
  const viewMatch = useMatch(
    "/systems/:id/assessment/view/:assessmentId/q/:questionKey",
  );
  const activeQuestionKey =
    editMatch?.params.questionKey ?? viewMatch?.params.questionKey;

  const load = useCallback(async () => {
    // Wait for permissions to resolve: usePermissions is fail-closed (can() is
    // false while loading), so loading first would wrongly send a writer down the
    // read path and skip prefill on a brand-new assessment.
    if (!id || permsLoading) return;
    try {
      // A specific-assessment view (View results) is always read-only via /state.
      // Approvers (the compliance officer) are reviewers → always GET /state,
      // never the write-gated POST /open prefill — even though the CO role now
      // also holds systems:write (for system registration/editing), it must not
      // trigger prefill/reclassification by opening an assessment. Writers who
      // are NOT approvers (owner / engineer) first check /state:
      //   • cycle already opened (question_states seeded) → use state directly
      //     (method was chosen).
      //   • not yet opened (fresh cycle) → redirect to method selection so the
      //     user picks AI-assisted vs manual before we call /open.
      // NOTE: `questions` is always the full static catalogue — it can't signal
      // "already opened". `prefilled` (question_states seeded) is the real flag.
      if (viewAssessmentId) {
        const s = await api.getAssessmentState(id, viewAssessmentId);
        setState(s);
      } else if (can("systems:approve")) {
        const s = await api.getAssessmentState(id);
        setState(s);
      } else if (can("systems:write")) {
        const s = await api.getAssessmentState(id);
        if (!s.prefilled) {
          // Cycle not opened yet — send to method selection. Forward the origin
          // so the method page's Cancel returns to wherever this flow started.
          navigate(`/systems/${id}/assessment/method`, {
            replace: true,
            state: { from: (location.state as { from?: string } | null)?.from },
          });
          return;
        }
        // A failed OR stub prefill still seeded question_states (prefilled=true),
        // so GET /state alone would never retry. Re-POST /open to re-trigger the
        // background pipeline (idempotent; backend re-runs when llm_status is
        // failed or stub). This lets a stub cycle be re-analysed once a provider
        // has been configured, instead of being stuck on the "contact admin" banner.
        setState(
          s.prefill_failed || s.prefill_stub ? await api.openAssessment(id) : s,
        );
      } else {
        const s = await api.getAssessmentState(id);
        setState(s);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to open assessment");
    }
    // Depend on permsLoading + viewAssessmentId, not can (a fresh closure each
    // render would loop).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, permsLoading, viewAssessmentId]);

  useEffect(() => {
    load();
  }, [load]);

  const reload = useCallback(async (): Promise<AssessmentState> => {
    if (!id) throw new Error("no system id");
    const s = await api.getAssessmentState(id, viewAssessmentId);
    setState(s);
    return s;
  }, [id, viewAssessmentId]);

  // Poll GET /state every 3 s while the background prefill pipeline is running.
  // Stops automatically when prefill_pending flips to false (all batches done).
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const prefillPending = state?.prefill_pending;
  const hasState = state != null;
  useEffect(() => {
    if (!hasState) return;
    if (prefillPending) {
      if (pollRef.current) return; // already polling
      pollRef.current = setInterval(async () => {
        try {
          const s = await api.getAssessmentState(id!, viewAssessmentId);
          setState(s);
          if (!s.prefill_pending) {
            clearInterval(pollRef.current!);
            pollRef.current = null;
          }
        } catch {
          // ignore transient errors; keep polling
        }
      }, 3000);
    } else {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    }
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [hasState, prefillPending, id, viewAssessmentId]);

  const markSaved = useCallback(() => setSavedAt(Date.now()), []);

  // Hierarchy solver — null until pipeline is done and ≥1 answer is confirmed.
  const [solverResult, setSolverResult] = useState<ResolveResponse | null>(null);
  // #481 — CO per-question answer overrides (session-local). A ref mirrors the state
  // so fetchSolverResult reads the freshest map without being recreated each change.
  const [coOverrides, setCoOverrides] = useState<Record<string, string[]>>({});
  const coOverridesRef = useRef(coOverrides);
  coOverridesRef.current = coOverrides;
  // #498 — CO per-question confirmations (session state, mirrored to the server).
  const [coConfirmed, setCoConfirmed] = useState<string[]>([]);
  const coConfirmedRef = useRef(coConfirmed);
  coConfirmedRef.current = coConfirmed;
  // Questions changed AFTER being CO-confirmed — their prior comment no longer counts
  // (session-local; a fresh comment via markCoCommented clears the flag).
  const [coStaleKeys, setCoStaleKeys] = useState<string[]>([]);
  const coStaleKeysRef = useRef(coStaleKeys);
  coStaleKeysRef.current = coStaleKeys;
  // stateRef lets fetchSolverResult read the latest state without being recreated
  // on every state update (avoids re-triggering effects that depend on it).
  const stateRef = useRef(state);
  stateRef.current = state;

  // Returns true if the solver result was fetched, false on any early-out or error
  // (lets the initial-call effect retry instead of giving up after one failed attempt).
  const fetchSolverResult = useCallback(async (s?: AssessmentState): Promise<boolean> => {
    if (!id) return false;
    // s from reload() avoids staleRef after a confirm; fallback for mount-time calls.
    const questions = (s ?? stateRef.current)?.questions;
    if (!questions) return false;
    const answers: Record<string, string[]> = {};
    for (const q of questions) {
      // Only manual answers as overrides — keeps LLM confidence for unmodified questions.
      if (q.answer_source !== "manual" || !q.answer) continue;
      const def = QUESTION_DEF_BY_ID[q.question_key];
      if (def && isMultiselect(def)) {
        try {
          // Multiselect stored as JSON string '["A","B"]' — parse to array or solver gets a no-op.
          const parsed = JSON.parse(q.answer);
          answers[q.question_key] = Array.isArray(parsed) ? parsed : [q.answer];
        } catch {
          answers[q.question_key] = [q.answer];
        }
      } else {
        answers[q.question_key] = [q.answer];
      }
    }
    // Overlay the CO's per-question overrides (win on conflict) so the preview the
    // CO sees reflects their edits on top of the owner's submitted answers.
    Object.assign(answers, coOverridesRef.current);
    const overrides = Object.keys(answers).length ? { answers } : {};
    try {
      const result = await api.resolveClassification(id, overrides);
      setSolverResult(result);
      return true;
    } catch {
      // best-effort — panel stays empty on error, caller may retry
      return false;
    }
  }, [id]);

  // #504 — only the ASSIGNED compliance officer (or any approver when none is
  // assigned) acts as the reviewing CO. Mirrors the backend 403 on /co-answers,
  // /issue and /reject so the UI never offers review actions the server rejects.
  const isAssignedCo = (s: AssessmentState | null): boolean =>
    !!s &&
    (!s.compliance_officer_username || s.compliance_officer_username === username);

  // #498 — serialize CO autosaves through a single promise chain so overlapping
  // edits/confirmations cannot commit out of order (each PUT replaces both maps
  // wholesale, so an older request landing last would otherwise clobber newer
  // progress). Every link reads the latest refs at send time, so the chain always
  // persists the freshest state and naturally coalesces rapid changes.
  const coSaveChain = useRef<Promise<unknown>>(Promise.resolve());
  const queueCoSave = useCallback(() => {
    if (!id) return;
    coSaveChain.current = coSaveChain.current
      .catch(() => {})
      .then(() =>
        api.saveCoAnswers(id, coOverridesRef.current, coConfirmedRef.current, coStaleKeysRef.current),
      )
      .catch(() => {}); // best-effort — keep the chain alive on a failed save
  }, [id]);

  // #504 — drain the autosave chain, then persist the freshest refs once more and
  // let a failure PROPAGATE (unlike queueCoSave, which swallows it). The issue flow
  // awaits this so the server's co_draft_answers matches the answers it will audit
  // before the classification is issued, and a persistence failure blocks the issue
  // with a visible error instead of silently losing the CO's edits.
  const flushCoSave = useCallback(async () => {
    if (!id) return;
    await coSaveChain.current.catch(() => {});
    await api.saveCoAnswers(id, coOverridesRef.current, coConfirmedRef.current, coStaleKeysRef.current);
  }, [id]);

  // Set a CO override and immediately re-solve with the fresh map. Writing the ref
  // before the fetch keeps it from reading a stale value (state update is async).
  // Also autosaves server-side (serialized, best-effort) so edits survive leaving.
  // #498 — a changed answer reverts its CO confirmation (owner-flow semantics): the
  // CO must re-confirm after editing, keeping the issue gate honest.
  const setCoOverride = useCallback(
    (questionKey: string, values: string[]) => {
      const next = { ...coOverridesRef.current, [questionKey]: values };
      coOverridesRef.current = next;
      setCoOverrides(next);
      // Changing an already-CONFIRMED answer invalidates the comment that justified
      // it — the CO must leave a fresh comment before re-confirming (user rule: an
      // earlier comment is fine until confirmed, but a post-confirm change needs a
      // new one). A change to a not-yet-confirmed answer carries no such debt.
      if (coConfirmedRef.current.includes(questionKey)) {
        const stale = coStaleKeysRef.current.includes(questionKey)
          ? coStaleKeysRef.current
          : [...coStaleKeysRef.current, questionKey];
        coStaleKeysRef.current = stale;
        setCoStaleKeys(stale);
      }
      const nextConfirmed = coConfirmedRef.current.filter((k) => k !== questionKey);
      coConfirmedRef.current = nextConfirmed;
      setCoConfirmed(nextConfirmed);
      void fetchSolverResult();
      queueCoSave();
    },
    [fetchSolverResult, queueCoSave],
  );

  // A fresh CO comment clears the question's stale flag — the re-change is now
  // explained, so the CO may re-confirm. Persist the cleared set (best-effort autosave)
  // so refreshing before the next confirm doesn't re-seed the stale key and wrongly
  // re-block Confirm even though the fresh comment already exists.
  const markCoCommented = useCallback(
    (questionKey: string) => {
      if (!coStaleKeysRef.current.includes(questionKey)) return;
      const next = coStaleKeysRef.current.filter((k) => k !== questionKey);
      coStaleKeysRef.current = next;
      setCoStaleKeys(next);
      queueCoSave();
    },
    [queueCoSave],
  );

  // Deleting a comment that justified a CO answer change voids it: re-mark the question
  // stale and drop its confirmation so a fresh comment is required before re-confirming
  // (mirrors the owner gate, where deleting the fresh comment re-blocks confirm). The
  // caller only invokes this for a CO-changed question in review. Persisted so it holds
  // across a refresh.
  const restaleCoQuestion = useCallback(
    (questionKey: string) => {
      const stale = coStaleKeysRef.current.includes(questionKey)
        ? coStaleKeysRef.current
        : [...coStaleKeysRef.current, questionKey];
      coStaleKeysRef.current = stale;
      setCoStaleKeys(stale);
      const nextConfirmed = coConfirmedRef.current.filter((k) => k !== questionKey);
      coConfirmedRef.current = nextConfirmed;
      setCoConfirmed(nextConfirmed);
      queueCoSave();
    },
    [queueCoSave],
  );

  // #498 — confirm/unconfirm a question as the CO. Mirrors the server set, autosaves
  // (serialized, best-effort) and re-solves so the preliminary classification updates.
  const toggleCoConfirm = useCallback(
    (questionKey: string, confirmed: boolean) => {
      const base = coConfirmedRef.current.filter((k) => k !== questionKey);
      const next = confirmed ? [...base, questionKey] : base;
      coConfirmedRef.current = next;
      setCoConfirmed(next);
      void fetchSolverResult();
      queueCoSave();
    },
    [fetchSolverResult, queueCoSave],
  );

  // Seed the CO overrides from the server-persisted draft once, when state first
  // lands with a non-empty draft (the CO returning to a review they'd edited). Never
  // clobber local edits already made this session.
  const coSeeded = useRef(false);
  useEffect(() => {
    // Only a live CO review consumes these fields. GET /state returns
    // co_draft_answers/co_confirmed_keys to every caller, so without this guard an
    // owner (after a reject) or anyone viewing the locked cycle would get the CO's
    // overrides overlaid onto navigation, gating, counts and the finalize gate —
    // even though the backend evaluates the owner's own answers (#498).
    if (
      coSeeded.current ||
      !state ||
      viewAssessmentId ||
      !can("systems:approve") ||
      state.status_label !== "locked" ||
      !isAssignedCo(state)
    )
      return;
    if (
      Object.keys(coOverridesRef.current).length ||
      coConfirmedRef.current.length ||
      coStaleKeysRef.current.length
    ) {
      coSeeded.current = true; // local edits exist — don't overwrite from server
      return;
    }
    const draft = state.co_draft_answers;
    const confirmed = state.co_confirmed_keys;
    const stale = state.co_stale_keys;
    if (
      (draft && Object.keys(draft).length) ||
      (confirmed && confirmed.length) ||
      (stale && stale.length)
    ) {
      coSeeded.current = true;
      if (draft && Object.keys(draft).length) {
        coOverridesRef.current = draft;
        setCoOverrides(draft);
      }
      if (confirmed && confirmed.length) {
        coConfirmedRef.current = confirmed;
        setCoConfirmed(confirmed);
      }
      if (stale && stale.length) {
        coStaleKeysRef.current = stale;
        setCoStaleKeys(stale);
      }
      void fetchSolverResult();
    }
  }, [state, fetchSolverResult]);

  // Initial solver call once the prefill pipeline finishes and answers exist.
  const initialSolverDone = useRef(false);
  useEffect(() => { initialSolverDone.current = false; }, [id]);
  useEffect(() => {
    if (!state || state.prefill_pending || initialSolverDone.current) return;
    // Resolve as soon as any question has an answer — AI-prefilled answers are
    // unconfirmed by default (#439), so gating on owner_confirmed left the panel
    // stuck on "Computing…" until the first manual confirm.
    if (!state.questions.some((q) => q.answer)) return;
    // Set synchronously to block re-entry; clear on failure so the next state
    // tick retries (transient MinIO/prefill race).
    initialSolverDone.current = true;
    fetchSolverResult().then((ok) => {
      if (!ok) initialSolverDone.current = false;
    });
  }, [state, fetchSolverResult]);

  // Base path for nested links — pins historical ("View results") navigation to
  // its cycle; the live cycle uses the plain assessment base.
  const basePath = viewAssessmentId
    ? `/systems/${id}/assessment/view/${viewAssessmentId}`
    : `/systems/${id}/assessment`;

  // Flat map of question_key → raw answer string (or null), with the CO's in-review
  // overrides overlaid so gating/counts reflect the CO's edits (#481). Empty overrides
  // (owner/contributor flow) leave the owner answers unchanged.
  const currentAnswers = useMemo(
    () =>
      withCoOverrides(
        Object.fromEntries(
          (state?.questions ?? []).map((q) => [q.question_key, q.answer ?? null]),
        ),
        coOverrides,
      ),
    [state?.questions, coOverrides],
  );

  // The submit gate is OWNER-confirmed on every non-gated question.
  // Gated questions can never be confirmed so they are excluded from the check.
  const allConfirmed =
    !!state &&
    ORDERED_QUESTION_KEYS.filter((k) => !isGated(k, currentAnswers)).every(
      (k) => state.questions.find((q) => q.question_key === k)?.owner_confirmed,
    );

  // #498 — CO review mode: an approver on the live submitted (locked) cycle. Not the
  // read-only historical "View results" view. Drives the sidebar's CO confirm display
  // and the solver-derived preliminary badge.
  const isCoReview =
    !!state &&
    !viewAssessmentId &&
    can("systems:approve") &&
    state.status_label === "locked" &&
    isAssignedCo(state);

  // The CO issue gate: every applicable (non-gated) question CO-confirmed.
  const coAllConfirmed =
    !!state &&
    ORDERED_QUESTION_KEYS.filter((k) => !isGated(k, currentAnswers)).every((k) =>
      coConfirmed.includes(k),
    );

  // #498 consistency: in CO review the preliminary badge must track the live solver
  // (which reflects the CO's overrides), not the stale stored row tier. Owner/other
  // flows keep state.tier (kept fresh server-side). isCoReview already implies the
  // cycle is locked (not approved), so no extra guard is needed here.
  const displayTier =
    isCoReview && solverResult ? solverTier(solverResult.risk.labelId) : undefined;
  const displayTransparency =
    isCoReview && solverResult ? (solverResult.transparency?.result ?? false) : undefined;

  const onFinalize = async () => {
    if (!id) return;
    try {
      await api.finalizeAssessment(id);
      navigate(`/systems/${id}/assessment/submit`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Finalize failed");
    }
  };

  if (error) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-sm text-[var(--danger-fg)]">
        {error}
      </div>
    );
  }
  if (!state) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-muted-foreground">
        <Loader2 className="size-6 animate-spin" />
        <p className="text-sm">Loading assessment…</p>
      </div>
    );
  }

  return (
    <Ctx.Provider value={{ state, reload, savedAt, markSaved, userMap, ensureUserMap, basePath, solverResult, fetchSolverResult, coOverrides, setCoOverride, coConfirmed, toggleCoConfirm, flushCoSave, coAllConfirmed, coStaleKeys, markCoCommented, restaleCoQuestion }}>
      <div className="flex h-full flex-col">
        {state.prefill_failed && (
          <div className="flex shrink-0 items-center gap-2 border-b border-[#fca5a5]/40 bg-[#fef2f2] px-6 py-2 text-sm text-[#991b1b]">
            <span>AI pre-fill failed. Reload the page or start the assessment again to retry.</span>
          </div>
        )}
        {state.prefill_stub && (
          <div className="flex shrink-0 items-center gap-2 border-b border-[#fcd34d]/50 bg-[#fffbeb] px-6 py-2 text-sm text-[#92400e]">
            <span>
              No live AI model is configured, so this assessment was not analysed.
              Please contact your platform administrator.
            </span>
          </div>
        )}
        <header className="flex h-12 shrink-0 items-center justify-end gap-3 border-b border-border bg-card px-6 text-sm">
          {savedAt && <span className="text-muted-foreground">Changes saved.</span>}
          <button
            onClick={() => navigate(`/systems/${id}`)}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 hover:bg-accent"
          >
            <Save className="size-3.5" /> Save and close
          </button>
        </header>
        <div className="flex min-h-0 flex-1">
          <AssessmentSidebar
            state={state}
            activeQuestionKey={activeQuestionKey}
            onFinalize={onFinalize}
            finalizeEnabled={allConfirmed}
            locked={!state.editable}
            basePath={basePath}
            currentAnswers={currentAnswers}
            classificationPending={state.prefill_pending || !solverResult || !hasClassificationSignal(solverResult)}
            solverTier={solverResult ? labelToTier(solverResult.risk.labelId) : undefined}
            canIssue={can("systems:approve") && state.status_label === "locked" && isAssignedCo(state)}
            onIssue={() => navigate(`/systems/${id}/assessment/issue`)}
            coMode={isCoReview}
            coConfirmedKeys={coConfirmed}
            issueEnabled={coAllConfirmed}
            displayTier={displayTier}
            displayTransparency={displayTransparency}
          />
          {/* When the advisor is expanded it covers the whole middle region
              (everything right of the question-list sidebar), so hide main. */}
          {!advisorExpanded && (
            <main className="min-w-0 flex-1 overflow-y-auto bg-[var(--muted)]/30">
              <Outlet />
            </main>
          )}
          <ComplianceAdvisor
            key={id}
            systemId={id}
            assessmentId={state?.assessment_id ?? undefined}
            section={sectionForQuestion(activeQuestionKey)}
            questionKey={activeQuestionKey}
            activeAnswer={activeQuestionKey ? currentAnswers[activeQuestionKey] : null}
            expanded={advisorExpanded}
            onExpandedChange={setAdvisorExpanded}
            // The Context tab is role-split: the compliance officer (reviewer,
            // systems:approve) sees the CO legal context; owners/engineers see
            // the owner context. Neither sees the other's text.
            isComplianceOfficer={can("systems:approve")}
            prefillPending={state?.prefill_pending ?? false}
          />
        </div>
      </div>
    </Ctx.Provider>
  );
}
