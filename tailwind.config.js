// Tailwind is built once into app/platform/static/css/tailwind.css (was compiled in every visitor's browser by the
// play CDN, which broke all styling whenever the CDN was unreachable; FIX-29). Rebuild after changing templates:
//   python build_css.py          (downloads the Tailwind v3 standalone CLI to ../tools the first time)
// The theme below is the one app/platform/static/js/tailwind-config.js gave the play CDN.
module.exports = {
    content: ["./app/**/*.html", "./app/**/*.js", "./app/**/*.py"],
    theme: {
        extend: {
            fontFamily: { sans: ["Inter", "sans-serif"], mono: ["JetBrains Mono", "monospace"] },
            colors: {
                brand: {
                    50: "#eff6ff", 100: "#dbeafe", 200: "#bfdbfe", 300: "#93c5fd", 400: "#60a5fa", 500: "#3b82f6",
                    600: "#2563eb", 700: "#1d4ed8", 800: "#1e40af", 900: "#1e3a8a", 950: "#172554",
                },
                gold: { 400: "#f59e0b", 500: "#d97706" },
            },
        },
    },
};
