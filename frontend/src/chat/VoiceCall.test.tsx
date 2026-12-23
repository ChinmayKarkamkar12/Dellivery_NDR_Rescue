import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { VoiceCall } from "./VoiceCall";
import { message } from "./testing";

const speak = vi.fn();
const cancel = vi.fn();
const chips = [
  { label: "Tomorrow", text: "tomorrow" },
  { label: "Return it", text: "return it" },
];

beforeEach(() => {
  speak.mockClear();
  vi.stubGlobal("speechSynthesis", { speak, cancel });
  vi.stubGlobal(
    "SpeechSynthesisUtterance",
    class {
      lang = "";
      constructor(readonly text: string) {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("reads the last message aloud and takes keypad digits", () => {
  const onPick = vi.fn();
  render(
    <VoiceCall
      messages={[message(1, "bot", "Old one"), message(2, "bot", "Which day?")]}
      chips={chips}
      language="hi"
      disabled={false}
      onPick={onPick}
    />,
  );
  fireEvent.keyDown(window, { key: "1" });
  expect(onPick).not.toHaveBeenCalled(); // no call yet

  fireEvent.click(screen.getByRole("button", { name: /voice call/ }));
  expect(speak.mock.calls.map(([said]) => [said.text, said.lang])).toEqual([["Which day?", "hi"]]);

  fireEvent.keyDown(window, { key: "2" });
  fireEvent.keyDown(window, { key: "7" }); // nothing on that key
  expect(onPick.mock.calls).toEqual([["return it"]]);

  fireEvent.click(screen.getByRole("button", { name: "End call" }));
  expect(cancel).toHaveBeenCalled();
});

test("is not offered where the browser cannot speak", () => {
  vi.unstubAllGlobals();
  render(
    <VoiceCall messages={[]} chips={chips} language="en" disabled={false} onPick={() => {}} />,
  );
  expect(screen.queryByRole("button")).toBeNull();
});
