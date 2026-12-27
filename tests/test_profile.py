import unittest

from helpers import CORE
from icm_core.engine import strip_negations
from icm_core.profile import Profile, ProfileError, negation_pattern


class Profiles(unittest.TestCase):
    def test_defaults_are_neutral(self):
        p = Profile()
        self.assertEqual(p.private, ())
        self.assertEqual(p.negation_domains, [])
        self.assertEqual(p.budget, 2000)

    def test_unknown_keys_are_refused(self):
        for data in ({"privat": []}, {"messages": {"nope": "x"}}, {"hook": {"nope": 1}},
                     {"ambiguous": [{"prefix": "a/", "pattern": "x", "extra": 1}]}, {"version": 2}, {"budget": 0}):
            with self.subTest(data=data), self.assertRaises(ProfileError):
                Profile(data)

    def test_malformed_values_give_a_profile_error(self):
        for data in ({"hook": {"ack": "["}}, {"ambiguous": [{"prefix": "a/", "pattern": "("}]},
                     {"ambiguous": [{"prefix": "a/"}]}, {"scoped_pins": [{"scope": "a/", "pattern": "x"}]},
                     {"negation_domains": [{"prefix": "a/", "terms": ["["]}]}, {"budget": True},
                     {"version": True}, {"messages": "x"}, {"hook": []}, {"status": "x"},
                     {"messages": {"private_note": 3}}, {"hook": {"skip_prefixes": "/"}}, {"hook": {"marker": ["x"]}}):
            with self.subTest(data=data), self.assertRaises(ProfileError):
                Profile(data)

    def test_private_profile_shape_is_accepted(self):
        Profile({"hook": {"skip_prefixes": ["/", "<"], "marker": "[x]"}, "messages": {"private_note": "none"}})

    def test_negations_fr_en(self):
        domains = [("contest/", negation_pattern(["contests?", "concours"]))]
        for text in ("This is not for a contest", "hors concours", "without any contest", "ni concours ni rien"):
            with self.subTest(text=text):
                cleaned, negated = strip_negations(text, domains)
                self.assertEqual(negated, {"contest/"})
                self.assertNotIn("contest", cleaned.lower())
        self.assertEqual(strip_negations("prepare the contest pitch", domains), ("prepare the contest pitch", set()))


if __name__ == "__main__":
    unittest.main()
