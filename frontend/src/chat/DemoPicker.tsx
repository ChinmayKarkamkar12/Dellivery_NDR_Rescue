import { useState } from "react";
import { navigate } from "../lib/router";
import { type Language, startDemo } from "./api";
import { PhoneFrame } from "./ChatPage";
import { LANGUAGE_NAMES } from "./i18n";

export const SCENARIOS = [
  ["CUSTOMER_NOT_REACHABLE", "Courier couldn't reach the customer"],
  ["FUTURE_DELIVERY_REQUESTED", "Customer asked for another day"],
  ["ADDRESS_ISSUE", "Address problem"],
  ["COD_NOT_READY", "Cash wasn't ready"],
  ["CUSTOMER_REFUSED", "Customer refused the parcel"],
] as const;

/** Start a demo chat: a fresh failed delivery on the TMS sandbox, in the chosen language. */
export function DemoPicker() {
  const [reason, setReason] = useState<string>(SCENARIOS[0][0]);
  const [language, setLanguage] = useState<Language>("en");
  const [state, setState] = useState<"idle" | "starting" | "failed">("idle");

  const start = async () => {
    setState("starting");
    try {
      navigate(`/chat/${await startDemo(reason, language)}`);
    } catch {
      setState("failed");
    }
  };

  return (
    <PhoneFrame>
      <header className="bg-primary px-4 py-3 text-white">
        <h1 className="text-lg font-semibold">Try the customer chat</h1>
        <p className="text-sm text-white/80">A demo channel. No real customer is contacted.</p>
      </header>
      <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-4">
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 font-semibold">What went wrong with the delivery?</legend>
          {SCENARIOS.map(([code, label]) => (
            <label
              key={code}
              className="flex min-h-11 cursor-pointer items-center gap-3 rounded-[var(--radius-card)] border border-slate-200 bg-white px-3 has-[:checked]:border-primary has-[:checked]:bg-primary-soft dark:border-slate-800 dark:bg-slate-900 dark:has-[:checked]:bg-teal-950"
            >
              <input
                type="radio"
                name="reason"
                value={code}
                checked={reason === code}
                onChange={() => setReason(code)}
                className="accent-primary"
              />
              {label}
            </label>
          ))}
        </fieldset>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 font-semibold">Customer's language</legend>
          <div className="grid grid-cols-2 gap-2">
            {(Object.keys(LANGUAGE_NAMES) as Language[]).map((code) => (
              <label
                key={code}
                className="flex min-h-11 cursor-pointer items-center justify-center rounded-[var(--radius-card)] border border-slate-200 bg-white has-[:checked]:border-primary has-[:checked]:bg-primary-soft dark:border-slate-800 dark:bg-slate-900 dark:has-[:checked]:bg-teal-950"
              >
                <input
                  type="radio"
                  name="language"
                  value={code}
                  checked={language === code}
                  onChange={() => setLanguage(code)}
                  className="sr-only"
                />
                {LANGUAGE_NAMES[code]}
              </label>
            ))}
          </div>
        </fieldset>
        {state === "failed" && (
          <p role="alert" className="text-danger">
            Couldn't start a demo chat. Please try again in a minute.
          </p>
        )}
      </div>
      <div className="border-t border-slate-200 p-3 dark:border-slate-800">
        <button
          type="button"
          onClick={start}
          disabled={state === "starting"}
          className="min-h-12 w-full rounded-full bg-primary font-semibold text-white hover:bg-primary-strong disabled:opacity-60"
        >
          {state === "starting" ? "Starting…" : "Start the chat"}
        </button>
      </div>
    </PhoneFrame>
  );
}
