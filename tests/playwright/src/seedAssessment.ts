import type { APIRequestContext } from "@playwright/test";

/**
 * Seed a submitted (locked, `pending_review`) EU AI Act assessment via the registry API,
 * authenticated as the system OWNER (the caller's storageState). Mirrors the real owner flow:
 * intake → open (prefill) → confirm every question → finalize → submit. Used by
 * compliance-review-edit.spec.ts (issue #514) so the CO has a locked cycle to review.
 *
 * Offline-stub Thalamus (the CI/kind default) answers every question `NOT_ENOUGH_INFORMATION`,
 * a non-blank value that confirms without a change-comment — so the confirm loop needs no answer
 * edits. The system name carries `nameSuffix` so the cleanup teardown finds and deletes it.
 *
 * Returns the created system id (SYS-…).
 */
export async function seedSubmittedAssessment(
  api: APIRequestContext,
  name: string,
): Promise<string> {
  const R = "/api/registry/v1";

  const intake = await api.post(`${R}/intake`, {
    data: { name, intended_purpose: "Playwright #514 seed — CO review-edit entry point." },
  });
  if (!intake.ok()) throw new Error(`intake ${intake.status()} ${await intake.text()}`);
  const id: string = (await intake.json()).system.id;

  const open = await api.post(`${R}/systems/${id}/assessment/open`);
  if (!open.ok()) throw new Error(`open ${open.status()} ${await open.text()}`);

  // Poll until the background prefill pipeline finishes seeding question_states.
  let questions: Array<{ question_key: string }> = [];
  for (let i = 0; i < 40; i++) {
    const s = await api.get(`${R}/systems/${id}/assessment/state`);
    if (!s.ok()) throw new Error(`state poll ${s.status()}: ${await s.text()}`);
    const state = await s.json();
    if (state.prefill_failed) throw new Error("assessment prefill failed");
    questions = state.questions ?? [];
    if (!state.prefill_pending) break;
    if (i === 39) throw new Error("assessment prefill did not complete within the polling budget");
    await new Promise((r) => setTimeout(r, 1500));
  }
  if (questions.length === 0) throw new Error("prefill produced no questions");

  // Confirm every question (gated ones are harmless extras; the submit gate ignores them).
  // 422 = validation error (e.g. gated question), 409 = already confirmed — both safe to skip.
  for (const q of questions) {
    const r = await api.post(`${R}/systems/${id}/assessment/questions/${q.question_key}/confirm`);
    if (!r.ok() && ![409, 422].includes(r.status())) {
      throw new Error(`confirm ${q.question_key}: ${r.status()} ${await r.text()}`);
    }
  }

  const finalize = await api.post(`${R}/systems/${id}/assessment/finalize`);
  if (!finalize.ok()) throw new Error(`finalize ${finalize.status()} ${await finalize.text()}`);

  const submit = await api.post(`${R}/systems/${id}/assessment/submit`, {
    data: { note: "Playwright #514 seed" },
  });
  if (!submit.ok()) throw new Error(`submit ${submit.status()} ${await submit.text()}`);

  return id;
}
