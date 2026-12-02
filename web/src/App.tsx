import {
  Activity, BookOpen, CreditCard, FileStack, FileText, Fingerprint, FlaskConical, KeyRound, Layers, LogOut, Menu, MessageSquareText,
  Plug, Radar, Split, Sun, Moon, Users, Webhook, X, type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { API_BASE, API_CONFIGURED, call, type CollectionsResponse, type Exchange, type IntegrationStatus } from "./api";
import { Logo, cn } from "./brand";
import { Playground } from "./components/Playground";
import { Integrations } from "./components/Integrations";
import { Ingestion } from "./components/Ingestion";
import { ApiReference } from "./components/ApiReference";
import { Intelligence } from "./components/Trust";
import {
  ConsoleAsk, ConsoleConnectors, ConsoleDocuments, ConsoleDrift, ConsoleKeys, ConsoleReceipts, ConsoleWebhooks,
  loadStoredKey, resolveSession, signOut, type Session,
} from "./components/Console";
import { ConsoleTeam, SignIn, SignUp, Verify, WorkspaceSwitcher } from "./components/Account";
import { ConsoleBilling } from "./components/Billing";
import { Landing } from "./landing/Landing";

export type Page =
  | "home"
  | "signup" | "verify"
  | "ask" | "documents" | "receipts" | "drift" | "connectors" | "webhooks" | "keys" | "team" | "billing"
  | "playground" | "intelligence" | "ingestion"
  | "integrations" | "reference";

type NavItem = { key: Page; label: string; icon: LucideIcon };
type Group = { title: string; pages: NavItem[] };

const GROUPS: Group[] = [
  {
    title: "Workspace",
    pages: [
      { key: "ask", label: "Ask", icon: MessageSquareText },
      { key: "documents", label: "Documents", icon: FileStack },
      { key: "receipts", label: "Receipts", icon: Fingerprint },
      { key: "drift", label: "Drift & analysis", icon: Radar },
      { key: "connectors", label: "Connectors", icon: Plug },
      { key: "webhooks", label: "Webhooks", icon: Webhook },
      { key: "keys", label: "API keys", icon: KeyRound },
      { key: "team", label: "Team", icon: Users },
      { key: "billing", label: "Billing", icon: CreditCard },
    ],
  },
  {
    title: "Sandbox",
    pages: [
      { key: "playground", label: "Try it", icon: FlaskConical },
      { key: "intelligence", label: "Contradictions", icon: Split },
      { key: "ingestion", label: "Ingestion", icon: Layers },
    ],
  },
  {
    title: "Developers",
    pages: [
      { key: "reference", label: "API reference", icon: BookOpen },
      { key: "integrations", label: "Platform status", icon: Activity },
    ],
  },
];

const ALL_PAGES: Page[] = ["home", "signup", "verify", ...GROUPS.flatMap((g) => g.pages.map((p) => p.key))];
const CONSOLE_PAGES = new Set(GROUPS[0].pages.map((p) => p.key));
const SANDBOX_PAGES = new Set(GROUPS[1].pages.map((p) => p.key));
const TITLES: Record<string, string> = {
  ...Object.fromEntries(GROUPS.flatMap((g) => g.pages.map((p) => [p.key, `${g.title} · ${p.label}`]))),
  signup: "Account · Create workspace", verify: "Account · Sign in",
};

function pageFromHash(): Page {
  const h = window.location.hash.replace("#", "").split("?")[0] as Page;
  return ALL_PAGES.includes(h) ? h : "home";
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [status, setStatus] = useState<Exchange<IntegrationStatus> | null>(null);
  const [collections, setCollections] = useState<Exchange<CollectionsResponse> | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [restoring, setRestoring] = useState(() => !!loadStoredKey());
  const [mobileNavOpen, setMobileNavOpen] = useState(false);\n  const [theme, setTheme] = useState<"light" | "dark">(() => window.localStorage.getItem("probative-theme") === "dark" ? "dark" : "light");\n\n  useEffect(() => {\n    document.documentElement.dataset.theme = theme;\n    window.localStorage.setItem("probative-theme", theme);\n  }, [theme]);\n\n  const toggleTheme = () => setTheme((current) => current === "light" ? "dark" : "light");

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

  useEffect(() => {
    document.title = page === "home" ? "Probative · The provenance layer for AI answers" : `${TITLES[page] ?? "Probative"} · Probative`;
  }, [page]);

  const go = useCallback((p: string) => {
    window.location.hash = p === "home" ? "" : p;
    if (p === "home") setPage("home");
    setMobileNavOpen(false);
    window.scrollTo({ top: 0 });
  }, []);

  if (page === "home") return <Landing go={go} theme={theme} onToggleTheme={toggleTheme} />;

  const apiState = !status ? "checking" : status.ok ? "connected" : "disconnected";
  const inConsole = CONSOLE_PAGES.has(page);

  return (
    <div className="app-shell font-sans" data-theme={theme}>
      <aside className={cn("app-sidebar", mobileNavOpen && "is-open")}>
        <button type="button" onClick={() => go("home")} className="app-brand" aria-label="Probative home"><Logo /></button>
        <button type="button" className="app-mobile-toggle" aria-label={mobileNavOpen ? "Close navigation" : "Open navigation"} aria-expanded={mobileNavOpen} aria-controls="probative-app-navigation" onClick={() => setMobileNavOpen((open) => !open)}><span className="sr-only">{mobileNavOpen ? "Close navigation" : "Open navigation"}</span>{mobileNavOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}</button>
        <nav id="probative-app-navigation" aria-label="Sections" className="app-nav">
          {GROUPS.map((g) => (
            <div key={g.title} className="app-nav-group">
              <div className="app-nav-title">{g.title}</div>
              {g.pages.map((p) => (
                <button key={p.key} type="button" className="app-nav-item" aria-current={page === p.key ? "page" : undefined}
                  onClick={() => go(p.key)}>
                  <p.icon className="h-4 w-4" strokeWidth={1.75} />
                  <span>{p.label}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="app-sidebar-foot">
          {session && <WorkspaceSwitcher session={session} onSession={setSession} />}
          {session ? (
            <div className="app-account">
              <div className="app-avatar">{(session.me.workspace.name ?? "W").slice(0, 1)}</div>
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13px] font-medium text-zinc-100">{session.me.workspace.name ?? session.me.workspace.slug}</div>
                <div className="truncate text-[11.5px] text-zinc-500">
                  {session.me.user ? `${session.me.user.email} · ${session.me.credential.role}` : session.me.credential.kind.replace("_", " ")} · {session.me.workspace.plan}
                </div>
              </div>
              <button type="button" className="app-icon-btn" aria-label="Sign out" title="Sign out"
                onClick={() => { signOut(); setSession(null); go("home"); }}>
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <div className="flex gap-2">
              <button type="button" className="btn btn-primary flex-1" onClick={() => go("signup")}>Start free</button>
              <button type="button" className="btn flex-1" onClick={() => go("ask")}>Sign in</button>
            </div>
          )}
          <div className={cn("app-status", apiState)} role="status" title={API_BASE}>
            <span className="app-status-dot" />
            {apiState === "checking" ? "Checking API" : apiState === "connected" ? "All systems operational" : "API unreachable"}
          </div>
        </div>
      </aside>

      <div className="app-content">
        <header className="app-topbar">
          <div className="app-crumbs">
            <FileText className="h-4 w-4 text-zinc-500" />
            <span className="text-zinc-500">{TITLES[page]?.split(" · ")[0]}</span>
            <span className="text-zinc-700">/</span>
            <span className="text-zinc-200">{TITLES[page]?.split(" · ")[1]}</span>
          </div>
          <div className="app-topbar-actions"><button type="button" className="theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`} title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}>{theme === "light" ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === "light" ? "Dark" : "Light"}</span></button><a className="app-topbar-link" href={`${API_BASE}/docs`} target="_blank" rel="noreferrer">API docs</a></div>
        </header>

        <main className="app-main">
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
            <div className="notice" style={{ marginBottom: 20 }}>
              <div>
                <strong>Sandbox.</strong> Fictional sample libraries (“Kestrel Payments”, “Lumen Cloud”) running the same
                verification, receipt and contradiction code as a workspace. No account needed; questions aren’t stored.
              </div>
            </div>
          )}
          {inConsole && restoring && <div className="card"><div className="empty">Restoring your session…</div></div>}
          {inConsole && !restoring && !session && <SignIn go={go} onSession={(s) => setSession(s)} />}
          {page === "signup" && <SignUp go={go} />}
          {page === "verify" && <Verify go={go} onSession={setSession} />}
          {inConsole && session && (
            <>
              {page === "ask" && <ConsoleAsk session={session} />}
              {page === "documents" && <ConsoleDocuments session={session} />}
              {page === "receipts" && <ConsoleReceipts session={session} />}
              {page === "drift" && <ConsoleDrift session={session} />}
              {page === "connectors" && <ConsoleConnectors session={session} />}
              {page === "webhooks" && <ConsoleWebhooks session={session} />}
              {page === "keys" && <ConsoleKeys session={session} />}
              {page === "team" && <ConsoleTeam session={session} />}
              {page === "billing" && <ConsoleBilling session={session} />}
            </>
          )}
          {page === "playground" && <Playground collections={collections} />}
          {page === "intelligence" && <Intelligence />}
          {page === "ingestion" && <Ingestion />}
          {page === "integrations" && <Integrations status={status} collections={collections} />}
          {page === "reference" && <ApiReference status={status} />}
        </main>
      </div>
    </div>
  );
}
