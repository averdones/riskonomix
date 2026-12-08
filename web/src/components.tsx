import { type ReactNode, useEffect, useRef, useState } from "react";
import { Dialog } from "radix-ui";
import type { VisualizationSpec } from "vega-embed";
import { formatNumber, type Row } from "./api";

export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const paths: Record<string, ReactNode> = {
    plus: <path d="M12 5v14M5 12h14" />,
    arrow: <path d="m9 5 7 7-7 7" />,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    settings: (
      <>
        <path d="M4 7h16M4 17h16" />
        <circle cx="9" cy="7" r="3" />
        <circle cx="15" cy="17" r="3" />
      </>
    ),
    check: <path d="m5 12 4 4L19 6" />,
    download: (
      <>
        <path d="M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4" />
      </>
    ),
    play: <path d="m8 5 11 7-11 7Z" />,
    file: (
      <>
        <path d="M14 3H5v18h14V8Z" />
        <path d="M14 3v5h5M8 12h8M8 16h6" />
      </>
    ),
    delete: (
      <>
        <path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7" />
      </>
    ),
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    compare: (
      <>
        <rect x="3" y="5" width="7" height="14" rx="2" />
        <rect x="14" y="5" width="7" height="14" rx="2" />
      </>
    ),
    model: (
      <>
        <path d="M3 19h18M5 16c5 0 3-10 7-10s3 10 7 10" />
      </>
    ),
    help: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M9.5 8a2.5 2.5 0 0 1 5 0c0 2-2.5 2-2.5 4M12 16h.01" />
      </>
    ),
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      {paths[name] ?? paths.model}
    </svg>
  );
}
export function Modal({
  title,
  description,
  open,
  close,
  children,
  wide = false,
}: {
  title: string;
  description?: string;
  open: boolean;
  close: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={(v) => !v && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className={`dialog ${wide ? "wide" : ""}`}>
          <div className="dialog-heading">
            <div>
              <Dialog.Title>{title}</Dialog.Title>
              <Dialog.Description>
                {description ?? "Configure this part of your simulation."}
              </Dialog.Description>
            </div>
            <Dialog.Close className="icon-button" aria-label="Close">
              <Icon name="close" />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}
export function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className={`toggle ${checked ? "on" : ""}`}
      onClick={() => onChange(!checked)}
    >
      <span />
    </button>
  );
}
export function ErrorNote({ message }: { message: string | null }) {
  return message ? (
    <div className="error" role="alert">
      {message}
    </div>
  ) : null;
}
export function DataTable({
  rows,
  columns,
  labels = {},
}: {
  rows: Row[];
  columns: [string, string][];
  labels?: Record<string, string>;
}) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {columns.map(([key, label]) => (
              <th key={key}>{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {columns.map(([key]) => (
                <td key={key}>
                  {key === "strategy"
                    ? (labels[String(r[key])] ?? String(r[key]))
                    : typeof r[key] === "number"
                      ? formatNumber(r[key], key.includes("qaly") ? 4 : 2)
                      : r[key] == null
                        ? "Unavailable"
                        : Array.isArray(r[key])
                          ? (r[key] as unknown[])
                              .map((value) => formatNumber(value, 4))
                              .join(" – ")
                          : String(r[key]).replaceAll("_", " ")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function Chart({ spec }: { spec: VisualizationSpec }) {
  const target = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let disposed = false;
    let finalize: (() => void) | undefined;
    if (target.current)
      void import("vega-embed")
        .then(({ default: embed }) =>
          embed(target.current!, spec, {
            actions: {
              export: true,
              source: false,
              compiled: false,
              editor: false,
            },
            renderer: "svg",
          }),
        )
        .then((result) => {
          if (disposed) result.finalize();
          else finalize = result.finalize;
        })
        .catch((e) => {
          if (!disposed) setError(`Chart unavailable: ${String(e)}`);
        });
    return () => {
      disposed = true;
      finalize?.();
    };
  }, [spec]);
  return (
    <>
      <ErrorNote message={error} />
      <div className="chart" ref={target} />
    </>
  );
}
