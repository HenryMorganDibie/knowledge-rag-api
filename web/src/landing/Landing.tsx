import { motion, useScroll, useTransform } from "framer-motion";
import { ArrowRight, FileStack, Fingerprint, Github, Menu, Moon, Radar, Sun, X } from "lucide-react";
import { useState } from "react";
import { Logo, cn } from "../brand";
import { Hero } from "./Hero";

const SHORTCUTS = [
  { label: "Ask", detail: "Verify an answer", icon: ArrowRight, page: "ask" },
  { label: "Documents", detail: "Manage source material", icon: FileStack, page: "documents" },
  { label: "Receipts", detail: "Inspect evidence trails", icon: Fingerprint, page: "receipts" },
  { label: "Drift", detail: "Review source changes", icon: Radar, page: "drift" },
];

function Nav({ onTry, onConsole, onSignup, theme, onToggleTheme }: { onTry: () => void; onConsole: () => void; onSignup: () => void; theme: "light" | "dark"; onToggleTheme: () => void }) {
  const { scrollY } = useScroll();
  const bg = useTransform(scrollY, [0, 80], theme === "light" ? ["rgba(244,242,235,0)", "rgba(244,242,235,0.94)"] : ["rgba(23,26,34,0)", "rgba(23,26,34,0.94)"]);
  const border = useTransform(scrollY, [0, 80], theme === "light" ? ["rgba(32,35,44,0)", "rgba(32,35,44,0.12)"] : ["rgba(235,239,248,0)", "rgba(235,239,248,0.12)"]);
  const [open, setOpen] = useState(false);
  return (
    <motion.header style={{ backgroundColor: bg, borderColor: border }} className="fixed inset-x-0 top-0 z-50 border-b backdrop-blur-xl">
      <div className="mx-auto flex h-16 max-w-6xl items-center gap-8 px-6">
        <a href="#" aria-label="Probative home"><Logo /></a>
        <div className="ml-auto hidden items-center gap-2 md:flex">
          <button onClick={onTry} className="landing-nav-link rounded-full px-3.5 py-1.5 text-[13.5px]">Explore sandbox</button>
          <button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`} title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}>{theme === "light" ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === "light" ? "Dark" : "Light"}</span></button>
          <button onClick={onConsole} className="rounded-full px-3.5 py-1.5 text-[13.5px] text-zinc-500 hover:text-zinc-900">Sign in</button>
          <button onClick={onSignup} className="inline-flex items-center gap-1.5 rounded-full bg-zinc-900 px-4 py-1.5 text-[13.5px] font-medium text-white hover:bg-zinc-700">Start free <ArrowRight className="h-3.5 w-3.5" /></button>
        </div>
        <button className="ml-auto rounded-md p-2 text-zinc-500 md:hidden" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}</button>
      </div>
      <div className={cn("overflow-hidden border-t md:hidden", open ? "block" : "hidden")}>
        <div className="flex flex-col gap-2 px-6 py-4">
          <button onClick={() => { setOpen(false); onTry(); }} className="py-2 text-left text-sm">Explore sandbox</button>
          <div className="flex gap-2">
            <button type="button" className="theme-toggle" onClick={onToggleTheme}>{theme === "light" ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === "light" ? "Dark mode" : "Light mode"}</span></button>
            <button onClick={() => { setOpen(false); onConsole(); }} className="flex-1 rounded-full border py-2 text-sm">Sign in</button>
            <button onClick={() => { setOpen(false); onSignup(); }} className="flex-1 rounded-full bg-zinc-900 py-2 text-sm font-medium text-white">Start free</button>
          </div>
        </div>
      </div>
    </motion.header>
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
        <section className="mx-auto max-w-6xl px-6 pb-16 pt-5" aria-label="Workspace shortcuts">
          <div className="mb-4 flex items-center justify-between gap-4">
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-zinc-500">Go straight to</p>
              <p className="mt-1 text-sm text-zinc-500">The essentials. Everything else lives in the workspace tabs.</p>
            </div>
            <button onClick={onConsole} className="hidden items-center gap-1 text-xs font-medium text-zinc-500 transition hover:text-zinc-900 sm:inline-flex">Open workspace <ArrowRight size={13} /></button>
          </div>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            {SHORTCUTS.map(({ label, detail, icon: Icon, page }) => (
              <button key={page} onClick={() => go(page)} className="group flex min-h-[88px] items-center gap-3 border border-zinc-500/15 bg-white/30 px-4 py-3 text-left transition duration-200 hover:-translate-y-0.5 hover:border-blue-500/40 hover:bg-white/70">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-zinc-500/15 text-zinc-500 transition group-hover:border-blue-500/30 group-hover:text-blue-600"><Icon size={16} /></span>
                <span className="min-w-0"><span className="block text-sm font-medium text-zinc-800">{label}</span><span className="mt-0.5 block text-xs text-zinc-500">{detail}</span></span>
                <ArrowRight size={13} className="ml-auto shrink-0 text-zinc-400 opacity-0 transition group-hover:translate-x-0.5 group-hover:opacity-100" />
              </button>
            ))}
          </div>
        </section>
      </main>
      <footer className="border-t border-zinc-500/15">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-6 text-xs text-zinc-500">
          <div className="flex items-center gap-3"><Logo /><span>Verification infrastructure for AI-generated answers.</span></div>
          <div className="flex items-center gap-4"><button onClick={onTry} className="hover:text-zinc-900">Sandbox</button><a href="https://github.com/HenryMorganDibie/knowledge-rag-api" target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 hover:text-zinc-900"><Github size={13} /> Source</a><span>© {new Date().getFullYear()} Probative</span></div>
        </div>
      </footer>
    </div>
  );
}
