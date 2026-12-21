import { expect, test, type Page } from "@playwright/test";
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
 * Unlike registry-back-button.spec.ts this must run through the real Luigi shell (baseURL root +
 * hash): the refreshRoute path only exists there.
 */
test.use({ storageState: ENGINEER.storageState });

function registryFrame(page: Page) {
  return page.frameLocator('iframe[src*="/registry/"]');
}

function registryFrameUrl(page: Page): string {
  return page.frames().find((f) => f.url().includes("/registry/"))?.url() ?? "";
}

test("re-clicking the registry side-nav node on a detail page lands on the systems list", async ({ page, request }) => {
  const name = `Nav-Reclick-${Date.now()}`;
  const resp = await request.post("/api/registry/v1/intake", {
    data: { name, intended_purpose: "Playwright #552 nav re-click regression" },
  });
  expect(resp.ok(), `Failed to create system: ${await resp.text()}`).toBe(true);
  const id = (await resp.json()).system.id as string;

  try {
    await page.goto("/#/home/ai-system-registry");
    const frame = registryFrame(page);
    await expect(frame.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 15_000 });

    // Open the detail page inside the iframe — useTopHistory stamps its mfePath on the top window.
    await frame.getByText(name).first().click();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 10_000 });
    await expect.poll(() => registryFrameUrl(page)).toContain(`/systems/${id}`);

    // Re-click the already-active side-nav node. Luigi derives data-testid from pathSegment + label.
    await page.locator('[data-testid^="ai-system-registry_"]').first().click();

    // The reloaded iframe must show the list, and must not bounce back to the detail page.
    await expect(frame.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => new URL(registryFrameUrl(page) || "about:blank").hash).toBe("#/systems");
    await page.waitForTimeout(500); // give a (regressed) restore navigation time to fire
    expect(registryFrameUrl(page)).not.toContain(id);
    await expect(frame.getByRole("heading", { name })).toHaveCount(0);
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});

test("after a browser refresh on a detail page, re-clicking the side-nav node still lands on the list", async ({ page, request }) => {
  const name = `Nav-Reclick-Reload-${Date.now()}`;
  const resp = await request.post("/api/registry/v1/intake", {
    data: { name, intended_purpose: "Playwright #552 nav re-click after reload" },
  });
  expect(resp.ok(), `Failed to create system: ${await resp.text()}`).toBe(true);
  const id = (await resp.json()).system.id as string;

  try {
    await page.goto("/#/home/ai-system-registry");
    const frame = registryFrame(page);
    await frame.getByText(name).first().click();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 10_000 });

    // A genuine refresh restores the open detail page (registryRestorePath) — keep that working.
    await page.reload();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 15_000 });

    // The top document's navigation type stays "reload" for its whole lifetime; the restore must be
    // one-shot so this nav click is not mistaken for another refresh.
    await page.locator('[data-testid^="ai-system-registry_"]').first().click();
    await expect(frame.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => new URL(registryFrameUrl(page) || "about:blank").hash).toBe("#/systems");
    await page.waitForTimeout(500);
    expect(registryFrameUrl(page)).not.toContain(id);
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});

test("a browser refresh on a detail-page tab reopens that tab, not Overview", async ({ page, request }) => {
  const name = `Tab-Reload-${Date.now()}`;
  const resp = await request.post("/api/registry/v1/intake", {
    data: { name, intended_purpose: "Playwright #552 tab survives reload" },
  });
  expect(resp.ok(), `Failed to create system: ${await resp.text()}`).toBe(true);
  const id = (await resp.json()).system.id as string;

  try {
    await page.goto("/#/home/ai-system-registry");
    const frame = registryFrame(page);
    await frame.getByText(name).first().click();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 10_000 });

    await frame.getByRole("tab", { name: /assessments/i }).click();
    await expect.poll(() => registryFrameUrl(page)).toContain("tab=assessments");

    await page.reload();
    await expect(frame.getByRole("heading", { name })).toBeVisible({ timeout: 15_000 });
    await expect(frame.getByRole("tab", { name: /assessments/i })).toHaveAttribute("aria-selected", "true");
  } finally {
    await request.delete(`/api/registry/v1/systems/${id}`);
  }
});
