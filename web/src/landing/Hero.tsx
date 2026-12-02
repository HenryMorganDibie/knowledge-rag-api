import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ArrowDownRight, ArrowRight, BadgeCheck, Fingerprint, GitBranch, ShieldCheck, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";

const STEPS = 4;


export function ProofCard() {
  const reduce = useReducedMotion();
  const [step, setStep] = useState(reduce ? 2 : 0);

  useEffect(() => {
    if (reduce) return;
    const id = window.setInterval(() => setStep((value) => (value + 1) % STEPS), 3600);
    return () => window.clearInterval(id);
  }, [reduce]);

  const stale = step === 3;

  return (
    <div className="evidence-composition" aria-label="Illustration of a source-backed answer and its evidence trail">
      <div className="evidence-index">
        <span>VERIFICATION RUN</span>
        <span>PB / 0248 / 01</span>
      </div>
      <div className="evidence-sheet">
        <div className="evidence-sheet-head">
          <div className="evidence-sheet-brand"><span className="evidence-mark">P.</span><span>PROBATIVE / CLAIM CHECK</span></div>
          <span className="evidence-sheet-date">12 JUN 2026</span>
        </div>

        <div className="evidence-question">
          <span className="evidence-label">QUESTION / 001</span>
          <p>What is our refund window?</p>
        </div>

        <div className="evidence-answer">
          <div className="evidence-answer-top">
            <span className="evidence-label">AI-GENERATED ANSWER</span>
            <AnimatePresence mode="wait">
              <motion.span key={stale ? "stale" : "verified"} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }}
                className={stale ? "evidence-status is-stale" : "evidence-status"}>
                {stale ? <TriangleAlert size={12} /> : <BadgeCheck size={12} />}
                {stale ? "REVIEW REQUIRED" : "VERIFIED"}
              </motion.span>
            </AnimatePresence>
          </div>
          <p className="evidence-answer-copy">
            Customers can request a refund within <mark className={stale ? "is-stale" : ""}>30 days</mark> of purchase.
            <sup>1</sup>
          </p>
          <div className="evidence-citation">
            <div className="evidence-citation-number">1</div>
            <div className="evidence-citation-copy">
              <strong>Customer Refund Policy</strong>
              <span>§ 3.1 · Refund eligibility</span>
            </div>
            <span className="evidence-revision">REV 01</span>
          </div>
        </div>

        <div className="evidence-foot">
          <div className="evidence-foot-item"><Fingerprint size={14} /><span>Signed receipt</span></div>
          <div className="evidence-foot-item"><ShieldCheck size={14} /><span>1 claim checked · 1 source matched</span></div>
          <span className="evidence-hash">SHA-256 · 8A4E…91C2</span>
        </div>
      </div>

      <AnimatePresence>
        {step >= 2 && (
          <motion.div className="evidence-receipt" initial={{ opacity: 0, x: 16, y: 8 }} animate={{ opacity: 1, x: 0, y: 0 }} exit={{ opacity: 0, x: 12 }}
            transition={{ duration: .35 }}>
            <div className="evidence-receipt-icon"><Fingerprint size={17} /></div>
            <div><span>VERIFIABLE RECEIPT</span><strong>rcpt_7gjc4la5vljf7c</strong></div>
            <BadgeCheck size={17} className="evidence-receipt-check" />
          </motion.div>
        )}
      </AnimatePresence>

      <AnimatePresence>
        {stale && (
          <motion.div className="evidence-drift" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 8 }}>
            <div className="evidence-drift-icon"><GitBranch size={15} /></div>
            <div><strong>Source revised · REV 02</strong><span>The cited passage changed. This answer needs review.</span></div>
          </motion.div>
        )}
      </AnimatePresence>
      <div className="evidence-caption"><span>01 — CLAIM MATCHED TO AUTHORITATIVE SOURCE</span><ArrowDownRight size={14} /></div>
    </div>
  );
}

export function Hero({ onTry, onSignup }: { onTry: () => void; onSignup: () => void }) {
  return (
    <section className="landing-hero relative overflow-hidden">
      <div className="hero-rail"><span>AI ANSWER VERIFICATION INFRASTRUCTURE</span><span>CHECK CLAIMS. TRACE SOURCES. PRESERVE RESULTS.</span></div>
      <div className="hero-layout">
        <div className="hero-copy">
          <motion.div initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: .45 }}
            className="hero-kicker"><span className="hero-kicker-dot" /> THE VERIFICATION LAYER FOR AI</motion.div>
          <motion.h1 initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .6, delay: .05 }}>
            Make every AI answer <em>show its work.</em>
          </motion.h1>
          <motion.p className="hero-description" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .5, delay: .14 }}>
            Probative verifies AI-generated claims against your trusted sources, flags contradictions and unsupported statements, and creates a verifiable record of what supports each answer.
          </motion.p>
          <motion.div className="hero-actions" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .5, delay: .22 }}>
            <button onClick={onSignup} className="hero-primary">Create a workspace <ArrowRight size={16} /></button>
            <button onClick={onTry} className="hero-secondary">Explore a verification <ArrowDownRight size={15} /></button>
          </motion.div>
          <div className="hero-assurances">
            <span><BadgeCheck size={14} /> Claim-level verification</span>
            <span><Fingerprint size={14} /> Signed receipts</span>
            <span><GitBranch size={14} /> Source-change tracking</span>
          </div>
        </div>
        <motion.div className="hero-visual" initial={{ opacity: 0, y: 18 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .7, delay: .18 }}>
          <ProofCard />
        </motion.div>
      </div>
      <div className="hero-bottomline"><span>01 / CLAIM</span><span>02 / SOURCE</span><span>03 / CHECK</span><span>04 / RECEIPT</span><span className="hero-bottomline-note">VERIFIED, NOT ASSUMED.</span></div>
    </section>
  );
}
