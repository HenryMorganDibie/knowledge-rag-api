import { useState } from "react";
import { type Exchange } from "../api";
import { ErrorNotice } from "./common";
import { Head, NeedsScope, useApi, useResource, type Session } from "./Console";

interface Plan {
  key: string; name: string; monthly_price_usd: number | null; included_answers: number | null;
  overage_usd: number | null; connectors: number | null; members: number | null; blurb: string; self_serve: boolean;
}
interface Overview {
  plan: Plan;
  subscription: { status: string | null; has_customer: boolean; current_period_end: string | null };
  period: { start: string; end: string };
  usage: { verified_answers: number; included: number | null; remaining: number | null; overage_answers: number;
           estimated_overage_usd: number; hard_cap: boolean };
  limits: { connectors: { used: number; limit: number | null }; members: { used: number; limit: number | null } };
  checkout_available: boolean;
  plans: Plan[];
}

const SALES_EMAIL = (import.meta.env.VITE_SALES_EMAIL as string | undefined)?.trim();
const fmt = (n: number | null) => (n === null ? "Unlimited" : n.toLocaleString());
const price = (p: Plan) =>
  p.monthly_price_usd === null ? "Custom" : p.monthly_price_usd === 0 ? "Free" : `$${p.monthly_price_usd.toLocaleString()}`;

function Meter({ used, limit }: { used: number; limit: number | null }) {
  const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div className="meter" role="meter" aria-valuenow={used} aria-valuemax={limit ?? undefined} aria-label={`${used} of ${fmt(limit)}`}>
      <span style={{ width: `${limit ? Math.max(pct, 2) : 2}%` }} className={pct >= 90 ? "hot" : undefined} />
    </div>
  );
}

export function ConsoleBilling({ session }: { session: Session }) {
  const api = useApi(session);
  const o = useResource<Overview>(session, session.me.credential.scopes.includes("billing") ? "/v1/billing" : null);
  const [ex, setEx] = useState<Exchange<{ url: string }> | null>(null);
  const flash = new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("checkout");

  async function redirect(path: string, body?: unknown) {
    const r = await api<{ url: string }>("POST", path, body);
    setEx(r);
    if (r.ok && r.data?.url) window.location.href = r.data.url;
  }

  const d = o.data;
  return (
    <NeedsScope session={session} scope="billing">
      <Head title="Plan and usage">
        You are billed for verified answers only. Abstentions, retrieval, ingestion and receipt verification are free.
      </Head>
      {flash === "success" && <div className="notice" role="status"><div><strong>Thank you.</strong> Your plan updates as soon as Stripe confirms the payment.</div></div>}
      {flash === "cancelled" && <div className="notice warn" role="status"><div>Checkout was cancelled. Nothing was charged.</div></div>}
      {ex && !ex.ok && <ErrorNotice message={ex.error ?? "Billing is unavailable."} />}
      {o.ex && !o.ex.ok && <ErrorNotice message={o.ex.error ?? "Could not load billing."} />}
      {d && (
        <>
          <section className="grid grid-3">
            <div className="card">
              <div className="muted small">Current plan</div>
              <div className="stat">{d.plan.name}</div>
              <div className="muted small">{price(d.plan)}{d.plan.monthly_price_usd ? " / month" : ""}
                {d.subscription.status && ` · ${d.subscription.status}`}</div>
              {d.subscription.has_customer && (
                <button type="button" className="btn btn-sm" style={{ marginTop: 10 }} onClick={() => redirect("/v1/billing/portal")}>
                  Invoices and payment method
                </button>
              )}
            </div>
            <div className="card">
              <div className="muted small">Verified answers this period</div>
              <div className="stat">
                {d.usage.verified_answers.toLocaleString()} <span className="muted small">/ {fmt(d.usage.included)}</span>
              </div>
              <Meter used={d.usage.verified_answers} limit={d.usage.included} />
              <div className="muted small" style={{ marginTop: 6 }}>
                {d.usage.hard_cap ? "Answers pause at the allowance." :
                  d.usage.overage_answers ? `${d.usage.overage_answers.toLocaleString()} over, est. $${d.usage.estimated_overage_usd}.` : "Within allowance."}
                {" "}Resets {new Date(d.period.end).toLocaleDateString()}.
              </div>
            </div>
            <div className="card">
              <div className="muted small">Limits</div>
              <div style={{ marginTop: 6 }}>Connectors {d.limits.connectors.used} / {fmt(d.limits.connectors.limit)}</div>
              <Meter used={d.limits.connectors.used} limit={d.limits.connectors.limit} />
              <div style={{ marginTop: 10 }}>Members {d.limits.members.used} / {fmt(d.limits.members.limit)}</div>
              <Meter used={d.limits.members.used} limit={d.limits.members.limit} />
            </div>
          </section>
          <section className="grid grid-2" style={{ marginTop: 16 }}>
            {d.plans.filter((p) => p.key !== d.plan.key && p.key !== "developer").map((p) => (
              <div key={p.key} className="card">
                <div className="card-title"><h2>{p.name}</h2><span className="tag">{price(p)}{p.monthly_price_usd ? "/mo" : ""}</span></div>
                <p className="muted small">{p.blurb}</p>
                <ul className="small plan-list">
                  <li>{fmt(p.included_answers)} verified answers{p.included_answers ? " / month" : ""}</li>
                  {p.overage_usd !== null && <li>${p.overage_usd} per answer beyond that</li>}
                  <li>{fmt(p.connectors).toLowerCase()} connectors, {fmt(p.members).toLowerCase()} members</li>
                </ul>
                <div className="row" style={{ marginTop: 12 }}>
                  {p.self_serve ? (
                    <button type="button" className="btn btn-primary" disabled={!d.checkout_available}
                      onClick={() => redirect("/v1/billing/checkout", { plan: p.key })}>
                      {d.checkout_available ? `Upgrade to ${p.name}` : "Online checkout not enabled yet"}
                    </button>
                  ) : (
                    SALES_EMAIL
                      ? <a className="btn" href={`mailto:${SALES_EMAIL}?subject=Probative%20Enterprise`}>Talk to us</a>
                      : <span className="muted small">Contact us for a quote.</span>
                  )}
                </div>
              </div>
            ))}
          </section>
        </>
      )}
    </NeedsScope>
  );
}
