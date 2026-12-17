import { useEffect, useMemo, useRef } from "react";
import { Link, useParams } from "react-router";
import { AlertTriangle, CheckCircle2, Circle, Loader2, Lock } from "lucide-react";
import type { AssessmentState, QuestionState, TierKey } from "../../types";
import { AI_SECTIONS, ORDERED_QUESTION_IDS, QUESTION_DEF_BY_ID, isGated } from "../../config/aiQuestionnaire";
import { TierBadge } from "../../components/Badges";
import { orgRoleLabel } from "../../constants/orgRoles";
import { cn } from "@/lib/utils";

/** Ordered sections → question keys, derived from ai-questionnaire.json
 * (each JSON category is one section). */
export const ASSESSMENT_SECTIONS: { key: string; label: string; questionKeys: string[] }[] =
  AI_SECTIONS.map((s) => ({ key: s.key, label: s.label, questionKeys: s.questionIds }));

export const ORDERED_QUESTION_KEYS = ORDERED_QUESTION_IDS;

/** Progress-segment color: confirmed ⇒ green; otherwise by AI confidence
 * band (green/amber/red), matching the start-page confidence bar. Unknown ⇒ amber.
 * In CO review mode `complete` is the CO's confirmation (not owner_confirmed). */
function segmentColor(s: QuestionState | undefined, complete: boolean): string {
  if (complete) return "bg-[#1a9d5c]";
  if (!s?.answer) return "bg-[var(--border)]";
  if (s.confidence === "high") return "bg-[#1a9d5c]";
  if (s.confidence === "medium") return "bg-[#e0a008]";
  if (s.confidence === "low") return "bg-[#d14343]";
  return "bg-[#e0a008]";
}

/** Left progress sidebar: system name + preliminary classification, per-section
 * completion fractions, per-question status, attention count, Finalize button. */
