import { expect, Page, test } from "@playwright/test";

const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL || "admin@dispatchlive.local";
const RIDER_EMAIL = process.env.E2E_RIDER_EMAIL || "rider5@dispatchlive.local";
const RIDER_NAME = process.env.E2E_RIDER_NAME || "Rider 5";
const DEMO_PASSWORD = process.env.E2E_DEMO_PASSWORD || process.env.SEED_DEMO_PASSWORD || "";

async function swipeConfirm(page: Page, textMatch: string | RegExp) {
  const label = page.getByText(textMatch).first();
  await expect(label).toBeVisible();
  await label.scrollIntoViewIfNeeded();
  const track = label.locator("xpath=ancestor::div[contains(@style,'touch-action: none') or contains(@style,'border-radius: 999')]").first();
  const box = await track.boundingBox();
  if (!box) throw new Error(`Swipe track not found for ${textMatch}`);
  // Scroll extra so the swipe bar sits well above the fixed mobile bottom nav
  await page.evaluate(() => window.scrollBy(0, 120));
  await page.waitForTimeout(100);
  const freshBox = (await track.boundingBox()) || box;
  const startX = freshBox.x + 28;
  const endX = freshBox.x + freshBox.width - 12;
  const midY = freshBox.y + freshBox.height / 2;
  await page.mouse.move(startX, midY);
  await page.mouse.down();
  for (let i = 1; i <= 16; i++) {
    await page.mouse.move(startX + ((endX - startX) * i) / 16, midY, { steps: 2 });
  }
  await page.mouse.up();
}

async function login(page: Page, email: string, password: string) {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.getByPlaceholder("you@example.com").fill(email);
  await page.getByPlaceholder("Enter your password").fill(password);
  await page.getByRole("button", { name: /continue/i }).click();
}

