import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowRight, Bot, Check, ChevronDown, Copy, Database, FileSearch, FileText, Fingerprint, GitBranch, Globe, KeyRound,
  Layers, Link2, Lock, Plug, Radar, Scale, ScanSearch, ShieldCheck, Split, TriangleAlert, X,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { cn } from "../brand";

/* ------------------------------------------------------------------ shared */

function Reveal({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  return (
    <motion.div initial={{ opacity: 0, y: 16 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, margin: "-80px" }}
      transition={{ duration: 0.55, delay, ease: [0.21, 0.47, 0.32, 0.98] }} className={className}>
      {children}
    </motion.div>
  );
}

function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <div className="inline-flex items-center gap-2 font-mono text-[11.5px] uppercase tracking-[0.18em] text-proof-400/90">
      <span className="h-px w-6 bg-gradient-to-r from-transparent to-proof-400/70" />
      {children}
    </div>
  );
}

function SectionHead({ eyebrow, title, sub, center }: { eyebrow: string; title: ReactNode; sub?: ReactNode; center?: boolean }) {
  return (
    <Reveal className={cn("max-w-2xl", center && "mx-auto text-center")}>
      <Eyebrow>{eyebrow}</Eyebrow>
      <h2 className="mt-4 text-[32px] font-semibold leading-[1.1] tracking-[-0.03em] text-gradient sm:text-[42px]">{title}</h2>
      {sub && <p className="mt-4 text-[16px] leading-relaxed text-zinc-400">{sub}</p>}
    </Reveal>
  );
}

function Card({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("border-gradient group relative overflow-hidden rounded-2xl bg-gradient-to-b from-white/[0.035] to-white/[0.01] p-6", className)}>
      <div className="pointer-events-none absolute -top-24 left-1/2 h-48 w-2/3 -translate-x-1/2 rounded-full bg-proof-400/0 blur-3xl transition-colors duration-500 group-hover:bg-proof-400/[0.08]" />
      {children}
    </div>
  );
}

/* ------------------------------------------------------------------ integrations */

const SOURCES = ["SharePoint", "Confluence", "Google Drive", "Box", "Notion", "Your CRM", "Policy registers", "Live web pages",
  "Canvas LMS", "iManage", "NetDocuments", "Document360", "Federal Register", "RSS feeds", "PDF", "Word", "Markdown"];

