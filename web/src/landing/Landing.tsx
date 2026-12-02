import { motion, useScroll, useTransform } from "framer-motion";
import { ArrowRight, Github, Menu, Moon, Sun, X } from "lucide-react";
import { useState } from "react";
import { API_BASE } from "../api";
import { Logo, cn } from "../brand";
import { Hero } from "./Hero";
import { Bento, Developers, Faq, FinalCta, HowItWorks, Integrations, Pricing, Problem, Provenance, Security } from "./Sections";

const LINKS = [
  ["Sources", "#sources"],
  ["Product", "#product"],
  ["How it works", "#how"],
  ["Developers", "#developers"],
  ["Security", "#security"],
  ["Pricing", "#pricing"],
];

function Nav({ onTry, onConsole, onSignup, theme, onToggleTheme }: { onTry: () => void; onConsole: () => void; onSignup: () => void; theme: "light" | "dark"; onToggleTheme: () => void }) {
  const { scrollY } = useScroll();
  const bg = useTransform(scrollY, [0, 80], theme === "light" ? ["rgba(244,242,235,0)", "rgba(244,242,235,0.94)"] : ["rgba(23,26,34,0)", "rgba(23,26,34,0.94)"]);
  const border = useTransform(scrollY, [0, 80], theme === "light" ? ["rgba(32,35,44,0)", "rgba(32,35,44,0.12)"] : ["rgba(235,239,248,0)", "rgba(235,239,248,0.12)"]);
  const [open, setOpen] = useState(false);
  return (
    <motion.header style={{ backgroundColor: bg, borderColor: border }}
      className="fixed inset-x-0 top-0 z-50 border-b backdrop-blur-xl">
      <div className="mx-auto flex h-16 max-w-6xl items-center gap-8 px-6">
        <a href="#" aria-label="Probative home"><Logo /></a>
        <nav className="hidden items-center gap-7 md:flex">
          {LINKS.map(([label, href]) => (
            <a key={href} href={href} onClick={(e) => { e.preventDefault(); document.querySelector(href)?.scrollIntoView({ behavior: "smooth" }); }}
              className="text-[13.5px] text-zinc-400 transition-colors hover:text-zinc-100">{label}</a>
          ))}
        </nav>
        <div className="ml-auto hidden items-center gap-2 md:flex">
          <button onClick={onTry} className="landing-nav-link rounded-full px-3.5 py-1.5 text-[13.5px]">Sandbox</button>
          <button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`} title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}>{theme === "light" ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === "light" ? "Dark" : "Light"}</span></button>
          <button onClick={onConsole} className="rounded-full px-3.5 py-1.5 text-[13.5px] text-zinc-300 hover:text-white">Sign in</button>
          <button onClick={onSignup} className="inline-flex items-center gap-1.5 rounded-full bg-zinc-50 px-4 py-1.5 text-[13.5px] font-medium text-zinc-950 hover:bg-white">
            Start free <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
        <button className="ml-auto rounded-md p-2 text-zinc-300 md:hidden" aria-label="Menu" onClick={() => setOpen(!open)}>
          {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>
      <div className={cn("overflow-hidden border-t border-white/[0.06] bg-ink-950/95 md:hidden", open ? "block" : "hidden")}>
        <div className="flex flex-col gap-1 px-6 py-4">
          {LINKS.map(([label, href]) => (
            <a key={href} href={href} onClick={(e) => { e.preventDefault(); setOpen(false); document.querySelector(href)?.scrollIntoView({ behavior: "smooth" }); }}
              className="py-2 text-[15px] text-zinc-300">{label}</a>
          ))}
          <div className="mt-3 flex gap-2">
            <button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`}>{theme === "light" ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === "light" ? "Dark mode" : "Light mode"}</span></button>
            <button onClick={onConsole} className="flex-1 rounded-full border border-white/12 py-2 text-[14px] text-zinc-100">Sign in</button>
            <button onClick={onSignup} className="flex-1 rounded-full bg-zinc-50 py-2 text-[14px] font-medium text-zinc-950">Start free</button>
          </div>
        </div>
      </div>
    </motion.header>
  );
}

function Footer({ go }: { go: (p: string) => void }) {
  const cols: [string, [string, () => void][]][] = [
    ["Product", [["Sandbox", () => go("playground")], ["Console", () => go("ask")], ["Contradiction scan", () => go("intelligence")]]],
    ["Developers", [["API reference", () => go("reference")], ["Swagger UI", () => window.open(`${API_BASE}/docs`, "_blank")], ["Platform status", () => go("integrations")]]],
  ];
  return (
    <footer className="border-t border-white/[0.06]">
      <div className="mx-auto grid max-w-6xl gap-10 px-6 py-14 md:grid-cols-[1.5fr_1fr_1fr]">
        <div>
          <Logo />
          <p className="mt-4 max-w-xs text-[13.5px] leading-relaxed text-zinc-500">
            Verified, cited, receipted answers from your own policies, with drift alerts when they change.
          </p>
        </div>
        {cols.map(([title, links]) => (
          <div key={title}>
            <div className="text-[13px] font-medium text-zinc-300">{title}</div>
            <ul className="mt-4 space-y-2.5">
              {links.map(([label, fn]) => (
                <li key={label}><button onClick={fn} className="text-[13.5px] text-zinc-500 hover:text-zinc-200">{label}</button></li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="mx-auto flex max-w-6xl items-center justify-between border-t border-white/[0.06] px-6 py-6 text-[12.5px] text-zinc-600">
        <span>© {new Date().getFullYear()} Probative</span>
        <a href="https://github.com/HenryMorganDibie/knowledge-rag-api" target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 hover:text-zinc-300">
          <Github className="h-3.5 w-3.5" /> Source
        </a>
      </div>
    </footer>
  );
}

export function Landing({ go, theme, onToggleTheme }: { go: (p: string) => void; theme: "light" | "dark"; onToggleTheme: () => void }) {
  const onTry = () => go("playground");
  const onConsole = () => go("ask");
  const onSignup = () => go("signup");
  return (
    <div className="landing-page min-h-screen font-sans" data-theme={theme}>
      <Nav onTry={onTry} onConsole={onConsole} onSignup={onSignup} theme={theme} onToggleTheme={onToggleTheme} />
      <main>
        <Hero onTry={onTry} onSignup={onSignup} />
        <Integrations />
        <Problem />
        <Provenance />
        <Bento />
        <HowItWorks />
        <Developers apiBase={API_BASE} />
        <Security />
        <Pricing onSignup={onSignup} />
        <Faq />
        <FinalCta onTry={onTry} onSignup={onSignup} />
      </main>
      <Footer go={go} />
    </div>
  );
}