export function AssessmentSidebar({
  state,
  activeQuestionKey,
  onFinalize,
  finalizeEnabled,
  locked = false,
  basePath,
  currentAnswers,
  classificationPending,
  solverTier,
  canIssue = false,
  onIssue,
  coMode = false,
  coConfirmedKeys,
  issueEnabled = false,
  displayTier,
  displayTransparency,
}: {
  state: AssessmentState;
  activeQuestionKey?: string;
  onFinalize: () => void;
  finalizeEnabled: boolean;
  locked?: boolean;
  basePath: string;
  currentAnswers: Record<string, string | null>;
  classificationPending: boolean;
  /** Live tier from the solver — overrides state.tier in the pill when present. */
  solverTier?: TierKey;
  // #498/#481 — when the viewer is the CO on a submitted (locked, not yet approved)
  // cycle, the sidebar offers the "Issue a Risk Classification" entry instead of the
  // owner-facing "awaiting review" status line.
  canIssue?: boolean;
  onIssue?: () => void;
  // #498 — CO review mode: per-question Complete/Incomplete tracks the CO's own
  // confirmations (coConfirmedKeys), not the owner's; the issue button is gated on
  // every applicable question being CO-confirmed (issueEnabled). displayTier /
  // displayTransparency override the preliminary badge with the live solver result.
  coMode?: boolean;
  coConfirmedKeys?: string[];
  issueEnabled?: boolean;
  displayTier?: AssessmentState["tier"];
  displayTransparency?: boolean;
}) {
  const { id } = useParams();
  const stateByKey = useMemo(
    () => Object.fromEntries(state.questions.map((q) => [q.question_key, q])),
    [state.questions],
  );

  // #498 — a question counts as "complete" by the CO's own confirmation in CO review
  // mode, else by the owner's confirmation (the owner/contributor submit flow).
  const coSet = useMemo(() => new Set(coConfirmedKeys ?? []), [coConfirmedKeys]);
  const isComplete = (key: string): boolean =>
    coMode ? coSet.has(key) : !!stateByKey[key]?.owner_confirmed;

  // Attention count shown in the header. Derived on the frontend (not from
  // state.attention_count) so it is scoped to the current questionnaire and its
  // gating: count only questions that exist in the v2 config, are not gated out,
  // and still need attention — matching exactly the ⚠️ markers rendered per
  // question below. The backend value can lag (e.g. an in-progress assessment
  // opened against the old 96-question set).
  const attentionCount = useMemo(
    () =>
      ORDERED_QUESTION_KEYS.filter((k) => !isGated(k, currentAnswers)).filter((k) => {
        const q = stateByKey[k];
        return q?.needs_attention && !q?.owner_confirmed && !q?.llm_pending;
      }).length,
    [stateByKey, currentAnswers],
  );

  // With ~70 questions the active one is often outside the visible scroll area.
  // Scroll the sidebar (its nearest scroll container) to it whenever the active
  // question changes — including the initial deep link — so the list follows the
  // question being viewed. `block/inline: "nearest"` only scrolls when needed and
  // never scrolls the surrounding page/iframe.
  const activeRef = useRef<HTMLAnchorElement | null>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [activeQuestionKey]);

  return (
    <aside className="flex h-full w-[300px] shrink-0 flex-col overflow-y-auto border-r border-border bg-card">
      <div className="border-b border-border px-5 py-4">
        <h2 className="text-base font-semibold">EU AI Act Assessment</h2>
      </div>
      <div className="border-b border-border px-5 py-4">
        <Link to={`/systems/${id}`} className="text-sm font-semibold text-[#1147E9] hover:underline">
          {state.system_name}
        </Link>
        <p className="mt-2 text-xs text-muted-foreground">
          {state.workflow_status === "approved" ? "Risk classification:" : "Preliminary risk classification:"}
        </p>
        <div className="mt-1">
          {/* An approved cycle renders the CO-issued state.tier directly, past
              the live-solver pending gate — a MINIMAL approval (solver fallback:
              confidenceBand=null, no signal) must not read as still "pending"
              (#474). Matches AssessmentStartPage's issued-first branch.
              #498 — displayTier/displayTransparency (CO review, pipeline already
              done) win when set; otherwise the owner-flow pending gate applies. */}
          <TierBadge
            tier={
              displayTier ??
              (state.workflow_status === "approved"
                ? state.tier
                : classificationPending
                  ? "pending"
                  : (solverTier ?? state.tier))
            }
            transparency={
              displayTransparency ??
              (state.workflow_status === "approved"
                ? state.transparency
                : classificationPending
                  ? false
                  : state.transparency)
            }
          />
        </div>
        {state.org_role && (
          <p className="mt-2 text-xs text-muted-foreground">
            Role: <span className="text-foreground">{orgRoleLabel(state.org_role)}</span>
          </p>
        )}
        {/* Per-question progress: colored by confidence on load (green/amber/red,
            matching the start-page confidence bar), then green once owner-confirmed.
            Gated (locked) questions are excluded — they can never be confirmed. */}
        <div className="mt-3 flex gap-0.5">
          {ORDERED_QUESTION_KEYS.filter((k) => !isGated(k, currentAnswers)).map((k) => (
            <div
              key={k}
              className={cn("h-1.5 flex-1 rounded-full", segmentColor(stateByKey[k], isComplete(k)))}
            />
          ))}
        </div>
        {attentionCount > 0 && (
          <p className="mt-3 text-xs font-medium text-[#8b3a00]">
            {attentionCount} question{attentionCount === 1 ? "" : "s"} require your attention
          </p>
        )}
      </div>

      <nav className="flex-1 px-2 py-3">
        {/* Overview → back to the assessment start page (#346). */}
        <div className="mb-4">
          <div className="px-3 py-1">
            <span className="text-sm font-semibold">Overview</span>
          </div>
          <Link
            to={basePath}
            className={cn(
              "flex items-start gap-2 rounded-md px-3 py-1.5 text-sm hover:bg-accent",
              !activeQuestionKey && "bg-accent",
            )}
          >
            <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span className="flex flex-col">
              <span>Assessment</span>
              <span className="text-xs text-muted-foreground">Review the summary</span>
            </span>
          </Link>
        </div>
        {ASSESSMENT_SECTIONS.map((section) => {
          // Exclude gated questions from section counts — they can never be confirmed.
          const applicable = section.questionKeys.filter((k) => !isGated(k, currentAnswers));
          const total = applicable.length;
          const complete = applicable.filter((k) => isComplete(k)).length;
          return (
            <div key={section.key} className="mb-4">
              <div className="flex items-center justify-between px-3 py-1">
                <span className="text-sm font-semibold">{section.label}</span>
                <span className="text-xs text-muted-foreground">
                  {complete}/{total}
                </span>
              </div>
              <ul>
                {section.questionKeys.map((key) => {
                  const gated = isGated(key, currentAnswers);
                  const q = stateByKey[key];
                  // "done" = the completion that this viewer drives: the CO's own
                  // confirmation in CO review mode, else the owner's confirmation.
                  const done = isComplete(key);
                  // Contributor intermediate only applies to the owner/contributor
                  // flow — the CO review has a plain Complete/Incomplete.
                  const contributorOnly = !coMode && q?.confirmed && !q?.owner_confirmed;
                  const needsAttention = !coMode && q?.needs_attention && !q?.owner_confirmed;
                  const llmPending = q?.llm_pending;
                  // Every incomplete question is flagged. The backend decides what
                  // counts (low confidence, no confidence band, or no answer) and
                  // already suppresses the flag while the AI batch is still running
                  // — don't second-guess it here by requiring an answer to exist,
                  // or the questions the AI never answered stay silently grey while
                  // the header above still counts them (issue #383).
                  const showAttention = needsAttention && !llmPending;
                  const statusText = gated
                    ? "Dependent question"
                    : done
                      ? "Complete"
                      : contributorOnly
                        ? "Confirmed by contributor"
                        : llmPending
                          ? "Waiting for AI…"
                          : "Incomplete";

                  if (gated) {
                    // Locked dependent question — navigable so QuestionView can
                    // show the placeholder, but styled as non-interactive (muted,
                    // padlock icon, no hover background change).
                    return (
                      <li key={key}>
                        <Link
                          ref={activeQuestionKey === key ? activeRef : undefined}
                          to={`${basePath}/q/${key}`}
                          className={cn(
                            "flex items-start gap-2 rounded-md px-3 py-1.5 text-sm",
                            activeQuestionKey === key && "bg-accent",
                          )}
                        >
                          <Lock className="mt-0.5 size-4 shrink-0 text-muted-foreground/40" />
                          <span className="flex min-w-0 flex-1 flex-col">
                            <span className="line-clamp-2 leading-snug text-muted-foreground/60">
                              {QUESTION_LABELS[key] ?? key}
                            </span>
                            <span className="text-xs text-muted-foreground/50">{statusText}</span>
                          </span>
                        </Link>
                      </li>
                    );
                  }

                  return (
                    <li key={key}>
                      <Link
                        ref={activeQuestionKey === key ? activeRef : undefined}
                        to={`${basePath}/q/${key}`}
                        className={cn(
                          "flex items-start gap-2 rounded-md px-3 py-1.5 text-sm hover:bg-accent",
                          activeQuestionKey === key && "bg-accent",
                        )}
                      >
                        {done ? (
                          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-[#1a5c35]" />
                        ) : llmPending ? (
                          <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-muted-foreground" />
                        ) : (
                          <Circle
                            className={cn(
                              "mt-0.5 size-4 shrink-0",
                              contributorOnly ? "text-[#b57e00]" : "text-muted-foreground",
                            )}
                          />
                        )}
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="flex items-center gap-1.5 leading-snug">
                            <span className="line-clamp-2">{QUESTION_LABELS[key] ?? key}</span>
                            {showAttention && (
                              <AlertTriangle className="size-3 shrink-0 text-[#c45000]" />
                            )}
                          </span>
                          <span
                            className={cn(
                              "text-xs",
                              done
                                ? "text-[#1a5c35]"
                                : contributorOnly
                                  ? "text-[#b57e00]"
                                  : "text-muted-foreground",
                            )}
                          >
                            {statusText}
                          </span>
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </nav>

      <div className="border-t border-border p-4">
        {locked ? (
          state.status_label === "approved" ? (
            <p className="rounded-md bg-[var(--muted)]/60 px-3 py-2 text-center text-xs font-medium text-muted-foreground">
              Approved — risk classification issued
            </p>
          ) : canIssue ? (
            <>
              <button
                onClick={onIssue}
                disabled={!issueEnabled}
                className={cn(
                  "w-full rounded-md px-4 py-2 text-sm font-semibold text-white",
                  issueEnabled
                    ? "bg-[#1147E9] hover:bg-[#0d39c4]"
                    : "cursor-not-allowed bg-[#9db4f5]",
                )}
              >
                Issue a Risk Classification
              </button>
              {!issueEnabled && (
                <p className="mt-2 text-center text-xs text-muted-foreground">
                  Confirm every question to issue.
                </p>
              )}
            </>
          ) : (
            <p className="rounded-md bg-[var(--muted)]/60 px-3 py-2 text-center text-xs font-medium text-muted-foreground">
              Submitted — awaiting Compliance Officer review
            </p>
          )
        ) : (
          <button
            onClick={onFinalize}
            disabled={!finalizeEnabled}
            className={cn(
              "w-full rounded-md px-4 py-2 text-sm font-semibold text-white",
              finalizeEnabled ? "bg-[#1147E9] hover:bg-[#0d39c4]" : "cursor-not-allowed bg-[#9db4f5]",
            )}
          >
            Finalize Assessment
          </button>
        )}
      </div>
    </aside>
  );
}

// Flat label lookup built from the frontend questionnaire config.
export const QUESTION_LABELS: Record<string, string> = Object.fromEntries(
  Object.values(QUESTION_DEF_BY_ID).map((q) => [q.id, q.question]),
);
