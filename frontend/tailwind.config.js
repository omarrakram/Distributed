/** @type {import('tailwindcss').Config} */
// Palette derived from the project proposal deck: dark navy, cyan accents,
// green = healthy, amber = warning, red = failure.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: { sans: ['"Inter Variable"', "Inter", "ui-sans-serif", "system-ui", "sans-serif"] },
      colors: {
        navy: {
          950: "#050f1a",
          900: "#081624",
          850: "#0b1c2e",
          800: "#0f2338",
          750: "#132a42",
          700: "#18324d",
          600: "#22405f",
          500: "#2f5275",
        },
        ink: { DEFAULT: "#e7f0fb", muted: "#93a9c2", faint: "#5f7894" },
        cyan: { DEFAULT: "#4fd8d6", soft: "#2a8f97", dim: "#123c45" },
        ok: { DEFAULT: "#6fe3a5", dim: "#123d2e" },
        warn: { DEFAULT: "#f6c768", dim: "#3d3216" },
        bad: { DEFAULT: "#ff8f8f", dim: "#45202a" },
        violet: { DEFAULT: "#b9a3ff", dim: "#2c2650" },
        sky: { DEFAULT: "#9db8ff", dim: "#1d2b52" },
      },
      boxShadow: { panel: "0 0 0 1px rgba(79,216,214,0.06), 0 10px 30px -12px rgba(0,0,0,0.6)" },
      keyframes: {
        dash: { to: { strokeDashoffset: "-24" } },
        pulseRing: { "0%": { opacity: "0.6", transform: "scale(1)" }, "100%": { opacity: "0", transform: "scale(1.8)" } },
      },
      animation: { dash: "dash 1s linear infinite", pulseRing: "pulseRing 1.6s ease-out infinite" },
    },
  },
  plugins: [],
};
