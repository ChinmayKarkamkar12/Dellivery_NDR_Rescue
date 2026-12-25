/** The ops console's API. The session is an HttpOnly cookie, so nothing is stored here. */

export interface Row {
  id: string;
  awb: string;
  brand: string;
  reason_code: string;
  attempt_no: number;
  state: string;
  language: string | null;
  needs_human: boolean;
  bot_paused: boolean;
  last_activity_at: string;
}

export interface Page {
  rows: Row[];
  total: number;
  next_before: string | null;
  next_before_id: string | null;
}

export interface Message {
  id: number;
  sender: "customer" | "bot" | "human";
  text: string;
  at: string;
}

export interface TimelineEvent {
  id: number;
  type: string;
  at: string;
  data: Record<string, unknown>;
}

export interface Detail {
  id: string;
  state: string;
  language: string | null;
  needs_human: boolean;
  bot_paused: boolean;
  assigned_to: string | null;
  /** True when a real phone call is set up on the server. */
  can_call?: boolean;
  shipment: {
    awb: string;
    brand: string;
    reason_code: string;
    courier_remark: string;
    attempt_no: number;
    attempted_at: string;
    cod_amount_paise: number;
    payment_mode: string;
    items: string[];
    tms_status: string | null;
    opted_out: boolean;
    city: string;
    customer_name: string;
    phone: string;
    address: string;
  };
  messages: Message[];
  timeline: TimelineEvent[];
}

export interface Revealed {
  customer_name: string;
  phone: string;
  address: string;
  messages: Message[];
}

export interface Group {
  name: string;
  contacted: number;
  rescued: number;
  rescued_pct: number | null;
}

export interface KeyHealth {
  provider: string;
  key_id: string;
  state: string;
  seconds_left: number | null;
}

export interface Metrics {
  ndrs: number;
  contacted: number;
  replied: number;
  confirmed: number;
  resolved: number;
  rescued: number;
  rescued_pct: number | null;
  median_resolve_s: number | null;
  p90_resolve_s: number | null;
  saved_low_inr: number;
  saved_high_inr: number;
  outcomes: Record<string, number>;
  cost: {
    llm_inr: number;
    messages: number;
    messaging_inr: number;
    total_inr: number;
    per_rescue_inr: number | null;
  };
  by_reason: Group[];
  by_language: Group[];
  by_brand: Group[];
  by_day: Group[];
  llm: {
    requests: number;
    failovers: number;
    unanswered: number;
    cost_usd: number;
    providers: { provider: string; attempts: number; failures: Record<string, number> }[];
    keys: KeyHealth[];
  };
}

export interface Alerts {
  dead_letters: {
    outbox_id: number;
    conversation_id: string;
    awb: string;
    action: string;
    attempts: number;
    reason: string | null;
    at: string | null;
  }[];
  keys: KeyHealth[];
  needs_human: number;
}

export interface Brand {
  id: number;
  name: string;
  display_name: string | null;
  tone: string;
  optional_actions: string[];
  languages: string[];
  max_reattempt_days: number;
  reminder_delay_s: number | null;
}

export interface BrandChange {
  at: string;
  by: string;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
}

export interface Filters {
  brand: string;
  reason_code: string;
  state: string;
  language: string;
  needs_human: string;
  awb: string;
  since: string;
  until: string;
}

export const NO_FILTERS: Filters = {
  brand: "",
  reason_code: "",
  state: "",
  language: "",
  needs_human: "",
  awb: "",
  since: "",
  until: "",
};

export function query(filters: Partial<Filters>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Fired when the session has ended, so the console can show the sign-in page again. */
export const SIGNED_OUT = "console:signed-out";

export async function call<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  const init: RequestInit =
    body === undefined
      ? {}
      : {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        };
  const response = await fetch(`/api/console${path}`, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const parsed = (await response.json()) as { detail?: unknown };
      if (typeof parsed.detail === "string") detail = parsed.detail;
    } catch {
      // not JSON: keep the status text
    }
    if (response.status === 401 && path !== "/login") window.dispatchEvent(new Event(SIGNED_OUT));
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
