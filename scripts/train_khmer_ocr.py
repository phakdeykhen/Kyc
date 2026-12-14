"""Fine-tune Tesseract's Khmer LSTM (tessdata_best khm) for Cambodian ID card text.

Stages (run in order; each is safe to re-run):
  prepare  clean the labelled line images, split off a held-out test set, add camera-style
           degraded copies, and render synthetic ID-card lines (places from the official
           gazetteer, card labels, dates) in the OFL Khmer fonts.
  lstmf    convert every line image + transcription to Tesseract's .lstmf training format.
  train    continue training from khm.lstm (long-running; resumable from its checkpoint).
  finish   write var/ocr-train/output/khm_id.traineddata from the best checkpoint.

Example:
  PYTHONPATH=src .venv/bin/python scripts/train_khmer_ocr.py prepare --lines cropped_images
  PYTHONPATH=src .venv/bin/python scripts/train_khmer_ocr.py lstmf
  PYTHONPATH=src .venv/bin/python scripts/train_khmer_ocr.py train --iterations 30000
  PYTHONPATH=src .venv/bin/python scripts/train_khmer_ocr.py finish

Everything is written under var/ocr-train (gitignored). The held-out test lines are never trained on.
Measure the result with scripts/benchmark_khmer_ocr.py on real ID cards before using the model.
"""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from kyc.documents import kh_gazetteer

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "var" / "ocr-train"
BASE_MODEL = ROOT / "var" / "models" / "tessdata-best" / "khm.traineddata"
FONT_DIR = ROOT / "var" / "fonts-khmer"
# Text faces close to the card's print. Decorative display faces (Bokor, Koulen, Metal, …) are left out.
TEXT_FONTS = ("Battambang-Regular", "Battambang-Bold", "Siemreap", "Hanuman[wght]", "Content-Regular", "Content-Bold",
              "Suwannaphum-Regular", "Suwannaphum-Bold", "NotoSansKhmer[wdth,wght]", "NotoSerifKhmer[wdth,wght]",
              "KantumruyPro[wght]", "Nokora[wght]", "Khmer", "Dangrek-Regular",
              # Khmer OS / Windows faces copied in as win-*.ttf (local only, never committed or shipped).
              "win-KhmerOS", "win-KhmerOSbattambang", "win-KhmerOSbattambang", "win-KhmerOSsiemreap",
              "win-KhmerOSsiemreap", "win-KhmerOSsys", "win-KhmerOScontent", "win-KhmerUI", "win-KhmerUIb",
              "win-daunpenh", "win-LeelawUI", "win-LeelaUIb")
# The card prints the name in Khmer OS Muol Light; it is weighted heavily (repeats raise its share).
NAME_FONTS = ("win-KhmerOSmuollight",) * 6 + ("win-KhmerOSmuol", "win-moolbor", "Moul-Regular", "Battambang-Bold",
                                              "Content-Bold", "Suwannaphum-Bold", "win-KhmerUIb")
KHMER_DIGITS = "០១២៣៤៥៦៧៨៩"
TEST_SIZE = 1000
# The config ships with the system tessdata, not with the model folder used as TESSDATA_PREFIX.
LSTM_TRAIN_CONFIG = shutil.which("tesseract") and str(Path(shutil.which("tesseract")).resolve().parents[1] / "share" / "tessdata" / "configs" / "lstm.train")
SEED = 20261214


def run(command, **kwargs):
    return subprocess.run(command, check=True, capture_output=True, **kwargs)


def model_charset() -> set[str]:
    unpacked = WORK / "base"
    unpacked.mkdir(parents=True, exist_ok=True)
    if not (unpacked / "khm.lstm").exists():
        run(["combine_tessdata", "-u", str(BASE_MODEL), str(unpacked / "khm.")])
    lines = (unpacked / "khm.lstm-unicharset").read_text(encoding="utf-8").splitlines()[1:]
    # Entries can be whole Khmer clusters; a label is encodable when every character it uses occurs in one.
    return {char for line in lines if line for char in line.split(" ")[0]} | {" "}


def clean_label(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def encodable(text: str, charset: set[str]) -> bool:
    # A label the model cannot encode makes lstmtraining reject the line; drop it instead.
    return bool(text) and all(char in charset for char in text) \
        and not re.search(r"្(?![ក-អ])", text)


def font(name: str, size: int):
    path = FONT_DIR / f"{name}.ttf"
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)


