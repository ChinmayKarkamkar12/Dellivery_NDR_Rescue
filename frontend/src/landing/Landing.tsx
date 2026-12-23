import { type MouseEvent, type ReactNode, useEffect, useState } from "react";
import type { Language } from "../chat/api";
import { HTML_LANG, LANGUAGE_NAMES } from "../chat/i18n";
import { navigate } from "../lib/router";
import { type Line, SAMPLE, sampleChat, sampleDay } from "./sample";

const REPO = "https://github.com/ChinmayKarkamkar12/Dellivery_NDR_Rescue";
const STEP_MS = 1100;

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function go(path: string) {
  return (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    navigate(path);
    window.scrollTo(0, 0);
  };
}

/** How many lines of the sample are showing: one more every STEP_MS, all at once when the
 * visitor prefers less motion. Restarts when `key` changes. */
function useReveal(total: number, key: string): number {
  const [shown, setShown] = useState(() => (prefersReducedMotion() ? total : 0));
  useEffect(() => {
    if (prefersReducedMotion()) {
      setShown(total);
      return;
    }
    setShown(0);
    let count = 0;
    const timer = window.setInterval(() => {
      count += 1;
      setShown(count);
      if (count >= total) window.clearInterval(timer);
    }, STEP_MS);
    return () => window.clearInterval(timer);
  }, [total, key]);
  return shown;
}

export function Landing({ today = new Date() }: { today?: Date }) {
  return (
    <div className="min-h-full bg-paper text-ink dark:bg-slate-950 dark:text-slate-100">
      <TopBar />
      <main>
        <Hero today={today} />
        <HowItWorks />
        <WhenThingsGoWrong />
        <TryIt />
      </main>
      <Footer />
    </div>
  );
}

function TopBar() {
  return (
    <header className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-5 py-5 sm:px-8">
      <a href="/" className="flex items-center gap-2 font-bold tracking-tight" onClick={go("/")}>
        <Mark />
        NDR Rescue
      </a>
      <nav aria-label="Main" className="flex items-center gap-5 text-sm font-medium">
        <a href="#try" className="hidden text-slate-600 hover:text-ink sm:inline dark:text-slate-300 dark:hover:text-white">
          For evaluators
        </a>
        <a href="/console" onClick={go("/console")} className="text-slate-600 hover:text-ink dark:text-slate-300 dark:hover:text-white">
          Ops console
        </a>
        <a href={REPO} className="text-slate-600 hover:text-ink dark:text-slate-300 dark:hover:text-white">
          Source
        </a>
      </nav>
    </header>
  );
}

/** A parcel with a return arrow: the product in one shape. */
function Mark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden className="size-7">
      <rect x="3" y="7" width="26" height="20" rx="3" className="fill-primary" />
      <rect x="13" y="7" width="6" height="7" className="fill-kraft" />
      <path d="M11 21h9a3 3 0 0 0 0-6h-4m0 0 2-2m-2 2 2 2" fill="none" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function Hero({ today }: { today: Date }) {
  return (
    <section className="mx-auto grid max-w-6xl items-center gap-12 px-5 pt-6 pb-20 sm:px-8 lg:grid-cols-[1.05fr_1fr] lg:gap-16 lg:pt-12 [&>*]:min-w-0">
      <div>
        <h1 className="max-w-[16ch] text-[clamp(2.4rem,5.6vw,4.25rem)] leading-[1.03] font-extrabold tracking-[-0.035em] text-balance">
          Failed COD deliveries, rescued in the customer's own language.
        </h1>
        <p className="mt-6 max-w-[54ch] text-lg leading-relaxed text-slate-700 dark:text-slate-300">
          When a cash-on-delivery parcel can't be delivered, NDR Rescue messages the customer, agrees a new day, address or
          payment, reads it back to them, and books it in your TMS. In English, Hindi, Hinglish and Tamil.
        </p>
        <p className="mt-4 max-w-[54ch] text-slate-600 dark:text-slate-400">
          About 18% of COD orders fail on the first attempt, and each parcel sent back to the seller costs ₹150–200.
        </p>
        <div className="mt-8 flex flex-wrap items-center gap-x-6 gap-y-4">
          <a
            href="/chat"
            onClick={go("/chat")}
            className="inline-flex min-h-12 items-center rounded-full bg-primary px-6 font-semibold text-white hover:bg-primary-strong"
          >
            Try the customer chat
          </a>
          <a href="#try" className="font-semibold text-primary underline-offset-4 hover:underline dark:text-teal-300">
            Call the eval hooks
          </a>
        </div>
      </div>
      <ParcelLabel today={today} />
    </section>
  );
}

