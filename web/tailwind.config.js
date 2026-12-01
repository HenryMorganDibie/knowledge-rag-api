/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        sans: ["Geist", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ["Geist Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      colors: {
        ink: { 950: "#07080a", 900: "#0b0c0f", 850: "#101116", 800: "#15161c", 700: "#1e2028", 600: "#2a2d37" },
        proof: { 300: "#86efc4", 400: "#4ade9e", 500: "#22c58a", 600: "#14a372" },
      },
      boxShadow: {
        glow: "0 0 0 1px rgba(255,255,255,0.06), 0 20px 60px -20px rgba(34,197,138,0.25)",
        card: "0 0 0 1px rgba(255,255,255,0.06), 0 1px 0 0 rgba(255,255,255,0.04) inset",
      },
      keyframes: {
        marquee: { from: { transform: "translateX(0)" }, to: { transform: "translateX(-50%)" } },
        shimmer: { from: { backgroundPosition: "0 0" }, to: { backgroundPosition: "-200% 0" } },
        beam: { "0%": { top: "-20%" }, "100%": { top: "110%" } },
      },
      animation: {
        marquee: "marquee 40s linear infinite",
        shimmer: "shimmer 3s linear infinite",
        beam: "beam 3.5s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};
