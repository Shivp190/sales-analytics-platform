"""Scaffold the Power BI project (PBIP) from the files that define it.

Measures come from measures.dax and the theme from theme.json, so neither is
maintained twice. Tables, relationships and page layouts are declared below and
follow setup_guide.md and dashboard_spec.md.

    uv run python bi/powerbi/generate_pbip.py --force

This is a scaffold, not a build step. Once the report has been edited in Power
BI Desktop the saved project is the source of truth, and running this again
would discard those edits -- hence the --force flag.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "SalesAnalytics"
SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric"
REPORT_SCHEMAS = f"{SCHEMAS}/item/report/definition"
MEASURES = "_Measures"
LATEST_MONTH = "2026-08-01"
LATEST_FULL_YEAR = 2025

# table -> (schema, {column: type}). A trailing "*" hides the column: raw
# amounts bypass the is_cancelled filter, and keys mean nothing to a reader.
# Customer names and emails are left out because no page uses them.
TABLES: dict[str, tuple[str, dict[str, str]]] = {
    "fact_sales": (
        "marts",
        {
            "order_line_id": "string*",
            "order_id": "string*",
            "date_key": "int64*",
            "customer_key": "string*",
            "product_key": "string*",
            "region_key": "string*",
            "order_date": "dateTime*",
            "order_status": "string",
            "is_cancelled": "boolean",
            "order_channel": "string",
            "quantity": "int64*",
            "gross_amount_usd": "decimal*",
            "discount_amount_usd": "decimal*",
            "net_revenue_usd": "decimal*",
            "cogs_usd": "decimal*",
            "gross_margin_usd": "decimal*",
        },
    ),
    "fact_returns": (
        "marts",
        {
            "return_id": "string*",
            "is_cancelled": "boolean",
            "order_line_id": "string*",
            "return_date_key": "int64*",
            "order_date_key": "int64*",
            "customer_key": "string*",
            "product_key": "string*",
            "region_key": "string*",
            "reason_code": "string",
            "item_condition": "string",
            "returned_quantity": "int64*",
            "refund_usd": "decimal*",
        },
    ),
    "dim_date": (
        "marts",
        {
            "date_key": "int64*",
            "date_day": "dateTime",
            "is_weekend": "boolean",
            "is_holiday": "boolean",
            "holiday_name": "string",
            "month_of_year": "int64*",
            "month_name": "string",
            "month_start_date": "dateTime",
            "quarter_of_year": "int64",
            "year_number": "int64",
            "fiscal_year_number": "int64",
            "fiscal_quarter_of_year": "int64",
        },
    ),
    "dim_customer": (
        "marts",
        {
            "customer_key": "string*",
            "customer_id": "string*",
            "segment": "string",
            "acquisition_channel": "string",
            "cohort_month": "dateTime",
            "is_current": "boolean*",
        },
    ),
    "dim_product": (
        "marts",
        {
            "product_key": "string*",
            "product_id": "string*",
            "product_name": "string",
            "category": "string",
            "subcategory": "string",
            "brand": "string",
            "is_current": "boolean*",
        },
    ),
    "dim_region": (
        "marts",
        {
            "region_key": "string*",
            "sales_territory": "string",
            "country_name": "string",
            "region": "string",
        },
    ),
    # Validation only, so the whole table is hidden.
    "kpi_executive_summary": (
        "kpi",
        {
            "month_start_date": "dateTime",
            "revenue_usd": "decimal",
            "units_sold": "int64",
            "gross_margin_pct": "double",
            "orders": "int64",
            "active_customers": "int64",
            "new_customers": "int64",
            "retention_rate_pct": "double",
            "return_rate_units_pct": "double",
        },
    ),
}

# (from table, from column, to table, active). Many-to-one, single direction.
RELATIONSHIPS = [
    ("fact_sales", "date_key", "dim_date", True),
    ("fact_sales", "customer_key", "dim_customer", True),
    ("fact_sales", "product_key", "dim_product", True),
    ("fact_sales", "region_key", "dim_region", True),
    # Return rate is defined by order-date cohort, so that relationship is the
    # active one. The other is reached only through USERELATIONSHIP.
    ("fact_returns", "order_date_key", "dim_date", True),
    ("fact_returns", "return_date_key", "dim_date", False),
    ("fact_returns", "customer_key", "dim_customer", True),
    ("fact_returns", "product_key", "dim_product", True),
    ("fact_returns", "region_key", "dim_region", True),
]
TARGET_KEY = {
    "dim_date": "date_key",
    "dim_customer": "customer_key",
    "dim_product": "product_key",
    "dim_region": "region_key",
}


def stable_id(*parts: object) -> str:
    """A UUID that is the same on every run, so regenerating gives no diff."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join([NAME, *map(str, parts)])))


