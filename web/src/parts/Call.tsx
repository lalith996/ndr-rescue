import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";

type Line = {
  step: number;
  said: string[];
  aloud: string;
  voice: "en" | "hi" | "ta";
  keys: Record<string, string>;
  wait: boolean;
  over: boolean;
};

const ORDER = "1234567809"; // as it is read out: the person and STOP come last
const VOICES = { en: "en-IN", hi: "hi-IN", ta: "ta-IN" };

/** A call that rings in the browser. It says and does what the one on a real phone does. */
export function Call({ id, brand, status, onClose }: {
  id: string;
  brand: string;
  status: "ringing" | "talking" | null;
  onClose: () => void;
}) {
  const [line, setLine] = useState<Line | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState("");
  const [muted, setMuted] = useState(!canSpeak("en"));
  const close = useRef(onClose);
  close.current = onClose;

  const press = useCallback(
    async (step: number, key = "") => {
      setBusy(true);
      setFailed("");
      try {
        setLine(await api<Line>(`/chat/${id}/call`, "POST", { step, key }));
      } catch (e) {
        setFailed((e as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [id],
  );

  // Say it. Then wait for a key, ask again when the TMS is slow, or hang up.
  useEffect(() => {
    if (!line) return;
    let timer = 0;
    const next = () => {
      if (line.wait) timer = window.setTimeout(() => void press(line.step), 1000);
      if (line.over) timer = window.setTimeout(() => close.current(), 4000);
    };
    if (muted || !canSpeak(line.voice)) next();
    else say(line, next);
    return () => {
      clearTimeout(timer);
      window.speechSynthesis?.cancel();
    };
  }, [line, muted, press]);

  const talking = line !== null && !line.over;
  useEffect(() => {
    if (!talking) return;
    const tick = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(tick);
  }, [talking]);

  // Nobody picked up, or the server ended it. While a key is on its way, the goodbye may still come.
  useEffect(() => {
    if (status === null && !busy && !line?.over) close.current();
  }, [status, busy, line]);

  useEffect(() => {
    const typed = (e: KeyboardEvent) => {
      if (line?.keys[e.key] && !busy && !(e.target instanceof HTMLInputElement)) void press(line.step, e.key);
    };
    window.addEventListener("keydown", typed);
    return () => window.removeEventListener("keydown", typed);
  }, [line, busy, press]);

  async function hangUp() {
    window.speechSynthesis?.cancel();
    await api(`/chat/${id}/call`, "DELETE").catch(() => {});
    onClose();
  }

  const answered = line !== null || status === "talking";
  return (
    <section className={`call ${answered ? "" : "is-ringing"}`} role="dialog" aria-label="Call from Dellivery">
      <header>
        <span className="phone-face" aria-hidden>
          D
        </span>
        <strong>Dellivery</strong>
        <span>
          {line?.over ? "Call ended" : line ? clock(seconds) : `Calling about your ${brand} order`}
        </span>
      </header>

      {line && (
        <div className="call-said" aria-live="polite">
          {line.said.map((words) => (
            <p key={words}>{words}</p>
          ))}
          {!muted && !canSpeak(line.voice) && <p className="call-hint">This browser has no voice for this language.</p>}
        </div>
      )}
      {failed && (
        <p className="phone-error" role="alert">
          {failed}
        </p>
      )}
      {line && !line.over && (
        <div className="call-keys">
          {[...ORDER].filter((key) => line.keys[key]).map((key) => (
            <button key={key} disabled={busy} onClick={() => void press(line.step, key)}>
              <b>{key}</b>
              {line.keys[key]}
            </button>
          ))}
        </div>
      )}

      {!line?.over && (
        <footer>
          {line && canSpeak("en") && (
            <button className="call-mute" aria-pressed={muted} onClick={() => setMuted(!muted)}>
              {muted ? "Sound on" : "Sound off"}
            </button>
          )}
          <button className="call-end" onClick={() => void hangUp()}>
            {answered ? "Hang up" : "Decline"}
          </button>
          {!line && (
            <button className="call-answer" autoFocus disabled={busy} onClick={() => void press(0)}>
              {answered ? "Back to the call" : "Answer"}
            </button>
          )}
        </footer>
      )}
    </section>
  );
}

const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

/** Chrome fills its list of voices late, so an empty one does not mean there are none. */
function canSpeak(voice: Line["voice"]): boolean {
  const voices = window.speechSynthesis?.getVoices();
  return !!voices && (!voices.length || voices.some((v) => v.lang.startsWith(voice)));
}

function say(line: Line, then: () => void) {
  const words = new SpeechSynthesisUtterance(line.aloud);
  words.lang = VOICES[line.voice];
  const voices = window.speechSynthesis.getVoices();
  words.voice = voices.find((v) => v.lang.replace("_", "-") === words.lang) ?? voices.find((v) => v.lang.startsWith(line.voice)) ?? null;
  words.onend = words.onerror = then;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(words);
}
