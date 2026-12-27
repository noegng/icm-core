import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_hygiene  # noqa: E402


def chunk(kind, data):
    body = kind + data
    return len(data).to_bytes(4, "big") + body + zlib.crc32(body).to_bytes(4, "big")


def png(*extra):
    header = chunk(b"IHDR", (1).to_bytes(4, "big") * 2 + bytes([8, 0, 0, 0, 0]))
    pixels = chunk(b"IDAT", zlib.compress(b"\x00\x00"))
    return check_hygiene.PNG_SIGNATURE + header + b"".join(extra) + pixels + chunk(b"IEND", b"")


class PngTest(unittest.TestCase):
    def scan(self, name, data):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_bytes(data)
            return check_hygiene.scan(Path(tmp), pristine=True)

    def test_pixel_only_png_is_admitted(self):
        self.assertEqual(self.scan("banner.png", png()), [])

    def test_text_and_exif_chunks_are_refused(self):
        for kind in (b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"iCCP", b"tIME"):
            problems = self.scan("banner.png", png(chunk(kind, b"Author\x00someone")))
            self.assertEqual(len(problems), 1, kind)
            self.assertIn("metadata chunk", problems[0])

    def test_data_after_iend_is_refused(self):
        self.assertIn("after IEND", self.scan("banner.png", png() + b"trailing bytes")[0])

    def test_fake_png_and_other_binaries_stay_refused(self):
        self.assertIn("not a PNG", self.scan("banner.png", b"GIF89a\x00\x01")[0])
        self.assertIn("not UTF-8", self.scan("banner.gif", b"GIF89a\xff\x00")[0])

    def test_oversized_png_is_refused(self):
        big = png(chunk(b"IDAT", bytes(check_hygiene.PNG_MAX_BYTES)))
        self.assertIn("PNG over", self.scan("banner.png", big)[0])


if __name__ == "__main__":
    unittest.main()
