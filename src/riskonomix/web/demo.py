"""Resource policy and ephemeral workspaces for the optional public web demo."""

from __future__ import annotations

import os
import secrets
import shutil
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter

from riskonomix.catalog import default_settings, model_templates
from riskonomix.config import Settings
from riskonomix.web.store import Store, directory_bytes

if TYPE_CHECKING:
    from riskonomix.web.jobs import JobManager

COOKIE = "__Host-riskonomix"
EXPIRED = "This demo session has ended. Start a new session to continue."
BUSY = "The demo is busy running another job. Please try again shortly."
MIB = 1024**2


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    idle_minutes: PositiveInt = 30
    sessions: PositiveInt = 32
    runs: PositiveInt = 6
    session_mib: PositiveInt = 64
    total_mib: PositiveInt = 512
    runtime_seconds: PositiveInt = 180
    request_kib: PositiveInt = 128
    requests_per_minute: PositiveInt = 90
    ip_per_minute: PositiveInt = 240
    global_per_minute: PositiveInt = 1200
    new_sessions_per_minute: PositiveInt = 10
    evaluation: PositiveInt = 2000
    replications: PositiveInt = 10
    preparation: PositiveInt = 1000
    models: PositiveInt = 3
    strategies: int = Field(4, ge=2)
    bootstrap: PositiveInt = 100
    draws: PositiveInt = 1000
    ceac_points: int = Field(2001, ge=2)
    thresholds: PositiveInt = 20
    figure_dpi: PositiveInt = 140

    def check_storage(self, store: Store, *, reserve: int = 0) -> None:
        if directory_bytes(store.root) + reserve > self.session_mib * MIB:
            raise ValueError("Demo storage limit reached. Delete a run to free space.")
        if directory_bytes(store.root.parent) + reserve > self.total_mib * MIB:
            raise ValueError("Demo storage is full. Try again later.")


