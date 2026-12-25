import { useEffect, useState } from "react";
import { api, useData, useStream, type Conversation, type Shipment } from "../api";
import { ACTIONS, LANGS, REASONS, SOURCES, day, rupees, visit, when } from "../labels";
import { State } from "../pages/Inbox";
import { Bubbles } from "./Bubbles";
import { Timeline, TmsTimeline } from "./Timeline";

export function ChatPanel({ id, changed, onBack }: { id: string; changed: number; onBack: () => void }) {
  const { data: c, error, reload } = useData<Conversation>(`/console/conversations/${id}`);
  const [text, setText] = useState("");
  const [failed, setFailed] = useState("");
  const [busy, setBusy] = useState(false);
  const [side, setSide] = useState(false);

  useEffect(() => {
    if (changed) void reload();
  }, [changed]);
  useStream(`/chat/${id}/stream`, () => void reload());

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setFailed("");
    try {
      await api(`/console/conversations/${id}/${path}`, "POST", body);
      await reload();
      return true;
    } catch (e) {
      setFailed((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (error) return <p className="inbox-empty">{error.message}</p>;
  if (!c) return <div className="inbox-empty" aria-busy />;

  return (
    <>
      <section className="chat" aria-label={`Chat with ${c.customer_name}`}>
        <header className="chat-head">
          <button className="link chat-back" onClick={onBack}>
            Back
          </button>
          <div>
            <h1>{c.customer_name || c.awb}</h1>
            <State status={c.status} outcome={c.outcome} reason={c.handoff_reason} />
          </div>
          <button className="link chat-more" onClick={() => setSide(!side)}>
            {side ? "Show chat" : "Show shipment"}
          </button>
          {c.status === "human" ? (
            <button className="button button-quiet" disabled={busy} onClick={() => act("release")}>
              Give back to agent
            </button>
          ) : (
            c.status !== "opted_out" && (
              <button className="button button-quiet" disabled={busy} onClick={() => act("takeover")}>
                Take over
              </button>
            )
          )}
        </header>
        {c.source === "replay" && (
          <p className="chat-note">Simulated customer. The lines come from a pilot sample, the TMS changes are real sandbox writes.</p>
        )}
        <Bubbles messages={c.messages} me="desk" />
        {c.note && <p className="chat-note">For the courier: {c.note}</p>}
        {failed && (
          <p className="chat-note chat-failed" role="alert">
            {failed}
          </p>
        )}
        {c.status === "opted_out" ? (
          <p className="chat-note chat-stop">This customer said STOP. Nobody can message them, not even the desk.</p>
        ) : (
          <form
            className="composer"
            onSubmit={async (e) => {
              e.preventDefault();
              if (text.trim() && (await act("reply", { text }))) setText("");
            }}
          >
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  e.currentTarget.form!.requestSubmit();
                }
              }}
              placeholder={c.status === "human" ? `Write in ${LANGS[c.lang]}` : "Writing here takes the chat over from the agent"}
              aria-label="Message to the customer"
              rows={1}
              maxLength={1000}
            />
            <button className="button" disabled={busy || !text.trim()}>
              Send
            </button>
          </form>
        )}
      </section>

      <aside className={`shipment ${side ? "is-open" : ""}`} aria-label="Shipment">
        <Facts c={c} />
        {c.unconfirmed.length > 0 && (
          <section className="unconfirmed" role="status">
            <h2>Waiting for the TMS</h2>
            <ul>
              {c.unconfirmed.map((w) => (
                <li key={w.action}>
                  {ACTIONS[w.action]}
                  {w.date && w.slot && `, ${visit({ date: w.date, slot: w.slot })}`}
                </li>
              ))}
            </ul>
            <p>We keep trying, each time with the same key. A new decision from you replaces the old one.</p>
          </section>
        )}
        {c.status !== "opted_out" && c.tms_status !== "RTO_CONFIRMED" && <Actions c={c} busy={busy} act={act} />}
        <section>
          <h2>What happened</h2>
          <Timeline events={c.events} />
        </section>
        <InTms id={id} version={c.events.filter((e) => e.kind === "tms_write").length} />
      </aside>
    </>
  );
}

function Facts({ c }: { c: Conversation }) {
  const a = c.address;
  return (
    <section>
      <h2>{c.awb}</h2>
      <dl className="facts">
        <dt>Failed because</dt>
        <dd>
          {REASONS[c.reason]}
          {c.remark && c.source !== "demo" && <small>“{c.remark}”</small>}
        </dd>
        <dt>Next attempt</dt>
        <dd>{c.next_attempt ? visit(c.next_attempt) : "Not booked"}</dd>
        <dt>Order</dt>
        <dd>
          {c.item}, {c.brand}
          <small>
            {rupees(c.amount)} {{ COD: "cash on delivery", PREPAID_PENDING: "payment link sent" }[c.payment_mode] ?? "paid online"}
          </small>
        </dd>
        <dt>Address</dt>
        <dd>{[a.line1, a.landmark, a.city, a.pincode].filter(Boolean).join(", ")}</dd>
        <dt>Phone</dt>
        <dd>ends in {c.phone_end}</dd>
        <dt>Tried</dt>
        <dd>
          {c.attempt_no} {c.attempt_no === 1 ? "time" : "times"}, last on {when(c.failed_at)}
        </dd>
        <dt>Chat</dt>
        <dd>
          {LANGS[c.lang]}, {SOURCES[c.source].toLowerCase()}
          {c.on_whatsapp && ", on WhatsApp"}
          {c.due_at && <small>{nextStep(c)} at {when(c.due_at)}</small>}
          <small>
            <a href={`/c/${c.id}`} target="_blank" rel="noreferrer">
              Open the customer’s side
            </a>
          </small>
        </dd>
      </dl>
    </section>
  );
}

