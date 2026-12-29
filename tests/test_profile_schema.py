import json
import re
import tomllib
import unittest

from helpers import CORE, EXAMPLE
from icm_core import profile
from icm_core.lifecycle import SELECTIONS


def _is_valid(schema, value):
    """Minimal stdlib checker for the JSON Schema draft-07 keywords used in icm.schema.json."""
    if "not" in schema and _is_valid(schema["not"], value):
        return False
    expected = schema.get("type")
    if expected is not None:
        if expected == "object" and not isinstance(value, dict):
            return False
        if expected == "array" and not isinstance(value, list):
            return False
        if expected == "string" and not isinstance(value, str):
            return False
        if expected == "boolean" and type(value) is not bool:
            return False
        if expected == "integer" and type(value) is not int:
            return False
        if expected == "number" and type(value) not in (int, float):
            return False
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        return False
    if "enum" in schema and not any(type(value) is type(item) and value == item for item in schema["enum"]):
        return False
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            return False
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            return False
    if type(value) in (int, float):
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return False
        if "items" in schema and not all(_is_valid(schema["items"], child) for child in value):
            return False
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if not set(schema.get("required", [])).issubset(value.keys()):
            return False
        if schema.get("additionalProperties") is False and not set(value.keys()).issubset(props.keys()):
            return False
        for key, subschema in props.items():
            if key in value and not _is_valid(subschema, value[key]):
                return False
    for subschema in schema.get("allOf", []):
        if not _is_valid(subschema, value):
            return False
    if "if" in schema:
        if _is_valid(schema["if"], value):
            if "then" in schema and not _is_valid(schema["then"], value):
                return False
        elif "else" in schema and not _is_valid(schema["else"], value):
            return False
    return True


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
        self.assertEqual(props["fallback"]["properties"]["mode"]["enum"], list(profile.FALLBACK_MODES))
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
                self.assertTrue(_is_valid(self.schema, data))

    def test_fallback_schema_matches_loader_positive_cases(self):
        valid = [
            {},
            {"fallback": {}},
            {"fallback": {"kind": "none"}},
            {"fallback": {"kind": "none", "mode": "fallback"}},
            {"fallback": {"kind": "command", "command": ["echo"]}},
            {"fallback": {"kind": "command", "command": ["echo"], "mode": "fallback", "min_score": 1.5}},
            {"fallback": {"kind": "cross-encoder", "model_dir": "models/ce"}},
            {"fallback": {"kind": "cross-encoder", "model_dir": "models/ce", "min_score": -0.5}},
            {"fallback": {"kind": "logistic", "model": "model.json"}},
            {"fallback": {"kind": "logistic", "model": "models/logistic.json", "mode": "fallback"}},
            {"fallback": {"kind": "logistic", "model": "model.json", "mode": "select"}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": 0, "margin": 0}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": 1, "margin": 0.2}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": 0.35, "top_k": 10, "timeout": 10}},
            {"fallback": {"kind": "logistic", "model": " model.json ", "mode": "select", "top_k": 1, "timeout": 0.1}},
            {"atlas3": False},
            {"atlas3": True},
            {"atlas3": False, "fallback": {"kind": "logistic", "model": "model.json", "mode": "select"}},
            {"atlas3": True, "fallback": {"kind": "logistic", "model": "model.json"}},
            {"atlas3": True, "fallback": {"kind": "logistic", "model": "model.json", "mode": "fallback"}},
        ]
        for data in valid:
            with self.subTest(data=data):
                profile.Profile(data)
                self.assertTrue(_is_valid(self.schema, data))

    def test_fallback_schema_matches_loader_negative_cases(self):
        invalid = [
            {"fallback": {"mode": "select"}},
            {"fallback": {"kind": "none", "mode": "select"}},
            {"fallback": {"kind": "command", "command": ["echo"], "mode": "select"}},
            {"fallback": {"kind": "cross-encoder", "model_dir": "models/ce", "mode": "select"}},
            {"fallback": {"kind": "command"}},
            {"fallback": {"kind": "command", "command": []}},
            {"fallback": {"kind": "command", "command": [""]}},
            {"fallback": {"kind": "cross-encoder"}},
            {"fallback": {"kind": "cross-encoder", "model_dir": ""}},
            {"fallback": {"kind": "logistic"}},
            {"fallback": {"kind": "logistic", "model": ""}},
            {"fallback": {"kind": "logistic", "model": "   \t "}},
            {"fallback": {"kind": "logistic", "model": "model\x00.json"}},
            {"fallback": {"kind": "none", "model": "model\x00.json"}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": -0.01}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": 1.01}},
            {"fallback": {"kind": "logistic", "model": "model.json", "min_score": True}},
            {"fallback": {"kind": "logistic", "model": "model.json", "margin": -0.01}},
            {"fallback": {"kind": "logistic", "model": "model.json", "mode": "invalid"}},
            {"fallback": {"kind": "logistic", "model": "model.json", "top_k": 0}},
            {"fallback": {"kind": "logistic", "model": "model.json", "top_k": 11}},
            {"fallback": {"kind": "logistic", "model": "model.json", "timeout": 0}},
            {"fallback": {"kind": "logistic", "model": "model.json", "timeout": 10.1}},
            {"fallback": {"kind": "logistic", "model": "model.json", "extra": 1}},
            {"fallback": {"kind": "none", "model": 123}},
            {"fallback": {"kind": "none", "mode": True}},
            {"fallback": {"kind": "unknown"}},
            {"atlas3": "true"},
            {"atlas3": 1},
            {"atlas3": True, "fallback": {"kind": "logistic", "model": "model.json", "mode": "select"}},
        ]
        for data in invalid:
            with self.subTest(data=data):
                with self.assertRaises(profile.ProfileError):
                    profile.Profile(data)
                self.assertFalse(_is_valid(self.schema, data))
