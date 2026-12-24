import { useState } from "react";
import { api, useData, type Lang } from "../api";
import { LANGS } from "../labels";

type Brand = { name: string; tone: "friendly" | "formal"; actions: string[]; languages: Lang[]; calls: boolean; ndrs: number };

const ALLOW: [string, string][] = [
  ["address", "Correct the address"],
  ["prepaid", "Switch to prepaid"],
  ["rto", "Return to seller"],
];

export function Brands() {
  const { data, error, setData } = useData<Brand[]>("/console/brands");
  const [saved, setSaved] = useState("");

  async function save(brand: Brand) {
    setData((all) => all && all.map((b) => (b.name === brand.name ? brand : b)));
    try {
      await api("/console/brands", "PUT", brand);
      setSaved(`${brand.name} saved. New messages use it from now on.`);
    } catch (e) {
      setSaved(`${brand.name} was not saved. ${(e as Error).message}`);
    }
  }
  const flip = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

  return (
    <main className="page">
      <h1>Brands</h1>
      <p className="lead">
        What the agent may do and how it sounds for each brand. Booking a new slot is always allowed. Anything
        switched off goes to the desk instead. Chats started by the test hooks always use the defaults, so nothing
        here can change a scripted test.
      </p>
      <p role="status" className="saved">
        {saved}
      </p>
      {error && <p>{error.message}</p>}
      <div className="table-scroll">
        <table className="brands">
          <thead>
            <tr>
              <th>Brand</th>
              <th>Tone</th>
              <th>The agent may</th>
              <th>Languages</th>
              <th>No reply after the reminder</th>
              <th className="num">Failed deliveries</th>
            </tr>
          </thead>
          <tbody>
            {data?.map((b) => (
              <tr key={b.name}>
                <th scope="row">{b.name}</th>
                <td>
                  <select
                    aria-label={`Tone for ${b.name}`}
                    value={b.tone}
                    onChange={(e) => save({ ...b, tone: e.target.value as Brand["tone"] })}
                  >
                    <option value="friendly">Friendly</option>
                    <option value="formal">Formal, no emoji</option>
                  </select>
                </td>
                <td>
                  {ALLOW.map(([key, name]) => (
                    <label key={key} className="check">
                      <input
                        type="checkbox"
                        checked={b.actions.includes(key)}
                        onChange={() => save({ ...b, actions: flip(b.actions, key) })}
                      />
                      {name}
                    </label>
                  ))}
                </td>
                <td>
                  {(Object.keys(LANGS) as Lang[]).map((l) => (
                    <label key={l} className="check">
                      <input
                        type="checkbox"
                        checked={b.languages.includes(l)}
                        disabled={b.languages.length === 1 && b.languages[0] === l}
                        onChange={() => save({ ...b, languages: flip(b.languages, l) })}
                      />
                      {LANGS[l]}
                    </label>
                  ))}
                </td>
                <td>
                  <label className="check">
                    <input type="checkbox" checked={b.calls} onChange={() => save({ ...b, calls: !b.calls })} />
                    Call once
                  </label>
                </td>
                <td className="num">{b.ndrs.toLocaleString("en-IN")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}
