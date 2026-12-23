import { useCallback } from "react";
import { navigate } from "../lib/router";
import { type Alerts as Found, call } from "./api";
import { OUTCOMES, duration, when } from "./format";
import { Notice, card, muted, plainButton, useResource } from "./ui";

export function Alerts() {
  const load = useCallback(() => call<Found>("/alerts"), []);
  const { data, error, reload } = useResource(load, 5000);
  if (!data)
    return (
      <Notice retry={error ? () => void reload() : undefined}>
        {error ? `Could not load alerts: ${error}` : "Loading…"}
      </Notice>
    );
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Alerts</h1>
      <p className="text-sm">
        <span className="font-semibold">{data.needs_human}</span> conversations need a person.
        Filter the live list by "Needs human" to see them.
      </p>
      <section className={`${card} p-4`}>
        <h2 className="font-semibold">Writes that were given up on</h2>
        <p className={`mb-3 text-xs ${muted}`}>
          The TMS may or may not have them: check the shipment before doing anything.
        </p>
        {data.dead_letters.length === 0 ? (
          <p className={`text-sm ${muted}`}>None.</p>
        ) : (
          <ul className="flex flex-col gap-2 text-sm">
            {data.dead_letters.map((letter) => (
              <li key={letter.outbox_id} className="flex flex-wrap items-center gap-3">
                <span className="font-mono">{letter.awb}</span>
                <span>{OUTCOMES[letter.action] ?? letter.action}</span>
                <span className={muted}>
                  {letter.attempts} tries, {letter.reason ?? "unknown"}
                  {letter.at && `, ${when(letter.at)}`}
                </span>
                <button
                  type="button"
                  className={`${plainButton} ml-auto`}
                  onClick={() => navigate(`/console/c/${letter.conversation_id}`)}
                >
                  Open
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className={`${card} p-4`}>
        <h2 className="mb-2 font-semibold">Model keys out of use</h2>
        {data.keys.length === 0 ? (
          <p className={`text-sm ${muted}`}>None.</p>
        ) : (
          <ul className="text-sm">
            {data.keys.map((key) => (
              <li key={key.key_id}>
                <span className="font-medium">{key.key_id}</span>: {key.state}
                {key.seconds_left !== null && `, back in ${duration(key.seconds_left)}`}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
