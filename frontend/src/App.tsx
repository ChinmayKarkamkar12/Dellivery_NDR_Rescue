import { useEffect, useState } from "react";

type Status = "checking" | "ready" | "unavailable";

const LABELS: Record<Status, string> = {
  checking: "Checking the backend…",
  ready: "Backend is ready",
  unavailable: "Backend is unavailable",
};

/** Placeholder page: proves the frontend can reach the backend. */
export function App() {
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

  return (
    <main>
      <h1>NDR Rescue</h1>
      <p role="status">{LABELS[status]}</p>
    </main>
  );
}
