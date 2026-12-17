import questionnaireJson from "@questionnaire";

export type QuestionType = "PREDEFINED" | "MULTISELECT" | "DESCRIPTIVE";

export interface MultiselectOption {
  value: string;
  code: string;
  label: string;
  /** Per-option descriptive text from the questionnaire (v2). Shown above the
   *  per-selection context group in the Context tab. */
  optionSemantics?: string;
  /** Grouping label for the option (e.g. "Annex I Section A"). */
  group?: string;
  /** Owner-facing context for this specific selection. A MULTISELECT lead
   *  question (e.g. Prohibited_1) consolidates what were individual questions in
   *  the previous questionnaire; each option carries the context of the question
   *  it replaced, shown — grouped per selected option — in the Context tab when
   *  that option is selected. Absent for options with no mapped context. */
  ownerContext?: string;
  /** Compliance-officer-facing legal context for this specific selection.
   *  Same grouping/selection logic as `ownerContext`. */
  coContext?: string;
  /** Illustrative examples for this specific selection (same text for both
   *  roles), shown inside the option's context group. */
  examples?: string;
  /** Additional secondary-source examples for this selection, rendered under an
   *  "Extended examples" sub-heading inside the option's context group. */
  extendedExamples?: string;
}

/** A single leaf condition inside an appliesWhen node. */
export interface AppliesWhenCondition {
  questionId: string;
  operator: "CONTAINS" | "IN" | "EQUALS";
  value?: string;
  values?: string[];
}

/** An appliesWhen node: either 'all' (AND) or 'any' (OR) over sub-conditions.
 *  Sub-conditions may themselves be nested nodes or leaf conditions. */
export interface AppliesWhenNode {
  all?: (AppliesWhenNode | AppliesWhenCondition)[];
  any?: (AppliesWhenNode | AppliesWhenCondition)[];
}

export interface AiQuestionDef {
  id: string;
  question: string;
  category: string;
  type: QuestionType;
  allowedAnswers: string[] | MultiselectOption[];
  appliesWhen?: AppliesWhenNode;
  /** Owner-facing EU AI Act context shown display-only in the assessment
   *  companion's Context tab (issue #410). Absent for questions with no
   *  mapped context text. */
  ownerContext?: string;
  /** Compliance-officer-facing legal context shown display-only in the
   *  companion's Context tab for the CO (issue #409). Longer, structured legal
   *  text (Summary / provisions / recitals) with inline external source links.
   *  Absent for questions with no mapped CO context. */
  coContext?: string;
  /** Illustrative examples for this question, shown to both the owner and the
   *  CO as a collapsible "Examples" section in the Context tab (below the
   *  context sections, above the CO's Sources list). Same text for both roles.
   *  A bullet list transcribed from the questionnaire's "Example(s)" column;
   *  absent for questions with no examples. */
  examples?: string;
  /** Additional examples from secondary sources (academic commentary, case
   *  law, boundary cases), transcribed from the questionnaire's "Extended
   *  Examples" column. Rendered below `examples` in the same "Examples" section
   *  under an "Extended examples" sub-heading. Same text for both roles; absent
   *  for questions with no extended examples. */
  extendedExamples?: string;
}

const rawQuestions = (questionnaireJson as { questions: AiQuestionDef[] }).questions;

export const AI_QUESTIONS: AiQuestionDef[] = rawQuestions;

export const AI_SECTIONS: { key: string; label: string; questionIds: string[] }[] =
  AI_QUESTIONS.reduce(
    (acc, q) => {
      const sec = acc.find((s) => s.key === q.category);
      if (sec) sec.questionIds.push(q.id);
      else acc.push({ key: q.category, label: q.category, questionIds: [q.id] });
      return acc;
    },
    [] as { key: string; label: string; questionIds: string[] }[],
  );

export const ORDERED_QUESTION_IDS: string[] = AI_QUESTIONS.map((q) => q.id);

export const QUESTION_DEF_BY_ID: Record<string, AiQuestionDef> = Object.fromEntries(
  AI_QUESTIONS.map((q) => [q.id, q]),
);

export function isPredefined(def: AiQuestionDef): def is AiQuestionDef & { allowedAnswers: string[] } {
  return def.type === "PREDEFINED";
}

export function isMultiselect(
  def: AiQuestionDef,
): def is AiQuestionDef & { allowedAnswers: MultiselectOption[] } {
  return def.type === "MULTISELECT";
}

/** The "None of the above" option value on MULTISELECT questions. */
export const NONE_OF_THE_ABOVE = "NOT_APPLICABLE";

/**
 * Toggle one option in a MULTISELECT value list. "None of the above" is mutually
 * exclusive: selecting it clears every other option, and selecting any other option
 * clears it. The server rejects mixed arrays, so every toggle path must use this.
 */
