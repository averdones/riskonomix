"""Deterministic, read-only construction of the two-view system catalogue.

Only the CLI's explicit output mode writes a file. No simulation, fitting, input
conversion, random sampling, or bundle access is part of catalogue construction.
"""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any

from riskonomix import config
from riskonomix._model_map_content import (
    ASSUMPTION_COMPONENTS,
    COMPONENTS,
    CONFIGURATION_RULES,
    CONSUMERS,
    FIELD_GROUPS,
    VALIDATORS,
)
from riskonomix._model_map_flow import (
    COMPONENT_EDGES,
    PATIENT_EDGES,
    PATIENT_NODES,
    QUANTITIES,
    RESULT_TABLES,
    RULES,
)
from riskonomix._model_map_inputs import COLUMNS, INPUT_TABLES, REFERENCE_DESCRIPTIONS
from riskonomix.inputs import REFERENCE_TABLES, TABLES, load_inputs, validate_reference
from riskonomix.tables import TABLE_SCHEMAS

FORMAT_VERSION = 1
ROOT_MODELS = (config.Settings, config.ExperimentFile, config.ModelCard)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checkout() -> Path:
    root = Path(__file__).resolve().parents[2]
    if not (
        (root / "src/riskonomix/config.py").resolve() == Path(config.__file__).resolve()
        and (root / "config/baseline.toml").is_file()
        and (root / "docs/methods.html").is_file()
        and (root / "docs/developer.html").is_file()
    ):
        raise ValueError(
            "Model-map export requires the imported Riskonomix source checkout, configurations and guides"
        )
    return root


def _symbols(root: Path) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def visit(nodes: list[ast.stmt], prefix: str, path: str) -> None:
        for node in nodes:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                key = f"{prefix}.{node.name}"
                found[key] = {"path": path, "symbol": key, "line": node.lineno}
                visit(node.body, key, path)

    for path in sorted((root / "src/riskonomix").glob("*.py")):
        visit(
            ast.parse(path.read_text()).body,
            path.stem,
            path.relative_to(root).as_posix(),
        )
    return found


def _refs(schema: dict[str, Any]):
    if "$ref" in schema:
        yield schema["$ref"].rsplit("/", 1)[-1]
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for child in schema.get(key, []):
            yield from _refs(child)
    if isinstance(schema.get("items"), dict):
        yield from _refs(schema["items"])


def _schema_inventory() -> tuple[dict, dict, dict]:
    schemas = {model.__name__: model.model_json_schema() for model in ROOT_MODELS}
    definitions: dict[str, Any] = {}
    locations: dict[str, list[dict[str, str]]] = defaultdict(list)
    for root_name, schema in schemas.items():
        for name, definition in {
            **schema.get("$defs", {}),
            root_name: {k: v for k, v in schema.items() if k != "$defs"},
        }.items():
            if name in definitions and definitions[name] != definition:
                raise ValueError(f"Conflicting configuration schemas: {name}")
            definitions[name] = definition

        def walk(name: str, prefix: str, document: str = root_name) -> None:
            # Models has tuple validation internals and a keyed public serializer.
            if name == "Models":
                walk("ModelSpec", f"{prefix}.<model_id>", document)
                return
            for field, spec in definitions[name].get("properties", {}).items():
                path = f"{prefix}.{field}" if prefix else field
                locations[f"{name}.{field}"].append(
                    {"document": document, "path": path, "variant": name}
                )
                for child in _refs(spec):
                    walk(child, path, document)

        walk(root_name, "")
    unique_locations = {
        key: [
            dict(record)
            for record in sorted({tuple(sorted(item.items())) for item in values})
        ]
        for key, values in locations.items()
    }
    return schemas, definitions, unique_locations


def _annotations() -> dict[str, dict[str, Any]]:
    result = {}
    for name, (owner, consumer, lines) in FIELD_GROUPS.items():
        for line in lines.strip().splitlines():
            if not line.strip():
                continue
            field, units, description = line.strip().split("|", 2)
            key = f"{name}.{field}"
            if key in result:
                raise ValueError(f"Duplicate field annotation: {key}")
            result[key] = {
                "owner": owner,
                "units": units,
                "description": description,
                "consumers": CONSUMERS.get(key, [consumer]),
            }
    return result


