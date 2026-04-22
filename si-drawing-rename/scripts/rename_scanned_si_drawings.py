import argparse
import csv
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


SCAN_RE = re.compile(r"^SI-\d{3}_\d{3}\.pdf$", re.IGNORECASE)
STRIP_SUFFIX_RE = re.compile(r"\s*-\s*(LAYOUT1|LAYOUT|AO)$", re.IGNORECASE)
SPLIT_RE = re.compile(r"_{3,}")


@dataclass(frozen=True)
class OriginalDrawing:
    path: Path
    filename: str
    phase: str
    segment: str
    sheet: str
    revision: str
    variants: tuple[str, ...]


@dataclass(frozen=True)
class MatchResult:
    folder: str
    old_name: str
    new_name: str
    score: int
    second_score: int


def normalize(text: str) -> str:
    return re.sub(r"[^A-Z0-9&]+", "", text.upper())


def ensure_packages() -> None:
    modules = ("pypdfium2", "rapidocr_onnxruntime", "numpy")
    missing = [name for name in modules if importlib.util.find_spec(name) is None]
    if not missing:
        return

    target = Path(tempfile.gettempdir()) / "codex_si_rename_deps"
    target.mkdir(parents=True, exist_ok=True)
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))

    missing = [name for name in modules if importlib.util.find_spec(name) is None]
    if not missing:
        return

    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--quiet",
        "--target",
        str(target),
        "pypdfium2",
        "rapidocr-onnxruntime",
    ]
    subprocess.check_call(cmd)
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))


def find_si_folders(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and re.match(r"^SI-\d{3}$", p.name, re.IGNORECASE))


def find_original_pdf_dir(folder: Path) -> Path | None:
    direct = folder / "PDF"
    if direct.is_dir():
        return direct

    matches = sorted(
        p for p in folder.rglob("PDF") if p.is_dir()
    )
    return matches[0] if matches else None


def iter_scan_files(folder: Path) -> Iterable[Path]:
    for path in sorted(folder.iterdir()):
        if path.is_file() and SCAN_RE.match(path.name):
            yield path


def parse_original_filename(path: Path) -> OriginalDrawing | None:
    stem = STRIP_SUFFIX_RE.sub("", path.stem).strip()
    parts = [part.strip("_ ") for part in SPLIT_RE.split(stem) if part.strip("_ ")]
    if len(parts) < 3:
        return None

    group1, group2, group3 = parts[:3]
    phase = "-"
    if group1.upper().startswith("KS19"):
        rest = group1[4:].strip("_- ")
        phase = rest if rest else "-"

    segment = group2.split("_")[0].strip("- ").upper()
    match = re.match(r"([A-Z]{2}-\d{3})([A-Z]?)$", group3.upper())
    if match:
        sheet = match.group(1)
        revision = match.group(2)
    else:
        sheet = group3.upper()
        revision = ""

    variants = (
        normalize(f"KS19{phase}{segment}S{sheet}{revision}"),
        normalize(f"{phase}{segment}{sheet}{revision}"),
        normalize(f"{segment}S{sheet}{revision}"),
        normalize(f"{segment}{sheet}{revision}"),
        normalize(f"{sheet}{revision}"),
        normalize(f"{segment}{sheet}"),
        normalize(sheet),
        normalize(segment),
    )
    return OriginalDrawing(
        path=path,
        filename=path.name,
        phase=phase,
        segment=segment,
        sheet=sheet,
        revision=revision,
        variants=variants,
    )


def load_originals(pdf_dir: Path) -> list[OriginalDrawing]:
    originals: list[OriginalDrawing] = []
    for path in sorted(pdf_dir.glob("*.pdf")):
        lower = path.name.lower()
        if lower.startswith("si-") or "combine" in lower or lower == "plot.log":
            continue
        parsed = parse_original_filename(path)
        if parsed is not None:
            originals.append(parsed)
    return originals


