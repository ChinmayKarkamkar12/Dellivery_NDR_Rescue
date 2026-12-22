import { useCallback, useEffect, useRef, useState } from "react";
import {
  type Chat,
  type ChatMessage,
  ChatError,
  type Language,
  readChat,
  sendMessage,
  streamUrl,
} from "./api";

export type Connection = "connecting" | "live" | "polling" | "reconnecting";

export interface Pending {
  key: number;
  text: string;
  failed: boolean;
  /** The last message id when it was sent: the real copy will be newer. */
  afterId: number;
}

export interface ChatState {
  chat: Omit<Chat, "messages"> | null;
  messages: ChatMessage[];
  pending: Pending[];
  connection: Connection;
  waiting: boolean;
  error: "not_found" | "failed" | null;
}

/** Stream errors in a row before giving up on SSE and polling instead. */
export const MAX_STREAM_ERRORS = 3;
export const POLL_MS = 3000;

type EventSourceFactory = ((url: string) => EventSource) | null;

const defaultFactory: EventSourceFactory =
  typeof EventSource === "undefined" ? null : (url) => new EventSource(url);

/** New messages merged in by id: no duplicates, always in order. */
export function mergeMessages(current: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  if (incoming.length === 0) return current;
  const byId = new Map(current.map((message) => [message.id, message]));
  for (const message of incoming) byId.set(message.id, message);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** Pending messages whose real copy hasn't arrived yet. */
export function stillPending(pending: Pending[], messages: ChatMessage[]): Pending[] {
  return pending.filter(
    (item) =>
      !messages.some(
        (message) =>
          message.sender === "customer" && message.id > item.afterId && message.text === item.text,
      ),
  );
}

export function useChat(
  token: string,
  lang: Language | null,
  makeEventSource: EventSourceFactory = defaultFactory,
) {
  const [state, setState] = useState<ChatState>({
    chat: null,
    messages: [],
    pending: [],
    connection: "connecting",
    waiting: false,
    error: null,
  });
  const lastId = useRef(0);
  const nextKey = useRef(1);

  const apply = useCallback((chat: Chat) => {
    const { messages, ...meta } = chat;
    setState((previous) => {
      const merged = mergeMessages(previous.messages, messages);
      lastId.current = merged.at(-1)?.id ?? lastId.current;
      return {
        ...previous,
        chat: meta,
        messages: merged,
        pending: stillPending(previous.pending, merged),
        error: null,
      };
    });
  }, []);

  // Load, then follow: SSE first, polling if the stream keeps failing.
  useEffect(() => {
    let closed = false;
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let errors = 0;
    const setConnection = (connection: Connection) =>
      setState((previous) => ({ ...previous, connection }));

    const poll = () => {
      setConnection("polling");
      timer = setInterval(() => {
        readChat(token, lastId.current, lang).then(apply, () => undefined);
      }, POLL_MS);
    };

    const follow = () => {
      if (makeEventSource === null) return poll();
      source = makeEventSource(streamUrl(token, lastId.current, lang));
      source.addEventListener("open", () => {
        errors = 0;
        setConnection("live");
      });
      source.addEventListener("update", (event) => {
        errors = 0;
        apply(JSON.parse((event as MessageEvent<string>).data) as Chat);
      });
      source.addEventListener("error", () => {
        errors += 1;
        if (errors >= MAX_STREAM_ERRORS) {
          source?.close();
          source = null;
          poll();
        } else {
          setConnection("reconnecting"); // EventSource retries by itself, from the last id
        }
      });
    };

    readChat(token, lastId.current, lang)
      .then((chat) => {
        if (closed) return;
        apply(chat);
        follow();
      })
      .catch((error: unknown) => {
        if (closed) return;
        const notFound = error instanceof ChatError && error.status === 404;
        setState((previous) => ({ ...previous, error: notFound ? "not_found" : "failed" }));
      });

    return () => {
      closed = true;
      source?.close();
      if (timer) clearInterval(timer);
    };
  }, [token, lang, apply, makeEventSource]);

  const deliver = useCallback(
    async (item: Pending) => {
      setState((previous) => ({ ...previous, waiting: true }));
      try {
        apply(await sendMessage(token, item.text, lastId.current, lang));
        setState((previous) => ({
          ...previous,
          waiting: false,
          pending: previous.pending.filter((p) => p.key !== item.key),
        }));
      } catch {
        setState((previous) => ({
          ...previous,
          waiting: false,
          pending: previous.pending.map((p) => (p.key === item.key ? { ...p, failed: true } : p)),
        }));
      }
    },
    [token, lang, apply],
  );

  /** Shown at once; the server's copy replaces it when it arrives. */
  const send = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      const item: Pending = {
        key: nextKey.current++,
        text: trimmed,
        failed: false,
        afterId: lastId.current,
      };
      setState((previous) => ({ ...previous, pending: [...previous.pending, item] }));
      void deliver(item);
    },
    [deliver],
  );

  const retry = useCallback(
    (item: Pending) => {
      setState((previous) => ({
        ...previous,
        pending: previous.pending.map((p) => (p.key === item.key ? { ...p, failed: false } : p)),
      }));
      void deliver({ ...item, failed: false });
    },
    [deliver],
  );

  return { ...state, send, retry };
}
