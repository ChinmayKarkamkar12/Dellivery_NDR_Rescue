import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("shows ready when the backend is ready", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
  render(<App />);
  expect(screen.getByRole("status").textContent).toContain("Checking");
  expect(await screen.findByText("Backend is ready")).toBeTruthy();
});

test.each([
  ["a 503", () => Promise.resolve(new Response("{}", { status: 503 }))],
  ["a network error", () => Promise.reject(new TypeError("offline"))],
])("shows unavailable on %s", async (_name, respond) => {
  vi.stubGlobal("fetch", vi.fn(respond));
  render(<App />);
  expect(await screen.findByText("Backend is unavailable")).toBeTruthy();
});
