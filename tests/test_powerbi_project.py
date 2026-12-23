"""The Power BI project: measures survive generation, and visuals resolve.

Power BI cannot run in CI, so these cover what fails quietly: a truncated
measure, a visual bound to a field that is not in the model, or a customer count
that ignores the month.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

POWERBI = Path(__file__).resolve().parents[1] / "bi" / "powerbi"


def _load_generator():
    spec = importlib.util.spec_from_file_location("generate_pbip", POWERBI / "generate_pbip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load_generator()


@pytest.fixture(scope="module")
def dax() -> str:
    return (POWERBI / "measures.dax").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def measures(dax) -> dict[str, str]:
    return gen.parse_measures(dax)


@pytest.fixture(scope="module")
def generated(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("pbip")
    gen.generate(out)
    return out


def model_fields(project: Path) -> set[tuple[str, str]]:
    fields = set()
    for path in (project / "SalesAnalytics.SemanticModel/definition/tables").glob("*.tmdl"):
        content = path.read_text(encoding="utf-8")
        table = re.search(r"^table (.+)", content, re.M)[1].strip("'")
        for name in re.findall(r"^\t(?:column|measure) ('[^']+'|\w+)", content, re.M):
            fields.add((table, name.strip("'")))
    return fields


def visual_fields(node) -> set[tuple[str, str]]:
    if isinstance(node, list):
        return {field for item in node for field in visual_fields(item)}
    if not isinstance(node, dict):
        return set()
    found = {field for value in node.values() for field in visual_fields(value)}
    entity = node.get("Expression", {}).get("SourceRef", {}).get("Entity")
    if entity and "Property" in node:
        found.add((entity, node["Property"]))
    return found


def test_every_dax_line_reaches_a_measure(dax, measures):
    """A VAR taken for a measure header would split one measure into two."""
    code = [line for line in dax.splitlines() if line.strip() and not line.startswith("//")]
    kept = [line for body in measures.values() for line in body.splitlines() if line.strip()]
    assert len(code) == len(kept) + len(measures)
    for name, body in measures.items():
        assert not name.startswith("VAR ")
        assert body.count("(") == body.count(")"), name
        assert ("VAR " in body) == ("RETURN" in body), name


def test_measures_reference_only_what_the_model_has(measures, generated):
    fields = model_fields(generated)
    for name, body in measures.items():
        for table, column in re.findall(r"(\w+|'[^']+')\[([^\]]+)\]", body):
            assert (table.strip("'"), column) in fields, f"{name}: {table}[{column}]"
        for reference in re.findall(r"(?<![\w'])\[([^\]]+)\]", body):
            assert reference in measures, f"{name}: [{reference}]"


def test_customer_counts_go_through_the_fact(measures):
    """Counting dim_customer directly ignores the month and reads 100% retention."""
    for name, body in measures.items():
        assert not re.search(r"(DISTINCTCOUNT|VALUES) \( dim_customer\[customer_id\]", body), name


def test_every_raw_amount_excludes_cancelled_orders(measures):
    for name, body in measures.items():
        for fact in re.findall(r"(?:SUM|DISTINCTCOUNT|MIN) \( (fact_\w+)\[", body):
            assert f"{fact}[is_cancelled] = FALSE ()" in body, name


@pytest.mark.parametrize("which", ["generated", "committed"])
def test_visuals_bind_to_fields_that_exist(which, generated):
    project = generated if which == "generated" else POWERBI
    fields = model_fields(project)
    visuals = list((project / "SalesAnalytics.Report").rglob("visual.json"))
    assert visuals
    for path in visuals:
        missing = visual_fields(json.loads(path.read_text(encoding="utf-8"))) - fields
        assert not missing, f"{path.parent.name}: {missing}"


def test_visuals_fit_the_canvas_without_overlapping():
    for page in gen.build_pages():
        boxes = [(v["name"], v["position"]) for v in page.visuals]
        for i, (name, a) in enumerate(boxes):
            assert a["x"] + a["width"] <= 1280 and a["y"] + a["height"] <= 720, name
            for other, b in boxes[i + 1 :]:
                apart = (
                    a["x"] + a["width"] <= b["x"]
                    or b["x"] + b["width"] <= a["x"]
                    or a["y"] + a["height"] <= b["y"]
                    or b["y"] + b["height"] <= a["y"]
                )
                assert apart, f"{page.slug}: {name} overlaps {other}"


def test_regenerating_needs_force(generated):
    with pytest.raises(SystemExit):
        gen.generate(generated)