def _get(value: dict, path: str) -> tuple[bool, Any]:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _leaves(value: dict, prefix: str = "") -> set[str]:
    result = set()
    for key, item in value.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            result.update(_leaves(item, path))
        else:
            result.add(path)
    return result


def _field_entities(
    definitions: dict, locations: dict, baseline: dict, symbols: dict
) -> list[dict]:
    annotations = _annotations()
    expected = {
        f"{name}.{field}"
        for name, definition in definitions.items()
        for field in definition.get("properties", {})
    }
    if expected != annotations.keys():
        raise ValueError(
            f"Field annotation coverage: missing={sorted(expected - annotations.keys())}, obsolete={sorted(annotations.keys() - expected)}"
        )
    if CONSUMERS.keys() - expected:
        raise ValueError("Consumer override refers to an unknown configuration field")
    entities = []
    for key in sorted(expected):
        name, field = key.split(".")
        spec = definitions[name]["properties"][field]
        annotation = annotations[key]
        defaults = []
        for location in locations[key]:
            if location["document"] == "Settings":
                present, value = _get(baseline, location["path"])
                if present:
                    defaults.append(
                        {
                            "path": location["path"],
                            "value": value,
                            "source": "config/baseline.toml",
                        }
                    )
        fixed = "const" in spec or (
            "minimum" in spec and spec.get("maximum") == spec["minimum"]
        )
        entity = {
            "id": f"parameter:{key}",
            "kind": "parameter",
            "label": field.replace("_", " ").capitalize(),
            "parent": f"component:{annotation['owner']}",
            "description": annotation["description"],
            "units": annotation["units"],
            "availability": "supported",
            "configurability": "fixed_in_variant"
            if fixed
            else "structure"
            if list(_refs(spec))
            else "adjustable",
            "evidence_status": "configuration_contract",
            "locations": locations[key],
            "schema": spec,
            "schema_definition": name,
            "required": field in definitions[name].get("required", []),
            "baseline_values": defaults,
            "consumers": [f"component:{c}" for c in annotation["consumers"]],
            "source_refs": [symbols[f"config.{name}"]],
        }
        if "enum" in spec:
            entity["configurability"] = "selectable"
        if name in ("ScalarSource", "ROCSource"):
            entity["configurability"] = "evidence_metadata"
        if name == "ROCVariant":
            entity["configurability"] = "derived_metadata"
        entities.append(entity)
    return entities


def _validator_records(root: Path, symbols: dict) -> list[dict]:
    tree = ast.parse((root / "src/riskonomix/config.py").read_text())
    expected = set()
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for node in cls.body:
            if isinstance(node, ast.FunctionDef) and any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Name)
                and d.func.id == "model_validator"
                for d in node.decorator_list
            ):
                expected.add(f"{cls.name}.{node.name}")
    if expected != VALIDATORS.keys():
        raise ValueError("Configuration validator annotations require review")
    return [
        {
            "id": f"constraint:{key}",
            "description": VALIDATORS[key],
            "source_refs": [symbols[f"config.{key}"]],
        }
        for key in sorted(expected)
    ]


