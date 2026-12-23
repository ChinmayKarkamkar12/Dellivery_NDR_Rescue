import { useCallback, useEffect, useRef, useState } from "react";
import { navigate } from "../lib/router";
import { type Filters, type Metrics, NO_FILTERS, type Page, type Row, call, query } from "./api";
import { LANGUAGES, REASONS, STATES, duration, percent, rupees, when } from "./format";
import { NeedsHuman, Notice, Stat, Status, field, muted, plainButton, useResource } from "./ui";

type SortKey = "awb" | "brand" | "reason_code" | "state" | "language" | "last_activity_at";
type Sort = { key: SortKey; descending: boolean };

const COLUMNS: [SortKey, string][] = [
  ["awb", "AWB"],
  ["brand", "Brand"],
  ["reason_code", "Reason"],
  ["state", "Status"],
  ["language", "Language"],
  ["last_activity_at", "Last activity"],
];

export function sortRows(rows: Row[], sort: Sort): Row[] {
  const value = (row: Row) => String(row[sort.key] ?? "");
  const sorted = [...rows].sort((a, b) => value(a).localeCompare(value(b)));
  return sort.descending ? sorted.reverse() : sorted;
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  return (
    <select
      aria-label={label}
      className={`${field} ${value ? "border-primary font-semibold" : ""}`}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">{label}: all</option>
      {options.map(([key, text]) => (
        <option key={key} value={key}>
          {text}
        </option>
      ))}
    </select>
  );
}

