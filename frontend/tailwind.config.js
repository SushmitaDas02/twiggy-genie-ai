/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        twiggy: {
          50: "#fff7f1",
          100: "#ffeadc",
          200: "#ffd1b4",
          300: "#ffad7d",
          400: "#fb8049",
          500: "#f45b2d",
          600: "#df3e1a",
          700: "#b92d16",
          800: "#922718",
          900: "#772418",
        },
        ink: "#242321",
        muted: "#77736f",
      },
      boxShadow: {
        card: "0 12px 36px rgba(50, 38, 28, 0.07)",
        lift: "0 18px 42px rgba(50, 38, 28, 0.13)",
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};
