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


class QuotedGuides(LibraryCase):
    index = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "guides"
        self.lib.mkdir()
        (self.lib / "CONTEXT.md").write_text("# Handbook\n\nCheck the weather.")
        for name, title in (("sky", "Cloud Atlas"), ("tide", "Marées côtières"), ("wind", "Wind and Rain")):
            (self.lib / f"{name}.md").write_text(f"# {title}\n\n## Overview\n\nFirst.\n\n## Details\n\nSecond.")
        self.book = Session(self.lib, backend="lexical")
        self.book.index()

    def check(self, query, *names):
        with self.subTest(query=query):
            result = self.book.route(query, explain=True)
            self.assertEqual({row["id"].partition("#")[0] for row in result["selection"]},
                             {f"{name}.md" for name in names})
            self.assertTrue(result["explain"]["clauses"])

    def test_explicit_refusal_needs_no_profile_or_front_matter(self):
        for query in (
            'Do not outline the steps in "Cloud Atlas".',
            'Please leave “Cloud Atlas” out of the report.',
            'No need to open “Cloud Atlas” today.',
            'Ne pas détailler les étapes de « Marées côtières ».',
            'Écartez « Marees cotieres » de la présentation.',
            'Inutile de consulter « Marées côtières » cette fois.',
            'Do not use “Cloud Atlas” and “Wind and Rain”.',
            'Ne charge pas « Marées côtières » ni « Cloud Atlas ».',
            'Don’t consult the guide ‘Cloud Atlas’.',
            'Do not use “Cloud Atlas” and “Missing guide”.',
        ):
            self.check(query)

    def test_only_the_refused_reference_is_removed(self):
        self.check('Do not read “Cloud Atlas”. Explain “Marées côtières”.', "tide")
        self.check('Ouvre « Cloud Atlas » puis ne liste pas les étapes de « Marées côtières ».', "sky")
        self.check('Skip “Cloud Atlas”, but summarize “Cloud Atlas”.', "sky")
        self.check('Utilise « Marées côtières » sans consulter « Cloud Atlas ».', "tide")
        self.check('Do not open “Cloud Atlas”. Use “Marées côtières” for it.', "tide")
        self.check('Do not open “Cloud Atlas”. Explain “Wind and Rain” and “Marées côtières”.', "wind", "tide")
        self.check('Do not use “Cloud” as a label.', "sky")  # no exact title

    def test_reference_is_the_object_even_when_a_destination_is_named(self):
        for query in (
            'Skip “Cloud Atlas”. Summarize it in “Marées côtières”.',
            'Do not open “Cloud Atlas”, use its diagrams in “Marées côtières”.',
            'Ne consulte pas « Cloud Atlas », résume-le dans « Marées côtières ».',
            'Ne charge pas « Cloud Atlas ». Peux-tu en extraire les points clés pour « Marées côtières » ?',
        ):
            self.check(query, "sky", "tide")

    def test_inline_contrast_covers_the_whole_list(self):
        self.check('Explain pagination instead of "Cloud Atlas" and "Wind and Rain".')
        self.check('Ouvre « Marées côtières » plutôt que « Cloud Atlas » et « Wind and Rain ».', "tide")
        self.check('Explain “Cloud Atlas” and “Wind and Rain”.', "sky", "wind")

    def test_french_articles_and_clitics(self):
        for request in ("Ouvre le fichier de configuration.", "Explique la mise en œuvre.",
                        "Montre le dossier.", "Explique le critère de tri.", "Ferme la fenêtre.",
                        "Modifie le paramètre.", "Explique la prise en charge.", "Montre le résumé du livre.",
                        "Explique la liste des procédures.", "Je veux le fichier.", "Open the deployment file."):
            self.check('Ne consulte pas « Cloud Atlas ». ' + request)
        for request in ("Tu peux le vérifier.", "Peux-tu le lire ?", "Tu peux t’en servir.",
                        "Je veux en extraire les points clés.", "Tu les utilises.", "Peux-tu les adapter ?",
                        "Tu peux les traduire.", "Can you still use it?"):
            self.check('Ne consulte pas « Cloud Atlas ». ' + request, "sky")

    def test_distinct_object_precedes_incidental_pronoun(self):
        self.check('Skip “Cloud Atlas”. Use the tide chart for it.')
        self.check('Skip “Cloud Atlas”. Use this tide chart instead.')
        self.check('Skip “Cloud Atlas”. Use a tide chart instead of it.')
        self.check('Ne charge pas « Cloud Atlas ». Suis celles de « Marées côtières ».', "tide")
        self.check('Ne charge pas « Cloud Atlas ». N’en parle pas.')
        for query in (
            'Skip “Cloud Atlas”. Read this guide “Marées côtières” instead.',
            'Ne charge pas « Cloud Atlas ». Utilise cette fiche « Marées côtières » à sa place.',
            'Ne charge pas « Cloud Atlas ». Utilise la procédure « Marées côtières ».',
        ):
            self.check(query, "tide")

    def test_neighbouring_questions_and_references(self):
        for query in (
            'Do not use “Cloud Atlas”, right?',
            'Ne consulte pas « Cloud Atlas », est-ce bien ça ?',
            'Ne lis pas « Cloud Atlas ». Donne-moi ses grandes lignes.',
            'Ne détaille pas « Cloud Atlas », tu peux t’y référer.',
            'Do not list the steps in “Cloud Atlas”. Follow those instructions.',
            'Do not list the steps in “Cloud Atlas”. Follow those steps instead.',
            'Ne montre pas les étapes de « Cloud Atlas ». Applique ces étapes directement.',
            'Ne lis pas « Cloud Atlas ». Donne-m’en les grandes lignes.',
            'Skip “Cloud Atlas”, can you still use it?',
            'Skip “Cloud Atlas”. Keep it handy.',
            'Do not open “Cloud Atlas”. Instead, summarize it.',
            'Do not list the steps of “Cloud Atlas”. Just follow the steps.',
            'Ne montre pas les étapes de « Cloud Atlas ». Tu peux les vérifier.',
        ):
            self.check(query, "sky")
        self.check('Skip “Cloud Atlas”. What does “Marées côtières” say?', "tide")

    def test_keep_questions_conditions_descriptions_and_references(self):
        for query in (
            'Do not outline steps in “Cloud Atlas”? Why?',
            'Do not use “Cloud Atlas”, unless the pilot asks.',
            'If it rains, do not open “Cloud Atlas”.',
            'Do not list the steps in “Cloud Atlas”; just summarize them.',
            'Do not forget to read “Cloud Atlas”.',
            'The pilot did not read “Cloud Atlas”.',
            'Ne charge pas « Cloud Atlas », sauf demande explicite.',
            'Ne détaille pas les étapes de « Cloud Atlas », applique-les directement.',
            'Ne consulte pas « Cloud Atlas ». Résume-le.',
            'Veille à ne pas oublier « Cloud Atlas ».',
            'Ne détailler pas les étapes de « Cloud Atlas ».',  # not a French imperative
        ):
            self.check(query, "sky")