/** The first page, kept live over SSE. */
function useLivePage(filters: Filters) {
  const [page, setPage] = useState<Page | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [live, setLive] = useState(false);
  const search = query(filters);

  useEffect(() => {
    let closed = false;
    setFailed(null);
    call<Page>(`/conversations${search}`).then(
      (first) => !closed && setPage(first),
      (problem: Error) => !closed && setFailed(problem.message),
    );
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/console/conversations/stream${search}`);
    source.addEventListener("open", () => setLive(true));
    source.addEventListener("error", () => setLive(false));
    source.addEventListener("update", (event) => {
      setPage(JSON.parse((event as MessageEvent<string>).data) as Page);
      setFailed(null);
    });
    return () => {
      closed = true;
      source.close();
    };
  }, [search]);

  return { page, failed, live };
}

function Kpis({ filters }: { filters: Filters }) {
  // Only the filters that narrow a population: narrowing by status would distort the rate.
  const { brand, reason_code, language, since, until } = filters;
  const search = query({ brand, reason_code, language, since, until });
  const load = useCallback(() => call<Metrics>(`/metrics${search}`), [search]);
  const { data } = useResource(load, 5000);
  return (
    <dl className="grid grid-cols-2 gap-3 md:grid-cols-5" aria-label="Key numbers">
      <Stat label="Contacted" value={data ? String(data.contacted) : "–"} hint="got a message" />
      <Stat
        label="Resolved"
        value={data ? String(data.resolved) : "–"}
        hint="outcome written to the TMS"
      />
      <Stat
        label="Rescued"
        value={percent(data?.rescued_pct ?? null)}
        hint="delivery saved, of contacted"
      />
      <Stat
        label="Median time to resolve"
        value={duration(data?.median_resolve_s ?? null)}
        hint="from NDR to TMS write"
      />
      <Stat
        label="Estimated saved"
        value={data ? rupees(data.saved_low_inr) : "–"}
        hint={data ? `up to ${rupees(data.saved_high_inr)}, ₹150–200 each` : "₹150–200 each"}
      />
    </dl>
  );
}

export function Live() {
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [older, setOlder] = useState<{ search: string; rows: Row[]; next: Page | null }>({
    search: "",
    rows: [],
    next: null,
  });
  const [sort, setSort] = useState<Sort>({ key: "last_activity_at", descending: true });
  const [selected, setSelected] = useState(0);
  const searchBox = useRef<HTMLInputElement>(null);
  const { page, failed, live } = useLivePage(filters);
  const loadBrands = useCallback(() => call<{ brands: string[] }>("/brands"), []);
  const brands = useResource(loadBrands).data?.brands ?? [];

  const search = query(filters);
  const extra = older.search === search ? older.rows : [];
  const known = new Set(page?.rows.map((row) => row.id));
  const rows = sortRows([...(page?.rows ?? []), ...extra.filter((r) => !known.has(r.id))], sort);
  const cursor = older.search === search && older.next ? older.next : page;
  const set = (key: keyof Filters) => (value: string) => {
    setFilters((current) => ({ ...current, [key]: value }));
    setSelected(0);
  };

  const loadMore = () => {
    if (!cursor?.next_before || !cursor.next_before_id) return;
    const params = new URLSearchParams(search);
    params.set("before", cursor.next_before);
    params.set("before_id", cursor.next_before_id);
    void call<Page>(`/conversations?${params.toString()}`).then((next) =>
      setOlder({ search, rows: [...extra, ...next.rows], next }),
    );
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const typing = (event.target as HTMLElement).closest("input, textarea, select");
      if (typing) {
        if (event.key === "Escape") (typing as HTMLElement).blur();
        return;
      }
      if (event.key === "/") {
        event.preventDefault();
        searchBox.current?.focus();
      } else if (event.key === "j") {
        setSelected((index) => Math.min(index + 1, Math.max(rows.length - 1, 0)));
      } else if (event.key === "k") {
        setSelected((index) => Math.max(index - 1, 0));
      } else if (event.key === "Enter" && !(event.target as HTMLElement).closest("a, button")) {
        const row = rows[selected];
        if (row) navigate(`/console/c/${row.id}`);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rows, selected]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Live rescues</h1>
        <p className={`text-xs ${muted}`} role="status">
          {live ? "● Live" : "Connecting…"} · / search · j k move · Enter open
        </p>
      </div>
      <Kpis filters={filters} />

      <div className="flex flex-wrap gap-2">
        <input
          ref={searchBox}
          aria-label="Search by AWB"
          placeholder="Search AWB"
          className={`${field} w-44 font-mono`}
          value={filters.awb}
          onChange={(event) => set("awb")(event.target.value)}
        />
        <Choice
          label="Brand"
          value={filters.brand}
          options={brands.map((b) => [b, b])}
          onChange={set("brand")}
        />
        <Choice
          label="Reason"
          value={filters.reason_code}
          options={Object.entries(REASONS)}
          onChange={set("reason_code")}
        />
        <Choice
          label="Status"
          value={filters.state}
          options={Object.entries(STATES).map(([key, [text]]) => [key, text])}
          onChange={set("state")}
        />
        <Choice
          label="Language"
          value={filters.language}
          options={Object.entries(LANGUAGES).filter(([key]) => key !== "unknown")}
          onChange={set("language")}
        />
        <Choice
          label="Needs human"
          value={filters.needs_human}
          options={[
            ["true", "Yes"],
            ["false", "No"],
          ]}
          onChange={set("needs_human")}
        />
        <label className={`flex items-center gap-1 text-sm ${muted}`}>
          From
          <input
            type="date"
            className={field}
            value={filters.since}
            onChange={(event) => set("since")(event.target.value)}
          />
        </label>
        <label className={`flex items-center gap-1 text-sm ${muted}`}>
          To
          <input
            type="date"
            className={field}
            value={filters.until}
            onChange={(event) => set("until")(event.target.value)}
          />
        </label>
        {search && (
          <button type="button" className={plainButton} onClick={() => setFilters(NO_FILTERS)}>
            Clear filters
          </button>
        )}
      </div>

      <div className="relative overflow-x-auto rounded-[var(--radius-card)] border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        {failed ? (
          <Notice>Could not load conversations: {failed}</Notice>
        ) : !page ? (
          <Notice>Loading conversations…</Notice>
        ) : rows.length === 0 ? (
          <Notice>
            {search ? "Nothing matches these filters." : "No conversations yet."}
          </Notice>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className={`text-xs ${muted}`}>
              <tr className="border-b border-slate-200 dark:border-slate-800">
                {COLUMNS.map(([key, label]) => (
                  <th
                    key={key}
                    aria-sort={
                      sort.key === key ? (sort.descending ? "descending" : "ascending") : "none"
                    }
                    className="px-3 py-2 font-medium"
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setSort({ key, descending: sort.key === key && !sort.descending })
                      }
                    >
                      {label}
                      {sort.key === key && (sort.descending ? " ↓" : " ↑")}
                    </button>
                  </th>
                ))}
                <th className="px-3 py-2">
                  <span className="sr-only">Flags</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr
                  key={row.id}
                  data-selected={index === selected}
                  onClick={() => navigate(`/console/c/${row.id}`)}
                  className="bubble-in cursor-pointer border-b border-slate-100 last:border-0 hover:bg-slate-50 data-[selected=true]:bg-primary-soft/60 dark:border-slate-800 dark:hover:bg-slate-800 dark:data-[selected=true]:bg-teal-950"
                >
                  <td className="px-3 py-2 font-mono">
                    <a
                      href={`/console/c/${row.id}`}
                      className="underline-offset-2 hover:underline"
                      onClick={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                        navigate(`/console/c/${row.id}`);
                      }}
                    >
                      {row.awb}
                    </a>
                  </td>
                  <td className="px-3 py-2">{row.brand}</td>
                  <td className="px-3 py-2">
                    {REASONS[row.reason_code] ?? row.reason_code}
                    {row.attempt_no > 1 && <span className={muted}> · try {row.attempt_no}</span>}
                  </td>
                  <td className="px-3 py-2">
                    <Status state={row.state} />
                  </td>
                  <td className="px-3 py-2">{row.language ? LANGUAGES[row.language] : "–"}</td>
                  <td className={`px-3 py-2 whitespace-nowrap ${muted}`}>
                    {when(row.last_activity_at)}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {row.bot_paused ? (
                      <span className="text-xs font-semibold">Taken over</span>
                    ) : (
                      row.needs_human && <NeedsHuman />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {page && rows.length > 0 && (
        <p className={`flex items-center gap-3 text-xs ${muted}`}>
          Showing {rows.length} of {page.total}
          {cursor?.next_before && (
            <button type="button" className={plainButton} onClick={loadMore}>
              Load more
            </button>
          )}
        </p>
      )}
    </div>
  );
}
