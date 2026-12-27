import os
import unittest

from helpers import LibraryCase
from icm_core.library import MARK, scan
from icm_core.text import words


class Library(LibraryCase):
    index = False

    def test_example_scan(self):
        records, catalogs = scan(self.lib, words)
        self.assertIn("development/api.md#0", records)
        self.assertEqual(len(catalogs), 7)
        self.assertTrue(all(c.startswith(MARK) for c in catalogs.values()))
        api = records["development/api.md#0"]
        self.assertEqual(api["heading"], "Versioning")
        self.assertEqual([p for p, _ in api["parents"]], ["CONTEXT.md", "development/CONTEXT.md"])

    def test_skips_hidden_underscore_symlinks_and_reserved(self):
        (self.lib / "_drafts").mkdir()
        (self.lib / "_drafts" / "x.md").write_text("# X\n\nbody\n")
        (self.lib / ".hidden.md").write_text("# H\n\nbody\n")
        (self.lib / "README.md").write_text("# Readme\n\nnot a card\n")
        os.symlink(self.lib / "writing" / "readme.md", self.lib / "link.md")
        records, _ = scan(self.lib, words)
        paths = {r["path"] for r in records.values()}
        self.assertFalse({"_drafts/x.md", ".hidden.md", "README.md", "link.md"} & paths)

    def test_context_required_and_hand_written_index_protected(self):
        (self.lib / "writing" / "CONTEXT.md").unlink()
        with self.assertRaisesRegex(ValueError, "CONTEXT.md required"):
            scan(self.lib, words)
        (self.lib / "writing" / "CONTEXT.md").write_text("# Writing\n\nRules.\n")
        (self.lib / "writing" / "INDEX.md").write_text("# My own index\n")
        with self.assertRaisesRegex(ValueError, "protected"):
            scan(self.lib, words)

    def test_command_conflicts(self):
        (self.lib / "writing" / "other.md").write_text("---\ncommand: /postmortem\n---\n# Other\n\nbody\n")
        with self.assertRaisesRegex(ValueError, "Ambiguous command"):
            scan(self.lib, words)
        (self.lib / "writing" / "other.md").write_text("---\ncommand: /help\n---\n# Other\n\nbody\n")
        with self.assertRaisesRegex(ValueError, "Reserved"):
            scan(self.lib, words)


if __name__ == "__main__":
    unittest.main()
