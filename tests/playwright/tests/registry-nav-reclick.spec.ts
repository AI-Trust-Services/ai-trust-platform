import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { ENGINEER } from "../src/personas";

/**
 * #552: on a system detail page, clicking "AI System Registry" in the shell side-nav must land on
 * the systems list — not reload the same detail page.
 *
 * Root cause: re-clicking the already-active Luigi node pushes no history entry; Luigi drops the
 * iframe and posts `refreshRoute`, reloading /registry/. The top-window entry still carried the
 * `mfePath` useTopHistory stamped for the detail page, and the fresh iframe restored it as if it
 * were a back-button return. The shell (luigi-config.js) now clears `mfePath` on `refreshRoute`.
 *
 * Refresh restore relies on the same per-entry `mfePath` (history.state survives a reload), which
 * now carries the detail tab (`?tab=`).
 *
 * Unlike registry-back-button.spec.ts this must run through the real Luigi shell (baseURL root +
 * hash): the refreshRoute path only exists there.
 */
test.use({ storageState: ENGINEER.storageState });

// Luigi derives a nav item's data-testid from `${pathSegment}_${label}` (lower-cased, no spaces).
const REGISTRY_NAV = '[data-testid="ai-system-registry_aisystemregistry"]';
const OVERVIEW_NAV = '[data-testid="overview_overview"]';

async function createSystem(request: APIRequestContext, name: string): Promise<string> {
  const resp = await request.post("/api/registry/v1/intake", {
    data: { name, intended_purpose: "Playwright #552 nav/refresh regression" },
  });
  expect(resp.ok(), `Failed to create system: ${await resp.text()}`).toBe(true);
  return (await resp.json()).system.id as string;
}

function registryFrame(page: Page) {
  return page.frameLocator('iframe[src*="/registry/"]');
}

function registryFrameUrl(page: Page): string {
  return page.frames().find((f) => f.url().includes("/registry/"))?.url() ?? "";
}

/** Open the registry through the shell and click into the given system's detail page. */
async function openDetailViaShell(page: Page, name: string, id: string) {
  await page.goto("/#/home/ai-system-registry");
  const frame = registryFrame(page);
  await expect(frame.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 15_000 });
  await frame.getByText(name).first().click();
  await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 10_000 });
  await expect.poll(() => registryFrameUrl(page)).toContain(`/systems/${id}`);
}

/** The registry iframe shows the systems list and does not bounce back to the detail page. */
async function expectSystemsList(page: Page, name: string, id: string) {
  const frame = registryFrame(page);
  await expect(frame.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 15_000 });
  await expect.poll(() => new URL(registryFrameUrl(page) || "about:blank").hash).toBe("#/systems");
  // A regressed restore would navigate to the detail page shortly after the list rendered.
  // Sample over a stability window and fail on the first bounce, instead of a single check
  // after a fixed sleep that a slow restore could slip past.
  await expectStaysOffDetail(page, id);
  await expect(frame.getByRole("heading", { name })).toHaveCount(0);
}

/** Assert the registry iframe never shows the detail route for `id` during `windowMs`. */
async function expectStaysOffDetail(page: Page, id: string, windowMs = 2_000, stepMs = 100) {
  const deadline = Date.now() + windowMs;
  while (Date.now() < deadline) {
    expect(registryFrameUrl(page), "registry bounced back to the detail page").not.toContain(id);
    await page.waitForTimeout(stepMs);
  }
}

test("re-clicking the registry side-nav node on a detail page lands on the systems list", async ({ page, request }) => {
  const name = `Nav-Reclick-${Date.now()}`;
  const id = await createSystem(request, name);
  try {
    await openDetailViaShell(page, name, id);
    await page.locator(REGISTRY_NAV).click();
    await expectSystemsList(page, name, id);
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});

test("after a browser refresh on a detail page, re-clicking the side-nav node still lands on the list", async ({ page, request }) => {
  const name = `Nav-Reclick-Reload-${Date.now()}`;
  const id = await createSystem(request, name);
  try {
    await openDetailViaShell(page, name, id);

    // A genuine refresh restores the open detail page (per-entry mfePath) — keep that working.
    await page.reload();
    await expect(registryFrame(page).getByRole("heading", { name })).toBeVisible({ timeout: 15_000 });

    await page.locator(REGISTRY_NAV).click();
    await expectSystemsList(page, name, id);
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});

test("a refresh taken on another MFE does not resurrect the last registry detail page", async ({ page, request }) => {
  const name = `Nav-Other-Reload-${Date.now()}`;
  const id = await createSystem(request, name);
  try {
    await openDetailViaShell(page, name, id);

    // Leave for another MFE (Luigi removes the registry iframe without an unmount), refresh there,
    // then come back via the nav: the registry must start on the list, not the old detail page.
    await page.locator(OVERVIEW_NAV).click();
    await expect(page).toHaveURL(/#\/home\/overview/);
    await page.reload();
    await page.locator(REGISTRY_NAV).click();
    await expectSystemsList(page, name, id);
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});

test("a browser refresh on a detail-page tab reopens that tab, not Overview", async ({ page, request }) => {
  const name = `Tab-Reload-${Date.now()}`;
  const id = await createSystem(request, name);
  try {
    await openDetailViaShell(page, name, id);
    const frame = registryFrame(page);

    await frame.getByRole("tab", { name: /assessments/i }).click();
    await expect.poll(() => registryFrameUrl(page)).toContain("tab=assessments");
    // The iframe URL changes before React commits the render; useTopHistory stamps the tab into the
    // top-window mfePath right after. Wait for that — it is what the refresh restores from.
    await expect
      .poll(() => page.evaluate(() => (history.state as { mfePath?: string } | null)?.mfePath ?? ""))
      .toContain("tab=assessments");

    await page.reload();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 15_000 });
    await expect(frame.getByRole("tab", { name: /assessments/i })).toHaveAttribute("aria-selected", "true");
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});
