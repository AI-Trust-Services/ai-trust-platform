import { test as setup, request } from "@playwright/test";
import { ADMIN, ADMIN_PASS, ADMIN_USER, COMPLIANCE_OFFICER, ENGINEER, PERM_PASS, TEMP_PASS } from "./src/personas";
import { loginAndSaveState } from "./src/login";
import { provisionUser } from "./src/provision";
import { initRun, readRun, writeRun } from "./src/run";

/**
 * SETUP project (a dependency of the chromium project). Runs once before the specs:
 *   1. Log the bootstrap admin in (permanent password) → save admin storageState.
 *   2. Provision the `engineer` + `compliance` personas via the admin session.
 *   3. Log each in (first login swaps the temporary password) → save their storageState.
 *
 * Created users (and the run suffix) are persisted to .auth/run.json for the cleanup teardown.
 *
 * On a CI retry (global `retries: 2` applies to setup too) the existing run.json is preserved so
 * the same suffix and any already-provisioned users carry over — they are not orphaned by a fresh
 * initRun(). provisionUser() is skipped if the user is already recorded in state.users.
 */
setup("provision personas and capture sessions", async ({ browser, baseURL }) => {
  setup.setTimeout(180_000);

  if (!ADMIN_PASS) {
    throw new Error(
      "APP_ADMIN_PASSWORD must be set (source .env locally, or the CI secret). " +
        "The Playwright suite logs the admin in via real OIDC — there is no header bypass.",
    );
  }
  const base = baseURL!;
  // Preserve state across retries: read the existing run file if this is a retry attempt.
  const state = readRun() ?? initRun();
  const engineerUsername = ENGINEER.usernameFor(state.suffix);
  const complianceUsername = COMPLIANCE_OFFICER.usernameFor(state.suffix);

  // 1. Admin logs in with its permanent password.
  await loginAndSaveState(browser, base, ADMIN_USER, ADMIN_PASS, ADMIN.storageState);

  // 2. Provision the personas — skip any already tracked (retry after a failed OIDC step).
  const api = await request.newContext({ baseURL: base, storageState: ADMIN.storageState });
  try {
    for (const [username, role] of [
      [engineerUsername, ENGINEER.role],
      [complianceUsername, COMPLIANCE_OFFICER.role],
    ] as const) {
      if (!state.users.find((u) => u.username === username)) {
        const user = await provisionUser(api, username, role);
        state.users.push(user);
        writeRun(state);
      }
    }
  } finally {
    await api.dispose();
  }

  // 3. Each persona's first login swaps the temporary password for a permanent one.
  await loginAndSaveState(browser, base, engineerUsername, TEMP_PASS, ENGINEER.storageState, PERM_PASS);
  await loginAndSaveState(browser, base, complianceUsername, TEMP_PASS, COMPLIANCE_OFFICER.storageState, PERM_PASS);
});