def degrade(image: Image.Image, rng: random.Random) -> Image.Image:
    """Phone-camera look: softer focus, lower contrast, sensor noise, JPEG, slight tilt."""
    image = image.convert("L")
    if rng.random() < 0.5:
        scale = rng.uniform(0.45, 0.8)
        small = image.resize((max(8, int(image.width * scale)), max(8, int(image.height * scale))), Image.Resampling.BILINEAR)
        image = small.resize(image.size, Image.Resampling.BILINEAR)
    image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.0, 1.1)))
    pixels = np.asarray(image, dtype=np.float32)
    low, high = rng.uniform(0, 70), rng.uniform(185, 255)
    pixels = low + pixels / 255.0 * (high - low)
    pixels += np.random.default_rng(rng.randrange(1 << 30)).normal(0, rng.uniform(0, 9), pixels.shape)
    image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    if rng.random() < 0.6:
        image = image.rotate(rng.uniform(-1.2, 1.2), resample=Image.Resampling.BICUBIC, expand=False, fillcolor=int(high))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=rng.randint(30, 85))
    return Image.open(io.BytesIO(buffer.getvalue())).convert("L")


def card_background(width: int, height: int, rng: random.Random) -> Image.Image:
    """Pale tinted card stock with fine guilloche-like waves, as behind the ID card text."""
    tint = tuple(rng.randint(215, 250) for _ in range(3))
    image = Image.new("RGB", (width, height), tint)
    draw = ImageDraw.Draw(image)
    for _ in range(rng.randint(2, 8)):
        shade = tuple(max(0, value - rng.randint(15, 45)) for value in tint)
        phase, period, amplitude = rng.uniform(0, 6.3), rng.uniform(25, 90), rng.uniform(2, height / 2)
        base = rng.uniform(0, height)
        points = [(x, base + amplitude * np.sin(phase + x / period * 6.283)) for x in range(0, width + 4, 4)]
        draw.line(points, fill=shade, width=1)
    return image


def khmer_number(value: int, width: int = 0) -> str:
    return str(value).zfill(width).translate(str.maketrans("0123456789", KHMER_DIGITS))


def synthetic_texts(count: int, rng: random.Random, name_weight: int = 2) -> list[tuple[str, str]]:
    """(text, kind) lines like the card's: places, addresses, birth/sex/height row, validity, names."""
    data = kh_gazetteer.load()
    province = {unit.code: unit for unit in data.units["province"]}
    district = {unit.code: unit for unit in data.units["district"]}
    commune = {unit.code: unit for unit in data.units["commune"]}
    # A few villages in the 2025 list name a commune code the commune list lacks; skip those.
    villages = [unit for unit in data.units["village"] if unit.parent in commune and commune[unit.parent].parent in district]
    texts = []
    for _ in range(count):
        kind = rng.choices(("place", "address", "address_house", "birth", "validity", "name"), (3, 3, 2, 1, 1, name_weight))[0]
        village = rng.choice(villages)
        c = commune[village.parent]
        d = district[c.parent]
        p = province[d.parent]
        urban = p.code == "12" or rng.random() < 0.15
        commune_word, district_word = ("សង្កាត់", "ខណ្ឌ" if p.code == "12" else "ក្រុង") if urban else ("ឃុំ", "ស្រុក")
        place = f"{commune_word}{c.name} {district_word}{d.name} {p.name}"
        if kind == "place":
            text = ("ទីកន្លែងកំណើត: " if rng.random() < 0.5 else "") + place
        elif kind == "address":
            text = ("អាសយដ្ឋាន: " if rng.random() < 0.4 else "") + f"ភូមិ{village.name} {place}"
        elif kind == "address_house":
            text = f"ផ្ទះលេខ{khmer_number(rng.randint(1, 999))} ផ្លូវ{khmer_number(rng.randint(1, 650))} ភូមិ{village.name} {place}"
        elif kind == "birth":
            day, month, year = rng.randint(1, 28), rng.randint(1, 12), rng.randint(1945, 2010)
            text = (f"ថ្ងៃខែឆ្នាំកំណើត: {khmer_number(day, 2)}.{khmer_number(month, 2)}.{khmer_number(year)} "
                    f"ភេទ: {rng.choice(('ប្រុស', 'ស្រី'))} កំពស់: {khmer_number(rng.randint(140, 190))} ស.ម")
        elif kind == "validity":
            day, month, year = rng.randint(1, 28), rng.randint(1, 12), rng.randint(2015, 2026)
            text = (f"សុពលភាព: {khmer_number(day, 2)}.{khmer_number(month, 2)}.{khmer_number(year)} "
                    f"ដល់ថ្ងៃ {khmer_number(day - 1 or 1, 2)}.{khmer_number(month, 2)}.{khmer_number(year + 10)}")
        else:
            # Name-shaped text (two short real Khmer words) for the card's bold name face; not real people.
            short = [unit.name for unit in rng.sample(villages, 12) if " " not in unit.name and len(unit.name) <= 7]
            text = ("គោត្តនាមនិងនាម: " if rng.random() < 0.5 else "") + " ".join(short[:2] or ["សុខ", "សុភា"])
        texts.append((clean_label(text), kind))
    return texts


