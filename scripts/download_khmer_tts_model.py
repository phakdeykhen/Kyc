#!/usr/bin/env python3
"""Explicit provisioning only; the running application never fetches models.

Download the Zio TTS Khmer voice (VITS, ONNX export, 23 voices, 24 kHz) with its character table,
model card and licence, pinned to a Hugging Face commit and checked by size and SHA-256. It speaks
the face recognition welcome on this server (src/kyc/partners/speech.py). Point
SPEECH_KHMER_MODEL_DIR at the destination.

Licence: CC BY-SA 4.0 (sombochea/zio-tts; training data OpenSLR 42, seanghay/km-speech-corpus,
Digital Divide Data). Commercial use is allowed with attribution: credit "Zio TTS (huggingface.co/sombochea/zio-tts),
CC BY-SA 4.0" in the product's notices.

  python3 scripts/download_khmer_tts_model.py --destination var/models/khmer-tts
"""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_face_models import fetch_verified  # noqa: E402  (same verified, atomic download)

HF_REVISION = "71d5fbc535a024ffe86bb3d798264d58c6c6e096"  # Zio TTS v2, step 16k, 23 voices
HF = f"https://huggingface.co/sombochea/zio-tts/resolve/{HF_REVISION}"
FILES = (
    ("zio-tts.onnx", f"{HF}/zio-tts.onnx", "896a505298ff6510a10ee4d5305ae6c204fd6f02269e37c9fbce5f4b642e7030", 121364885),
    ("vocab.json", f"{HF}/vocab.json", "d9ef84dd8ee6faf36658d7c8ad4139a6d74c0ea2ed2ce5b9504d6b329377a5a0", 2456),
    ("MODEL-CARD-zio-tts.md", f"{HF}/README.md", "0746a3d65d683c87e7b3eefd2d5b17d0bc4f4dfe5526ff2ce438614d88ceac46", 4321),
    ("LICENSE-CC-BY-SA-4.0.txt", "https://creativecommons.org/licenses/by-sa/4.0/legalcode.txt",
     "28a9529c7d0bb4dc51f4bf5c116a3d16ef247a052f7591466768ddf563fd1cf5", 20138),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--destination", type=Path, default=Path("var/models/khmer-tts"))
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    for name, url, sha256, size in FILES:
        fetch_verified(url, args.destination / name, sha256, size)
        print(f"verified {name}")


if __name__ == "__main__":
    main()
