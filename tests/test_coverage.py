"""doctor --coverage and impact: each planted fault is found, and silence returns once it is repaired."""

import json
import unittest

from helpers import LibraryCase
from icm_core import coverage, doctor, graph
from icm_core.app import Session

DAY = "2026-06-15"
API = "development/api.md"
NEW, OLD = "development/orders.md", "development/orders-v1.md"


def card(title, body="Say so.", **front):
    lines = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()]
    return "---\n" + "\n".join(lines) + f"\n---\n# {title}\n\n## Rule\n\n{body}\n"


# code: (faulty files, repaired files). Written as an author would, not as the checks are coded.
FAULTS = {
    "invalid_field": ({OLD: card("Orders", status="Brouillon")}, {OLD: card("Orders", status="Active")}),
    "missing_target": ({OLD: card("Orders", status="superseded", superseded_by="orders.md")},
                       {OLD: card("Orders", status="superseded", superseded_by=API)}),
    "replacement_loop": ({OLD: card("Orders 1", status="superseded", superseded_by=NEW),
                          NEW: card("Orders 2", status="superseded", superseded_by=OLD)},
                         {NEW: card("Orders 2", status="active")}),
    "broken_link": ({NEW: card("Orders", "Read [the guide](guides/orders%20guide.md#top \"guide\") first.")},
                    {"development/guides/orders guide.md": card("Orders guide"),
                     "development/guides/CONTEXT.md": "# Guides\n\nShort.\n"}),
    "ended_active": ({NEW: card("Orders", status="active", valid_until="2026-06-14")},
                     {NEW: card("Orders", status="active", valid_until="2026-06-15")}),
    "retired_ahead": ({OLD: card("Orders", status="archived", valid_until="2027-01-01")},
                      {OLD: card("Orders", status="archived", valid_until="2026-01-01")}),
    "active_in_retired_folder": ({"development/v1/CONTEXT.md": "---\nstatus: archived\n---\n# V1\n\nPast.\n",
                                  "development/v1/orders.md": card("Orders", status="active")},
                                 {"development/v1/orders.md": card("Orders")}),
    "never_in_force": ({"development/v1/CONTEXT.md": "---\nvalid_until: 2025-01-01\n---\n# V1\n\nPast.\n",
                        "development/v1/orders.md": card("Orders", valid_from="2026-01-01")},
                       {"development/v1/orders.md": card("Orders", valid_from="2024-01-01")}),
    "no_replacement": ({OLD: card("Orders", status="superseded")},
                       {OLD: card("Orders", status="superseded", superseded_by=API)}),
    "undated_replacement": ({OLD: card("Orders 1", status="superseded", valid_until="2026-01-31", superseded_by=NEW),
                             NEW: card("Orders 2")}, {NEW: card("Orders 2", valid_from="2026-02-01")}),
    "dead_replacement": ({OLD: card("Orders 1", status="superseded", superseded_by=NEW),
                          NEW: card("Orders 2", status="rejected")}, {NEW: card("Orders 2")}),
    "one_sided": ({OLD: card("Orders 1"), NEW: card("Orders 2", supersedes=[OLD])},
                  {OLD: card("Orders 1", status="superseded", superseded_by=NEW)}),
    "relies_on_retired": ({OLD: card("Orders 1", status="archived"), NEW: card("Orders 2", depends_on=[OLD])},
                          {NEW: card("Orders 2", depends_on=[API])}),
    "looks_retired": ({"development/Archives/CONTEXT.md": "# Archives\n\nPast.\n",
                       "development/Archives/orders.md": card("Orders")},
                      {"development/Archives/CONTEXT.md": "---\nstatus: archived\n---\n# Archives\n\nPast.\n"}),
    "same_title": ({OLD: card("Order  exports"), NEW: card("Order Exports")}, {OLD: card("Order exports, warehouse")}),
    "review_due": ({NEW: card("Orders", review_by="2026-06-14")}, {NEW: card("Orders", review_by="2026-12-01")}),
    "past_date_in_rule": ({NEW: card("Orders", "Le quota de 40 est valable jusqu’au 2026-03-01.")},
                          {NEW: card("Orders", "Le quota de 40 est valable jusqu’au 2026-09-01.")}),
    "rules_cut_off": ({"billing/CONTEXT.md": "---\nrequired_for: [refund]\n---\n# Billing\n\nTwo approvals.\n",
                       "billing/refund.md": card("Refunds", status="archived")},
                      {"billing/refund.md": card("Refunds")}),
    "entry_lost": ({OLD: card("Orders 1", status="archived", command="/orders")},
                   {NEW: card("Orders 2", command="/orders")}),
}


