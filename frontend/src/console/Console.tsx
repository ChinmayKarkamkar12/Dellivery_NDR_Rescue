import { useEffect, useState } from "react";
import { navigate, usePath } from "../lib/router";
import { Alerts } from "./Alerts";
import { SIGNED_OUT, call } from "./api";
import { Brands } from "./Brands";
import { Conversation } from "./Conversation";
import { Live } from "./Live";
import { Login } from "./Login";
import { Metrics } from "./Metrics";
import { Notice, muted, plainButton } from "./ui";

const PAGES: [string, string][] = [
  ["/console", "Live"],
  ["/console/metrics", "Metrics"],
  ["/console/alerts", "Alerts"],
  ["/console/brands", "Brands"],
];

export default function Console() {
  const path = usePath().replace(/\/$/, "");
  // undefined while we ask who is signed in; null when nobody is.
  const [user, setUser] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    const signedOut = () => setUser(null);
    window.addEventListener(SIGNED_OUT, signedOut);
    call<{ user: string }>("/me").then((me) => setUser(me.user), signedOut);
    return () => window.removeEventListener(SIGNED_OUT, signedOut);
  }, []);

  if (user === undefined) return <Notice>Loading…</Notice>;
  if (user === null) return <Login onSignedIn={setUser} />;

  const conversation = /^\/console\/c\/([0-9a-f-]{36})$/.exec(path)?.[1];
  const page = conversation ? (
    <Conversation key={conversation} id={conversation} />
  ) : path === "/console/metrics" ? (
    <Metrics />
  ) : path === "/console/alerts" ? (
    <Alerts />
  ) : path === "/console/brands" ? (
    <Brands />
  ) : (
    <Live />
  );

  return (
    <div className="flex min-h-full flex-col md:flex-row">
      <nav
        aria-label="Console"
        className="flex shrink-0 flex-wrap items-center gap-1 border-b border-slate-200 bg-white p-3 md:w-48 md:flex-col md:flex-nowrap md:items-stretch md:border-r md:border-b-0 dark:border-slate-800 dark:bg-slate-900"
      >
        <p className="mr-3 font-semibold text-primary md:mb-4 dark:text-teal-300">NDR Rescue</p>
        {PAGES.map(([to, label]) => {
          const current = path === to || (to === "/console" && conversation !== undefined);
          return (
            <a
              key={to}
              href={to}
              aria-current={current ? "page" : undefined}
              className="rounded-lg px-3 py-2 text-sm font-medium aria-[current=page]:bg-primary-soft aria-[current=page]:text-primary-strong dark:aria-[current=page]:bg-teal-950 dark:aria-[current=page]:text-teal-200"
              onClick={(event) => {
                event.preventDefault();
                navigate(to);
              }}
            >
              {label}
            </a>
          );
        })}
        <div className="ml-auto flex items-center gap-2 md:mt-auto md:ml-0 md:flex-col md:items-stretch">
          <p className={`text-xs ${muted}`}>Signed in as {user}</p>
          <button
            type="button"
            className={plainButton}
            onClick={() => void call("/logout", {}).finally(() => setUser(null))}
          >
            Sign out
          </button>
        </div>
      </nav>
      <main className="min-w-0 flex-1 p-4 md:p-6">{page}</main>
    </div>
  );
}
