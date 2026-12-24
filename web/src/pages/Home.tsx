import { useState } from "react";
import { useLocation } from "wouter";
import { api, type Lang } from "../api";
import { LANGS } from "../labels";

const TICKS: [string, string][] = [
  ["CUSTOMER_NOT_REACHABLE", "Nobody answered the door or the phone"],
  ["ADDRESS_ISSUE", "Could not find the address"],
  ["FUTURE_DELIVERY_REQUESTED", "You asked us to come another day"],
  ["COD_NOT_READY", "Cash was not ready"],
  ["CUSTOMER_REFUSED", "The parcel was refused"],
];

export function Home() {
  const [, go] = useLocation();
  const [reason, setReason] = useState(TICKS[0][0]);
  const [language, setLanguage] = useState<Lang>("hinglish");
  const [lose, setLose] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState("");

  async function open() {
    setBusy(true);
    setFailed("");
    try {
      const { id } = await api<{ id: string }>("/demo", "POST", { reason, language, lose_responses: lose });
      go(`/demo/${id}`);
      window.scrollTo(0, 0); // the form is long, and the chat starts at the top
    } catch (e) {
      setFailed((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="home">
      <header className="home-bar">
        <a className="brand" href="/">
          <img src="/icon.svg" alt="" width="28" height="28" />
          NDR Rescue
        </a>
        <a className="button button-quiet" href="/desk">
          Open the desk
        </a>
      </header>

      <main className="home-main">
        <div className="pitch">
          <h1>The parcel came back. One chat sends it out again.</h1>
          <p>
            When a courier cannot deliver, the customer gets a message in their own language. They pick a new slot,
            fix the address or switch to paying online, and the change goes into the TMS once, even when the TMS
            forgets to answer.
          </p>
          <dl className="pitch-facts">
            <div>
              <dt>Customers can say</dt>
              <dd>“kal shaam ko bhej do”, “பார்சல் வேண்டாம்”, “पता बदलना है” or just “STOP”</dd>
            </div>
            <div>
              <dt>If they do not reply</dt>
              <dd>they get one reminder and, if the seller wants it, one call they answer with a few keys</dd>
            </div>
            <div>
              <dt>The desk gets</dt>
              <dd>only the chats that need a person, with everything that happened so far</dd>
            </div>
          </dl>
        </div>

        <form
          className="slip"
          onSubmit={(e) => {
            e.preventDefault();
            void open();
          }}
        >
          <div className="slip-head">
            <h2>Sorry we missed you</h2>
            <p>Fill in the courier’s slip to start a failed delivery, then answer as the customer.</p>
          </div>

          <fieldset>
            <legend>We could not deliver because</legend>
            {TICKS.map(([value, label]) => (
              <label key={value} className="tick">
                <input type="radio" name="reason" value={value} checked={reason === value} onChange={() => setReason(value)} />
                <span className="tick-box" aria-hidden>
                  <svg viewBox="0 0 24 24">
                    <path d="M4 13.5 9.5 19 22 2" pathLength="1" />
                  </svg>
                </span>
                {label}
              </label>
            ))}
          </fieldset>

          <fieldset className="slip-langs">
            <legend>Customer speaks</legend>
            {(Object.keys(LANGS) as Lang[]).map((l) => (
              <label key={l} className="lang">
                <input type="radio" name="language" checked={language === l} onChange={() => setLanguage(l)} />
                <span lang={l === "hi" || l === "ta" ? l : "en"}>{LANGS[l]}</span>
              </label>
            ))}
          </fieldset>

          <label className="slip-switch">
            <input type="checkbox" checked={lose} onChange={(e) => setLose(e.target.checked)} />
            <span>
              Drop the TMS’s first reply
              <small>Shows that a lost response never books the courier twice</small>
            </span>
          </label>

          <button className="button slip-button" disabled={busy}>
            {busy ? "Creating the failed delivery…" : "Start the chat"}
          </button>
          {failed && (
            <p className="slip-error" role="alert">
              {failed}
            </p>
          )}
          <p className="slip-note">
            This is a public demo. Anyone can sign in to the desk and read its chats, so please do not type real
            names or addresses. <a href="/privacy.html">Privacy</a>
          </p>
        </form>
      </main>
    </div>
  );
}
