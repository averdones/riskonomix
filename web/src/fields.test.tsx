import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import { afterEach, describe, it, expect, vi } from "vitest";

afterEach(cleanup);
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
  it("never prints undefined for a fixed field without a value", () => {
    render(
      <Fields
        value={undefined}
        schema={{ type: "number", minimum: 50, maximum: 50 }}
        definitions={{}}
        path="reference_age"
        change={vi.fn()}
      />,
    );
    expect(screen.getByText("50 · Fixed assumption")).toBeVisible();
    expect(screen.queryByText(/undefined/)).toBeNull();
  });
  it("matches a variant whose discriminator is an enum", () => {
    render(
      <Fields
        value={{ generator: "parametric_auc", target: 0.7 }}
        schema={{
          oneOf: [
            {
              type: "object",
              title: "GaussianDefinition",
              properties: { generator: { const: "gaussian_cindex" } },
            },
            {
              type: "object",
              title: "AUCDefinition",
              properties: {
                generator: { enum: ["gaussian_auc", "parametric_auc"] },
                target: { type: "number" },
              },
            },
          ],
        }}
        definitions={{}}
        path="definition"
        change={vi.fn()}
      />,
    );
    expect(screen.getByRole("combobox")).toHaveDisplayValue("AUC");
  });
  it("offers one plain-language choice per discriminator value", () => {
    const change = vi.fn();
    render(
      <Fields
        value={{ kind: "binormal_equal" }}
        schema={{
          discriminator: {
            propertyName: "kind",
            mapping: {
              binormal_equal: "#/$defs/Simple",
              lehmann: "#/$defs/Simple",
              binormal_unequal: "#/$defs/Unequal",
            },
          },
          oneOf: [{ $ref: "#/$defs/Simple" }, { $ref: "#/$defs/Unequal" }],
        }}
        definitions={{
          Simple: {
            type: "object",
            properties: { kind: { enum: ["binormal_equal", "lehmann"] } },
          },
          Unequal: {
            type: "object",
            properties: {
              kind: { const: "binormal_unequal" },
              sd_ratio: { type: "number", default: 1.5 },
            },
          },
        }}
        path="roc_family"
        change={change}
      />,
    );
    expect(screen.getAllByRole("option")).toHaveLength(3);
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "binormal_unequal" },
    });
    expect(change).toHaveBeenCalledWith({
      kind: "binormal_unequal",
      sd_ratio: 1.5,
    });
  });
});
