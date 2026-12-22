import { useEffect, useState } from "react";
import { ChatPage } from "./chat/ChatPage";
import { DemoPicker } from "./chat/DemoPicker";
import { navigate, usePath } from "./lib/router";

type Status = "checking" | "ready" | "unavailable";

const LABELS: Record<Status, string> = {
  checking: "Checking the backend…",
  ready: "Backend is ready",
  unavailable: "Backend is unavailable",
};

/** Placeholder home until the landing page: backend status and a way into the chat. */
function Home() {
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
    <main className="mx-auto flex max-w-xl flex-col gap-4 p-8">
      <h1 className="text-3xl font-semibold text-primary">NDR Rescue</h1>
      <p role="status">{LABELS[status]}</p>
      <a
        href="/chat"
        onClick={(event) => {
          event.preventDefault();
          navigate("/chat");
        }}
        className="self-start rounded-full bg-primary px-5 py-3 font-semibold text-white"
      >
        Try the customer chat
      </a>
    </main>
  );
}

export function App() {
  const path = usePath();
  const chat = /^\/chat\/([^/]+)\/?$/.exec(path);
  if (chat?.[1]) return <ChatPage token={decodeURIComponent(chat[1])} />;
  if (/^\/chat\/?$/.test(path)) return <DemoPicker />;
  return <Home />;
}
