import { useCallback, useState } from "react";
import { type Group, type Metrics as Numbers, call, query } from "./api";
import { LANGUAGES, OUTCOMES, REASONS, duration, percent, rupees } from "./format";
import { Notice, Stat, card, field, muted, useResource } from "./ui";

/** Horizontal bars of one measure: one hue, every value written next to its bar. */
export function Bars({
  rows,
  full,
}: {
  rows: { label: string; value: number; text: string }[];
  /** What a full-width bar stands for. Rates pass 100; counts use the biggest row. */
  full?: number;
}) {
  const most = full ?? Math.max(...rows.map((row) => row.value), 1);
  if (rows.length === 0) return <p className={`text-sm ${muted}`}>Nothing yet.</p>;
  return (
    <ul className="flex flex-col gap-2 text-sm">
      {rows.map((row) => (
        <li key={row.label} className="grid grid-cols-[9rem_1fr_auto] items-center gap-3">
          <span className="truncate" title={row.label}>
            {row.label}
          </span>
          <span aria-hidden className="h-3">
            <span
              className="block h-full rounded-r bg-primary dark:bg-teal-500"
              style={{ width: `${(row.value / most) * 100}%` }}
            />
          </span>
          <span className="text-right tabular-nums">{row.text}</span>
        </li>
      ))}
    </ul>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className={`${card} p-4`}>
      <h2 className="font-semibold">{title}</h2>
      {note && <p className={`mb-3 text-xs ${muted}`}>{note}</p>}
      {children}
    </section>
  );
}

function Breakdown({ title, groups, name }: { title: string; groups: Group[]; name: (k: string) => string }) {
  return (
    <Section title={title} note="Bar length is the rescue rate">
      <Bars
        full={100}
        rows={groups.map((group) => ({
          label: name(group.name),
          value: group.rescued_pct ?? 0,
          text: `${percent(group.rescued_pct)} (${group.rescued}/${group.contacted})`,
        }))}
      />
    </Section>
  );
}

export function Metrics() {
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const search = query({ since, until });
  const load = useCallback(() => call<Numbers>(`/metrics${search}`), [search]);
  const { data, error, reload } = useResource(load, 10000);

  const header = (
    <div className="flex flex-wrap items-center gap-2">
      <h1 className="mr-auto text-xl font-semibold">Metrics</h1>
      <label className={`flex items-center gap-1 text-sm ${muted}`}>
        From
        <input type="date" className={field} value={since} onChange={(e) => setSince(e.target.value)} />
      </label>
      <label className={`flex items-center gap-1 text-sm ${muted}`}>
        To
        <input type="date" className={field} value={until} onChange={(e) => setUntil(e.target.value)} />
      </label>
    </div>
  );

  if (!data)
    return (
      <div className="flex flex-col gap-4">
        {header}
        <Notice retry={error ? () => void reload() : undefined}>
          {error ? `Could not load metrics: ${error}` : "Loading…"}
        </Notice>
      </div>
    );

  const funnel: [string, number][] = [
    ["NDRs received", data.ndrs],
    ["Contacted", data.contacted],
    ["Replied", data.replied],
    ["Confirmed", data.confirmed],
    ["Written to TMS", data.resolved],
  ];
  const outcomes = Object.entries(data.outcomes).sort((a, b) => b[1] - a[1]);
  const share = (n: number) => percent(data.contacted ? Math.round((100 * n) / data.contacted) : null);

  return (
    <div className="flex flex-col gap-4">
      {header}
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <Stat
          label="Rescued"
          value={percent(data.rescued_pct)}
          hint={`${data.rescued} of ${data.contacted} contacted; returns don't count`}
        />
        <Stat
          label="Median time to resolve"
          value={duration(data.median_resolve_s)}
          hint="from NDR to TMS write"
        />
        <Stat
          label="90th percentile"
          value={duration(data.p90_resolve_s)}
          hint="9 in 10 resolve faster"
        />
        <Stat
          label="Estimated saved"
          value={rupees(data.saved_low_inr)}
          hint={`up to ${rupees(data.saved_high_inr)}, ₹150–200 per rescue`}
        />
        <Stat
          label="Cost per rescue"
          value={data.cost.per_rescue_inr === null ? "–" : `₹${data.cost.per_rescue_inr}`}
          hint={`all rescues together: model ₹${data.cost.llm_inr} + ${data.cost.messages} messages ₹${data.cost.messaging_inr} (assumed price)`}
        />
      </dl>

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Funnel" note="Where conversations drop off">
          <Bars rows={funnel.map(([label, n]) => ({ label, value: n, text: String(n) }))} />
        </Section>
        <Section title="How contacted conversations stand" note="Share of contacted">
          <Bars
            rows={outcomes.map(([key, n]) => ({
              label: OUTCOMES[key] ?? key,
              value: n,
              text: `${n} (${share(n)})`,
            }))}
          />
        </Section>
        <Section title="Rescue rate by day" note="Day the NDR reached us (IST)">
          <Bars
            full={100}
            rows={data.by_day.slice(-14).map((day) => ({
              label: day.name,
              value: day.rescued_pct ?? 0,
              text: `${percent(day.rescued_pct)} (${day.rescued}/${day.contacted})`,
            }))}
          />
        </Section>
        <Breakdown title="By reason" groups={data.by_reason} name={(k) => REASONS[k] ?? k} />
        <Breakdown title="By language" groups={data.by_language} name={(k) => LANGUAGES[k] ?? k} />
        <Breakdown title="By brand" groups={data.by_brand} name={(k) => k} />
      </div>

      <Section title="Language model" note="One request may try several providers">
        <dl className="mb-3 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
          {(
            [
              ["Requests", String(data.llm.requests)],
              ["Failed over", String(data.llm.failovers)],
              ["Answered by rules instead", String(data.llm.unanswered)],
              ["Cost at list price", `$${data.llm.cost_usd.toFixed(4)}`],
            ] as const
          ).map(([label, value]) => (
            <div key={label}>
              <dt className={muted}>{label}</dt>
              <dd className="text-lg font-semibold tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <ul className="text-sm">
          {data.llm.providers.map((p) => (
            <li key={p.provider}>
              <span className="font-medium">{p.provider}</span>: {p.attempts} attempts
              {Object.entries(p.failures).map(([status, n]) => `, ${n} ${status.replaceAll("_", " ")}`)}
            </li>
          ))}
          {data.llm.keys.map((key) => (
            <li key={key.key_id} className={muted}>
              Key {key.key_id}: {key.state}
            </li>
          ))}
          {data.llm.keys.length === 0 && (
            <li className={muted}>No model keys set: every message is read by the rules.</li>
          )}
        </ul>
      </Section>
    </div>
  );
}