# --- measures -----------------------------------------------------------------


def parse_measures(text: str) -> dict[str, str]:
    """Split measures.dax into {name: expression}, dropping comments."""
    measures: dict[str, str] = {}
    current: str | None = None
    body: list[str] = []
    for line in [*text.splitlines(), "// end"]:
        header = re.match(r"^(?!VAR )([A-Z][^=\[\]]*?) =$", line)
        if header or line.startswith("//"):
            if current:
                measures[current] = "\n".join(body).strip("\n")
            current, body = (header.group(1), []) if header else (None, [])
        elif current is not None:
            body.append(line.rstrip())
    return measures


def format_string(name: str) -> str | None:
    if name in {"AOV by Category Guard", "Revenue (Card)", "YoY Arrow", "Has Full Prior Year"}:
        return None
    if name.endswith("pp"):
        return '+0.0"pp";-0.0"pp";0.0"pp"'
    if "YoY %" in name:
        return "+0.0%;-0.0%;0.0%"
    if "%" in name or "Rate" in name:
        return "0.0%"
    if "Order Value" in name:
        return r"\$#,0.00"
    if any(w in name for w in ("Units", "Orders", "Customers")):
        return "#,0"
    return r"\$#,0"


# --- semantic model (TMDL) ----------------------------------------------------


def quote(name: str) -> str:
    return name if re.fullmatch(r"\w+", name) else "'" + name.replace("'", "''") + "'"


def column_tmdl(table: str, column: str, spec: str) -> str:
    kind, hidden = spec.rstrip("*"), spec.endswith("*")
    lines = [f"\tcolumn {column}", f"\t\tdataType: {kind}"]
    if hidden:
        lines.append("\t\tisHidden")
    if table == "dim_date" and column == "date_day":
        lines.append("\t\tisKey")  # with dataCategory: Time, "mark as date table"
    if kind == "dateTime":
        monthly = column in {"month_start_date", "cohort_month"}
        lines.append(f"\t\tformatString: {'mmm yyyy' if monthly else 'yyyy-mm-dd'}")
    lines += [
        f"\t\tlineageTag: {stable_id(table, column)}",
        "\t\tsummarizeBy: none",
        f"\t\tsourceColumn: {column}",
    ]
    if table == "dim_date" and column == "month_name":
        lines.append("\t\tsortByColumn: month_of_year")
    return "\n".join(lines) + "\n"


def table_tmdl(table: str) -> str:
    schema, columns = TABLES[table]
    out = [f"table {table}"]
    if table.startswith("kpi_"):
        out.append("\tisHidden")
    out.append(f"\tlineageTag: {stable_id(table)}")
    if table == "dim_date":
        out.append("\tdataCategory: Time")
    out.append("")
    out += [column_tmdl(table, c, t) for c, t in columns.items()]
    names = ", ".join(f'"{c}"' for c in columns)
    steps = [
        "Source = PostgreSQL.Database(PgServer, PgDatabase)",
        f'Data = Source{{[Schema = "{schema}", Item = "{table}"]}}[Data]',
        f"Columns = Table.SelectColumns(Data, {{{names}}})",
    ]
    if table == "dim_date":
        # A date table may not contain a null date, and the unknown member has
        # one. A fact that pointed at it would still be counted, under the blank
        # row Power BI adds for unmatched keys.
        steps.append("Known = Table.SelectRows(Columns, each [date_key] <> -1)")
    result = steps[-1].split(" = ")[0]
    out += [f"\tpartition {table} = m", "\t\tmode: import", "\t\tsource ="]
    out += ["\t\t\t\tlet"]
    out += [f"\t\t\t\t\t{s}{',' if s is not steps[-1] else ''}" for s in steps]
    out += ["\t\t\t\tin", f"\t\t\t\t\t{result}", ""]
    return "\n".join(out)