def _data_entities(root: Path) -> tuple[list[dict], dict]:
    directory = root / "src/riskonomix/data/processed/cisnet"
    manifests = {
        "active": json.loads((directory / "input_manifest.json").read_text()),
        "reference": json.loads((directory / "reference/manifest.json").read_text()),
    }
    if set(INPUT_TABLES) != set(TABLES) or set(REFERENCE_DESCRIPTIONS) != set(
        REFERENCE_TABLES
    ):
        raise ValueError("Scientific input annotations require review")
    expected = {f"{name}.csv" for name in TABLES} | {
        f"reference/{name}.csv" for name in REFERENCE_TABLES
    }
    if {
        p.relative_to(directory).as_posix() for p in directory.rglob("*.csv")
    } != expected:
        raise ValueError("Uncatalogued or missing processed scientific table")
    load_inputs(
        str(directory)
    )  # Offline schema/hash/value checks, no scientific draws.
    entities = []
    for category, names in (("active", TABLES), ("reference", REFERENCE_TABLES)):
        manifest = manifests[category]
        if set(manifest["tables"]) != {f"{n}.csv" for n in names}:
            raise ValueError(f"Unexpected {category} manifest table inventory")
        for name in names:
            path = (
                directory
                / ("reference" if category == "reference" else "")
                / f"{name}.csv"
            )
            content = path.read_bytes()
            with path.open(newline="") as stream:
                reader = csv.DictReader(stream)
                columns = reader.fieldnames or []
                rows = list(reader)
            descriptor = manifest["tables"][f"{name}.csv"]
            if descriptor["sha256"] != _digest(content) or descriptor["rows"] != len(
                rows
            ):
                raise ValueError(f"Scientific table manifest mismatch: {name}")
            if category == "reference":
                validate_reference(name, rows)
                consumers, condition, description, raw_keys = (
                    [],
                    "reference only; never a runtime option",
                    REFERENCE_DESCRIPTIONS[name],
                    [f"{name}.csv"],
                )
            else:
                consumers, condition, description, raw_keys = INPUT_TABLES[name]
            if set(columns) - COLUMNS.keys():
                raise ValueError(f"Unannotated input columns in {name}")
            sources = []
            for raw_key in raw_keys:
                source = {
                    **manifests["active"]["sources"],
                    **manifests["reference"]["sources"],
                }[raw_key]
                sources.append({"key": raw_key, **source})
                if "source" in source:
                    sources.append(
                        {
                            "key": source["source"],
                            **{
                                **manifests["active"]["sources"],
                                **manifests["reference"]["sources"],
                            }[source["source"]],
                        }
                    )
            entities.append(
                {
                    "id": f"input:{name}",
                    "kind": "input_table",
                    "parent": "component:inputs",
                    "label": name.replace("_", " "),
                    "description": description,
                    "availability": "reference_only"
                    if category == "reference"
                    else "preserved_unused"
                    if not consumers
                    else "supported",
                    "configurability": "source_table",
                    "evidence_status": "source_derived"
                    if name in ("density_transitions", "density_prevalence")
                    else "source_mapped",
                    "applicability": condition,
                    "path": path.relative_to(root).as_posix(),
                    "sha256": _digest(content),
                    "row_count": len(rows),
                    "columns": [
                        {
                            "name": c,
                            "units": COLUMNS[c][0],
                            "description": COLUMNS[c][1],
                        }
                        for c in columns
                    ],
                    "source_records": sources,
                    "consumers": [f"component:{c}" for c in consumers],
                }
            )
    return entities, manifests


def _model_cards(root: Path) -> list[dict]:
    cards = []
    for path in sorted((root / "config/models").glob("*/model.toml")):
        raw = tomllib.loads(path.read_text())
        card = config.ModelCard.model_validate(raw)
        support = []
        if card.roc:
            curve = (path.parent / card.roc.curve_path).resolve()
            if not curve.is_relative_to(root):
                raise ValueError(
                    "Catalogue model inputs must be within the source checkout"
                )
            content = curve.read_bytes()
            with curve.open(newline="") as stream:
                reader = csv.DictReader(stream)
                columns = reader.fieldnames
                count = sum(1 for _ in reader)
            support.append(
                {
                    "path": curve.relative_to(root).as_posix(),
                    "sha256": _digest(content),
                    "columns": columns,
                    "row_count": count,
                    "description": "Complete ordered FPR/TPR curve, both axes probabilities. See the ROC construction rule.",
                }
            )
        for relative, description in (
            (
                card.empirical.scores_path if card.empirical else None,
                "Observed case/control score-frequency support; ties and counts preserved.",
            ),
            (
                card.score_scale_path,
                "Shared non-case distribution parameters for selected ROC/AUC methods.",
            ),
            (
                card.source_metadata_path,
                "Source import hash, eligibility, unit transformation and model-specific evidence.",
            ),
        ):
            if relative is None:
                continue
            source = (path.parent / relative).resolve()
            if not source.is_relative_to(root):
                raise ValueError(
                    "Catalogue model inputs must be within the source checkout"
                )
            entry = {
                "path": source.relative_to(root).as_posix(),
                "sha256": _digest(source.read_bytes()),
                "description": description,
            }
            if source.suffix == ".csv":
                with source.open(newline="") as stream:
                    reader = csv.DictReader(stream)
                    entry.update(
                        columns=reader.fieldnames, row_count=sum(1 for _ in reader)
                    )
            support.append(entry)
        cards.append(
            {
                "id": f"model:{card.id}",
                "kind": "model_card",
                "label": card.label,
                "parent": "component:prediction",
                "description": "Reusable explicit method specifications; missing selected method fails without fallback.",
                "availability": "supported",
                "evidence_status": card.origin,
                "path": path.relative_to(root).as_posix(),
                "sha256": _digest(path.read_bytes()),
                "available_methods": [
                    m
                    for m in ("auc", "cindex", "roc", "empirical")
                    if getattr(card, m) is not None
                ],
                "specifications": raw,
                "supporting_inputs": support,
            }
        )
    if not cards or len({c["id"] for c in cards}) != len(cards):
        raise ValueError("Model library must contain unique model IDs")
    return cards


