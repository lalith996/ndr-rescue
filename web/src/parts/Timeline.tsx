import type { ReactNode } from "react";
import type { LogEvent, Shipment } from "../api";
import { ACTIONS, OUTCOMES, REASONS, day, duration, handoff, when } from "../labels";

const TMS_EVENTS: Record<string, string> = {
  DELIVERY_FAILED: "Delivery failed",
  REATTEMPT_SCHEDULED: "Re-attempt scheduled",
  ADDRESS_UPDATED: "Address updated",
  PAYMENT_LINK_SENT: "Payment link sent",
  RTO_CONFIRMED: "Return to seller confirmed",
  CUSTOMER_OPTED_OUT: "Customer opted out",
};

const INTENTS: Record<string, string> = {
  deliver: "wants the parcel",
  refuse: "does not want it",
  not_ordered: "did not order it",
  prepaid: "will pay online",
  cash: "will pay cash",
  human: "wants a person",
  opt_out: "wants no more messages",
  wrong_number: "wrong number",
  wrong_address: "address is wrong",
  received: "already received it",
  never_came: "says the courier never came",
  concession: "asks for a discount or refund",
  abuse: "is angry",
  about_order: "asks about the order",
  where: "asks where it is",
  charges: "asks about charges",
  off_topic: "off topic",
  right_address: "says the address is right",
  not_text: "sent something we cannot read",
};

const CALLS: Record<string, string> = {
  completed: "Call ended",
  busy: "The line was busy",
  "no-answer": "Nobody answered the call",
  failed: "The call did not go through",
  canceled: "Call stopped before it was answered",
};

const PINCODE: Record<string, string> = {
  invalid: "Pincode checked: it does not exist",
  unknown: "Pincode not checked yet: the TMS did not answer",
};

const READ_BY: Record<string, string> = {
  key: "From a key they pressed on the call",
  "rules and gemini": "Read by Gemini, from a masked copy",
};

type Row = { tone?: "good" | "warn" | "bad"; title: ReactNode; more?: ReactNode };

function describe({ kind, detail: d }: LogEvent): Row {
  switch (kind) {
    case "ndr_received":
      return { title: `Failed delivery received: ${REASONS[d.reason] ?? d.reason}` };
    case "not_contacted":
      return { tone: "warn", title: "Not contacted", more: "This customer opted out earlier" };
    case "understood": {
      const words = String(d.intent ?? "").split(", ").map((w) => (w === "yes" || w === "no" ? `“${w}”` : INTENTS[w])).filter(Boolean);
      if (d.day || d.slot) words.push([d.day && day(d.day), d.slot].filter(Boolean).join(", "));
      if (d.address_parts) words.push(`gave ${String(d.address_parts).replace("line1", "house and street")}`);
      return { title: words.length ? `Understood: ${words.join("; ")}` : "Message not understood", more: READ_BY[d.read_by] };
    }
    case "courier_never_came":
      return { tone: "warn", title: "Customer says the courier never came", more: "Counted on the Numbers page as a possible fake attempt" };
    case "pincode_checked":
      return d.result === "ok"
        ? { tone: "good", title: "Pincode checked: we deliver there" }
        : { tone: "warn", title: PINCODE[d.result as string] ?? "Pincode checked: not served" };
    case "tms_write": {
      const tone = d.status === "done" ? "good" : ["rejected", "mismatch"].includes(d.status) ? "bad" : "warn";
      const late = d.error === "LANDED_LATE";
      const state = late && d.status === "rejected" ? "not sent" : { done: late ? "went through late" : "saved in the TMS", pending: "not confirmed yet, will retry", rejected: "refused by the TMS", mismatch: "TMS shows something else", cancelled: "not sent after all", skipped: "not sent after all" }[d.status as string];
      return {
        tone,
        title: `${ACTIONS[d.action] ?? d.action}${d.what ? ` (${day(d.what.split(" ")[0])}, ${d.what.split(" ")[1]})` : ""} ${state}`,
        more: <Tries tries={d.tries ?? []} recordKey={d.key} error={d.error} />,
      };
    }
    case "double_booking_blocked":
      return { tone: "warn", title: "Second booking blocked", more: "A re-attempt already exists for this failed delivery" };
    case "reminder_sent":
      return { title: "Reminder sent", more: "The only one they get" };
    case "call_started":
      return { title: d.by ? `${d.by} let the assistant call` : "No reply, so we call them", more: d.way === "browser" && "Rings in the browser, because this is a demo" };
    case "call_answered":
      return { title: "They picked up" };
    case "call_ended":
      return {
        tone: d.how === "completed" ? undefined : "warn",
        title: CALLS[d.how] ?? `Call ended: ${d.how}`,
        more: d.why ?? (d.seconds !== undefined && `After ${duration(d.seconds)}`),
      };
    case "whatsapp_connected":
      return { title: "Continues on the customer’s WhatsApp" };
    case "whatsapp_failed":
      return { tone: "bad", title: "A WhatsApp message did not arrive", more: d.why };
    case "desk_took_over":
      return { title: `${d.by} took over the chat` };
    case "back_to_agent":
      return { title: `${d.by} gave the chat back to the agent` };
    case "desk_action":
      return { title: `${d.by} asked for: ${ACTIONS[d.action] ?? d.action}` };
    case "now_human":
      return { tone: "warn", title: "Passed to the desk", more: d.reason && handoff(d.reason) };
    case "now_resolved":
      return { tone: "good", title: `Done: ${OUTCOMES[d.outcome] ?? "resolved"}` };
    case "now_closed":
      return { title: "Closed politely" };
    case "now_opted_out":
      return { tone: "warn", title: "Customer said STOP", more: d.why ? "In another chat. This one is closed too" : "No more messages will be sent" };
    case "now_open":
      return { title: "Chat open again" };
    default:
      return { title: kind.replace(/_/g, " ") };
  }
}

/** Every try of one write. This is where a lost response becomes visible. */
function Tries({ tries, recordKey, error }: { tries: string[]; recordKey: string; error?: string }) {
  if (tries.length === 1 && tries[0] === "ok") return null;
  const failed = tries.filter((t) => t !== "ok").length;
  return (
    <>
      <span className="tries">
        {tries.map((t, i) => (
          <span key={i} className={t === "ok" || t.startsWith("found") ? "try try-ok" : "try"}>
            {t === "ok" ? "confirmed" : t}
          </span>
        ))}
      </span>
      {failed > 0 && tries.length > 1 && <span>Every try used the same key ({recordKey}), so it counts once</span>}
      {error === "LANDED_LATE"
        ? <span>An older request landed after they had changed their mind</span>
        : error && !tries.length && <span>{error}</span>}
    </>
  );
}

export function Timeline({ events }: { events: LogEvent[] }) {
  return (
    <ol className="timeline">
      {events.map((e, i) => {
        const row = describe(e);
        return (
          <li key={e.id ?? i} className={row.tone ? `tone-${row.tone}` : ""}>
            <time dateTime={e.at}>{when(e.at)}</time>
            <div>
              <p>{row.title}</p>
              {row.more && <p className="timeline-more">{row.more}</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function TmsTimeline({ shipment }: { shipment: Shipment }) {
  if (!shipment.timeline.length) return <p className="quiet">Nothing written to this shipment yet.</p>;
  return (
    <ol className="timeline">
      {shipment.timeline.map((e, i) => (
        <li key={i} className={e.event === "DELIVERY_FAILED" ? "" : "tone-good"}>
          <time dateTime={e.at}>{when(e.at)}</time>
          <div>
            <p>{TMS_EVENTS[e.event] ?? e.event.toLowerCase().replace(/_/g, " ")}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

