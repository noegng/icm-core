"""Shared fixtures: every test runs on a temporary copy of the example library,
with a temporary HOME and no ICM_* variables, so no real profile is read."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "src"))

from icm_core.cli import EXAMPLE

LAUNCHER = CORE / "bin" / "icm-core"
CASES = json.loads((Path(__file__).with_name("example_cases.json")).read_text(encoding="utf-8"))


def clean_env(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ICM_", "PYTHON", "XDG_"))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(Path(home) / ".config"),
               XDG_CACHE_HOME=str(Path(home) / ".cache"), LANG="C.UTF-8")
    return env


class LibraryCase(unittest.TestCase):
    """Temporary library + HOME. ``self.run_cli`` runs the real launcher."""

    index = True

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.lib = self.tmp / "lib"
        shutil.copytree(EXAMPLE, self.lib)
        self._saved_env = dict(os.environ)
        os.environ.clear()
        os.environ.update(clean_env(self.home))
        if self.index:
            from icm_core.app import Session
            Session(self.lib, backend="lexical").index()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        self._tmp.cleanup()

    def session(self):
        from icm_core.app import Session
        return Session(self.lib)

    def run_cli(self, *args, stdin=None, check=True):
        proc = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), *args], input=stdin, capture_output=True, text=True,
            env=clean_env(self.home), cwd=self.tmp, timeout=60,
        )
        if check and proc.returncode != 0:
            raise AssertionError(f"exit {proc.returncode}: {proc.stderr}")
        return proc
