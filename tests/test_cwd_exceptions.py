import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace

from helpers import CORE
from icm_core import hooks
from icm_core.profile import Profile, ProfileError
from test_profile_schema import _is_valid


class FolderHints(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "rules"
        self.lib.mkdir()
        self.hint = {"path": "../work", "append": " topic", "unless": "other",
                     "skip_prefix": "skip", "exceptions": [
                         {"path": "../work/desk", "unless": r"\bÉditer\b"},
                         {"path": "../work/desk/archive"},
                         {"path": "../outside", "unless": "open"}]}

    def query(self, folder, text="read", hints=None):
        profile = Profile({"cwd_hints": hints or [self.hint]})
        event = {"hook_event_name": hooks.EVENT, "prompt": text}
        if folder is not None:
            event["cwd"] = str(self.root / folder)
        return hooks.request(event, SimpleNamespace(library=self.lib, profile=profile))

    def test_scope(self):
        for folder in ("work/desk", "work/desk/sub", "work/x/../desk", "outside", None):
            self.assertEqual(self.query(folder), "read")
        for folder in ("work", "work/desks", "work/notes"):
            self.assertEqual(self.query(folder), "read topic")
        self.assertEqual(self.query("outside", "open"), "open")
        self.assertEqual(self.query("work/desk", "éditer"), "éditer topic")
        self.assertEqual(self.query("work/desk/archive/sub", "éditer"), "éditer")
        for text in ("skip éditer", "other éditer"):
            self.assertEqual(self.query("work/desk", text), text)

    def test_independent(self):
        second = {"path": "../work", "append": " extra"}
        self.assertEqual(self.query("work/desk", hints=[self.hint, second]), "read extra")
        self.assertEqual(self.query("work", hints=[second]), "read extra")

    def test_resolved_link(self):
        (self.root / "work/desk").mkdir(parents=True)
        self.assertEqual(self.query("work/desk/../notes"), "read topic")
        try:
            (self.root / "alias").symlink_to("work/desk", target_is_directory=True)
        except OSError:
            return
        self.assertEqual(self.query("alias"), "read")

    def test_toml_and_prompt_order(self):
        hints = tomllib.loads("""
            [[cwd_hints]]
            path = "../work"
            append = " first"
            [[cwd_hints]]
            path = "../work"
            append = " second"
            exceptions = [{path = "../work/desk", unless = "FIRST$"}]
        """)["cwd_hints"]
        self.assertEqual(self.query("work/desk", hints=hints), "read first second")
        self.assertEqual(self.query("work/desk", hints=hints[1:]), "read")

    def test_validation(self):
        schema = json.loads((CORE / "docs/icm.schema.json").read_bytes())
        self.assertTrue(_is_valid(schema, {"cwd_hints": [self.hint]}))
        for bad in (False, {}, [1], [{}], [{"path": 1}], [{"path": ""}], [{"path": "/tmp"}],
                    [{"path": "C:/bad"}], [{"path": "x", "unless": False}], [{"path": "x", "extra": 0}]):
            data = {"cwd_hints": [dict(self.hint, exceptions=bad)]}
            with self.subTest(bad=bad):
                with self.assertRaises(ProfileError):
                    Profile(data)
                self.assertFalse(_is_valid(schema, data))
        with self.assertRaises(ProfileError):
            Profile({"cwd_hints": [dict(self.hint, exceptions=[{"path": ".", "unless": "["}])]})
