import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ChatPage } from "./ChatPage";
import { FakeEventSource, chat, message, ok } from "./testing";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("a chip sends its text, shows typing, then the read-back card", async () => {
  let answer: (value: Response) => void = () => undefined;
  const fetch = vi.fn((url: string) =>
    url.includes("/messages")
      ? new Promise<Response>((resolve) => {
          answer = resolve;
        })
      : ok(chat()),
  );
  vi.stubGlobal("fetch", fetch);
  render(<ChatPage token="tok" />);
  expect(await screen.findByText(/about your Acme order/)).toBeTruthy();
  expect(screen.getByText("Delivery assistant")).toBeTruthy();
  expect(screen.getByText("AWB123")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "tomorrow evening" }));
  expect(screen.getByText("tomorrow evening")).toBeTruthy(); // shown before the server answers
  expect(screen.getByRole("status", { name: "Typing" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "tomorrow morning" })).toBeNull(); // chips hide

  const confirming = chat({
    state: "CONFIRMING",
    messages: [message(2, "customer", "tomorrow evening"), message(3, "bot", "Shall I book it?")],
    quick_replies: [
      { label: "Yes", text: "yes" },
      { label: "No", text: "no" },
    ],
    confirm: {
      action: "reattempt",
      day: "tomorrow (Wednesday 23/12)",
      slot: "evening (5 to 9 pm)",
      line1: null,
      landmark: null,
      pincode: null,
    },
  });
  await act(async () => answer(new Response(JSON.stringify(confirming), { status: 200 })));
  expect(screen.queryByRole("status", { name: "Typing" })).toBeNull();
  expect(screen.getByRole("region", { name: "Deliver again" })).toBeTruthy();
  expect(screen.getAllByLabelText("read")).toHaveLength(1);
});

test("typing a message and pressing Enter sends it", async () => {
  const fetch = vi.fn((url: string) =>
    url.includes("/messages") ? ok(chat({ messages: [message(2, "customer", "hello")] })) : ok(chat()),
  );
  vi.stubGlobal("fetch", fetch);
  render(<ChatPage token="tok" />);
  const box = await screen.findByLabelText("Type a message");
  fireEvent.change(box, { target: { value: "hello" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).includes("/messages"))).toBe(true));
  expect((box as HTMLTextAreaElement).value).toBe("");
});

test("the language switch changes the page's words and asks for chips in that language", async () => {
  const fetch = vi.fn((_url: string) => ok(chat()));
  vi.stubGlobal("fetch", fetch);
  render(<ChatPage token="tok" />);
  await screen.findByText("Delivery assistant");
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "ta" } });
  expect(await screen.findByText("டெலிவரி உதவியாளர்")).toBeTruthy();
  await waitFor(() => expect(String(fetch.mock.calls.at(-1)?.[0])).toContain("lang=ta"));
});

test("an ended chat has no composer", async () => {
  vi.stubGlobal("fetch", vi.fn(() => ok(chat({ ended: true, quick_replies: [] }))));
  render(<ChatPage token="tok" />);
  expect(await screen.findByText("This chat has ended.")).toBeTruthy();
  expect(screen.queryByLabelText("Type a message")).toBeNull();
});
