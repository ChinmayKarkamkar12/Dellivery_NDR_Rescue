import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { STRINGS } from "./i18n";
import { Bubble, ConfirmCard, PendingBubble, QuickReplies } from "./parts";
import { message } from "./testing";

afterEach(cleanup);
const strings = STRINGS.en;

const list = (child: React.ReactNode) => render(<ul>{child}</ul>);

test("a customer bubble shows one tick when sent and two when answered", () => {
  const sent = message(2, "customer", "tomorrow evening");
  const { rerender } = list(
    <Bubble message={sent} read={false} language="en" strings={strings} />,
  );
  expect(screen.getByLabelText("sent").textContent).toBe("✓");
  rerender(
    <ul>
      <Bubble message={sent} read language="en" strings={strings} />
    </ul>,
  );
  expect(screen.getByLabelText("read").textContent).toBe("✓✓");
});

test("bot bubbles have no ticks, and a person's reply is labelled", () => {
  list(
    <>
      <Bubble message={message(1, "bot", "Hello")} read={false} language="en" strings={strings} />
      <Bubble message={message(3, "human", "I'm Priya")} read={false} language="en" strings={strings} />
    </>,
  );
  expect(screen.queryByLabelText("sent")).toBeNull();
  expect(screen.getByText("Support")).toBeTruthy();
});

test("Indic text carries its language, for the right font", () => {
  list(<Bubble message={message(1, "bot", "नमस्ते")} read={false} language="hi" strings={strings} />);
  expect(screen.getByText("नमस्ते").closest("[lang]")?.getAttribute("lang")).toBe("hi");
});

test("a failed message can be tapped to retry", () => {
  const onRetry = vi.fn();
  const item = { key: 1, text: "yes", failed: true, afterId: 3 };
  list(<PendingBubble item={item} strings={strings} onRetry={onRetry} />);
  fireEvent.click(screen.getByRole("button"));
  expect(onRetry).toHaveBeenCalledWith(item);
  expect(screen.getByText(strings.failed)).toBeTruthy();
});

test("a sending message can't be tapped", () => {
  list(
    <PendingBubble item={{ key: 1, text: "yes", failed: false, afterId: 3 }} strings={strings} onRetry={vi.fn()} />,
  );
  expect((screen.getByRole("button") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByLabelText("sending")).toBeTruthy();
});

test("chips show the short label, send the full text, and are named for screen readers", () => {
  const onPick = vi.fn();
  render(
    <QuickReplies
      chips={[{ label: "Tomorrow 5–9", text: "tomorrow evening" }]}
      disabled={false}
      onPick={onPick}
      language="en"
    />,
  );
  const chip = screen.getByRole("button", { name: "tomorrow evening" });
  expect(chip.textContent).toBe("Tomorrow 5–9");
  fireEvent.click(chip);
  expect(onPick).toHaveBeenCalledWith("tomorrow evening");
});

test("no chips, nothing drawn", () => {
  const { container } = render(
    <QuickReplies chips={[]} disabled={false} onPick={vi.fn()} language="en" />,
  );
  expect(container.innerHTML).toBe("");
});

test("the confirm card shows the outcome and confirms with the yes chip", () => {
  const onPick = vi.fn();
  render(
    <ConfirmCard
      card={{
        action: "reattempt",
        day: "tomorrow (Wednesday 23/12)",
        slot: "evening (5 to 9 pm)",
        line1: null,
        landmark: null,
        pincode: null,
      }}
      strings={strings}
      yes={{ label: "Yes", text: "yes" }}
      no={{ label: "No", text: "no" }}
      disabled={false}
      onPick={onPick}
      language="en"
    />,
  );
  expect(screen.getByRole("region", { name: "Deliver again" })).toBeTruthy();
  expect(screen.getByText("tomorrow (Wednesday 23/12)")).toBeTruthy();
  expect(screen.queryByText(strings.address)).toBeNull(); // empty rows are left out
  fireEvent.click(screen.getByRole("button", { name: strings.confirm }));
  fireEvent.click(screen.getByRole("button", { name: strings.change }));
  expect(onPick.mock.calls).toEqual([["yes"], ["no"]]);
});