class Policy:
    def __init__(self):
        self.limits = Limits.model_validate_json(
            os.getenv("RISKONOMIX_DEMO_LIMITS", "{}")
        )
        self.aca = TypeAdapter(bool).validate_python(
            os.getenv("RISKONOMIX_ACA_INGRESS", "0")
        )
        self.defaults = self.preset()
        self.templates = model_templates()
        del self.templates["empirical"]
        self.curve = self.templates["roc"]["definition"]["curve_path"]
        self.check(self.defaults)

    def preset(self) -> Settings:
        """Keep the opening example usable when the operator reduces the limits."""
        limits = self.limits
        raw = default_settings(demo=True).model_dump(mode="json")
        # The reference is first, followed by one strategy per risk model.
        count = min(limits.strategies, 1 + limits.models)
        if count < len(raw["strategies"]):
            specs = raw["strategy_specs"][:count]
            raw["strategy_specs"] = specs
            raw["strategies"] = [s["id"] for s in specs]
            raw["models"] = {
                s["model_id"]: raw["models"][s["model_id"]]
                for s in specs
                if s["model_id"] is not None
            }
            used = {s["policy_id"] for s in specs}
            raw["policies"] = [p for p in raw["policies"] if p["id"] in used]
        population = raw["population"]
        reps = min(population["replications"], limits.replications, limits.evaluation)
        population["replications"] = reps
        for section, key, maximum in (
            ("population", "cohort_n", limits.evaluation // reps),
            ("population", "calibration_n", limits.preparation),
            ("population", "validation_n", limits.preparation),
            ("psa", "draws", limits.draws),
            ("psa", "ceac_points", limits.ceac_points),
            ("prediction", "bootstrap_samples", limits.bootstrap),
            ("presentation", "figure_dpi", limits.figure_dpi),
        ):
            raw[section][key] = min(raw[section][key], maximum)
        wtp = raw["economics"]["willingness_to_pay"]
        raw["economics"]["willingness_to_pay"] = wtp[: limits.thresholds]
        return Settings.model_validate(raw)

    def check(self, settings: Settings) -> None:
        """Check resolved values before reading inputs or preparing any populations."""
        self.check_draft(settings.model_dump(mode="json"))

    def check_draft(self, raw: dict[str, Any]) -> None:
        # Drafts may contain intermediate edits and unused models. Never execute a
        # draft directly. All execution paths re-check fully resolved Settings.
        limits = self.limits
        defaults = self.defaults

        def cap(label, value, maximum):
            if not isinstance(value, int | float) or not 0 <= value <= maximum:
                raise ValueError(f"Demo limit for {label} is {maximum:,}.")

        def group(key):
            value = raw.get(key, {})
            if not isinstance(value, dict):
                raise ValueError(f"Invalid {key} settings")
            return value

        def count(key, maximum):
            values = raw.get(key, [])
            if not isinstance(values, list):
                raise ValueError(f"Invalid {key}")
            cap(key, len(values), maximum)

        # Identifiers and labels can be repeated in thousands of output rows.
        def text_limit(value):
            if isinstance(value, str):
                cap("identifier or label length", len(value), 160)

        text_limit(raw.get("study_name"))
        text_limit(group("presentation").get("title"))
        if group("inputs").get("directory", "packaged") != "packaged":
            raise ValueError("The demo uses packaged inputs only.")
        execution = group("execution")
        for key in (
            "artifacts",
            "use_cache",
            "workers",
            "chunk_size",
            "output_root",
            "cache_root",
        ):
            if key in execution and execution[key] != getattr(defaults.execution, key):
                raise ValueError(f"The demo fixes execution.{key} to its preset value.")
        analyses = raw.get("analyses", [])
        if not isinstance(analyses, list) or any(
            a != "valuation_psa" for a in analyses
        ):
            raise ValueError("Only price uncertainty is available in the demo.")
        models = group("models")
        cap("models", len(models), limits.models)
        for key, model in models.items():
            text_limit(key)
            definition = (
                model.get("definition", {}) if isinstance(model, dict) else None
            )
            if not isinstance(definition, dict):
                raise ValueError("Invalid model definition")
            text_limit(definition.get("label"))
            if (
                "scores_path" in definition
                or definition.get("generator") == "empirical_scores"
                or definition.get("curve_path", self.curve) != self.curve
            ):
                raise ValueError(
                    "The demo supports only the packaged ROC curve and scalar models."
                )
        count("strategies", limits.strategies)
        count("strategy_specs", limits.strategies)
        count("policies", limits.strategies + 2)
        for key in ("policies", "strategy_specs"):
            for row in raw.get(key, []):
                if isinstance(row, dict):
                    text_limit(row.get("id"))
                    text_limit(row.get("label"))
        population = group("population")
        reps = population.get("replications", 1)
        size = population.get("cohort_n", 1)
        cap("replications", reps, limits.replications)
        cap("cohort size", size, limits.evaluation)
        cap("evaluation women", reps * size, limits.evaluation)
        for name in ("calibration_n", "validation_n"):
            cap(name, population.get(name, 0), limits.preparation)
        # Keep preparation work bounded even for a tiny evaluation cohort.
        for section, fields in {
            "population": ("max_candidate_multiplier", "maximum_age"),
            "survival_preparation": ("max_evaluations",),
            "clinical_calibration": ("reference_years", "reference_tumors"),
            "detection_calibration": (
                "reference_histories",
                "validation_histories",
                "maximum_age",
                "max_iterations",
            ),
            "prediction": ("max_iterations",),
            "presentation": ("score_distribution_bins",),
        }.items():
            for key in fields:
                cap(
                    f"{section}.{key}",
                    group(section).get(key, 0),
                    getattr(getattr(defaults, section), key),
                )
        prediction = group("prediction")
        for sub, key in (
            ("auc_defaults", "solver_iterations"),
            ("age_density_allocation", "max_iterations"),
        ):
            values = prediction.get(sub, {})
            if not isinstance(values, dict):
                raise ValueError("Invalid prediction settings")
            cap(
                key, values.get(key, 0), getattr(getattr(defaults.prediction, sub), key)
            )
        cap("prediction horizon", prediction.get("horizon_years", 0), 50)
        cap(
            "bootstrap samples",
            prediction.get("bootstrap_samples", 0),
            limits.bootstrap,
        )
        cap("price draws", group("psa").get("draws", 0), limits.draws)
        cap("CEAC points", group("psa").get("ceac_points", 0), limits.ceac_points)
        cap("figure DPI", group("presentation").get("figure_dpi", 0), limits.figure_dpi)
        for key in ("willingness_to_pay", "utility_ages", "age_bands"):
            entries = group("economics").get(key, [])
            if not isinstance(entries, list):
                raise ValueError(f"Invalid {key}")
            cap(
                key,
                len(entries),
                limits.thresholds if key == "willingness_to_pay" else 100,
            )

    def reusable(self, settings: Settings) -> Settings:
        """Map server-owned snapshots back to the packaged preset for editing."""
        raw = settings.model_dump(mode="json")
        raw["inputs"]["directory"] = "packaged"
        for key in ("output_root", "cache_root"):
            raw["execution"][key] = getattr(self.defaults.execution, key)
        for model in raw["models"].values():
            if "curve_path" in model["definition"]:
                model["definition"]["curve_path"] = self.curve
        return Settings.model_validate(raw)


def policy_from_env() -> Policy | None:
    return (
        Policy()
        if TypeAdapter(bool).validate_python(os.getenv("RISKONOMIX_DEMO", "0"))
        else None
    )


@dataclass
class Workspace:
    store: Store
    # Public generation protects a stale tab after another tab replaces the cookie.
    generation: str = field(default_factory=lambda: secrets.token_hex(16))
    touched: float = field(default_factory=time.monotonic)
    requests: int = 0
    closing: bool = False


class SessionStatus(BaseModel):
    workspace: str | None = None
    replaced: bool = False
    busy: bool = False


class Sessions:
    """Protected by the job manager lock. Tokens never become filesystem names."""

    def __init__(self, manager: JobManager, policy: Policy):
        self.manager = manager
        self.policy = policy
        self.limits = policy.limits
        self.active: dict[str, Workspace] = {}
        self.hits: dict[str, deque[float]] = {}
        # EmptyDir can survive a container restart. Purge only demo workspaces,
        # after obtaining both the application lock and checking for old workers.
        manager.check_worker()
        for path in manager.root.glob("session-*"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)

    def sweep(self, *, shutdown: bool = False):
        with self.manager.mutex:
            now = time.monotonic()
            for token, ws in list(self.active.items()):
                if shutdown or now - ws.touched >= self.limits.idle_minutes * 60:
                    ws.closing = True
                if ws.closing and not ws.requests:
                    self.manager.stop_workspace(ws.store)
                    shutil.rmtree(ws.store.root)
                    del self.active[token]
            self.hits = {
                key: q for key, q in self.hits.items() if q and q[-1] > now - 60
            }

    def throttle(self, key: str, maximum: int):
        now = time.monotonic()
        hits = self.hits.setdefault(key, deque())
        while hits and hits[0] <= now - 60:
            hits.popleft()
        if len(hits) >= maximum:
            raise HTTPException(
                429,
                "Too many demo requests. Try again shortly.",
                headers={"Retry-After": str(int(60 - (now - hits[0])) + 1)},
            )
        hits.append(now)

    def acquire(self, request: Request, *, opening: bool) -> Workspace:
        client = request.client.host if request.client else "unknown"
        if self.policy.aca and (
            forwarded := request.headers.getlist("x-forwarded-for")
        ):
            # Only the rightmost address is appended by Container Apps ingress.
            try:
                client = str(ip_address(forwarded[-1].split(",")[-1].strip()))
            except ValueError:
                raise HTTPException(400, "Invalid ingress address") from None
        with self.manager.mutex:
            self.throttle("global", self.limits.global_per_minute)
            self.throttle("ip:" + client, self.limits.ip_per_minute)
            token = request.cookies.get(COOKIE, "")
            ws = self.active.get(token)
            if ws and time.monotonic() - ws.touched >= self.limits.idle_minutes * 60:
                ws.closing = True
            if not ws or ws.closing:
                if not opening:
                    raise HTTPException(410, EXPIRED)
                self.throttle("new:" + client, self.limits.new_sessions_per_minute)
                self.sweep()
                if (
                    len(self.active) >= self.limits.sessions
                    or directory_bytes(self.manager.root) + MIB
                    > self.limits.total_mib * MIB
                ):
                    raise HTTPException(503, "The demo is full. Try again later.")
                path = Path(tempfile.mkdtemp(dir=self.manager.root, prefix="session-"))
                ws = Workspace(Store(path))
                request.state.replaced = bool(token)
                token = secrets.token_urlsafe(32)
                self.active[token] = ws
                request.state.new_cookie = token
            generation = request.headers.get("x-riskonomix-workspace")
            if (
                not opening
                and (generation is not None or request.method not in {"GET", "HEAD"})
                and generation != ws.generation
            ):
                raise HTTPException(410, EXPIRED)
            self.throttle("session:" + ws.generation, self.limits.requests_per_minute)
            ws.touched = time.monotonic()
            ws.requests += 1
            return ws

    def release(self, ws: Workspace):
        with self.manager.mutex:
            ws.requests -= 1
            if ws.closing:
                self.sweep()

    def status(self, request: Request, response: Response) -> SessionStatus:
        ws: Workspace = request.state.workspace
        if token := getattr(request.state, "new_cookie", None):
            response.set_cookie(
                COOKIE, token, secure=True, httponly=True, samesite="strict"
            )
        with self.manager.mutex:
            busy = self.manager.owner is not None and self.manager.owner is not ws.store
        return SessionStatus(
            workspace=ws.generation,
            replaced=getattr(request.state, "replaced", False),
            busy=busy,
        )


class DemoMiddleware:
    """Authorize before parsing request bodies. Hold ownership through streaming."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from starlette.concurrency import run_in_threadpool
        from starlette.responses import JSONResponse

        if (
            scope["type"] != "http"
            or not scope["path"].startswith("/api/")
            or scope["path"] == "/api/health"
        ):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        sessions: Sessions = request.app.state.sessions
        path = scope["path"].rstrip("/")
        try:
            if request.method in {"POST", "PUT", "PATCH"}:
                if path in {"/api/inputs", "/api/input-tables", "/api/storage/cleanup"}:
                    raise HTTPException(
                        403, "Uploads and cache management are disabled in this demo."
                    )
                if (
                    request.headers.get("content-type", "application/json")
                    .split(";")[0]
                    .strip()
                    .lower()
                    != "application/json"
                ):
                    raise HTTPException(415, "Only JSON requests are supported.")
            maximum = sessions.limits.request_kib * 1024
            length = request.headers.get("content-length", "0")
            if not length.isdecimal() or len(length) > 12 or int(length) > maximum:
                raise HTTPException(413, "Demo request too large.")
            ws = await run_in_threadpool(
                sessions.acquire,
                request,
                opening=path == "/api/session" and request.method == "POST",
            )
        except HTTPException as error:
            return await JSONResponse(
                {"detail": error.detail},
                status_code=error.status_code,
                headers=error.headers,
            )(scope, receive, send)

        request.state.workspace = ws
        remaining = maximum

        async def bounded_receive():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Demo request too large.")
            return message

        try:
            await self.app(scope, bounded_receive, send)
        finally:
            await run_in_threadpool(sessions.release, ws)
