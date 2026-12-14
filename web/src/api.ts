import type { components } from "./generated/api";

export type Configuration = components["schemas"]["Settings-Output"];
export type Catalog = components["schemas"]["CatalogResponse"];
export type Session = components["schemas"]["SessionStatus"];
export type Demo = components["schemas"]["Limits"];
export type Run = components["schemas"]["RunResponse"];
export type Input = components["schemas"]["InputResponse"];
export type Model = Configuration["models"][string];
export type Policy = NonNullable<Configuration["policies"]>[number];
export type Strategy = NonNullable<Configuration["strategy_specs"]>[number];
export type Results = components["schemas"]["ResultResponse"];
export type Row = Results["tables"][string][number];
export type Storage = components["schemas"]["StorageResponse"];
export type Screening = Policy["screening"];

let workspace: string | null | undefined;
let opening: Promise<Session> | undefined;

// Open once, before any parallel reads, including in React StrictMode.
export function openSession() {
  return (opening ??= send<Session>("/session", {}).then((session) => {
    workspace = session.workspace;
    return session;
  }));
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfter: number,
  ) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}) {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      ...(init.body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
      ...(workspace ? { "X-Riskonomix-Workspace": workspace } : {}),
      ...init.headers,
    },
  });
  if (response.status === 410) window.dispatchEvent(new Event("demo-ended"));
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = data?.detail;
    throw new ApiError(
      Array.isArray(detail)
        ? detail
            .map(
              (e: { loc?: string[]; msg?: string }) =>
                `${(e.loc ?? []).slice(1).join(" › ")}: ${e.msg}`,
            )
            .join("\n")
        : String(detail ?? "The request could not be completed."),
      response.status,
      Number(response.headers.get("Retry-After")),
    );
  }
  return response;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  return (await request(path, init)).json();
}

// Stream unrestricted local exports directly. Demo downloads use the same
// session and expiry handling as the rest of the application.
export function exportAction(
  id: string,
  kind: "report" | "tables" | "bundle",
  setError: (message: string) => void,
) {
  const path = `/runs/${id}/download?kind=${kind}`;
  if (!workspace) return { href: "/api" + path };
  return {
    onSelect: async () => {
      try {
        const response = await request(path);
        const link = document.createElement("a");
        link.download =
          kind === "report"
            ? "riskonomix-report.html"
            : `riskonomix-${kind}.zip`;
        link.href = URL.createObjectURL(await response.blob());
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      } catch (error) {
        setError((error as Error).message);
      }
    },
  };
}
export function send<T>(path: string, body: unknown, method = "POST") {
  return api<T>(path, { method, body: JSON.stringify(body) });
}
export const uid = (prefix: string) =>
  `${prefix}_${crypto.randomUUID().replaceAll("-", "").slice(0, 10)}`;
export function explicitConfiguration(
  config: Configuration,
  defaults?: Configuration,
): Configuration {
  const next = structuredClone(config);
  const usual =
    defaults?.policies?.find((p) => p.id === "usual")?.label ??
    "Conventional screening";
  if (!next.strategy_specs?.length) {
    next.policies = [
      {
        id: "shared",
        label: "Risk-based schedule",
        screening: { ...next.screening },
      },
      {
        id: "usual",
        label: usual,
        screening: { ...next.screening },
      },
    ];
    next.strategy_specs = next.strategies.map((id) => ({
      id,
      label: id === "conventional" ? usual : next.models[id].definition.label,
      model_id: id === "conventional" ? null : id,
      policy_id: id === "conventional" ? "usual" : "shared",
    }));
  }
  next.policies ??= [];
  for (const [id, label] of [
    ["shared", "Risk-based schedule"],
    ["usual", usual],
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
