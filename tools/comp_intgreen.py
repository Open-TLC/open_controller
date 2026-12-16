#!/usr/bin/env python3
"""Compare two signal-group intergreen matrices and write a Markdown report.

Usage from the repository root:
    python tools/comp_intgreen.py itc_intergreens.json oc_intergreens.yaml

Each JSON or YAML file must contain ``group_list`` and a square ``intergreens``
matrix. The matrix may be at the document root or nested in a controller
configuration. Matrix rows are ending (conflicting) groups and columns are
starting groups. The report is written to ``tools/intergreen_comparison.md`` by default.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT = SCRIPT_DIR / "intergreen_comparison.md"


@dataclass(frozen=True)
class Matrix:
    path: Path
    groups: tuple[int, ...]
    values: dict[int, dict[int, float]]


def group_number(value: Any) -> int:
    text = str(value).strip()
    if text.lower().startswith("group"):
        text = text[5:]
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid signal-group identifier: {value!r}") from exc


def load_document(path: Path) -> Any:
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc

    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    if suffix in {".yaml", ".yml"}:
        try:
            return yaml.safe_load(content)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML in {path}: {exc}") from exc

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        try:
            return yaml.safe_load(content)
        except yaml.YAMLError as exc:
            raise ValueError(f"Cannot parse {path} as JSON or YAML: {exc}") from exc


def find_matrix_data(document: Any, path: Path) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("group_list"), list) and isinstance(
                node.get("intergreens"), list
            ):
                candidates.append(node)
                return
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(document)
    if not candidates:
        raise ValueError(
            f"{path} contains no object with group_list and intergreens arrays"
        )
    if len(candidates) > 1:
        raise ValueError(
            f"{path} contains {len(candidates)} intergreen matrices; "
            "provide a file with only one matrix"
        )
    return candidates[0]


def load_matrix(path: Path) -> Matrix:
    document = load_document(path)
    data = find_matrix_data(document, path)
    raw_groups = data.get("group_list")
    raw_values = data.get("intergreens")
    if not isinstance(raw_groups, list) or not isinstance(raw_values, list):
        raise ValueError(f"{path} must contain group_list and intergreens arrays")

    groups = tuple(group_number(group) for group in raw_groups)
    if len(set(groups)) != len(groups):
        raise ValueError(f"{path} contains duplicate signal-group identifiers")
    if len(raw_values) != len(groups):
        raise ValueError(
            f"{path}: matrix has {len(raw_values)} rows for {len(groups)} groups"
        )

    matrix: dict[int, dict[int, float]] = {}
    for row_index, (group, raw_row) in enumerate(zip(groups, raw_values), start=1):
        if not isinstance(raw_row, list) or len(raw_row) != len(groups):
            raise ValueError(
                f"{path}: row {row_index} must contain exactly {len(groups)} values"
            )
        matrix[group] = {}
        for column_group, raw_value in zip(groups, raw_row):
            try:
                value = float(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"{path}: invalid value at row {group}, column {column_group}"
                ) from exc
            if not math.isfinite(value) or value < 0:
                raise ValueError(
                    f"{path}: value at row {group}, column {column_group} "
                    "must be finite and non-negative"
                )
            matrix[group][column_group] = value

    return Matrix(path, groups, matrix)


def format_value(value: float) -> str:
    rounded = round(value, 1)
    if math.isclose(rounded, round(rounded), abs_tol=1e-9):
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def format_difference(value: float) -> str:
    text = format_value(abs(value))
    if value > 0:
        return f"+{text}"
    if value < 0:
        return f"-{text}"
    return "0"


def matrix_table(
    title: str,
    row_matrix: Matrix,
    comparison_matrix: Matrix,
    groups: tuple[int, ...],
    *,
    difference: bool = False,
) -> str:
    row_width = max(5, len("R\\C"))
    cell_width = max(6, max((len(str(group)) for group in groups), default=1) + 2)
    row_header = "R/C"
    separator_parts = ["-" * (row_width + 1)]
    separator_parts.extend("-" * (cell_width + 2) for _ in groups[:-1])
    separator_parts.append("-" * (cell_width + 1))
    separator = "+".join(separator_parts)
    lines = [
        f"## {title}",
        "",
        "Rows are ending (conflicting) groups; columns are starting groups. Values are seconds.",
        "```text",
        f"{row_header:>{row_width}} | "
        + " | ".join(f"{group:>{cell_width}}" for group in groups),
        separator,
    ]

    for row_group in groups:
        cells: list[str] = []
        for column_group in groups:
            row_values = row_matrix.values.get(row_group)
            comparison_values = comparison_matrix.values.get(row_group)
            if (
                row_values is None
                or comparison_values is None
                or column_group not in row_values
                or column_group not in comparison_values
            ):
                cells.append(f"{'n/a':>{cell_width}}")
                continue

            value = row_values[column_group]
            other = comparison_values[column_group]
            if difference:
                if value == 0 and other == 0:
                    display = ""
                else:
                    display = format_difference(value - other)
                    if (value == 0) != (other == 0):
                        display += "!"
            else:
                display = format_value(value)
            cells.append(f"{display:>{cell_width}}")
        lines.append(f"{row_group:>{row_width}} | " + " | ".join(cells))

    lines.append("```")
    return "\n".join(lines)


@dataclass
class DifferenceCounts:
    comparable_conflicts: int = 0
    exact: int = 0
    around_one_second: int = 0
    greater_than_one_point_one: int = 0
    negative: int = 0
    small_positive: int = 0
    plus_point_nine: int = 0
    plus_one: int = 0


def conflict_summary(
    itc: Matrix,
    oc: Matrix,
    common_groups: set[int],
) -> tuple[DifferenceCounts, list[str], list[str]]:
    counts = DifferenceCounts()
    missing_from_oc: list[str] = []
    extra_in_oc: list[str] = []

    for target_group in sorted(common_groups):
        for conflict_group in sorted(common_groups):
            itc_value = itc.values[target_group][conflict_group]
            oc_value = oc.values[target_group][conflict_group]
            if itc_value == 0 and oc_value == 0:
                continue

            counts.comparable_conflicts += 1
            delta = round(oc_value - itc_value, 10)
            if delta == 0:
                counts.exact += 1
            elif 0.8 <= delta <= 1.1:
                counts.around_one_second += 1
                if math.isclose(delta, 0.9, abs_tol=1e-9):
                    counts.plus_point_nine += 1
                if math.isclose(delta, 1.0, abs_tol=1e-9):
                    counts.plus_one += 1
            elif delta > 1.1:
                counts.greater_than_one_point_one += 1
            elif delta < 0:
                counts.negative += 1
            else:
                counts.small_positive += 1

            if itc_value > 0 and oc_value == 0:
                missing_from_oc.append(
                    f"- Conflict group {target_group} -> starting group "
                    f"{conflict_group}: OC 0 s, ITC {format_value(itc_value)} s"
                )
            elif oc_value > 0 and itc_value == 0:
                extra_in_oc.append(
                    f"- Conflict group {target_group} -> starting group "
                    f"{conflict_group}: OC {format_value(oc_value)} s, ITC 0 s"
                )

    return counts, missing_from_oc, extra_in_oc


def summary_section(
    itc: Matrix,
    oc: Matrix,
    all_groups: tuple[int, ...],
    common_groups: set[int],
) -> str:
    counts, missing, extra = conflict_summary(itc, oc, common_groups)
    missing_text = "\n".join(missing) if missing else "No pairs."
    extra_text = "\n".join(extra) if extra else "No pairs."
    incomparable = sorted(set(all_groups) - common_groups)
    group_note = (
        ", ".join(str(group) for group in incomparable)
        if incomparable
        else "none"
    )
    small_positive = (
        f"- OC is between 0 and +0.8 s higher: {counts.small_positive}\n"
        if counts.small_positive
        else ""
    )

    return f"""## Conflict pair summary

