import { useEffect, useRef, useState } from "react";
import { api, type LogEvent, type Shipment } from "../api";
import { Phone, type Chat } from "../parts/Phone";
import { Timeline, TmsTimeline } from "../parts/Timeline";
import { visit } from "../labels";

type Side = { shipment: Shipment; events: LogEvent[] };

const TRY: Record<string, string[]> = {
  en: ["Tomorrow evening please", "Yes", "Flat 302, Shanti Apartments, near SBI ATM, 400021", "I want a discount", "STOP"],
  hinglish: ["kal shaam ko bhej do", "haan", "address galat hai", "online pay kar dunga", "message mat bhejo"],
  hi: ["परसों सुबह भेजिए", "हाँ", "मुझे नहीं चाहिए", "ऑनलाइन पेमेंट करूँगा", "मैसेज मत भेजो"],
  ta: ["நாளை மாலை வாருங்கள்", "ஆமா", "பார்சல் வேண்டாம்", "ஆன்லைனில் பணம் செலுத்துகிறேன்", "STOP"],
};

export function Demo({ id }: { id: string }) {
  const [side, setSide] = useState<Side | null>(null);
  const [error, setError] = useState("");
  const timer = useRef(0);

  const refresh = () => {
    clearTimeout(timer.current);
    timer.current = window.setTimeout(async () => {
      try {
        setSide(await api<Side>(`/chat/${id}/shipment`));
        setError("");
      } catch (e) {
        setError((e as Error).message);
      }
    }, 400);
  };
  useEffect(() => {
    refresh();
    return () => clearTimeout(timer.current);
  }, [id]);

  const suggestions = (chat: Chat) =>
    chat.status === "opted_out" || chat.status === "human"
      ? null
      : TRY[chat.lang].map((words) => (
          <button key={words} type="button" data-say={words}>
            {words}
          </button>
        ));

  return (
    <div className="demo">
      <header className="home-bar">
        <a className="brand" href="/">
          <img src="/icon.svg" alt="" width="28" height="28" />
          NDR Rescue
        </a>
        <a className="button button-quiet" href="/">
          New failed delivery
        </a>
      </header>
      <main className="demo-main">
        <Phone id={id} suggestions={suggestions} onChange={refresh} />
        <div className="behind">
          <h1>Meanwhile, behind the chat</h1>
          {error && <p className="quiet">{error}</p>}
          {side && (
            <>
              <section>
                <h2>What the TMS has</h2>
                <ShipmentFacts shipment={side.shipment} />
                <TmsTimeline shipment={side.shipment} />
              </section>
              <section>
                <h2>What the agent did</h2>
                <Timeline events={side.events} />
              </section>
            </>
          )}
        </div>
      </main>
    </div>
  );
}

function ShipmentFacts({ shipment: s }: { shipment: Shipment }) {
  const a = s.address;
  return (
    <dl className="facts">
      <dt>Shipment</dt>
      <dd>{s.awb}</dd>
      <dt>Next attempt</dt>
      <dd>{s.next_attempt ? visit(s.next_attempt) : s.status === "RTO_CONFIRMED" ? "None, going back to seller" : "Not booked"}</dd>
      <dt>Address</dt>
      <dd>{[a.line1, a.landmark, a.city, a.pincode].filter(Boolean).join(", ")}</dd>
      <dt>Payment</dt>
      <dd>{{ COD: "Cash on delivery", PREPAID_PENDING: "Link sent, waiting for payment" }[s.payment_mode] ?? "Paid online"}</dd>
    </dl>
  );
}