function ParcelLabel({ today }: { today: Date }) {
  const [language, setLanguage] = useState<Language>("en");
  const lines = sampleChat(language, today);
  const shown = useReveal(lines.length, language);
  const booked = shown >= lines.length;
  const day = sampleDay(today, "en").label;

  return (
    <figure className="relative mx-auto w-full max-w-[29rem]">
      <div className="overflow-hidden rounded-md border border-slate-300 bg-white shadow-[0_1px_0_rgb(15_39_36/0.06),0_12px_32px_-12px_rgb(15_39_36/0.25)] dark:border-slate-700 dark:bg-slate-900">
        <div aria-hidden className="h-3 bg-kraft" />
        <div className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-1 border-b border-dashed border-slate-300 px-5 pt-4 pb-4 text-sm dark:border-slate-700">
          <span className="text-slate-500 dark:text-slate-400">Ship to</span>
          <span className="text-right text-slate-500 dark:text-slate-400">Collect</span>
          <span className="font-medium">R***** K., Chennai 600 0**</span>
          <span className="text-right text-lg leading-tight font-bold">COD {SAMPLE.amount}</span>
          <div className="col-span-2 mt-3 flex items-end gap-3">
            <span aria-hidden className="barcode h-9 flex-1" />
            <span className="font-mono text-xs tracking-wider text-slate-600 dark:text-slate-300">AWB {SAMPLE.awb}</span>
          </div>
        </div>

        <div role="tablist" aria-label="Language of the sample chat" className="flex gap-1 border-b border-slate-200 px-3 pt-2 dark:border-slate-800">
          {(Object.keys(LANGUAGE_NAMES) as Language[]).map((code) => (
            <button
              key={code}
              type="button"
              role="tab"
              aria-selected={language === code}
              onClick={() => setLanguage(code)}
              className="min-h-11 rounded-t-md border-b-2 border-transparent px-3 text-sm font-medium text-slate-500 hover:text-ink aria-selected:border-primary aria-selected:text-primary dark:text-slate-400 dark:hover:text-white dark:aria-selected:text-teal-300"
            >
              {LANGUAGE_NAMES[code]}
            </button>
          ))}
        </div>

        <ol
          aria-label="Sample conversation"
          lang={HTML_LANG[language]}
          className="flex flex-col gap-2 bg-slate-50 px-3 py-4 dark:bg-slate-950"
        >
          {/* Every line keeps its space from the start, so nothing jumps or gets cut off. */}
          {lines.map((line, index) => (
            <SampleBubble key={`${language}-${index}`} line={line} shown={index < shown} />
          ))}
        </ol>
      </div>

      <Stamp booked={booked}>
        {booked ? (
          <>
            Re-attempt booked
            <span className="block text-[0.7rem] font-semibold tracking-normal">{day}</span>
          </>
        ) : (
          <>
            Attempt 1 failed
            <span className="block text-[0.7rem] font-semibold tracking-normal">Customer not reachable</span>
          </>
        )}
      </Stamp>
      <figcaption className="sr-only">
        A sample parcel label. The bot messages the customer, reads back the new delivery time and books it.
      </figcaption>
    </figure>
  );
}

