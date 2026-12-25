import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Landing } from "./Landing";
import { sampleChat, sampleDay } from "./sample";

const TUESDAY = new Date(2026, 11, 22);
const SATURDAY = new Date(2026, 11, 26);

function reducedMotion(on: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({ matches: on && query.includes("reduce"), media: query })),
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("the sample plays line by line, then the stamp shows the booking", () => {
  vi.useFakeTimers();
  reducedMotion(false);
  render(<Landing today={TUESDAY} />);
  const chat = screen.getByRole("list", { name: "Sample conversation" });
  expect(within(chat).queryAllByRole("listitem")).toHaveLength(0);
  // Hidden lines still hold their place.
  expect(within(chat).getAllByRole("listitem", { hidden: true })).toHaveLength(5);
  expect(screen.getByText("Attempt 1 failed")).toBeTruthy();

  act(() => vi.advanceTimersByTime(1100 * 3));
  expect(within(chat).getAllByRole("listitem")).toHaveLength(3);

  act(() => vi.advanceTimersByTime(1100 * 2));
  expect(within(chat).getAllByRole("listitem")).toHaveLength(5);
  expect(screen.getByText("Re-attempt booked")).toBeTruthy();
  expect(screen.getByText("tomorrow (Wednesday 23/12)")).toBeTruthy();
});

test("with reduced motion the whole sample shows at once", () => {
  reducedMotion(true);
  render(<Landing today={TUESDAY} />);
  const chat = screen.getByRole("list", { name: "Sample conversation" });
  expect(within(chat).getAllByRole("listitem")).toHaveLength(5);
  expect(screen.getByText("Re-attempt booked")).toBeTruthy();
});

test("a language tab replays the sample in that language", () => {
  reducedMotion(true);
  render(<Landing today={TUESDAY} />);
  fireEvent.click(screen.getByRole("tab", { name: "தமிழ்" }));
  expect(screen.getByRole("tab", { name: "தமிழ்" }).getAttribute("aria-selected")).toBe("true");
  const chat = screen.getByRole("list", { name: "Sample conversation" });
  expect(chat.getAttribute("lang")).toBe("ta");
  expect(chat.textContent).toContain("பதிவு செய்யப்பட்டது");
});

test("the sample never offers a Sunday", () => {
  expect(sampleDay(SATURDAY, "en").label).toBe("day after tomorrow (Monday 28/12)");
  expect(sampleDay(SATURDAY, "hi").label).toBe("परसों (सोमवार 28/12)");
  expect(sampleChat("en", SATURDAY)[1]?.text).toContain("day after tomorrow");
});

test("bot lines are the bot's own templates, in every language", () => {
  // Copied from backend/app/agent/templates.py (CONFIRM_REATTEMPT and DONE_REATTEMPT).
  const confirm = {
    en: "To confirm: we'll deliver tomorrow (Wednesday 23/12), evening (5 to 9 pm). Shall I book it? (yes/no)",
    hi: "पुष्टि के लिए: हम कल (बुधवार 23/12) को शाम (5 से 9 बजे) में डिलीवर करेंगे। क्या मैं बुक कर दूँ? (हाँ/नहीं)",
    hinglish:
      "Confirm karne ke liye: hum kal (Wednesday 23/12) ko shaam (5 se 9 baje) mein deliver karenge. Book kar doon? (haan/nahi)",
    ta: "உறுதிப்படுத்த: நாளை (புதன் 23/12) அன்று மாலை (5 முதல் 9 மணி) டெலிவரி செய்வோம். பதிவு செய்யட்டுமா? (ஆம்/இல்லை)",
  } as const;
  for (const [language, text] of Object.entries(confirm)) {
    const lines = sampleChat(language as keyof typeof confirm, TUESDAY);
    expect(lines.map((line) => line.from)).toEqual(["bot", "customer", "bot", "customer", "bot"]);
    expect(lines[2]?.text).toBe(text);
  }
});

test("the main actions lead to the chat and the console, with no API commands on the page", () => {
  reducedMotion(true);
  render(<Landing today={TUESDAY} />);
  expect(screen.getByRole("link", { name: "Try the customer chat" }).getAttribute("href")).toBe("/chat");
  expect(screen.getByRole("link", { name: "Open the ops console" }).getAttribute("href")).toBe("/console");
  expect(screen.queryByText(/api\/eval/)).toBeNull();
});
