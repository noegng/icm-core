import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "bin/icm-core"


class Preview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def call(self, *args, code=0):
        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.root.rglob("*")}
        before = snapshot()
        proc = subprocess.run([sys.executable, "-IB", str(CLI), "--library", str(self.root),
                               "preview", "turbine", *args], capture_output=True, text=True,
                              env=dict(os.environ, ICM_STATE=str(self.root / "forbidden")))
        self.assertEqual(before, snapshot())
        self.assertEqual(code, proc.returncode, proc.stderr)
        return proc.stdout + proc.stderr

    def test_existing_folder(self):
        card = self.root / "README.md"
        card.write_text("# Manual\n### Turbine\nInspect the rotor.")
        self.assertIn("CONTEXT.md", self.call(code=2))
        (self.root / "CONTEXT.md").write_text("# Rules")
        self.assertIn("README.md is skipped", self.call())
        card = card.rename(self.root / "manual.md")
        self.assertIn("1 nested heading", self.call())
        card.write_text("# Manual\n## Turbine\nInspect the rotor.")
        self.assertIn("Inspect the rotor.", self.call())
        self.assertNotIn("Inspect the rotor.", self.call("--budget", "1"))

    def test_hidden_and_fenced(self):
        (self.root / "CONTEXT.md").write_text("# Rules")
        (self.root / "a.md").write_text("# Manual\n~~~~\n~~~\n### turbine\n~~~~")
        self.assertNotIn("nested heading", self.call())
        (self.root / "icm.toml").write_text('private = ["a.md"]')
        (self.root / "a.md").write_text("# Turbine\n### SECRET\nHidden rotor.")
        result = self.call()
        for text in ("SECRET", "Hidden rotor.", "nested heading"):
            self.assertNotIn(text, result)
        self.call("--private", code=2)
        self.call("--state", str(self.root), code=2)


    def test_bad_home(self):
        result = self.call("--library", "~nonexistentuser12345", code=2)
        self.assertNotIn("Traceback", result)
        self.assertNotIn("nonexistentuser12345", result)

    def test_route_hint_only_for_missing_library(self):
        notes = self.root / "Mes notes"
        notes.mkdir()
        (notes / "README.md").write_text("# Turbine")
        env = dict(HOME=str(self.root), PATH=os.defpath, TMPDIR=str(self.root))
        cmd = [sys.executable, "-IB", str(CLI)]
        for args, hint in [(["route", "turbine"], True),
                           (["--library", ".", "route", "turbine"], True),
                           (["route", "turbine", "--json"], False),
                           (["--library", "README.md", "route", "turbine"], False),
                           (["search", "turbine"], False)]:
            proc = subprocess.run(cmd + args, cwd=notes, env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout, "")
            self.assertEqual("preview" in proc.stderr, hint)
            self.assertNotIn(str(notes), proc.stderr)
        self.assertEqual(list(notes.iterdir()), [notes / "README.md"])
        config = self.root / ".config/icm-core/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("invalid = [")
        proc = subprocess.run(cmd + ["route", "turbine"], cwd=notes, env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Invalid local configuration", proc.stderr)
        self.assertNotIn("preview", proc.stderr)
