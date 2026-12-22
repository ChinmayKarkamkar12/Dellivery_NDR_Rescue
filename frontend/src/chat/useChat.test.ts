import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FakeEventSource, chat, factory, message, ok } from "./testing";
import { MAX_STREAM_ERRORS, POLL_MS, mergeMessages, stillPending, useChat } from "./useChat";

beforeEach(() => {
  FakeEventSource.instances = [];
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("merging keeps one copy of each message, in id order", () => {
  const merged = mergeMessages(
    [message(1, "bot", "a"), message(3, "bot", "c")],
    [message(2, "customer", "b"), message(3, "bot", "c")],
  );
  expect(merged.map((m) => m.id)).toEqual([1, 2, 3]);
});

test("a pending message goes once its real copy arrives", () => {
  const pending = [{ key: 1, text: "yes", failed: false, afterId: 4 }];
  expect(stillPending(pending, [message(3, "customer", "yes")])).toHaveLength(1); // older
  expect(stillPending(pending, [message(5, "customer", "yes")])).toHaveLength(0);
});

test("loads the chat, then follows the stream from the last message", async () => {
  vi.stubGlobal("fetch", vi.fn(() => ok(chat())));
  const { result } = renderHook(() => useChat("tok", null, factory));
  await waitFor(() => expect(result.current.messages).toHaveLength(1));
  const source = FakeEventSource.instances[0];
  expect(source?.url).toBe("/api/chat/tok/stream?after=1");
  act(() => source?.emit("open"));
  expect(result.current.connection).toBe("live");
  act(() =>
    source?.emit("update", chat({ messages: [message(2, "bot", "still there?")], typing: true })),
  );
  expect(result.current.messages.map((m) => m.id)).toEqual([1, 2]);
  expect(result.current.chat?.typing).toBe(true);
});

test("a few stream errors only reconnect; more fall back to polling", async () => {
  const fetch = vi.fn((_url: string) => ok(chat()));
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() => useChat("tok", null, factory));
  await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
  const source = FakeEventSource.instances[0]!;
  vi.useFakeTimers();
  act(() => source.emit("error"));
  expect(result.current.connection).toBe("reconnecting");
  expect(source.closed).toBe(false); // the browser retries by itself
  for (let i = 1; i < MAX_STREAM_ERRORS; i++) act(() => source.emit("error"));
  expect(source.closed).toBe(true);
  expect(result.current.connection).toBe("polling");
  const before = fetch.mock.calls.length;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
  });
  expect(fetch.mock.calls.length).toBe(before + 2);
  expect(String(fetch.mock.calls.at(-1)?.[0])).toContain("after=1");
});

test("without EventSource it polls from the start", async () => {
  vi.stubGlobal("fetch", vi.fn(() => ok(chat())));
  const { result } = renderHook(() => useChat("tok", null, null));
  await waitFor(() => expect(result.current.connection).toBe("polling"));
});

test("a sent message shows at once and is replaced by the server's copy", async () => {
  let answer: (value: Response) => void = () => undefined;
  const fetch = vi.fn((url: string) =>
    url.includes("/messages")
      ? new Promise<Response>((resolve) => {
          answer = resolve;
        })
      : ok(chat()),
  );
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() => useChat("tok", null, factory));
  await waitFor(() => expect(result.current.messages).toHaveLength(1));

  act(() => result.current.send("  tomorrow evening  "));
  expect(result.current.pending.map((p) => p.text)).toEqual(["tomorrow evening"]);
  expect(result.current.waiting).toBe(true);
  const [, init] = fetch.mock.calls.at(-1) as unknown as [string, RequestInit];
  expect(JSON.parse(String(init.body))).toEqual({ text: "tomorrow evening" });

  const reply = chat({
    state: "CONFIRMING",
    messages: [message(2, "customer", "tomorrow evening"), message(3, "bot", "Shall I book?")],
  });
  await act(async () => answer(new Response(JSON.stringify(reply), { status: 200 })));
  expect(result.current.pending).toEqual([]);
  expect(result.current.waiting).toBe(false);
  expect(result.current.messages.map((m) => m.id)).toEqual([1, 2, 3]);
});

test("a failed send stays on screen and can be retried", async () => {
  let fail = true;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (!url.includes("/messages")) return ok(chat());
      if (fail) return Promise.reject(new TypeError("offline"));
      return ok(chat({ messages: [message(2, "customer", "yes")] }));
    }),
  );
  const { result } = renderHook(() => useChat("tok", null, factory));
  await waitFor(() => expect(result.current.messages).toHaveLength(1));
  await act(async () => result.current.send("yes"));
  await waitFor(() => expect(result.current.pending[0]?.failed).toBe(true));

  fail = false;
  await act(async () => result.current.retry(result.current.pending[0]!));
  await waitFor(() => expect(result.current.pending).toEqual([]));
  expect(result.current.messages.map((m) => m.text)).toContain("yes");
});

test("an unknown link says so", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response('{"detail":"Unknown chat"}', { status: 404 }))),
  );
  const { result } = renderHook(() => useChat("forged", null, factory));
  await waitFor(() => expect(result.current.error).toBe("not_found"));
  expect(FakeEventSource.instances).toHaveLength(0);
});
