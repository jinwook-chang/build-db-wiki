---
name: build-db-wiki
description: Convert folders of plain text database knowledge, table notes, column descriptions, SQL examples, ingestion schedules, analysis rules, and metric/domain explanations into a Korean Obsidian Markdown wiki. Use when Codex needs to build a linked table/concept/domain wiki from DB-related .txt files, preserving raw sources, generating review inventories, table pages, concept pages, domain hierarchy, Mermaid maps, and validation checks.
---

# Build DB Wiki

Use this skill to turn a folder of `.txt` database knowledge into a Korean Obsidian wiki. Produce a reviewable first-pass knowledge base, not a loose pile of summaries.

## Workflow

1. Run `scripts/prepare_wiki.py <txt-folder> --output <wiki-folder>` to create the wiki structure, copy raw `.txt` files, extract table candidates, and create review files.
2. Read `review/source-inventory.md`, `review/extraction-plan.md`, `review/ambiguous-tables.md`, and the per-file extraction notes under `review/extractions/`.
3. Build the final Korean wiki:
   - Fill and refine `tables/*.md` for every confirmed table.
   - Create `concepts/*.md` only for reusable analytical/business concepts.
   - Create `domains/*.md` for high-level analysis areas and navigation maps.
   - Update `index.md`, `tables/index.md`, and `concepts/index.md`.
4. Put uncertain or conflicting facts in `## 확인 필요` sections and in `review/source-conflicts.md` or `review/unresolved-concepts.md`.
5. Run `scripts/validate_wiki.py <wiki-folder>` and fix structural errors before finishing.

For very large folders, highly ambiguous table extraction, or many conflicts, stop after step 2 and ask the user to confirm the extraction plan unless they explicitly asked to build everything immediately.

## Output Contract

Create this structure:

```text
wiki/
  index.md
  raw/
  tables/
    index.md
    {table_slug}.md
  concepts/
    index.md
    {concept_slug}.md
  domains/
    {domain_slug}.md
  review/
    source-inventory.md
    extraction-plan.md
    ambiguous-tables.md
    unresolved-concepts.md
    source-conflicts.md
    extraction-summary.json
    extractions/
      {source_slug}.md
```

Copy every source `.txt` file into `raw/` unchanged by default. Do not redact or rewrite raw sources unless the user explicitly asks.

## Page Rules

- Write final wiki content in Korean.
- Keep table names, column names, SQL identifiers, and code exactly as source terms.
- Use Obsidian links with stable slugs and Korean display text, for example `[[tables/order_events|주문 이벤트 테이블]]`.
- Use YAML frontmatter on every Markdown page.
- Set `type` to one of `table`, `concept`, `domain`, `index`, or `review`.
- Include `source_files` for pages backed by source text.
- Use `status: draft` for generated pages and `status: needs_review` when the page contains unresolved uncertainty or conflicts.
- Prefer concise analytical prose, tables, and bullets. Avoid marketing language.
- Do not invent facts. Structure, grouping, titles, and links may be inferred; table meanings, column definitions, join rules, refresh cycles, and metric definitions must be source-backed.

## Table Pages

Always keep column documentation inside the owning table page. Do not create standalone column pages.

Use `templates/table.md` and preserve these sections:

- `## 개요`
- `## 주요 사용 목적`
- `## 데이터 입수 및 갱신 주기`
- `## 주요 컬럼`
- `## 주요 키와 조인 관계`
- `## 사용 예제`
- `## 분석 시 주의사항`
- `## 관련 개념`
- `## 관련 테이블`
- `## 확인 필요`
- `## 출처`

Put all table-related material into the table page: column descriptions, SQL examples, ingestion or refresh cadence, partitioning, grain, keys, joins, data caveats, and analysis usage.

## Concept Pages

Create a concept page only when the concept can stand alone and is likely to be linked from multiple pages. Good concept pages include:

- Business concepts such as orders, reservations, users, campaigns, sessions, churn, or activation.
- Metrics and calculation rules such as conversion rate, retention, GMV, ARPU, valid order, or cancellation handling.
- Analysis rules such as deduplication, validity filters, time zone handling, or exclusion criteria.
- Data modeling concepts such as events, snapshots, partitions, fact tables, dimensions, or SCD.
- Domain classifications such as product category, user segment, acquisition channel, or status groups.

Do not create concept pages for simple column names, one-off field explanations, generic nouns, or ideas with too little source support. Put weak candidates in `review/unresolved-concepts.md`.

## Domain Pages And Mermaid

Use `domains/*.md` for analysis areas such as order analysis, user analysis, marketing analysis, revenue analysis, or product analysis. Include Mermaid diagrams when they make navigation clearer.

- Use `erDiagram` for source-backed table relationships.
- Use `flowchart TD` for concept/domain hierarchy and analysis flows.
- Add table relationship edges only when a source SQL example or explicit join/key description supports the edge.
- Do not infer joins from matching column names alone.
- Label relationship edges with join keys when available.

## Conflict Handling

When sources disagree:

- Prefer the latest explicitly dated source only when the dates are clear.
- Never silently overwrite conflicting information.
- Put the chosen or unresolved interpretation in the page's `## 확인 필요` section.
- Add the conflict to `review/source-conflicts.md` with source file names.
- If recency cannot be determined, present the alternatives without choosing.

## Scripts

Run:

```bash
python scripts/prepare_wiki.py /path/to/txt-folder --output /path/to/wiki
python scripts/validate_wiki.py /path/to/wiki
```

`prepare_wiki.py` options:

- `--output PATH`: required output wiki folder.
- `--force`: allow writing into an existing output folder. Existing files may be updated, but user-authored content should be treated carefully.
- `--no-raw-copy`: do not copy raw source files. Default is to copy them unchanged.
- `--max-preview N`: max characters of source preview in review files.

Use the scripts for deterministic setup and structural validation. Use Codex judgment for semantic extraction, Korean writing, link design, and conflict resolution.
