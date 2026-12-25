export const REASONS: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Not reachable",
  ADDRESS_ISSUE: "Address issue",
  FUTURE_DELIVERY_REQUESTED: "Wants a later day",
  CUSTOMER_REFUSED: "Refused",
  COD_NOT_READY: "Cash not ready",
};

export const LANGUAGES: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  ta: "Tamil",
  unknown: "Unknown",
};

/** Label and dot colour. The label always shows, so colour is never the only signal. */
export const STATES: Record<string, [string, string]> = {
  NEW: ["New", "bg-quiet"],
  OPENED: ["Waiting for reply", "bg-progress"],
  COLLECTING: ["Collecting details", "bg-progress"],
  CONFIRMING: ["Confirming", "bg-progress"],
  WRITING_BACK: ["Writing to TMS", "bg-progress"],
  RESOLVED: ["Rescued", "bg-rescued"],
  RTO_CONFIRMED: ["Return confirmed", "bg-danger"],
  OPTED_OUT: ["Opted out", "bg-quiet"],
  CLOSED_ABUSE: ["Closed: abuse", "bg-danger"],
  ESCALATED: ["With a person", "bg-accent"],
  NO_RESPONSE: ["No response", "bg-quiet"],
};

export const OUTCOMES: Record<string, string> = {
  reattempt: "Re-attempt booked",
  address_update: "Address corrected",
  prepaid: "Switched to prepaid",
  rto: "Return to seller",
  opted_out: "Opted out",
  abuse: "Closed: abuse",
  handed_to_person: "With a person",
  no_response: "No response",
  in_progress: "In progress",
};

export function duration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 90 * 60) return `${Math.round(seconds / 60)} min`;
  if (seconds < 48 * 3600) return `${(seconds / 3600).toFixed(1)} h`;
  return `${Math.round(seconds / 86400)} days`;
}

export const percent = (value: number | null) => (value === null ? "–" : `${value}%`);

export const rupees = (value: number) => `₹${value.toLocaleString("en-IN")}`;

export const when = (at: string) =>
  new Date(at).toLocaleString("en-IN", {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });

/** One timeline entry in words. `attention` marks what went wrong or was recovered. */
export function describe(type: string, data: Record<string, unknown>) {
  const text = (key: string) => String(data[key] ?? "");
  const who = { customer: "Customer", bot: "Bot", human: "Person" }[text("sender")] ?? "";
  const lines: Record<string, [string, string?, boolean?]> = {
    ndr_received: ["NDR received", REASONS[text("reason_code")]],
    conversation_created: ["Conversation created"],
    message_in: [`${who} wrote`],
    message_out: [data.kind === "reminder" ? "Reminder sent" : `${who} wrote`],
    llm_decision: ["Message read", `${text("intent")} (${text("source")})`],
    guard_blocked: ["Promise blocked", (data.promises as string[] | undefined)?.join(", "), true],
    outcome_proposed: ["Read back to customer", OUTCOMES[text("action")]],
    outcome_confirmed: [
      data.queued ? "Customer confirmed" : "TMS accepted",
      OUTCOMES[text("action")],
    ],
    tms_call: ["TMS call", [text("operation"), text("outcome")].filter(Boolean).join(": ")],
    tms_retry: ["TMS retry", [text("operation"), text("outcome")].filter(Boolean).join(": "), true],
    tms_reconciled: ["Checked the TMS after a lost answer", text("operation"), true],
    reminder_sent: ["Reminder recorded"],
    voice_call: ["Phone call placed", text("by").replaceAll("_", " ")],
    voice_call_failed: ["Phone call failed", text("error"), true],
    takeover_started: ["Taken over", text("by"), true],
    takeover_ended: ["Handed back to the bot", text("by")],
    pii_revealed: ["Personal details revealed", text("by"), true],
    opted_out: ["Customer opted out", undefined, true],
    closed: [
      "Closed",
      text("reason").replaceAll("_", " "),
      ["write_failed", "write_skipped", "handoff", "abuse"].includes(text("reason")),
    ],
  };
  const [title, detail, attention] = lines[type] ?? [type.replaceAll("_", " ")];
  return { title, detail: detail || undefined, attention: attention ?? false };
}