def ocr_scan(scan_path: Path) -> str:
    ensure_packages()
    import numpy as np
    import pypdfium2 as pdfium
    from rapidocr_onnxruntime import RapidOCR

    ocr = RapidOCR()
    pdf = pdfium.PdfDocument(str(scan_path))
    page = pdf[0]
    image = page.render(scale=2.4).to_pil()
    page.close()
    pdf.close()

    width, height = image.size
    crops = (
        (0.50, 0.62, 1.00, 1.00),
        (0.55, 0.68, 1.00, 1.00),
        (0.45, 0.58, 1.00, 1.00),
    )
    texts: list[str] = []
    for left, top, right, bottom in crops:
        cropped = image.crop(
            (
                int(width * left),
                int(height * top),
                int(width * right),
                int(height * bottom),
            )
        )
        result, _ = ocr(np.array(cropped))
        text = "\n".join(item[1] for item in (result or []))
        texts.append(text.upper())

    return "\n".join(texts)


def score_match(scan_text: str, original: OriginalDrawing) -> int:
    norm = normalize(scan_text)
    score = 0
    for index, variant in enumerate(original.variants):
        if not variant:
            continue
        if variant in norm:
            score = max(score, 100 - index * 10 + min(len(variant), 20))

    segment = normalize(original.segment)
    sheet = normalize(original.sheet)
    if segment and sheet and segment in norm and sheet in norm:
        score = max(score, 65 + min(len(segment + sheet), 20))
    return score


def build_mapping(root: Path) -> tuple[list[MatchResult], list[str]]:
    results: list[MatchResult] = []
    issues: list[str] = []

    for si_folder in find_si_folders(root):
        pdf_dir = find_original_pdf_dir(si_folder)
        if pdf_dir is None:
            issues.append(f"{si_folder.name}: missing PDF source folder")
            continue

        originals = load_originals(pdf_dir)
        if not originals:
            issues.append(f"{si_folder.name}: no original drawing PDFs found in {pdf_dir}")
            continue

        used_targets: set[str] = set()
        for scan_path in iter_scan_files(si_folder):
            scan_text = ocr_scan(scan_path)
            scored = sorted(
                ((score_match(scan_text, original), original) for original in originals),
                key=lambda item: item[0],
                reverse=True,
            )
            best_score, best_original = scored[0]
            second_score = scored[1][0] if len(scored) > 1 else 0

            if best_score < 60:
                issues.append(f"{si_folder.name}/{scan_path.name}: low-confidence match")
                continue
            if best_score == second_score:
                issues.append(
                    f"{si_folder.name}/{scan_path.name}: ambiguous match between scores {best_score} and {second_score}"
                )
                continue
            if best_original.filename in used_targets:
                issues.append(f"{si_folder.name}/{scan_path.name}: duplicate target {best_original.filename}")
                continue

            used_targets.add(best_original.filename)
            results.append(
                MatchResult(
                    folder=si_folder.name,
                    old_name=scan_path.name,
                    new_name=best_original.filename,
                    score=best_score,
                    second_score=second_score,
                )
            )

    return results, issues


def write_mapping_csv(root: Path, results: list[MatchResult]) -> Path:
    csv_path = root / "rename_mapping.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Folder", "Old Scan Name", "New Name", "Score", "Runner-up Score"])
        for item in results:
            writer.writerow([item.folder, item.old_name, item.new_name, item.score, item.second_score])
    return csv_path


def apply_renames(root: Path, results: list[MatchResult]) -> None:
    for item in results:
        folder = root / item.folder
        source = folder / item.old_name
        target = folder / item.new_name
        if not source.exists():
            continue
        if target.exists():
            raise FileExistsError(f"Target already exists: {target}")
        os.rename(source, target)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Match scanned SI drawing PDFs to original drawing filenames and optionally rename them."
    )
    parser.add_argument("--root", required=True, help="Root folder containing one or more SI-0xx subfolders")
    parser.add_argument("--apply", action="store_true", help="Apply the rename after a clean mapping is built")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Root folder does not exist: {root}")

    results, issues = build_mapping(root)
    csv_path = write_mapping_csv(root, results)

    print(f"[INFO] matched={len(results)}")
    print(f"[INFO] mapping={csv_path}")
    if issues:
        print(f"[WARN] issues={len(issues)}")
        for issue in issues:
            print(f"[WARN] {issue}")
        print("[SAFE] Preview only. Fix issues before applying rename.")
        return 1

    if args.apply:
        apply_renames(root, results)
        print("[OK] Renames applied.")
    else:
        print("[SAFE] Preview only. Re-run with --apply to rename files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
