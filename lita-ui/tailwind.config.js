/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        void: "#09090B",
        panel: "#151519",
        panelraised: "#1C1C22",
        hairline: "#303036",
        ink: "#F4F4F5",
        inksoft: "#A1A1AA",
        inkfaint: "#71717A",
        crimson: "#E53945",
        crimsonhover: "#FF4D57",
        crimsonsoft: "rgba(229, 57, 69, 0.15)",
        verify: "#E53945",
        verifysoft: "rgba(229, 57, 69, 0.15)",
        success: "#22C55E",
        successsoft: "rgba(34, 197, 94, 0.15)",
        danger: "#EF4444",
        dangersoft: "rgba(239, 68, 68, 0.15)",
        info: "#38BDF8",
        infosoft: "rgba(56, 189, 248, 0.15)",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};