Pairs are listed from conflict group (row) to starting group (column). Groups not present in both files ({group_note}) are excluded from pair comparisons.

### Conflict missing from OC (ITC > 0, OC = 0)

{missing_text}

### Conflict extra in OC (OC > 0, ITC = 0)

{extra_text}

## Difference summary

Differences are OC minus ITC. The {counts.comparable_conflicts} comparable cells with a conflict in at least one matrix are classified below. Cells where both values are zero are excluded.

- Exact match: {counts.exact}
- OC is +0.8 to +1.1 s higher: {counts.around_one_second} ({counts.plus_one} at +1.0 s; {counts.plus_point_nine} at +0.9 s)
- OC is more than +1.1 s higher: {counts.greater_than_one_point_one}
- OC is lower than ITC: {counts.negative}
{small_positive}
The cluster of about +1 s differences may be related to whether a 1-second red-amber interval at green start was included in the calculation. This is a possible explanation, not something established by the matrices alone.
"""


def build_report(itc: Matrix, oc: Matrix) -> str:
    all_groups = tuple(sorted(set(itc.groups) | set(oc.groups)))
    common_groups = set(itc.groups) & set(oc.groups)
    sections = [
        "# Intergreen matrix comparison",
        "",
        "Difference table is calculated as Open Controller minus ITC.",
        "In the difference table, blank cells mean neither matrix has a conflict (both values are zero). A displayed 0 means the conflict exists and the intergreen values match.",
        "Cells marked ! have a conflict in only one matrix: positive values (+...!) mean the conflict exists only in Open Controller; negative values (-...!) mean it exists only in ITC.",
        "Groups absent from one input are shown as n/a and excluded from difference counts.",
        "",
        matrix_table(f"ITC: {itc.path.name}", itc, itc, all_groups),
        "",
        matrix_table(f"Open Controller: {oc.path.name}", oc, oc, all_groups),
        "",
        matrix_table("Difference: Open Controller - ITC", oc, itc, all_groups, difference=True),
        "",
        summary_section(itc, oc, all_groups, common_groups),
    ]
    return "\n".join(sections).rstrip() + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare intergreen matrices from two JSON or YAML files and write a Markdown report."
    )
    parser.add_argument("itc_file", type=Path, help="ITC intergreen matrix JSON or YAML")
    parser.add_argument("oc_file", type=Path, help="Open Controller intergreen matrix JSON or YAML")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Markdown report path (default: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        itc = load_matrix(args.itc_file)
        oc = load_matrix(args.oc_file)
        report = build_report(itc, oc)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}")
        return 1

    counts, missing, extra = conflict_summary(
        itc,
        oc,
        set(itc.groups) & set(oc.groups),
    )
    print(f"Wrote {args.output}")
    print(
        f"Compared {counts.comparable_conflicts} conflict cells: "
        f"{counts.exact} exact, {counts.around_one_second} around +1 s, "
        f"{counts.greater_than_one_point_one} greater than +1.1 s, "
        f"{counts.negative} negative."
    )
    print(f"Conflict pairs missing from OC: {len(missing)}; extra in OC: {len(extra)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
