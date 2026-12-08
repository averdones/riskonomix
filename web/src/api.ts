import type { components } from "./generated/api";

export type Configuration = components["schemas"]["Settings-Output"];
export type Catalog = components["schemas"]["CatalogResponse"];
export type Run = components["schemas"]["RunResponse"];
export type Input = components["schemas"]["InputResponse"];
export type Model = Configuration["models"][string];
export type Policy = NonNullable<Configuration["policies"]>[number];
export type Strategy = NonNullable<Configuration["strategy_specs"]>[number];
export type Results = components["schemas"]["ResultResponse"];
export type Row = Results["tables"][string][number];

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      ...(init.body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
      ...init.headers,
    },
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(
      Array.isArray(detail)
        ? detail
            .map(
              (e: { loc?: string[]; msg?: string }) =>
                `${(e.loc ?? []).slice(1).join(" › ")}: ${e.msg}`,
            )
            .join("\n")
        : String(detail ?? "The request could not be completed."),
    );
  }
  return data as T;
}
export function send<T>(path: string, body: unknown, method = "POST") {
  return api<T>(path, { method, body: JSON.stringify(body) });
}
export const uid = (prefix: string) =>
  `${prefix}_${crypto.randomUUID().replaceAll("-", "").slice(0, 10)}`;
export const formatNumber = (value: unknown, digits = 2) =>
  typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : "Unavailable";
export const formatBytes = (bytes: number) =>
  bytes < 1024 ** 2
    ? `${formatNumber(bytes / 1024, 1)} KB`
    : bytes < 1024 ** 3
      ? `${formatNumber(bytes / 1024 ** 2, 1)} MB`
      : `${formatNumber(bytes / 1024 ** 3, 1)} GB`;

export function explicitConfiguration(config: Configuration): Configuration {
  const next = structuredClone(config);
  if (!next.strategy_specs?.length) {
    next.policies = [
      {
        id: "shared",
        label: "Shared risk-based screening",
        screening: { ...next.screening },
      },
      {
        id: "usual",
        label: "Conventional screening",
        screening: { ...next.screening },
      },
    ];
    next.strategy_specs = next.strategies.map((id) => ({
      id,
      label:
        id === "conventional"
          ? "Conventional screening"
          : next.models[id].definition.label,
      model_id: id === "conventional" ? null : id,
      policy_id: id === "conventional" ? "usual" : "shared",
    }));
  }
  next.policies ??= [];
  for (const [id, label] of [
    ["shared", "Shared risk-based screening"],
    ["usual", "Conventional screening"],
  ]) {
    if (!next.policies.some((p) => p.id === id))
      next.policies.push({
        id,
        label,
        screening: structuredClone(next.screening),
      });
  }
  return next;
}
