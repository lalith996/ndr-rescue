import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "No connection to the server. Check your internet and try again.");
  }
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail, () => null);
    throw new ApiError(r.status, typeof detail === "string" ? detail : "Something went wrong. Try again.");
  }
  return r.json();
}

/** Load a path, keep the old data on screen while reloading. With a search, it is sent as the body. */
export function useData<T>(path: string | null, search?: object) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const body = search && JSON.stringify(search);
  const wanted = `${path} ${body}`;
  const latest = useRef(wanted);
  latest.current = wanted;

  const reload = useCallback(async () => {
    if (!path) return;
    try {
      const fresh = await (body ? api<T>(path, "POST", JSON.parse(body)) : api<T>(path));
      if (latest.current === wanted) {
        setData(fresh);
        setError(null);
      }
    } catch (e) {
      if (latest.current === wanted) setError(e as ApiError);
    }
  }, [path, body, wanted]);

  useEffect(() => {
    void reload();
  }, [reload]);
  return { data, error, reload, setData };
}

/** Call `onEvent` when the server says something changed, and after a dropped connection. */
export function useStream(path: string | null, onEvent: (event: StreamEvent) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    if (!path) return;
    const source = new EventSource(`/api${path}`);
    let dropped = false;
    source.onmessage = (e) => handler.current(JSON.parse(e.data));
    source.onerror = () => (dropped = true);
    source.onopen = () => {
      if (dropped) handler.current({ kind: "reconnected" });
      dropped = false;
    };
    return () => source.close();
  }, [path]);
}

export type StreamEvent = { kind: string; id?: string; message?: Message };
export type Lang = "en" | "hinglish" | "hi" | "ta";
export type Sender = "customer" | "agent" | "desk";
export type Status = "open" | "human" | "resolved" | "closed" | "opted_out";
export type Message = { id: number; sender: Sender; text: string; at: string };
export type LogEvent = { id?: number; kind: string; detail: Record<string, any>; at: string };
export type Visit = { date: string; slot: string };
export type Address = { line1: string; landmark?: string | null; city: string; pincode: string };

export type Shipment = {
  awb: string;
  status: string;
  payment_mode: string;
  payment_link?: string;
  next_attempt: Visit | null;
  address: Address;
  opted_out: boolean;
  timeline: { at: string; event: string; detail?: string }[];
};

export type ListItem = {
  id: string;
  status: Status;
  outcome: string | null;
  handoff_reason: string | null;
  lang: Lang;
  source: string;
  updated_at: string;
  awb: string;
  brand: string;
  reason: string;
  customer_name: string;
  city: string;
  amount: number;
  last_text: string | null;
  last_sender: Sender | null;
};

export type Conversation = Omit<ListItem, "city" | "last_text" | "last_sender"> & {
  created_at: string;
  resolved_at: string | null;
  due_at: string | null;
  reminded_at: string | null;
  remark: string;
  phone_end: string;
  address: Address;
  item: string;
  payment_mode: string;
  attempt_no: number;
  failed_at: string;
  tms_status: string;
  next_attempt: Visit | null;
  note: string;
  call_rings: "browser" | "test_phone" | "customer" | null;
  calls_if_silent: boolean;
  on_whatsapp: boolean;
  unconfirmed: { action: string; date: string | null; slot: string | null }[];
  messages: Message[];
  events: LogEvent[];
};
