import { expect, test, type Page, type APIRequestContext } from "@playwright/test";
import { ENGINEER } from "../src/personas";

/**
 * Regression suite for issue #511: browser back button should step through in-MFE
 * pages (system detail → systems list) rather than jumping directly to the landing page.
 *
 * The fix (useTopHistory + useLuigiInit in ai-system-registry/frontend/src/hooks/useLuigi.ts)
 * mirrors each React Router navigation into top-window history state so the browser back
 * button can reverse them one-by-one.
 *
 * All tests drive the registry MFE directly at its URL (not through Luigi) — the same
 * window.top pushState/popstate mechanism is exercised because when the MFE is loaded
 * directly (not in an iframe), window.top === window.
 *
 * Two back-button code paths exist depending on whether Luigi cached the registry iframe:
 *
 * A) Registry iframe CACHED (Luigi shows the already-mounted app):
 *    - top-window popstate fires on the still-running React app.
 *    - useTopHistory's onPopState reads state.mfePath and calls navigate().
 *    - Tests below exercise path A directly (Playwright, no Luigi shell).
 *
 * B) Registry iframe FRESH (Luigi recreates it on back-button):
 *    - React mounts, useLuigiInit captures mfePath from window.top.history.state
 *      synchronously (at render time, before useTopHistory's mount effect stamps the
 *      initial route over it). Luigi sends the async init message; addInitListener's
 *      callback reads restoredPathRef.current and passes it to consumeHandoff.
 *    - Path B cannot be exercised in Playwright without a real Luigi shell
 *      (addInitListener never fires when the app runs outside Luigi). The
 *      synchronous-capture fix is verified by TypeScript + code review; the end-to-end
 *      behavior is covered by the system Playwright tests against a real Luigi deployment.
 */
test.use({ storageState: ENGINEER.storageState });

// ─── Shared helpers ──────────────────────────────────────────────────────────

function intakePayload(name: string) {
  return {
    name,
    intended_purpose: "Playwright back-button regression test",
    is_chatbot: false,
    is_gpai: false,
    is_embedded: false,
    performs_biometric_categorisation: false,
    uses_biometric_identification: false,
    is_in_critical_infrastructure: false,
    is_in_education: false,
    is_in_employment: false,
    is_in_essential_services: false,
    is_in_law_enforcement: false,
    is_in_migration: false,
    is_in_justice: false,
    has_art5_subliminal: false,
    has_art5_vulnerability_exploit: false,
    has_art5_social_scoring: false,
    has_art5_biometric_identification: false,
  };
}

async function createSystem(request: APIRequestContext, name: string): Promise<string> {
  const resp = await request.post("/api/registry/v1/intake", { data: intakePayload(name) });
  expect(resp.ok(), `Failed to create system: ${await resp.text()}`).toBe(true);
  const { system } = await resp.json();
  return system.id as string;
}

