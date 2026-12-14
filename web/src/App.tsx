import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, HardDrive, Moon, Sun } from "lucide-react";
import { stageCounter } from "./lib/progress";
import {
  api,
  ApiError,
  openSession,
  type Demo,
  type Session,
  explicitConfiguration,
  send,
  type Catalog,
  type Configuration,
  type Run,
} from "./api";
import { href, navigate, useRoute } from "./lib/router";
import { useTheme } from "./lib/theme";
import {
  Button,
  ErrorNote,
  IconButton,
  Tooltip,
  TooltipProvider,
} from "./ui/controls";
import { ConfirmDialog, Sheet } from "./ui/overlays";
import { Builder } from "./pages/Builder";
import { Settings } from "./pages/Settings";
import { Runs } from "./pages/Runs";
import { RunDetail } from "./pages/RunDetail";
import { StoragePage } from "./pages/Storage";

export const isActive = (r: Run) =>
  ["running", "cancelling"].includes(r.status);
export type SaveState = "idle" | "saving" | "saved" | "error";

export default function App() {
  const route = useRoute();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [config, setConfig] = useState<Configuration | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const loaded = useRef(false);
  const [ended, setEnded] = useState(false);
  const [busy, setBusy] = useState(false);
  const channel = useRef<BroadcastChannel | null>(null);
  const updateRun = useCallback((run: Run) => {
    setBusy(false);
    setRuns((all) => [run, ...all.filter((r) => r.id !== run.id)]);
  }, []);

  const refreshRuns = useCallback(
    () =>
      api<Run[]>("/runs")
        .then(setRuns)
        .catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => {
    let disposed = false;
    const expire = () => {
      setConfig(null);
      setRuns([]);
      setEnded(true);
    };
    window.addEventListener("demo-ended", expire);
    void openSession()
      .then(async (session) => {
        if (disposed) return;
        if (session.workspace && typeof BroadcastChannel !== "undefined") {
          channel.current = new BroadcastChannel(
            "riskonomix-" + session.workspace,
          );
          channel.current.onmessage = expire;
        }
        const [cat, draft, saved] = await Promise.all([
          api<Catalog>("/catalog"),
          api<{ configuration: Configuration | null }>("/draft"),
          api<Run[]>("/runs"),
        ]);
        if (disposed) return;
        if (session.replaced) {
          navigate({ name: "builder" });
          setError(
            "The previous demo session expired or the service restarted. A fresh session is ready.",
          );
        }
        setBusy(session.busy);
        setCatalog(cat);
        setConfig(
          explicitConfiguration(draft.configuration ?? cat.defaults, cat.defaults),
        );
        setRuns(saved);
      })
      .catch((e) => setError(e.message));
    return () => {
      disposed = true;
      channel.current?.close();
      window.removeEventListener("demo-ended", expire);
    };
  }, []);
  useEffect(() => {
    if (!config || ended) return;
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
  }, [config, ended]);
  const activeRun = runs.find(isActive);
  useEffect(() => {
    if (!activeRun || ended) return;
    const id = activeRun.id;
    let stopped = false;
    let failures = 0;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      let delay = 2000;
      try {
        const current = await api<Run>(`/runs/${id}`);
        if (stopped) return;
        updateRun(current);
        if (!isActive(current)) {
          void refreshRuns();
          return;
        }
        failures = 0;
      } catch (e) {
        if (stopped) return;
        if (
          (e instanceof ApiError && e.status < 500 && e.status !== 429) ||
          ++failures >= 3
        ) {
          setError(`${(e as Error).message} Reload the page to refresh.`);
          return;
        }
        delay =
          e instanceof ApiError && e.retryAfter
            ? 1000 * e.retryAfter
            : 2000 * (failures + 1);
      }
      timer = setTimeout(poll, delay);
    };
    timer = setTimeout(poll, 2000);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [activeRun?.id, ended, refreshRuns, updateRun]);
  useEffect(() => {
    if (!ended && catalog && route.name === "runs") void refreshRuns();
  }, [route.name, catalog, ended, refreshRuns]);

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
      setConfig(explicitConfiguration(c, catalog?.defaults));
      setError(null);
      navigate({ name: "builder" });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (ended)
    return (
      <div className="loading-shell" role="status">
        <Brand />
        <p>Your demo session has ended. Downloaded files are still yours.</p>
        <Button
          variant="primary"
          onClick={() => {
            navigate({ name: "builder" });
            window.location.reload();
          }}
        >
          Start a new session
        </Button>
      </div>
    );

  if (!catalog || !config)
    return (
      <div className="loading-shell">
        <Brand />
        {error ? (
          <>
            <ErrorNote message={error} />
            <Button onClick={() => window.location.reload()}>Try again</Button>
          </>
        ) : (
          <p className="muted">Opening your workspace…</p>
        )}
      </div>
    );
  return (
    <TooltipProvider>
      <Header
        route={route.name}
        activeRun={activeRun}
        demo={catalog.demo}
        onEnded={() => {
          channel.current?.postMessage("ended");
          window.dispatchEvent(new Event("demo-ended"));
        }}
      />
      <main className="workspace">
        <ErrorNote message={error} onDismiss={() => setError(null)} />
        {busy && !activeRun && (
          <p className="muted small" role="status">
            Another visitor is running a job. You can edit your experiment and
            try running it shortly.{" "}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                void api<Session>("/session")
                  .then((session) => setBusy(session.busy))
                  .catch((e) => setError(e.message));
              }}
            >
              Check availability
            </Button>
          </p>
        )}
        {route.name === "builder" && (
          <Builder
            catalog={catalog}
            config={config}
            change={change}
            setConfig={setConfig}
            saveState={saveState}
            activeRun={activeRun}
            onStarted={updateRun}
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
            demo={!!catalog.demo}
            runs={runs}
            refresh={refreshRuns}
            reuseSettings={reuseSettings}
            setError={setError}
          />
        )}
        {route.name === "run" && (
          <RunDetail
            updateRun={updateRun}
            demo={!!catalog.demo}
            key={route.id}
            id={route.id}
            runs={runs}
            reuseSettings={reuseSettings}
          />
        )}
        {route.name === "storage" && (
          <StoragePage
            demo={!!catalog.demo}
            version={catalog.version}
            refreshRuns={refreshRuns}
          />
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
  demo,
  onEnded,
}: {
  onEnded: () => void;
  demo?: Demo | null;
  route: string;
  activeRun?: Run;
}) {
  const [theme, setTheme] = useTheme();
  const progress = activeRun?.progress as
    { label?: string; steps?: { state: string }[] } | undefined;
  const counter = stageCounter(progress?.steps);
  const nav = [
    {
      id: "builder",
      label: "Experiment",
      to: href({ name: "builder" }),
      match: ["builder", "settings"],
    },
    {
      id: "runs",
      label: "Results",
      to: href({ name: "runs" }),
      match: ["runs", "run"],
    },
  ];
  return (
    <header className="app-header">
      <div className="app-header-inner">
        <a
          href={href({ name: "builder" })}
          className="brand-link"
          aria-label="Riskonomix home"
        >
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
          {demo && <DemoBadge demo={demo} onEnded={onEnded} />}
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
            label={
              theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
            }
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          />
        </div>
      </div>
    </header>
  );
}