function Stamp({ booked, children }: { booked: boolean; children: ReactNode }) {
  return (
    <p
      key={booked ? "booked" : "failed"}
      aria-live="polite"
      className={`stamp absolute -top-5 right-3 rotate-[-7deg] rounded-md border-[3px] bg-white/90 px-3 py-1.5 text-center text-sm leading-tight font-extrabold tracking-wide backdrop-blur-sm sm:-right-6 dark:bg-slate-900/90 ${
        booked ? "border-primary text-primary dark:border-teal-300 dark:text-teal-300" : "border-accent text-amber-700 dark:text-accent"
      }`}
    >
      {children}
    </p>
  );
}

function SampleBubble({ line, shown }: { line: Line; shown: boolean }) {
  const bot = line.from === "bot";
  return (
    <li
      aria-hidden={!shown}
      className={`${shown ? "bubble-in" : "invisible"} max-w-[85%] rounded-2xl px-3 py-2 text-[0.94rem] leading-snug shadow-sm ${
        bot
          ? "self-start rounded-bl-sm bg-white dark:bg-slate-800"
          : "self-end rounded-br-sm bg-primary-soft text-ink dark:bg-teal-900 dark:text-slate-100"
      }`}
    >
      {line.text}
    </li>
  );
}

const STEPS = [
  ["A delivery fails", "The courier marks the parcel undelivered and the TMS reports it. The customer gets a message within a minute."],
  [
    "The customer replies",
    "In English, Hindi, Hinglish or Tamil, typed or tapped. They can pick a new day, fix the address, pay online instead, or send it back.",
  ],
  ["They confirm a read-back", "Nothing is booked until the customer says yes to a plain summary of the change."],
  [
    "The TMS is updated once",
    "The change is written through an outbox and read back, so a lost reply never books the courier twice.",
  ],
] as const;

