/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        page: "#f3efe6",
        surface: "#fffdf8",
        "surface-subtle": "#f8f3e9",
        ink: {
          DEFAULT: "#1f1f1b",
          secondary: "#59584f",
          muted: "#8a8778",
        },
        border: "#dfd8c9",
        teal: {
          DEFAULT: "#1f7a74",
          dark: "#155954",
          soft: "#dff1ee",
        },
        positive: {
          DEFAULT: "#177a57",
          soft: "#e7f4ee",
        },
        negative: {
          DEFAULT: "#bc4c42",
          soft: "#faebe8",
        },
        warning: "#9e6a1f",
      },
      fontFamily: {
        sans: ["IBM Plex Sans", "ui-sans-serif", "sans-serif"],
        display: ["Space Grotesk", "IBM Plex Sans", "ui-sans-serif", "sans-serif"],
      },
      borderRadius: {
        card: "14px",
        pill: "999px",
      },
      boxShadow: {
        soft: "0 10px 24px rgba(31, 31, 27, 0.06)",
        panel: "0 2px 0 rgba(31, 31, 27, 0.04), 0 14px 28px rgba(31, 31, 27, 0.08)",
      },
    },
  },
  plugins: [],
};
