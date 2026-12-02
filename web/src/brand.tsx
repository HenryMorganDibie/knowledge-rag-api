import { clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export const BRAND = {
  name: "Probative",
  tagline: "The provenance layer for AI answers",
};

export function cn(...inputs: Parameters<typeof clsx>) {
  return twMerge(clsx(inputs));
}

/** Citation brackets around a check: every claim cited, every citation verified. */
export function LogoMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <defs>
        <linearGradient id="pm-g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#8fa8ff" />
          <stop offset="1" stopColor="#3157d5" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="30" height="30" rx="8" fill="#f3f1e9" stroke="url(#pm-g)" strokeWidth="1.5" />
      <path d="M11 8.5H8.5v15H11M21 8.5h2.5v15H21" fill="none" stroke="#171b26" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M12.6 16.4l2.5 2.5 4.6-5.3" fill="none" stroke="url(#pm-g)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5 font-semibold tracking-tight probative-word", className)}>
      <LogoMark />
      <span className="text-[17px]">{BRAND.name}</span>
    </span>
  );
}
