import type { ChatMessage, Chip, ConfirmCard as Card, Language } from "./api";
import { HTML_LANG, type Strings } from "./i18n";
import type { Pending } from "./useChat";

const time = (at: string) =>
  new Date(at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

type Ticks = "sending" | "sent" | "read" | "failed";

function TickMark({ ticks, strings }: { ticks: Ticks; strings: Strings }) {
  if (ticks === "failed") return <span className="font-semibold text-danger">!</span>;
  if (ticks === "sending")
    return (
      <span aria-label="sending" className="opacity-60">
        ◷
      </span>
    );
  return (
    <span
      aria-label={ticks}
      className={ticks === "read" ? "text-primary dark:text-teal-300" : "opacity-60"}
      title={strings.send}
    >
      {ticks === "read" ? "✓✓" : "✓"}
    </span>
  );
}

export function Bubble({
  message,
  read,
  language,
  strings,
}: {
  message: ChatMessage;
  read: boolean;
  language: Language;
  strings: Strings;
}) {
  const mine = message.sender === "customer";
  return (
    <li className={`bubble-in flex ${mine ? "justify-end" : "justify-start"}`}>
      <div
        lang={HTML_LANG[language]}
        className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-base shadow-sm ${
          mine
            ? "rounded-br-sm bg-primary-soft text-slate-900 dark:bg-teal-900 dark:text-teal-50"
            : "rounded-bl-sm border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900"
        }`}
      >
        {message.sender === "human" && (
          <p className="mb-0.5 text-xs font-semibold text-primary dark:text-teal-300">Support</p>
        )}
        <p className="whitespace-pre-wrap break-words">{message.text}</p>
        <p className="mt-0.5 flex items-center justify-end gap-1 text-xs text-slate-500 dark:text-slate-400">
          <time dateTime={message.at}>{time(message.at)}</time>
          {mine && <TickMark ticks={read ? "read" : "sent"} strings={strings} />}
        </p>
      </div>
    </li>
  );
}

export function PendingBubble({
  item,
  strings,
  onRetry,
}: {
  item: Pending;
  strings: Strings;
  onRetry: (item: Pending) => void;
}) {
  return (
    <li className="bubble-in flex justify-end">
      <button
        type="button"
        disabled={!item.failed}
        onClick={() => onRetry(item)}
        className="max-w-[85%] rounded-2xl rounded-br-sm bg-primary-soft px-3.5 py-2 text-left text-base opacity-80 shadow-sm disabled:cursor-default dark:bg-teal-900"
      >
        <span className="whitespace-pre-wrap break-words">{item.text}</span>
        <span className="mt-0.5 flex items-center justify-end gap-1 text-xs text-slate-500">
          {item.failed && <span className="text-danger">{strings.failed}</span>}
          <TickMark ticks={item.failed ? "failed" : "sending"} strings={strings} />
        </span>
      </button>
    </li>
  );
}

export function TypingIndicator({ strings }: { strings: Strings }) {
  return (
    <li className="flex justify-start" role="status" aria-label={strings.typing}>
      <div className="flex gap-1 rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        {[0, 150, 300].map((delay) => (
          <span
            key={delay}
            className="h-2 w-2 animate-bounce rounded-full bg-slate-400 motion-reduce:animate-none"
            style={{ animationDelay: `${delay}ms` }}
          />
        ))}
      </div>
    </li>
  );
}

export function QuickReplies({
  chips,
  disabled,
  onPick,
  language,
}: {
  chips: Chip[];
  disabled: boolean;
  onPick: (text: string) => void;
  language: Language;
}) {
  if (chips.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2 px-3 pb-2" lang={HTML_LANG[language]}>
      {chips.map((chip) => (
        <button
          key={chip.text}
          type="button"
          disabled={disabled}
          aria-label={chip.text}
          onClick={() => onPick(chip.text)}
          className="min-h-11 rounded-full border border-primary/40 bg-white px-4 text-base font-medium text-primary transition-colors hover:bg-primary-soft disabled:opacity-50 dark:bg-slate-900 dark:text-teal-300"
        >
          {chip.label}
        </button>
      ))}
    </div>
  );
}

export function ConfirmCard({
  card,
  strings,
  yes,
  no,
  disabled,
  onPick,
  language,
}: {
  card: Card;
  strings: Strings;
  yes: Chip | undefined;
  no: Chip | undefined;
  disabled: boolean;
  onPick: (text: string) => void;
  language: Language;
}) {
  const action = strings.actions[card.action as keyof Strings["actions"]] ?? card.action;
  const rows: [string, string | null][] = [
    [strings.day, card.day],
    [strings.slot, card.slot],
    [strings.address, card.line1],
    [strings.landmark, card.landmark],
    [strings.pincode, card.pincode],
  ];
  return (
    <section
      aria-label={action}
      lang={HTML_LANG[language]}
      className="bubble-in mx-3 mb-2 rounded-[var(--radius-card)] border border-primary/30 bg-white p-3 shadow-sm dark:bg-slate-900"
    >
      <h2 className="mb-2 font-semibold text-primary dark:text-teal-300">{action}</h2>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-base">
        {rows
          .filter(([, value]) => value)
          .map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-slate-500 dark:text-slate-400">{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
      </dl>
      <div className="mt-3 flex gap-2">
        {yes && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => onPick(yes.text)}
            className="min-h-11 flex-1 rounded-lg bg-primary px-4 font-semibold text-white hover:bg-primary-strong disabled:opacity-50"
          >
            {strings.confirm}
          </button>
        )}
        {no && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => onPick(no.text)}
            className="min-h-11 rounded-lg border border-slate-300 px-4 text-slate-700 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200"
          >
            {strings.change}
          </button>
        )}
      </div>
    </section>
  );
}
