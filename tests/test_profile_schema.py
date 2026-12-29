import json
import tomllib
import unittest

from helpers import CORE, EXAMPLE
from icm_core import profile
from icm_core.lifecycle import SELECTIONS


class ProfileSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads((CORE / "docs" / "icm.schema.json").read_text(encoding="utf-8"))

    def test_closed_tables_match_the_loader(self):
        props = self.schema["properties"]
        self.assertIs(self.schema["additionalProperties"], False)
        self.assertEqual(set(props), set(profile.DEFAULTS))
        tables = {
            "messages": profile.MESSAGES, "hook": profile.HOOK, "status": profile.DEFAULTS["status"],
            "intents": profile.INTENTS, "auto_weak": profile.AUTO_WEAK, "fallback": profile.FALLBACK,
            "lifecycle": profile.LIFECYCLE,
        }
        for name, defaults in tables.items():
            with self.subTest(table=name):
                self.assertIs(props[name]["additionalProperties"], False)
                self.assertEqual(set(props[name]["properties"]), set(defaults))
        for name, keys in profile._SECTION_KEYS.items():
            with self.subTest(section=name):
                item = props[name]["items"]
                self.assertIs(item["additionalProperties"], False)
                self.assertEqual(set(item["properties"]), keys)
        self.assertEqual(props["fallback"]["properties"]["kind"]["enum"], list(profile.FALLBACK_KINDS))
        self.assertEqual(props["negation"]["enum"], list(profile.NEGATIONS))
        self.assertEqual(props["lifecycle"]["properties"]["selection"]["enum"], list(SELECTIONS))

    def assert_shape(self, schema, value):
        """Check the examples' keys and TOML types without adding a validator to the core suite."""
        types = {dict: "object", list: "array", str: "string", int: "integer", float: "number", bool: "boolean"}
        if schema["type"] == "number":
            self.assertIn(type(value), (int, float))
        else:
            self.assertEqual(schema["type"], types[type(value)])
        if "enum" in schema:
            self.assertIn(value, schema["enum"])
        if "const" in schema:
            self.assertEqual(value, schema["const"])
        if isinstance(value, dict):
            self.assertLessEqual(set(schema.get("required", [])), value.keys())
            for key, child in value.items():
                self.assert_shape(schema["properties"][key], child)
        elif isinstance(value, list):
            for child in value:
                self.assert_shape(schema["items"], child)

    def test_documented_and_bundled_profiles(self):
        doc = (CORE / "docs" / "profile.md").read_text(encoding="utf-8")
        snippet = doc.split("```toml\n", 1)[1].split("```", 1)[0]
        bundled = (EXAMPLE / "icm.toml").read_text(encoding="utf-8")
        for source, text in (("defaults", ""), ("profile.md", snippet), ("example", bundled)):
            with self.subTest(source=source):
                data = tomllib.loads(text)
                profile.Profile(data)
                self.assert_shape(self.schema, data)
