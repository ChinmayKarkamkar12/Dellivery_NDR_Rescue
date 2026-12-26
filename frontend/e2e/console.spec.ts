import { type Browser, devices, expect, type Page, test } from "@playwright/test";

/** The ops console on a desktop, against the real app: a customer on a phone, an agent here. */
test.use({ ...devices["Desktop Chrome"] });
test.skip(({ browserName }) => browserName !== "chromium", "one desktop engine is enough");

// The TMS doesn't deliver on Sundays, so on a Saturday (IST) "tomorrow" can't be booked.
const tomorrowInIndia = new Date(Date.now() + (24 + 5.5) * 3_600_000);
const BOOKABLE_DAY =
  tomorrowInIndia.getUTCDay() === 0 ? "day after tomorrow evening" : "tomorrow evening";

async function customer(browser: Browser) {
  const phone = await browser.newContext({ ...devices["Pixel 7"] });
  const page = await phone.newPage();
  await page.goto("http://127.0.0.1:4173/chat");
  await page.getByLabel("Customer asked for another day").check();
  await page.getByText("English", { exact: true }).click();
  await page.getByRole("button", { name: "Start the chat" }).click();
  await expect(page.getByRole("list", { name: "Messages" })).toContainText("Hi, this is");
  const awb = (await page.locator("header .font-mono").innerText()).trim();
  return { page, awb, close: () => phone.close() };
}

async function signIn(page: Page) {
  await page.goto("/console");
  await page.getByLabel("Password").fill("e2e-console-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Live rescues" })).toBeVisible();
}

async function say(page: Page, text: string) {
  await page.getByLabel("Type a message").fill(text);
  await page.keyboard.press("Enter");
}

test("takeover pauses the bot and hand-back resumes it", async ({ page, browser }) => {
  const chat = await customer(browser);
  await signIn(page);
  await page.getByLabel("Search by AWB").fill(chat.awb);
  await page.getByRole("link", { name: chat.awb }).click();

  await page.getByRole("button", { name: /Take over/ }).click();
  await expect(page.getByText("You are replying, the bot is paused")).toBeVisible();

  // The customer writes; the bot stays quiet and offers no chips.
  const theirs = chat.page.getByRole("list", { name: "Messages" });
  await say(chat.page, BOOKABLE_DAY);
  await expect(page.getByRole("list", { name: "Messages" })).toContainText(BOOKABLE_DAY);
  await expect(theirs.getByRole("listitem")).toHaveCount(2);

  await page.getByLabel("Reply to the customer").fill("This is Ravi, I'll help you.");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(theirs).toContainText("This is Ravi");
  await expect(theirs).toContainText("Support");

  await page.getByRole("button", { name: "Hand back to bot" }).click();
  await say(chat.page, BOOKABLE_DAY);
  await expect(chat.page.getByRole("region", { name: "Deliver again" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Timeline" })).toContainText("Handed back");
  await chat.close();
});

test("a booking shows live in the list and in the numbers", async ({ page, browser }) => {
  await signIn(page);
  const chat = await customer(browser);
  // The new conversation arrives by itself.
  const row = page.getByRole("row", { name: new RegExp(chat.awb) });
  await expect(row).toContainText("Waiting for reply");

  await say(chat.page, BOOKABLE_DAY);
  await chat.page.getByRole("button", { name: "Confirm" }).click();
  await expect(row).toContainText("Rescued");

  // Keyboard: search, leave the box, open the row.
  await page.keyboard.press("/");
  await page.keyboard.type(chat.awb);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("row")).toHaveCount(2);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: chat.awb })).toBeVisible();

  await page.getByRole("button", { name: "Reveal (logged)" }).click();
  await expect(page.getByRole("region", { name: "Shipment" })).toContainText("Asha Testname");
  await expect(page.getByRole("list", { name: "Timeline" })).toContainText(
    "Personal details revealed",
  );

  await page.getByRole("link", { name: "Metrics" }).click();
  await expect(page.getByRole("heading", { name: "Funnel" })).toBeVisible();
  await page.screenshot({ path: "test-results/console-metrics.png", fullPage: true });
  await page.getByRole("link", { name: "Alerts" }).click();
  await expect(page.getByRole("heading", { name: "Writes that were given up on" })).toBeVisible();
  await page.getByRole("link", { name: "Live" }).click();
  await expect(row).toContainText("Rescued");
  await expect(page.getByText("got a message").locator("..")).toContainText(/\d/);
  await page.waitForTimeout(300); // rows fade in
  await page.screenshot({ path: "test-results/console-live.png", fullPage: true });
  await page.getByRole("link", { name: chat.awb }).click();
  await expect(page.getByRole("list", { name: "Timeline" })).toBeVisible();
  await page.screenshot({ path: "test-results/console-conversation.png", fullPage: true });
  await chat.close();
});

test("a brand setting applies to the next message", async ({ page, browser }) => {
  await signIn(page);
  const chat = await customer(browser);
  const opener = await chat.page.getByRole("list", { name: "Messages" }).innerText();
  const brand = /about your (.+?) order/.exec(opener)?.[1] ?? "";
  expect(brand).not.toBe("");
  await page.getByRole("link", { name: "Brands" }).click();
  const brands = page.getByRole("combobox", { name: "Brand" });
  await brands.selectOption({ label: brand });
  const form = page.getByRole("form", { name: brand });
  await form.getByLabel("Returning the order").uncheck();
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByRole("status")).toContainText("Saved");
  await expect(form).toContainText("Choices: paying online, returns → paying online");
  await page.screenshot({ path: "test-results/console-brands.png", fullPage: true });

  await say(chat.page, "I don't want it, return it");
  await expect(chat.page.getByRole("list", { name: "Messages" })).toContainText(
    "that isn't available for this order",
  );
  await chat.close();

  // Put it back for whoever runs next.
  await form.getByLabel("Returning the order").check();
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByRole("status")).toContainText("Saved");
});

test("the console fits a phone screen", async ({ browser }) => {
  const chat = await customer(browser); // one row in the list
  const phone = await browser.newContext({ ...devices["Pixel 7"] });
  const page = await phone.newPage();
  await page.goto("http://127.0.0.1:4173/console");
  await page.getByLabel("Password").fill("e2e-console-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: chat.awb })).toBeVisible();

  // A phone browser widens its layout to fit anything that sticks out.
  const width = devices["Pixel 7"].viewport.width;
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  await page.screenshot({ path: "test-results/console-phone.png", fullPage: true });
  await phone.close();
  await chat.close();
});
