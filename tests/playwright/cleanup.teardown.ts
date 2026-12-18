import { test as teardown, request } from "@playwright/test";
import { existsSync } from "node:fs";
import { ADMIN, COMPLIANCE_OFFICER, ENGINEER } from "./src/personas";
import { readRun } from "./src/run";

/**
 * TEARDOWN project (runs after the chromium project, even on failure). Deletes everything the run
 * created. Mirrors tests/e2e_system/conftest.py::_cleanup:
 *   - systems (by name suffix). Only the system OWNER may delete a system, and only once it has
 *     no assessments. Every system this suite creates is owned by the ENGINEER, so: delete each
 *     system's draft assessments as the engineer, submitted ones as the COMPLIANCE OFFICER, then
 *     the system as the engineer. Approved/inactive assessments are undeletable, so such a system
 *     is an expected leftover (409) until a decommission state exists.
 *   - users are deleted as `admin`.
 *
 * Both cleanup phases always run: errors from the systems phase are collected and the user phase
 * runs regardless, so a transient registry failure does not leave Keycloak accounts behind.
 */
teardown("delete provisioned users and created systems", async ({ baseURL }) => {
  teardown.setTimeout(120_000);
  const base = baseURL!;

  const run = readRun();
  if (!run) return; // setup never ran — nothing to clean up.

  const errors: Error[] = [];

  if (existsSync(ENGINEER.storageState)) {
    const owner = await request.newContext({ baseURL: base, storageState: ENGINEER.storageState });
    const co = existsSync(COMPLIANCE_OFFICER.storageState)
      ? await request.newContext({ baseURL: base, storageState: COMPLIANCE_OFFICER.storageState })
      : null;
    try {
      const resp = await owner.get("/api/registry/v1/systems", { params: { limit: 200 } });
      if (!resp.ok()) {
        throw new Error(`list systems for cleanup: ${resp.status()} ${await resp.text()}`);
      }
      const systems: Array<{ id: string; name?: string }> = await resp.json();
      for (const s of systems) {
        if (!s.name?.includes(run.suffix)) continue;
        const ar = await owner.get("/api/compliance/v1/assessments", { params: { ai_system_id: s.id } });
        const assessments: Array<{ id: string; status: string }> = ar.ok() ? await ar.json() : [];
        // Approved/inactive cycles are undeletable → the system 409s by design.
        const frozen = assessments.some((a) => ["approved", "inactive"].includes(a.status));
        for (const a of assessments) {
          if (["approved", "inactive"].includes(a.status)) continue;
          const submitted = ["submitted", "pending_review", "under_review"].includes(a.status);
          const d = await (submitted && co ? co : owner).delete(`/api/compliance/v1/assessments/${a.id}`);
          if (![200, 404].includes(d.status())) {
            errors.push(new Error(`delete assessment ${a.id}: ${d.status()} ${await d.text()}`));
          }
        }
        const del = await owner.delete(`/api/registry/v1/systems/${s.id}`);
        const ok = [200, 202, 204, 404, ...(frozen ? [409] : [])];
        if (!ok.includes(del.status())) {
          errors.push(new Error(`delete system ${s.id}: ${del.status()} ${await del.text()}`));
        }
      }
    } catch (err) {
      errors.push(err instanceof Error ? err : new Error(String(err)));
    } finally {
      await owner.dispose();
      await co?.dispose();
    }
  }

  // Users we provisioned — always runs even if systems cleanup above threw.
  if (run.users.length > 0 && existsSync(ADMIN.storageState)) {
    const adm = await request.newContext({ baseURL: base, storageState: ADMIN.storageState });
    try {
      for (const u of run.users) {
        const del = await adm.delete(`/api/users/v1/users/${u.id}`);
        if (![200, 202, 204, 404].includes(del.status())) {
          throw new Error(`delete user ${u.id}: ${del.status()} ${await del.text()}`);
        }
      }
    } catch (err) {
      errors.push(err instanceof Error ? err : new Error(String(err)));
    } finally {
      await adm.dispose();
    }
  }

  if (errors.length > 0) {
    throw new Error(errors.map((e) => e.message).join("; "));
  }
});
