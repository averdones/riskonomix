/** Render docs/methods.md as the application's self-contained methods page. */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import katex from "katex";
import { Marked } from "marked";
import type { Plugin } from "vite";

export const METHODS_SOURCE = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../docs/methods.md",
);
const INPUT_TABLE = /\/processed\/cisnet\/([a-z_0-9]+)\.csv$/;

const STYLE = `
:root{color-scheme:light dark;--text:#1f2937;--muted:#5b6472;--line:#d9dee5;--soft:#f4f6f8;--link:#0b63b0;--page:#fff}
@media(prefers-color-scheme:dark){:root{--text:#e6e9ee;--muted:#a3adba;--line:#343c47;--soft:#1d232b;--link:#7ab8f5;--page:#14181d}}
body{margin:0;background:var(--page);color:var(--text);font:16px/1.65 system-ui,sans-serif}
main{max-width:52rem;margin:0 auto;padding:2.5rem 1.25rem 5rem}
h1,h2,h3{line-height:1.25;margin:2.2em 0 .6em}h1{margin-top:0}h2{border-bottom:1px solid var(--line);padding-bottom:.3em}
a{color:var(--link)}code{background:var(--soft);border-radius:4px;padding:.1em .3em;font-size:.9em}
.table,.equation{overflow-x:auto;margin:1.2em 0}table{border-collapse:collapse;width:100%;font-size:.93em}
th,td{border:1px solid var(--line);padding:.45em .65em;text-align:left;vertical-align:top}th{background:var(--soft)}
figure{margin:1.5em 0}figure svg{width:100%;height:auto}
`;

/** Match GitHub's heading anchors, so one set of links works in both places. */
export const slug = (heading: string) =>
  heading
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .trim()
    .replace(/\s/g, "-");

const math = (source: string, displayMode: boolean) =>
  katex.renderToString(source, {
    displayMode,
    output: "mathml", // Native browser math: no fonts or scripts to download.
    throwOnError: true,
    strict: "error",
  });

export function renderMethods(
  markdown: string,
  readImage: (path: string) => string,
): string {
  const marked = new Marked({
    gfm: true,
    extensions: [
      {
        name: "inlineMath",
        level: "inline",
        start: (source) => source.indexOf("$`"),
        tokenizer(source) {
          const match = /^\$`([^`]+)`\$/.exec(source);
          return match
            ? { type: "inlineMath", raw: match[0], text: match[1] }
            : undefined;
        },
        renderer: (token) => math(token.text, false),
      },
    ],
    renderer: {
      heading({ tokens, depth, text }) {
        return `<h${depth} id="${slug(text)}">${this.parser.parseInline(tokens)}</h${depth}>\n`;
      },
      code({ text, lang }) {
        return lang === "math"
          ? `<div class="equation">${math(text, true)}</div>\n`
          : false;
      },
      image({ href }) {
        return `<figure>${readImage(href)}</figure>`;
      },
      link({ href, tokens }) {
        const label = this.parser.parseInline(tokens);
        if (/^(#|https:)/.test(href)) return `<a href="${href}">${label}</a>`;
        // Repository paths do not exist in the app: active input tables use the
        // app's download, and other files keep their name without a dead link.
        const table = INPUT_TABLE.exec(href);
        return table
          ? `<a href="/api/input-tables/${table[1]}?download=true">${label}</a>`
          : label;
      },
    },
  });
  const body = (marked.parse(markdown, { async: false }) as string)
    .replaceAll("<table>", '<div class="table"><table>')
    .replaceAll("</table>", "</table></div>");
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Riskonomix methods</title><style>${STYLE}</style></head>
<body><main>${body}</main></body></html>
`;
}

export const methodsPage = () =>
  renderMethods(readFileSync(METHODS_SOURCE, "utf8"), (path) =>
    readFileSync(resolve(dirname(METHODS_SOURCE), path), "utf8"),
  );

export function methodsPlugin(): Plugin {
  return {
    name: "riskonomix-methods-page",
    configureServer(server) {
      server.middlewares.use("/methods.html", (_request, response) => {
        response.setHeader("Content-Type", "text/html; charset=utf-8");
        response.end(methodsPage());
      });
    },
    generateBundle() {
      this.emitFile({
        type: "asset",
        fileName: "methods.html",
        source: methodsPage(),
      });
    },
  };
}
