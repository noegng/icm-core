"""Optional backends: the E5 encoder and the exact o200k token counter.

Both are opt-in. Files are pinned by SHA-256 and read from local folders;
nothing is downloaded at run time. ``icm-core setup-model`` is the only
command that uses the network, and only when asked.
"""

import hashlib
import math
import os
import re
import urllib.request
from pathlib import Path

E5_REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
E5_FILES = {
    "tokenizer.json": ("tokenizer.json", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    "model_quantized.onnx": ("onnx/model_quantized.onnx", "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
}
E5_URL = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/{rev}/{path}"
O200K_FILE = "fb374d419588a4632f3f557e76b4b70aebbca790"
O200K_SHA = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
O200K_URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"


def cache_home():
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "icm-core"


def model_dir():
    return Path(os.environ.get("ICM_MODEL_DIR") or cache_home() / "e5-small-761b726")


def tokens_dir():
    return Path(os.environ.get("ICM_TOKENS_DIR") or cache_home() / "tiktoken")


def sha256(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def model_status(folder=None):
    """Return a list of problems with the E5 files (empty when usable)."""
    folder = Path(folder or model_dir())
    problems = []
    for name, (_, digest) in E5_FILES.items():
        path = folder / name
        if not path.is_file():
            problems.append(f"{name} missing")
        elif sha256(path) != digest:
            problems.append(f"{name} does not match its pinned SHA-256")
    return problems


def e5_available(folder=None):
    try:
        import numpy
        import onnxruntime
        import tokenizers
    except ImportError:
        return False
    return not model_status(folder)


class E5:
    """Multilingual E5 small (quantized ONNX), mean pooling, L2-normalised."""

    name = "e5"

    def __init__(self, folder=None):
        import numpy as np
        import onnxruntime as rt
        from tokenizers import Tokenizer

        folder = Path(folder or model_dir())
        if problems := model_status(folder):
            raise ValueError("E5 model unusable: " + ", ".join(problems) + ". Run `icm-core setup-model`.")
        self._np = np
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        cfg = rt.SessionOptions()
        cfg.intra_op_num_threads = 4
        cfg.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = rt.InferenceSession(str(folder / "model_quantized.onnx"), cfg,
                                           providers=["CPUExecutionProvider"])

    def __call__(self, value):
        np = self._np
        x = self.tok.encode(value)
        inputs = {"input_ids": x.ids, "attention_mask": x.attention_mask, "token_type_ids": x.type_ids}
        v = self.session.run(
            None, {k.name: np.array([inputs[k.name]], dtype=np.int64) for k in self.session.get_inputs()}
        )[0][0].mean(0)
        return v / np.linalg.norm(v)


def _download(url, target, digest):
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    if sha256(part) != digest:
        part.unlink()
        raise ValueError(f"{target.name}: downloaded file does not match its pinned SHA-256")
    part.replace(target)


def setup_model(folder=None, *, tokens=True):
    """Download the pinned E5 files (and the o200k vocabulary). Network required."""
    folder = Path(folder or model_dir())
    done = []
    for name, (remote, digest) in E5_FILES.items():
        target = folder / name
        if target.is_file() and sha256(target) == digest:
            continue
        _download(E5_URL.format(rev=E5_REVISION, path=remote), target, digest)
        done.append(name)
    if tokens:
        target = tokens_dir() / O200K_FILE
        if not (target.is_file() and sha256(target) == O200K_SHA):
            _download(O200K_URL, target, O200K_SHA)
            done.append("o200k_base")
    return done


# -- token counting -----------------------------------------------------------

_PIECES = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def estimate(text):
    """Conservative o200k estimate, calibrated on French and English Markdown."""
    pieces = _PIECES.findall(text)
    long_words = sum(max(0, math.ceil(len(p) / 7) - 1) for p in pieces if len(p) > 7)
    # x1.1 keeps 95 % of measured sections at or above their exact count.
    return math.ceil((len(pieces) + long_words) * 1.1)


def counter(prefer_exact=True):
    """Return (count, name). Exact o200k when tiktoken and the pinned vocabulary exist."""
    if prefer_exact:
        vocab = tokens_dir() / O200K_FILE
        try:
            import tiktoken
        except ImportError:
            tiktoken = None
        if tiktoken is not None and vocab.is_file() and sha256(vocab) == O200K_SHA:
            os.environ["TIKTOKEN_CACHE_DIR"] = str(vocab.parent)
            enc = tiktoken.get_encoding("o200k_base")
            return (lambda s: len(enc.encode_ordinary(s))), "o200k"
    return estimate, "estimate"
