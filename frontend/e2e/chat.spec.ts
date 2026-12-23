import { expect, type Page, test } from "@playwright/test";

/** Start a demo chat the way a judge would: pick a scenario and a language. */
async function startDemo(page: Page, scenario: string, language: string) {
  await page.goto("/chat");
  await page.getByLabel(scenario).check();
  await page.getByText(language, { exact: true }).click();
  await page.getByRole("button", { name: "Start the chat" }).click();
  await expect(page).toHaveURL(/\/chat\/[\w-]+\.[\w-]+$/);
}

test("happy path: pick a day and time, confirm, and the delivery is booked", async ({ page }) => {
  await startDemo(page, "Customer asked for another day", "English");
  const messages = page.getByRole("list", { name: "Messages" });
  await expect(messages).toContainText("Hi, this is Dellivery");
  await expect(page.getByText("Demo channel")).toBeVisible();

  // Chip: shown at once, then the read-back with a confirm card.
  const sent = Date.now();
  await page.getByRole("button", { name: /evening$/ }).first().click();
  const card = page.getByRole("region", { name: "Deliver again" });
  await expect(card).toBeVisible();
  const toReadBack = Date.now() - sent;
  await expect(card).toContainText("evening (5 to 9 pm)");
  await expect(page.getByLabel("read")).toHaveCount(1);

  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(messages).toContainText("Booked");
  await expect(card).toBeHidden();
  await expect(page.getByLabel("read")).toHaveCount(2);

  // Reloading the link shows the same conversation, in order.
  await page.reload();
  await expect(messages.getByRole("listitem")).toHaveCount(5);
  test.info().annotations.push({ type: "send-to-read-back-ms", description: String(toReadBack) });
});

test("typing a reply works too", async ({ page }) => {
  await startDemo(page, "Cash wasn't ready", "English");
  await page.getByLabel("Type a message").fill("I'll pay online");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "Pay online" })).toBeVisible();
});

for (const [language, font, sample, assistant] of [
  ["हिन्दी", "Noto Sans Devanagari", "डिलीवरी", "डिलीवरी सहायक"],
  ["தமிழ்", "Noto Sans Tamil", "டெலிவரி", "டெலிவரி உதவியாளர்"],
] as const) {
  test(`${font} renders a ${language} chat`, async ({ page }) => {
    await startDemo(page, "Courier couldn't reach the customer", language);
    await expect(page.getByText(assistant)).toBeVisible();
    const opener = page.getByRole("list", { name: "Messages" }).getByRole("listitem").first();
    await expect(opener).toContainText(sample);
    // The Indic font is really loaded and used, not a fallback box font.
    const loaded = await page.evaluate(
      async ([family, text]) => {
        await document.fonts.ready;
        return document.fonts.check(`16px "${family}"`, text);
      },
      [font, sample] as const,
    );
    expect(loaded).toBe(true);
    // Chips are in the same language, and work.
    const chips = page.locator("button[aria-label]").filter({ hasText: /9–1|5–9/ });
    await expect(chips.first()).toBeVisible();
    await chips.first().click();
    await expect(page.getByRole("region")).toBeVisible();
  });
}

test("a forged link opens nothing", async ({ page }) => {
  await page.goto("/chat/AWB0001");
  await expect(page.getByRole("alert")).toContainText("isn't valid");
});

test("first paint is quick", async ({ page }) => {
  await page.goto("/chat");
  await expect(page.getByRole("button", { name: "Start the chat" })).toBeVisible();
  const fcp = await page.evaluate(
    () => performance.getEntriesByName("first-contentful-paint")[0]?.startTime ?? -1,
  );
  test.info().annotations.push({ type: "first-contentful-paint-ms", description: String(fcp) });
  expect(fcp).toBeGreaterThan(0);
  expect(fcp).toBeLessThan(3000);
});

test("the home page fits a phone and leads to the chat", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("tab", { name: "हिन्दी" }).click();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByRole("link", { name: "Try the customer chat" }).click();
  await expect(page.getByRole("button", { name: "Start the chat" })).toBeVisible();
  await page.getByRole("link", { name: "Back to the home page" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Failed COD deliveries");
});

test("the voice call demo takes keypad digits", async ({ page }) => {
  await startDemo(page, "Customer asked for another day", "English");
  // Playwright's WebKit on Windows and Linux has no speech engine; the button is hidden there.
  test.skip(!(await page.evaluate(() => "speechSynthesis" in window)), "no speech in this engine");
  await page.getByRole("button", { name: "Try it as a voice call" }).click();
  await expect(page.getByRole("list", { name: "Keypad" }).getByRole("listitem")).toHaveCount(4);
  await page.screenshot({ path: "test-results/voice-call.png" });
  await page.keyboard.press("1");
  await expect(page.getByRole("list", { name: "Keypad" })).toContainText("Yes");
  await page.keyboard.press("1");
  await expect(page.getByRole("list", { name: "Messages" })).toContainText("Booked");
});