def render(text: str, kind: str, rng: random.Random) -> Image.Image:
    available = [name for name in (NAME_FONTS if kind == "name" else TEXT_FONTS) if (FONT_DIR / f"{name}.ttf").exists()]
    face = font(rng.choice(available), rng.randint(26, 40))
    left, top, right, bottom = face.getbbox(text)
    pad_x, pad_y = rng.randint(4, 16), rng.randint(6, 14)
    width, height = right - left + 2 * pad_x, bottom - top + 2 * pad_y
    image = card_background(width, height, rng) if rng.random() < 0.8 else Image.new("RGB", (width, height), "white")
    ink = tuple(rng.randint(0, 60) for _ in range(3))
    ImageDraw.Draw(image).text((pad_x - left, pad_y - top), text, font=face, fill=ink)
    return degrade(image, rng) if rng.random() < 0.85 else image.convert("L")


def prepare(args):
    rng = random.Random(SEED)
    charset = model_charset()
    lines_dir, test_dir = WORK / "lines", WORK / "test"
    for directory in (lines_dir, test_dir):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
    source = Path(args.lines)
    with (source / "labels.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = [(row[0], clean_label(row[1])) for row in csv.reader(handle)][1:]
    seen, kept, dropped = set(), [], 0
    for identifier, label in rows:
        if label in seen or not encodable(label, charset) or not (source / f"{identifier}.jpg").exists():
            dropped += 1
            continue
        seen.add(label)
        kept.append((identifier, label))
    rng.shuffle(kept)
    test, train = kept[:TEST_SIZE], kept[TEST_SIZE:]
    print(f"real lines: {len(rows)} → kept {len(kept)} (dropped {dropped}); train {len(train)}, test {len(test)}")

    def save(directory: Path, name: str, image: Image.Image, label: str):
        image.convert("L").save(directory / f"{name}.png")
        (directory / f"{name}.gt.txt").write_text(label + "\n", encoding="utf-8")

    for identifier, label in test:
        save(test_dir, f"real_{identifier}", Image.open(source / f"{identifier}.jpg"), label)
    for identifier, label in train:
        image = Image.open(source / f"{identifier}.jpg")
        save(lines_dir, f"real_{identifier}", image, label)
        if rng.random() < args.degraded_share:
            save(lines_dir, f"deg_{identifier}", degrade(image, rng), label)
    for extra in args.extra_lines:
        # More labelled lines (train only); their own held-out lines live in a separate test folder.
        extra_dir = Path(extra)
        with (extra_dir / "labels.csv").open(encoding="utf-8-sig", newline="") as handle:
            extra_rows = [(row[0], clean_label(row[1])) for row in csv.reader(handle)][1:]
        added = 0
        for identifier, label in extra_rows:
            if label in seen or not encodable(label, charset) or not (extra_dir / f"{identifier}.jpg").exists():
                continue
            seen.add(label)
            image = Image.open(extra_dir / f"{identifier}.jpg")
            save(lines_dir, f"xtra_{extra_dir.name}_{identifier}", image, label)
            if rng.random() < args.degraded_share:
                save(lines_dir, f"xdeg_{extra_dir.name}_{identifier}", degrade(image, rng), label)
            added += 1
        print(f"extra lines from {extra_dir}: {len(extra_rows)} → added {added}")
    synthetic = [item for item in synthetic_texts(args.synthetic, rng, args.name_weight) if encodable(item[0], charset)]
    for index, (text, kind) in enumerate(synthetic):
        save(lines_dir, f"syn_{kind}_{index}", render(text, kind, rng), text)
    # A small synthetic test set measures card-like text separately from book text.
    for index, (text, kind) in enumerate(synthetic_texts(300, random.Random(SEED + 1))):
        if encodable(text, charset):
            save(test_dir, f"syn_{kind}_{index}", render(text, kind, random.Random(SEED + 2 + index)), text)
    print(f"training images: {len(list(lines_dir.glob('*.png')))}; test images: {len(list(test_dir.glob('*.png')))}")


def to_lstmf(png: Path):
    base = png.with_suffix("")
    if base.with_suffix(".lstmf").exists():
        return True
    label = png.with_name(png.stem + ".gt.txt").read_text(encoding="utf-8").strip()
    width, height = Image.open(png).size
    # One whole-line box, as tesstrain's generate_line_box.py writes.
    base.with_suffix(".box").write_text(f"WordStr 0 0 {width} {height} 0 #{label}\n\t {width} {height} {width + 1} {height + 1} 0\n",
                                        encoding="utf-8")
    environment = {**os.environ, "OMP_THREAD_LIMIT": "1", "TESSDATA_PREFIX": str(BASE_MODEL.parent)}
    try:
        run(["tesseract", str(png), str(base), "--psm", "13", "-l", "khm", LSTM_TRAIN_CONFIG], env=environment)
    except subprocess.CalledProcessError:
        return False
    return base.with_suffix(".lstmf").exists()


def lstmf(args):
    for directory, listing in ((WORK / "lines", WORK / "train.list"), (WORK / "test", WORK / "test.list")):
        pngs = sorted(directory.glob("*.png"))
        with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
            ok = list(pool.map(to_lstmf, pngs))
        files = [str(png.with_suffix(".lstmf")) for png, good in zip(pngs, ok) if good]
        random.Random(SEED).shuffle(files)
        listing.write_text("\n".join(files) + "\n")
        print(f"{directory.name}: {len(files)}/{len(pngs)} lines converted")
    # In-training evaluation uses a slice of the real test lines (the full set is scored at the end).
    real = [line for line in (WORK / "test.list").read_text().splitlines() if "/real_" in line]
    (WORK / "eval.list").write_text("\n".join(real[:300]) + "\n")


def train(args):
    model_charset()
    output = WORK / "checkpoints"
    output.mkdir(exist_ok=True)
    checkpoint = output / "khm_id_checkpoint"
    command = ["lstmtraining", "--traineddata", str(BASE_MODEL), "--model_output", str(output / "khm_id"),
               "--train_listfile", str(WORK / "train.list"), "--eval_listfile", str(WORK / "eval.list"),
               "--max_iterations", str(args.iterations), "--target_error_rate", "0.005",
               "--learning_rate", str(args.learning_rate)]
    command += ["--continue_from", str(checkpoint if checkpoint.exists() else WORK / "base" / "khm.lstm")]
    print(" ".join(command), flush=True)
    os.execvp(command[0], command)


def finish(args):
    output = WORK / "output"
    output.mkdir(exist_ok=True)
    run(["lstmtraining", "--stop_training", "--continue_from", str(WORK / "checkpoints" / "khm_id_checkpoint"),
         "--traineddata", str(BASE_MODEL), "--model_output", str(output / "khm.traineddata")])
    print(f"wrote {output / 'khm.traineddata'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stages = parser.add_subparsers(dest="stage", required=True)
    stage = stages.add_parser("prepare")
    stage.add_argument("--lines", required=True, help="folder with <id>.jpg line images and labels.csv (,label)")
    stage.add_argument("--extra-lines", action="append", default=[],
                       help="more folders like --lines, used for training only (repeatable)")
    stage.add_argument("--synthetic", type=int, default=12000)
    stage.add_argument("--name-weight", type=int, default=2, help="share of name-style synthetic lines (vs 3 for places)")
    stage.add_argument("--degraded-share", type=float, default=0.35)
    stages.add_parser("lstmf")
    stage = stages.add_parser("train")
    stage.add_argument("--iterations", type=int, default=30000)
    stage.add_argument("--learning-rate", type=float, default=0.0001)
    stages.add_parser("finish")
    args = parser.parse_args()
    {"prepare": prepare, "lstmf": lstmf, "train": train, "finish": finish}[args.stage](args)


if __name__ == "__main__":
    main()
