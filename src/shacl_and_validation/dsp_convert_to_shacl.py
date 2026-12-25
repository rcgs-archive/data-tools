#!/usr/bin/env python3
"""DSP または平坦化したメタデータスキーマ Excel から SHACL Turtle を作る。"""

from __future__ import annotations

import argparse
from pathlib import Path

from openpyxl import load_workbook

PREFIXES = {
    "sh": "http://www.w3.org/ns/shacl#",
    "dcat": "http://www.w3.org/ns/dcat#",
    "dcterms": "http://purl.org/dc/terms/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "ex": "http://example.org/shapes/",
    "ma": "https://mediaarts-db.artmuseums.go.jp/data/property/",
    "class": "https://mediaarts-db.artmuseums.go.jp/data/class/",
    "schema": "https://schema.org/",
    "skos": "http://schema.org/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "rcgs": "https://collection.rcgs.jp/terms/",
    "dcndl": "http://ndl.go.jp/dcndl/terms/",
    "owl": "http://www.w3.org/2002/07/owl#",
}

SKIP_CLASSES = {"@NS", "rcgs:Thing"}
RANGE_OVERRIDES = {
    ("rcgs:Work", "schema:character"): "rcgs:Thing",
    ("rcgs:Work", "schema:subjectOf"): "rcgs:Topic",
}


def cell_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def shorten_uri(uri: str) -> str:
    if ":" in uri and not uri.startswith("http"):
        return uri
    longest = ""
    prefix_to_use = None
    for prefix, namespace in PREFIXES.items():
        if uri.startswith(namespace) and len(namespace) > len(longest):
            longest = namespace
            prefix_to_use = prefix
    if prefix_to_use:
        return f"{prefix_to_use}:{uri[len(longest):]}"
    return f"<{uri}>"


def process_max_count(value) -> int | None:
    text = cell_text(value).upper()
    if not text or text in {"N", "-", "NONE"}:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def process_min_count(value) -> int:
    text = cell_text(value)
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


def turtle_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def infer_range(target_class: str, uri: str, value_type: str, constraint: str) -> str:
    override = RANGE_OVERRIDES.get((target_class, uri))
    if override:
        return override
    if constraint:
        if constraint.startswith('"') or constraint.startswith("http"):
            return constraint
        if constraint == "URI":
            return "dcterms:URI"
        if constraint.startswith("bibo:"):
            return "rdfs:Class"
        return constraint
    if value_type in {"文字列", "ID"}:
        return "xsd:string"
    if value_type == "整数":
        return "xsd:integer"
    if value_type == "参照値":
        if uri == "rdfs:seeAlso":
            return "dcterms:URI"
        return "rdfs:Class"
    return ""


def read_rows(path: Path) -> list[dict[str, str]]:
    workbook = load_workbook(path, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    if not rows:
        return []
    first = cell_text(rows[0][0] if rows[0] else "")
    if first == "[@NS]" or first.startswith("["):
        return read_dsp_rows(rows)
    return read_flat_rows(rows)


def read_dsp_rows(rows: list[tuple]) -> list[dict[str, str]]:
    current = ""
    records = []
    for row in rows:
        label = cell_text(row[0] if row else "")
        uri = cell_text(row[1] if row and len(row) > 1 else "").replace("dctems:", "dcterms:")
        if label.startswith("[") and label.endswith("]"):
            current = label[1:-1]
            continue
        if not current or current in SKIP_CLASSES or not uri or uri == "プロパティ":
            continue
        records.append(
            {
                "クラス": current,
                "ラベル": label,
                "URI": uri,
                "最小出現回数": cell_text(row[2] if len(row) > 2 else ""),
                "最大出現回数": cell_text(row[3] if len(row) > 3 else ""),
                "値タイプ": cell_text(row[4] if len(row) > 4 else ""),
                "値制約": cell_text(row[5] if len(row) > 5 else ""),
                "コメント": cell_text(row[6] if len(row) > 6 else ""),
            }
        )
    return records


def read_flat_rows(rows: list[tuple]) -> list[dict[str, str]]:
    header = [cell_text(value).replace("\ufeff", "") for value in rows[0]]
    records = []
    for row in rows[1:]:
        record = {header[i]: cell_text(row[i] if i < len(row) else "") for i in range(len(header))}
        if record.get("URI") and record.get("クラス"):
            records.append(record)
    return records


def range_statement(value_range: str) -> str:
    if not value_range:
        return ""
    if value_range.startswith("xsd:"):
        return f"        sh:datatype {value_range} ;"
    if value_range.startswith('"'):
        return f"        sh:in ({value_range}) ;"
    return f"        sh:class {shorten_uri(value_range)} ;"


def convert(records: list[dict[str, str]]) -> str:
    shapes: dict[str, str] = {}
    for record in records:
        uri = record.get("URI", "")
        target_class = record.get("クラス", "")
        value_range = record.get("値域") or infer_range(
            target_class,
            uri,
            record.get("値タイプ", ""),
            record.get("値制約", ""),
        )
        max_count = process_max_count(record.get("最大出現回数"))
        if not uri or not target_class or not value_range:
            continue
        if max_count is None and cell_text(record.get("最大出現回数")).upper() not in {"", "N", "-", "NONE"}:
            continue

        shape_name = target_class.split(":")[-1] + "Shape"
        shape_uri = f"ex:{shape_name}"
        if shape_uri not in shapes:
            shapes[shape_uri] = (
                f"{shape_uri}\n    a sh:NodeShape ;\n    sh:targetClass {target_class} ;\n"
            )

        property_lines = [
            "    sh:property [",
            f"        sh:path {shorten_uri(uri)} ;",
        ]
        label = record.get("ラベル", "")
        if label:
            property_lines.append(f'        sh:name "{turtle_escape(label)}"@ja ;')
        property_lines.append(f"        sh:minCount {process_min_count(record.get('最小出現回数'))} ;")
        if max_count is not None:
            property_lines.append(f"        sh:maxCount {max_count} ;")
        statement = range_statement(value_range)
        if statement:
            property_lines.append(statement)
        comment = record.get("コメント", "")
        if comment:
            property_lines.append(f'        sh:description "{turtle_escape(comment)}"@ja ;')
        property_lines.append("    ] ;")
        shapes[shape_uri] += "\n".join(property_lines) + "\n"

    header = "\n".join(f"@prefix {prefix}: <{uri}> ." for prefix, uri in PREFIXES.items()) + "\n"
    body = "".join(shape.rstrip(";") + ".\n\n" for shape in shapes.values())
    return header + body


def default_input() -> Path:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "DSPver140.xlsx",
        here.parent.parent / "metadata-schema" / "DSPver140.xlsx",
        here / "rcgs_metadataschema.xlsx",
    ]
    for path in candidates:
        if path.exists():
            return path
    return candidates[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="DSP Excel から SHACL Turtle を作る")
    parser.add_argument("--input", type=Path, default=default_input())
    parser.add_argument("--output", type=Path, default=Path("rcgs_shacl_schema.ttl"))
    args = parser.parse_args()
    records = read_rows(args.input)
    args.output.write_text(convert(records), encoding="utf-8")
    print(f"SHACL スキーマを {args.output} に出力しました。")
    print(f"入力: {args.input}")
    print(f"プロパティ行: {len(records)}")


if __name__ == "__main__":
    main()