function DemoBadge({ demo, onEnded }: { demo: Demo; onEnded: () => void }) {
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function endSession() {
    try {
      await api("/session", { method: "DELETE" });
      onEnded();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <>
      <button
        type="button"
        className="demo-badge"
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
      >
        Demo
      </button>
      <Sheet
        open={open}
        close={() => setOpen(false)}
        title="Public demo"
        description="Your temporary workspace is shared between tabs in this browser."
        footer={
          <Button onClick={() => setConfirming(true)}>End session</Button>
        }
      >
        <div className="stack">
          <p>
            Download results you want to keep. This session is deleted after{" "}
            {demo.idle_minutes} minutes of inactivity, or sooner if the service
            restarts or shuts down when idle.
          </p>
          <p>
            One visitor can run a job at a time. Each job has{" "}
            {demo.runtime_seconds} seconds. You can compare up to{" "}
            {demo.strategies} strategies and {demo.models} models across{" "}
            {demo.evaluation.toLocaleString()} women, with room for {demo.runs}{" "}
            runs in {demo.session_mib} MiB.
          </p>
          <p className="muted small">
            Model accuracy, prices and screening schedules are assumptions for
            this simulation. Small samples make estimates less precise.
            The demo uses packaged data and Standard output. Price
            uncertainty is available. Uploads, general sensitivity analyses,
            Detailed output and scientific caching require the local
            application.
          </p>
          <p>
            If you have the source, run <code>docker compose up</code> in the
            Riskonomix folder.{" "}
            <a
              href="https://github.com/averdones/riskonomix#open-the-application"
              target="_blank"
              rel="noreferrer"
            >
              Run the unrestricted application locally ↗
            </a>
          </p>
          <ErrorNote message={error} />
        </div>
      </Sheet>
      <ConfirmDialog
        open={confirming}
        title="End this session?"
        description="This will stop your job and delete your draft and results from the demo, including in other tabs. Downloaded files are unaffected."
        confirm="End session"
        danger
        onCancel={() => setConfirming(false)}
        onConfirm={() => void endSession()}
      />
    </>
  );
}
