import type { Chat, ChatMessage } from "./api";

/** Stands in for the browser's EventSource. */
export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  closed = false;
  private listeners = new Map<string, ((event: Event) => void)[]>();

  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: (event: Event) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  close(): void {
    this.closed = true;
  }

  emit(type: string, data?: unknown): void {
    const event =
      data === undefined
        ? new Event(type)
        : new MessageEvent(type, { data: JSON.stringify(data) });
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
}

export const factory = (url: string) => new FakeEventSource(url) as unknown as EventSource;

export function message(id: number, sender: ChatMessage["sender"], text: string): ChatMessage {
  return { id, sender, text, at: "2026-12-22T05:00:00Z" };
}

export function chat(overrides: Partial<Chat> = {}): Chat {
  return {
    awb: "AWB123",
    brand: "Acme",
    language: "en",
    state: "OPENED",
    ended: false,
    typing: false,
    messages: [message(1, "bot", "Hi, this is Dellivery about your Acme order.")],
    quick_replies: [
      { label: "Tomorrow 9–1", text: "tomorrow morning" },
      { label: "Tomorrow 5–9", text: "tomorrow evening" },
    ],
    confirm: null,
    ...overrides,
  };
}

export const ok = (body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
