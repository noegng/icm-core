import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import CORE  # path setup
from icm_core import backends


class Response:
    def __init__(self, data):
        self.data = [data, b""]

    def read(self, _size):
        return self.data.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Download(unittest.TestCase):
    def test_pinned_digest_is_enforced(self):
        real = hashlib.sha256(b"real").hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model.onnx"
            with mock.patch("urllib.request.urlopen", return_value=Response(b"tampered")):
                with self.assertRaises(ValueError):
                    backends._download("https://example.invalid/model", target, real)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            with mock.patch("urllib.request.urlopen", return_value=Response(b"real")):
                backends._download("https://example.invalid/model", target, real)
            self.assertEqual(target.read_bytes(), b"real")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["model.onnx"])


if __name__ == "__main__":
    unittest.main()
