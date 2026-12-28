"""E5 intent matching, negative anchors and the second-stage menu (needs the E5 extra and model)."""

import os

from helpers import LibraryCase
from test_intents import FLAKY, INTENTS, add_front


class E5Intents(LibraryCase):
    index = False

    def setUp(self):
        from icm_core import backends
        # Resolve the real model before the temporary HOME hides the default cache.
        model, tokens = str(backends.model_dir()), str(backends.tokens_dir())
        super().setUp()
        for name, value in (("ICM_MODEL_DIR", model), ("ICM_TOKENS_DIR", tokens)):
            if value:
                os.environ[name] = value
        add_front(self.lib / FLAKY, INTENTS)

    def route(self, query, anchors=True):
        from icm_core.app import Session
        if not anchors:
            path = self.lib / "icm.toml"
            path.write_text("[intents]\ndefault_anchors = false\n\n" + path.read_text(encoding="utf-8")
                            .replace("version = 1\n", ""), encoding="utf-8")
        session = Session(self.lib, backend="e5")
        session.index()
        return session.route(query)

    def test_paraphrase_routes_through_an_intent(self):
        result = self.route("our build turns red randomly, then green on rerun")
        self.assertEqual(result["backend"], "e5")
        self.assertEqual([(s["id"], s.get("via")) for s in result["selection"]], [(FLAKY + "#0", "intent")])

    def test_chit_chat_is_vetoed(self):
        for query in ("tell me a joke about computers", "what is the weather like today"):
            with self.subTest(query=query):
                self.assertEqual(self.route(query)["selection"], [])

    def test_anchors_are_indexed_and_refreshed(self):
        from contextlib import closing

        from icm_core import store
        from icm_core.app import Session
        self.route("x")
        session = Session(self.lib, backend="e5")
        with closing(store.connect(session.index_path, read_only=True)) as db:
            count = db.execute("SELECT count(*) FROM anchors").fetchone()[0]
            self.assertEqual(count, len(session.profile.anchors))
            self.assertFalse(session.freshness(db)["anchors_late"])


class SemanticSelectionIsKept(LibraryCase):
    """A solo E5 choice without label words is final: intents and the second stage never replace it."""

    index = False

    def test_solo_choice_is_not_overridden(self):
        import numpy as np

        from icm_core import store
        from icm_core.engine import Router
        from icm_core.profile import Profile

        def encode(text):  # deterministic stand-in: "zebra" texts point one way, the rest another
            v = np.array([1.0, 0.0, 0.0] if "zebra" in text or "Pagination" in text else [0.0, 1.0, 0.0],
                         dtype=np.float32)
            return v / np.linalg.norm(v)

        add_front(self.lib / FLAKY, 'intents:\n  - "zebra crossing"\n')
        log = []

        class Stage:
            def choose(self, query, candidates):
                log.append(query)
                return candidates[0]["id"], "chosen"

        profile = Profile()
        with store.connect(self.tmp / "state" / "index.sqlite") as db:
            store.refresh(self.lib, db, encode, "e5", write_catalogs=False, anchors=())
            result = Router(db, encode, profile, fallback=Stage()).route("qqq zebra", 2000, len, exclude=())
        self.assertEqual([s["id"] for s in result["selection"]], ["development/api.md#1"])
        self.assertNotIn("via", result["selection"][0])
        self.assertEqual(log, [])


class CrossEncoderScores(LibraryCase):
    index = False

    def test_non_finite_or_extreme_logits(self):
        import numpy as np

        from icm_core.fallback import CrossEncoderStage

        stage = CrossEncoderStage.__new__(CrossEncoderStage)
        stage._np, stage.min_score, stage.margin = np, 0.5, 0.1

        class Enc:
            ids = attention_mask = type_ids = [1]

        class Tok:
            def encode(self, *args):
                return Enc()

        class Sess:
            def __init__(self, values):
                self.values = iter(values)

            def get_inputs(self):
                return []

            def run(self, *args):
                return [np.array([[next(self.values)]], dtype=np.float32)]

        stage.tok = Tok()
        candidates = [{"id": k, "title": k, "heading": "", "description": "", "body": ""} for k in ("a", "b")]
        stage.session = Sess([float("nan"), -1000.0])
        self.assertEqual(stage.choose("q", candidates), (None, "error"))
        stage.session = Sess([8.0, -1000.0])
        self.assertEqual(stage.choose("q", candidates), ("a", "chosen"))
