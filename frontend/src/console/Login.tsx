import { type FormEvent, useState } from "react";
import { ApiError, call } from "./api";
import { card, field, muted, primaryButton } from "./ui";

export function Login({ onSignedIn }: { onSignedIn: (user: string) => void }) {
  const [user, setUser] = useState("ops");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    call<{ user: string }>("/login", { user, password }).then(
      (me) => onSignedIn(me.user),
      (problem: Error) => {
        setBusy(false);
        // No login route at all (404, or 405 behind the served pages) means no password is set.
        const off = problem instanceof ApiError && [404, 405].includes(problem.status);
        setError(off ? "The console is not switched on here." : problem.message);
      },
    );
  };

  return (
    <main className="flex h-full items-center justify-center p-4">
      <form onSubmit={submit} className={`${card} flex w-full max-w-sm flex-col gap-4 p-6`}>
        <div>
          <h1 className="text-xl font-semibold">Ops console</h1>
          <p className={`text-sm ${muted}`}>Sign in to watch and take over conversations.</p>
        </div>
        <label className="flex flex-col gap-1 text-sm font-medium">
          User
          <input
            className={field}
            value={user}
            autoComplete="username"
            onChange={(event) => setUser(event.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-sm font-medium">
          Password
          <input
            className={field}
            type="password"
            value={password}
            autoComplete="current-password"
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
        <button type="submit" className={primaryButton} disabled={busy || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
