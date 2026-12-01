import { useEffect, useRef, useState, type FormEvent } from "react";
import { API_BASE, call, type Exchange } from "../api";
import { CodeBlock, ErrorNotice, Tabs } from "./common";
import {
  Head, NeedsScope, resolveSession, storeKey, useApi, useResource, when, type Session,
} from "./Console";

/* ------------------------------------------------------------------ types */

interface LinkSent { sent: boolean; expires_in_minutes: number; dev_link?: string }
interface Workspace { id: string; name: string; slug: string; plan: string; role: string }
interface VerifyResult {
  session: { token: string; expires_at: number };
  user: { id: string; email: string; name: string | null };
  workspace: Workspace;
  workspaces: Workspace[];
  api_key?: { api_key: string; prefix: string };
  created_workspace?: boolean;
}

async function startSession(token: string): Promise<Session | null> {
  const me = await resolveSession(token);
  if (!me.ok || !me.data) return null;
  storeKey(token);
  return { key: token, me: me.data };
}

function LinkNotice({ sent, email, invite }: { sent: LinkSent; email: string; invite?: boolean }) {
  return (
    <div className="notice" role="status" style={{ marginTop: 12 }}>
      <div>
        {invite
          ? <><strong>Invitation sent</strong> to <code>{email}</code>.</>
          : <><strong>Check your inbox.</strong> If <code>{email}</code> can sign in, a link is on its way.</>}
        {" "}It works once and expires in {sent.expires_in_minutes} minutes.
        {sent.dev_link && (
          <div style={{ marginTop: 8 }}>
            Development build without an email provider: <a href={sent.dev_link}>open the link directly</a>.
          </div>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ sign in */

export function SignIn({ onSession, go }: { onSession: (s: Session) => void; go: (p: string) => void }) {
  const [tab, setTab] = useState<"email" | "key">("email");
  const [email, setEmail] = useState("");
  const [key, setKey] = useState("");
  const [sent, setSent] = useState<LinkSent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function sendLink(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    const res = await call<LinkSent>("POST", "/v1/auth/magic-link", { email: email.trim() });
    setBusy(false);
    if (!res.ok || !res.data) return setError(res.error ?? "Could not send the link.");
    setSent(res.data);
  }

  async function useKey(e: FormEvent) {
    e.preventDefault();
    const k = key.trim();
    if (!k) return setError("Paste your workspace API key.");
    setBusy(true);
    const s = await startSession(k);
    setBusy(false);
    if (!s) return setError("That key was not accepted.");
    onSession(s);
  }

  return (
    <>
      <Head title="Sign in to your workspace">
        Your documents, records and live sources, the verified answers drawn from them and the receipts that prove it.
      </Head>
      <div className="card" style={{ maxWidth: 560 }}>
        <Tabs label="Sign-in method" value={tab} onChange={(t) => { setTab(t); setError(null); }}
          tabs={[{ key: "email", label: "Email link" }, { key: "key", label: "API key" }]} />
        {tab === "email" ? (
          <form onSubmit={sendLink} style={{ marginTop: 14 }}>
            <label className="field">
              Work email
              <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com" />
            </label>
            <div className="row" style={{ marginTop: 12 }}>
              <button type="submit" className="btn btn-primary" disabled={busy || !email}>{busy ? "Sending…" : "Email me a sign-in link"}</button>
              <button type="button" className="btn" onClick={() => go("signup")}>Create a workspace</button>
            </div>
            {sent && <LinkNotice sent={sent} email={email} />}
          </form>
        ) : (
          <form onSubmit={useKey} style={{ marginTop: 14 }}>
            <label className="field">
              Workspace API key or user token
              <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder="prb_…" />
            </label>
            <div className="row" style={{ marginTop: 12 }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Signing in…" : "Sign in with key"}</button>
            </div>
            <p className="muted small" style={{ marginTop: 12 }}>
              The key stays in this browser tab and is sent only to the Probative API.
            </p>
          </form>
        )}
        {error && <div className="field-error" role="alert" style={{ marginTop: 8 }}>{error}</div>}
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ sign up */

export function SignUp({ go }: { go: (p: string) => void }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [ex, setEx] = useState<Exchange<LinkSent> | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setEx(await call<LinkSent>("POST", "/v1/signup", { email: email.trim(), name: name.trim() || null, workspace: workspace.trim() }));
    setBusy(false);
  }

  return (
    <>
      <Head title="Create your workspace">
        Free on the Developer plan: 1,000 verified answers a month, every source type, signed receipts. No card required.
      </Head>
      <form className="card" onSubmit={submit} style={{ maxWidth: 560 }}>
        <div className="grid grid-2">
          <label className="field">Your name<input autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Ada Lovelace" /></label>
          <label className="field">Organisation<input required minLength={2} value={workspace} onChange={(e) => setWorkspace(e.target.value)} placeholder="Acme Compliance" /></label>
        </div>
        <label className="field" style={{ marginTop: 10 }}>
          Work email
          <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" />
        </label>
        <div className="row" style={{ marginTop: 12 }}>
          <button type="submit" className="btn btn-primary" disabled={busy || !email || workspace.trim().length < 2}>
            {busy ? "Sending…" : "Create workspace"}
          </button>
          <button type="button" className="btn" onClick={() => go("ask")}>I already have an account</button>
        </div>
        {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Sign-up failed."} />}
        {ex?.data && <LinkNotice sent={ex.data} email={email} />}
      </form>
    </>
  );
}

/* ------------------------------------------------------------------ verify */

export function Verify({ onSession, go }: { onSession: (s: Session) => void; go: (p: string) => void }) {
  const [state, setState] = useState<{ error?: string; result?: VerifyResult }>({});
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("token");
    if (!token) { setState({ error: "This link is missing its token." }); return; }
    call<VerifyResult>("POST", "/v1/auth/verify", { token }).then(async (res) => {
      if (!res.ok || !res.data) return setState({ error: res.error ?? "This link could not be used." });
      const s = await startSession(res.data.session.token);
      if (!s) return setState({ error: "Signed in, but the session could not be loaded. Try again." });
      onSession(s);
      // Remove the single-use token from the address bar and history.
      window.history.replaceState(null, "", "#verify");
      if (res.data.api_key) setState({ result: res.data });
      else go("ask");
    });
  }, [go, onSession]);

  if (state.error) {
    return (
      <>
        <Head title="That link did not work">Links work once and expire after a few minutes.</Head>
        <div className="card" style={{ maxWidth: 560 }}>
          <ErrorNotice message={state.error} />
          <div className="row" style={{ marginTop: 12 }}><button type="button" className="btn btn-primary" onClick={() => go("ask")}>Request a new link</button></div>
        </div>
      </>
    );
  }
  if (!state.result) return <div className="card"><div className="empty">Signing you in…</div></div>;
  const r = state.result;
  return (
    <>
      <Head title={`Welcome to ${r.workspace.name}`}>Your workspace is ready. Here is its first API key, for your servers and agents.</Head>
      <div className="card" style={{ maxWidth: 720 }}>
        <div className="notice warn"><div><strong>Copy this key now.</strong> Only its hash is stored; it cannot be shown again. You can create more under API keys.</div></div>
        <CodeBlock code={r.api_key!.api_key} label="API key" />
        <CodeBlock label="Ask your first question" code={`export PROBATIVE_KEY=${r.api_key!.api_key}

curl -X POST ${API_BASE}/v1/ask \\
  -H "Authorization: Bearer $PROBATIVE_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"query": "How long do we keep customer records?"}'`} />
        <div className="row" style={{ marginTop: 12 }}>
          <button type="button" className="btn btn-primary" onClick={() => go("documents")}>Add your first source</button>
          <button type="button" className="btn" onClick={() => go("ask")}>Go to the console</button>
        </div>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ workspace switcher */

export function WorkspaceSwitcher({ session, onSession }: { session: Session; onSession: (s: Session) => void }) {
  const [list, setList] = useState<Workspace[]>([]);
  useEffect(() => {
    if (session.me.credential.kind !== "session") return;
    call<{ workspaces: Workspace[] }>("GET", "/v1/auth/session", undefined, undefined, { auth: session.key })
      .then((r) => setList(r.data?.workspaces ?? []));
  }, [session]);
  if (list.length < 2) return null;
  return (
    <select className="app-switcher" aria-label="Switch workspace" value={session.me.workspace.id}
      onChange={async (e) => {
        const r = await call<VerifyResult>("POST", "/v1/auth/switch", { workspace_id: e.target.value }, undefined, { auth: session.key });
        if (r.data) { const s = await startSession(r.data.session.token); if (s) onSession(s); }
      }}>
      {list.map((w) => <option key={w.id} value={w.id}>{w.name} ({w.role})</option>)}
    </select>
  );
}

/* ------------------------------------------------------------------ team */

interface Member { user_id: string; email: string; name: string | null; role: string; joined_at: string | null; last_login_at: string | null }

export function ConsoleTeam({ session }: { session: Session }) {
  const api = useApi(session);
  const list = useResource<{ members: Member[]; pending_invitations: { email: string; role: string; expires_at: string }[] }>(
    session, session.me.credential.scopes.includes("members") ? "/v1/members" : null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<"member" | "admin">("member");
  const [invite, setInvite] = useState<Exchange<LinkSent> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const me = session.me.user?.id;

  return (
    <NeedsScope session={session} scope="members">
      <Head title="Team">
        Owners manage billing and owners; admins manage sources, keys and people; members ask, ingest and review receipts.
        Removing someone ends their sessions immediately.
      </Head>
      <form className="card" onSubmit={async (e) => {
        e.preventDefault();
        const res = await api<LinkSent>("POST", "/v1/members/invite", { email: email.trim(), role });
        setInvite(res);
        if (res.ok) { setEmail(""); void list.reload(); }
      }}>
        <div className="card-title"><h2>Invite someone</h2></div>
        <div className="grid grid-2">
          <label className="field">Email<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="colleague@company.com" /></label>
          <label className="field">Role
            <select value={role} onChange={(e) => setRole(e.target.value as "member" | "admin")}>
              <option value="member">Member</option><option value="admin">Admin</option>
            </select>
          </label>
        </div>
        <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn btn-primary" disabled={!email}>Send invitation</button></div>
        {invite && !invite.ok && <ErrorNotice message={invite.error ?? "Could not invite."} />}
        {invite?.data && <LinkNotice sent={invite.data} invite email={(invite.data as LinkSent & { email?: string }).email ?? ""} />}
      </form>
      <section className="card">
        {error && <ErrorNotice message={error} />}
        {list.data && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Person</th><th>Role</th><th>Last sign-in</th><th /></tr></thead>
            <tbody>
              {list.data.members.map((m) => (
                <tr key={m.user_id}>
                  <td><div>{m.name ?? m.email}</div>{m.name && <div className="muted small">{m.email}</div>}</td>
                  <td>
                    <select aria-label={`Role for ${m.email}`} value={m.role} disabled={m.user_id === me}
                      onChange={async (e) => {
                        const r = await api("PATCH", `/v1/members/${m.user_id}`, { role: e.target.value });
                        setError(r.ok ? null : r.error);
                        void list.reload();
                      }}>
                      <option value="owner">Owner</option><option value="admin">Admin</option><option value="member">Member</option>
                    </select>
                  </td>
                  <td>{when(m.last_login_at)}</td>
                  <td>{m.user_id !== me && (
                    <button type="button" className="btn btn-sm" onClick={async () => {
                      const r = await api("DELETE", `/v1/members/${m.user_id}`);
                      setError(r.ok ? null : r.error);
                      void list.reload();
                    }}>Remove</button>
                  )}</td>
                </tr>
              ))}
              {list.data.pending_invitations.map((p) => (
                <tr key={`inv-${p.email}`}>
                  <td>{p.email}</td><td><span className="tag">{p.role} · invited</span></td>
                  <td className="muted small">expires {when(p.expires_at)}</td><td />
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </section>
    </NeedsScope>
  );
}
