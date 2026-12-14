"""Compare Khmer OCR models on the held-out test lines that training never saw.

Each model is a folder holding khm.traineddata (as used with OCR_TESSDATA_DIR). Lines are read
the way production reads a single text line (Tesseract CLI, --psm 7, khm only), then scored:

  CER   character error rate: edits needed / characters in the correct text (lower is better)
  exact share of lines read with no error at all

Real (book) lines and synthetic ID-card lines are reported separately.

Example:
  PYTHONPATH=src .venv/bin/python scripts/eval_khmer_ocr.py \\
      --model current=var/models/tessdata-best --model trained=var/ocr-train/output/tessdata
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
TEST_DIR = ROOT / "var" / "ocr-train" / "test"


def comparable(text: str) -> str:
    # Spacing varies inside Khmer, and subscript DA/TA print identically; neither is a reading error.
    return "".join(unicodedata.normalize("NFC", text).split()).replace("្ដ", "្ត")


def edit_distance(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def read_line(model_dir: str, image: Path) -> str:
    environment = {**os.environ, "OMP_THREAD_LIMIT": "1", "TESSDATA_PREFIX": model_dir}
    done = subprocess.run(["tesseract", str(image), "stdout", "-l", "khm", "--psm", "7"],
                          capture_output=True, env=environment, timeout=60)
    return done.stdout.decode("utf-8", errors="replace")


def evaluate(model_dir: str, images: list[Path], predictions: dict | None = None) -> dict:
    def score(image: Path):
        truth = comparable(image.with_name(image.stem + ".gt.txt").read_text(encoding="utf-8"))
        text = predictions.get(image.stem, "") if predictions is not None else read_line(model_dir, image)
        errors = edit_distance(comparable(text), truth)
        return image.stem.split("_")[0], errors, len(truth)

    with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        results = list(pool.map(score, images))
    report = {}
    for group in sorted({row[0] for row in results}):
        rows = [row for row in results if row[0] == group]
        if rows:
            report[group] = {"lines": len(rows), "cer": round(100 * sum(r[1] for r in rows) / sum(r[2] for r in rows), 2),
                             "exact": round(100 * sum(r[1] == 0 for r in rows) / len(rows), 1)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", action="append", default=[], help="name=folder containing khm.traineddata")
    parser.add_argument("--predictions", action="append", default=[],
                        help="name=file.json of {image stem: text} from another engine (e.g. scripts/netra_predict.py)")
    parser.add_argument("--test-dir", type=Path, default=TEST_DIR, help="folder of NAME.png + NAME.gt.txt lines")
    parser.add_argument("--limit", type=int, default=0, help="score only the first N test lines (quick check)")
    parser.add_argument("--output", type=Path, default=ROOT / "var" / "ocr-train" / "eval.json")
    args = parser.parse_args()
    images = sorted(args.test_dir.glob("*.png"))
    if args.limit:
        images = images[:args.limit]
    results = {}
    for item in args.model:
        name, folder = item.split("=", 1)
        results[name] = evaluate(folder, images)
    for item in args.predictions:
        name, path = item.split("=", 1)
        results[name] = evaluate("", images, json.loads(Path(path).read_text(encoding="utf-8")))
    print(f"{'model':12} {'set':5} {'lines':>6} {'CER %':>7} {'exact %':>8}")
    for name, groups in results.items():
        for group, row in groups.items():
            label = {"real": "book", "syn": "card"}.get(group, group)
            print(f"{name:12} {label:5} {row['lines']:6} {row['cer']:7.2f} {row['exact']:8.1f}")
    args.output.write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