def _flow(symbols: dict, entities: list[dict]) -> dict:
    nodes = []
    for (
        key,
        kind,
        phase,
        component,
        label,
        description,
        symbol,
        event,
    ) in PATIENT_NODES:
        # Context references link the component to its knobs; they do not assert
        # that every knob is read directly at every step in the component.
        context = sorted(
            e["id"]
            for e in entities
            if f"component:{component}" in e.get("consumers", [])
            or (
                e["kind"] in ("state", "fitted", "derived")
                and e["parent"] == f"component:{component}"
            )
        )
        nodes.append(
            {
                "id": f"flow:{key}",
                "kind": kind,
                "phase": phase,
                "component": f"component:{component}",
                "label": label,
                "description": description,
                "component_context_refs": context,
                "ledger_event": event,
                "source_refs": [symbols[symbol]],
            }
        )
    return {
        "entry": "flow:candidate",
        "terminals": [
            f"flow:{x}" for x in ("excluded", "censored", "other_death", "cancer_death")
        ],
        "time_model": "Fixed 0.5-year cycles with ordered boundary events; not a next-event clock.",
        "strategy_replication": "After entry, follow one fresh branch for each strategy, sharing potential history and appropriate clinical draws. The candidate-exclusion terminal belongs to preparation, not evaluated survival.",
        "nodes": nodes,
        "edges": [
            {
                "source": f"flow:{a}",
                "target": f"flow:{b}",
                "condition": condition,
                "kind": "loop" if a == "advance" else "sequence",
            }
            for a, b, condition in PATIENT_EDGES
        ],
    }


def _dependency_graph(entities: list[dict]) -> dict:
    edges = []
    for entity in entities:
        if entity.get("parent"):
            edges.append(
                {
                    "source": entity["parent"],
                    "target": entity["id"],
                    "kind": "contains",
                    "condition": "structural ownership, not causation",
                }
            )
        for consumer in entity.get("consumers", []):
            edges.append(
                {
                    "source": entity["id"],
                    "target": consumer,
                    "kind": "consumed_by",
                    "condition": entity.get(
                        "applicability",
                        "when the owning setting or mechanism applies; see field description and configuration_rules",
                    ),
                }
            )
        if entity.get("producer"):
            edges.append(
                {
                    "source": entity["producer"],
                    "target": entity["id"],
                    "kind": "produces",
                    "condition": "when the producing stage is executed",
                }
            )
        for target in entity.get("applies_to", []):
            edges.append(
                {
                    "source": entity["id"],
                    "target": target,
                    "kind": "constrains",
                    "condition": "during configuration validation",
                }
            )
    edges.extend(
        {
            "source": f"component:{a}",
            "target": f"component:{b}",
            "kind": kind,
            "condition": condition,
        }
        for a, b, kind, condition in COMPONENT_EDGES
    )
    return {
        "node_ids": sorted(e["id"] for e in entities),
        "edges": sorted(edges, key=lambda e: (e["source"], e["target"], e["kind"])),
    }


