---
name: si-drawing-rename
description: Match scanned SI drawing PDFs named like SI-029_001.pdf to the original drawing filenames stored in a sibling or nested PDF folder, then preview or apply batch renames with a CSV mapping. Use when scanned PDFs are out of order and the correct names must be recovered from title-block OCR quickly and accurately.
---

# SI Drawing Rename

Use this skill when a folder contains scanned SI drawing PDFs with placeholder names such as `SI-029_001.pdf`, while the original formal filenames live in a `PDF` subfolder.

## Workflow

1. Confirm the root folder that contains one or more `SI-0xx` folders.
2. Run the bundled script in preview mode first:
   - `python <skill_dir>/scripts/rename_scanned_si_drawings.py --root "<root_folder>"`
3. Review the generated CSV mapping.
4. If the mapping looks correct, apply the rename:
   - `python <skill_dir>/scripts/rename_scanned_si_drawings.py --root "<root_folder>" --apply`

## Matching Strategy

- Treat outer files named like `SI-029_001.pdf` as scanned targets.
- Find the original filenames inside the nearest `PDF` folder below each `SI-*` folder.
- OCR only the first page title-block area first to keep the run fast.
- Normalize OCR text and filename tokens, then match against the original drawing code.
- Fall back to a wider crop only when the first OCR pass is weak.

## Rules

- Default to preview mode unless the user explicitly wants the rename applied.
- Always write a CSV mapping file in the root folder.
- Stop on ambiguous matches instead of guessing.
- Do not rename files already carrying the final formal name.
- Keep the original `PDF` source folder untouched; rename only the outer scanned files.

## Outputs

- `rename_mapping.csv` in the root folder
- Console summary of matched, skipped, and ambiguous files

