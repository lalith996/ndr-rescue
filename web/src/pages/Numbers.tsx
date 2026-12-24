import { useState } from "react";
import { useData } from "../api";
import { LANGS, REASONS, SOURCES, duration, handoff, rupees } from "../labels";

type Group = { name: string; chats: number; rescued: number; returned: number; desk: number };
type Metrics = {
  contacted: number;
  replied: number;
  resolved: number;
  rescued: number;
  reattempts: number;
  returned: number;
  with_desk: number;
  opted_out: number;
  median_seconds: number | null;
  reach_seconds: number | null;
  by_reason: Group[];
  by_brand: Group[];
  by_language: Group[];
  handoffs: { name: string; chats: number }[];
  never_came: number;
  reach: { new: number; new_contacted: number; in_time: number; old: number; old_contacted: number };
  tms: { writes: number; done: number; recovered: number; pending: number; blocked: number };
  usage: { messages: number; heard: number; llm_calls: number; tokens_in: number; tokens_out: number };
  calls: { made: number; answered: number; minutes: number };
  cost: {
    whatsapp: number;
    calls: number;
    gemini: number;
    per_rescue: number | null;
    freight_saved: number;
    assumptions: { whatsapp_rupees: number; rupees_per_dollar: number; gemini_in: number; gemini_out: number; call_rupees: number; rto_rupees: number };
  };
};

