import { type ReactNode, useCallback, useEffect, useState } from "react";
import { STATES } from "./format";

export const card =
  "rounded-[var(--radius-card)] border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900";
export const field =
  "min-h-10 rounded-lg border border-slate-300 bg-white px-3 text-sm dark:border-slate-700 dark:bg-slate-950";
export const primaryButton =
  "min-h-10 rounded-lg bg-primary px-4 text-sm font-semibold text-white hover:bg-primary-strong disabled:opacity-50";
export const plainButton =
  "min-h-10 rounded-lg border border-slate-300 px-4 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
export const muted = "text-slate-500 dark:text-slate-400";

/** Loads on mount, whenever `load` changes, and every `everyMs`. Old data stays on screen
 * while it refreshes, and when a refresh fails. */
export function useResource<T>(load: () => Promise<T>, everyMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(
    () =>
      load().then(
        (value) => {
          setData(value);
          setError(null);
        },
        (problem: unknown) => setError(problem instanceof Error ? problem.message : "Failed"),
      ),
    [load],
  );

  useEffect(() => {
    void reload();
    if (!everyMs) return;
    const timer = setInterval(() => void reload(), everyMs);
    return () => clearInterval(timer);
  }, [reload, everyMs]);

  return { data, error, reload, setData };
}

export function Status({ state }: { state: string }) {
  const [label, dot] = STATES[state] ?? [state, "bg-quiet"];
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span aria-hidden className={`h-2.5 w-2.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

export function NeedsHuman() {
  return (
    <span className="rounded-full bg-accent px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-slate-900">
      Needs human
    </span>
  );
}

export function Notice({ children, retry }: { children: ReactNode; retry?: () => void }) {
  return (
    <div role="status" className={`p-8 text-center text-sm ${muted}`}>
      <p>{children}</p>
      {retry && (
        <button type="button" className={`${plainButton} mt-3`} onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}

/** A tile: the number, what it is, and how it is counted. */
export function Stat({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className={`${card} px-4 py-3`} title={hint}>
      <dt className={`text-xs ${muted}`}>{label}</dt>
      <dd className="text-2xl font-semibold tabular-nums">{value}</dd>
      <dd className={`text-xs ${muted}`}>{hint}</dd>
    </div>
  );
}
