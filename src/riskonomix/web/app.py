"""Same-origin local HTTP adapter. No simulation or economic logic lives here."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import posixpath
import shutil
import tempfile
import zipfile
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, JsonValue
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from riskonomix import Study, StudyResults
from riskonomix.catalog import (
    capability_catalog,
    configuration_directory,
    default_settings,
    model_templates,
)
from riskonomix.config import EmpiricalDefinition, ModelSpec, ROCDefinition, Settings
from riskonomix.empirical import validate_empirical_file
from riskonomix.inputs import TABLES, input_snapshot, load_inputs
from riskonomix.result_views import comparison_payload, result_payload
from riskonomix.roc import load_roc
from riskonomix.web.jobs import JobManager
from riskonomix.web.store import ACTIVE, Store, directory_bytes


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class RunRequest(RequestModel):
    configuration: Settings


class DraftRequest(RequestModel):
    configuration: dict[str, Any]


class ReanalysisRequest(RequestModel):
    overrides: dict[str, Any]


class CatalogResponse(BaseModel):
    version: str
    defaults: Settings
    model_templates: dict[str, ModelSpec]
    capabilities: dict[str, Any]
    input_tables: list[str]


class ProgressStep(RequestModel):
    id: str
    label: str
    state: Literal[
        "waiting",
        "running",
        "completed",
        "reused",
        "not_needed",
        "failed",
        "cancelled",
        "interrupted",
    ]
    completed: int | None = None
    total: int | None = None
    unit: str = ""
    detail: str = ""


class RunProgress(RequestModel):
    label: str = "Preparing simulation"
    completed: int | None = None
    total: int | None = None
    unit: str = ""
    steps: list[ProgressStep] = []


class PreparationResponse(RequestModel):
    calibration_models: tuple[str, ...]
    validation_models: tuple[str, ...]
    calibration_n: int
    validation_n: int
    evaluation_n: int


class RunResponse(BaseModel):
    id: str
    kind: str
    status: str
    created_at: str
    updated_at: str
    config: Settings
    progress: RunProgress
    error: str | None
    parent_id: str | None
    bytes: int
    has_results: bool
    has_report: bool


class InputResponse(BaseModel):
    id: str
    path: str
    kind: str
    filename: str
    bytes: int
    columns: list[str]
    preview: list[dict[str, str]]


class StorageResponse(BaseModel):
    host_path: str
    host_path_resolved: bool
    container_path: str
    bytes: int
    free_bytes: int
    cache_bytes: int
    input_bytes: int
    retention: str


def host_data_path(
    configured: str | None, workdir: str | None, home: str | None, fallback: str
) -> tuple[str, bool]:
    """Describe the bind-mount source as an absolute host path when possible.

    Compose passes the data folder exactly as written, often relative to the
    folder where Compose started. The container cannot inspect the host, so
    relative values are resolved with the host working directory Compose saw.
    """
    if not configured:
        return fallback, True
    if PureWindowsPath(configured).drive:
        return configured, True
    if configured.startswith("/"):
        return posixpath.normpath(configured), True
    if configured == "~" or configured.startswith("~/"):
        if not home:
            return configured, False
        return posixpath.normpath(home + configured[1:]), True
    if not workdir:
        return configured, False
    if PureWindowsPath(workdir).drive:
        return str(PureWindowsPath(workdir, configured)), True
    return posixpath.normpath(posixpath.join(workdir, configured)), True


class StageResponse(BaseModel):
    status: str
    reason: str | None = None


class ComparisonResponse(BaseModel):
    reference: str
    tables: dict[str, list[dict[str, JsonValue]]]


class ResultResponse(BaseModel):
    preparation: PreparationResponse
    title: str
    reference: str
    labels: dict[str, str]
    settings: Settings
    tables: dict[str, list[dict[str, JsonValue]]]
    statuses: dict[str, StageResponse]
    storage: dict[str, JsonValue]
    provenance: dict[str, JsonValue]
    unavailable: list[str]
    scientific_checks: list[dict[str, str | int]]


def finite_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite_json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [finite_json(v) for v in value]
    return value


def create_app(data_dir: Path | str) -> FastAPI:
    root = Path(data_dir).resolve()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = Store(root)
        app.state.manager = JobManager(app.state.store)
        try:
            yield
        finally:
            app.state.manager.close()

    app = FastAPI(title="Riskonomix", version=version("riskonomix"), lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[
            "localhost",
            "127.0.0.1",
            "[::1]",
            "testserver",
            *filter(None, os.getenv("RISKONOMIX_ALLOWED_HOSTS", "").split(",")),
        ],
    )

    @app.post("/api/preparation", response_model=PreparationResponse)
    def preparation(request: RunRequest):
        from riskonomix.preparation import prediction_preparation

        return prediction_preparation(request.configuration).to_dict()

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
            from urllib.parse import urlsplit

            if urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse(
                    {"detail": "Requests must originate from this application"},
                    status_code=403,
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.exception_handler(ValueError)
    async def invalid_value(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(KeyError)
    async def missing_value(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(RuntimeError)
    async def busy(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    def store() -> Store:
        return app.state.store

    def inside(path: str | Path, roots: tuple[Path, ...]) -> Path:
        resolved = Path(path).resolve()
        if not any(resolved.is_relative_to(p.resolve()) for p in roots):
            raise ValueError(
                "Choose a packaged input or upload a file through the application"
            )
        return resolved

    def validated(config: Settings) -> Settings:
        # The web adapter accepts only managed inputs, never arbitrary host paths.
        allowed = (root / "inputs", root / "runs", configuration_directory())
        if config.inputs.directory != "packaged":
            inside(config.inputs.directory, allowed)
        for _, model in config.models.root:
            definition = model.definition
            if isinstance(definition, ROCDefinition):
                inside(definition.curve_path, allowed)
            if isinstance(definition, EmpiricalDefinition):
                inside(definition.scores_path, allowed)
        return Study.from_config(config).validate()

    def bundle(identifier: str) -> Path:
        record = store().get(identifier)
        if not record["bundle"]:
            raise KeyError("This run has no saved numerical result yet")
        return inside(record["bundle"], (root / "runs",))

    def public_run(record: dict) -> RunResponse:
        path = Path(record["bundle"]) if record["bundle"] else None
        return RunResponse(
            **{k: v for k, v in record.items() if k not in {"bundle", "pid"}},
            has_results=bool(path and (path / "tables/summary.parquet").exists()),
            has_report=bool(path and (path / "report.html").exists()),
        )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": version("riskonomix")}

    @app.get("/api/catalog", response_model=CatalogResponse)
    def catalog():
        return CatalogResponse(
            version=version("riskonomix"),
            defaults=default_settings(),
            model_templates=model_templates(),
            capabilities=capability_catalog(),
            input_tables=list(TABLES),
        )

    @app.post("/api/validate", response_model=Settings)
    def validate(request: RunRequest):
        return validated(request.configuration)

    @app.get("/api/draft")
    def get_draft() -> dict[str, Any]:
        return {"configuration": store().draft()}

    @app.put("/api/draft")
    def save_draft(request: DraftRequest) -> dict[str, bool]:
        # Drafts may be incomplete; only submitted runs must pass full validation.
        store().save_draft(request.configuration)
        return {"saved": True}

    @app.get("/api/runs", response_model=list[RunResponse])
    def runs():
        return [public_run(r) for r in store().list_runs()]

    @app.post("/api/runs", response_model=RunResponse, status_code=201)
    def start_run(request: RunRequest):
        settings = validated(request.configuration)
        return public_run(app.state.manager.start(settings.model_dump(mode="json")))

    @app.get("/api/runs/{identifier}", response_model=RunResponse)
    def run(identifier: str):
        return public_run(store().get(identifier))

    @app.post("/api/runs/{identifier}/cancel", response_model=RunResponse)
    def cancel(identifier: str):
        app.state.manager.cancel(identifier)
        return public_run(store().get(identifier))

    @app.post(
        "/api/runs/{identifier}/reanalyze", response_model=RunResponse, status_code=201
    )
    def reanalyze(identifier: str, request: ReanalysisRequest):
        source = StudyResults.load(bundle(identifier))
        allowed = {
            "reference",
            "strategies",
            "economics.willingness_to_pay",
            "economics.confidence_level",
            "psa.ceac_points",
            "presentation.title",
            "presentation.figure_dpi",
        }
        if not request.overrides.keys() <= allowed:
            raise ValueError(
                "These settings require a new simulation; reanalysis changes comparisons and presentation only"
            )
        return public_run(
            app.state.manager.start(
                source.configuration().model_dump(mode="json"),
                kind="reanalysis",
                parent_id=identifier,
                overrides=request.overrides,
            )
        )

    @app.post(
        "/api/runs/{identifier}/report", response_model=RunResponse, status_code=201
    )
    def regenerate_report(identifier: str):
        source = StudyResults.load(bundle(identifier))
        return public_run(
            app.state.manager.start(
                source.configuration().model_dump(mode="json"),
                kind="report",
                parent_id=identifier,
            )
        )

    @app.get("/api/runs/{identifier}/results", response_model=ResultResponse)
    def results(identifier: str) -> dict[str, Any]:
        return finite_json(result_payload(StudyResults.load(bundle(identifier))))

    @app.get("/api/runs/{identifier}/compare", response_model=ComparisonResponse)
    def compare(identifier: str, reference: str) -> dict[str, Any]:
        """Differences against another strategy, from saved results only."""
        source = StudyResults.load(bundle(identifier))
        return finite_json(comparison_payload(source, reference))

    @app.get("/api/runs/{identifier}/configuration", response_model=Settings)
    def run_configuration(identifier: str):
        record = store().get(identifier)
        if record["bundle"]:
            try:
                return StudyResults.load(bundle(identifier)).configuration()
            except ValueError, OSError, KeyError:
                # A killed writer can leave an incomplete manifest. The submitted
                # settings remain independently usable for cancellation/rerun.
                pass
        return Settings.model_validate(record["config"])

    @app.delete("/api/runs/{identifier}")
    def delete_run(identifier: str) -> dict[str, bool]:
        with app.state.manager.mutex:
            record = store().get(identifier)
            if record["status"] in ACTIVE:
                raise RuntimeError("Cancel this run before deleting it")
            if any(
                r["parent_id"] == identifier and r["status"] in ACTIVE
                for r in store().list_runs()
            ):
                raise RuntimeError("A job is using this result")
            if identifier in app.state.manager.processes:
                raise RuntimeError("This worker is finishing; try again shortly")
            # Report jobs share the parent's bundle. Remove their metadata with it.
            removed_root = root / "runs" / identifier
            dependents = [
                r
                for r in store().list_runs()
                if r["id"] != identifier
                and r["bundle"]
                and Path(r["bundle"]).is_relative_to(removed_root)
            ]
            if any(r["status"] in ACTIVE for r in dependents):
                raise RuntimeError("A job is using this result")
            for record in dependents:
                shutil.rmtree(root / "runs" / record["id"])
            shutil.rmtree(root / "runs" / identifier)
            with store().connect() as db:
                db.executemany(
                    "DELETE FROM runs WHERE id=?",
                    [(identifier,), *[(r["id"],) for r in dependents]],
                )
        return {"deleted": True}

    @app.get("/api/storage")
    def storage() -> StorageResponse:
        host_path, resolved = host_data_path(
            os.getenv("RISKONOMIX_HOST_DATA_DIR"),
            os.getenv("RISKONOMIX_HOST_WORKDIR"),
            os.getenv("RISKONOMIX_HOST_HOME"),
            str(root),
        )
        return StorageResponse(
            container_path=str(root),
            host_path=host_path,
            host_path_resolved=resolved,
            bytes=directory_bytes(root),
            input_bytes=directory_bytes(root / "inputs"),
            cache_bytes=directory_bytes(root / "scientific-cache"),
            free_bytes=shutil.disk_usage(root).free,
            retention="Saved runs remain until you delete them. Downloads are separate copies.",
        )

    @app.post("/api/storage/cleanup")
    def cleanup() -> dict[str, int]:
        with app.state.manager.mutex:
            if (
                any(r["status"] in ACTIVE for r in store().list_runs())
                or app.state.manager.processes
            ):
                raise RuntimeError(
                    "Wait for the current job to finish before clearing unused files"
                )
            configurations = [r["config"] for r in store().list_runs()]
            configurations.append(store().draft() or {})

            def strings(value):
                if isinstance(value, str):
                    yield value
                elif isinstance(value, dict):
                    for child in value.values():
                        yield from strings(child)
                elif isinstance(value, list):
                    for child in value:
                        yield from strings(child)

            referenced = {
                Path(value).resolve()
                for value in strings(configurations)
                if value.startswith(str(root / "inputs"))
            }
            freed = 0
            for directory in (root / "inputs").iterdir():
                if directory.is_dir() and not any(
                    p.is_relative_to(directory) for p in referenced
                ):
                    freed += directory_bytes(directory)
                    shutil.rmtree(directory)
            cache = root / "scientific-cache"
            if cache.exists():
                freed += directory_bytes(cache)
                shutil.rmtree(cache)
            return {"freed_bytes": freed}

    @app.get("/api/runs/{identifier}/download")
    def download(
        identifier: str,
        kind: Literal["report", "bundle", "tables", "configuration"] = "report",
    ):
        source = StudyResults.load(bundle(identifier))
        if kind == "report":
            path = source.output_dir / "report.html"
            if not path.exists():
                raise KeyError(
                    "Report unavailable; regenerate it from the saved result"
                )
            return FileResponse(
                path, media_type="text/html", filename="riskonomix-report.html"
            )
        if kind == "configuration":
            return JSONResponse(
                source.configuration(portable=True).model_dump(mode="json"),
                headers={
                    "Content-Disposition": 'attachment; filename="riskonomix.json"'
                },
            )
        temporary = tempfile.TemporaryFile()
        try:
            with zipfile.ZipFile(
                temporary, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                if kind == "bundle":
                    for path in source.output_dir.rglob("*"):
                        if path.is_file():
                            archive.write(
                                path, path.relative_to(source.output_dir).as_posix()
                            )
                    archive.writestr(
                        "riskonomix.json",
                        source.configuration(portable=True).model_dump_json(indent=2),
                    )
                else:
                    for name in (
                        "summary",
                        "clinical_summary",
                        "incremental_outcomes",
                        "nmb",
                        "frontier",
                        "ceac",
                        "psa_summary",
                        "sensitivity",
                        "sensitivity_nmb",
                    ):
                        if (source.output_dir / "tables" / f"{name}.parquet").exists():
                            archive.writestr(
                                f"{name}.csv", source.table(name).write_csv()
                            )
            temporary.seek(0)
        except Exception:
            temporary.close()
            raise

        def chunks():
            while data := temporary.read(1024 * 1024):
                yield data

        return StreamingResponse(
            chunks(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="riskonomix-{kind}.zip"'
            },
            background=BackgroundTask(temporary.close),
        )

    def upload_bytes(file: UploadFile) -> bytes:
        limit = int(os.getenv("RISKONOMIX_UPLOAD_MB", "100")) * 1024**2
        content = file.file.read(limit + 1)
        if len(content) > limit:
            raise ValueError(
                f"File exceeds the configured {limit // 1024**2} MB upload limit"
            )
        return content

    @app.post("/api/inputs", response_model=InputResponse, status_code=201)
    def upload(kind: Literal["roc", "empirical"], file: Annotated[UploadFile, File()]):
        content = upload_bytes(file)
        templates = model_templates()
        definition = templates[kind]["definition"]
        if kind == "roc":
            load_roc(
                ROCDefinition.model_validate(definition),
                default_settings().prediction.endpoint,
                content,
            )
        else:
            validate_empirical_file(content)
        identifier = hashlib.sha256(content).hexdigest()
        target = root / "inputs" / identifier
        target.mkdir(exist_ok=True)
        (target / "source.csv").write_bytes(content)
        rows = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        import itertools

        record = InputResponse(
            id=identifier,
            path=str(target / "source.csv"),
            kind=kind,
            filename=Path(file.filename or "source.csv").name,
            bytes=len(content),
            columns=list(rows.fieldnames or []),
            preview=list(itertools.islice(rows, 8)),
        )
        (target / "metadata.json").write_text(record.model_dump_json(indent=2))
        return record

    @app.get("/api/inputs")
    def inputs() -> list[dict[str, Any]]:
        return [
            json.loads(path.read_text())
            for path in (root / "inputs").glob("*/metadata.json")
        ]

    @app.get("/api/input-templates/{name}")
    def input_template(
        name: Literal["roc_curve", "empirical_pooled", "empirical_age_density"],
    ):
        """Example files in the exact upload format, validated by the test suite."""
        path = Path(__file__).parents[1] / "data" / "templates" / f"{name}.csv"
        return FileResponse(path, media_type="text/csv", filename=f"{name}.csv")

    @app.get("/api/input-tables/{name}")
    def input_table(name: str, directory: str = "packaged", download: bool = False):
        if name not in TABLES:
            raise KeyError("Unknown scientific input table")
        if directory != "packaged":
            inside(directory, (root / "inputs", root / "runs"))
        snapshots = dict(input_snapshot(directory))
        content = snapshots[f"{name}.csv"]
        if download:
            return StreamingResponse(
                iter([content]),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
            )
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        rows = list(reader)
        manifest = json.loads(snapshots["input_manifest.json"])
        return {
            "name": name,
            "columns": reader.fieldnames,
            "rows": len(rows),
            "preview": rows[:25],
            "provenance": manifest["tables"][f"{name}.csv"],
            "replacements": manifest.get("custom_replacements", []),
        }

    @app.post("/api/input-tables")
    def replace_tables(
        files: Annotated[list[UploadFile], File()], directory: str = "packaged"
    ) -> dict[str, str]:
        if directory != "packaged":
            inside(directory, (root / "inputs", root / "runs"))
        snapshots = dict(input_snapshot(directory))
        manifest = json.loads(snapshots["input_manifest.json"])
        changes = []
        for file in files:
            name = Path(file.filename or "").name
            if name not in {f"{n}.csv" for n in TABLES}:
                raise ValueError(
                    "Replacement files must use the original table filenames"
                )
            content = upload_bytes(file)
            rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
            snapshots[name] = content
            manifest["tables"][name].update(
                sha256=hashlib.sha256(content).hexdigest(), rows=len(rows)
            )
            changes.append(
                {
                    "table": name,
                    "origin": "user_supplied",
                    "validation": "Schema and internal consistency only; not scientific validation",
                }
            )
        manifest["custom_replacements"] = [
            *manifest.get("custom_replacements", []),
            *changes,
        ]
        snapshots["input_manifest.json"] = json.dumps(manifest, sort_keys=True).encode()
        identifier = hashlib.sha256(
            b"".join(name.encode() + data for name, data in sorted(snapshots.items()))
        ).hexdigest()
        target = root / "inputs" / identifier
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=root / "inputs") as staging:
                for name, data in snapshots.items():
                    (Path(staging) / name).write_bytes(data)
                load_inputs(staging)
                shutil.copytree(staging, target)
        return {"directory": str(target), "id": identifier}

    @app.get("/api/guides/{guide}")
    def guide(guide: Literal["methods", "developer"]):
        packaged = configuration_directory().parent / "docs" / f"{guide}.html"
        checkout = Path(__file__).resolve().parents[3] / "docs" / f"{guide}.html"
        return FileResponse(
            packaged if packaged.exists() else checkout, media_type="text/html"
        )

    static = Path(__file__).parent / "static"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="frontend")
    else:

        @app.get("/", include_in_schema=False)
        def missing_build():
            return JSONResponse(
                {
                    "detail": "Frontend assets have not been built. Use the completed Docker image or build web/ for development."
                },
                status_code=503,
            )

    return app
