import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { Fields } from "./fields";

describe("scientific controls", () => {
  it("shows a fixed mechanism without an editable input", () => {
    render(
      <Fields
        value={0.5}
        schema={{ type: "number", minimum: 0.5, maximum: 0.5 }}
        definitions={{}}
        path="cycle_years"
        change={vi.fn()}
      />,
    );
    expect(screen.queryByRole("spinbutton")).toBeNull();
    expect(screen.getByText("0.5 · Fixed assumption")).toBeVisible();
  });
  it("requires explicit values when switching to a family without schema defaults", () => {
    const change = vi.fn();
    render(
      <Fields
        value={{ kind: "native" }}
        schema={{
          oneOf: [
            {
              type: "object",
              title: "Native",
              properties: { kind: { const: "native" } },
            },
            {
              type: "object",
              title: "Other",
              properties: {
                kind: { const: "other" },
                shape: { type: "number" },
              },
            },
          ],
        }}
        definitions={{}}
        path="distribution"
        change={change}
      />,
    );
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
    expect(change).toHaveBeenCalledWith({ kind: "other" });
  });
});
