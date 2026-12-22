import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "wouter";
import { api, useData, useStream, type ListItem, type Status } from "../api";
import { LANGS, OUTCOMES, REASONS, SOURCES, STATUSES, ago, handoff } from "../labels";
import { ChatPanel } from "../parts/ChatPanel";

type List = { items: ListItem[]; counts: Partial<Record<Status, number>>; backlog: number };
type Filters = { status: string; reason: string; outcome: string; lang: string; source: string; q: string };

const NONE: Filters = { status: "", reason: "", outcome: "", lang: "", source: "", q: "" };

export function Inbox({ id }: { id?: string }) {
  const [, go] = useLocation();
  const [filters, setFilters] = useState(NONE);
  const [pages, setPages] = useState(1);
  const [changed, setChanged] = useState(0);
  const [notice, setNotice] = useState("");
  const query = useMemo(() => new URLSearchParams({ ...filters, limit: String(pages * 50) }), [filters, pages]);
  const { data, error, reload } = useData<List>(`/console/conversations?${query}`);

  const soon = useRef(0);
  useStream("/console/stream", (e) => {
    clearTimeout(soon.current);
    soon.current = window.setTimeout(reload, 250);
    if (!e.id || e.id === id) setChanged((n) => n + 1);
  });
  useEffect(() => () => clearTimeout(soon.current), []);

  const set = (change: Partial<Filters>) => {
    setPages(1);
    setFilters((f) => ({ ...f, ...change }));
  };
  const counts = data?.counts ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  const filtered = Object.entries(filters).some(([key, value]) => key !== "status" && value);

  async function contact() {
    try {
      const { started } = await api<{ started: number }>("/console/outreach", "POST", { count: 10 });
      setNotice(started ? `Messaging ${started} customers. Chats appear here as they start.` : "Nobody is left to message.");
    } catch (e) {
      setNotice((e as Error).message);
    }
    setTimeout(() => setNotice(""), 6000);
  }

  return (
    <div className={`inbox ${id ? "has-chat" : ""}`}>
      <section className="list" aria-label="Chats">
        <div className="list-tools">
          <div className="status-tabs" role="group" aria-label="Status">
            <button aria-pressed={!filters.status} onClick={() => set({ status: "" })}>
              All <b>{all}</b>
            </button>
            {(["human", "open", "resolved", "opted_out"] as Status[]).map((s) => (
              <button key={s} aria-pressed={filters.status === s} onClick={() => set({ status: s })}>
                {s === "open" ? "Waiting" : STATUSES[s]} <b>{(counts[s] ?? 0) + (s === "resolved" ? (counts.closed ?? 0) : 0)}</b>
              </button>
            ))}
          </div>
          <input
            type="search"
            placeholder="Find by name or AWB"
            aria-label="Find by name or AWB"
            value={filters.q}
            onChange={(e) => set({ q: e.target.value })}
          />
          <div className="selects">
            <Select label="Reason" options={REASONS} value={filters.reason} onChange={(reason) => set({ reason })} />
            <Select label="Result" options={OUTCOMES} value={filters.outcome} onChange={(outcome) => set({ outcome })} />
            <Select label="Language" options={LANGS} value={filters.lang} onChange={(lang) => set({ lang })} />
            <Select label="Source" options={SOURCES} value={filters.source} onChange={(source) => set({ source })} />
          </div>
        </div>

        <ul className="rows">
          {data?.items.map((c) => (
            <li key={c.id}>
              <a
                href={`/desk/chat/${c.id}`}
                aria-current={c.id === id ? "true" : undefined}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey) return;
                  e.preventDefault();
                  go(`/desk/chat/${c.id}`);
                }}
              >
                <span className="row-top">
                  <strong>{c.customer_name || c.awb}</strong>
                  <time dateTime={c.updated_at}>{ago(c.updated_at)}</time>
                </span>
                <span className="row-what">
                  {c.brand}, {REASONS[c.reason]?.toLowerCase()}, {c.city}
                </span>
                <span className="row-last">
                  {c.last_sender === "customer" ? "" : c.last_sender === "desk" ? "Desk: " : "Agent: "}
                  {c.last_text ?? "No messages"}
                </span>
                <span className="row-end">
                  <State status={c.status} outcome={c.outcome} reason={c.handoff_reason} />
                  {c.source !== "live" && <span className="tag">{SOURCES[c.source]}</span>}
                </span>
              </a>
            </li>
          ))}
        </ul>
        {error && <p className="quiet pad">{error.message}</p>}
        {data && !data.items.length && (
          <div className="pad quiet">
            {filtered || filters.status ? (
              <>
                <p>No chats match these filters.</p>
                <button className="link" onClick={() => setFilters(NONE)}>
                  Clear the filters
                </button>
              </>
            ) : (
              <p>No chats yet. Message the first customers below.</p>
            )}
          </div>
        )}
        {data && data.items.length >= pages * 50 && (
          <button className="link pad" onClick={() => setPages(pages + 1)}>
            Show more
          </button>
        )}
        {data && data.backlog > 0 && (
          <footer className="outreach">
            <p role="status">{notice || `${data.backlog.toLocaleString("en-IN")} failed deliveries not contacted yet`}</p>
            <button className="button button-quiet" onClick={contact}>
              Message the latest 10
            </button>
          </footer>
        )}
      </section>

      {id ? (
        <ChatPanel key={id} id={id} changed={changed} onBack={() => go("/desk")} />
      ) : (
        <p className="inbox-empty">Pick a chat to read it. The ones that need a person are at the top.</p>
      )}
    </div>
  );
}

function Select({ label, options, value, onChange }: {
  label: string;
  options: Record<string, string>;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} data-set={value ? "" : undefined}>
      <option value="">{label}</option>
      {Object.entries(options).map(([key, name]) => (
        <option key={key} value={key}>
          {name}
        </option>
      ))}
    </select>
  );
}

export function State({ status, outcome, reason }: { status: Status; outcome: string | null; reason?: string | null }) {
  const text =
    status === "human" ? handoff(reason ?? "taken_over")
    : outcome && status !== "opted_out" ? OUTCOMES[outcome]
    : STATUSES[status];
  const kind = status === "open" && outcome ? "resolved" : status === "resolved" && outcome === "rto" ? "returned" : status;
  return <span className={`state state-${kind}`}>{text}</span>;
}
