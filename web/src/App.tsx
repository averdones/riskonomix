import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, HardDrive, Moon, Sun } from "lucide-react";
import { stageCounter } from "./lib/progress";
import {
  api,
  explicitConfiguration,
  send,
  type Catalog,
  type Configuration,
  type Run,
} from "./api";
import { href, navigate, useRoute } from "./lib/router";
import { useTheme } from "./lib/theme";
import { ErrorNote, IconButton, Tooltip, TooltipProvider } from "./ui/controls";
import { Builder } from "./pages/Builder";
import { Settings } from "./pages/Settings";
import { Runs } from "./pages/Runs";
import { RunDetail } from "./pages/RunDetail";
import { StoragePage } from "./pages/Storage";

export const isActive = (r: Run) => ["running", "cancelling"].includes(r.status);
export type SaveState = "idle" | "saving" | "saved" | "error";

export default function App() {
  const route = useRoute();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [config, setConfig] = useState<Configuration | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const loaded = useRef(false);

  const refreshRuns = useCallback(
    () =>
      api<Run[]>("/runs")
        .then(setRuns)
        .catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => {
    void Promise.all([
      api<Catalog>("/catalog"),
      api<{ configuration: Configuration | null }>("/draft"),
    ])
      .then(([cat, draft]) => {
        setCatalog(cat);
        setConfig(explicitConfiguration(draft.configuration ?? cat.defaults));
      })
      .catch((e) => setError(e.message));
    void refreshRuns();
  }, [refreshRuns]);
  useEffect(() => {
    if (!config) return;
    if (!loaded.current) {
      loaded.current = true;
      return;
    }
    setSaveState("saving");
    const timer = setTimeout(() => {
      void send("/draft", { configuration: config }, "PUT")
        .then(() => setSaveState("saved"))
        .catch((e) => {
          setSaveState("error");
          setError(`Draft could not be saved: ${e.message}`);
        });
    }, 650);
    return () => clearTimeout(timer);
  }, [config]);
  const activeRun = runs.find(isActive);
  useEffect(() => {
    if (!activeRun) return;
    const timer = setInterval(() => void refreshRuns(), 2000);
    return () => clearInterval(timer);
  }, [activeRun?.id, refreshRuns]);
  useEffect(() => {
    if (route.name === "runs") void refreshRuns();
  }, [route.name, refreshRuns]);

  const change = useCallback(
    (fn: (c: Configuration) => void) =>
      setConfig((c) => {
        if (!c) return c;
        const next = structuredClone(c);
        fn(next);
        return next;
      }),
    [],
  );
  async function reuseSettings(run: Run) {
    try {
      const c = await api<Configuration>(`/runs/${run.id}/configuration`);
      setConfig(explicitConfiguration(c));
      setError(null);
      navigate({ name: "builder" });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!catalog || !config)
    return (
      <div className="loading-shell">
        <Brand />
        {error ? (
          <ErrorNote message={error} />
        ) : (
          <p className="muted">Opening your workspace…</p>
        )}
      </div>
    );
  return (
    <TooltipProvider>
      <Header route={route.name} activeRun={activeRun} />
      <main className="workspace">
        <ErrorNote message={error} onDismiss={() => setError(null)} />
        {route.name === "builder" && (
          <Builder
            catalog={catalog}
            config={config}
            change={change}
            setConfig={setConfig}
            saveState={saveState}
            activeRun={activeRun}
            onStarted={() => void refreshRuns()}
          />
        )}
        {route.name === "settings" && (
          <Settings
            catalog={catalog}
            config={config}
            setConfig={setConfig}
            group={route.group}
          />
        )}
        {route.name === "runs" && (
          <Runs
            runs={runs}
            refresh={refreshRuns}
            reuseSettings={reuseSettings}
            setError={setError}
          />
        )}
        {route.name === "run" && (
          <RunDetail
            key={route.id}
            id={route.id}
            runs={runs}
            refreshRuns={refreshRuns}
            reuseSettings={reuseSettings}
          />
        )}
        {route.name === "storage" && (
          <StoragePage version={catalog.version} refreshRuns={refreshRuns} />
        )}
      </main>
    </TooltipProvider>
  );
}

function Brand() {
  return (
    <span className="brand">
      <svg width="24" height="24" viewBox="0 0 32 32" fill="none" aria-hidden>
        <rect width="32" height="32" rx="9" className="brand-tile" />
        <path
          d="M7 22c7 0 2-12 10-12h8M7 17c7 0 5-5 10-5h8"
          className="brand-stroke"
          strokeWidth="2"
          strokeLinecap="round"
        />
      </svg>
      Riskonomix
    </span>
  );
}

function Header({
  route,
  activeRun,
}: {
  route: string;
  activeRun?: Run;
}) {
  const [theme, setTheme] = useTheme();
  const progress = activeRun?.progress as
    | { label?: string; steps?: { state: string }[] }
    | undefined;
  const counter = stageCounter(progress?.steps);
  const nav = [
    { id: "builder", label: "Experiment", to: href({ name: "builder" }), match: ["builder", "settings"] },
    { id: "runs", label: "Results", to: href({ name: "runs" }), match: ["runs", "run"] },
  ];
  return (
    <header className="app-header">
      <div className="app-header-inner">
        <a href={href({ name: "builder" })} className="brand-link" aria-label="Riskonomix home">
          <Brand />
        </a>
        <nav aria-label="Main navigation" className="main-nav">
          {nav.map((n) => (
            <a
              key={n.id}
              href={n.to}
              className={n.match.includes(route) ? "active" : ""}
              aria-current={n.match.includes(route) ? "page" : undefined}
            >
              {n.label}
            </a>
          ))}
        </nav>
        <div className="header-actions">
          {activeRun && (
            <Tooltip content={String(progress?.label ?? "Simulation running")}>
              <a
                className="job-pill"
                href={href({ name: "run", id: activeRun.id })}
              >
                <span className="pulse" aria-hidden />
                <span className="job-pill-label">
                  {activeRun.status === "cancelling" ? "Stopping" : "Running"}
                </span>
                {counter && (
                  <span className="job-pill-percent">
                    stage {counter.current} of {counter.total}
                  </span>
                )}
              </a>
            </Tooltip>
          )}
          <Tooltip content="Storage">
            <a
              className={`icon-btn ${route === "storage" ? "active" : ""}`}
              href={href({ name: "storage" })}
              aria-label="Storage and application information"
            >
              <HardDrive size={18} />
            </a>
          </Tooltip>
          <Tooltip content="Methods and limitations">
            <a
              className="icon-btn"
              href="/api/guides/methods"
              target="_blank"
              rel="noreferrer"
              aria-label="Scientific methods"
            >
              <BookOpen size={18} />
            </a>
          </Tooltip>
          <IconButton
            icon={theme === "dark" ? Sun : Moon}
            label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          />
        </div>
      </div>
    </header>
  );
}
