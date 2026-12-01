import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { call, type Exchange, type Method, type Verification } from "../api";
import { CodeBlock, ErrorNotice, Skeleton } from "./common";
import { VerificationBadge } from "./Trust";

/* ------------------------------------------------------------------ session */

export interface Me {
  workspace: { id: string; slug: string | null; name: string | null; plan: string | null; retain_content: boolean };
  credential: { kind: string; scopes: string[]; key_id: string | null; groups: string[] | null };
}

export interface Session {
  key: string;
  me: Me;
}

const STORAGE_KEY = "probative.session.key";

export function loadStoredKey(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function storeKey(key: string | null) {
  try {
    if (key) sessionStorage.setItem(STORAGE_KEY, key);
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    /* storage unavailable: the session lasts until reload */
  }
}

export async function resolveSession(key: string): Promise<Exchange<Me>> {
  return call<Me>("GET", "/v1/me", undefined, undefined, { auth: key });
}

function useApi(session: Session) {
  return useCallback(
    <T,>(method: Method, path: string, body?: unknown, form?: FormData) =>
      call<T>(method, path, body, undefined, { auth: session.key, form }),
    [session.key],
  );
}

/** Loads a GET endpoint and exposes a reload function. */
function useResource<T>(session: Session, path: string | null) {
  const api = useApi(session);
  const [ex, setEx] = useState<Exchange<T> | null>(null);
  const reload = useCallback(async () => {
    if (path) setEx(await api<T>("GET", path));
  }, [api, path]);
  useEffect(() => { void reload(); }, [reload]);
  return { ex, data: ex?.data ?? null, reload };
}

function NeedsScope({ session, scope, children }: { session: Session; scope: string; children: ReactNode }) {
  if (session.me.credential.scopes.includes(scope)) return <>{children}</>;
  return (
    <div className="notice warn"><div>This credential lacks the <code>{scope}</code> scope. Sign in with a workspace key that has it.</div></div>
  );
}

function Head({ title, children }: { title: string; children: ReactNode }) {
  return <div className="page-head"><h1>{title}</h1><p>{children}</p></div>;
}

const when = (iso?: string | null) => (iso ? new Date(iso.endsWith("Z") ? iso : iso + "Z").toLocaleString() : "never");

/* ------------------------------------------------------------------ sign in */

export function SignIn({ onSession }: { onSession: (s: Session) => void }) {
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const k = key.trim();
    if (!k) return setError("Paste your workspace API key.");
    setBusy(true);
    const res = await resolveSession(k);
    setBusy(false);
    if (!res.ok || !res.data) return setError(res.error ?? "Sign-in failed.");
    storeKey(k);
    onSession({ key: k, me: res.data });
  }

  return (
    <>
      <Head title="Sign in to your workspace">
        The console works on your organisation's own knowledge: your documents, your verified answers and receipts, and the
        drift alerts for your policies. Sign in with a workspace API key (<code>prb_…</code>) or a user token.
      </Head>
      <form className="card" onSubmit={submit} style={{ maxWidth: 640 }}>
        <label className="field">
          Workspace API key
          <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder="prb_…" />
        </label>
        {error && <div className="field-error" role="alert" style={{ marginTop: 6 }}>{error}</div>}
        <div className="row" style={{ marginTop: 12 }}>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </div>
        <p className="muted small" style={{ marginTop: 12 }}>
          The key stays in this browser tab (session storage) and is sent only to your Probative API. Keys are issued when your
          workspace is created and managed under <em>API keys</em>. No workspace yet? Try the sandbox first.
        </p>
      </form>
    </>
  );
}

export function signOut() {
  storeKey(null);
}

/* ------------------------------------------------------------------ ask */

interface Citation {
  index: number; document_title: string | null; section_path: string; page: number | null;
  revision_number: number | null; excerpt: string; external_id: string | null;
}
interface AskResult {
  answer: string; abstained: boolean; citations: Citation[]; model: string | null; verification: Verification;
  receipt: { id: string; issued_at: string; key_id: string; signature: string; payload: Record<string, unknown> };
}

