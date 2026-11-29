// ESLint for the page's modules and their tests (make test-frontend, CI). Flat config (ESLint 9): the recommended
// rules plus the browser globals the page uses and d3, loaded from the CDN in index.html.
import js from "@eslint/js";

const browser = Object.fromEntries(
  [
    "window", "document", "navigator", "location", "history", "fetch", "localStorage", "sessionStorage",
    "getComputedStyle", "requestAnimationFrame", "cancelAnimationFrame", "setTimeout", "clearTimeout",
    "setInterval", "clearInterval", "console", "URL", "URLSearchParams", "Blob", "FormData", "AbortController",
    "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "HTMLElement", "Node", "Image", "ResizeObserver",
    "MutationObserver", "IntersectionObserver", "performance", "alert", "confirm", "prompt", "structuredClone",
    "globalThis", "d3",
  ].map((name) => [name, "readonly"]),
);

export default [
  js.configs.recommended,
  {
    files: ["public/js/**/*.js", "tests/**/*.mjs"],
    languageOptions: { ecmaVersion: 2023, sourceType: "module", globals: browser },
    rules: {
      "no-unused-vars": ["error", { args: "none", caughtErrors: "none" }],
      "no-empty": ["error", { allowEmptyCatch: true }],
    },
  },
];
