#!/usr/bin/env python3
"""Prepare a Korean Obsidian DB wiki from a folder of plain text notes.

This script intentionally does only deterministic setup and heuristic extraction.
Codex should still read the review files and write the final wiki pages.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path


SEGMENT = r"[A-Za-z_][A-Za-z0-9_$-]*"
QUALIFIED = rf"{SEGMENT}(?:\.{SEGMENT}){{0,3}}"
TABLE_PATTERNS = [
    ("sql-from-join", re.compile(rf"\b(?:from|join)\s+`?({QUALIFIED})`?", re.IGNORECASE)),
    ("sql-write", re.compile(rf"\b(?:into|update|merge\s+into|truncate\s+table)\s+`?({QUALIFIED})`?", re.IGNORECASE)),
    ("table-label", re.compile(rf"(?:테이블|table)\s*[:：]\s*`?({QUALIFIED})`?", re.IGNORECASE)),
    ("table-suffix", re.compile(rf"`?({QUALIFIED})`?\s*(?:테이블|table)", re.IGNORECASE)),
    ("backtick-qualified", re.compile(rf"`({SEGMENT}\.{SEGMENT}(?:\.{SEGMENT}){{0,2}})`")),
]

SQL_KEYWORDS = {
    "select",
    "from",
    "where",
    "join",
    "left",
    "right",
    "inner",
    "outer",
    "on",
    "and",
    "or",
    "group",
    "order",
    "by",
    "having",
    "limit",
    "table",
    "date",
    "timestamp",
    "count",
    "sum",
    "max",
    "min",
    "avg",
    "true",
    "false",
    "null",
}

SECTION_HINTS = {
    "columns": ["column", "columns", "컬럼", "필드", "스키마", "schema"],
    "ingestion": ["입수", "수집", "적재", "갱신", "주기", "배치", "batch", "refresh", "daily", "hourly"],
    "examples": ["select", "from", "join", "where", "group by", "예제", "쿼리", "sql"],
    "keys": ["key", "pk", "fk", "primary", "foreign", "join", "조인", "키"],
    "cautions": ["주의", "누락", "중복", "지연", "timezone", "time zone", "partition", "파티션", "제외", "필터"],
    "metrics": ["지표", "metric", "계산", "정의", "전환", "리텐션", "gmv", "arpu", "retention"],
}

REQUIRED_REVIEW_FILES = [
    "source-inventory.md",
    "extraction-plan.md",
    "ambiguous-tables.md",
    "unresolved-concepts.md",
    "source-conflicts.md",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare an Obsidian DB wiki from .txt files.")
    parser.add_argument("input_folder", type=Path, help="Folder containing source .txt files.")
    parser.add_argument("--output", required=True, type=Path, help="Output wiki folder.")
    parser.add_argument("--force", action="store_true", help="Allow writing into an existing output folder.")
    parser.add_argument("--no-raw-copy", action="store_true", help="Do not copy source txt files into raw/.")
    parser.add_argument("--max-preview", type=int, default=1200, help="Max preview characters per source file.")
    return parser.parse_args()


def read_text(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "cp949", "euc-kr"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def normalize_table_name(name: str) -> str:
    name = name.strip().strip("`\"'[](){};,")
    name = re.sub(r"\s+", "", name)
    return name


def is_probable_table(name: str) -> bool:
    if not name:
        return False
    lowered = name.lower()
    if lowered in SQL_KEYWORDS:
        return False
    if lowered.endswith((".csv", ".txt", ".md", ".json")):
        return False
    if "." not in name and "_" not in name and len(name) < 4:
        return False
    return bool(re.fullmatch(QUALIFIED, name))


def slugify(value: str, fallback_prefix: str = "item") -> str:
    value = value.strip().lower()
    value = re.sub(r"[^\w.\-]+", "_", value, flags=re.UNICODE)
    value = re.sub(r"_+", "_", value).strip("._-")
    if not value:
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
        return f"{fallback_prefix}_{digest}"
    return value


def markdown_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def yaml_list(items: list[str], indent: int = 2) -> str:
    if not items:
        return " []"
    prefix = " " * indent
    return "\n" + "\n".join(f"{prefix}- {markdown_quote(item)}" for item in items)


def relativize(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


def safe_raw_rel(path: Path, input_root: Path) -> str:
    rel = path.relative_to(input_root)
    parts = [slugify(part, "source") if i < len(rel.parts) - 1 else part for i, part in enumerate(rel.parts)]
    return str(Path(*parts)).replace("\\", "/")


def line_number_for(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def line_context(text: str, offset: int, radius: int = 1) -> str:
    lines = text.splitlines()
    idx = max(0, line_number_for(text, offset) - 1)
    start = max(0, idx - radius)
    end = min(len(lines), idx + radius + 1)
    return "\n".join(lines[start:end]).strip()


def extract_table_mentions(text: str) -> list[dict[str, object]]:
    mentions: list[dict[str, object]] = []
    seen = set()
    for pattern_name, pattern in TABLE_PATTERNS:
        for match in pattern.finditer(text):
            raw_name = normalize_table_name(match.group(1))
            if not is_probable_table(raw_name):
                continue
            key = (raw_name.lower(), pattern_name, match.start())
            if key in seen:
                continue
            seen.add(key)
            mentions.append(
                {
                    "name": raw_name,
                    "pattern": pattern_name,
                    "line": line_number_for(text, match.start()),
                    "context": line_context(text, match.start()),
                }
            )
    return mentions


def extract_section_hints(text: str) -> dict[str, list[dict[str, object]]]:
    hints: dict[str, list[dict[str, object]]] = {key: [] for key in SECTION_HINTS}
    for line_no, line in enumerate(text.splitlines(), start=1):
        clean = line.strip()
        if not clean:
            continue
        lowered = clean.lower()
        for hint_name, needles in SECTION_HINTS.items():
            if any(needle in lowered for needle in needles):
                hints[hint_name].append({"line": line_no, "text": clean[:280]})
    return {key: value[:30] for key, value in hints.items() if value}


def extract_sql_snippets(text: str, limit: int = 6) -> list[str]:
    snippets: list[str] = []
    for match in re.finditer(r"```(?:sql)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL):
        block = match.group(1).strip()
        if re.search(r"\b(select|from|join|where|group\s+by)\b", block, re.IGNORECASE):
            snippets.append(block[:1500])
        if len(snippets) >= limit:
            return snippets

    lines = text.splitlines()
    current: list[str] = []
    sqlish = re.compile(r"\b(select|from|join|where|group\s+by|order\s+by|with|having|limit)\b", re.IGNORECASE)
    for line in lines:
        if sqlish.search(line):
            current.append(line.rstrip())
        elif current:
            if len(current) >= 2:
                snippets.append("\n".join(current)[:1500])
                if len(snippets) >= limit:
                    break
            current = []
    if current and len(current) >= 2 and len(snippets) < limit:
        snippets.append("\n".join(current)[:1500])
    return snippets


def load_template(skill_dir: Path, name: str) -> str:
    path = skill_dir / "templates" / name
    return path.read_text(encoding="utf-8")


def render_template(template: str, mapping: dict[str, str]) -> str:
    rendered = template
    for key, value in mapping.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    return rendered


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def source_preview(text: str, max_preview: int) -> str:
    preview = text.strip()[:max_preview]
    if len(text.strip()) > max_preview:
        preview += "\n..."
    return preview


def build_file_extraction(
    source_path: Path,
    raw_rel: str,
    text: str,
    mentions: list[dict[str, object]],
    hints: dict[str, list[dict[str, object]]],
    sql_snippets: list[str],
    max_preview: int,
    generated_at: str,
    template: str,
) -> str:
    table_lines = []
    for mention in mentions:
        table_lines.append(
            f"- `{mention['name']}` ({mention['pattern']}, line {mention['line']})\n"
            f"  - 근거: {str(mention['context']).replace(chr(10), ' / ')}"
        )
    if not table_lines:
        table_lines.append("- 감지된 테이블 후보 없음")

    hint_lines = []
    for hint_name, entries in hints.items():
        hint_lines.append(f"### {hint_name}")
        for entry in entries[:12]:
            hint_lines.append(f"- line {entry['line']}: {entry['text']}")
    if not hint_lines:
        hint_lines.append("- 감지된 섹션 힌트 없음")

    sql_lines = []
    for idx, snippet in enumerate(sql_snippets, start=1):
        sql_lines.append(f"### SQL 후보 {idx}\n\n```sql\n{snippet}\n```")
    if not sql_lines:
        sql_lines.append("- 감지된 SQL 후보 없음")

    mapping = {
        "SOURCE_FILE": raw_rel,
        "ORIGINAL_PATH": source_path.as_posix(),
        "GENERATED_AT": generated_at,
        "CHAR_COUNT": str(len(text)),
        "LINE_COUNT": str(len(text.splitlines())),
        "TABLE_CANDIDATES": "\n".join(table_lines),
        "SECTION_HINTS": "\n".join(hint_lines),
        "SQL_SNIPPETS": "\n\n".join(sql_lines),
        "PREVIEW": source_preview(text, max_preview),
    }
    return render_template(template, mapping)


def confidence_for_table(entry: dict[str, object]) -> str:
    patterns = set(entry["patterns"])
    count = int(entry["count"])
    if {"sql-from-join", "table-label"} & patterns:
        return "high"
    if {"sql-write", "table-suffix"} & patterns:
        return "high"
    if count >= 2 and len(patterns) >= 2:
        return "high"
    if "backtick-qualified" in patterns and count >= 2:
        return "medium"
    return "low"


def table_evidence_markdown(entry: dict[str, object], limit: int = 12) -> str:
    lines = []
    for evidence in entry["evidence"][:limit]:
        context = str(evidence["context"]).replace("\n", " / ")
        lines.append(f"- `{evidence['source_file']}` line {evidence['line']} ({evidence['pattern']}): {context}")
    return "\n".join(lines) if lines else "- 준비 스크립트에서 근거를 찾지 못했습니다."


def create_table_page(
    wiki_root: Path,
    skill_dir: Path,
    table_name: str,
    entry: dict[str, object],
    generated_at: str,
) -> None:
    slug = slugify(table_name, "table")
    source_files = sorted({str(e["source_file"]) for e in entry["evidence"]})
    template = load_template(skill_dir, "table.md")
    mapping = {
        "TABLE_NAME": table_name,
        "TABLE_SLUG": slug,
        "DISPLAY_NAME": f"{table_name} 테이블",
        "ALIASES_YAML": yaml_list([f"{table_name} 테이블", table_name]),
        "SOURCE_FILES_YAML": yaml_list(source_files),
        "LAST_GENERATED": generated_at,
        "STATUS": "draft" if confidence_for_table(entry) == "high" else "needs_review",
        "EVIDENCE": table_evidence_markdown(entry),
    }
    write_text(wiki_root / "tables" / f"{slug}.md", render_template(template, mapping))


def create_root_files(
    wiki_root: Path,
    skill_dir: Path,
    generated_at: str,
    high_tables: list[str],
    ambiguous_tables: list[str],
) -> None:
    table_links = "\n".join(
        f"- [[tables/{slugify(name, 'table')}|{name} 테이블]]" for name in sorted(high_tables)
    )
    if not table_links:
        table_links = "- 아직 확정된 테이블 문서가 없습니다."

    ambiguous_links = "\n".join(f"- `{name}`" for name in sorted(ambiguous_tables))
    if not ambiguous_links:
        ambiguous_links = "- 현재 없음"

    root = render_template(
        load_template(skill_dir, "root_index.md"),
        {
            "LAST_GENERATED": generated_at,
            "TABLE_LINKS": table_links,
            "AMBIGUOUS_TABLES": ambiguous_links,
        },
    )
    write_text(wiki_root / "index.md", root)

    table_index = render_template(
        load_template(skill_dir, "table_index.md"),
        {
            "LAST_GENERATED": generated_at,
            "TABLE_LINKS": table_links,
            "AMBIGUOUS_TABLES": ambiguous_links,
        },
    )
    write_text(wiki_root / "tables" / "index.md", table_index)

    concept_index = render_template(
        load_template(skill_dir, "concept_index.md"),
        {"LAST_GENERATED": generated_at},
    )
    write_text(wiki_root / "concepts" / "index.md", concept_index)


def create_review_files(
    wiki_root: Path,
    generated_at: str,
    files: list[dict[str, object]],
    table_entries: dict[str, dict[str, object]],
    high_tables: list[str],
    ambiguous_tables: list[str],
) -> None:
    inventory_lines = [
        "---",
        "type: review",
        f"last_generated: {generated_at}",
        "---",
        "",
        "# 원문 인벤토리",
        "",
        f"- 원문 파일 수: {len(files)}",
        f"- 확정 테이블 후보 수: {len(high_tables)}",
        f"- 애매한 테이블 후보 수: {len(ambiguous_tables)}",
        "",
        "## 파일 목록",
        "",
    ]
    for item in files:
        inventory_lines.append(
            f"- `{item['raw_rel']}`: {item['line_count']} lines, {item['char_count']} chars, "
            f"{len(item['table_mentions'])} table mentions"
        )
    write_text(wiki_root / "review" / "source-inventory.md", "\n".join(inventory_lines) + "\n")

    plan_lines = [
        "---",
        "type: review",
        f"last_generated: {generated_at}",
        "---",
        "",
        "# 추출 계획",
        "",
        "## Codex 작업 순서",
        "",
        "1. `review/extractions/`의 파일별 추출 결과를 읽는다.",
        "2. 확정 테이블 후보를 `tables/*.md`에서 한국어 문서로 정리한다.",
        "3. 독립 참조할 가치가 있는 분석/비즈니스 개념만 `concepts/*.md`로 만든다.",
        "4. 주요 분석 영역을 `domains/*.md`로 묶고 Mermaid 관계도를 추가한다.",
        "5. 충돌과 불확실성은 본문 단정 대신 `확인 필요`와 review 문서에 남긴다.",
        "6. `scripts/validate_wiki.py`를 실행해 구조 오류를 고친다.",
        "",
        "## 우선 테이블 후보",
        "",
    ]
    plan_lines.extend(f"- `{name}`" for name in sorted(high_tables))
    if not high_tables:
        plan_lines.append("- 없음")
    write_text(wiki_root / "review" / "extraction-plan.md", "\n".join(plan_lines) + "\n")

    ambiguous_lines = [
        "---",
        "type: review",
        f"last_generated: {generated_at}",
        "---",
        "",
        "# 애매한 테이블 후보",
        "",
        "아래 후보는 자동 규칙만으로 확정하기 어렵다. 원문을 확인한 뒤 테이블 문서로 승격하거나 제외한다.",
        "",
    ]
    for name in sorted(ambiguous_tables):
        entry = table_entries[name.lower()]
        ambiguous_lines.append(f"## `{name}`")
        ambiguous_lines.append("")
        ambiguous_lines.append(f"- confidence: {confidence_for_table(entry)}")
        ambiguous_lines.append(f"- mentions: {entry['count']}")
        ambiguous_lines.append("")
        ambiguous_lines.append(table_evidence_markdown(entry, limit=6))
        ambiguous_lines.append("")
    if not ambiguous_tables:
        ambiguous_lines.append("- 현재 없음")
    write_text(wiki_root / "review" / "ambiguous-tables.md", "\n".join(ambiguous_lines) + "\n")

    for review_name, title, body in [
        ("unresolved-concepts.md", "미해결 개념 후보", "독립 문서로 만들지 판단이 필요한 개념을 여기에 모은다."),
        ("source-conflicts.md", "원문 충돌", "서로 다른 원문에서 충돌하는 설명을 여기에 모은다."),
    ]:
        write_text(
            wiki_root / "review" / review_name,
            "\n".join(
                [
                    "---",
                    "type: review",
                    f"last_generated: {generated_at}",
                    "---",
                    "",
                    f"# {title}",
                    "",
                    body,
                    "",
                    "- 현재 자동으로 기록된 항목 없음",
                    "",
                ]
            ),
        )


def main() -> int:
    args = parse_args()
    input_root = args.input_folder.expanduser().resolve()
    wiki_root = args.output.expanduser().resolve()
    skill_dir = Path(__file__).resolve().parents[1]
    generated_at = dt.date.today().isoformat()

    if not input_root.exists() or not input_root.is_dir():
        print(f"ERROR: input folder does not exist or is not a directory: {input_root}", file=sys.stderr)
        return 2
    if wiki_root.exists() and not args.force:
        print(f"ERROR: output folder already exists. Use --force to write into it: {wiki_root}", file=sys.stderr)
        return 2

    for rel_dir in ["raw", "tables", "concepts", "domains", "review", "review/extractions"]:
        (wiki_root / rel_dir).mkdir(parents=True, exist_ok=True)

    txt_files = sorted(path for path in input_root.rglob("*.txt") if path.is_file())
    if not txt_files:
        print(f"ERROR: no .txt files found in {input_root}", file=sys.stderr)
        return 2

    extraction_template = load_template(skill_dir, "extraction.md")
    files: list[dict[str, object]] = []
    table_entries: dict[str, dict[str, object]] = {}

    for source_path in txt_files:
        raw_rel = f"raw/{safe_raw_rel(source_path, input_root)}"
        source_ref = raw_rel if not args.no_raw_copy else source_path.as_posix()
        raw_dest = wiki_root / raw_rel
        if not args.no_raw_copy:
            raw_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, raw_dest)

        text = read_text(source_path)
        mentions = extract_table_mentions(text)
        hints = extract_section_hints(text)
        sql_snippets = extract_sql_snippets(text)

        for mention in mentions:
            key = str(mention["name"]).lower()
            entry = table_entries.setdefault(
                key,
                {"name": mention["name"], "count": 0, "patterns": set(), "evidence": []},
            )
            entry["count"] += 1
            entry["patterns"].add(mention["pattern"])
            entry["evidence"].append(
                {
                    "source_file": source_ref,
                    "line": mention["line"],
                    "pattern": mention["pattern"],
                    "context": mention["context"],
                }
            )

        extraction_md = build_file_extraction(
            source_path=source_path,
            raw_rel=source_ref,
            text=text,
            mentions=mentions,
            hints=hints,
            sql_snippets=sql_snippets,
            max_preview=args.max_preview,
            generated_at=generated_at,
            template=extraction_template,
        )
        extraction_name = slugify(Path(raw_rel).with_suffix("").as_posix().replace("/", "__"), "source") + ".md"
        write_text(wiki_root / "review" / "extractions" / extraction_name, extraction_md)

        files.append(
            {
                "source_path": source_path.as_posix(),
                "raw_rel": source_ref,
                "char_count": len(text),
                "line_count": len(text.splitlines()),
                "table_mentions": mentions,
                "section_hints": hints,
                "sql_snippets": sql_snippets,
            }
        )

    serializable_tables = {}
    high_tables: list[str] = []
    ambiguous_tables: list[str] = []
    for key, entry in sorted(table_entries.items()):
        entry["patterns"] = sorted(entry["patterns"])
        confidence = confidence_for_table(entry)
        serializable_tables[key] = {
            "name": entry["name"],
            "count": entry["count"],
            "patterns": entry["patterns"],
            "confidence": confidence,
            "evidence": entry["evidence"],
        }
        if confidence == "high":
            high_tables.append(entry["name"])
            create_table_page(wiki_root, skill_dir, entry["name"], entry, generated_at)
        else:
            ambiguous_tables.append(entry["name"])

    create_root_files(wiki_root, skill_dir, generated_at, high_tables, ambiguous_tables)
    create_review_files(wiki_root, generated_at, files, table_entries, high_tables, ambiguous_tables)

    summary = {
        "generated_at": generated_at,
        "input_folder": input_root.as_posix(),
        "output_folder": wiki_root.as_posix(),
        "source_file_count": len(files),
        "tables": serializable_tables,
        "review_files": REQUIRED_REVIEW_FILES,
    }
    write_text(
        wiki_root / "review" / "extraction-summary.json",
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    )

    print(f"Prepared wiki at {wiki_root}")
    print(f"Source files: {len(files)}")
    print(f"Confirmed table candidates: {len(high_tables)}")
    print(f"Ambiguous table candidates: {len(ambiguous_tables)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
