import { lazy, Suspense } from "react";
import { ChatPage } from "./chat/ChatPage";
import { DemoPicker } from "./chat/DemoPicker";
import { Landing } from "./landing/Landing";
import { usePath } from "./lib/router";

// Only ops staff need the console, so customers don't download it.
const Console = lazy(() => import("./console/Console"));

export function App() {
  const path = usePath();
  const chat = /^\/chat\/([^/]+)\/?$/.exec(path);
  if (chat?.[1]) return <ChatPage token={decodeURIComponent(chat[1])} />;
  if (/^\/chat\/?$/.test(path)) return <DemoPicker />;
  if (/^\/console(\/|$)/.test(path))
    return (
      <Suspense fallback={null}>
        <Console />
      </Suspense>
    );
  return <Landing />;
}