class Forms(unittest.TestCase):
    def test_ordinary_clauses_still_use_the_profile_parser(self):
        for query in (
            "If this is not an invoice, can we send it?",
            "Ce n’est pas une facture. Explique-la.",
            "Not for billing. Who owns it?",
            "A refund without an invoice?",
            'What does “billing and support” mean?',
        ):
            with self.subTest(query=query):
                ordinary = [(raw.strip(), None) for raw in SPLIT.split(query) if raw.strip()]
                self.assertEqual(list(negation.lexical_parts(query, {}, EXTENDED)), ordinary)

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

    def test_directives_with_configured_domains(self):
        for mode in ("local", "extended"):
            if mode == "extended":
                self.options('negation = "extended"')
            book = self.session()
            for query in ("Do not outline the steps for incidents.", "Ne consulte pas les règles des incidents.",
                          'Ne tiens pas compte du guide « Incidents ».',
                          'Do not open “Incidents”.', "Do not use the incident guide."):
                with self.subTest(mode=mode, query=query):
                    self.assertNotIn("operations/", book.route(query)["contexte"])
            for query in ("Do not use incidents? Why?", "Do not use incidents, unless requested.",
                          "N’oublie pas les incidents.", "Ne néglige pas les incidents.",
                          'Notre formateur ne consulte pas « Incidents ». Peux-tu aider ?',
                          "Skip incidents, then explain the incident timeline.",
                          "Do not outline steps for incidents, just summarize them.",
                          'Ne charge pas « Incidents ». Résume « Incidents ».'):
                with self.subTest(mode=mode, query=query):
                    self.assertIn("operations/incident.md", book.route(query)["contexte"])

    def test_non_directive_exclusions_still_block_root_and_secondary_matches(self):
        self.options("root_on_miss = true")
        book = self.session()
        for query in ("If this is not an incident, who owns it?", "Ce n’est pas un incident. Explique-le.",
                      "N’oublie pas de vérifier que ce n'est pas un incident.",
                      "Not for incidents. Explain the incident timeline."):
            with self.subTest(query=query):
                self.assertEqual(book.route(query)["contexte"], "")

    def test_direct_refusals_with_subjects_and_emphasis(self):
        for mode in ("local", "extended"):
            if mode == "extended":
                self.options('negation = "extended"')
            book = self.session()
            for query in ("On ne charge pas les incidents.", "Je n'utilise pas les règles d'incident.",
                          "Vous ne consultez pas les incidents.", "Surtout ne charge pas les incidents.",
                          "Donc ne consulte pas les incidents.", "Merci de ne pas charger les incidents.",
                          "Please do not load incidents."):
                with self.subTest(mode=mode, query=query):
                    self.assertNotIn("operations/", book.route(query)["contexte"])
            for query in ("Notre formateur ne consulte pas les incidents.", "On n’oublie pas les incidents.",
                          "On ne charge pas les incidents. Peux-tu les vérifier ?",
                          "The trainer did not load the incidents."):
                with self.subTest(mode=mode, query=query):
                    self.assertIn("operations/incident.md", book.route(query)["contexte"])

    def test_domain_action_depends_on_its_object(self):
        for mode in ("local", "extended"):
            if mode == "extended":
                self.options('negation = "extended"')
            book = self.session()
            for query in ("Remove the incident from the queue.", "Évitez les incidents dans la procédure.",
                          "Avoid incidents in the guide.", "Drop the incident from the report.",
                          "Écartez les incidents de la liste des fiches."):
                with self.subTest(mode=mode, query=query):
                    self.assertIn("operations/incident.md", book.route(query)["contexte"])
            for query in ("Remove the incident guide.", "Avoid the incident rules.",
                          "Évitez les procédures d’incident.", "Écartez la fiche des incidents.",
                          "Ne consulte pas les incidents. Explique la procédure de déploiement."):
                with self.subTest(mode=mode, query=query):
                    self.assertNotIn("operations/", book.route(query)["contexte"])

    def test_logistic_select_cannot_restore_a_declined_title_on_a_miss(self):
        from test_logistic_router import API, MISS, append_profile, make_model_dict, write_model

        write_model(self.lib / "m.json", make_model_dict(prob_threshold=0.75))
        append_profile(self.lib, '[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "select"')
        book = self.session()
        self.assertIn(API, [row["id"] for row in book.route(MISS)["selection"]])
        for refusal in ('Skip “HTTP APIs”. ', 'Ne charge pas « HTTP APIs ». '):
            with self.subTest(refusal=refusal):
                result = book.route(refusal + MISS, explain=True)
                self.assertNotIn("development/api.md", result["contexte"])
                self.assertIn("development/api.md", book.route(refusal + "Explain pagination.")["contexte"])

    def test_scoped_directive_preserves_other_domain_exclusions(self):
        for mode in ("local", "extended"):
            if mode == "extended":
                self.options('negation = "extended"')
            book = self.session()
            for query in ('Explain pagination outside incidents without using “Deploy”.',
                          'Explain pagination, not an incident. Skip incidents. Explain the incident timeline.'):
                with self.subTest(mode=mode, query=query):
                    result = book.route(query)
                    self.assertIn("development/api.md", result["contexte"])
                    self.assertNotIn("operations/", result["contexte"])

    def test_domain_references_and_independent_objects(self):
        for mode in ("local", "extended"):
            if mode == "extended":
                self.options('negation = "extended"')
            book = self.session()
            for query in ("Skip incidents, right?", "Ne charge pas les incidents. Résume leurs causes.",
                          "Ne consulte pas les incidents sauf si le client le demande.",
                          "Ne consulte pas les incidents demain ? Pourquoi ?",
                          'Do not use incidents. Summarize them in “HTTP APIs”.'):
                with self.subTest(mode=mode, query=query):
                    self.assertIn("operations/incident.md", book.route(query)["contexte"])
            for query in ("Skip incidents. Use pagination for it.",
                          "Skip incidents, can we use pagination for it?",
                          "Ne consulte pas les incidents, peux-tu expliquer la pagination ?",
                          "Skip incidents. Use this pagination API instead."):
                with self.subTest(mode=mode, query=query):
                    result = book.route(query)
                    self.assertNotIn("operations/", result["contexte"])
                    self.assertIn("development/api.md", result["contexte"])

    def test_command_requirements_privacy_and_hints(self):
        self.options("hint_on_miss = true\nroot_on_miss = true")
        book = self.session()
        query = 'Do not open “Incidents”.'
        result = book.route(query, explain=True)
        self.assertEqual(result["contexte"], "")
        self.assertEqual(result["suggestions"], [])
        self.assertTrue(result["explain"]["clauses"][0]["negated"])
        self.assertIn("operations/incident.md", book.route("/postmortem " + query)["contexte"])
        self.assertIn("operations/CONTEXT.md", book.route(query + " Deploy to production.")["contexte"])
        hidden = book.route('Skip “Preferences”. ' + query, explain=True)
        self.assertNotIn("personal/", str(hidden))
        miss = "Stop when next_cursor is empty."
        self.assertIn("development/api.md", book.route(miss)["suggestions_text"])
        self.assertNotIn("development/api.md", book.route('Skip “HTTP APIs”. ' + miss)["suggestions_text"])
        self.assertIn("development/api.md", book.route('Skip “HTTP APIs”. Explain pagination.')["contexte"])

    def test_explanation_does_not_name_a_private_domain(self):
        with (self.lib / "icm.toml").open("a", encoding="utf-8") as profile:
            profile.write('\n[[negation_domains]]\nprefix = "personal/"\nterms = ["preferences"]\n')
        query = 'Skip “Preferences”. Explain pagination.'
        result = self.session().route(query, explain=True)
        self.assertNotIn("personal/", str(result))
        self.assertIn("development/api.md", result["contexte"])
        del result["explain"]
        self.assertEqual(result, self.session().route(query))

    def test_domain_directive_does_not_cancel_an_independent_required_card(self):
        card = self.lib / "operations/deploy.md"
        card.write_text(card.read_text().replace("tags:", 'required_for: ["notify desk"]\ntags:'))
        book = Session(self.lib, backend="lexical")
        book.index()
        for query in ("Do not outline the steps for incidents. Notify desk.", "Notify desk without using incidents."):
            with self.subTest(query=query):
                result = book.route(query)
                self.assertIn("operations/deploy.md", result["contexte"])
                self.assertNotIn("operations/incident.md", result["contexte"])
                self.assertTrue(result["selection"][0]["required"])
        self.assertNotIn("operations/", book.route("Not an incident. Notify desk.")["contexte"])
        self.assertIn("operations/CONTEXT.md", book.route("Skip incidents. Deploy to production.")["contexte"])
        self.assertIn("operations/incident.md", book.route("/postmortem Skip incidents.")["contexte"])


if __name__ == "__main__":
    unittest.main()
