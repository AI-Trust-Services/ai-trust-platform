import { expect, test } from "@playwright/test";
import { COMPLIANCE_OFFICER, ENGINEER } from "../src/personas";

/**
 * Smoke: each MVP MFE visible to an ai_engineer mounts and its backend is healthy.
 *
 * MFEs are reached directly behind oauth2-proxy (no Luigi iframe needed). "Mounted" = the view's
 * stable heading is visible; "healthy" = the per-MFE red health banner ("Backend is unavailable…")
 * is absent. Headings/banners per ai-system-registry|compliance|audit|overview frontend App views.
 */
test.use({ storageState: ENGINEER.storageState });

const MFES = [
  { name: "registry", url: "/registry/#/systems", heading: "AI System Registry" },
  { name: "compliance", url: "/compliance/#/assessments", heading: "Assessments" },
  { name: "audit", url: "/audit/", heading: "Audit Trail" },
  // The overview MFE landing zone — personalised page accessible to all roles.
  { name: "overview landing", url: "/overview/#/overview", heading: /^Hi\b/ },
] as const;

for (const mfe of MFES) {
  test(`${mfe.name} MFE renders and backend is healthy`, async ({ page }) => {
    await page.goto(mfe.url);
    await expect(
      page.getByRole("heading", { name: mfe.heading, exact: typeof mfe.heading === "string" }),
    ).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText("Backend is unavailable", { exact: false })).toHaveCount(0);
  });
}

// The overview dashboard (#/dashboard) is gated on assessments:approve — CO only.
// Heading is "Organisation overview" (the old "Compliance Overview" view was removed).
test.describe("CO-only smoke", () => {
  test.use({ storageState: COMPLIANCE_OFFICER.storageState });

  test("overview dashboard MFE renders and backend is healthy", async ({ page }) => {
    await page.goto("/overview/#/dashboard");
    await expect(
      page.getByRole("heading", { name: "Organisation overview", exact: true }),
    ).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText("Backend is unavailable", { exact: false })).toHaveCount(0);
  });
});
