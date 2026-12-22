import { ChatPage } from "./chat/ChatPage";
import { DemoPicker } from "./chat/DemoPicker";
import { Landing } from "./landing/Landing";
import { usePath } from "./lib/router";

export function App() {
  const path = usePath();
  const chat = /^\/chat\/([^/]+)\/?$/.exec(path);
  if (chat?.[1]) return <ChatPage token={decodeURIComponent(chat[1])} />;
  if (/^\/chat\/?$/.test(path)) return <DemoPicker />;
  return <Landing />;
}