export function ConsoleAsk({ session }: { session: Session }) {
  const api = useApi(session);
  const [query, setQuery] = useState("");
  const [groups, setGroups] = useState("");
  const [mode, setMode] = useState<"strict" | "annotate">("strict");
  const [ex, setEx] = useState<Exchange<AskResult> | null>(null);
  const [currency, setCurrency] = useState<Exchange<{ signature_valid: boolean; currency: { current: boolean | null } }> | null>(null);
  const [busy, setBusy] = useState(false);
  const isUser = session.me.credential.kind === "user_token";

  async function ask(e: FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setCurrency(null);
    const body: Record<string, unknown> = { query: query.trim(), verification: mode };
    if (groups.trim() && !isUser) body.acl_groups = groups.split(",").map((g) => g.trim()).filter(Boolean);
    setEx(await api<AskResult>("POST", "/v1/ask", body));
    setBusy(false);
  }

  const d = ex?.data;
  return (
    <>
      <Head title="Ask">
        Answers come only from your workspace's documents. Every sentence is verified against the passage it cites, and every
        answer, including a refusal, gets a signed receipt.
      </Head>
      <form className="card" onSubmit={ask}>
        <label className="field">Question<textarea value={query} onChange={(e) => setQuery(e.target.value)} maxLength={1000}
          placeholder="e.g. When must a suspicious activity report be filed?" /></label>
        <div className="grid grid-2" style={{ marginTop: 10 }}>
          <label className="field">
            Answer as a user in groups {isUser && <span className="muted small">(fixed by your user token)</span>}
            <input value={isUser ? (session.me.credential.groups ?? []).join(", ") : groups} disabled={isUser}
              onChange={(e) => setGroups(e.target.value)} placeholder="compliance-team, ops (empty = documents visible to everyone)" />
          </label>
          <div className="field" role="group" aria-label="Verification mode">
            <span style={{ fontSize: "0.82rem", fontWeight: 600, color: "var(--text-2)" }}>Verification</span>
            <div className="segmented">
              <button type="button" aria-pressed={mode === "strict"} onClick={() => setMode("strict")}>Strict</button>
              <button type="button" aria-pressed={mode === "annotate"} onClick={() => setMode("annotate")}>Annotate</button>
            </div>
          </div>
        </div>
        <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Answering…" : "Ask"}</button></div>
      </form>
      {busy && <div className="card"><Skeleton lines={3} /></div>}
      {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Request failed"} />}
      {d && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <VerificationBadge v={d.verification} />
            <span className="muted small">{d.model ?? "no model call"} · receipt <span className="mono">{d.receipt.id}</span></span>
          </div>
          <p className="answer" style={{ marginTop: 10 }}>{d.answer}</p>
          {d.citations.map((c) => (
            <div className="citation" key={c.index}>
              <span className="cite-ref">{c.index}</span>
              <div style={{ flex: 1 }}>
                <div><strong>{c.document_title ?? c.external_id}</strong> <span className="tag">rev {c.revision_number}</span>{c.page ? <span className="tag">p. {c.page}</span> : null}</div>
                <div className="muted small">{c.section_path}</div>
                <div className="excerpt">{c.excerpt}</div>
              </div>
            </div>
          ))}
          <div className="row" style={{ marginTop: 12 }}>
            <button type="button" className="btn" onClick={async () => setCurrency(await api("POST", "/v1/receipts/verify",
              { payload: d.receipt.payload, signature: d.receipt.signature, key_id: d.receipt.key_id }))}>Verify receipt</button>
            {currency?.data && (
              <span className={`badge ${currency.data.signature_valid && currency.data.currency.current ? "connected" : "disconnected"}`}>
                {currency.data.signature_valid ? "Signature valid" : "Signature invalid"}
                {currency.data.currency.current === true ? " · current" : currency.data.currency.current === false ? " · stale" : ""}
              </span>
            )}
          </div>
        </section>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ documents */

interface Doc {
  id: string; external_id: string; title: string; source_type: string; acl_groups: string[]; chunk_count: number;
  current_revision: number | null; last_ingested_at: string | null; metadata: Record<string, unknown>;
}
interface DocDetail extends Doc {
  revisions: { id: string; revision_number: number; ingested_at: string; chunk_count: number; change_summary: string | null }[];
}

export function ConsoleDocuments({ session }: { session: Session }) {
  const api = useApi(session);
  const { ex, data, reload } = useResource<{ documents: Doc[] }>(session, "/v1/documents?limit=200");
  const [file, setFile] = useState<File | null>(null);
  const [groups, setGroups] = useState("");
  const [upload, setUpload] = useState<Exchange<{ action: string; revision?: number; change_summary?: string; drift?: { receipts_affected: number }[] }> | null>(null);
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<DocDetail | null>(null);

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("file", file, file.name);
    if (groups.trim()) form.append("acl_groups", groups);
    setBusy(true);
    setUpload(await api("POST", "/v1/documents/upload", undefined, form));
    setBusy(false);
    void reload();
  }

  async function open(id: string) {
    const r = await api<DocDetail>("GET", `/v1/documents/${id}`);
    setDetail(r.data);
  }

  async function withdraw(doc: Doc) {
    if (!window.confirm(`Withdraw "${doc.title}"? It leaves retrieval and every answer that cited it is marked stale.`)) return;
    await api("DELETE", `/v1/documents/${doc.id}`);
    setDetail(null);
    void reload();
  }

  return (
    <NeedsScope session={session} scope="ingest">
      <Head title="Documents">
        Upload policies and procedures (PDF, Word, HTML, Markdown, text) or connect a source. Uploading a file with the same
        name publishes a new revision, and answers that cited a changed passage are flagged automatically.
      </Head>
      <form className="card" onSubmit={send}>
        <div className="grid grid-2">
          <label className="field">File<input type="file" accept=".pdf,.docx,.html,.htm,.md,.markdown,.txt"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
          <label className="field">Visible to groups<input value={groups} onChange={(e) => setGroups(e.target.value)}
            placeholder="compliance-team (empty = everyone in the workspace)" /></label>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <button type="submit" className="btn btn-primary" disabled={!file || busy}>{busy ? "Publishing…" : "Upload and publish"}</button>
          {upload?.data && (
            <span className="muted small">
              {upload.data.action === "skipped" ? "Unchanged: nothing to publish." : `Published revision ${upload.data.revision}. ${upload.data.change_summary ?? ""}`}
              {(upload.data.drift ?? []).map((d, i) => <strong key={i}> {d.receipts_affected} earlier answer(s) marked stale.</strong>)}
            </span>
          )}
        </div>
        {upload && !upload.ok && <ErrorNotice message={upload.error ?? "Upload failed"} />}
      </form>
      <section className="card">
        {!ex && <Skeleton lines={4} />}
        {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Could not load documents"} />}
        {data && data.documents.length === 0 && <div className="empty">No documents yet. Upload one above or add a connector.</div>}
        {data && data.documents.length > 0 && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Title</th><th>Source</th><th>Groups</th><th className="num">Revision</th><th className="num">Chunks</th><th>Updated</th><th /></tr></thead>
            <tbody>{data.documents.map((d) => (
              <tr key={d.id}>
                <td><button type="button" className="btn btn-sm" onClick={() => open(d.id)}>{d.title}</button></td>
                <td>{d.source_type}</td><td>{d.acl_groups.join(", ") || "everyone"}</td>
                <td className="num">{d.current_revision}</td><td className="num">{d.chunk_count}</td><td>{when(d.last_ingested_at)}</td>
                <td><button type="button" className="btn btn-sm" onClick={() => withdraw(d)}>Withdraw</button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      {detail && (
        <section className="card">
          <div className="card-title"><h2>{detail.title}</h2><button type="button" className="btn btn-sm" onClick={() => setDetail(null)}>Close</button></div>
          <p className="muted small">External ID <span className="mono">{detail.external_id}</span> · {detail.chunk_count} chunks</p>
          <h4>Revision history</h4>
          <table className="data"><tbody>{detail.revisions.map((r) => (
            <tr key={r.id}><td className="num">rev {r.revision_number}</td><td>{when(r.ingested_at)}</td><td>{r.change_summary}</td></tr>
          ))}</tbody></table>
        </section>
      )}
    </NeedsScope>
  );
}

/* ------------------------------------------------------------------ receipts */

interface ReceiptRow { id: string; issued_at: string; verification_status: string; validity: string; stale_reason: string | null; citations: number; query: string | null }
interface ReceiptDetail {
  id: string; issued_at: string; verification_status: string; validity: string; stale_reason: string | null; model: string | null;
  query: string | null; answer: string | null;
  claims: { index: number; status: string; reason: string; citations: number[]; text?: string }[];
  citations: { index: number; document_title: string; revision_number: number; section_path: string; page: number | null; stale: boolean; content_at_answer_time: string }[];
  receipt: { payload: Record<string, unknown>; signature: string; key_id: string };
}

export function ConsoleReceipts({ session }: { session: Session }) {
  const api = useApi(session);
  const [filter, setFilter] = useState("");
  const { ex, data } = useResource<{ receipts: ReceiptRow[] }>(session, `/v1/receipts?limit=100${filter}`);
  const [detail, setDetail] = useState<ReceiptDetail | null>(null);
  const [anchor, setAnchor] = useState<Record<string, unknown> | null>(null);

  async function open(id: string) {
    setAnchor(null);
    setDetail((await api<ReceiptDetail>("GET", `/v1/receipts/${id}`)).data);
  }

  return (
    <NeedsScope session={session} scope="receipts">
      <Head title="Receipts">
        The audit trail: every answer your workspace has given, what it relied on, and whether it is still current.
      </Head>
      <div className="row" style={{ marginBottom: 10 }}>
        <div className="segmented">
          {[["", "All"], ["&validity=stale", "Stale"], ["&verification_status=abstained", "Abstained"], ["&verification_status=partial", "Partial"]].map(([f, label]) => (
            <button key={label} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}>{label}</button>
          ))}
        </div>
      </div>
      <section className="card">
        {!ex && <Skeleton lines={4} />}
        {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Could not load receipts"} />}
        {data && data.receipts.length === 0 && <div className="empty">No receipts match.</div>}
        {data && data.receipts.length > 0 && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Receipt</th><th>Issued</th><th>Verification</th><th>Validity</th><th className="num">Citations</th><th>Question</th></tr></thead>
            <tbody>{data.receipts.map((r) => (
              <tr key={r.id}>
                <td><button type="button" className="btn btn-sm mono" onClick={() => open(r.id)}>{r.id.slice(0, 14)}…</button></td>
                <td>{when(r.issued_at)}</td><td>{r.verification_status}</td>
                <td><span className={`tag ${r.validity === "current" ? "live" : "demo"}`}>{r.validity}</span></td>
                <td className="num">{r.citations}</td><td className="muted">{r.query ?? "(not retained)"}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      {detail && (
        <section className="card">
          <div className="card-title"><h2 className="mono" style={{ fontSize: "1rem" }}>{detail.id}</h2>
            <button type="button" className="btn btn-sm" onClick={() => setDetail(null)}>Close</button></div>
          <p>
            <span className={`tag ${detail.validity === "current" ? "live" : "demo"}`}>{detail.validity}</span>{" "}
            {detail.verification_status} · {when(detail.issued_at)} · {detail.model ?? "no model"}
            {detail.stale_reason && <><br /><strong>{detail.stale_reason}</strong></>}
          </p>
          {detail.answer && <p className="answer">{detail.answer}</p>}
          <h4>What each cited passage said when the answer was given</h4>
          {detail.citations.map((c) => (
            <div className="citation" key={c.index}>
              <span className="cite-ref">{c.index}</span>
              <div style={{ flex: 1 }}>
                <div><strong>{c.document_title}</strong> <span className="tag">rev {c.revision_number}</span> {c.stale && <span className="tag demo">changed since</span>}</div>
                <div className="muted small">{c.section_path}{c.page ? ` · p. ${c.page}` : ""}</div>
                <div className="excerpt">{c.content_at_answer_time}</div>
              </div>
            </div>
          ))}
          <div className="row" style={{ marginTop: 12 }}>
            <button type="button" className="btn" onClick={async () => setAnchor((await api<Record<string, unknown>>("GET", `/v1/receipts/${detail.id}/anchor`)).data)}>Anchor proof</button>
          </div>
          {anchor && <CodeBlock code={JSON.stringify(anchor, null, 2)} label="Anchor proof" />}
          <h4 style={{ marginTop: 14 }}>Signed receipt</h4>
          <CodeBlock code={JSON.stringify(detail.receipt, null, 2)} label="Signed receipt" />
        </section>
      )}
    </NeedsScope>
  );
}

/* ------------------------------------------------------------------ drift and analysis */

interface DriftEvent { id: string; kind: string; detected_at: string; document: { title: string | null; external_id: string | null }; previous_revision: number | null; new_revision: number | null; receipts_affected: number; passages_removed: number; passages_added: number; status: string }
interface DriftReport { drift_events: number; receipts_invalidated: number; open_events_affecting_answers: number; receipts_by_validity: { current: number; stale: number } }
interface Gaps { answers_total: number; abstention_rate: number | null; unanswered_questions: { query_sha256: string; times_asked: number; query: string | null }[]; negative_feedback: Record<string, number> }
interface Conflict { kind: string; explanation: string; a: { document_title: string; sentence: string }; b: { document_title: string; sentence: string } }

export function ConsoleDrift({ session }: { session: Session }) {
  const api = useApi(session);
  const report = useResource<DriftReport>(session, "/v1/drift/report");
  const events = useResource<{ events: DriftEvent[] }>(session, "/v1/drift/events?limit=50");
  const gaps = useResource<Gaps>(session, "/v1/analysis/gaps");
  const [conflicts, setConflicts] = useState<Exchange<{ passages_examined: number; contradictions: Conflict[] }> | null>(null);
  const [scanning, setScanning] = useState(false);

  async function acknowledge(id: string) {
    const note = window.prompt("Note for the audit trail (what was done about this change)?") ?? undefined;
    await api("POST", `/v1/drift/events/${id}/acknowledge`, { note });
    void events.reload();
    void report.reload();
  }

  const r = report.data;
  return (
    <NeedsScope session={session} scope="drift">
      <Head title="Drift and analysis">
        Which policy changes invalidated earlier answers, where your documents contradict each other, and what people ask
        that your library cannot answer.
      </Head>
      {r && (
        <div className="status-grid">
          <div className="status-card"><div className="name">Answers stale</div><div className="detail" style={{ fontSize: "1.6rem" }}>{r.receipts_by_validity.stale}</div><div className="meta">of {r.receipts_by_validity.current + r.receipts_by_validity.stale} receipted answers</div></div>
          <div className="status-card"><div className="name">Open drift events</div><div className="detail" style={{ fontSize: "1.6rem" }}>{r.open_events_affecting_answers}</div><div className="meta">affecting answers, not yet acknowledged</div></div>
          <div className="status-card"><div className="name">Abstention rate</div><div className="detail" style={{ fontSize: "1.6rem" }}>{gaps.data?.abstention_rate != null ? `${Math.round(gaps.data.abstention_rate * 100)}%` : "–"}</div><div className="meta">questions the library could not answer</div></div>
        </div>
      )}
      <section className="card">
        <div className="card-title"><h2>Drift events</h2></div>
        {events.data && events.data.events.length === 0 && <div className="empty">No document changes recorded yet.</div>}
        {events.data && events.data.events.length > 0 && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Detected</th><th>Document</th><th>Change</th><th className="num">Answers affected</th><th>Status</th><th /></tr></thead>
            <tbody>{events.data.events.map((e) => (
              <tr key={e.id}>
                <td>{when(e.detected_at)}</td><td>{e.document.title ?? e.document.external_id}</td>
                <td>{e.kind === "withdrawn" ? "withdrawn" : `rev ${e.previous_revision} → ${e.new_revision}: ${e.passages_removed} removed, ${e.passages_added} added`}</td>
                <td className="num"><strong>{e.receipts_affected}</strong></td><td>{e.status}</td>
                <td>{e.status === "open" && e.receipts_affected > 0 && <button type="button" className="btn btn-sm" onClick={() => acknowledge(e.id)}>Acknowledge</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      <section className="card">
        <div className="card-title"><h2>Contradictions</h2>
          <button type="button" className="btn btn-primary btn-sm" disabled={scanning} onClick={async () => {
            setScanning(true); setConflicts(await api("POST", "/v1/analysis/contradictions", {})); setScanning(false);
          }}>{scanning ? "Scanning…" : "Scan library"}</button></div>
        {conflicts && !conflicts.ok && <ErrorNotice message={conflicts.error ?? "Scan failed"} />}
        {conflicts?.data && (conflicts.data.contradictions.length === 0
          ? <div className="empty">No conflicting statements across {conflicts.data.passages_examined} passages.</div>
          : conflicts.data.contradictions.map((c, i) => (
            <article className="passage" key={i}>
              <strong>{c.explanation}</strong>
              <div className="grid grid-2" style={{ marginTop: 8 }}>
                {[c.a, c.b].map((s, j) => <div key={j}><div className="muted small">{s.document_title}</div><div className="excerpt">{s.sentence}</div></div>)}
              </div>
            </article>
          )))}
      </section>
      <section className="card">
        <div className="card-title"><h2>Coverage gaps</h2></div>
        {gaps.data && gaps.data.unanswered_questions.length === 0 && <div className="empty">No unanswered questions recorded.</div>}
        {gaps.data && gaps.data.unanswered_questions.length > 0 && (
          <table className="data"><thead><tr><th>Question</th><th className="num">Times asked</th></tr></thead>
            <tbody>{gaps.data.unanswered_questions.map((q) => (
              <tr key={q.query_sha256}><td>{q.query ?? <span className="muted mono">{q.query_sha256.slice(0, 16)}… (text not retained)</span>}</td><td className="num">{q.times_asked}</td></tr>
            ))}</tbody></table>
        )}
      </section>
    </NeedsScope>
  );
}

/* ------------------------------------------------------------------ connectors */

interface ConnectorType { type: string; display_name: string; category: string; preview: boolean; fields: { name: string; description: string; required: boolean; secret: boolean; kind: string }[] }
interface Connector { id: string; type: string; display_name: string; name: string; secrets_set: string[]; acl_groups: string[]; sync_interval_minutes: number | null; last_sync_at: string | null; last_status: string | null; last_error: string | null; preview: boolean }

export function ConsoleConnectors({ session }: { session: Session }) {
  const api = useApi(session);
  const types = useResource<{ types: ConnectorType[] }>(session, "/v1/connectors/types");
  const list = useResource<{ connectors: Connector[] }>(session, "/v1/connectors");
  const [kind, setKind] = useState("");
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [groups, setGroups] = useState("");
  const [interval, setInterval_] = useState("");
  const [result, setResult] = useState<Exchange<Connector> | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const spec = types.data?.types.find((t) => t.type === kind);

  async function create(e: FormEvent) {
    e.preventDefault();
    if (!spec) return;
    const config: Record<string, unknown> = {};
    const secrets: Record<string, unknown> = {};
    for (const f of spec.fields) {
      const raw = (values[f.name] ?? "").trim();
      if (!raw) continue;
      const value = f.kind === "list" ? raw.split(",").map((x) => x.trim()).filter(Boolean)
        : f.kind === "integer" ? Number(raw) : f.kind === "boolean" ? raw === "true" : raw;
      (f.secret ? secrets : config)[f.name] = value;
    }
    const res = await api<Connector>("POST", "/v1/connectors", {
      type: kind, name: name || spec.display_name, config, secrets,
      acl_groups: groups.split(",").map((g) => g.trim()).filter(Boolean),
      sync_interval_minutes: interval ? Number(interval) : null,
    });
    setResult(res);
    if (res.ok) { setValues({}); setName(""); void list.reload(); }
  }

  async function act(c: Connector, action: "test" | "sync") {
    const res = await api<{ ok?: boolean; error?: string; sample_document?: string; job_id?: string }>("POST", `/v1/connectors/${c.id}/${action}`);
    if (!res.ok) setMessage(res.error);
    else if (action === "test") setMessage(res.data?.ok ? `Connected. Sample document: ${res.data.sample_document ?? "none"}` : `Failed: ${res.data?.error}`);
    else setMessage(`Sync started (job ${res.data?.job_id}). Refresh in a moment to see the result.`);
    setTimeout(() => void list.reload(), 1500);
  }

  return (
    <NeedsScope session={session} scope="connectors">
      <Head title="Connectors">
        Keep Probative in sync with where your policies live. Credentials are encrypted at rest and never shown again.
        Documents deleted at the source are withdrawn on the next sync, and the answers that cited them are flagged.
      </Head>
      <section className="card">
        {message && <div className="notice" style={{ marginBottom: 10 }}><div>{message}</div></div>}
        {list.data && list.data.connectors.length === 0 && <div className="empty">No connectors yet.</div>}
        {list.data && list.data.connectors.length > 0 && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Type</th><th>Schedule</th><th>Last sync</th><th /></tr></thead>
            <tbody>{list.data.connectors.map((c) => (
              <tr key={c.id}>
                <td>{c.name} {c.preview && <span className="tag demo">preview</span>}</td><td>{c.display_name}</td>
                <td>{c.sync_interval_minutes ? `every ${c.sync_interval_minutes} min` : "manual"}</td>
                <td>{when(c.last_sync_at)} {c.last_status && <span className={`tag ${c.last_status === "completed" ? "live" : "demo"}`}>{c.last_status}</span>}
                  {c.last_error && <div className="muted small">{c.last_error}</div>}</td>
                <td className="row"><button type="button" className="btn btn-sm" onClick={() => act(c, "test")}>Test</button>
                  <button type="button" className="btn btn-sm" onClick={() => act(c, "sync")}>Sync now</button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      <form className="card" onSubmit={create}>
        <div className="card-title"><h2>Add a connector</h2></div>
        <div className="grid grid-2">
          <label className="field">Source<select value={kind} onChange={(e) => { setKind(e.target.value); setValues({}); }}>
            <option value="">Choose…</option>
            {types.data?.types.map((t) => <option key={t.type} value={t.type}>{t.display_name} ({t.category}){t.preview ? " · preview" : ""}</option>)}
          </select></label>
          <label className="field">Name<input value={name} onChange={(e) => setName(e.target.value)} placeholder={spec?.display_name} /></label>
        </div>
        {spec && (
          <>
            <div className="grid grid-2" style={{ marginTop: 8 }}>
              {spec.fields.map((f) => (
                <label className="field" key={f.name}>
                  {f.name}{f.required ? " *" : ""} {f.secret && <span className="tag">secret</span>}
                  {f.kind === "json" || f.name.endsWith("_json")
                    ? <textarea value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                    : <input type={f.secret ? "password" : "text"} autoComplete="off" value={values[f.name] ?? ""}
                        onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />}
                  <span className="muted small">{f.description}{f.kind === "list" ? " Comma-separated." : ""}</span>
                </label>
              ))}
              <label className="field">Default groups<input value={groups} onChange={(e) => setGroups(e.target.value)} placeholder="applied when the source has no permissions" /></label>
              <label className="field">Sync every (minutes)<input value={interval} onChange={(e) => setInterval_(e.target.value)} placeholder="empty = manual; minimum 15" /></label>
            </div>
            <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn btn-primary">Save connector</button></div>
          </>
        )}
        {result && !result.ok && <ErrorNotice message={result.error ?? "Could not save"} />}
      </form>
    </NeedsScope>
  );
}

/* ------------------------------------------------------------------ webhooks */

interface Webhook { id: string; url: string; events: string[]; last_success_at: string | null; last_failure_at: string | null; consecutive_failures: number }

export function ConsoleWebhooks({ session }: { session: Session }) {
  const api = useApi(session);
  const list = useResource<{ webhooks: Webhook[] }>(session, "/v1/webhooks");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>(["drift.detected"]);
  const [created, setCreated] = useState<Exchange<Webhook & { secret: string }> | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const ALL = ["drift.detected", "document.revised", "document.withdrawn"];

  return (
    <NeedsScope session={session} scope="webhooks">
      <Head title="Webhooks">
        Get told the moment a policy change invalidates answers. Requests are signed with
        <code> Probative-Signature: t=…,v1=HMAC-SHA256</code>; verify them with the SDK before trusting the payload.
      </Head>
      <form className="card" onSubmit={async (e) => {
        e.preventDefault();
        const res = await api<Webhook & { secret: string }>("POST", "/v1/webhooks", { url, events });
        setCreated(res);
        if (res.ok) { setUrl(""); void list.reload(); }
      }}>
        <label className="field">Endpoint URL (public HTTPS)<input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://hooks.example.com/probative" /></label>
        <div className="row" style={{ marginTop: 8 }}>
          {ALL.map((ev) => (
            <label key={ev} className="chip" style={{ cursor: "pointer" }}>
              <input type="checkbox" checked={events.includes(ev)} onChange={(e) => setEvents(e.target.checked ? [...events, ev] : events.filter((x) => x !== ev))} /> {ev}
            </label>
          ))}
        </div>
        <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn btn-primary" disabled={!url || !events.length}>Add endpoint</button></div>
        {created && !created.ok && <ErrorNotice message={created.error ?? "Rejected"} />}
        {created?.data && (
          <div className="notice" style={{ marginTop: 10 }}><div style={{ width: "100%" }}>
            <strong>Signing secret (shown once):</strong>
            <CodeBlock code={created.data.secret} label="Webhook secret" />
          </div></div>
        )}
      </form>
      <section className="card">
        {message && <div className="notice" style={{ marginBottom: 10 }}><div>{message}</div></div>}
        {list.data && list.data.webhooks.length === 0 && <div className="empty">No endpoints yet.</div>}
        {list.data?.webhooks.map((w) => (
          <div className="passage" key={w.id}>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <div><strong className="mono">{w.url}</strong><div className="muted small">{w.events.join(", ")} · last success {when(w.last_success_at)}{w.consecutive_failures ? ` · ${w.consecutive_failures} failures` : ""}</div></div>
              <div className="row">
                <button type="button" className="btn btn-sm" onClick={async () => {
                  const r = await api<{ delivered: boolean; response_status: number | null; error: string | null }>("POST", `/v1/webhooks/${w.id}/test`);
                  setMessage(r.data?.delivered ? `Ping delivered (HTTP ${r.data.response_status}).` : `Ping failed: ${r.data?.error ?? r.error}`);
                }}>Send test</button>
                <button type="button" className="btn btn-sm" onClick={async () => { await api("DELETE", `/v1/webhooks/${w.id}`); void list.reload(); }}>Delete</button>
              </div>
            </div>
          </div>
        ))}
      </section>
    </NeedsScope>
  );
}

/* ------------------------------------------------------------------ keys */

interface Key { id: string; name: string; prefix: string; scopes: string[]; last_used_at: string | null; revoked: boolean }
const SCOPES = ["query", "ingest", "receipts", "drift", "webhooks", "connectors", "feedback", "debug", "keys", "billing"];

export function ConsoleKeys({ session }: { session: Session }) {
  const api = useApi(session);
  const list = useResource<{ keys: Key[] }>(session, "/v1/keys");
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["query"]);
  const [created, setCreated] = useState<Exchange<{ api_key: string }> | null>(null);
  const [subject, setSubject] = useState("");
  const [tokenGroups, setTokenGroups] = useState("");
  const [token, setToken] = useState<Exchange<{ token: string; expires_at: number }> | null>(null);

  return (
    <NeedsScope session={session} scope="keys">
      <Head title="API keys and user tokens">
        Give each integration its own key with only the scopes it needs. For browsers and AI agents acting for one person,
        mint a short-lived user token instead: it carries that person's groups and can only ask questions.
      </Head>
      <form className="card" onSubmit={async (e) => {
        e.preventDefault();
        const res = await api<{ api_key: string }>("POST", "/v1/keys", { name, scopes });
        setCreated(res);
        if (res.ok) { setName(""); void list.reload(); }
      }}>
        <div className="card-title"><h2>New API key</h2></div>
        <label className="field">Name<input value={name} onChange={(e) => setName(e.target.value)} placeholder="support-chatbot" /></label>
        <div className="row" style={{ marginTop: 8 }}>
          {SCOPES.map((s) => (
            <label key={s} className="chip" style={{ cursor: "pointer" }}>
              <input type="checkbox" checked={scopes.includes(s)} onChange={(e) => setScopes(e.target.checked ? [...scopes, s] : scopes.filter((x) => x !== s))} /> {s}
            </label>
          ))}
        </div>
        <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn btn-primary" disabled={!name || !scopes.length}>Create key</button></div>
        {created && !created.ok && <ErrorNotice message={created.error ?? "Could not create key"} />}
        {created?.data && <div className="notice" style={{ marginTop: 10 }}><div style={{ width: "100%" }}><strong>New key (shown once):</strong><CodeBlock code={created.data.api_key} label="API key" /></div></div>}
      </form>
      <section className="card">
        {list.data && (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Name</th><th>Prefix</th><th>Scopes</th><th>Last used</th><th /></tr></thead>
            <tbody>{list.data.keys.map((k) => (
              <tr key={k.id}>
                <td>{k.name}</td><td className="mono">prb_{k.prefix}_…</td><td>{k.scopes.join(", ")}</td>
                <td>{k.revoked ? <span className="tag demo">revoked</span> : when(k.last_used_at)}</td>
                <td>{!k.revoked && k.id !== session.me.credential.key_id &&
                  <button type="button" className="btn btn-sm" onClick={async () => { await api("DELETE", `/v1/keys/${k.id}`); void list.reload(); }}>Revoke</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      <form className="card" onSubmit={async (e) => {
        e.preventDefault();
        setToken(await api("POST", "/v1/auth/user-tokens", { subject, groups: tokenGroups.split(",").map((g) => g.trim()).filter(Boolean) }));
      }}>
        <div className="card-title"><h2>Mint a user token</h2></div>
        <div className="grid grid-2">
          <label className="field">User ID<input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="employee-1842" /></label>
          <label className="field">Groups<input value={tokenGroups} onChange={(e) => setTokenGroups(e.target.value)} placeholder="compliance-team" /></label>
        </div>
        <div className="row" style={{ marginTop: 12 }}><button type="submit" className="btn" disabled={!subject}>Mint token (1 hour)</button></div>
        {token && !token.ok && <ErrorNotice message={token.error ?? "Could not mint token"} />}
        {token?.data && <CodeBlock code={token.data.token} label="User token" />}
      </form>
    </NeedsScope>
  );
}