export function Integrations() {
  return (
    <section className="border-y border-white/[0.06] bg-white/[0.012] py-8">
      <p className="mb-5 text-center text-[12.5px] text-zinc-500">Ingests from wherever your knowledge already lives</p>
      <div className="mask-fade-x overflow-hidden">
        <div className="flex w-max animate-marquee gap-12 pr-12">
          {[...SOURCES, ...SOURCES].map((s, i) => (
            <span key={i} className="whitespace-nowrap text-[17px] font-medium tracking-tight text-zinc-500/90">{s}</span>
          ))}
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ problem */

export function Problem() {
  const items = [
    { icon: ScanSearch, title: "No proof", body: "“The assistant said 14 days” doesn’t survive an audit unless you can show which version of which policy said so." },
    { icon: TriangleAlert, title: "Silent decay", body: "Policies change every week. Every answer given before the change might now be wrong, and nobody knows which." },
    { icon: Split, title: "Self-contradiction", body: "A bulletin supersedes a schedule that is never reissued. Both stay searchable, and both get cited." },
  ];
  return (
    <section className="mx-auto max-w-6xl px-6 py-28">
      <SectionHead eyebrow="The problem" title={<>AI answers are easy.<br />Defensible answers are not.</>}
        sub="Teams already put AI in front of customers and agents. What stops real adoption isn’t fluency. It’s evidence." />
      <div className="mt-14 grid gap-4 md:grid-cols-3">
        {items.map((it, i) => (
          <Reveal key={it.title} delay={i * 0.08}>
            <Card className="h-full">
              <it.icon className="h-5 w-5 text-zinc-400" />
              <h3 className="mt-5 text-[17px] font-medium text-zinc-100">{it.title}</h3>
              <p className="mt-2 text-[14.5px] leading-relaxed text-zinc-400">{it.body}</p>
            </Card>
          </Reveal>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ bento */

function ClaimTable() {
  const rows: [string, boolean, string][] = [
    ["SARs are filed within 30 days of detection.", true, "100% of terms match"],
    ["SARs are filed within 14 days of detection.", false, "14 not in source (says 30)"],
    ["Employees may tell the customer.", false, "negation differs from source"],
  ];
  return (
    <div className="mt-6 space-y-2">
      {rows.map(([claim, ok, why]) => (
        <div key={claim} className="flex items-center gap-3 rounded-lg border border-white/[0.06] bg-ink-900/70 px-3 py-2.5">
          <span className={cn("grid h-5 w-5 shrink-0 place-items-center rounded-full", ok ? "bg-proof-400/15 text-proof-400" : "bg-red-400/15 text-red-400")}>
            {ok ? <Check className="h-3 w-3" strokeWidth={3} /> : <X className="h-3 w-3" strokeWidth={3} />}
          </span>
          <span className={cn("flex-1 text-[13px]", ok ? "text-zinc-200" : "text-zinc-500 line-through decoration-red-400/40")}>{claim}</span>
          <span className="hidden font-mono text-[10.5px] text-zinc-500 sm:block">{why}</span>
        </div>
      ))}
    </div>
  );
}

function ReceiptSnippet() {
  return (
    <pre className="mt-6 overflow-hidden rounded-lg border border-white/[0.06] bg-ink-950/80 p-3.5 font-mono text-[11px] leading-[1.7] text-zinc-400">
{`{
  "receipt_id": "rcpt_7gjc4la5…",
  "verification": { "status": "verified" },
  "citations": [{
    "external_id": "complaints-policy",
    "revision_number": 3,
    `}<span className="text-proof-300">"content_hash": "8a4e79b6…"</span>{`
  }],
  `}<span className="text-zinc-200">"signature": "kW+JgQ2J…"</span>{`
}`}
    </pre>
  );
}

function DriftTimeline() {
  return (
    <div className="mt-6 space-y-3">
      {[
        { t: "Mon", label: "Answer given, cites rev 1", tone: "text-zinc-300", dot: "bg-proof-400" },
        { t: "Tue", label: "Policy revised: rev 2 changes the cited clause", tone: "text-amber-200", dot: "bg-amber-400" },
        { t: "Tue", label: "Receipt marked stale · webhook sent", tone: "text-amber-200/80", dot: "bg-amber-400/60" },
      ].map((e, i) => (
        <div key={i} className="flex items-center gap-3">
          <span className="w-8 font-mono text-[11px] text-zinc-600">{e.t}</span>
          <span className={cn("h-2 w-2 rounded-full", e.dot)} />
          <span className={cn("text-[13px]", e.tone)}>{e.label}</span>
        </div>
      ))}
    </div>
  );
}

function Conflict() {
  return (
    <div className="mt-6 grid grid-cols-2 gap-2">
      {[["Data Retention Schedule", "5 years"], ["Regulatory Bulletin 07", "7 years"]].map(([doc, v]) => (
        <div key={doc} className="rounded-lg border border-white/[0.06] bg-ink-900/70 p-3">
          <div className="truncate text-[11px] text-zinc-500">{doc}</div>
          <div className="mt-1 text-[13px] text-zinc-300">CDD records kept <span className="rounded bg-red-400/10 px-1 text-red-300">{v}</span></div>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ provenance */

const KINDS = [
  { icon: FileText, name: "Documents", body: "PDF, Word, HTML and Markdown, with page and section locators.", tag: "upload · api" },
  { icon: Database, name: "Structured records", body: "Rows from a CRM, register or fee schedule. Citations name the exact fields.", tag: "POST /records" },
  { icon: Globe, name: "Live web sources", body: "Regulator and vendor pages fetched on demand and snapshotted with HTTP provenance.", tag: "refresh · TTL" },
  { icon: Plug, name: "Connectors", body: "SharePoint, Confluence, Drive, Box, Notion and more, synced on a schedule.", tag: "11 systems" },
];

export function Provenance() {
  return (
    <section id="sources" className="mx-auto max-w-6xl scroll-mt-24 px-6 py-28">
      <SectionHead eyebrow="Multi-source provenance" title={<>Not just your documents.<br />Every source, one chain of evidence.</>}
        sub="Register each source with its authority, jurisdiction and licence. Probative keeps where every passage came from, how it was fetched and which version it was, and settles disagreements between sources before an answer is written." />
      <div className="mt-14 grid gap-4 lg:grid-cols-[1fr_1.1fr] [&>*]:min-w-0">
        <div className="grid gap-3 sm:grid-cols-2">
          {KINDS.map((k, i) => (
            <Reveal key={k.name} delay={i * 0.06}>
              <Card className="h-full">
                <div className="flex items-center justify-between gap-2">
                  <k.icon className="h-5 w-5 text-proof-300" />
                  <span className="rounded-full border border-white/10 px-2 py-0.5 font-mono text-[10.5px] text-zinc-500">{k.tag}</span>
                </div>
                <h3 className="mt-4 text-[16px] font-medium text-zinc-100">{k.name}</h3>
                <p className="mt-1.5 text-[14px] leading-relaxed text-zinc-400">{k.body}</p>
              </Card>
            </Reveal>
          ))}
        </div>
        <Reveal delay={0.1}>
          <Card className="h-full">
            <div className="flex items-center gap-2 text-[13px] text-proof-300"><Scale className="h-4 w-4" /> Reconciliation</div>
            <h3 className="mt-3 text-[20px] font-medium tracking-tight text-zinc-50">When sources disagree, precedence decides, and the receipt says why</h3>
            <div className="mt-5 space-y-2.5">
              <div className="rounded-xl border border-proof-400/25 bg-proof-400/[0.06] p-3.5">
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <span className="font-medium text-zinc-100">Money Laundering Regulations</span>
                  <span className="rounded-full bg-proof-400/15 px-2 py-0.5 text-proof-300">regulator · authority 90</span>
                </div>
                <p className="mt-1.5 text-[13.5px] text-zinc-300">Records must be retained for <b className="text-zinc-50">5 years</b> after the relationship ends.</p>
                <div className="mt-2 flex items-center gap-1.5 text-[12px] text-proof-300"><Check className="h-3.5 w-3.5" /> used as evidence</div>
              </div>
              <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5 opacity-80">
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <span className="font-medium text-zinc-300 line-through decoration-zinc-600">KYC Manual (2019)</span>
                  <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-zinc-400">internal · authority 40</span>
                </div>
                <p className="mt-1.5 text-[13.5px] text-zinc-400">Records must be retained for <b>7 years</b> after the relationship ends.</p>
                <div className="mt-2 flex items-center gap-1.5 text-[12px] text-amber-300/90"><X className="h-3.5 w-3.5" /> set aside · rule: authority</div>
              </div>
            </div>
            <div className="mt-5 grid grid-cols-4 gap-2 font-mono text-[10.5px] text-zinc-500">
              {["supersedes", "authority", "effective date", "recency"].map((r, i) => (
                <div key={r} className="rounded-lg border border-white/[0.07] px-2 py-1.5 text-center"><span className="text-zinc-600">{i + 1}.</span> {r}</div>
              ))}
            </div>
            <p className="mt-4 text-[13px] text-zinc-500">Ask “as of” a date to answer from what was in effect then. Unresolvable conflicts are reported, never guessed.</p>
          </Card>
        </Reveal>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ bento */

export function Bento() {
  return (
    <section id="product" className="mx-auto max-w-6xl scroll-mt-24 px-6 py-28">
      <SectionHead eyebrow="The product" title="Evidence-grade answers, end to end"
        sub="Every answer is cited, verified, signed and watched. If any link in that chain breaks, Probative says so." />
      <div className="mt-14 grid gap-4 md:grid-cols-6">
        <Reveal className="md:col-span-4">
          <Card className="h-full">
            <div className="flex items-center gap-2 text-[13px] text-proof-300"><ShieldCheck className="h-4 w-4" /> Claim-level verification</div>
            <h3 className="mt-3 text-[20px] font-medium tracking-tight text-zinc-50">Unsupported sentences never reach the user</h3>
            <p className="mt-2 max-w-lg text-[14.5px] text-zinc-400">Each sentence is checked against the passage it cites. Wrong numbers and flipped obligations are removed, and if nothing survives, Probative declines to answer.</p>
            <ClaimTable />
          </Card>
        </Reveal>
        <Reveal className="md:col-span-2" delay={0.08}>
          <Card className="h-full">
            <div className="flex items-center gap-2 text-[13px] text-proof-300"><Fingerprint className="h-4 w-4" /> Signed receipts</div>
            <h3 className="mt-3 text-[20px] font-medium tracking-tight text-zinc-50">Proof you can check offline</h3>
            <ReceiptSnippet />
          </Card>
        </Reveal>
        <Reveal className="md:col-span-3" delay={0.04}>
          <Card className="h-full" >
            <div id="drift" className="flex scroll-mt-28 items-center gap-2 text-[13px] text-amber-300"><Radar className="h-4 w-4" /> Drift detection</div>
            <h3 className="mt-3 text-[20px] font-medium tracking-tight text-zinc-50">Know which answers a policy change broke</h3>
            <p className="mt-2 text-[14.5px] text-zinc-400">Passage-level, not document-level: editing an uncited section never raises a false alarm.</p>
            <DriftTimeline />
          </Card>
        </Reveal>
        <Reveal className="md:col-span-3" delay={0.1}>
          <Card className="h-full">
            <div className="flex items-center gap-2 text-[13px] text-red-300"><Split className="h-4 w-4" /> Contradiction scan</div>
            <h3 className="mt-3 text-[20px] font-medium tracking-tight text-zinc-50">Find conflicting obligations first</h3>
            <p className="mt-2 text-[14.5px] text-zinc-400">Same subject, same unit, different value, across your whole library.</p>
            <Conflict />
          </Card>
        </Reveal>
        {[
          { icon: Bot, title: "Agents via MCP", body: "AI agents query knowledge with one person’s permissions, and nothing more." },
          { icon: Link2, title: "Lineage API", body: "Trace any cited passage back through its revision and fetch to the upstream system." },
          { icon: Lock, title: "Isolated by design", body: "Row-level security per workspace. Access control fails closed." },
        ].map((f, i) => (
          <Reveal key={f.title} className="md:col-span-2" delay={i * 0.06}>
            <Card className="h-full">
              <f.icon className="h-5 w-5 text-zinc-300" />
              <h3 className="mt-4 text-[16px] font-medium text-zinc-100">{f.title}</h3>
              <p className="mt-1.5 text-[14px] leading-relaxed text-zinc-400">{f.body}</p>
            </Card>
          </Reveal>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ how it works */

export function HowItWorks() {
  const steps = [
    { icon: Link2, title: "Register your sources", body: "Files, records from your systems, live web pages and connectors, each with an authority rank, jurisdiction and licence." },
    { icon: FileSearch, title: "Ask from anywhere", body: "The console, your own apps through the API, or AI agents through MCP. Every caller sees only what they’re allowed to." },
    { icon: ShieldCheck, title: "Reconcile, verify, sign", body: "Conflicting sources are settled by precedence, each claim is checked against its citation, and a receipt pins the exact revisions used." },
    { icon: Radar, title: "Watch for drift", body: "When a cited passage changes, the affected answers are flagged and a signed webhook tells your systems." },
  ];
  return (
    <section id="how" className="mx-auto max-w-6xl scroll-mt-24 px-6 py-28">
      <SectionHead eyebrow="How it works" title="From scattered sources to provable answers in four steps" />
      <div className="relative mt-16">
        <div className="absolute left-[19px] top-2 bottom-2 w-px overflow-hidden bg-white/[0.07] md:left-0 md:right-0 md:top-[19px] md:bottom-auto md:h-px md:w-auto">
          <div className="absolute h-24 w-px animate-beam bg-gradient-to-b from-transparent via-proof-400 to-transparent md:hidden" />
        </div>
        <div className="grid gap-10 md:grid-cols-4 md:gap-6">
          {steps.map((s, i) => (
            <Reveal key={s.title} delay={i * 0.1} className="relative pl-14 md:pl-0">
              <div className="absolute left-0 top-0 grid h-10 w-10 place-items-center rounded-full border border-white/10 bg-ink-900 text-proof-300 shadow-[0_0_24px_-6px_rgba(74,222,158,0.5)] md:relative">
                <s.icon className="h-[18px] w-[18px]" />
              </div>
              <div className="font-mono text-[11px] text-zinc-600 md:mt-6">0{i + 1}</div>
              <h3 className="mt-1 text-[16.5px] font-medium text-zinc-100">{s.title}</h3>
              <p className="mt-2 text-[14px] leading-relaxed text-zinc-400">{s.body}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ developers */

const SNIPPETS: Record<string, string> = {
  curl: `curl https://api.probative.dev/v1/ask \\
  -H "Authorization: Bearer $PROBATIVE_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"query": "When must a SAR be filed?"}'`,
  python: `from probative import Probative, verify_receipt_offline

client = Probative(BASE_URL, api_key=PROBATIVE_KEY)
answer = client.ask("When must a SAR be filed?")

print(answer["answer"], answer["verification"]["status"])
assert verify_receipt_offline(answer["receipt"], client.public_keys())`,
  typescript: `import { Probative, verifyReceiptOffline } from "@probative/sdk";

const probative = new Probative({ baseUrl, apiKey });
const answer = await probative.ask("When must a SAR be filed?");

await verifyReceiptOffline(answer.receipt, await probative.publicKeys()); // true`,
  records: `# Push rows from a system of record: no documents needed
client.create_source("fee-schedule", "Fee schedule", kind="records", authority=70)
client.push_records("fee-schedule", [
    {"id": "wire-intl", "title": "International wire fee",
     "fields": {"fee": "25 USD", "waived_for": "Premier accounts"}},
])

answer = client.ask("What does an international wire cost?")
answer["citations"][0]["record"]   # {"record_id": "wire-intl", "matched_fields": ["fee"], ...}`,
  mcp: `{
  "mcpServers": {
    "probative": {
      "type": "http",
      "url": "https://api.probative.dev/mcp",
      "headers": { "Authorization": "Bearer <user token>" }
    }
  }
}`,
};

export function Developers({ apiBase }: { apiBase: string }) {
  const [tab, setTab] = useState<keyof typeof SNIPPETS>("python");
  const [copied, setCopied] = useState(false);
  const code = SNIPPETS[tab].split("https://api.probative.dev").join(apiBase || "https://api.probative.dev");
  return (
    <section id="developers" className="mx-auto max-w-6xl scroll-mt-24 px-6 py-28">
      <div className="grid items-center gap-14 lg:grid-cols-[1fr_1.15fr] [&>*]:min-w-0">
        <div>
          <SectionHead eyebrow="For developers" title="One API. Every answer comes with its proof."
            sub="REST, MCP for agents, and Python and TypeScript SDKs that verify receipts offline. Mint per-user tokens so browsers and agents inherit exactly one person’s access." />
          <ul className="mt-8 space-y-3 text-[14.5px] text-zinc-300">
            {[
              [KeyRound, "Scoped API keys and short-lived user tokens"],
              [Layers, "OpenAI, Anthropic, Gemini or fully offline extractive mode"],
              [GitBranch, "Signed webhooks with retries for drift events"],
            ].map(([Icon, t]) => {
              const I = Icon as typeof KeyRound;
              return <li key={t as string} className="flex items-center gap-3"><I className="h-4 w-4 text-proof-400" />{t as string}</li>;
            })}
          </ul>
        </div>
        <Reveal>
          <div className="border-gradient overflow-hidden rounded-2xl bg-ink-900/80 shadow-glow">
            <div className="flex items-center gap-1 border-b border-white/[0.06] px-3 py-2">
              {(Object.keys(SNIPPETS) as (keyof typeof SNIPPETS)[]).map((k) => (
                <button key={k} onClick={() => setTab(k)}
                  className={cn("rounded-md px-3 py-1.5 font-mono text-[12px] transition-colors", tab === k ? "bg-white/[0.08] text-zinc-100" : "text-zinc-500 hover:text-zinc-300")}>
                  {k === "typescript" ? "TypeScript" : k === "mcp" ? "MCP" : k === "curl" ? "cURL" : k === "records" ? "Records" : "Python"}
                </button>
              ))}
              <button aria-label="Copy code" onClick={() => { void navigator.clipboard?.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1400); }}
                className="ml-auto rounded-md p-1.5 text-zinc-500 hover:bg-white/[0.06] hover:text-zinc-200">
                {copied ? <Check className="h-4 w-4 text-proof-400" /> : <Copy className="h-4 w-4" />}
              </button>
            </div>
            <AnimatePresence mode="wait">
              <motion.pre key={tab} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.15 }}
                className="min-h-[230px] overflow-x-auto p-5 font-mono text-[12.5px] leading-[1.75] text-zinc-300">{code}</motion.pre>
            </AnimatePresence>
          </div>
        </Reveal>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ security */

export function Security() {
  const items = [
    ["Tenant isolation", "Every query is filtered by tenant, and Postgres row-level security enforces it underneath."],
    ["Fail-closed access", "No identity means public documents only. User tokens can’t widen their own groups."],
    ["Secrets encrypted", "Connector credentials and webhook secrets are encrypted at rest and never returned."],
    ["SSRF guarded", "Tenant-supplied URLs must be public HTTPS; every redirect hop is re-checked."],
    ["Privacy by default", "Receipts store hashes, not question text, unless a workspace opts in."],
    ["Independent timestamps", "Receipts are batched into Merkle roots and can be anchored on Solana."],
  ];
  return (
    <section id="security" className="relative scroll-mt-24 overflow-hidden border-y border-white/[0.06] bg-white/[0.012] py-28">
      <div className="pointer-events-none absolute inset-0 bg-grid opacity-40 mask-fade-b" />
      <div className="relative mx-auto max-w-6xl px-6">
        <SectionHead eyebrow="Security" title="Built for teams that get audited" center />
        <div className="mt-14 grid gap-px overflow-hidden rounded-2xl border border-white/[0.07] bg-white/[0.07] sm:grid-cols-2 lg:grid-cols-3">
          {items.map(([t, b], i) => (
            <Reveal key={t} delay={(i % 3) * 0.06} className="bg-ink-950 p-7">
              <ShieldCheck className="h-5 w-5 text-proof-400" />
              <h3 className="mt-4 text-[15.5px] font-medium text-zinc-100">{t}</h3>
              <p className="mt-1.5 text-[14px] leading-relaxed text-zinc-400">{b}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ pricing */

export function Pricing({ onSignup }: { onSignup: () => void }) {
  const plans = [
    { name: "Developer", price: "Free", note: "no card required", cta: "Start free", features: ["1,000 verified answers / month", "Every source type, 1 connector", "Signed receipts and lineage", "API, SDKs and MCP"] },
    { name: "Team", price: "$299", note: "per month", cta: "Start free, upgrade anytime", featured: true, features: ["10,000 verified answers included", "$0.02 per answer after that", "5 connectors, 25 members", "Drift webhooks"] },
    { name: "Business", price: "$1,500", note: "per month", cta: "Start free, upgrade anytime", features: ["100,000 verified answers included", "$0.01 per answer after that", "Unlimited connectors and members", "On-chain receipt anchoring"] },
    { name: "Enterprise", price: "From $40k", note: "per year", cta: "Start with a pilot", features: ["Private or VPC deployment", "Custom connectors and SLAs", "Data residency", "Security review support"] },
  ];
  return (
    <section id="pricing" className="mx-auto max-w-6xl scroll-mt-24 px-6 py-28">
      <SectionHead eyebrow="Pricing" title="Pay for verified answers, not seats" center
        sub="Abstentions, retrieval, ingestion and receipt checks are free: if Probative can’t prove it, you aren’t charged for it." />
      <div className="mt-14 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {plans.map((p, i) => (
          <Reveal key={p.name} delay={i * 0.06}>
            <div className={cn("border-gradient relative flex h-full flex-col rounded-2xl p-6",
              p.featured ? "bg-gradient-to-b from-proof-400/[0.09] to-white/[0.01] shadow-glow" : "bg-white/[0.02]")}>
              {p.featured && <span className="absolute right-5 top-5 rounded-full bg-proof-400/15 px-2.5 py-1 text-[11px] font-medium text-proof-300">Most teams</span>}
              <div className="text-[14px] font-medium text-zinc-300">{p.name}</div>
              <div className="mt-4 text-[32px] font-semibold tracking-tight text-zinc-50">{p.price}</div>
              <div className="text-[13px] text-zinc-500">{p.note}</div>
              <ul className="mt-6 flex-1 space-y-3">
                {p.features.map((f) => (
                  <li key={f} className="flex items-start gap-2.5 text-[13.5px] text-zinc-300">
                    <Check className="mt-0.5 h-4 w-4 shrink-0 text-proof-400" /> {f}
                  </li>
                ))}
              </ul>
              <button onClick={onSignup}
                className={cn("mt-8 rounded-full px-4 py-2.5 text-[13.5px] font-medium transition",
                  p.featured ? "bg-zinc-50 text-zinc-950 hover:bg-white" : "border border-white/12 text-zinc-100 hover:bg-white/[0.06]")}>
                {p.cta}
              </button>
            </div>
          </Reveal>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ faq */

const FAQ: [string, string][] = [
  ["How is this different from a chatbot over our documents?", "A chatbot gives you fluent text. Probative gives you evidence: every sentence is tied to a specific passage of a specific source revision, checked, and signed. When that passage changes, you find out."],
  ["Does my knowledge have to be documents?", "No. Push structured records straight from your systems (each field becomes citable), register public web pages that Probative fetches and snapshots, connect SharePoint or Confluence, or upload files. All of them share one provenance chain."],
  ["What happens when two sources disagree?", "Probative detects conflicting statements and applies a fixed precedence: an explicit supersedes link, then source authority, then effective date, then recency. The losing passage is set aside before the answer is written, and the receipt records which rule decided. Ties are reported, not guessed."],
  ["What happens when the knowledge base doesn’t contain the answer?", "Probative abstains instead of guessing, and records the abstention on a receipt. Repeated unanswered questions show up as coverage gaps so you know what to document next."],
  ["Which models do you use?", "Your choice of OpenAI, Anthropic or Google Gemini, or a fully offline extractive mode that quotes your documents verbatim. If a model is unavailable, answers fall back to extractive mode rather than failing."],
  ["Can AI agents use it safely?", "Yes. Agents connect over MCP with a short-lived user token, so they see exactly what that person may see and every answer they get is verified and receipted like any other."],
  ["Can someone verify a receipt without trusting you?", "Yes. Receipts are Ed25519-signed over canonical JSON. With our published public key, anyone can verify one offline using the Python or TypeScript SDK."],
];

export function Faq() {
  const [open, setOpen] = useState<number | null>(0);
  return (
    <section id="faq" className="mx-auto max-w-3xl scroll-mt-24 px-6 py-28">
      <SectionHead eyebrow="FAQ" title="Questions, answered (with sources)" center />
      <div className="mt-12 divide-y divide-white/[0.07] rounded-2xl border border-white/[0.07]">
        {FAQ.map(([q, a], i) => (
          <div key={q}>
            <button onClick={() => setOpen(open === i ? null : i)} aria-expanded={open === i}
              className="flex w-full items-center justify-between gap-4 px-6 py-5 text-left text-[15px] font-medium text-zinc-100 hover:bg-white/[0.02]">
              {q}
              <ChevronDown className={cn("h-4 w-4 shrink-0 text-zinc-500 transition-transform", open === i && "rotate-180")} />
            </button>
            <AnimatePresence initial={false}>
              {open === i && (
                <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.25 }} className="overflow-hidden">
                  <p className="px-6 pb-5 text-[14.5px] leading-relaxed text-zinc-400">{a}</p>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ cta + footer */

export function FinalCta({ onTry, onSignup }: { onTry: () => void; onSignup: () => void }) {
  return (
    <section className="px-6 pb-28">
      <Reveal>
        <div className="border-gradient relative mx-auto max-w-5xl overflow-hidden rounded-3xl bg-ink-900 px-8 py-16 text-center sm:py-20">
          <div className="pointer-events-none absolute inset-0 bg-grid opacity-60 mask-fade-b" />
          <div className="pointer-events-none absolute left-1/2 top-0 h-64 w-[700px] -translate-x-1/2 rounded-full bg-[radial-gradient(closest-side,rgba(74,222,158,0.22),transparent)]" />
          <h2 className="relative text-[34px] font-semibold leading-tight tracking-[-0.03em] text-gradient sm:text-[46px]">
            Stop hoping your answers are right.<br className="hidden sm:block" /> Prove it.
          </h2>
          <p className="relative mx-auto mt-5 max-w-xl text-[16px] text-zinc-400">Create a workspace in a minute and get 1,000 verified answers a month free. Or try the sandbox first, no signup.</p>
          <div className="relative mt-9 flex flex-wrap justify-center gap-3">
            <button onClick={onSignup} className="inline-flex items-center gap-2 rounded-full bg-zinc-50 px-6 py-3 text-[14px] font-medium text-zinc-950 hover:bg-white">
              Start free <ArrowRight className="h-4 w-4" />
            </button>
            <button onClick={onTry} className="rounded-full border border-white/12 px-6 py-3 text-[14px] font-medium text-zinc-100 hover:bg-white/[0.06]">
              Try the sandbox
            </button>
          </div>
        </div>
      </Reveal>
    </section>
  );
}