def validate_model_map(document: dict) -> None:
    """Check diagram integrity and coverage without executing either graph."""
    if document["format_version"] != FORMAT_VERSION:
        raise ValueError("Unsupported model-map format")
    entities = document["entities"]
    assumption_ids = {a["id"] for a in document["assumptions"]}
    by_id = {e["id"]: e for e in entities}
    if len(by_id) != len(entities):
        raise ValueError("Duplicate entity IDs")
    for entity in entities:
        if set(entity.get("assumption_refs", [])) - assumption_ids:
            raise ValueError("Unresolved assumption reference")
        if not entity["label"] or not entity["description"]:
            raise ValueError(f"Missing entity explanation: {entity['id']}")
        parent = entity.get("parent")
        seen = {entity["id"]}
        while parent:
            if parent not in by_id or parent in seen:
                raise ValueError("Invalid component hierarchy")
            seen.add(parent)
            parent = by_id[parent].get("parent")
        if entity["kind"] == "parameter" and not entity["consumers"]:
            raise ValueError("Orphaned parameter")
    graph = document["dependency_graph"]
    if set(graph["node_ids"]) != set(by_id):
        raise ValueError("Dependency graph does not cover all entities")
    for edge in graph["edges"]:
        if (
            edge["source"] not in by_id
            or edge["target"] not in by_id
            or not edge["condition"]
        ):
            raise ValueError("Invalid dependency edge")
    flow = document["patient_flow"]
    nodes = {n["id"]: n for n in flow["nodes"]}
    if len(nodes) != len(flow["nodes"]) or flow["entry"] not in nodes:
        raise ValueError("Invalid patient-flow nodes")
    adjacency: dict[str, list[str]] = defaultdict(list)
    plain: dict[str, list[str]] = defaultdict(list)
    labels: dict[str, set[str]] = defaultdict(set)
    for edge in flow["edges"]:
        a, b = edge["source"], edge["target"]
        if (
            a not in nodes
            or b not in nodes
            or not edge["condition"]
            or edge["condition"] in labels[a]
        ):
            raise ValueError("Invalid or duplicate patient-flow branch")
        labels[a].add(edge["condition"])
        adjacency[a].append(b)
        if edge["kind"] == "sequence":
            plain[a].append(b)
        elif edge["kind"] != "loop":
            raise ValueError("Unknown patient-flow edge kind")
    terminals = set(flow["terminals"])
    if terminals != {key for key, node in nodes.items() if node["kind"] == "terminal"}:
        raise ValueError("Terminal declarations disagree")
    for key, node in nodes.items():
        if (
            node["component"] not in by_id
            or set(node["component_context_refs"]) - by_id.keys()
        ):
            raise ValueError("Unresolved flow context")
        if node["kind"] == "decision" and len(adjacency[key]) < 2:
            raise ValueError("Decision lacks branches")
        if (key in terminals and adjacency[key]) or (
            key not in terminals and not adjacency[key]
        ):
            raise ValueError("Invalid terminal or unfinished path")

    def reachable(start: str) -> set[str]:
        reached, todo = set(), [start]
        while todo:
            key = todo.pop()
            if key not in reached:
                reached.add(key)
                todo.extend(adjacency[key])
        return reached

    if reachable(flow["entry"]) != nodes.keys() or any(
        not (reachable(key) & terminals) for key in nodes
    ):
        raise ValueError("Unreachable patient node or terminal")
    active, done = set(), set()

    def check_acyclic(key: str) -> None:
        if key in active:
            raise ValueError("Undeclared patient-flow loop")
        if key in done:
            return
        active.add(key)
        for child in plain[key]:
            check_acyclic(child)
        active.remove(key)
        done.add(key)

    check_acyclic(flow["entry"])
    baseline_fields = set().union(
        *(set(v["path"] for v in e.get("baseline_values", [])) for e in entities)
    )
    if _leaves(document["baseline"]) - baseline_fields:
        raise ValueError("Baseline field missing from catalogue")
    json.dumps(document, allow_nan=False)


