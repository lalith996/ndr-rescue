import "@fontsource-variable/anek-latin/standard.css";
import "@fontsource-variable/anek-devanagari/wght.css";
import "@fontsource-variable/anek-tamil/wght.css";
import "./styles.css";

import { StrictMode, lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { Route, Switch } from "wouter";

import { CustomerChat } from "./pages/CustomerChat";
import { Demo } from "./pages/Demo";
import { Home } from "./pages/Home";

const Desk = lazy(() => import("./pages/Desk"));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense>
      <Switch>
        <Route path="/" component={Home} />
        <Route path="/demo/:id">{({ id }) => <Demo id={id} />}</Route>
        <Route path="/c/:id">{({ id }) => <CustomerChat id={id} />}</Route>
        <Route path="/desk/*?" component={Desk} />
        <Route>
          <main className="notice">
            <h1>This page does not exist</h1>
            <p>
              <a href="/">Go to the start page</a>
            </p>
          </main>
        </Route>
      </Switch>
    </Suspense>
  </StrictMode>,
);