def measures_tmdl(measures: dict[str, str]) -> str:
    out = [f"table {MEASURES}", f"\tlineageTag: {stable_id(MEASURES)}", ""]
    for name, body in measures.items():
        # Fenced, so TMDL takes the expression verbatim instead of inferring
        # where it ends from the indentation.
        out.append(f"\tmeasure {quote(name)} = ```")
        out += [f"\t\t\t{line}".rstrip() for line in body.splitlines()]
        out.append("\t\t\t```")
        if fmt := format_string(name):
            out.append(f"\t\tformatString: {fmt}")
        if name in {"Completed Sales", "Has Full Prior Year"}:
            out.append("\t\tisHidden")
        out += [f"\t\tlineageTag: {stable_id(MEASURES, name)}", ""]
    out += [
        "\tcolumn Placeholder",
        "\t\tdataType: string",
        "\t\tisHidden",
        f"\t\tlineageTag: {stable_id(MEASURES, 'Placeholder')}",
        "\t\tsummarizeBy: none",
        "\t\tsourceColumn: Placeholder",
        "",
        f"\tpartition {MEASURES} = m",
        "\t\tmode: import",
        "\t\tsource = #table(type table [Placeholder = text], {})",
        "",
    ]
    return "\n".join(out)


def cohort_offset_tmdl() -> str:
    column = "months_since_first_order"
    return "\n".join(
        [
            "table 'Cohort Offset'",
            f"\tlineageTag: {stable_id('Cohort Offset')}",
            "",
            f"\tcolumn {column}",
            "\t\tdataType: int64",
            "\t\tformatString: 0",
            f"\t\tlineageTag: {stable_id('Cohort Offset', column)}",
            "\t\tsummarizeBy: none",
            f"\t\tsourceColumn: [{column}]",
            "",
            "\tpartition 'Cohort Offset' = calculated",
            "\t\tmode: import",
            f'\t\tsource = SELECTCOLUMNS ( GENERATESERIES ( 0, 12, 1 ), "{column}", [Value] )',
            "",
        ]
    )


def relationships_tmdl() -> str:
    blocks = []
    for table, column, target, active in RELATIONSHIPS:
        lines = [f"relationship {stable_id('rel', table, column)}"]
        if not active:
            lines.append("\tisActive: false")
        lines += [
            f"\tfromColumn: {table}.{column}",
            f"\ttoColumn: {target}.{TARGET_KEY[target]}",
        ]
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)


def parameter_tmdl(name: str, value: str) -> str:
    return (
        f'expression {name} = "{value}" meta '
        '[IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n'
        f"\tlineageTag: {stable_id('expression', name)}\n"
    )


def model_tmdl() -> str:
    refs = "\n".join(f"ref table {quote(t)}" for t in [MEASURES, *TABLES, "Cohort Offset"])
    return (
        "model Model\n"
        "\tculture: en-US\n"
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3\n"
        "\tsourceQueryCulture: en-US\n\n"
        # Auto date/time would add a hidden date table per date column, and
        # compete with dim_date for time intelligence.
        "annotation __PBI_TimeIntelligenceEnabled = 0\n\n"
        f"{refs}\n"
    )


# --- report (PBIR) ------------------------------------------------------------


def literal(value: str) -> dict:
    return {"expr": {"Literal": {"Value": value}}}


def text(value: str) -> dict:
    return literal("'" + value.replace("'", "''") + "'")


