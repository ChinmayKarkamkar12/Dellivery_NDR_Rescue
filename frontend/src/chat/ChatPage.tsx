import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import type { Language } from "./api";
import { HTML_LANG, LANGUAGE_NAMES, STRINGS } from "./i18n";
import { Bubble, ConfirmCard, PendingBubble, QuickReplies, TypingIndicator } from "./parts";
import { useChat } from "./useChat";
import { VoiceCall } from "./VoiceCall";

/** A phone-sized column: the whole screen on a phone, a framed phone on a desktop. */
export function PhoneFrame({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-full items-stretch justify-center md:items-center md:py-6">
      <div className="flex h-full w-full flex-col overflow-hidden bg-slate-50 md:h-[min(820px,100%)] md:max-w-[400px] md:rounded-[2rem] md:border-8 md:border-slate-800 md:shadow-xl dark:bg-slate-950">
        {children}
      </div>
    </div>
  );
}

export function LanguageSwitch({
  value,
  onChange,
  label,
}: {
  value: Language;
  onChange: (language: Language) => void;
  label: string;
}) {
  return (
    <label className="relative flex shrink-0 items-center text-sm">
      <span className="sr-only">{label}</span>
      {/* appearance-none: Safari otherwise draws its own white control, unreadable here */}
      <select
        value={value}
        onChange={(event) => onChange(event.target.value as Language)}
        className="min-h-11 appearance-none rounded-md border border-white/30 bg-primary-strong py-1 pr-7 pl-2 text-white"
      >
        {(Object.keys(LANGUAGE_NAMES) as Language[]).map((language) => (
          <option key={language} value={language}>
            {LANGUAGE_NAMES[language]}
          </option>
        ))}
      </select>
      <span aria-hidden className="pointer-events-none absolute right-2 text-white/80">
        ▾
      </span>
    </label>
  );
}

export function ChatPage({ token }: { token: string }) {
  const [lang, setLang] = useState<Language | null>(null);
  const { chat, messages, pending, waiting, connection, error, send, retry } = useChat(token, lang);
  const [draft, setDraft] = useState("");
  const [calling, setCalling] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const language: Language = lang ?? chat?.language ?? "en";
  const strings = STRINGS[language];

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, pending.length, waiting, chat?.confirm]);

  if (error === "not_found" || error === "failed") {
    return (
      <PhoneFrame>
        <p role="alert" className="m-auto p-6 text-center text-slate-600">
          {error === "not_found" ? strings.notFound : strings.error}
        </p>
      </PhoneFrame>
    );
  }

  const busy = waiting || pending.some((item) => !item.failed);
  const lastBotOrHuman = messages.findLast((message) => message.sender !== "customer")?.id ?? 0;
  const chips = chat?.quick_replies ?? [];
  const confirming = chat?.confirm != null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!draft.trim()) return;
    send(draft);
    setDraft("");
  };

  return (
    <PhoneFrame>
      <header className="flex items-center gap-3 bg-primary px-3 py-2.5 text-white">
        <div
          aria-hidden
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/15 text-lg font-semibold"
        >
          {chat?.brand.slice(0, 1) ?? "·"}
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-semibold leading-tight">{chat?.brand ?? "…"}</h1>
          {/* Wraps instead of cutting off: Tamil labels are long. */}
          <p className="flex flex-wrap items-center gap-x-2 text-sm text-white/80">
            <span lang={HTML_LANG[language]}>
              {strings.assistant}
              {connection === "reconnecting" && ` · ${strings.reconnecting}`}
            </span>
            {chat && (
              <span className="rounded-full bg-white/15 px-2 font-mono text-xs">{chat.awb}</span>
            )}
          </p>
        </div>
        <LanguageSwitch value={language} onChange={setLang} label={strings.language} />
      </header>
      <p
        className="bg-amber-50 px-3 py-1.5 text-center text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-200"
        lang={HTML_LANG[language]}
      >
        {strings.demoNote}
      </p>

      <ul
        aria-live="polite"
        aria-label="Messages"
        className="flex flex-1 flex-col gap-2 overflow-y-auto px-3 py-3"
      >
        {!chat && (
          <li className="m-auto text-slate-500" role="status">
            {strings.loading}
          </li>
        )}
        {messages.map((message) => (
          <Bubble
            key={message.id}
            message={message}
            read={message.id < lastBotOrHuman}
            language={language}
            strings={strings}
          />
        ))}
        {pending.map((item) => (
          <PendingBubble key={item.key} item={item} strings={strings} onRetry={retry} />
        ))}
        {(busy || chat?.typing) && <TypingIndicator strings={strings} />}
        <div ref={end} />
      </ul>

      {chat?.confirm && !busy && (
        <ConfirmCard
          card={chat.confirm}
          strings={strings}
          yes={chips[0]}
          no={chips[1]}
          disabled={busy}
          onPick={send}
          language={language}
        />
      )}
      {!confirming && !busy && !calling && (
        <QuickReplies chips={chips} disabled={busy} onPick={send} language={language} />
      )}

      {chat && !chat.ended && (
        <VoiceCall
          messages={messages}
          chips={chips}
          language={language}
          disabled={busy}
          onPick={send}
          onCall={setCalling}
        />
      )}

      {chat?.ended ? (
        <p className="border-t border-slate-200 p-4 text-center text-slate-500 dark:border-slate-800">
          {strings.ended}
        </p>
      ) : (
        <form
          onSubmit={submit}
          className="flex items-end gap-2 border-t border-slate-200 bg-white p-2 dark:border-slate-800 dark:bg-slate-900"
        >
          <label className="sr-only" htmlFor="composer">
            {strings.placeholder}
          </label>
          <textarea
            id="composer"
            rows={1}
            value={draft}
            lang={HTML_LANG[language]}
            placeholder={strings.placeholder}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) submit(event);
            }}
            className="max-h-32 min-h-11 flex-1 resize-none rounded-2xl border border-slate-300 bg-slate-50 px-4 py-2.5 text-base outline-none focus:border-primary dark:border-slate-700 dark:bg-slate-950"
          />
          <button
            type="submit"
            disabled={!draft.trim()}
            className="min-h-11 rounded-full bg-primary px-5 font-semibold text-white hover:bg-primary-strong disabled:opacity-40"
          >
            {strings.send}
          </button>
        </form>
      )}
    </PhoneFrame>
  );
}
