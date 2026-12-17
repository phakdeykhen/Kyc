"""Neural Khmer text-line recognizer: anaksor-ocr's SVTRv2 model with a CTC head, run in ONNX Runtime.

Model and character list are from anaksor-ocr (https://github.com/SokhengDin/anaksor-ocr,
Copyright 2026 Sokheng Din, Apache License 2.0; see LICENSE-anaksor.txt and NOTICE-anaksor.txt
next to the model). The input resizing and CTC decoding below follow its recognizer.py. Only
the recognizer runs here: card rows and MRZ lines are located by our own pipeline, and images
never leave the server.

Measured on 17 December 2026 against Tesseract (scripts/compare_khmer_line_model.py): real
printed Khmer lines 0.30% CER (Tesseract round 2: 1.49%), and on real ID card rows it read the
validity dates and MRZ that Tesseract misread.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
import threading
import unicodedata

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

MODEL_FILE = "khmer_rec_svtrv2_v4.onnx"
MODEL_SHA256 = "afe130ebd442b35cff553efc91213219d33afc5f1c1883a0ddad402a8d1c96ec"
DICT_FILE = "khmer_dict_v3.txt"
DICT_SHA256 = "c1b460ce84665af03d92fb43e64752ca11afe0a72ba163cbcea48ecd08d57483"
VERSION = "anaksor-rec-svtrv2-v4"

# rec_svtrv2_v4.yml "input": the aspect-ratio buckets the model was trained on (no padding).
BASE_HEIGHT = 48
BASE_SHAPES = ((64, 64), (96, 48), (144, 48), (192, 48))
# The model allows width/height up to 20, but its global attention needs memory that grows with the
# square of the width (one 960x48 crop: ~1.1 GB). Capped at 12 (576 px wide): 600 held-out lines read
# at 0.41% CER instead of 0.37%, peak ~0.8 GB, which fits the API container's 1600 MB limit.
MAX_RATIO = 12
# A COENG (subscript sign) not followed by a consonant renders as nothing (anaksor text.normalize drops it).
_DANGLING_COENG = re.compile("\u17d2(?![\u1780-\u17a2])")
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u17b4\u17b5"), None)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def input_shape(width: int, height: int) -> tuple[int, int]:
    ratio = min(max(1, round(width / max(height, 1))), MAX_RATIO)
    return BASE_SHAPES[ratio - 1] if ratio <= len(BASE_SHAPES) else (BASE_HEIGHT * ratio, BASE_HEIGHT)


def ctc_greedy(probabilities: np.ndarray, classes: list[str]) -> list[tuple[str, float]]:
    """Best path per crop: most likely class per frame, repeats merged, blanks (index 0) dropped.
    The score is the mean probability of the kept frames (0 when nothing is kept)."""
    ids, best = probabilities.argmax(2), probabilities.max(2)
    out = []
    for row, probability in zip(ids, best):
        keep = row != 0
        keep[1:] &= row[1:] != row[:-1]
        text = "".join(classes[index] for index in row[keep])
        out.append((text, float(np.mean(probability[keep])) if keep.any() else 0.0))
    return out


class KhmerLineModel:
    """recognize([crop, ...]) -> [(text, score)], score in 0..1. Thread-safe."""

    version = VERSION

    def __init__(self, model_dir: str | Path, threads: int | None = None):
        import onnxruntime as ort  # imported here: the dependency is only needed when the model is configured

        # Identity documents are read here: ONNX Runtime must not report usage events anywhere.
        ort.disable_telemetry_events()

        directory = Path(model_dir)
        model, characters = directory / MODEL_FILE, directory / DICT_FILE
        for path, expected in ((model, MODEL_SHA256), (characters, DICT_SHA256)):
            if not path.is_file() or _sha256(path) != expected:
                raise ValueError(f"{path.name}: missing or not the pinned file")
        chars = characters.read_text(encoding="utf-8").split("\n")
        if chars and chars[-1] == "":
            chars.pop()
        self.classes = ["", *chars, " "]  # CTC blank first; the space character last (use_space_char)
        options = ort.SessionOptions()
        # Every width bucket is a new shape: memory patterns and the CPU arena only add memory.
        options.enable_mem_pattern = False
        options.enable_cpu_mem_arena = False
        options.intra_op_num_threads = threads or 2
        self.session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self._lock = threading.Lock()

    @staticmethod
    def _tensor(image: Image.Image, shape: tuple[int, int]) -> np.ndarray:
        pixels = np.asarray(image.convert("RGB").resize(shape, Image.Resampling.BICUBIC), np.float32) / 255.0
        return ((pixels - 0.5) / 0.5).transpose(2, 0, 1)

    def recognize(self, images: list[Image.Image]) -> list[tuple[str, float]]:
        results: list[tuple[str, float]] = [("", 0.0)] * len(images)
        groups: dict[tuple[int, int], list[int]] = {}
        for index, image in enumerate(images):
            if image.width >= 2 and image.height >= 2:
                groups.setdefault(input_shape(*image.size), []).append(index)
        for shape, indexes in groups.items():
            # Attention memory grows with the square of the width; card rows are wide (ratio 10-20), so
            # they run one at a time: about 1 GB peak batched, a fraction of that alone, at nearly the same speed.
            size = 8 if shape[0] / shape[1] <= 4 else 1
            for start in range(0, len(indexes), size):
                chunk = indexes[start:start + size]
                batch = np.stack([self._tensor(images[index], shape) for index in chunk])
                with self._lock:  # one inference at a time keeps peak memory bounded on a small VM
                    probabilities = self.session.run(None, {self.input: batch})[0]
                for index, (text, score) in zip(chunk, ctc_greedy(np.asarray(probabilities, np.float32), self.classes)):
                    text = _DANGLING_COENG.sub("", unicodedata.normalize("NFC", text).translate(_INVISIBLE))
                    results[index] = (" ".join(text.split()), round(score, 4))
        return results


def load_khmer_line_model(model_dir: str | None) -> KhmerLineModel | None:
    """The model when configured and intact; None otherwise, so Tesseract-only reading continues."""
    if not model_dir:
        return None
    try:
        return KhmerLineModel(model_dir)
    except Exception as error:  # noqa: BLE001 - an optional second reader must not stop document processing
        log.warning("Khmer line model not loaded: %s", error)
        return None
