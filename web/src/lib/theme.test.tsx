import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import {
  applyTheme,
  setTheme,
  storedTheme,
  THEME_KEY,
  useTheme,
} from "./theme";

function Probe() {
  const [theme, set] = useTheme();
  return (
    <button onClick={() => set(theme === "dark" ? "light" : "dark")}>
      {theme}
    </button>
  );
}

describe("theme", () => {
  beforeEach(() => {
    localStorage.clear();
    document.head.innerHTML = '<meta name="theme-color" content="#0b0d12" />';
    applyTheme(storedTheme());
  });

  it("defaults to dark mode", () => {
    expect(storedTheme()).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("persists the selected theme and updates subscribers", () => {
    render(<Probe />);
    expect(screen.getByRole("button")).toHaveTextContent("dark");
    act(() => screen.getByRole("button").click());
    expect(screen.getByRole("button")).toHaveTextContent("light");
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.querySelector('meta[name="theme-color"]')).toHaveAttribute(
      "content",
      "#f7f7fa",
    );
    act(() => setTheme("dark"));
    expect(screen.getByRole("button")).toHaveTextContent("dark");
  });

  it("ignores unknown stored values", () => {
    localStorage.setItem(THEME_KEY, "sepia");
    expect(storedTheme()).toBe("dark");
  });
});
