import type { Lang, Status, Visit } from "./api";

export const REASONS: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Could not reach customer",
  ADDRESS_ISSUE: "Address problem",
  FUTURE_DELIVERY_REQUESTED: "Asked for another day",
  CUSTOMER_REFUSED: "Refused the parcel",
  COD_NOT_READY: "Cash not ready",
};

export const LANGS: Record<Lang, string> = { en: "English", hinglish: "Hinglish", hi: "हिन्दी", ta: "தமிழ்" };

export const STATUSES: Record<Status, string> = {
  human: "Needs a person",
  open: "Waiting for customer",
  resolved: "Done",
  closed: "Closed politely",
  opted_out: "Said STOP",
};

export const OUTCOMES: Record<string, string> = {
  reattempt: "Re-attempt booked",
  address: "Address corrected",
  prepaid: "Payment link sent",
  rto: "Going back to seller",
};

export const ACTIONS: Record<string, string> = {
  reattempt: "Re-attempt",
  address: "New address",
  prepaid: "Switch to prepaid",
  rto: "Return to seller",
  opt_out: "Opt-out",
};

export const SOURCES: Record<string, string> = {
  live: "Live feed",
  eval: "Test hook",
  demo: "Public demo",
  replay: "Simulated customer",
};

export const HANDOFFS: Record<string, string> = {
  no_reply: "Did not reply",
  went_quiet: "Replied, then went quiet",
  no_day: "No delivery day agreed yet",
  asked_for_person: "Asked for a person",
  change_after_booking: "Wants to change a booked slot",
  change_while_saving: "Changed their mind while the TMS was slow",
  note_after_booking: "Added a note for the courier after booking",
  booked_elsewhere: "Someone already booked it in the TMS",
  not_understood: "Agent could not understand",
  landed_late: "An older request went through after they had changed their mind",
  agent_failed: "The agent failed on a message, please read it",
  wrong_number: "Says it is a wrong number",
  says_received: "Says the parcel already came",
  says_already_paid: "Says it is already paid, the TMS says cash",
  payment_trouble: "Payment link or payment did not work",
  cash_after_link: "Wants to pay cash after the payment link was sent",
  new_phone_number: "Gave a new phone number",
  no_day_fits: "Away on every day the agent can book",
  pincode_not_served: "No delivery at the customer's pincode",
  may_want_to_stop: "May want us to stop messaging",
  tms_down: "TMS did not confirm the change",
  taken_over: "Taken over by the desk",
  wants_it_after_return: "Wants it after a return was booked",
  wrong_or_damaged_item: "Says the item was wrong or damaged",
  rto_not_allowed: "Wants to return it, brand leaves that to the desk",
  prepaid_not_allowed: "Wants to pay online, brand leaves that to the desk",
  address_not_allowed: "Has a new address, brand leaves that to the desk",
};

export const SLOTS: Record<string, string> = {
  morning: "morning",
  afternoon: "afternoon",
  evening: "evening",
};

const IST = "Asia/Kolkata";
const fmt = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-IN", { timeZone: IST, ...options });
const time = fmt({ hour: "numeric", minute: "2-digit" });
const dayMonth = fmt({ day: "numeric", month: "short" });
const weekday = fmt({ weekday: "short", day: "numeric", month: "short" });

export const clock = (at: string) => time.format(new Date(at));
export const day = (date: string) => weekday.format(new Date(`${date}T12:00:00+05:30`));
export const visit = (v: Visit) => `${day(v.date)}, ${SLOTS[v.slot] ?? v.slot}`;

export function when(at: string): string {
  const then = new Date(at);
  const today = dayMonth.format(new Date()) === dayMonth.format(then);
  return today ? time.format(then) : `${dayMonth.format(then)}, ${time.format(then)}`;
}

export function ago(at: string): string {
  const minutes = Math.round((Date.now() - new Date(at).getTime()) / 60000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 24 * 60) return `${Math.round(minutes / 60)} h`;
  return dayMonth.format(new Date(at));
}

export function duration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 90 * 60) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

export const rupees = (n: number, digits = 0) =>
  `₹${n.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;

export const handoff = (reason: string) =>
  HANDOFFS[reason] ?? `TMS refused: ${reason.replace(/^tms_said_/, "").replace(/_/g, " ")}`;
