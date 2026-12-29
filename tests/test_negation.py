"""Extended negations (opt-in): refusals are recognised, descriptions and questions are kept."""

import unittest

from helpers import LibraryCase
from icm_core import negation
from icm_core.app import Session
from icm_core.engine import strip_negations
from icm_core.profile import Profile, ProfileError, negation_pattern
from icm_core.text import SPLIT

TERMS = {"billing/": ["billing", "invoices?", "facturation", "factures?"], "support/": ["support", "tickets?"]}
EXTENDED = [(p, negation.targets(t)) for p, t in TERMS.items()]
LOCAL = [(p, negation_pattern(t)) for p, t in TERMS.items()]

REFUSED = """not about invoices
skip the billing rules
you can skip the billing rules
please do not load the billing part
this doesn't concern invoices
it isn't about invoices
the refund rather than the invoice
nothing to do with billing
billing rules excluded
invoices are not relevant
leave billing out of this
no need for the billing rules
except for invoices
n’utilise pas les règles de facturation
oublie la facturation
laisse de côté la facturation
on laisse la facturation de côté
un avoir plutôt que la facture
au lieu des factures
ça ne concerne pas la facturation
la facturation n’est pas concernée
aucun rapport avec la facturation
pas l’ancienne règle ni la facturation
c’est hors sujet la facturation""".splitlines()

KEPT = """there is no invoice
why is there no invoice
the invoice was not paid
do not lose the invoice
do not forget the invoice
you can't ignore an invoice
what if I forget the invoice
can we skip the invoice for small orders
not all invoices are paid
not only the invoice
nothing but the invoice
a refund without an invoice
instead of one invoice he got two
no invoices came this month
the amount is not on the invoice
je n’ai pas reçu la facture
il n’y a pas de facture
ne perds pas les factures
n’oublie pas la facture
pourquoi pas une facture
pas de facture depuis lundi
le montant n’est pas sur la facture
que faire si on oublie la facture""".splitlines()


def refused(parse, text, domains):
    out = set()
    for part in filter(str.strip, SPLIT.split(text)):
        out |= parse(part.strip(), domains)[1]
    return out


class Forms(unittest.TestCase):
    def test_refusals(self):
        for text in REFUSED:
            with self.subTest(text=text):
                self.assertEqual(refused(negation.strip, text, EXTENDED), {"billing/"})

    def test_descriptions_questions_and_double_negations_are_kept(self):
        for text in KEPT:
            with self.subTest(text=text):
                self.assertEqual(negation.strip(text, EXTENDED), (text, set()))

    def test_the_default_forms_miss_or_misread_many_of_them(self):
        """Why the option exists. If the default ever catches up, drop the option."""
        self.assertLess(sum(bool(refused(strip_negations, t, LOCAL)) for t in REFUSED), len(REFUSED) / 2)
        self.assertTrue(any(refused(strip_negations, t, LOCAL) for t in KEPT))

    def test_the_words_of_the_refusal_leave_with_it(self):
        for text, rest in (("the refund rule without the billing part", "the refund rule"),
                           ("please ignore the billing rules", ""), ("Un avoir plutôt que la facture", "Un avoir"),
                           ("refund (not billing)", "refund")):
            with self.subTest(text=text):
                self.assertEqual(negation.strip(text, EXTENDED)[0].strip(" ()"), rest)

    def test_coordinated_domains(self):
        for text in ("neither billing nor support", "ignore billing or support", "ni la facturation ni le support"):
            with self.subTest(text=text):
                self.assertEqual(negation.strip(text, EXTENDED), ("", {"billing/", "support/"}))

    def test_known_misreadings_stay_documented(self):
        """Forms alone cannot tell these apart. A change here must be a decision, not an accident."""
        self.assertEqual(refused(negation.strip, "an order without invoice", EXTENDED), {"billing/"})
        self.assertEqual(refused(negation.strip, "the refund rule without opening any ticket", EXTENDED), set())

    def test_long_and_odd_texts_stay_fast(self):
        for text in ("not " * 3000 + "billing", "the rules of " * 2000 + "billing", "pas de la " * 2000 + "facture",
                     "billing or " * 1500 + "support", "", "’", "İ billing", "not\u00a0billing"):
            with self.subTest(text=text[:20]):
                negation.strip(text, EXTENDED)


class Routing(LibraryCase):
    def options(self, line):
        path = self.lib / "icm.toml"
        path.write_text(line + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    def test_default_is_unchanged_and_the_option_is_checked(self):
        self.assertEqual(Profile().negation, "local")
        for value in ("all", True, 1):
            with self.subTest(value=value), self.assertRaises(ProfileError):
                Profile({"negation": value})

    def test_a_refused_folder_is_left_out(self):
        query = "Handle the production incident, incident rules excluded"
        asked = "quarantine a flaky test, ignore the incident rules"
        self.assertTrue(any(i["id"].startswith("operations/") for i in Session(self.lib).route(query)["selection"]))
        self.options('negation = "extended"')
        for text in (query, asked):
            with self.subTest(text=text):
                result = Session(self.lib).route(text)
                self.assertFalse([i for i in result["selection"] if i["id"].startswith("operations/")], result)
        self.assertEqual(result["incertain"], [])
        self.assertIn("development/testing/flaky.md", result["contexte"])

    def test_a_described_absence_still_finds_the_rule(self):
        query = "there is no incident owner"
        self.assertNotIn("operations/incident.md", Session(self.lib).route(query)["contexte"])
        self.options('negation = "extended"')
        self.assertIn("operations/incident.md", Session(self.lib).route(query)["contexte"])


if __name__ == "__main__":
    unittest.main()
