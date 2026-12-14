"""Read line images with Netra-OCR for comparison (run with its own venv: var/netra-venv/bin/python).

Usage: var/netra-venv/bin/python scripts/netra_predict.py OUTPUT.json IMAGE...
Writes {image stem: text}. Evaluation only: the recognition weights are not licensed for production use.
"""
import json
from pathlib import Path
import sys

from netra_ocr.recognition import recognize_batch

output, images = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
texts = {}
for start in range(0, len(images), 32):
    chunk = images[start:start + 32]
    for image, text in zip(chunk, recognize_batch([str(p) for p in chunk])):
        texts[image.stem] = text
output.write_text(json.dumps(texts, ensure_ascii=False))
print(f"{len(texts)} lines → {output}")
