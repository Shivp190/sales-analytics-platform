"""Generate ``docs/data_dictionary.md`` from dbt's own artifacts.

A data dictionary maintained by hand is wrong within a month: someone adds a
column, documents it in the model's YAML where it belongs, and the standalone
document quietly stops matching. So this derives the document from the same
YAML dbt reads, joined with the catalogue's actual column types.

Two artifacts are needed:

* ``manifest.json`` — descriptions, tests and lineage, from the YAML.
* ``catalog.json`` — the types the database really has, which the YAML does not
  record. Produced by ``dbt docs generate``.

Anything undocumented shows up as a gap in the output rather than being omitted,
because a dictionary that silently skips what nobody described is how columns
stay undescribed.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

MANIFEST_FILE = "manifest.json"
CATALOG_FILE = "catalog.json"

# The order layers are presented in: how data flows, not alphabetical.
LAYER_ORDER = ("staging", "snapshots", "intermediate", "marts", "kpi")

LAYER_BLURB = {
    "staging": (
        "Typed, trimmed and deduplicated views of the raw feeds. Rows failing a "
        "hard rule are routed to a `_rejected` model rather than dropped."
    ),
    "snapshots": (
        "SCD Type 2 history of the raw feeds, accumulated by replaying the "
        "loader timeline. See ADR-0001."
    ),
    "intermediate": (
        "Reusable business logic between staging and the marts, including the "
        "SCD2 reconstruction and the KPI layer's shared joins."
    ),
    "marts": (
        "The dimensional layer: SCD Type 2 dimensions and incremental facts. "
        "This is what Power BI connects to."
    ),
    "kpi": (
        "The presentation layer. Definitions live in `kpi_definitions.md`, which "
        "is the contract these models and the DAX measures must both match."
    ),
}

NO_DESCRIPTION = "_undocumented_"


@dataclass
class Column:
    name: str
    data_type: str | None
    description: str
    tests: list[str] = field(default_factory=list)


@dataclass
class Model:
    name: str
    layer: str
    schema: str
    materialisation: str
    description: str
    columns: list[Column]
    model_tests: list[str] = field(default_factory=list)

    @property
    def undocumented_columns(self) -> list[str]:
        return [c.name for c in self.columns if c.description == NO_DESCRIPTION]

    @property
    def is_undocumented(self) -> bool:
        """The model itself has no description, regardless of its columns."""
        return self.description == NO_DESCRIPTION


def _read(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Run `make docs` — the catalogue comes from "
            "`dbt docs generate`, not from a plain build."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _layer_of(node: dict) -> str:
    """Which layer a node belongs to, taken from its path rather than its schema.

    Schema would put marts and kpi models together for anything configured into
    the same schema; the directory is what the repository actually organises by.
    """
    if node.get("resource_type") == "snapshot":
        return "snapshots"
    parts = Path(node.get("path", "")).parts
    if "kpi" in parts:
        return "kpi"
    for candidate in ("staging", "intermediate", "marts"):
        if candidate in parts:
            return candidate
    return node.get("schema", "other")


def _describe_test(test_node: dict) -> str:
    """A short human label for a test, from its metadata."""
    metadata = test_node.get("test_metadata") or {}
    name = metadata.get("name")
    if not name:
        return test_node.get("name", "singular")
    if name == "relationships":
        target = (metadata.get("kwargs", {}).get("to") or "").strip()
        # ref('dim_date') -> dim_date
        target = target.replace("ref(", "").replace(")", "").replace("'", "")
        field_name = metadata.get("kwargs", {}).get("field", "")
        return f"relationships → {target}.{field_name}" if target else "relationships"
    if name == "accepted_values":
        values = metadata.get("kwargs", {}).get("values", [])
        shown = ", ".join(str(v) for v in values[:4])
        suffix = ", …" if len(values) > 4 else ""
        return f"accepted values ({shown}{suffix})"
    return name.replace("_", " ")


def _collect_tests(manifest: dict) -> tuple[dict[tuple[str, str], list[str]], dict[str, list[str]]]:
    """Tests indexed by (model, column) and by model for table-level ones."""
    by_column: dict[tuple[str, str], list[str]] = defaultdict(list)
    by_model: dict[str, list[str]] = defaultdict(list)

    for node in manifest.get("nodes", {}).values():
        if node.get("resource_type") != "test":
            continue
        if not node.get("config", {}).get("enabled", True):
            continue

        attached = node.get("attached_node")
        model_ids = (
            [attached]
            if attached
            else [
                ref
                for ref in node.get("depends_on", {}).get("nodes", [])
                if ref.startswith("model.")
            ]
        )
        if not model_ids:
            continue
        model_name = model_ids[-1].split(".")[-1]
        label = _describe_test(node)
        column = node.get("column_name")
        if column:
            by_column[(model_name, column)].append(label)
        else:
            by_model[model_name].append(label)

    return by_column, by_model


def build_models(target_dir: Path) -> list[Model]:
    """Every documented model and snapshot, in layer order."""
    manifest = _read(target_dir / MANIFEST_FILE)
    catalog = _read(target_dir / CATALOG_FILE)
    tests_by_column, tests_by_model = _collect_tests(manifest)
    catalog_nodes = {**catalog.get("nodes", {}), **catalog.get("sources", {})}

    models: list[Model] = []
    for unique_id, node in manifest.get("nodes", {}).items():
        if node.get("resource_type") not in ("model", "snapshot"):
            continue
        if not node.get("config", {}).get("enabled", True):
            continue

        name = node["name"]
        catalog_columns = catalog_nodes.get(unique_id, {}).get("columns", {})
        documented = node.get("columns", {})

        # Ordered by the database's own column order, so the dictionary reads
        # like the table. Columns dbt knows about but the catalogue does not
        # (an unbuilt model) still appear, at the end.
        ordered = sorted(catalog_columns.values(), key=lambda c: c.get("index", 0))
        seen = set()
        columns: list[Column] = []
        for entry in ordered:
            column_name = entry["name"]
            seen.add(column_name)
            columns.append(
                Column(
                    name=column_name,
                    data_type=entry.get("type"),
                    description=(documented.get(column_name, {}).get("description") or "").strip()
                    or NO_DESCRIPTION,
                    tests=tests_by_column.get((name, column_name), []),
                )
            )
        for column_name, described in documented.items():
            if column_name in seen:
                continue
            columns.append(
                Column(
                    name=column_name,
                    data_type=None,
                    description=(described.get("description") or "").strip() or NO_DESCRIPTION,
                    tests=tests_by_column.get((name, column_name), []),
                )
            )

        models.append(
            Model(
                name=name,
                layer=_layer_of(node),
                schema=node.get("schema", ""),
                materialisation=node.get("config", {}).get("materialized", ""),
                description=" ".join((node.get("description") or "").split()) or NO_DESCRIPTION,
                columns=columns,
                model_tests=tests_by_model.get(name, []),
            )
        )

    order = {layer: i for i, layer in enumerate(LAYER_ORDER)}
    models.sort(key=lambda m: (order.get(m.layer, len(order)), m.name))
    return models


def _escape(text: str) -> str:
    """Keep a description from breaking the table it sits in."""
    return text.replace("|", "\\|").replace("\n", " ")


def render(models: list[Model], *, generated_at: datetime | None = None) -> str:
    stamp = (generated_at or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M UTC")
    undocumented = {m.name: m.undocumented_columns for m in models if m.undocumented_columns}
    undescribed_models = [m.name for m in models if m.is_undocumented]
    total_columns = sum(len(m.columns) for m in models)

    lines = [
        "# Data Dictionary",
        "",
        "> Generated from dbt's manifest and catalogue by `make data-dictionary`.",
        "> Do not edit this file — change the model's YAML and regenerate, or the",
        "> two will disagree within a month.",
        "",
        f"- Generated: `{stamp}`",
        f"- Models: **{len(models)}** across {len({m.layer for m in models})} layers",
        f"- Columns: **{total_columns}**",
    ]
    if undocumented:
        count = sum(len(v) for v in undocumented.values())
        lines.append(
            f"- Undocumented columns: **{count}** in {len(undocumented)} model(s) — listed below"
        )
    else:
        lines.append("- Undocumented columns: **none**")
    if undescribed_models:
        lines.append(
            f"- Models with no description: **{len(undescribed_models)}** — "
            + ", ".join(f"`{n}`" for n in undescribed_models)
        )
    else:
        lines.append("- Models with no description: **none**")
    lines.append("")

    # Contents, because this is long and nobody reads it front to back.
    lines.append("## Contents")
    lines.append("")
    for layer in LAYER_ORDER:
        in_layer = [m for m in models if m.layer == layer]
        if not in_layer:
            continue
        names = ", ".join(f"[`{m.name}`](#{m.name.replace('_', '-')})" for m in in_layer)
        lines.append(f"- **{layer}** — {names}")
    lines.append("")

    for layer in LAYER_ORDER:
        in_layer = [m for m in models if m.layer == layer]
        if not in_layer:
            continue
        lines.append(f"## {layer}")
        lines.append("")
        if layer in LAYER_BLURB:
            lines.append(LAYER_BLURB[layer])
            lines.append("")

        for model in in_layer:
            lines.append(f"### {model.name}")
            lines.append("")
            lines.append(f"`{model.schema}.{model.name}` · {model.materialisation}")
            lines.append("")
            lines.append(model.description)
            lines.append("")
            lines.append("| Column | Type | Description | Tests |")
            lines.append("|---|---|---|---|")
            for column in model.columns:
                tests = ", ".join(column.tests) if column.tests else ""
                lines.append(
                    f"| `{column.name}` | {column.data_type or '—'} "
                    f"| {_escape(column.description)} | {_escape(tests)} |"
                )
            lines.append("")
            if model.model_tests:
                lines.append(f"**Table-level tests:** {', '.join(sorted(model.model_tests))}")
                lines.append("")

    if undocumented:
        lines.append("## Undocumented columns")
        lines.append("")
        lines.append(
            "Listed rather than omitted: a dictionary that quietly skips what "
            "nobody described is how columns stay undescribed."
        )
        lines.append("")
        for model_name, columns in sorted(undocumented.items()):
            lines.append(f"- `{model_name}`: {', '.join(f'`{c}`' for c in sorted(columns))}")
        lines.append("")

    return "\n".join(lines)


def generate(target_dir: Path, output_path: Path) -> tuple[int, int]:
    """Write the dictionary, returning (models, undocumented columns and models)."""
    models = build_models(target_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render(models), encoding="utf-8")
    undocumented = sum(len(m.undocumented_columns) for m in models)
    undocumented += sum(1 for m in models if m.is_undocumented)
    logger.info(
        "wrote %s (%d models, %d undocumented columns)", output_path, len(models), undocumented
    )
    return len(models), undocumented
