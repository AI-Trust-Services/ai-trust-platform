import type { APIRequestContext } from "@playwright/test";

/**
 * Seed a submitted (locked, `pending_review`) EU AI Act assessment via the registry API,
 * authenticated as the system OWNER (the caller's storageState). Mirrors the real owner flow:
 * intake → open (prefill) → confirm every question → finalize → submit. Used by
 * compliance-review-edit.spec.ts (issue #514) so the CO has a locked cycle to review.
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

  // Confirm every question. Stub mode returns NOT_ENOUGH_INFORMATION / CONFLICT (sentinels)
  // which the backend now rejects on /confirm (422: "A valid answer is required before
  // confirming"). Set a real answer first when that happens. Loop until no progress (handles
  // appliesWhen gating — gated questions return 422 and are excluded from the submit gate).
  const MULTISELECT_KEYS = new Set(["Scope_2", "Prohibited_1", "High_Risk_1", "High_Risk_2"]);
  for (let pass = 0; pass < 10; pass++) {
    const s = await api.get(`${R}/systems/${id}/assessment/state`);
    if (!s.ok()) throw new Error(`state ${s.status()}: ${await s.text()}`);
    const state = await s.json();
    let progressed = false;
    for (const q of (state.questions ?? []) as Array<{ question_key: string; owner_confirmed: boolean }>) {
      if (q.owner_confirmed) continue;
      const qk = q.question_key;

      // Try confirm; if 422, set a real answer first then retry once.
      let cr = await api.post(`${R}/systems/${id}/assessment/questions/${qk}/confirm`);
      if (cr.status() === 422) {
        const answer = MULTISELECT_KEYS.has(qk) ? JSON.stringify(["NOT_APPLICABLE"]) : "NO";
        const ar = await api.post(`${R}/systems/${id}/assessment/questions/${qk}/answer`, {
          data: { answer },
        });
        // 422 from /answer = gated question (locked by dependency); skip entirely.
        if (ar.status() === 422) continue;
        if (!ar.ok()) throw new Error(`answer ${qk}: ${ar.status()} ${await ar.text()}`);
        cr = await api.post(`${R}/systems/${id}/assessment/questions/${qk}/confirm`);
      }
      if (cr.status() === 409) continue; // already confirmed
      if (!cr.ok()) throw new Error(`confirm ${qk}: ${cr.status()} ${await cr.text()}`);
      progressed = true;
    }
    if (!progressed) break;
  }

  const finalize = await api.post(`${R}/systems/${id}/assessment/finalize`);
  if (!finalize.ok()) throw new Error(`finalize ${finalize.status()} ${await finalize.text()}`);

  const submit = await api.post(`${R}/systems/${id}/assessment/submit`, {
    data: { note: "Playwright #514 seed" },
  });
  if (!submit.ok()) throw new Error(`submit ${submit.status()} ${await submit.text()}`);

  return id;
}