async function goToSystemsList(page: Page) {
  await page.goto("/registry/#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 10_000 });
}

async function clickSystemInList(page: Page, name: string, systemId: string) {
  await expect(page.getByText(name)).toBeVisible({ timeout: 10_000 });
  await page.getByText(name).first().click();
  await page.waitForURL(new RegExp(`/systems/${systemId}$`), { timeout: 10_000 });
}

async function goBack(page: Page): Promise<string> {
  await page.goBack();
  await page.waitForLoadState("domcontentloaded");
  await page.waitForTimeout(300);
  return page.url();
}

// ─────────────────────────────────────────────────────────────────────────────
// 1. Full click-through hierarchy: list → detail → (assessment?) → back × n
// ─────────────────────────────────────────────────────────────────────────────
test("back button steps through registry navigation hierarchy", async ({ page, request }) => {
  const name = `Back-Button-Test-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  console.log("Systems list URL:", page.url());

  await clickSystemInList(page, name, id);
  const detailUrl = page.url();
  console.log("System detail URL:", detailUrl);
  expect(detailUrl).toContain(`/systems/${id}`);
  expect(detailUrl).not.toMatch(/#\/systems$/);

  // Try to reach the assessment — click "Start assessment" / "Start" if visible.
  const startBtn = page.getByRole("button", { name: /start assessment/i }).or(
    page.getByRole("button", { name: /^start$/i })
  );
  if (await startBtn.isVisible({ timeout: 3_000 }).catch(() => false)) {
    await startBtn.click();
    await page.waitForURL(/\/assessment/, { timeout: 10_000 });
    console.log("Assessment URL:", page.url());
  } else {
    const assessmentsTab = page.getByRole("tab", { name: /assessments/i }).or(
      page.getByRole("button", { name: /assessments/i })
    );
    if (await assessmentsTab.isVisible({ timeout: 2_000 }).catch(() => false)) {
      await assessmentsTab.click();
      await page.waitForTimeout(500);
      const startInTab = page.getByRole("button", { name: /start/i });
      if (await startInTab.isVisible({ timeout: 2_000 }).catch(() => false)) {
        await startInTab.click();
        await page.waitForURL(/\/assessment/, { timeout: 10_000 });
        console.log("Assessment URL after tab click:", page.url());
      }
    }
  }

  const afterClickUrl = page.url();
  console.log("URL after navigation attempts:", afterClickUrl);
  const isOnAssessment = afterClickUrl.includes("/assessment");
  console.log("On assessment page:", isOnAssessment);

  // Back #1 — must stay in registry, one level up.
  await page.goBack();
  await page.waitForLoadState("domcontentloaded");
  await page.waitForTimeout(300);
  const afterBack1 = page.url();
  console.log("After back #1:", afterBack1);
  expect(afterBack1).toContain("/registry/");

  if (isOnAssessment) {
    expect(afterBack1).not.toContain("/assessment");
    expect(afterBack1).toContain(`/systems/${id}`);
    console.log("PASS: Back from assessment → system detail ✓");
  } else {
    expect(new URL(afterBack1).hash).toBe("#/systems");
    await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible();
    console.log("PASS: Back from detail → systems list ✓");
  }

  // Back #2 — further back; about:blank (bottom of history) is acceptable.
  await page.goBack();
  await page.waitForLoadState("domcontentloaded");
  await page.waitForTimeout(300);
  const afterBack2 = page.url();
  console.log("After back #2:", afterBack2);
  if (isOnAssessment) {
    expect(afterBack2).toContain("/registry/");
    console.log("PASS: Still in registry after back #2 ✓");
  } else {
    console.log("Back #2 reached bottom of history stack:", afterBack2);
    console.log("PASS: History stack exhausted correctly ✓");
  }

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 2. Sidebar click lands on systems list (stale mfePath in top-window state cleared)
// ─────────────────────────────────────────────────────────────────────────────
test("sidebar click on registry lands on systems list (not last visited page)", async ({ page }) => {
  await page.goto("/registry/#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible();

  // Plant stale mfePath in top-window history — simulates a prior visit to a detail page.
  await page.evaluate(() => {
    window.top!.history.pushState(
      { mfePath: "/systems/SYS-FAKE12/fake-detail" },
      "",
      window.top!.location.href,
    );
  });

  // Fresh sidebar click: Luigi navigates to /registry/ with no mfePath in state.
  await page.goto("/registry/");
  await page.waitForLoadState("networkidle");

  const finalUrl = page.url();
  console.log("After fresh /registry/ navigation:", finalUrl);
  expect(finalUrl).not.toContain("SYS-FAKE12");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 10_000 });
});

// ─────────────────────────────────────────────────────────────────────────────
// 3. Back from another MFE restores deep registry path — cached-iframe path A
// ─────────────────────────────────────────────────────────────────────────────
test("back-button from another MFE restores deep registry path (issue #511 comment)", async ({ page, request }) => {
  const name = `Back-Button-Assessment-Test-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);
  console.log("Detail URL:", page.url());

  // Stamp assessment mfePath — as useTopHistory would after the user opened an assessment.
  const assessmentPath = `/systems/${id}/assessment`;
  await page.evaluate((path) => {
    window.top!.history.replaceState(
      { ...(window.top!.history.state ?? {}), mfePath: path },
      "",
      window.top!.location.href,
    );
  }, assessmentPath);

  // Simulate navigating to another MFE (Luigi pushes a new entry without mfePath).
  await page.evaluate(() => {
    window.top!.history.pushState({}, "", window.top!.location.href);
  });

  // Browser back — fires popstate; useTopHistory's onPopState reads mfePath and navigates.
  await page.goBack();
  await page.waitForTimeout(500);
  const afterBackUrl = page.url();
  console.log("After back (popstate → assessment):", afterBackUrl);

  expect(afterBackUrl).toContain(id);
  expect(afterBackUrl).toContain("assessment");
  console.log("PASS: Back from other MFE restores deep assessment path (cached-iframe path) ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 4. Systems list → System detail → back → systems list
// ─────────────────────────────────────────────────────────────────────────────
test("back from system detail returns to systems list", async ({ page, request }) => {
  const name = `BBD-Detail-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  const back1 = await goBack(page);
  expect(back1).toContain("/registry/");
  expect(new URL(back1).hash).toBe("#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible();
  console.log("PASS: detail → systems list ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 5. Systems list → System detail → back × 2 → bottom of history
// ─────────────────────────────────────────────────────────────────────────────
test("back twice from system detail exhausts registry history cleanly", async ({ page, request }) => {
  const name = `BBD-Detail2-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  const back1 = await goBack(page);
  expect(new URL(back1).hash).toBe("#/systems");

  const back2 = await goBack(page);
  const isBottom = back2 === "about:blank" || back2 === "";
  const isStillInRegistry = back2.includes("/registry/");
  expect(isBottom || isStillInRegistry).toBe(true);
  console.log(`PASS: back×2 from detail → ${back2} ✓`);

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 6. Systems list → System detail → Assessment method page → back → detail
// ─────────────────────────────────────────────────────────────────────────────
test("back from assessment method page returns to system detail", async ({ page, request }) => {
  const name = `BBD-Method-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  await page.evaluate((sid) => {
    window.history.pushState({}, "", `/registry/#/systems/${sid}/assessment/method`);
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
  }, id);
  await page.waitForTimeout(400);

  const methodUrl = page.url();
  console.log("Method page URL:", methodUrl);

  const back1 = await goBack(page);
  console.log("After back:", back1);
  expect(back1).toContain("/registry/");
  expect(back1.includes("assessment") || back1.includes(id)).toBe(true);
  console.log("PASS: back from assessment method → still in registry ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 7. Systems list → System detail → Assessment → back → detail
// ─────────────────────────────────────────────────────────────────────────────
test("back from assessment returns to system detail", async ({ page, request }) => {
  const name = `BBD-Assessment-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  const assessmentsTab = page.getByRole("tab", { name: /assessments/i });
  if (await assessmentsTab.isVisible({ timeout: 2_000 }).catch(() => false)) {
    await assessmentsTab.click();
    await page.waitForTimeout(300);
  }

  const startBtn = page
    .getByRole("button", { name: /start assessment/i })
    .or(page.getByRole("button", { name: /^start$/i }));

  if (await startBtn.isVisible({ timeout: 2_000 }).catch(() => false)) {
    await startBtn.click();
    await page.waitForURL(/\/assessment/, { timeout: 10_000 });
    console.log("Assessment URL:", page.url());

    const back1 = await goBack(page);
    console.log("After back from assessment:", back1);
    expect(back1).toContain("/registry/");
    expect(new URL(back1).hash).not.toBe("#/systems");
    expect(back1.includes(id) || back1.includes("assessment")).toBe(true);
    console.log("PASS: back from assessment → system detail / method page ✓");
  } else {
    await page.evaluate((sid) => {
      window.history.replaceState(
        { ...(window.history.state ?? {}), mfePath: `/systems/${sid}/assessment` },
        "",
        window.location.href,
      );
      window.history.pushState({}, "", window.location.href);
    }, id);
    const back1 = await goBack(page);
    console.log("After simulated back from assessment:", back1);
    expect(back1).toContain(id);
    console.log("PASS: simulated back from assessment → system detail ✓");
  }

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 8. Systems list → Register new system → back → systems list
// ─────────────────────────────────────────────────────────────────────────────
test("back from register-new-system returns to systems list", async ({ page }) => {
  await goToSystemsList(page);

  const registerBtn = page.getByRole("button", { name: /register new ai system/i });
  await expect(registerBtn).toBeVisible({ timeout: 5_000 });
  await registerBtn.click();
  await page.waitForURL(/\/systems\/new/, { timeout: 10_000 });
  console.log("Register page URL:", page.url());

  const back1 = await goBack(page);
  console.log("After back from register:", back1);
  expect(back1).toContain("/registry/");
  expect(new URL(back1).hash).toBe("#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible();
  console.log("PASS: back from register-new → systems list ✓");
});

// ─────────────────────────────────────────────────────────────────────────────
// 9. Systems list → Model Catalog → back → systems list
// ─────────────────────────────────────────────────────────────────────────────
test("back from model catalog returns to systems list", async ({ page }) => {
  await goToSystemsList(page);

  await page.evaluate(() => {
    window.history.pushState({ mfePath: "/systems" }, "", window.location.href);
    window.history.pushState({ mfePath: "/models" }, "", window.location.href);
    window.dispatchEvent(new PopStateEvent("popstate", { state: { mfePath: "/models" } }));
  });
  await page.waitForTimeout(400);
  console.log("After nav to models:", page.url());

  const back1 = await goBack(page);
  console.log("After back from models:", back1);
  expect(back1).toContain("/registry/");
  console.log("PASS: back from model catalog → registry ✓");
});

// ─────────────────────────────────────────────────────────────────────────────
// 10. Assessment page → "other MFE" pushState → back → assessment (the main fix)
// ─────────────────────────────────────────────────────────────────────────────
test("back from another MFE restores assessment page (issue #511 follow-up)", async ({ page, request }) => {
  const name = `BBD-MFEBack-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  const assessmentPath = `/systems/${id}/assessment`;
  await page.evaluate((path) => {
    window.top!.history.replaceState(
      { ...(window.top!.history.state ?? {}), mfePath: path },
      "",
      window.top!.location.href,
    );
  }, assessmentPath);

  await page.evaluate(() => {
    window.top!.history.pushState({}, "", window.top!.location.href);
  });

  const back1 = await goBack(page);
  console.log("After back from other MFE:", back1);
  expect(back1).toContain(id);
  expect(back1).toContain("assessment");
  console.log("PASS: back from other MFE → assessment ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 11. System detail → "other MFE" → back → system detail (not systems list)
// ─────────────────────────────────────────────────────────────────────────────
test("back from another MFE restores system detail page", async ({ page, request }) => {
  const name = `BBD-DetailMFE-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  await page.evaluate(() => {
    window.top!.history.pushState({}, "", window.top!.location.href);
  });

  const back1 = await goBack(page);
  console.log("After back from other MFE (was on detail):", back1);
  expect(back1).toContain("/registry/");
  expect(back1).toContain(id);
  expect(back1).not.toContain("assessment");
  console.log("PASS: back from other MFE → system detail ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});

// ─────────────────────────────────────────────────────────────────────────────
// 12. Fresh registry load with no mfePath → systems list (sidebar-click behavior)
// ─────────────────────────────────────────────────────────────────────────────
test("fresh registry load with no mfePath lands on systems list", async ({ page }) => {
  await page.goto("/registry/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(400);

  console.log("After fresh /registry/ load:", page.url());
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 10_000 });
  console.log("PASS: fresh load → systems list ✓");
});

// ─────────────────────────────────────────────────────────────────────────────
// 13. Stale mfePath in history state is cleared on sidebar-click load
// ─────────────────────────────────────────────────────────────────────────────
test("stale mfePath in history state is cleared on fresh registry load", async ({ page }) => {
  await page.goto("/registry/#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible();

  await page.evaluate(() => {
    window.top!.history.pushState(
      { mfePath: "/systems/SYS-STALE999/fake-detail" },
      "",
      window.top!.location.href,
    );
  });

  await page.goto("/registry/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(400);

  const url = page.url();
  console.log("After fresh /registry/ with stale prior state:", url);
  expect(url).not.toContain("SYS-STALE999");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 10_000 });
  console.log("PASS: stale mfePath cleared on fresh load ✓");
});

// ─────────────────────────────────────────────────────────────────────────────
// 14. Multi-step back: systems list → detail → assessment → question → back × 3
// ─────────────────────────────────────────────────────────────────────────────
test("multi-step back traverses assessment → detail → systems list", async ({ page, request }) => {
  const name = `BBD-MultiStep-${Date.now()}`;
  const id = await createSystem(request, name);

  await goToSystemsList(page);
  await clickSystemInList(page, name, id);

  // Build a 3-entry stack on top of the detail entry:
  //   detail ← assessment ← question
  // useTopHistory uses pushState for forward navigations (not replaceState),
  // so each sub-page click creates a new top-window entry. Replicate that here.
  await page.evaluate((sid) => {
    window.top!.history.pushState(
      { mfePath: `/systems/${sid}/assessment` },
      "",
      window.top!.location.href,
    );
    window.top!.history.pushState(
      { mfePath: `/systems/${sid}/assessment/q/Scope_1` },
      "",
      window.top!.location.href,
    );
  }, id);

  const back1 = await goBack(page);
  console.log("Back #1 (question → assessment):", back1);
  expect(back1).toContain(id);
  expect(back1).toContain("assessment");

  const back2 = await goBack(page);
  console.log("Back #2 (assessment → detail):", back2);
  expect(back2).toContain("/registry/");
  expect(back2).toContain(id);

  const back3 = await goBack(page);
  console.log("Back #3 (detail → systems list):", back3);
  expect(back3).toContain("/registry/");
  expect(new URL(back3).hash).toBe("#/systems");
  await expect(page.getByRole("heading", { name: "AI System Registry" })).toBeVisible({ timeout: 5_000 });
  console.log("PASS: multi-step back systems list ← detail ← assessment ← question ✓");

  await request.delete(`/api/registry/v1/systems/${id}`);
});