export function toggleMultiValue(current: string[], val: string): string[] {
  if (val === NONE_OF_THE_ABOVE) {
    return current.includes(val) ? [] : [NONE_OF_THE_ABOVE];
  }
  const without = current.filter((v) => v !== NONE_OF_THE_ABOVE);
  return without.includes(val)
    ? without.filter((v) => v !== val)
    : [...without, val];
}

// Serialise a value list back into the raw stored form the answers map uses
// (MULTISELECT → JSON string array; otherwise the single value or null). Mirrors
// how question_states.answer is stored, so gating/solver read it consistently.
export function serializeAnswer(questionId: string, values: string[]): string | null {
  const def = QUESTION_DEF_BY_ID[questionId];
  if (def && isMultiselect(def)) return JSON.stringify(values);
  return values[0] ?? null;
}

// Overlay CO per-question overrides (#481) onto a raw answers map, so gating and
// counts reflect the CO's in-review edits. Empty overrides → the base map unchanged
// (so the owner flow is unaffected).
export function withCoOverrides(
  base: Record<string, string | null>,
  overrides: Record<string, string[]>,
): Record<string, string | null> {
  if (!overrides || Object.keys(overrides).length === 0) return base;
  const out = { ...base };
  for (const [qid, vals] of Object.entries(overrides)) {
    out[qid] = serializeAnswer(qid, vals);
  }
  return out;
}

// ---------------------------------------------------------------------------
// Gating evaluation
// ---------------------------------------------------------------------------

function isConditionNode(c: AppliesWhenNode | AppliesWhenCondition): c is AppliesWhenNode {
  return "all" in c || "any" in c;
}

function evaluateLeaf(cond: AppliesWhenCondition, answers: Record<string, string | null>): boolean {
  const raw = answers[cond.questionId] ?? null;
  switch (cond.operator) {
    case "CONTAINS": {
      let selected: string[] = [];
      try {
        selected = JSON.parse(raw || "[]") as string[];
      } catch {
        selected = [];
      }
      return selected.includes(cond.value ?? "");
    }
    case "IN":
      return (cond.values ?? []).includes(raw ?? "");
    case "EQUALS":
      return (raw ?? "") === (cond.value ?? "");
    default:
      return false;
  }
}

function evaluateNode(node: AppliesWhenNode, answers: Record<string, string | null>): boolean {
  if (node.all) {
    return node.all.every((c) =>
      isConditionNode(c) ? evaluateNode(c, answers) : evaluateLeaf(c, answers),
    );
  }
  if (node.any) {
    return node.any.some((c) =>
      isConditionNode(c) ? evaluateNode(c, answers) : evaluateLeaf(c, answers),
    );
  }
  return false;
}

/**
 * Returns true when a question is currently locked by its appliesWhen gate.
 *
 * Recursive: if a dependency question is itself gated-out, its answer is
 * treated as null regardless of what is stored — so the full chain propagates
 * (e.g. High_Risk_32 → High_Risk_31 → High_Risk_3..30 → High_Risk_2).
 *
 * answers: Record<questionId, raw answer string or null>
 * For MULTISELECT questions the value is a JSON-serialised string array.
 */
export function isGated(
  questionId: string,
  answers: Record<string, string | null>,
  _seen: Set<string> = new Set(),
): boolean {
  if (_seen.has(questionId)) return true; // cycle — treat as gated (fail-safe)
  const def = QUESTION_DEF_BY_ID[questionId];
  if (!def?.appliesWhen) return false;

  const seen = new Set(_seen).add(questionId);

  // Collect all dependency question IDs referenced in this node.
  function collectDepIds(node: AppliesWhenNode): string[] {
    const ids: string[] = [];
    for (const c of [...(node.all ?? []), ...(node.any ?? [])]) {
      if (isConditionNode(c)) ids.push(...collectDepIds(c));
      else ids.push(c.questionId);
    }
    return ids;
  }

  // For each dependency, if it is itself gated-out substitute null so the
  // condition correctly fails downstream.
  const maskedAnswers: Record<string, string | null> = { ...answers };
  for (const depId of collectDepIds(def.appliesWhen)) {
    if (isGated(depId, answers, seen)) {
      maskedAnswers[depId] = null;
    }
  }

  return !evaluateNode(def.appliesWhen, maskedAnswers);
}

// Owner submit gate (#530): an assessment is "complete" (ready to submit) when
// every non-gated question is OWNER-confirmed — gated questions can never be
// confirmed and are excluded. Single source shared by the assessment app's
// finalize button (AssessmentApp) and the system-detail status card
// (SystemDetailPage) so the two surfaces never disagree on readiness.
export function isAssessmentComplete(
  questions: { question_key: string; answer: string | null; owner_confirmed: boolean }[],
): boolean {
  const answers: Record<string, string | null> = Object.fromEntries(
    questions.map((q) => [q.question_key, q.answer ?? null]),
  );
  return ORDERED_QUESTION_IDS.filter((k) => !isGated(k, answers)).every(
    (k) => questions.find((q) => q.question_key === k)?.owner_confirmed ?? false,
  );
}
