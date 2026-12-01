import { useState } from "react";
import { call, type CollectionId, type ContradictionsResponse, type Exchange, type Receipt, type ReceiptCheck,
  type Verification } from "../api";
import { ErrorNotice, Skeleton } from "./common";

const STATUS_COPY: Record<Verification["status"], { label: string; cls: string; text: string }> = {
  verified: { label: "Verified", cls: "connected", text: "Every claim is supported by the passage it cites." },
  partial: { label: "Partially verified", cls: "demo", text: "Unsupported claims were removed before the answer was returned." },
  unverified: { label: "Unverified", cls: "disconnected", text: "No claim could be matched to its cited passage." },
  abstained: { label: "Abstained", cls: "unavailable", text: "The knowledge base lacks evidence, so no answer was given." },
};

export function VerificationBadge({ v }: { v: Verification }) {
  const s = STATUS_COPY[v.status];
  return (
    <span className={`badge ${s.cls}`} title={s.text}>
      {s.label}{v.claims_total ? ` · ${v.claims_supported}/${v.claims_total} claims` : ""}
    </span>
  );
}

export function ReceiptPanel({ verification, receipt }: { verification: Verification; receipt: Receipt }) {
  const [check, setCheck] = useState<Exchange<ReceiptCheck> | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function run(scenario: "current" | "upstream_edit") {
    setBusy(scenario);
    setCheck(await call<ReceiptCheck>("POST", "/sandbox/receipts/verify", { receipt, scenario }));
    setBusy(null);
  }

  const judged = verification.claims.filter((c) => c.status !== "trivial");
  return (
    <div>
      <div className="row" style={{ gap: 10, marginBottom: 8 }}>
        <VerificationBadge v={verification} />
        <span className="muted small">{STATUS_COPY[verification.status].text} Verifier: {verification.verifier}.</span>
      </div>
      {judged.length > 0 && (
        <table className="data" style={{ marginBottom: 16 }}>
          <thead><tr><th>Claim</th><th>Cites</th><th>Verdict</th></tr></thead>
          <tbody>
            {judged.map((c) => (
              <tr key={c.index}>
                <td>{c.text}</td>
                <td className="mono">{c.citations.map((n) => `[${n}]`).join(" ") || "none"}</td>
                <td><span className={`tag ${c.status === "supported" ? "live" : "demo"}`}>{c.status}</span>
                  <div className="muted small">{c.reason}</div></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h4>Signed receipt</h4>
      <dl className="kv">
        <dt>receipt_id</dt><dd>{receipt.id}</dd>
        <dt>issued_at</dt><dd>{receipt.issued_at}</dd>
        <dt>key_id</dt><dd>{receipt.key_id}</dd>
        <dt>signature</dt><dd>{receipt.signature.slice(0, 44)}…</dd>
        <dt>citations</dt><dd>{receipt.payload.citations.map((c) => `[${c.index}] ${c.external_id} · ${c.content_hash.slice(0, 12)}…`).join("  ") || "none"}</dd>
      </dl>
      <p className="muted small" style={{ maxWidth: "80ch" }}>
        Ed25519 over the canonical JSON of the payload. Anyone can check it offline with the public key at{" "}
        <code>/v1/receipts/public-keys</code>. The receipt pins the exact passages (by content hash) the answer relied on.
      </p>
      <div className="row" style={{ marginTop: 8 }}>
        <button type="button" className="btn" disabled={!!busy} onClick={() => run("current")}>
          {busy === "current" ? "Checking…" : "Verify signature and currency"}
        </button>
        <button type="button" className="btn btn-primary" disabled={!!busy} onClick={() => run("upstream_edit")}>
          {busy === "upstream_edit" ? "Simulating…" : "Simulate a policy change (drift)"}
        </button>
      </div>
      {check && !check.ok && <ErrorNotice message={check.error ?? "Check failed"} />}
      {check?.data && <CheckResult r={check.data} />}
    </div>
  );
}

function CheckResult({ r }: { r: ReceiptCheck }) {
  const drift = r.scenario === "upstream_edit";
  return (
    <div className={`notice ${r.signature_valid && r.current ? "" : "warn"}`} style={{ marginTop: 12 }}>
      <div style={{ width: "100%" }}>
        <strong>Signature {r.signature_valid ? "valid" : "INVALID"}</strong>
        {r.signature_valid && (
          <>
            {" · "}
            {r.current
              ? (drift ? "This answer survives the pending revisions: the passages it cited are unchanged."
                : "Current: every cited passage is in the published revision.")
              : `${r.stale_citations} cited passage(s) ${drift ? "would change" : "changed"}: this answer would be flagged stale and the customer notified by webhook.`}
          </>
        )}
        {r.citations.filter((c) => !c.current).map((c) => (
          <div key={c.index} className="grid grid-2" style={{ marginTop: 10 }}>
            <div><div className="muted small">[{c.index}] {c.document_title}: cited at answer time</div>
              <div className="excerpt">{c.cited_text}</div></div>
            <div><div className="muted small">After the revision{c.change_summary ? ` (${c.change_summary})` : ""}</div>
              <div className="excerpt">{c.replaced_by ?? "Passage removed."}</div></div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Intelligence() {
  const [collection, setCollection] = useState<CollectionId>("kestrel-compliance");
  const [ex, setEx] = useState<Exchange<ContradictionsResponse> | null>(null);
  const [loading, setLoading] = useState(false);

  async function scan(id: CollectionId) {
    setCollection(id);
    setLoading(true);
    setEx(await call<ContradictionsResponse>("GET", `/sandbox/contradictions?collection_id=${id}`));
    setLoading(false);
  }

  return (
    <>
      <div className="page-head">
        <h1>Contradiction scan</h1>
        <p>
          Compliance libraries contradict themselves: a bulletin changes a retention period and the schedule it supersedes is
          never reissued. Probative finds statements in different documents that disagree, and tracks which past answers each
          document change invalidates.
        </p>
      </div>
      <section className="card">
        <div className="card-title"><h2>Contradictions</h2></div>
        <div className="row">
          <select value={collection} onChange={(e) => setCollection(e.target.value as CollectionId)} aria-label="Collection">
            <option value="kestrel-compliance">Kestrel Payments Compliance Library</option>
            <option value="lumen-developer-docs">Lumen Cloud Developer Docs</option>
            <option value="lumen-it-operations">Lumen IT Operations Library</option>
          </select>
          <button type="button" className="btn btn-primary" onClick={() => scan(collection)} disabled={loading}>
            {loading ? "Scanning…" : "Scan for contradictions"}
          </button>
        </div>
        {loading && <Skeleton lines={3} />}
        {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Scan failed"} />}
        {ex?.data && (
          <>
            <p className="muted small">{ex.data.passages_examined} passages examined · {ex.data.contradictions.length} conflict(s) found.</p>
            {ex.data.contradictions.length === 0 && <div className="empty">No conflicting statements in this collection.</div>}
            {ex.data.contradictions.map((c, i) => (
              <article className="passage" key={i}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{c.explanation}</strong>
                  <span className="tag demo">{c.kind}{c.unit ? ` · ${c.unit.replace("_", " ")}` : ""} · similarity {c.similarity}</span>
                </div>
                <div className="grid grid-2" style={{ marginTop: 8 }}>
                  {[c.a, c.b].map((side, j) => (
                    <div key={j}><div className="muted small">{side.document_title} · {side.section_path}</div>
                      <div className="excerpt">{side.sentence}</div></div>
                  ))}
                </div>
              </article>
            ))}
          </>
        )}
      </section>
      <section className="card">
        <div className="card-title"><h2>Drift</h2></div>
        <p style={{ maxWidth: "80ch" }}>
          Every answer's receipt records the content hash of each passage it cited. When a document is revised, Probative compares
          passage hashes inside the publish transaction: only answers whose cited passage changed are marked stale, a drift
          event lists them, and a signed <code>drift.detected</code> webhook goes out. Try it in the sandbox: ask
          “How quickly do we acknowledge a complaint?”, open the <em>Verification &amp; receipt</em> tab, and simulate the pending policy change.
        </p>
      </section>
    </>
  );
}
