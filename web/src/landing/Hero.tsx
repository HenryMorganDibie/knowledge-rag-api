import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ArrowRight, BadgeCheck, FileText, Fingerprint, GitCommitHorizontal, Play, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "../brand";

const QUESTION = "How quickly do we acknowledge a complaint?";
const STEPS = 4;

function Typewriter({ text, active }: { text: string; active: boolean }) {
  const [n, setN] = useState(active ? 0 : text.length);
  useEffect(() => {
    if (!active) return setN(text.length);
    setN(0);
    const id = setInterval(() => setN((v) => (v >= text.length ? v : v + 1)), 28);
    return () => clearInterval(id);
  }, [active, text]);
  return (
    <span>
      {text.slice(0, n)}
      {active && n < text.length && <span className="ml-px inline-block h-4 w-[2px] translate-y-0.5 animate-pulse bg-proof-400" />}
    </span>
  );
}

/** The product's core loop, animated: ask, cite, verify and sign, then drift. */
export function ProofCard() {
  const reduce = useReducedMotion();
  const [step, setStep] = useState(reduce ? 2 : 0);
  useEffect(() => {
    if (reduce) return;
    const id = setInterval(() => setStep((s) => (s + 1) % STEPS), 3200);
    return () => clearInterval(id);
  }, [reduce]);

  const stale = step === 3;
  return (
    <div className="proof-card-shell relative mx-auto w-full max-w-[560px]">
      <div className="absolute -inset-10 -z-10 rounded-[40px] bg-[radial-gradient(closest-side,rgba(34,197,138,0.22),transparent)] blur-2xl" />
      <div className="border-gradient overflow-hidden rounded-2xl bg-ink-900/90 shadow-glow backdrop-blur">
        <div className="flex items-center gap-2 border-b border-white/[0.06] px-4 py-3">
          <span className="h-2.5 w-2.5 rounded-full bg-white/10" />
          <span className="h-2.5 w-2.5 rounded-full bg-white/10" />
          <span className="h-2.5 w-2.5 rounded-full bg-white/10" />
          <span className="ml-2 font-mono text-[11px] text-zinc-500">POST /v1/ask</span>
          <span className="ml-auto flex gap-1">
            {Array.from({ length: STEPS }).map((_, i) => (
              <span key={i} className={cn("h-1 w-5 rounded-full transition-colors", i <= step ? "bg-proof-400/80" : "bg-white/10")} />
            ))}
          </span>
        </div>

        <div className="proof-card-body space-y-4 p-5">
          <div className="flex items-start gap-3">
            <div className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-white/[0.06] text-[11px] font-medium text-zinc-300">AS</div>
            <div className="rounded-xl rounded-tl-sm bg-white/[0.05] px-3.5 py-2.5 text-[14px] text-zinc-200">
              <Typewriter text={QUESTION} active={step === 0} />
            </div>
          </div>

          <AnimatePresence mode="popLayout">
            {step >= 1 && (
              <motion.div key="answer" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
                transition={{ duration: 0.35 }} className="space-y-3">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-proof-500/15 text-proof-300">
                    <BadgeCheck className="h-4 w-4" />
                  </div>
                  <div className={cn("rounded-xl rounded-tl-sm border px-3.5 py-2.5 text-[14px] leading-relaxed transition-colors duration-500",
                    stale ? "border-amber-400/30 bg-amber-400/[0.06] text-zinc-300" : "border-white/[0.06] bg-white/[0.02] text-zinc-100")}>
                    We acknowledge every complaint in writing within{" "}
                    <span className={cn("rounded px-1 transition-colors duration-500", stale ? "bg-amber-400/15 text-amber-200 line-through decoration-amber-400/60" : "bg-proof-400/10 text-proof-300")}>
                      2 business days
                    </span>{" "}
                    of receipt.
                    <span className="ml-1 inline-grid h-[18px] min-w-[18px] place-items-center rounded-md bg-white/10 px-1 align-[1px] font-mono text-[10.5px] text-zinc-200">1</span>
                  </div>
                </div>

                <div className="proof-source ml-10 flex items-center gap-2.5 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                  <FileText className="h-3.5 w-3.5 text-zinc-400" />
                  <span className="truncate text-[12.5px] text-zinc-300">Complaints Handling Procedure</span>
                  <span className="text-[12px] text-zinc-500">· Acknowledgement</span>
                  <span className="ml-auto rounded-md bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10.5px] text-zinc-400">rev 1</span>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <div className="grid gap-2 sm:grid-cols-2">
            <AnimatePresence>
              {step >= 2 && (
                <motion.div key="verify" initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0 }}
                  className="flex items-center gap-2.5 rounded-lg border border-proof-400/20 bg-proof-400/[0.06] px-3 py-2.5">
                  <BadgeCheck className="h-4 w-4 text-proof-400" />
                  <div className="leading-tight">
                    <div className="text-[12.5px] font-medium text-proof-300">Verified · 1/1 claims</div>
                    <div className="text-[11px] text-zinc-500">every number matches the source</div>
                  </div>
                </motion.div>
              )}
              {step >= 2 && (
                <motion.div key="receipt" initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0 }}
                  transition={{ delay: 0.12 }}
                  className="flex items-center gap-2.5 rounded-lg border border-white/[0.07] bg-white/[0.02] px-3 py-2.5">
                  <Fingerprint className="h-4 w-4 text-zinc-300" />
                  <div className="min-w-0 leading-tight">
                    <div className="truncate font-mono text-[11.5px] text-zinc-200">rcpt_7gjc4la5vljf7c…</div>
                    <div className="text-[11px] text-zinc-500">Ed25519 signed receipt</div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          <AnimatePresence>
            {stale && (
              <motion.div key="drift" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
                className="flex items-start gap-3 rounded-lg border border-amber-400/25 bg-amber-400/[0.07] px-3.5 py-3">
                <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                <div className="text-[12.5px] leading-relaxed text-amber-100/90">
                  <span className="font-medium text-amber-200">Policy revised (rev 2): 2 business days → 1.</span>{" "}
                  This answer is now <span className="font-medium">stale</span>.
                  <span className="mt-1 flex items-center gap-1.5 font-mono text-[11px] text-amber-200/70">
                    <GitCommitHorizontal className="h-3.5 w-3.5" /> drift.detected webhook sent
                  </span>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}

export function Hero({ onTry, onSignup }: { onTry: () => void; onSignup: () => void }) {
  return (
    <section className="landing-hero relative overflow-hidden pb-24 pt-32 sm:pt-40">
      <div className="pointer-events-none absolute inset-0 bg-grid mask-fade-b" />
      <div className="pointer-events-none absolute left-1/2 top-[-280px] h-[620px] w-[1100px] -translate-x-1/2 rounded-full bg-[radial-gradient(closest-side,rgba(74,222,158,0.16),transparent)]" />

      <div className="relative mx-auto grid max-w-6xl items-center gap-16 px-6 lg:grid-cols-[1.05fr_1fr]">
        <div>
          <motion.a href="#sources" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
            className="hero-kicker group inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] py-1 pl-1 pr-3 text-[12.5px] text-zinc-300 hover:border-white/20">
            <span className="rounded-full bg-proof-400/15 px-2 py-0.5 font-medium text-proof-300">New</span>
            Records and live web sources, reconciled by authority
            <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
          </motion.a>

          <motion.h1 initial={{ opacity: 0, y: 12, filter: "blur(6px)" }} animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
            transition={{ duration: 0.6, delay: 0.05 }}
            className="mt-6 text-[44px] font-semibold leading-[1.04] tracking-[-0.035em] sm:text-[64px]">
            <span className="text-gradient">The provenance layer</span>{" "}
            <span className="text-proof-gradient">for AI answers.</span>
          </motion.h1>

          <motion.p initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5, delay: 0.15 }}
            className="mt-6 max-w-xl text-[17px] leading-relaxed text-zinc-400">
            Probative ingests documents, structured records and live web sources, reconciles them when they disagree, and
            returns answers in which every sentence is verified against its source and signed into a receipt. When a source
            changes, you know exactly which answers it broke.
          </motion.p>

          <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5, delay: 0.25 }}
            className="hero-actions mt-9 flex flex-wrap items-center gap-3">
            <button onClick={onSignup}
              className="group inline-flex items-center gap-2 rounded-full bg-zinc-50 px-5 py-2.5 text-[14px] font-medium text-zinc-950 shadow-[0_0_0_1px_rgba(255,255,255,0.1),0_8px_30px_-8px_rgba(74,222,158,0.5)] transition hover:bg-white">
              Start free <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
            </button>
            <button onClick={onTry}
              className="inline-flex items-center gap-2 rounded-full border border-white/12 bg-white/[0.03] px-5 py-2.5 text-[14px] font-medium text-zinc-100 transition hover:bg-white/[0.07]">
              <Play className="h-3.5 w-3.5 fill-current" /> Try the sandbox
            </button>
          </motion.div>

          <div className="hero-points mt-10 flex flex-wrap gap-x-6 gap-y-2 text-[12.5px] text-zinc-500">
            {["Documents, records and live web", "Conflicts resolved by authority", "Every sentence verified", "Signed, verifiable receipts"].map((t) => (
              <span key={t} className="inline-flex items-center gap-1.5">
                <span className="h-1 w-1 rounded-full bg-proof-400" /> {t}
              </span>
            ))}
          </div>
        </div>

        <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.7, delay: 0.2 }}>
          <ProofCard />
        </motion.div>
      </div>
    </section>
  );
}
