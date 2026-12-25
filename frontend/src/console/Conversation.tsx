import { type FormEvent, useCallback, useEffect, useState } from "react";
import { navigate } from "../lib/router";
import { type Detail, type Message, type Revealed, call } from "./api";
import { LANGUAGES, REASONS, describe, rupees, when } from "./format";
import {
  NeedsHuman,
  Notice,
  Status,
  card,
  field,
  muted,
  plainButton,
  primaryButton,
  useResource,
} from "./ui";

const SENDERS = { customer: "Customer", bot: "Bot", human: "Support" };

function Chat({ messages }: { messages: Message[] }) {
  if (messages.length === 0) return <Notice>No messages yet.</Notice>;
  return (
    <ul aria-label="Messages" className="flex flex-col gap-2 p-3">
      {messages.map((message) => {
        const theirs = message.sender === "customer";
        return (
          <li key={message.id} className={`flex ${theirs ? "justify-start" : "justify-end"}`}>
            <div
              className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-sm ${
                theirs
                  ? "rounded-bl-sm bg-slate-100 dark:bg-slate-800"
                  : message.sender === "human"
                    ? "rounded-br-sm border border-accent bg-amber-50 dark:bg-amber-950"
                    : "rounded-br-sm bg-primary-soft dark:bg-teal-900"
              }`}
            >
              <p className={`text-xs font-semibold ${muted}`}>
                {SENDERS[message.sender]} · {when(message.at)}
              </p>
              <p className="break-words whitespace-pre-wrap">{message.text}</p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

const CALL_RESULTS: Record<string, string> = {
  called: "Calling now",
  already_called: "This conversation has already been called",
  daily_limit: "Today's call limit is used up",
  not_allowed: "Can't call: opted out, taken over, or nothing left to ask",
  failed: "The call could not be placed (see the timeline)",
};

export function Timeline({ events }: { events: Detail["timeline"] }) {
  return (
    <ol aria-label="Timeline" className="flex flex-col">
      {events.map((event) => {
        const { title, detail, attention } = describe(event.type, event.data);
        return (
          <li key={event.id} className="flex gap-3 pb-3">
            <span
              aria-hidden
              className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${
                attention ? "bg-accent" : event.type.startsWith("tms") ? "bg-primary" : "bg-slate-300 dark:bg-slate-600"
              }`}
            />
            <div className="min-w-0 text-sm">
              <p className={attention ? "font-semibold" : ""}>{title}</p>
              {detail && <p className={`break-words ${muted}`}>{detail}</p>}
              <p className={`text-xs ${muted}`}>{when(event.at)}</p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function Conversation({ id }: { id: string }) {
  const load = useCallback(() => call<Detail>(`/conversations/${id}`), [id]);
  const { data, error, reload, setData } = useResource(load, 2000);
  const [revealed, setRevealed] = useState<Revealed | null>(null);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const paused = data?.bot_paused ?? false;
  const [called, setCalled] = useState<string | null>(null);

  async function ring() {
    setBusy(true);
    setCalled(null);
    try {
      const { result } = await call<{ result: string }>(`/conversations/${id}/call`, {});
      setCalled(CALL_RESULTS[result] ?? result);
      void reload();
    } catch (failure) {
      setCalled(failure instanceof Error ? failure.message : "Failed");
    } finally {
      setBusy(false);
    }
  }

  const act = useCallback(
    async (path: string, body: unknown = {}) => {
      setBusy(true);
      setProblem(null);
      try {
        setData(await call<Detail>(`/conversations/${id}/${path}`, body));
        return true;
      } catch (failure) {
        setProblem(failure instanceof Error ? failure.message : "Failed");
        void reload();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [id, setData, reload],
  );

  // New messages since the reveal have no real copy yet, so fetch it again.
  const count = data?.messages.length ?? 0;
  const stale = revealed !== null && count > revealed.messages.length;
  const reveal = useCallback(
    () =>
      call<Revealed>(`/conversations/${id}/reveal`, {}).then(setRevealed, (failure: Error) =>
        setProblem(failure.message),
      ),
    [id],
  );
  useEffect(() => {
    if (stale) void reveal();
  }, [stale, reveal]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if ((event.target as HTMLElement).closest("input, textarea, select")) return;
      if (event.key === "t" && data && !data.bot_paused) void act("takeover");
      if (event.key === "Escape") navigate("/console");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [data, act]);

  if (!data)
    return (
      <Notice retry={error ? () => void reload() : undefined}>
        {error ? `Could not load this conversation: ${error}` : "Loading…"}
      </Notice>
    );

  const shipment = data.shipment;
  const send = (event: FormEvent) => {
    event.preventDefault();
    if (!draft.trim()) return;
    void act("reply", { text: draft }).then((sent) => sent && setDraft(""));
  };
  const rows: [string, string][] = [
    ["Customer", revealed?.customer_name ?? shipment.customer_name],
    ["Phone", revealed?.phone ?? shipment.phone],
    ["Address", revealed?.address ?? shipment.address],
    ["Cash to collect", rupees(shipment.cod_amount_paise / 100)],
    ["Payment", shipment.payment_mode],
    ["Items", shipment.items.join(", ")],
    ["Failed attempt", `${shipment.attempt_no}, ${when(shipment.attempted_at)}`],
    ["Courier said", shipment.courier_remark],
    ["TMS status", shipment.tms_status ?? "not read yet"],
  ];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={plainButton} onClick={() => navigate("/console")}>
          ← All conversations
        </button>
        <h1 className="font-mono text-xl font-semibold">{shipment.awb}</h1>
        <span className="text-sm">{shipment.brand}</span>
        <span className={`text-sm ${muted}`}>
          {REASONS[shipment.reason_code]} · {data.language ? LANGUAGES[data.language] : "–"}
        </span>
        <span className="text-sm">
          <Status state={data.state} />
        </span>
        {data.needs_human && <NeedsHuman />}
        {shipment.opted_out && <span className="text-sm font-semibold">Opted out</span>}
        {data.can_call && (
          <button type="button" className={plainButton} disabled={busy} onClick={() => void ring()}>
            📞 Call the demo phone
          </button>
        )}
        {called && (
          <span role="status" className="text-sm">
            {called}
          </span>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <section className={`${card} flex max-h-[75vh] min-h-96 flex-col overflow-hidden`}>
          <div className="flex-1 overflow-y-auto">
            <Chat messages={revealed?.messages ?? data.messages} />
          </div>
          {problem && (
            <p role="alert" className="px-3 py-2 text-sm font-medium text-danger">
              {problem}
            </p>
          )}
          {paused ? (
            <div className="border-t-2 border-accent bg-amber-50 p-3 dark:bg-amber-950">
              <p className="mb-2 text-sm font-semibold">You are replying, the bot is paused</p>
              <form onSubmit={send} className="flex gap-2">
                <textarea
                  aria-label="Reply to the customer"
                  rows={2}
                  className={`${field} flex-1 resize-none py-2`}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) send(event);
                  }}
                />
                <button type="submit" className={primaryButton} disabled={busy || !draft.trim()}>
                  Send
                </button>
              </form>
              <button
                type="button"
                className={`${plainButton} mt-2`}
                disabled={busy}
                onClick={() => void act("handback")}
              >
                Hand back to bot
              </button>
            </div>
          ) : (
            <div className="border-t border-slate-200 p-3 dark:border-slate-800">
              <button
                type="button"
                className={`${primaryButton} w-full`}
                disabled={busy}
                onClick={() => void act("takeover")}
              >
                Take over (t)
              </button>
            </div>
          )}
        </section>

        <div className="flex flex-col gap-4 lg:max-h-[75vh] lg:overflow-y-auto">
          <section className={`${card} p-4`} aria-label="Shipment">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="font-semibold">Shipment</h2>
              {revealed ? (
                <button type="button" className={plainButton} onClick={() => setRevealed(null)}>
                  Hide
                </button>
              ) : (
                <button type="button" className={plainButton} onClick={() => void reveal()}>
                  Reveal (logged)
                </button>
              )}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
              {rows.map(([label, value]) => (
                <div key={label} className="contents">
                  <dt className={muted}>{label}</dt>
                  <dd className="break-words">{value}</dd>
                </div>
              ))}
            </dl>
          </section>
          <section className={`${card} p-4`}>
            <h2 className="mb-3 font-semibold">Timeline</h2>
            <Timeline events={data.timeline} />
          </section>
        </div>
      </div>
    </div>
  );
}
