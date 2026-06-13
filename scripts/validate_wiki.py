#!/usr/bin/env python3
"""Validate the structure of a build-db-wiki Obsidian wiki."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


ALLOWED_TYPES = {"table", "concept", "domain", "index", "review"}
REQUIRED_TABLE_SECTIONS = [
    "## 개요",
    "## 주요 사용 목적",
    "## 데이터 입수 및 갱신 주기",
    "## 주요 컬럼",
    "## 주요 키와 조인 관계",
    "## 사용 예제",
    "## 분석 시 주의사항",
    "## 관련 개념",
    "## 관련 테이블",
    "## 확인 필요",
    "## 출처",
]
REQUIRED_REVIEW_FILES = [
    "review/source-inventory.md",
    "review/extraction-plan.md",
    "review/ambiguous-tables.md",
    "review/unresolved-concepts.md",
    "review/source-conflicts.md",
]
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]*)?\]\]")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a generated DB wiki.")
    parser.add_argument("wiki_folder", type=Path, help="Wiki folder to validate.")
    return parser.parse_args()


def strip_quotes(value: str) -> str:
    value = value.strip()
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    return value


def parse_frontmatter(text: str) -> tuple[dict[str, object], str | None]:
    if not text.startswith("---\n"):
        return {}, "missing opening frontmatter fence"
    end = text.find("\n---", 4)
    if end == -1:
        return {}, "missing closing frontmatter fence"
    block = text[4:end].strip("\n")
    data: dict[str, object] = {}
    current_key: str | None = None
    for line in block.splitlines():
        if not line.strip():
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_-]*:", line):
            key, raw_value = line.split(":", 1)
            key = key.strip()
            raw_value = raw_value.strip()
            current_key = key
            if raw_value == "[]":
                data[key] = []
            elif raw_value:
                data[key] = strip_quotes(raw_value)
            else:
                data[key] = []
        elif line.strip().startswith("- ") and current_key:
            data.setdefault(current_key, [])
            if isinstance(data[current_key], list):
                data[current_key].append(strip_quotes(line.strip()[2:]))
    return data, None


def md_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.md") if path.is_file())


def link_target_exists(root: Path, target: str, all_md: list[Path]) -> bool:
    target = target.strip()
    if not target or target.startswith("#") or "://" in target:
        return True
    if target.endswith(".md"):
        target = target[:-3]

    direct = root / f"{target}.md"
    if direct.exists():
        return True

    target_norm = target.replace("\\", "/")
    for path in all_md:
        rel_no_ext = path.relative_to(root).with_suffix("").as_posix()
        if rel_no_ext == target_norm:
            return True
        if path.stem == target_norm:
            return True
    return False


def mermaid_blocks_balanced(text: str) -> bool:
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        if lines[idx].strip().lower().startswith("```mermaid"):
            idx += 1
            while idx < len(lines) and not lines[idx].strip().startswith("```"):
                idx += 1
            if idx >= len(lines):
                return False
        idx += 1
    return True


def validate_source_files(root: Path, path: Path, frontmatter: dict[str, object]) -> list[str]:
    errors: list[str] = []
    sources = frontmatter.get("source_files", [])
    if isinstance(sources, str):
        sources = [sources]
    if not isinstance(sources, list):
        return [f"{path}: source_files must be a list"]
    for source in sources:
        if not source:
            continue
        source_path = Path(str(source))
        if source_path.is_absolute():
            candidate = source_path
        else:
            candidate = root / source_path
        if not candidate.exists():
            errors.append(f"{path}: source file does not exist: {source}")
    return errors


def main() -> int:
    args = parse_args()
    root = args.wiki_folder.expanduser().resolve()
    if not root.exists() or not root.is_dir():
        print(f"ERROR: wiki folder does not exist or is not a directory: {root}", file=sys.stderr)
        return 2

    errors: list[str] = []
    warnings: list[str] = []
    files = md_files(root)
    if not files:
        errors.append("no Markdown files found")

    for review_file in REQUIRED_REVIEW_FILES:
        if not (root / review_file).exists():
            errors.append(f"missing required review file: {review_file}")

    for path in files:
        rel = path.relative_to(root)
        text = path.read_text(encoding="utf-8")
        frontmatter, fm_error = parse_frontmatter(text)
        if fm_error:
            errors.append(f"{rel}: {fm_error}")
            continue

        page_type = frontmatter.get("type")
        if page_type not in ALLOWED_TYPES:
            errors.append(f"{rel}: invalid or missing type: {page_type}")

        if page_type == "table":
            for section in REQUIRED_TABLE_SECTIONS:
                if section not in text:
                    errors.append(f"{rel}: missing required table section: {section}")

        errors.extend(validate_source_files(root, rel, frontmatter))

        for match in WIKILINK_RE.finditer(text):
            target = match.group(1)
            if not link_target_exists(root, target, files):
                errors.append(f"{rel}: broken wiki link target: [[{target}]]")

        if "```mermaid" in text.lower() and not mermaid_blocks_balanced(text):
            errors.append(f"{rel}: unclosed Mermaid code block")

        if page_type in {"table", "concept", "domain"} and "## 출처" not in text:
            warnings.append(f"{rel}: page has no ## 출처 section")

    if warnings:
        print("WARNINGS:")
        for warning in warnings:
            print(f"- {warning}")
        print()

    if errors:
        print("ERRORS:")
        for error in errors:
            print(f"- {error}")
        return 1

    print(f"OK: validated {len(files)} Markdown files under {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
