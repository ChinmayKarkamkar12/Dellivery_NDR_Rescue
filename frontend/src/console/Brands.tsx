import { type FormEvent, useCallback, useState } from "react";
import { type Brand, type BrandChange, call } from "./api";
import { when } from "./format";
import { Notice, card, field, muted, plainButton, primaryButton, useResource } from "./ui";

const LANGUAGES: [string, string][] = [
  ["en", "English"],
  ["hi", "Hindi"],
  ["hinglish", "Hinglish"],
  ["ta", "Tamil"],
];
const OPTIONAL: [string, string][] = [
  ["prepaid", "Paying online instead of cash"],
  ["rto", "Returning the order"],
];
const SETTINGS: Record<string, string> = {
  display_name: "Name in messages",
  tone: "Tone",
  optional_actions: "Choices",
  languages: "Languages",
  max_reattempt_days: "Days ahead",
  reminder_delay_s: "Reminder after (seconds)",
};

/** "Tone: friendly → formal", one part for each setting that changed. */
function changed({ before, after }: BrandChange): string {
  return Object.keys(SETTINGS)
    .filter((key) => JSON.stringify(before[key]) !== JSON.stringify(after[key]))
    .map((key) => `${SETTINGS[key]}: ${show(before[key])} → ${show(after[key])}`)
    .join("; ");
}

// The stored codes, in words.
const WORDS: Record<string, string> = Object.fromEntries([
  ...LANGUAGES,
  ["prepaid", "paying online"],
  ["rto", "returns"],
]);

function show(value: unknown): string {
  if (Array.isArray(value)) return value.map((one) => WORDS[String(one)] ?? one).join(", ") || "none";
  return value === null ? "default" : String(value);
}

function History({ id }: { id: number }) {
  const load = useCallback(
    () => call<{ changes: BrandChange[] }>(`/brand-settings/${id}/changes`),
    [id],
  );
  const { data, error } = useResource(load);
  if (!data) return <p className={`text-xs ${muted}`}>{error ?? "Loading…"}</p>;
  if (data.changes.length === 0) return <p className={`text-xs ${muted}`}>No changes yet.</p>;
  return (
    <ul className={`flex flex-col gap-1 text-xs ${muted}`}>
      {data.changes.map((change) => (
        <li key={change.at}>
          {when(change.at)} by {change.by}. {changed(change)}
        </li>
      ))}
    </ul>
  );
}

function Editor({ brand, onSaved }: { brand: Brand; onSaved: () => void }) {
  const [draft, setDraft] = useState(brand);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Saving moves this on, so the history below is read again.
  const [version, setVersion] = useState(0);

  const set = (patch: Partial<Brand>) => {
    setDraft((old) => ({ ...old, ...patch }));
    setStatus(null);
  };
  const toggle = (list: string[], value: string) =>
    list.includes(value) ? list.filter((one) => one !== value) : [...list, value];

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    const { id, name: _name, ...settings } = draft;
    try {
      await call(`/brand-settings/${id}`, settings, "PUT");
      setStatus("Saved. It applies from the next message.");
      setVersion((old) => old + 1);
      onSaved();
    } catch (problem) {
      setStatus(problem instanceof Error ? problem.message : "Not saved");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} aria-label={brand.name} className={`${card} flex flex-col gap-4 p-4`}>
      <h2 className="font-semibold">{brand.name}</h2>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="flex flex-col gap-1 text-sm">
          Name in messages
          <input
            className={field}
            maxLength={60}
            placeholder={brand.name}
            value={draft.display_name ?? ""}
            onChange={(e) => set({ display_name: e.target.value || null })}
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Tone
          <select
            className={field}
            value={draft.tone}
            onChange={(e) => set({ tone: e.target.value })}
          >
            <option value="friendly">Friendly</option>
            <option value="formal">Formal</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Book up to
          <select
            className={field}
            value={draft.max_reattempt_days}
            onChange={(e) => set({ max_reattempt_days: Number(e.target.value) })}
          >
            {[1, 2, 3].map((days) => (
              <option key={days} value={days}>
                {days} {days === 1 ? "day" : "days"} ahead
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Remind after (seconds, blank for the default)
          <input
            className={field}
            type="number"
            min={60}
            max={86400}
            value={draft.reminder_delay_s ?? ""}
            onChange={(e) =>
              set({ reminder_delay_s: e.target.value ? Number(e.target.value) : null })
            }
          />
        </label>
      </div>
      <fieldset className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
        <legend className="mb-1 font-medium">Offer</legend>
        {OPTIONAL.map(([value, label]) => (
          <label key={value} className="flex min-h-10 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.optional_actions.includes(value)}
              onChange={() => set({ optional_actions: toggle(draft.optional_actions, value) })}
            />
            {label}
          </label>
        ))}
        <p className={`w-full text-xs ${muted}`}>
          A new delivery, an address fix and stopping messages are always offered.
        </p>
      </fieldset>
      <fieldset className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
        <legend className="mb-1 font-medium">Languages</legend>
        {LANGUAGES.map(([value, label]) => (
          <label key={value} className="flex min-h-10 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.languages.includes(value)}
              onChange={() => set({ languages: toggle(draft.languages, value) })}
            />
            {label}
          </label>
        ))}
        <p className={`w-full text-xs ${muted}`}>
          Keep English or Hindi: a language that is off falls back to one of them.
        </p>
      </fieldset>
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" className={primaryButton} disabled={busy}>
          Save
        </button>
        {status && (
          <p role="status" className="text-sm">
            {status}
          </p>
        )}
      </div>
      <History key={version} id={brand.id} />
    </form>
  );
}

export function Brands() {
  const load = useCallback(() => call<{ brands: Brand[] }>("/brand-settings"), []);
  const { data, error, reload } = useResource(load);
  const [chosen, setChosen] = useState<number | null>(null);
  if (!data)
    return (
      <Notice retry={error ? () => void reload() : undefined}>
        {error ? `Could not load brands: ${error}` : "Loading…"}
      </Notice>
    );
  const brand = data.brands.find((one) => one.id === chosen) ?? data.brands[0];
  if (!brand) return <Notice>No brands yet. They appear with their first NDR.</Notice>;
  return (
    <div className="flex max-w-3xl flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">Brands</h1>
        <label className="flex items-center gap-2 text-sm">
          Brand
          <select
            className={field}
            value={brand.id}
            onChange={(e) => setChosen(Number(e.target.value))}
          >
            {data.brands.map((one) => (
              <option key={one.id} value={one.id}>
                {one.name}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={plainButton} onClick={() => void reload()}>
          Refresh
        </button>
      </div>
      <Editor key={brand.id} brand={brand} onSaved={() => void reload()} />
    </div>
  );
}