function HowItWorks() {
  return (
    <section aria-labelledby="how" className="border-y border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8">
        <h2 id="how" className="text-2xl font-bold tracking-tight">
          From a failed attempt to a booked one
        </h2>
        {/* A courier tracking strip: the steps are a real sequence. */}
        <ol className="mt-10 grid gap-8 md:grid-cols-4 md:gap-6">
          {STEPS.map(([title, body], index) => (
            <li key={title} className="relative pl-8 md:pt-8 md:pl-0">
              <span
                aria-hidden
                className={`absolute top-1 left-0 size-4 rounded-full border-[3px] md:top-0 ${
                  index === STEPS.length - 1 ? "border-primary bg-primary" : "border-primary bg-white dark:bg-slate-900"
                }`}
              />
              {index < STEPS.length - 1 && (
                <span
                  aria-hidden
                  className="absolute top-6 bottom-[-2rem] left-[7px] w-0.5 bg-primary/30 md:top-[7px] md:right-[-1.5rem] md:bottom-auto md:left-6 md:h-0.5 md:w-auto"
                />
              )}
              <h3 className="font-semibold">{title}</h3>
              <p className="mt-1.5 text-slate-600 dark:text-slate-400">{body}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

const FAILURES = [
  [
    "The TMS is slow or down",
    "Calls stay under the TMS limit of 30 a minute per key, retry with backoff and stop when the TMS keeps failing. Changes wait in an outbox until it recovers, and the customer is told the truth meanwhile.",
  ],
  [
    "A reply from the TMS is lost",
    "Before retrying a change, the shipment is read back to see whether it already went through. On the sandbox, with half of all answers thrown away, every shipment still changed exactly once.",
  ],
  [
    "The customer says stop, or gets angry",
    "STOP opts the parcel out of all messages at once. Abuse gets a polite close and a person to contact. The bot never promises refunds, discounts or delivery times, and names, phone numbers and addresses are masked before any language model sees a message.",
  ],
] as const;

function WhenThingsGoWrong() {
  return (
    <section aria-labelledby="failure" className="mx-auto max-w-6xl px-5 py-16 sm:px-8">
      <h2 id="failure" className="text-2xl font-bold tracking-tight">
        When things go wrong
      </h2>
      <dl className="mt-8 divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-800 dark:border-slate-800">
        {FAILURES.map(([title, body]) => (
          <div key={title} className="grid gap-2 py-6 md:grid-cols-[18rem_1fr] md:gap-10">
            <dt className="font-semibold">{title}</dt>
            <dd className="max-w-[68ch] text-slate-600 dark:text-slate-400">{body}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function TryIt() {
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  return (
    <section id="try" aria-labelledby="try-title" className="scroll-mt-6 bg-ink text-slate-100 dark:bg-black">
      <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8">
        <h2 id="try-title" className="text-2xl font-bold tracking-tight text-white">
          Try it yourself
        </h2>
        <div className="mt-8 grid gap-10 lg:grid-cols-[1fr_1.4fr] [&>*]:min-w-0">
          <div className="space-y-6">
            <div>
              <h3 className="font-semibold text-white">Customer chat</h3>
              <p className="mt-1.5 text-slate-300">
                Pick what went wrong and the customer's language. A fresh failed delivery is created on the TMS sandbox, and you
                chat as the customer. No real customer is contacted.
              </p>
              <a href="/chat" onClick={go("/chat")} className="mt-3 inline-block font-semibold text-teal-300 underline-offset-4 hover:underline">
                Open the customer chat
              </a>
            </div>
            <div>
              <h3 className="font-semibold text-white">Ops console</h3>
              <p className="mt-1.5 text-slate-300">
                Watch conversations live, take one over, and see the pilot's numbers. It needs the ops login.
              </p>
              <a href="/console" onClick={go("/console")} className="mt-3 inline-block font-semibold text-teal-300 underline-offset-4 hover:underline">
                Sign in to the console
              </a>
            </div>
            <div>
              <h3 className="font-semibold text-white">Source and notes</h3>
              <ul className="mt-1.5 space-y-1 text-slate-300">
                <li>
                  <a href={REPO} className="text-teal-300 underline-offset-4 hover:underline">
                    Repository and README
                  </a>
                </li>
                <li>
                  <a href={`${REPO}/blob/main/docs/discovery.md`} className="text-teal-300 underline-offset-4 hover:underline">
                    What we learned from the pilot data
                  </a>
                </li>
              </ul>
            </div>
          </div>
          <div>
            <h3 className="font-semibold text-white">Eval hooks</h3>
            <p className="mt-1.5 text-slate-300">
              Start a conversation for any sandbox AWB, then send the customer's messages. A reply comes back only after any TMS
              change has been written.
            </p>
            <Code>{`curl -X POST ${origin}/api/eval/conversations \\
  -H 'content-type: application/json' \\
  -d '{"awb": "<AWB>", "tms_api_key": "<key>"}'`}</Code>
            <Code>{`curl -X POST ${origin}/api/eval/conversations/<id>/messages \\
  -H 'content-type: application/json' \\
  -d '{"text": "kal shaam 6 baje bhej do"}'`}</Code>
          </div>
        </div>
      </div>
    </section>
  );
}

function Code({ children }: { children: string }) {
  return (
    <pre className="mt-4 overflow-x-auto rounded-md border border-white/10 bg-white/5 p-4 font-mono text-[0.8rem] leading-relaxed text-teal-100">
      <code>{children}</code>
    </pre>
  );
}

type Status = "checking" | "ready" | "unavailable";

const STATUS_TEXT: Record<Status, string> = {
  checking: "Checking the service…",
  ready: "Service is up",
  unavailable: "Service is unavailable",
};

function Footer() {
  const [status, setStatus] = useState<Status>("checking");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/readyz", { signal: controller.signal })
      .then((response) => setStatus(response.ok ? "ready" : "unavailable"))
      .catch(() => {
        if (!controller.signal.aborted) setStatus("unavailable");
      });
    return () => controller.abort();
  }, []);
  const dot = { checking: "bg-slate-400", ready: "bg-rescued", unavailable: "bg-danger" }[status];
  return (
    <footer className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5 py-8 text-sm text-slate-600 sm:px-8 dark:text-slate-400">
      <p role="status" className="flex items-center gap-2">
        <span aria-hidden className={`size-2 rounded-full ${dot}`} />
        {STATUS_TEXT[status]}
      </p>
      <p>Sample data on this page is made up. Demo chats use the TMS sandbox.</p>
    </footer>
  );
}
