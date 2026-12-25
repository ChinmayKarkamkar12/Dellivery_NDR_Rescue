import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Detail, Row } from "./api";
import { query } from "./api";
import Console from "./Console";
import { Conversation } from "./Conversation";
import { describe as inWords, duration, percent } from "./format";
import { sortRows } from "./Live";
import { Brands } from "./Brands";
import { Bars } from "./Metrics";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.pushState(null, "", "/");
});

const reply = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

const DETAIL: Detail = {
  id: "c1",
  state: "OPENED",
  language: "en",
  needs_human: false,
  bot_paused: false,
  assigned_to: null,
  shipment: {
    awb: "AWB1",
    brand: "Kurta Co",
    reason_code: "ADDRESS_ISSUE",
    courier_remark: "Door locked",
    attempt_no: 1,
    attempted_at: "2026-12-22T05:00:00Z",
    cod_amount_paise: 49900,
    payment_mode: "COD",
    items: ["Kurta"],
    tms_status: null,
    opted_out: false,
    city: "Pune",
    customer_name: "A••• T•••",
    phone: "••••••0001",
    address: "•••, Pune 41••••",
  },
  messages: [{ id: 1, sender: "bot", text: "Hi <NAME_1>", at: "2026-12-22T05:00:00Z" }],
  timeline: [{ id: 1, type: "ndr_received", at: "2026-12-22T05:00:00Z", data: {} }],
};

test("asks to sign in, and says why a sign-in failed", async () => {
  const fetch = vi.fn((url: string) =>
    url.endsWith("/login")
      ? reply({ detail: "Wrong user or password" }, 401)
      : reply({ detail: "Sign in first" }, 401),
  );
  vi.stubGlobal("fetch", fetch);
  window.history.pushState(null, "", "/console");
  render(<Console />);

  fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "nope" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

  expect((await screen.findByRole("alert")).textContent).toBe("Wrong user or password");
});

test("details stay masked until revealed", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) =>
      url.endsWith("/reveal")
        ? reply({
            customer_name: "Asha Testname",
            phone: "9800000001",
            address: "1, Test Lane, Pune",
            messages: [{ ...DETAIL.messages[0], text: "Hi Asha" }],
          })
        : reply(DETAIL),
    ),
  );
  render(<Conversation id="c1" />);
  await screen.findByText("Hi <NAME_1>");
  expect(screen.queryByText("Asha Testname")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Reveal (logged)" }));

  await screen.findByText("Asha Testname");
  expect(screen.getByText("Hi Asha")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Hide" }));
  expect(screen.queryByText("Asha Testname")).toBeNull();
});

test("take over, see a refused reply explained, and hand back", async () => {
  let paused = false;
  const fetch = vi.fn((url: string) => {
    if (url.endsWith("/takeover")) paused = true;
    if (url.endsWith("/handback")) paused = false;
    if (url.endsWith("/reply")) return reply({ detail: "Not sent: it promises a refund" }, 422);
    return reply({ ...DETAIL, bot_paused: paused });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Conversation id="c1" />);

  fireEvent.click(await screen.findByRole("button", { name: /Take over/ }));
  const box = await screen.findByLabelText("Reply to the customer");
  expect(screen.getByText("You are replying, the bot is paused")).toBeTruthy();
  fireEvent.change(box, { target: { value: "Full refund!" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));

  expect((await screen.findByRole("alert")).textContent).toContain("refund");
  expect((box as HTMLTextAreaElement).value).toBe("Full refund!"); // kept, to fix it

  fireEvent.click(screen.getByRole("button", { name: "Hand back to bot" }));
  await waitFor(() => expect(screen.queryByLabelText("Reply to the customer")).toBeNull());
});

test("the call button shows only when calling is set up, and says what happened", async () => {
  const fetch = vi.fn((url: string) =>
    url.endsWith("/call")
      ? reply({ result: "already_called" })
      : reply({ ...DETAIL, can_call: true }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<Conversation id="c1" />);

  fireEvent.click(await screen.findByRole("button", { name: /Call the demo phone/ }));

  expect((await screen.findByRole("status")).textContent).toContain("already been called");
});

test("rows sort by any column, both ways", () => {
  const row = (awb: string, at: string) => ({ awb, last_activity_at: at }) as Row;
  const rows = [row("B", "2026-12-02"), row("A", "2026-12-03"), row("C", "2026-12-01")];

  expect(sortRows(rows, { key: "awb", descending: false }).map((r) => r.awb)).toEqual([
    "A",
    "B",
    "C",
  ]);
  expect(
    sortRows(rows, { key: "last_activity_at", descending: true }).map((r) => r.awb),
  ).toEqual(["A", "B", "C"]);
});

test("numbers and timeline entries read plainly", () => {
  expect([duration(null), duration(45), duration(600), duration(7200)]).toEqual([
    "–",
    "45 s",
    "10 min",
    "2.0 h",
  ]);
  expect(percent(null)).toBe("–");
  expect(query({ brand: "A & B", state: "" })).toBe("?brand=A+%26+B");
  expect(inWords("tms_reconciled", { operation: "reattempt" }).attention).toBe(true);
  expect(inWords("something_new", {}).title).toBe("something new");
});

test("a rate bar is as long as its rate, not stretched to the biggest row", () => {
  const rows = [{ label: "A", value: 40, text: "40%" }];
  const { container, rerender } = render(<Bars rows={rows} full={100} />);
  const bar = () => container.querySelector<HTMLElement>("li [style]")?.style.width;
  expect(bar()).toBe("40%");
  rerender(<Bars rows={rows} />);
  expect(bar()).toBe("100%");
});

test("says so when the console has no password set on the server", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) =>
      url.endsWith("/login")
        ? reply({ detail: "Method Not Allowed" }, 405)
        : reply({ detail: "Not Found" }, 404),
    ),
  );
  window.history.pushState(null, "", "/console");
  render(<Console />);

  fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "anything" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

  expect((await screen.findByRole("alert")).textContent).toBe(
    "The console is not switched on here.",
  );
});

test("saving a brand sends only its settings, and says when it applies", async () => {
  const brand = {
    id: 7,
    name: "Kurta Co",
    display_name: null,
    tone: "friendly",
    optional_actions: ["prepaid", "rto"],
    languages: ["en", "hi", "hinglish", "ta"],
    max_reattempt_days: 3,
    reminder_delay_s: null,
  };
  const fetch = vi.fn((url: string, _init?: RequestInit) =>
    url.endsWith("/changes") ? reply({ changes: [] }) : reply({ brands: [brand] }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<Brands />);

  fireEvent.click(await screen.findByLabelText("Paying online instead of cash"));
  fireEvent.change(screen.getByLabelText("Tone"), { target: { value: "formal" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));

  await screen.findByText("Saved. It applies from the next message.");
  const put = fetch.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(put?.[0]).toBe("/api/console/brand-settings/7");
  const { id: _id, name: _name, ...settings } = brand;
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({
    ...settings,
    tone: "formal",
    optional_actions: ["rto"],
  });
});