const percent = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)}%` : "–");

const share = (part: number, whole: number) =>
  whole ? `${part.toLocaleString("en-IN")} of ${whole.toLocaleString("en-IN")} (${percent(part, whole)})` : "None yet";

export function Numbers() {
  const [source, setSource] = useState("");
  const { data: m, error } = useData<Metrics>(`/console/metrics?source=${source}`);
  if (error) return <p className="page">{error.message}</p>;
  if (!m) return <main className="page" aria-busy />;
  const a = m.cost.assumptions;

  return (
    <main className="page">
      <div className="page-head">
        <h1>Numbers</h1>
        <label>
          Chats from{" "}
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Everywhere</option>
            {Object.entries(SOURCES).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {source !== "live" && (
        <p className="lead">
          Includes test chats and simulated customers, so read these as a check of the system, not as pilot results.
        </p>
      )}

      <div className="split">
        <section>
          <h2>From message to rescue</h2>
          <ul className="funnel">
            <Step name="Contacted" n={m.contacted} of={m.contacted} />
            <Step name="Replied" n={m.replied} of={m.contacted} />
            <Step name="Settled" n={m.resolved} of={m.contacted} />
            <Step name="Rescued" n={m.rescued} of={m.contacted} strong />
          </ul>
          <p className="quiet">
            Rescued means a re-attempt was booked, the address corrected or the order switched to prepaid. Whether the
            parcel was then delivered has to come from the courier.
          </p>
        </section>
        <section>
          <h2>Worth it?</h2>
          <dl className="ledger">
            <dt>Cost per rescued parcel</dt>
            <dd className="ledger-main">{m.cost.per_rescue === null ? "–" : rupees(m.cost.per_rescue, 2)}</dd>
            <dt>{m.usage.messages} messages at {rupees(a.whatsapp_rupees, 3)}</dt>
            <dd>{rupees(m.cost.whatsapp, 2)}</dd>
            <dt>{m.calls.minutes} call minutes at {rupees(a.call_rupees)}</dt>
            <dd>{rupees(m.cost.calls, 2)}</dd>
            <dt>{m.usage.llm_calls} Gemini calls</dt>
            <dd>{rupees(m.cost.gemini, 2)}</dd>
            <dt>Return freight avoided if all are delivered</dt>
            <dd>{rupees(m.cost.freight_saved)}</dd>
          </dl>
          <p className="quiet">
            Assumes the top WhatsApp utility rate quoted for India, Twilio’s rate for an Indian mobile with speech, ₹{a.rupees_per_dollar} to a dollar, Gemini at $
            {a.gemini_in.toFixed(2)} in and ${a.gemini_out.toFixed(2)} out per million tokens, and {rupees(a.rto_rupees)} per return.
          </p>
        </section>
      </div>

      {source !== "eval" && (
        <section>
          <h2>Do we reach everybody?</h2>
          <dl className="glance">
            <Fact name="New failures contacted" value={share(m.reach.new_contacted, m.reach.new)} />
            <Fact name="Contacted within 30 minutes" value={share(m.reach.in_time, m.reach.new)} />
            <Fact name="Typical time from failure to first message" value={duration(m.reach_seconds)} />
            <Fact name="Older failures contacted" value={share(m.reach.old_contacted, m.reach.old)} />
          </dl>
          <p className="quiet">
            New means it failed after we went live. The older ones came with the first import, and nobody is messaged
            about those until the desk asks for it. A failure at night waits until 9 am.
          </p>
        </section>
      )}

      <section>
        <h2>At a glance</h2>
        <dl className="glance">
          <Fact name="Typical time to settle, real people" value={duration(m.median_seconds)} />
          <Fact name="With the desk now" value={m.with_desk} />
          <Fact name="Going back to seller" value={m.returned} />
          <Fact name="Said STOP" value={m.opted_out} />
          <Fact name="Say the courier never came" value={m.never_came} />
          <Fact name="Calls answered" value={`${m.calls.answered} of ${m.calls.made}`} />
        </dl>
      </section>

      <section>
        <h2>Rescued, by why it failed</h2>
        <Breakdown groups={m.by_reason} names={REASONS} />
      </section>

      <div className="split">
        <section>
          <h2>By brand</h2>
          <Breakdown groups={m.by_brand} />
        </section>
        <section>
          <h2>By language</h2>
          <Breakdown groups={m.by_language} names={LANGS} />
          <h2>Why chats go to the desk</h2>
          {m.handoffs.length ? (
            <table>
              <tbody>
                {m.handoffs.map((h) => (
                  <tr key={h.name}>
                    <th scope="row">{handoff(h.name)}</th>
                    <td className="num">{h.chats}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="quiet">Nothing is waiting for a person.</p>
          )}
        </section>
      </div>

      <section>
        <h2>Writing to the TMS</h2>
        <dl className="glance">
          <Fact name="Changes confirmed" value={`${m.tms.done} of ${m.tms.writes}`} />
          <Fact name="Needed more than one try" value={m.tms.recovered} />
          <Fact name="Still waiting for an answer" value={m.tms.pending} />
          <Fact name="Second bookings blocked" value={m.tms.blocked} />
        </dl>
      </section>
    </main>
  );
}

function Step({ name, n, of, strong }: { name: string; n: number; of: number; strong?: boolean }) {
  return (
    <li className={strong ? "is-strong" : ""}>
      <span>{name}</span>
      <span className="bar" title={`${name}: ${n} of ${of}`}>
        <i style={{ width: of ? `${(n / of) * 100}%` : 0 }} />
      </span>
      <b>{n}</b>
      <span className="quiet">{percent(n, of)}</span>
    </li>
  );
}

const Fact = ({ name, value }: { name: string; value: string | number }) => (
  <div>
    <dt>{name}</dt>
    <dd>{value}</dd>
  </div>
);

function Breakdown({ groups, names = {} }: { groups: Group[]; names?: Record<string, string> }) {
  const most = Math.max(1, ...groups.map((g) => g.chats));
  if (!groups.length) return <p className="quiet">No chats yet.</p>;
  return (
    <table className="breakdown">
      <thead>
        <tr>
          <th scope="col">
            <span className="key key-rescued" /> Rescued <span className="key" /> Other chats
          </th>
          <th scope="col" />
          <th scope="col" className="num">Rescued</th>
          <th scope="col" className="num">Returned</th>
          <th scope="col" className="num">With desk</th>
        </tr>
      </thead>
      <tbody>
        {groups.map((g) => (
          <tr key={g.name}>
            <th scope="row">{names[g.name] ?? g.name}</th>
            <td className="bar-cell">
              <span className="bar" style={{ width: `${(g.chats / most) * 100}%` }} title={`${g.rescued} of ${g.chats} rescued`}>
                <i style={{ width: `${(g.rescued / g.chats) * 100}%` }} />
              </span>
            </td>
            <td className="num">
              {g.rescued} of {g.chats}
            </td>
            <td className="num">{g.returned}</td>
            <td className="num">{g.desk}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
