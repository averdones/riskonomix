import { expect, test } from "vitest";
import { methodsPage, renderMethods, slug } from "../methods-page";

test("the methods page works offline and has no dead links", () => {
  const html = methodsPage();
  const ids = new Set([...html.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]));
  expect(html).toContain("<math");
  expect(html).not.toMatch(/\$`|<script|<link|<img/);
  for (const [, href] of html.matchAll(/<a href="([^"]+)"/g)) {
    if (href.startsWith("#")) expect(ids).toContain(href.slice(1));
    else
      expect(href).toMatch(
        /^(https:|\/api\/input-tables\/\w+\?download=true$)/,
      );
  }
});

test("invalid equations fail the build", () => {
  expect(() => renderMethods("```math\n\\frac{1\n```", () => "")).toThrow();
});

test("heading anchors match GitHub", () => {
  expect(slug("Women outside the accuracy calculation")).toBe(
    "women-outside-the-accuracy-calculation",
  );
  expect(slug("C-index")).toBe("c-index");
});
