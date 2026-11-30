import { useCallback, useEffect, useState } from "react";
import { API_BASE, API_CONFIGURED, call, type CollectionsResponse, type Exchange, type IntegrationStatus } from "./api";
import { Overview } from "./components/Overview";
import { Playground } from "./components/Playground";
import { Integrations } from "./components/Integrations";
import { Ingestion } from "./components/Ingestion";
import { ApiReference } from "./components/ApiReference";
import { Intelligence } from "./components/Trust";
import {
  ConsoleAsk, ConsoleConnectors, ConsoleDocuments, ConsoleDrift, ConsoleKeys, ConsoleReceipts, ConsoleWebhooks,
  loadStoredKey, resolveSession, signOut, SignIn, type Session,
} from "./components/Console";

export type Page =
  | "overview"
  | "ask" | "documents" | "receipts" | "drift" | "connectors" | "webhooks" | "keys"
  | "playground" | "intelligence" | "ingestion"
  | "integrations" | "reference";

type Group = { title: string; pages: { key: Page; label: string; hint: string }[] };

const GROUPS: Group[] = [
  { title: "Product", pages: [{ key: "overview", label: "Overview", hint: "What Warrant does" }] },
  {
    title: "Console",
    pages: [
      { key: "ask", label: "Ask", hint: "Verified, receipted answers" },
      { key: "documents", label: "Documents", hint: "Upload, revise, withdraw" },
      { key: "receipts", label: "Receipts", hint: "Audit trail" },
      { key: "drift", label: "Drift and analysis", hint: "Stale answers, conflicts, gaps" },
      { key: "connectors", label: "Connectors", hint: "Sync your sources" },
      { key: "webhooks", label: "Webhooks", hint: "Drift alerts" },
      { key: "keys", label: "API keys", hint: "Keys and user tokens" },
    ],
  },
  {
    title: "Sandbox",
    pages: [
      { key: "playground", label: "Try it", hint: "Sample compliance library" },
      { key: "intelligence", label: "Contradictions", hint: "Sample conflict scan" },
      { key: "ingestion", label: "Ingestion", hint: "Fingerprints and revisions" },
    ],
  },
  {
    title: "Developers",
    pages: [
      { key: "reference", label: "API reference", hint: "Endpoints from OpenAPI" },
      { key: "integrations", label: "Platform status", hint: "Live service checks" },
    ],
  },
];

const ALL_PAGES = GROUPS.flatMap((g) => g.pages.map((p) => p.key));
const CONSOLE_PAGES = new Set(GROUPS[1].pages.map((p) => p.key));
const SANDBOX_PAGES = new Set(GROUPS[2].pages.map((p) => p.key));

function pageFromHash(): Page {
  const h = window.location.hash.replace("#", "") as Page;
  return ALL_PAGES.includes(h) ? h : "overview";
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [status, setStatus] = useState<Exchange<IntegrationStatus> | null>(null);
  const [collections, setCollections] = useState<Exchange<CollectionsResponse> | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [restoring, setRestoring] = useState(() => !!loadStoredKey());

  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    call<IntegrationStatus>("GET", "/health/integrations").then(setStatus);
    call<CollectionsResponse>("GET", "/sandbox/collections").then(setCollections);
    const stored = loadStoredKey();
    if (stored) {
      resolveSession(stored).then((r) => {
        if (r.ok && r.data) setSession({ key: stored, me: r.data });
        else signOut();
        setRestoring(false);
      });
    }
  }, []);

  const go = useCallback((p: Page) => {
    window.location.hash = p;
    window.scrollTo({ top: 0 });
  }, []);

  const apiState = !status ? "checking" : status.ok ? "connected" : "disconnected";
  const inConsole = CONSOLE_PAGES.has(page);

  return (
    <>
      <header className="topbar">
        <div className="brand">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7" fill="#1e3a8a" /><path d="M8 10l4 13 4-9 4 9 4-13" fill="none" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          Warrant
        </div>
        <span className="spacer" />
        {session ? (
          <>
            <span className="muted small">{session.me.workspace.name ?? session.me.workspace.slug} · {session.me.credential.kind.replace("_", " ")}</span>
            <button type="button" className="btn btn-sm" onClick={() => { signOut(); setSession(null); go("overview"); }}>Sign out</button>
          </>
        ) : (
          <button type="button" className="btn btn-sm btn-primary" onClick={() => go("ask")}>Sign in</button>
        )}
        <span className={`badge ${apiState}`} role="status" title={API_BASE}>{apiState === "checking" ? "Checking API" : apiState === "connected" ? "API online" : "API unreachable"}</span>
      </header>
      <div className="layout">
        <aside className="sidenav">
          <nav aria-label="Sections">
            {GROUPS.map((g) => (
              <div key={g.title} style={{ marginBottom: 10 }}>
                <div className="muted small" style={{ textTransform: "uppercase", letterSpacing: "0.05em", padding: "6px 12px 2px" }}>{g.title}</div>
                {g.pages.map((p) => (
                  <button key={p.key} type="button" className="navbtn" aria-current={page === p.key ? "page" : undefined} onClick={() => go(p.key)}>
                    <span>{p.label}<small>{p.hint}</small></span>
                  </button>
                ))}
              </div>
            ))}
          </nav>
        </aside>
        <main>
          {!API_CONFIGURED && (
            <div className="notice error" role="alert" style={{ marginBottom: 16 }}>
              <div><strong>Deployment misconfigured.</strong> This build has no <code>VITE_API_BASE_URL</code>, so it cannot reach the API.</div>
            </div>
          )}
          {API_CONFIGURED && status && !status.ok && (
            <div className="notice error" role="alert" style={{ marginBottom: 16 }}>
              <div><strong>The API is not reachable.</strong> {status.error} <span className="mono small">{API_BASE}/health/</span></div>
            </div>
          )}
          {SANDBOX_PAGES.has(page) && (
            <div className="notice" style={{ marginBottom: 18 }}>
              <div>
                <strong>Sandbox.</strong> Try Warrant without an account on fictional sample libraries (“Kestrel Payments”,
                “Lumen Cloud”). It runs the same chunking, verification, receipt signing and contradiction code as a workspace,
                with deterministic stand-ins for embeddings and the model. Questions are not stored.
              </div>
            </div>
          )}
          {page === "overview" && <Overview status={status} go={go} />}
          {inConsole && restoring && <div className="card"><div className="empty">Restoring your session…</div></div>}
          {inConsole && !restoring && !session && <SignIn onSession={(s) => setSession(s)} />}
          {inConsole && session && (
            <>
              {page === "ask" && <ConsoleAsk session={session} />}
              {page === "documents" && <ConsoleDocuments session={session} />}
              {page === "receipts" && <ConsoleReceipts session={session} />}
              {page === "drift" && <ConsoleDrift session={session} />}
              {page === "connectors" && <ConsoleConnectors session={session} />}
              {page === "webhooks" && <ConsoleWebhooks session={session} />}
              {page === "keys" && <ConsoleKeys session={session} />}
            </>
          )}
          {page === "playground" && <Playground collections={collections} />}
          {page === "intelligence" && <Intelligence />}
          {page === "ingestion" && <Ingestion />}
          {page === "integrations" && <Integrations status={status} collections={collections} />}
          {page === "reference" && <ApiReference status={status} />}
          <footer className="foot">
            Warrant · answers you can audit · verified claims, signed receipts, drift alerts · REST, MCP and SDKs.
          </footer>
        </main>
      </div>
    </>
  );
}
