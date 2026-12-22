import { useEffect, useState } from "react";
import { Link, Redirect, Route, Switch, useRoute } from "wouter";
import { ApiError, api, useData } from "../api";
import { Brands } from "./Brands";
import { Inbox } from "./Inbox";
import { Numbers } from "./Numbers";

export default function Desk() {
  const { data: me, error, reload } = useData<{ user: string }>("/me");
  if (error?.status === 401) return <Login onDone={reload} />;
  if (error) return <p className="notice">{error.message}</p>;
  if (!me) return null;

  return (
    <div className="desk">
      <header className="desk-bar">
        <a className="brand" href="/">
          <img src="/icon.svg" alt="" width="26" height="26" />
          NDR Rescue
        </a>
        <nav aria-label="Desk">
          <Tab to="/desk" also="/desk/chat/:id">Chats</Tab>
          <Tab to="/desk/numbers">Numbers</Tab>
          <Tab to="/desk/brands">Brands</Tab>
        </nav>
        <button
          className="link"
          onClick={async () => {
            await api("/logout", "POST");
            await reload();
            location.assign("/desk");
          }}
        >
          Sign out
        </button>
      </header>
      <Switch>
        <Route path="/desk/numbers" component={Numbers} />
        <Route path="/desk/brands" component={Brands} />
        <Route path="/desk/chat/:id">{({ id }) => <Inbox id={id} />}</Route>
        <Route path="/desk">
          <Inbox />
        </Route>
        <Route>
          <Redirect to="/desk" />
        </Route>
      </Switch>
    </div>
  );
}

function Tab({ to, also, children }: { to: string; also?: string; children: string }) {
  const [here] = useRoute(to);
  const [there] = useRoute(also ?? to);
  return (
    <Link href={to} aria-current={here || there ? "page" : undefined}>
      {children}
    </Link>
  );
}

function Login({ onDone }: { onDone: () => void }) {
  const [user, setUser] = useState("ops");
  const [password, setPassword] = useState("");
  const [failed, setFailed] = useState("");
  useEffect(() => {
    document.title = "Sign in, NDR Rescue";
    return () => void (document.title = "NDR Rescue");
  }, []);

  return (
    <main className="login">
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api("/login", "POST", { user, password });
            onDone();
          } catch (e) {
            setFailed((e as ApiError).message);
          }
        }}
      >
        <img src="/icon.svg" alt="" width="40" height="40" />
        <h1>NDR desk</h1>
        <label>
          User name
          <input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" required />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            autoFocus
            required
          />
        </label>
        {failed && <p role="alert">{failed}</p>}
        <button className="button">Sign in</button>
        <p className="quiet">The test login is in the README.</p>
      </form>
    </main>
  );
}
