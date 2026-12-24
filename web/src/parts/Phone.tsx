import { useEffect, useState, type ReactNode } from "react";
import { api, useData, useStream, type Lang, type Message, type Status } from "../api";
import { Bubbles } from "./Bubbles";
import { Call } from "./Call";

export type Chat = {
  id: string;
  status: Status;
  lang: Lang;
  source: string;
  brand: string;
  item: string;
  awb: string;
  amount: number;
  messages: Message[];
  call: "ringing" | "talking" | null;
  whatsapp: string | null;
};

/** The customer's side of the chat, laid out like the messaging app they know. */
export function Phone({ id, suggestions, onChange }: {
  id: string;
  suggestions?: (chat: Chat) => ReactNode;
  onChange?: () => void;
}) {
  const { data: chat, error, reload, setData } = useData<Chat>(`/chat/${id}`);
  const [text, setText] = useState("");
  const [sending, setSending] = useState<string | null>(null);
  const [failed, setFailed] = useState("");
  const [onCall, setOnCall] = useState(false); // stays until the goodbye has been said
  useEffect(() => {
    if (chat?.call) setOnCall(true);
  }, [chat?.call]);

  useStream(`/chat/${id}/stream`, (e) => {
    onChange?.();
    if (e.kind !== "message") return void reload();
    setData((c) =>
      c && !c.messages.some((m) => m.id === e.message!.id) ? { ...c, messages: [...c.messages, e.message!] } : c,
    );
    // Ours has arrived. One from another tab must not make this tab wait for an answer.
    if (e.message!.sender === "customer") setSending((ours) => ours && "");
  });

  async function send(words: string) {
    if (!words.trim() || sending !== null) return;
    setSending(words);
    setText("");
    setFailed("");
    try {
      await api(`/chat/${id}/messages`, "POST", { text: words.trim() });
      await reload();
    } catch (e) {
      setFailed((e as Error).message);
      setText(words);
    } finally {
      setSending(null);
    }
  }

  if (error && !chat) return <p className="phone phone-empty">{error.message}</p>;
  if (!chat) return <p className="phone phone-empty">Opening the chat…</p>;

  const pending = sending ? [{ id: -1, sender: "customer" as const, text: sending, at: new Date().toISOString() }] : [];
  const answering = sending !== null && chat.status !== "opted_out" && chat.status !== "human";
  return (
    <section className="phone" aria-label="Customer chat">
      <header className="phone-head">
        <span className="phone-face" aria-hidden>
          D
        </span>
        <div>
          <strong>Dellivery</strong>
          <span>
            {chat.brand} order, {chat.awb}
          </span>
        </div>
        {chat.whatsapp && (
          <a className="phone-whatsapp" href={chat.whatsapp} target="_blank" rel="noreferrer">
            Use WhatsApp
          </a>
        )}
      </header>
      {onCall && <Call id={id} brand={chat.brand} status={chat.call} onClose={() => setOnCall(false)} />}
      <Bubbles messages={[...chat.messages, ...pending]} me="customer" typing={answering} />
      {suggestions?.({ ...chat }) && (
        <div
          className="suggestions"
          onClick={(e) => {
            const words = (e.target as HTMLElement).closest("button")?.dataset.say;
            if (words) void send(words);
          }}
        >
          {suggestions(chat)}
        </div>
      )}
      {failed && (
        <p className="phone-error" role="alert">
          {failed}
        </p>
      )}
      <form
        className="phone-form"
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Message"
          aria-label="Message"
          maxLength={1000}
          autoComplete="off"
          enterKeyHint="send"
        />
        <button aria-label="Send" disabled={!text.trim() || sending !== null}>
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden>
            <path d="M3.4 20.4 21.5 12 3.4 3.6 3.4 10.1 15 12 3.4 13.9z" fill="currentColor" />
          </svg>
        </button>
      </form>
    </section>
  );
}