test("full delivery lifecycle: customer -> rider (GPS consent) -> admin assign -> OTP delivery -> delivered", async ({ browser }) => {
  test.skip(!DEMO_PASSWORD, "Set E2E_DEMO_PASSWORD (or SEED_DEMO_PASSWORD) to run multi-role E2E test.");

  const unique = Date.now();
  const custEmail = `e2e-cust-${unique}@dispatchlive.local`;
  const custPassword = `CustE2E!${unique}`;

  const custCtx = await browser.newContext({ viewport: { width: 412, height: 915 } });
  const riderCtx = await browser.newContext({ viewport: { width: 412, height: 915 } });
  const adminCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });

  const custPage = await custCtx.newPage();
  const riderPage = await riderCtx.newPage();
  const adminPage = await adminCtx.newPage();

  for (const [role, pg] of [["customer", custPage], ["rider", riderPage], ["admin", adminPage]] as const) {
    pg.on("pageerror", (err) => console.error(`[${role} pageerror]`, err.message));
  }

  try {
    // 1. Customer registers a fresh account -> auto-routed to CustomerApp
    await custPage.goto("/", { waitUntil: "domcontentloaded" });
    await custPage.getByRole("button", { name: /sign up/i }).click();
    await custPage.getByPlaceholder("e.g. Rahul Sharma").fill("E2E Customer");
    await custPage.getByPlaceholder("you@example.com").fill(custEmail);
    await custPage.getByPlaceholder("Create a strong password").fill(custPassword);
    await custPage.getByRole("button", { name: /create customer account/i }).click();
    await expect(custPage.getByText(/Send a package/i)).toBeVisible();

    // 2. Customer creates an order & verifies auto-calculated delivery price
    await custPage.getByRole("button", { name: /Book Delivery Now/i }).click();
    await expect(custPage.getByText(/Auto-Calculated Delivery Price/i)).toBeVisible();
    await expect(custPage.getByRole("button", { name: /Confirm & Place Order • ₹/i })).toBeVisible({ timeout: 15_000 });
    await custPage.getByRole("button", { name: /Confirm & Place Order/i }).click();

    await expect(custPage.getByText(/Order Placed!/i)).toBeVisible();
    const orderRef = (await custPage.locator(".tabular").filter({ hasText: /^ORD-/ }).first().innerText()).trim();
    const otpText = (await custPage.locator(".tabular").filter({ hasText: /^\d{6}$/ }).first().innerText()).trim();
    expect(orderRef).toMatch(/^ORD-/);
    expect(otpText).toMatch(/^\d{6}$/);

    // 3. Rider logs in -> verifies GPS consent gate -> goes ONLINE
    await login(riderPage, RIDER_EMAIL, DEMO_PASSWORD);
    await expect(riderPage.getByText(/Shift Status/i)).toBeVisible();

    await riderPage.evaluate(() => {
      for (const k of Object.keys(localStorage)) {
        if (k.startsWith("dispatchlive_gps_consent_")) localStorage.removeItem(k);
      }
    });
    await riderPage.reload({ waitUntil: "domcontentloaded" });
    await expect(riderPage.getByText(RIDER_NAME, { exact: true }).first()).toBeVisible({ timeout: 15_000 });
    await expect(riderPage.getByText(/Shift Status/i)).toBeVisible();

    const goOfflineBtn = riderPage.getByRole("button", { name: /^Go Offline$/i });
    if (await goOfflineBtn.isVisible().catch(() => false)) {
      await goOfflineBtn.click();
      await expect(riderPage.getByRole("button", { name: /^Go Online$/i })).toBeVisible();
    }
    await riderPage.getByRole("button", { name: /^Go Online$/i }).click();
    await expect(riderPage.getByText(/Allow Location Sharing\?/i)).toBeVisible();
    await riderPage.getByRole("button", { name: /I Agree & Go Online/i }).click();
    await expect(riderPage.getByText(/^ONLINE$/i)).toBeVisible();

    // 4. Admin logs in, opens Orders, verifies auto-price, and assigns Rider 5
    await login(adminPage, ADMIN_EMAIL, DEMO_PASSWORD);
    await expect(adminPage.getByRole("button", { name: /^Orders$/i })).toBeVisible({ timeout: 20_000 });
    await adminPage.getByRole("button", { name: /^Orders$/i }).click();
    const orderRow = adminPage.locator("tr", { hasText: orderRef }).first();
    await expect(orderRow).toBeVisible();
    await expect(orderRow).toContainText("₹");
    await orderRow.getByRole("button", { name: /^Allot$/i }).click();

    const drawer = adminPage.locator(".drawer").first();
    await expect(drawer).toBeVisible();
    const riderCard = drawer.locator(".card", { has: adminPage.getByText(RIDER_NAME, { exact: true }) }).first();
    await expect(riderCard).toBeVisible();

    const [assignResp] = await Promise.all([
      adminPage.waitForResponse((r) => r.url().includes("/assign") && r.request().method() === "POST"),
      riderCard.getByRole("button", { name: /^Assign$/i }).click(),
    ]);
    expect(assignResp.status(), `Assign failed: ${await assignResp.text()}`).toBe(200);
    await expect(orderRow).toContainText(/Assigned/i, { timeout: 15_000 });

    // 5. Rider refreshes, clicks the exact assigned order card, and completes delivery with OTP
    await riderPage.reload({ waitUntil: "domcontentloaded" });
    await expect(riderPage.getByText(RIDER_NAME, { exact: true }).first()).toBeVisible({ timeout: 15_000 });
    await expect(riderPage.getByText(/Shift Status/i)).toBeVisible();
    const assignedCard = riderPage.getByText(orderRef, { exact: true }).first();
    await expect(assignedCard).toBeVisible({ timeout: 15_000 });
    await assignedCard.click();
    await expect(riderPage.getByText(orderRef).first()).toBeVisible();

    for (const stepLabel of [
      /Swipe to Accept Order/i,
      /Swipe: Arrived at Pickup/i,
      /Swipe: Parcel Picked Up/i,
      /Swipe: Start Delivery/i,
      /Swipe: Arrived at Drop/i,
    ]) {
      const statusPromise = riderPage.waitForResponse((r) => r.url().includes("/status") && r.request().method() === "POST");
      await swipeConfirm(riderPage, stepLabel);
      const stResp = await statusPromise;
      expect(stResp.status(), `Status step ${stepLabel} failed: ${await stResp.text()}`).toBe(200);
      await riderPage.waitForTimeout(300);
    }

    // Enter OTP and mark delivered
    await expect(riderPage.getByPlaceholder(/Customer OTP/i)).toBeVisible();
    await riderPage.getByPlaceholder(/Customer OTP/i).fill(otpText);
    const delPromise = riderPage.waitForResponse((r) => r.url().includes("/status") && r.request().method() === "POST");
    await swipeConfirm(riderPage, /Swipe: Mark Delivered/i);
    const delResp = await delPromise;
    expect(delResp.status(), `Delivery failed: ${await delResp.text()}`).toBe(200);

    // 6. Customer sees DELIVERED on Live Tracking
    await custPage.getByRole("button", { name: /Track Live Order/i }).click();
    await expect(custPage.getByText(/DELIVERED/i).first()).toBeVisible({ timeout: 20_000 });
  } finally {
    await Promise.all([custCtx.close(), riderCtx.close(), adminCtx.close()]);
  }
});