/** What happens by itself if the customer stays silent. */
function nextStep(c: Conversation) {
  if (!c.reminded_at) return "Reminder goes out";
  const called = c.events.some((e) => e.kind === "call_started");
  return c.calls_if_silent && !called ? "We call them" : "Goes to the desk";
}

function Actions({ c, busy, act }: { c: Conversation; busy: boolean; act: (path: string, body: unknown) => Promise<boolean> }) {
  const [open, setOpen] = useState<"" | "reattempt" | "prepaid" | "rto" | "call">("");
  const days = bookableDays();
  const [date, setDate] = useState(days[0]);
  const [slot, setSlot] = useState("evening");
  if (c.next_attempt)
    return <p className="quiet">A re-attempt is booked. A second one would double-book the courier, so booking is off.</p>;

  const run = async (body: object) => {
    if (await act("action", { action: open, ...body })) setOpen("");
  };
  return (
    <section>
      <h2>Do it for the customer</h2>
      {!open && (
        <div className="actions">
          <button className="button button-quiet" onClick={() => setOpen("reattempt")}>Book a slot</button>
          {c.payment_mode === "COD" && (
            <button className="button button-quiet" onClick={() => setOpen("prepaid")}>Send payment link</button>
          )}
          <button className="button button-quiet" onClick={() => setOpen("rto")}>Return to seller</button>
          {c.call_rings && (
            <button className="button button-quiet" onClick={() => setOpen("call")}>Let the assistant call</button>
          )}
        </div>
      )}
      {open === "call" && (
        <div className="action-form">
          <CallNote rings={c.call_rings} id={c.id} />
          <button className="button" disabled={busy} onClick={async () => (await act("call", undefined)) && setOpen("")}>
            {c.call_rings === "test_phone" ? "Ring the test phone" : "Call now"}
          </button>
        </div>
      )}
      {open === "reattempt" && (
        <div className="action-form">
          <select aria-label="Day" value={date} onChange={(e) => setDate(e.target.value)}>
            {days.map((d) => (
              <option key={d} value={d}>{day(d)}</option>
            ))}
          </select>
          <select aria-label="Slot" value={slot} onChange={(e) => setSlot(e.target.value)}>
            <option value="morning">Morning</option>
            <option value="afternoon">Afternoon</option>
            <option value="evening">Evening</option>
          </select>
          <button className="button" disabled={busy} onClick={() => run({ date, slot })}>Book this slot</button>
        </div>
      )}
      {open === "prepaid" && (
        <div className="action-form">
          <p>Switches the order to online payment and creates a link for {rupees(c.amount)}.</p>
          <button className="button" disabled={busy} onClick={() => run({})}>Send payment link</button>
        </div>
      )}
      {open === "rto" && (
        <div className="action-form">
          <p>The parcel goes back to {c.brand}. This cannot be undone.</p>
          <button className="button button-danger" disabled={busy} onClick={() => run({})}>Return to seller</button>
        </div>
      )}
      {open && (
        <button className="link" onClick={() => setOpen("")}>Cancel</button>
      )}
    </section>
  );
}

/** Who is about to pick up. In a sandbox that is never the customer. */
function CallNote({ rings, id }: { rings: Conversation["call_rings"]; id: string }) {
  const keys = "It offers the same choices as the chat, and the keys that are pressed show up here.";
  if (rings === "browser")
    return (
      <p>
        Rings in the browser, on the{" "}
        <a href={`/c/${id}`} target="_blank" rel="noreferrer">
          customer’s side of this chat
        </a>
        . Open that first. {keys}
      </p>
    );
  if (rings === "test_phone")
    return (
      <p>
        Rings our own test phone, not this customer: sandbox parcels carry numbers of people we do not know. {keys} To
        take a call yourself, start a chat on the{" "}
        <a href="/" target="_blank" rel="noreferrer">
          public demo
        </a>{" "}
        and press “Skip 30 minutes” twice.
      </p>
    );
  return <p>Calls this customer now. {keys}</p>;
}

function InTms({ id, version }: { id: string; version: number }) {
  const { data, error, reload } = useData<Shipment>(`/console/conversations/${id}/tms`);
  useEffect(() => {
    if (version) void reload();
  }, [version]);
  return (
    <section>
      <h2>In the TMS right now</h2>
      {data ? <TmsTimeline shipment={data} /> : <p className="quiet">{error?.message ?? "Asking the TMS…"}</p>}
    </section>
  );
}

/** Tomorrow to three days out, without Sundays, in India's calendar. */
function bookableDays(): string[] {
  const today = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  return [1, 2, 3]
    .map((n) => new Date(today.getFullYear(), today.getMonth(), today.getDate() + n))
    .filter((d) => d.getDay() !== 0)
    .map((d) => d.toLocaleDateString("en-CA"));
}
