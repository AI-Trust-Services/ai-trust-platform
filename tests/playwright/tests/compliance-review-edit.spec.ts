import { expect, request, test } from "@playwright/test";
import { COMPLIANCE_OFFICER, ENGINEER } from "../src/personas";
import { readRun } from "../src/run";
import { seedSubmittedAssessment } from "../src/seedAssessment";

/**
 * Issue #514 — the Compliance Officer can enter edit mode for a submitted assessment
 * directly from the Registry → System detail → Assessment tab, without the Overview
 * "Ready for review" / Registry "Continue" detour.
 *
 * A submitted (locked) cycle is seeded once via the registry API as the engineer (owner).
 * Then:
 *   - the CO sees a "Review / Edit" action on the Assessment tab and it opens the editable
 *     assessment view (same route as the Overview review queue — surfaces "Issue a Risk
 *     Classification"), NOT the read-only "View results" view;
 *   - a non-approver (engineer) does NOT see "Review / Edit" — only read-only "View results"
 *     (req #2: no permission change; only users who already have edit access see the action).
 */

const BASE = process.env.APP_URL ?? "http://localhost:8080";

let systemId: string;

test.beforeAll(async () => {
  test.setTimeout(180_000);
  const run = readRun();
  expect(run, "run.json must exist (setup project ran)").not.toBeNull();
  // Seed as the OWNER (engineer). Name carries the run suffix so cleanup deletes it.
  const api = await request.newContext({ baseURL: BASE, storageState: ENGINEER.storageState });
  try {
    systemId = await seedSubmittedAssessment(api, `PW514 ${run!.suffix}`);
  } finally {
    await api.dispose();
  }
});

async function openAssessmentTab(page: import("@playwright/test").Page, id: string) {
  await page.goto(`/registry/#/systems/${id}`);
  await page.getByRole("tab", { name: /assessment/i }).click();
  // "Assessment under review" appears only once the async assessments data has loaded
  // and the seeded cycle's status is reflected in the DOM — a more precise sentinel than
  // the unconditional "EU AI Act Assessments" heading.
  await expect(page.getByText("Assessment under review").first()).toBeVisible();
}

test.describe("Compliance Officer", () => {
  test.use({ storageState: COMPLIANCE_OFFICER.storageState });

  test("CO enters edit mode from the Assessment tab", async ({ page }) => {
    await openAssessmentTab(page, systemId);

    // Prominent, CO-only entry point (card + table row both expose it).
    const reviewEdit = page.getByRole("button", { name: /review \/ edit/i }).first();
    await expect(reviewEdit).toBeVisible();

    await reviewEdit.click();

    // Lands on the editable assessment view (same route as Overview "Ready for review"),
    // NOT the read-only /assessment/view/:assessmentId snapshot.
    await expect(page).toHaveURL(new RegExp(`/systems/${systemId}/assessment$`));
    await expect(page).not.toHaveURL(/\/assessment\/view\//);

    // Editable CO review surfaces the issue action (read-only "View results" never does).
    // Rendered in both the sidebar and the main panel; disabled until the CO confirms every
    // question — its mere presence proves this is the editable CO view, not the read-only one.
    await expect(
      page.getByRole("button", { name: /issue a risk classification/i }).first(),
    ).toBeVisible();
  });
});

test.describe("Non-approver (engineer)", () => {
  test.use({ storageState: ENGINEER.storageState });

  test("engineer does not see Review / Edit on the Assessment tab", async ({ page }) => {
    await openAssessmentTab(page, systemId);

    // Read-only entry still available to everyone…
    await expect(page.getByRole("button", { name: /view results/i }).first()).toBeVisible();
    // …but the CO-only edit entry is absent (req #2).
    await expect(page.getByRole("button", { name: /review \/ edit/i })).toHaveCount(0);
  });
});
