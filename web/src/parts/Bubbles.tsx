import { useEffect, useRef } from "react";
import type { Message, Sender } from "../api";
import { clock, day } from "../labels";

const LINK = /(https?:\/\/\S+)/;

/** The messages of one chat. `me` is whoever is looking, and sits on the right. */
export function Bubbles({ messages, me, typing }: { messages: Message[]; me: "customer" | "desk"; typing?: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = end.current?.parentElement;
    box?.scrollTo({ top: box.scrollHeight });
  }, [messages.length, typing]);

  const mine = (sender: Sender) => (sender === "customer") === (me === "customer");
  const date = (at: string) => new Date(at).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
  return (
    <div className="bubbles" role="log" aria-live="polite" aria-label="Messages">
      {messages.map((m, i) => (
        <div key={m.id} className="bubble-row">
          {(i === 0 || date(messages[i - 1].at) !== date(m.at)) && <p className="bubble-day">{day(date(m.at))}</p>}
          <div className={`bubble ${mine(m.sender) ? "bubble-mine" : ""} from-${m.sender}`}>
            {me === "desk" && m.sender === "desk" && <strong className="bubble-who">Desk</strong>}
            <p>
              {m.text.split(LINK).map((part, j) =>
                j % 2 ? (
                  <a key={j} href={part} target="_blank" rel="noreferrer">
                    {part}
                  </a>
                ) : (
                  part
                ),
              )}
            </p>
            <time dateTime={m.at}>{clock(m.at)}</time>
          </div>
        </div>
      ))}
      {typing && (
        <div className="bubble typing" aria-label="Typing">
          <i />
          <i />
          <i />
        </div>
      )}
      <div ref={end} />
    </div>
  );
}
