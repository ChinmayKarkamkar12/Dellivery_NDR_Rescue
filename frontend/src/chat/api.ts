/** The customer chat API. A chat is opened by its signed link token, never by AWB. */

export type Language = "en" | "hi" | "hinglish" | "ta";
export type Sender = "customer" | "bot" | "human";

export interface ChatMessage {
  id: number;
  sender: Sender;
  text: string;
  at: string;
}

export interface Chip {
  label: string;
  text: string;
}

export interface ConfirmCard {
  action: "reattempt" | "address_update" | "prepaid" | "rto" | string;
  day: string | null;
  slot: string | null;
  line1: string | null;
  landmark: string | null;
  pincode: string | null;
}

export interface Chat {
  awb: string;
  brand: string;
  language: Language;
  state: string;
  ended: boolean;
  typing: boolean;
  messages: ChatMessage[];
  quick_replies: Chip[];
  confirm: ConfirmCard | null;
}

export class ChatError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

function query(after: number, lang: Language | null): string {
  const params = new URLSearchParams({ after: String(after) });
  if (lang) params.set("lang", lang);
  return params.toString();
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = ((await response.json()) as { detail?: string }).detail ?? detail;
    } catch {
      // not JSON: keep the status text
    }
    throw new ChatError(response.status, detail);
  }
  return (await response.json()) as T;
}

const base = (token: string) => `/api/chat/${encodeURIComponent(token)}`;

export async function readChat(token: string, after: number, lang: Language | null): Promise<Chat> {
  return json<Chat>(await fetch(`${base(token)}?${query(after, lang)}`));
}

export async function sendMessage(
  token: string,
  text: string,
  after: number,
  lang: Language | null,
): Promise<Chat> {
  const response = await fetch(`${base(token)}/messages?${query(after, lang)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  return json<Chat>(response);
}

export function streamUrl(token: string, after: number, lang: Language | null): string {
  return `${base(token)}/stream?${query(after, lang)}`;
}

export async function startDemo(reason: string, language: Language): Promise<string> {
  const response = await fetch("/api/chat/demo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason_code: reason, language }),
  });
  return (await json<{ token: string }>(response)).token;
}
