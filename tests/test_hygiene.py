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

    def test_structural_tricks_are_refused(self):
        header = chunk(b"IHDR", (1).to_bytes(4, "big") * 2 + bytes([8, 0, 0, 0, 0]))
        pixels = chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        end = chunk(b"IEND", b"")
        sig = check_hygiene.PNG_SIGNATURE
        bad_crc = header[:-4] + bytes(4)
        indexed = chunk(b"IHDR", (1).to_bytes(4, "big") * 2 + bytes([8, 3, 0, 0, 0]))
        cases = {
            "no IDAT": sig + header + end,
            "IHDR carrying extra bytes": sig + chunk(b"IHDR", header[8:-4] + b"author: somebody") + pixels + end,
            "bad CRC": sig + bad_crc + pixels + end,
            "truncated chunk": sig + header + pixels[:-6],
            "second IHDR": sig + header + header + pixels + end,
            "IEND with data": sig + header + pixels + chunk(b"IEND", b"x"),
            "oversized PLTE": sig + indexed + chunk(b"PLTE", bytes(771)) + pixels + end,
            "empty PLTE": sig + indexed + chunk(b"PLTE", b"") + pixels + end,
            "repeated PLTE": sig + indexed + chunk(b"PLTE", bytes(768)) * 2 + pixels + end,
            "PLTE after IDAT": sig + indexed + pixels + chunk(b"PLTE", bytes(3)) + end,
            "PLTE on greyscale": sig + header + chunk(b"PLTE", bytes(3)) + pixels + end,
            "indexed without PLTE": sig + indexed + pixels + end,
            "IDAT split by PLTE": sig + indexed + pixels + chunk(b"PLTE", bytes(3)) + pixels + end,
            "zero width": sig + chunk(b"IHDR", bytes(4) + (1).to_bytes(4, "big") + bytes([8, 0, 0, 0, 0])) + pixels + end,
            "bytes after zlib stream": sig + header + chunk(b"IDAT", zlib.compress(b"\x00\x00") + b"hidden") + end,
            "IDAT not zlib": sig + header + chunk(b"IDAT", b"plain text, valid CRC") + end,
            "extra scanlines": sig + header + chunk(b"IDAT", zlib.compress(b"\x00\x00" + b"hidden rows")) + end,
            "short scanlines": sig + header + chunk(b"IDAT", zlib.compress(b"\x00")) + end,
        }
        for name, data in cases.items():
            problems = self.scan("banner.png", data)
            self.assertEqual(len(problems), 1, name)
            self.assertIn("malformed PNG", problems[0], name)
        palette = sig + indexed + chunk(b"PLTE", bytes(768)) + pixels + end
        self.assertEqual(self.scan("banner.png", palette), [])
        # Pixels split over several IDAT chunks, and Adam7 interlacing, stay admitted.
        stream = zlib.compress(b"\x00\x00")
        split = sig + header + chunk(b"IDAT", stream[:3]) + chunk(b"IDAT", stream[3:]) + end
        self.assertEqual(self.scan("banner.png", split), [])
        laced = chunk(b"IHDR", (3).to_bytes(4, "big") * 2 + bytes([8, 0, 0, 0, 1]))
        # 3x3 Adam7: passes 2 and 3 are empty, the five others hold (width, rows) pixels.
        rows = b"".join(b"\x00" + bytes(w) for w, h in ((1, 1), (1, 1), (2, 1), (1, 2), (3, 1)) for _ in range(h))
        self.assertEqual(self.scan("banner.png", sig + laced + chunk(b"IDAT", zlib.compress(rows)) + end), [])

    def test_oversized_png_is_refused(self):
        big = png(chunk(b"IDAT", bytes(check_hygiene.PNG_MAX_BYTES)))
        self.assertIn("PNG over", self.scan("banner.png", big)[0])


if __name__ == "__main__":
    unittest.main()