def field(ref: str) -> dict:
    """'table[column]' is a column; anything else is a measure."""
    match = re.fullmatch(r"(.+)\[(.+)\]", ref)
    kind, entity, prop = ("Column", *match.groups()) if match else ("Measure", MEASURES, ref)
    return {kind: {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def projection(ref: str, label: str | None = None) -> dict:
    match = re.fullmatch(r"(.+)\[(.+)\]", ref)
    query_ref = f"{match[1]}.{match[2]}" if match else f"{MEASURES}.{ref}"
    out = {"field": field(ref), "queryRef": query_ref, "active": True}
    if not match:
        del out["active"]
    if label:
        out["displayName"] = label
    return out


Box = tuple[int, int, int, int]


class Page:
    def __init__(self, slug: str, title: str):
        self.slug, self.title = slug, title
        self.visuals: list[dict] = []
        self.unfiltered: list[tuple[str, str]] = []
        self.textbox("title", title, (20, 12, 400, 44), size="20pt", bold=True)

    def add(self, name: str, box: Box, visual: dict) -> None:
        x, y, width, height = box
        order = len(self.visuals)
        self.visuals.append(
            {
                "$schema": f"{REPORT_SCHEMAS}/visualContainer/2.4.0/schema.json",
                "name": name,
                "position": {
                    "x": x,
                    "y": y,
                    "z": order * 1000,
                    "width": width,
                    "height": height,
                    "tabOrder": order * 1000,
                },
                "visual": visual,
            }
        )

    def textbox(self, name: str, content: str, box: Box, *, size="10pt", bold=False) -> None:
        style = {"fontSize": size} | ({"fontWeight": "bold"} if bold else {})
        runs = [{"textRuns": [{"value": content, "textStyle": style}]}]
        objects = {"general": [{"properties": {"paragraphs": runs}}]}
        self.add(name, box, {"visualType": "textbox", "objects": objects})

    def chart(
        self,
        name: str,
        kind: str,
        box: Box,
        roles: dict[str, list],
        *,
        title: str | None = None,
        sort: tuple[str, str] | None = None,
        objects: dict | None = None,
    ) -> None:
        state = {
            role: {
                "projections": [
                    projection(*r) if isinstance(r, tuple) else projection(r) for r in refs
                ]
            }
            for role, refs in roles.items()
        }
        query: dict = {"queryState": state}
        if sort:
            query["sortDefinition"] = {
                "sort": [{"field": field(sort[0]), "direction": sort[1]}],
                "isDefaultSort": False,
            }
        visual: dict = {"visualType": kind, "query": query, "drillFilterOtherVisuals": True}
        if objects:
            visual["objects"] = objects
        if title:
            properties = {"show": literal("true"), "text": text(title)}
            visual["visualContainerObjects"] = {"title": [{"properties": properties}]}
        self.add(name, box, visual)

    def card(self, name: str, box: Box, measure: str, label: str, *, small=False) -> None:
        size = {"fontSize": literal("12D" if small else "24D")}
        self.chart(
            name,
            "card",
            box,
            {"Values": [(measure, label)]},
            # Units off: the format strings already say what to show.
            objects={"labels": [{"properties": size | {"labelDisplayUnits": literal("1D")}}]},
        )

    def slicer(self, name: str, box: Box, ref: str, label: str, default: str | None = None):
        objects: dict = {
            "data": [{"properties": {"mode": text("Dropdown")}}],
            "header": [{"properties": {"show": literal("true"), "text": text(label)}}],
        }
        if default:
            table, column = re.fullmatch(r"(.+)\[(.+)\]", ref).groups()
            source = {"SourceRef": {"Source": "d"}}
            condition = {
                "In": {
                    "Expressions": [{"Column": {"Expression": source, "Property": column}}],
                    "Values": [[{"Literal": {"Value": default}}]],
                }
            }
            query = {
                "Version": 2,
                "From": [{"Name": "d", "Entity": table, "Type": 0}],
                "Where": [{"Condition": condition}],
            }
            objects["general"] = [{"properties": {"filter": {"filter": query}}}]
        self.chart(name, "slicer", box, {"Values": [ref]}, objects=objects)

    def ignore(self, source: str, *targets: str) -> None:
        """Stop a slicer filtering these visuals, so a trend keeps its months."""
        self.unfiltered += [(source, target) for target in targets]

    def page_json(self) -> dict:
        out = {
            "$schema": f"{REPORT_SCHEMAS}/page/2.0.0/schema.json",
            "name": self.slug,
            "displayName": self.title,
            "displayOption": "FitToPage",
            "height": 720,
            "width": 1280,
        }
        if self.unfiltered:
            out["visualInteractions"] = [
                {"source": s, "target": t, "type": "NoFilter"} for s, t in self.unfiltered
            ]
        return out


MONTH = "dim_date[month_start_date]"
YEAR = "dim_date[year_number]"
REGION = "dim_region[region]"
SEGMENT = "dim_customer[segment]"
CATEGORY = "dim_product[category]"
SLOTS: list[Box] = [(1080, 8, 180, 60), (890, 8, 180, 60), (700, 8, 180, 60), (510, 8, 180, 60)]
LEGEND = {"legend": [{"properties": {"show": literal("true"), "position": text("Top")}}]}


def add_slicers(page: Page, *specs: tuple) -> None:
    for box, spec in zip(reversed(SLOTS[: len(specs)]), specs, strict=True):
        name, ref, label, *default = spec
        page.slicer(name, box, ref, label, *default)


def executive_overview() -> Page:
    page = Page("executive_overview", "Executive Overview")
    add_slicers(
        page,
        ("slicer_month", MONTH, "Month", f"datetime'{LATEST_MONTH}T00:00:00'"),
        ("slicer_region", REGION, "Region"),
        ("slicer_segment", SEGMENT, "Segment"),
    )
    cards = [
        ("revenue", "Revenue (Card)", "Revenue", "Revenue YoY %"),
        ("margin", "Gross Margin %", "Gross margin", "Gross Margin % YoY pp"),
        ("orders", "Orders", "Orders", "Orders YoY %"),
        ("aov", "Average Order Value", "Average order value", "Average Order Value YoY %"),
        ("customers", "Active Customers", "Active customers", "Active Customers YoY %"),
    ]
    for i, (key, measure, label, growth) in enumerate(cards):
        x = 20 + i * 250
        page.card(f"card_{key}", (x, 80, 240, 90), measure, label)
        page.card(f"card_{key}_yoy", (x, 170, 240, 60), growth, "vs prior year", small=True)
    page.chart(
        "trend_revenue",
        "lineChart",
        (20, 240, 780, 225),
        {"Category": [MONTH], "Y": ["Revenue", ("Revenue PY", "Prior year")]},
        title="Revenue by month, with prior year",
        sort=(MONTH, "Ascending"),
    )
    page.chart(
        "bar_region",
        "barChart",
        (810, 240, 450, 225),
        {"Category": [REGION], "Y": ["Revenue"]},
        title="Revenue by region",
        sort=("Revenue", "Descending"),
    )
    page.chart(
        "combo_margin",
        "lineStackedColumnComboChart",
        (20, 475, 1240, 230),
        {"Category": [MONTH], "Y": ["Revenue"], "Y2": ["Gross Margin %"]},
        title="Revenue and gross margin % by month",
        sort=(MONTH, "Ascending"),
        objects=LEGEND,
    )
    page.ignore("slicer_month", "trend_revenue", "combo_margin")
    return page


def sales_performance() -> Page:
    page = Page("sales_performance", "Sales Performance")
    add_slicers(
        page,
        ("slicer_year", YEAR, "Year", f"{LATEST_FULL_YEAR}L"),
        ("slicer_region", REGION, "Region"),
        ("slicer_segment", SEGMENT, "Segment"),
        ("slicer_category", CATEGORY, "Category"),
    )
    page.chart(
        "column_category",
        "columnChart",
        (20, 80, 780, 300),
        {"Category": [MONTH], "Series": [CATEGORY], "Y": ["Revenue"]},
        title="Revenue by category and month",
        sort=(MONTH, "Ascending"),
        objects=LEGEND,
    )
    page.chart(
        "bar_margin",
        "barChart",
        (810, 80, 450, 300),
        {"Category": [CATEGORY], "Y": ["Gross Margin %"]},
        title="Gross margin % by category",
        sort=("Gross Margin %", "Ascending"),
    )
    page.chart(
        "matrix_territory",
        "pivotTable",
        (20, 390, 1240, 315),
        {
            "Rows": [REGION, "dim_region[country_name]", "dim_region[sales_territory]"],
            "Values": [
                "Revenue",
                "Units Sold",
                "Gross Margin %",
                ("AOV by Category Guard", "Average order value"),
                "Revenue YoY %",
            ],
        },
        title="Territory detail",
    )
    return page


def customers() -> Page:
    page = Page("customers", "Customers")
    add_slicers(
        page,
        ("slicer_month", MONTH, "Month", f"datetime'{LATEST_MONTH}T00:00:00'"),
        ("slicer_region", REGION, "Region"),
        ("slicer_segment", SEGMENT, "Segment"),
    )
    cards = [
        ("active", "Active Customers", "Active"),
        ("new", "New Customers", "New"),
        ("returning", "Returning Customers", "Returning"),
        ("retention", "Retention Rate", "Retention (month over month)"),
    ]
    for i, (key, measure, label) in enumerate(cards):
        page.card(f"card_{key}", (20 + i * 312, 80, 304, 90), measure, label)
    page.chart(
        "column_new_returning",
        "columnChart",
        (20, 180, 1240, 200),
        {"Category": [MONTH], "Y": ["New Customers", "Returning Customers"]},
        title="New and returning customers by month",
        sort=(MONTH, "Ascending"),
        objects=LEGEND,
    )
    gradient = {
        "linearGradient2": {
            "min": {"color": {"Literal": {"Value": "'#FFFFFF'"}}},
            "max": {"color": {"Literal": {"Value": "'#2A5D8F'"}}},
            "nullColoringStrategy": {"strategy": {"Literal": {"Value": "'noColor'"}}},
        }
    }
    fill = {"FillRule": {"Input": field("Cohort Retention %"), "FillRule": gradient}}
    shading = {
        "properties": {"backColor": {"solid": {"color": {"expr": fill}}}},
        "selector": {
            "data": [{"dataViewWildcard": {"matchingOption": 1}}],
            "metadata": f"{MEASURES}.Cohort Retention %",
        },
    }
    page.chart(
        "matrix_cohort",
        "pivotTable",
        (20, 390, 900, 315),
        {
            "Rows": [("dim_customer[cohort_month]", "Cohort")],
            "Columns": ["Cohort Offset[months_since_first_order]"],
            "Values": ["Cohort Retention %"],
        },
        title="Share of each cohort ordering, by months since first order",
        objects={
            "values": [shading],
            "subTotals": [
                {
                    "properties": {
                        "rowSubtotals": literal("false"),
                        "columnSubtotals": literal("false"),
                    }
                }
            ],
        },
    )
    page.textbox(
        "note_customers",
        "Retention compares each month with the month before it, so it is blank for "
        "January 2023. Customers are counted under the segment they held when they "
        "ordered. 57 of them ordered under more than one, so segment counts can add up "
        "to slightly more than the company total.",
        (930, 390, 330, 315),
    )
    page.ignore("slicer_month", "column_new_returning", "matrix_cohort")
    return page


def returns() -> Page:
    page = Page("returns", "Returns")
    add_slicers(
        page,
        ("slicer_year", YEAR, "Year"),
        ("slicer_region", REGION, "Region"),
        ("slicer_category", CATEGORY, "Category"),
    )
    cards = [
        ("rate", "Return Rate (Units)", "Return rate (units)"),
        ("refunds", "Refunds", "Refunds"),
        ("units", "Returned Units", "Returned units"),
        ("net", "Net Revenue After Refunds", "Net revenue after refunds"),
    ]
    for i, (key, measure, label) in enumerate(cards):
        page.card(f"card_{key}", (20 + i * 312, 80, 304, 90), measure, label)
    page.chart(
        "bar_rate_category",
        "barChart",
        (20, 180, 615, 260),
        {"Category": [CATEGORY], "Y": ["Return Rate (Units)"]},
        title="Return rate by category",
        sort=("Return Rate (Units)", "Descending"),
    )
    page.chart(
        "bar_reasons",
        "barChart",
        (645, 180, 615, 260),
        {"Category": ["fact_returns[reason_code]"], "Y": ["Returned Units"]},
        title="Returned units by reason",
        sort=("Returned Units", "Descending"),
    )
    page.chart(
        "line_lag",
        "lineChart",
        (20, 450, 1240, 255),
        {
            "Category": [MONTH],
            "Y": [
                ("Refunds", "By month of sale"),
                ("Refunds by Return Month", "By month returned"),
            ],
        },
        title="Refunds by month of sale and by month returned",
        sort=(MONTH, "Ascending"),
    )
    return page


def build_pages() -> list[Page]:
    return [executive_overview(), sales_performance(), customers(), returns()]


# --- writing ------------------------------------------------------------------


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.rstrip("\n") + "\n", encoding="utf-8")


def platform(kind: str) -> dict:
    return {
        "$schema": f"{SCHEMAS}/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": kind, "displayName": NAME},
        "config": {"version": "2.0", "logicalId": stable_id("platform", kind)},
    }