def build_model_map() -> dict[str, Any]:
    """Build both diagram views from the imported checkout and reviewed annotations."""
    root = _checkout()
    symbols = _symbols(root)
    baseline = tomllib.loads((root / "config/baseline.toml").read_text())
    # Validate both the verification composition and the un-overridden baseline.
    settings, _ = config.load_settings(root / "config/verification/sanity_check.toml")
    config.Settings.model_validate({**settings.model_dump(), **baseline})
    schemas, definitions, locations = _schema_inventory()
    entities: list[dict] = [
        {
            "id": f"component:{key}",
            "kind": "component",
            "parent": f"component:{parent}" if parent else None,
            "label": label,
            "description": description,
            "source_refs": [symbols[symbol]],
        }
        for key, parent, label, description, symbol in COMPONENTS
    ]
    entities.extend(_field_entities(definitions, locations, baseline, symbols))
    validators = _validator_records(root, symbols)
    for record in validators:
        name = record["id"].removeprefix("constraint:").split(".")[0]
        applies_to = [
            e["id"] for e in entities if e["id"].startswith(f"parameter:{name}.")
        ]
        entities.append(
            {
                **record,
                "kind": "constraint",
                "parent": "component:configuration",
                "label": record["id"].removeprefix("constraint:"),
                "applies_to": applies_to or ["parameter:Settings.models"],
                "rules": CONFIGURATION_RULES if name == "Settings" else [],
            }
        )
    inputs, manifests = _data_entities(root)
    entities.extend(inputs)
    entities.extend(_model_cards(root))
    for key, parent, kind, label, description, producer, consumers in QUANTITIES:
        entities.append(
            {
                "id": f"quantity:{key}",
                "kind": kind,
                "parent": f"component:{parent}",
                "label": label,
                "description": description,
                "producer": f"component:{producer}",
                "consumers": [f"component:{c}" for c in consumers],
                "availability": "supported",
                "configurability": "derived",
            }
        )
    for key, parent, label, description, symbol in RULES:
        entities.append(
            {
                "id": f"rule:{key}",
                "kind": "rule",
                "parent": f"component:{parent}",
                "label": label,
                "description": description,
                "source_refs": [symbols[symbol]],
                "consumers": [f"component:{parent}"],
                "configurability": "fixed",
                "availability": "unavailable" if key == "unsupported" else "supported",
            }
        )
    if RESULT_TABLES.keys() != TABLE_SCHEMAS.keys():
        raise ValueError("Result-table annotations require review")
    for name, (producer, description) in RESULT_TABLES.items():
        entities.append(
            {
                "id": f"table:{name}",
                "kind": "result_table",
                "parent": "component:results",
                "label": name.replace("_", " "),
                "description": description,
                "producer": f"component:{producer}",
                "consumers": ["component:results", "component:presentation"],
                "columns": [
                    {"name": key, "type": str(dtype)}
                    for key, dtype in TABLE_SCHEMAS[name].items()
                ],
            }
        )
    assumptions = json.loads(
        (root / "src/riskonomix/data/assumptions.json").read_text()
    )
    assumption_refs: dict[str, list[str]] = defaultdict(list)
    for assumption in assumptions:
        for component in ASSUMPTION_COMPONENTS[assumption["mechanism"]]:
            assumption_refs[f"component:{component}"].append(assumption["id"])
    for entity in entities:
        owner = entity["id"] if entity["kind"] == "component" else entity.get("parent")
        entity["assumption_refs"] = assumption_refs.get(owner, [])
    entities.sort(key=lambda e: e["id"])
    source_paths = {
        *root.glob("src/riskonomix/*.py"),
        *root.glob("src/riskonomix/templates/*"),
        *root.glob("src/riskonomix/data/processed/cisnet/**/*.csv"),
        *root.glob("src/riskonomix/data/processed/cisnet/**/*.json"),
        *root.glob("config/models/**/*"),
        root / "src/riskonomix/data/assumptions.json",
        root / "config/baseline.toml",
        root / "config/verification/sanity_check.toml",
        root / "docs/methods.html",
        root / "docs/developer.html",
        root / "README.md",
        root / "pyproject.toml",
        root / "uv.lock",
    }
    source_hashes = {
        p.relative_to(root).as_posix(): _digest(p.read_bytes())
        for p in sorted(source_paths)
        if p.is_file()
    }
    document = {
        "format_version": FORMAT_VERSION,
        "metadata": {
            "title": "Riskonomix system catalogue: patient lifecycle and dependency map",
            "package_version": tomllib.loads((root / "pyproject.toml").read_text())[
                "project"
            ]["version"],
            "source_fingerprint": _digest(
                json.dumps(source_hashes, sort_keys=True).encode()
            ),
            "source_hashes": source_hashes,
        },
        "reading_guide": {
            "purpose": "Generate two distinct diagrams from this one document. patient_flow is the woman's lifecycle; dependency_graph is the system's moving pieces. Their semantics must not be conflated.",
            "patient_diagram": "Render patient_flow nodes by kind (start/process/decision/terminal), label edges with condition, preserve phases and the explicit half-year loop. Expand descriptions for exact timing and branch behavior. This graph ends each strategy at censoring or death; preparation exclusion is separate.",
            "dependency_diagram": "Render component hierarchy using contains edges; expand parameters, scientific tables, fixed rules, fitted quantities, state and outputs. Use other edge kinds for information dependencies, never chronological arrows. Cycles in information dependencies are allowed and do not indicate execution order.",
            "connecting_views": "Each patient step references its component and component_context_refs. These are contextual connections, not a claim that all component parameters are read directly by that step; descriptions and intermediate fitted quantities explain the actual use.",
            "field_contract": "parameter:<Pydantic class>.<field> IDs are stable across layouts. locations distinguish runtime Settings, ExperimentFile and ModelCard paths; <model_id> denotes arbitrary configured keys. schema refs resolve through schema_definitions. Shared field names across variants have distinct IDs. Models validates internally as pairs but serializes publicly as a keyed mapping.",
            "defaults": "baseline is the shared TOML default set, not a selected experiment or successful run. Model cards separately contain their specifications. Missing baseline_values means no shared baseline value, not zero/null. Schema default=null denotes an optional input, not a fitted value. Baseline analyses=all resolves to both analyses. Sanity overrides remain in its source and are not promoted to research defaults.",
            "availability": "Supported options are distinct from fixed-in-variant fields, evidence-only conventions, preserved unused inputs and reference-only archives. Source-mapped equations and illustrative model cards do not establish full scientific validation.",
            "source_authority": "Runtime code, validated configuration and source inputs determine behavior. Reviewed semantic annotations describe them; automated coverage/fingerprint checks detect structural drift but cannot prove prose scientifically correct. Source references are audit links, not prerequisites for drawing the graphs.",
            "scope": "All current configuration fields/variants, model cards, scientific tables and significant scientific rules/state/output interfaces. Temporary programming variables, raw numerical table rows, archive configurations and experiment-specific resolved exports are excluded. A renderer must not invent absent capabilities or fitted values.",
        },
        "baseline": baseline,
        "configuration_roots": sorted(schemas),
        "schema_definitions": definitions,
        "configuration_rules": CONFIGURATION_RULES,
        "configuration_validators": validators,
        "entities": entities,
        "patient_flow": _flow(symbols, entities),
        "dependency_graph": _dependency_graph(entities),
        "study_workflow": [
            {"stage": name, "description": description}
            for name, description in (
                (
                    "inputs",
                    "Resolve and validate configuration and processed inputs; snapshot provenance.",
                ),
                (
                    "clinical_calibration",
                    "Prepare independent cure reference and save diagnostics.",
                ),
                (
                    "detection_calibration",
                    "Fit/check digital references; film uses a source descriptor without digital fitting.",
                ),
                (
                    "histories",
                    "Prepare independent retained calibration, validation and evaluation populations.",
                ),
                (
                    "models",
                    "Fit scalar scores or construct ROC laws; independent validation and frozen cutoffs.",
                ),
                (
                    "predictions",
                    "Produce final fixed scores, optional allocation and scale representation.",
                ),
                (
                    "clinical",
                    "Follow patient_flow separately for each strategy using paired histories.",
                ),
                (
                    "valuation",
                    "Price saved ledgers, integrate health and compute paired economic outcomes.",
                ),
                (
                    "optional_analyses",
                    "Enabled price PSA and sensitivity children; preserve numerical artifacts and failure reasons.",
                ),
                (
                    "presentation",
                    "Render saved results, then publish successful complete bundle with protected replacement.",
                ),
            )
        ],
        "assumptions": assumptions,
        "input_manifests": manifests,
        "coverage": {
            "configuration_fields": sum(e["kind"] == "parameter" for e in entities),
            "baseline_leaf_settings": len(_leaves(baseline)),
            "scientific_tables": len(inputs),
            "model_cards": sum(e["kind"] == "model_card" for e in entities),
            "patient_nodes": len(PATIENT_NODES),
            "patient_edges": len(PATIENT_EDGES),
            "result_table_schemas": len(TABLE_SCHEMAS),
        },
    }
    validate_model_map(document)
    return document


def model_map_text() -> str:
    return (
        json.dumps(build_model_map(), indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    )