class Coverage(LibraryCase):
    index = False

    def put(self, files):
        for path, text in files.items():
            target = self.lib / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

    def codes(self, **kw):
        return {f["code"] for f in coverage.run(Session(self.lib), DAY, **kw)} - {"summary", "clean"}

    def profile(self, text):
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + "\n" + text, encoding="utf-8")

    def test_example_library_is_clean(self):
        self.assertEqual(self.codes(), set())

    def test_every_planted_fault_is_found_then_silent_after_repair(self):
        import shutil
        clean = self.tmp / "clean"
        shutil.copytree(self.lib, clean)
        for code, (fault, repair) in FAULTS.items():
            with self.subTest(code=code):
                shutil.rmtree(self.lib)
                shutil.copytree(clean, self.lib)
                self.put(fault)
                self.assertIn(code, self.codes())
                self.put(repair)
                self.assertNotIn(code, self.codes())

    def test_every_check_has_a_planted_fault(self):
        self.assertEqual({c for c, *_ in coverage.CHECKS} - set(FAULTS), {"profile_target", "profile_retired"})

    def test_profile_references(self):
        pin = '[[scoped_pins]]\nscope = "operations/"\npin = "development/orders.md#0"\npattern = "x"\n'
        self.profile(pin)
        self.assertEqual(self.codes(), {"profile_target"})
        self.put({NEW: card("Orders", valid_until="2020-01-01")})
        self.assertEqual(self.codes(), {"profile_retired"})
        self.put({NEW: card("Orders")})
        self.assertEqual(self.codes(), set())

    def test_no_false_alarm_on_ordinary_text(self):
        self.put({NEW: card("Orders", "\n".join([
            "Ship before 2026-12-01. Released on 2024-01-01, see [site](https://example.org/a.md) and [top](#rule).",
            "Write to [us](mailto:team@example.org), or read [the API](api.md#pagination) and [rules](../CONTEXT.md).",
            "Use `[text](missing.md)` for links. Escape hatch: [outside](../../elsewhere.md).",
            "```", "[broken](nowhere.md) until 2020-01-01", "```"]))})
        self.assertEqual(self.codes(), set())

    def test_line_numbers_point_at_the_file(self):
        self.put({NEW: card("Orders", "First.\n\nFree until 2026-01-01.")})
        found = next(f for f in coverage.run(Session(self.lib), DAY) if f["code"] == "past_date_in_rule")
        path, _, number = found["items"][0].partition(":")
        self.assertIn("Free until", (self.lib / path).read_text(encoding="utf-8").splitlines()[int(number) - 1])

    def test_private_cards_are_counted_not_named(self):
        self.put({"personal/salary-talk.md": card("Salary talk", review_by="2020-01-01"),
                  NEW: card("Orders", "See [x](../personal/gone.md).")})
        text = json.dumps(coverage.run(Session(self.lib), DAY))
        self.assertNotIn("personal/", text)
        self.assertNotIn("alary", text)
        self.assertIn("1 in private cards", text)
        self.assertIn("personal/salary-talk.md", json.dumps(coverage.run(Session(self.lib), DAY, True)))

    def test_a_private_target_is_counted_however_it_is_written(self):
        for target in ("%70ersonal/secret.md", "personal%2Fsecret.md", "%50ERSONAL/secret.md", "%70ersonal",
                       "development/%2e%2e/personal/secret.md", "Personal/secret.md"):
            with self.subTest(target=target):
                self.put({OLD: card("Orders", status="superseded", superseded_by=target)})
                found = [f for f in coverage.run(Session(self.lib), DAY) if f["code"] == "missing_target"]
                self.assertEqual([f["items"] for f in found], [[]])
                self.assertIn("1 in private cards", found[0]["text"])
                self.assertNotIn(target, json.dumps(found))
                self.assertIn(target, json.dumps(coverage.run(Session(self.lib), DAY, True)))
        # An encoded public path is still named: hiding it would hide the fault.
        self.put({OLD: card("Orders", status="superseded", superseded_by="%64evelopment/gone.md")})
        self.assertIn("%64evelopment/gone.md", json.dumps(coverage.run(Session(self.lib), DAY)))

    def test_doctor_exit_code_and_read_only(self):
        self.put({OLD: card("Orders", status="superseded", superseded_by="gone.md")})
        base = ("--library", str(self.lib))
        self.run_cli(*base, "index")
        # Library and index only: the optional onnxruntime package keeps a file of its own under HOME.
        before = {p: p.read_bytes() for p in self.lib.rglob("*") if p.is_file()}
        self.assertEqual(self.run_cli(*base, "doctor", check=False).returncode, 0)
        proc = self.run_cli(*base, "doctor", "--coverage", "--json", "--as-of", DAY, check=False)
        self.assertEqual(proc.returncode, 1)
        found = {f.get("code"): f for f in json.loads(proc.stdout)}
        self.assertEqual(found["missing_target"]["items"], [f"{OLD} → gone.md"])
        self.assertEqual({p: p.read_bytes() for p in self.lib.rglob("*") if p.is_file()}, before)
        self.assertEqual(doctor.run(self.lib, cover=True, as_of=DAY), doctor.run(self.lib, cover=True, as_of=DAY))

    # -- impact -------------------------------------------------------------------
    def test_impact_lists_reached_and_unreached_files(self):
        self.put({NEW: card("Orders", depends_on=[API]), "writing/orders.md": card("Order mail", depends_on=[NEW]),
                  "operations/orders.md": card("Order jobs", "See [the API](../development/api.md).")})
        self.profile(f'[[supplements]]\nid = "{API}#0"\n')
        report = graph.impact(Session(self.lib), API)
        self.assertEqual({a["path"]: a["why"] for a in report["affected"]}, {
            NEW: "depends_on", "writing/orders.md": f"depends_on (through {NEW})", "operations/orders.md": "link",
            "icm.toml": "profile"})
        self.assertIn("operations/deploy.md", report["not_affected"])
        self.assertFalse(set(report["not_affected"]) & {a["path"] for a in report["affected"]})
        self.assertEqual(report["rebuild"], ["development/INDEX.md", "INDEX.md"])
        folder = graph.impact(Session(self.lib), "development/CONTEXT.md")
        reached = {a["path"] for a in folder["affected"]}
        self.assertLessEqual({API, NEW, "development/testing/flaky.md", "writing/orders.md"}, reached)
        self.assertNotIn("operations/deploy.md", reached)

    def test_impact_never_names_a_private_card_on_the_way(self):
        self.put({"personal/secret.md": card("Secret", depends_on=[API]),
                  "writing/pub.md": card("Pub", depends_on=["personal/secret.md"]),
                  "writing/far.md": card("Far", depends_on=["writing/pub.md"])})
        report = graph.impact(Session(self.lib), API)
        text = json.dumps(report) + graph.show(report)
        self.assertNotIn("personal", text)
        self.assertNotIn("secret.md", text)
        # The public cards behind it are still affected: saying nothing would be wrong.
        why = {a["path"]: a["why"] for a in report["affected"]}
        self.assertEqual(why["writing/pub.md"], "depends_on (through a private card)")
        self.assertEqual(why["writing/far.md"], "depends_on (through writing/pub.md)")
        self.assertEqual(report["affected_private"], 1)
        self.assertNotIn("writing/pub.md", report["not_affected"])
        self.assertIn("(through personal/secret.md)", json.dumps(graph.impact(Session(self.lib), API, include_private=True)))

    def test_impact_hides_private_and_refuses_unknown_paths(self):
        self.put({"personal/orders.md": card("Mine", depends_on=[API])})
        session = Session(self.lib)
        report = graph.impact(session, API)
        self.assertEqual((report["affected"], report["affected_private"]), ([], 1))
        self.assertNotIn("personal/", json.dumps(report))
        for path in ("personal/orders.md", "nope.md", "../secret.md", "/etc/passwd"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Unknown card"):
                graph.impact(session, path)
        self.assertEqual(graph.impact(session, "personal/orders.md", True)["target"], "personal/orders.md")


if __name__ == "__main__":
    unittest.main()