def write_model(root: Path) -> None:
    write_json(root / ".platform", platform("SemanticModel"))
    write_json(
        root / "definition.pbism",
        {
            "$schema": f"{SCHEMAS}/item/semanticModel/definitionProperties/1.0.0/schema.json",
            "version": "4.2",
            "settings": {},
        },
    )
    definition = root / "definition"
    write_text(definition / "database.tmdl", "database\n\tcompatibilityLevel: 1600\n")
    write_text(definition / "model.tmdl", model_tmdl())
    write_text(definition / "relationships.tmdl", relationships_tmdl())
    write_text(
        definition / "expressions.tmdl",
        parameter_tmdl("PgServer", "localhost:5433")
        + "\n"
        + parameter_tmdl("PgDatabase", "sales_analytics"),
    )
    for table in TABLES:
        write_text(definition / "tables" / f"{table}.tmdl", table_tmdl(table))
    measures = parse_measures((HERE / "measures.dax").read_text(encoding="utf-8"))
    write_text(definition / "tables" / f"{MEASURES}.tmdl", measures_tmdl(measures))
    write_text(definition / "tables" / "Cohort Offset.tmdl", cohort_offset_tmdl())


def write_report(root: Path) -> None:
    write_json(root / ".platform", platform("Report"))
    write_json(
        root / "definition.pbir",
        {
            "$schema": f"{SCHEMAS}/item/report/definitionProperties/2.0.0/schema.json",
            "version": "4.0",
            "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}},
        },
    )
    definition = root / "definition"
    write_json(
        definition / "version.json",
        {"$schema": f"{REPORT_SCHEMAS}/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
    )
    theme_item = {"name": "theme.json", "path": "theme.json", "type": "CustomTheme"}
    version = {"visual": "2.4.0", "report": "3.0.0", "page": "2.0.0"}
    write_json(
        definition / "report.json",
        {
            "$schema": f"{REPORT_SCHEMAS}/report/3.0.0/schema.json",
            "themeCollection": {
                "customTheme": {
                    "name": "theme.json",
                    "reportVersionAtImport": version,
                    "type": "RegisteredResources",
                }
            },
            "resourcePackages": [
                {
                    "name": "RegisteredResources",
                    "type": "RegisteredResources",
                    "items": [theme_item],
                }
            ],
        },
    )
    resources = root / "StaticResources" / "RegisteredResources"
    resources.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / "theme.json", resources / "theme.json")

    pages = build_pages()
    write_json(
        definition / "pages" / "pages.json",
        {
            "$schema": f"{REPORT_SCHEMAS}/pagesMetadata/1.0.0/schema.json",
            "pageOrder": [p.slug for p in pages],
            "activePageName": pages[0].slug,
        },
    )
    for page in pages:
        folder = definition / "pages" / page.slug
        write_json(folder / "page.json", page.page_json())
        for visual in page.visuals:
            write_json(folder / "visuals" / visual["name"] / "visual.json", visual)


def generate(out: Path, *, force: bool = False) -> None:
    model, report = out / f"{NAME}.SemanticModel", out / f"{NAME}.Report"
    if not force and (model.exists() or report.exists()):
        raise SystemExit(
            "The project already exists. --force regenerates it and discards any "
            "edits made in Power BI Desktop."
        )
    for folder in (model, report):
        shutil.rmtree(folder, ignore_errors=True)
    write_model(model)
    write_report(report)
    write_json(
        out / f"{NAME}.pbip",
        {
            "$schema": f"{SCHEMAS}/pbip/pbipProperties/1.0.0/schema.json",
            "version": "1.0",
            "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
            "settings": {"enableAutoRecovery": True},
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="overwrite an existing project")
    generate(HERE, force=parser.parse_args().force)
    print(f"wrote {HERE / NAME}.pbip")
