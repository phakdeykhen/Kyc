#!/usr/bin/env python3
"""Explicit provisioning only; the running application never fetches models.

Download the anaksor-ocr Khmer text-line recognizer (SVTRv2 v4, ONNX) with its character list,
licence and notice, pinned to a Hugging Face commit and a GitHub commit, and checked by size and
SHA-256. Point OCR_KHMER_LINE_MODEL_DIR at the destination.

  python3 scripts/download_khmer_line_model.py --destination var/models/khmer-line
"""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_face_models import fetch_verified  # noqa: E402  (same verified, atomic download)

HF_REVISION = "7b88e650814bb93a7a1b78524f980631d5806df8"   # rec v4 + mobile DBNet++ release
GITHUB_COMMIT = "26bf8ce8f8ef03b921836eefc9c6c8ba05180247"  # anaksor-ocr 0.5.0
HF = f"https://huggingface.co/Sokheng/anaksor-ocr/resolve/{HF_REVISION}"
RAW = f"https://raw.githubusercontent.com/SokhengDin/anaksor-ocr/{GITHUB_COMMIT}"
FILES = (
    ("khmer_rec_svtrv2_v4.onnx", f"{HF}/khmer_rec_svtrv2_latest.onnx",
     "afe130ebd442b35cff553efc91213219d33afc5f1c1883a0ddad402a8d1c96ec", 81802061),
    ("khmer_dict_v3.txt", f"{RAW}/src/anaksor/data/khmer_dict_v3.txt",
     "c1b460ce84665af03d92fb43e64752ca11afe0a72ba163cbcea48ecd08d57483", 645),
    ("LICENSE-anaksor.txt", f"{RAW}/LICENSE", "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30", 11358),
    ("NOTICE-anaksor.txt", f"{RAW}/NOTICE", "8a0112eec0804dc03e9b0b5b0396aea3ae552e5d57076d3aca2f0c21cc6ad860", 1237),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--destination", type=Path, default=Path("var/models/khmer-line"))
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    for name, url, sha256, size in FILES:
        fetch_verified(url, args.destination / name, sha256, size)
        print(f"verified {name}")


if __name__ == "__main__":
    main()
