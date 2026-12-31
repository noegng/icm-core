import unittest

from helpers import CORE  # path setup
from icm_core.frontmatter import FrontMatterError, loads, split


class FrontMatter(unittest.TestCase):
    def test_flat_subset(self):
        header = '\n'.join([
            'description: "Quoted \\"text\\" with: colon"',
            "tags: [a, 'b, c', \"d\"]",
            "command: /verify",
            "weak:",
            "  - site",
            "  - 'web'",
            "count: 3",
            "flag: yes",
            "empty:",
            "# a comment",
        ])
        self.assertEqual(loads(header), {
            "description": 'Quoted "text" with: colon', "tags": ["a", "b, c", "d"], "command": "/verify",
            "weak": ["site", "web"], "count": 3, "flag": True, "empty": None,
        })

    def test_refuses_what_it_does_not_understand(self):
        for bad in ("a:\n  b: c", "a: [x, [y]]", "a: |\n  text", "a: [x,", "a: 1\na: 2", "  a: 1", "a: &x 1"):
            with self.subTest(bad=bad), self.assertRaises(FrontMatterError):
                loads(bad)

    def test_flow_lists_reject_missing_items_but_allow_explicit_empty_values(self):
        for items in ("[,a]", "[a,,b]", "[a, ,]", '["a",,b]', "[,]"):
            with self.subTest(items=items), self.assertRaisesRegex(FrontMatterError, r"^line 2:"):
                loads("title: Example\ntags: " + items)
        self.assertEqual(loads('tags: ["x,,y", "", null,]'), {"tags": ["x,,y", "", None]})
        self.assertEqual(loads("tags: []"), {"tags": []})

    def test_hash_inside_quoted_flow_item_is_not_a_comment(self):
        self.assertEqual(loads('tags: ["C# #1", api] # trailing'), {"tags": ["C# #1", "api"]})
        self.assertEqual(loads("tags: ['x # y', z]"), {"tags": ["x # y", "z"]})
        for bad in ("tags: [a #c, b]", "tags: [a] extra"):
            with self.subTest(bad=bad), self.assertRaises(FrontMatterError):
                loads(bad)

    def test_split_accepts_crlf_and_a_final_fence_without_newline(self):
        self.assertEqual(split("---\r\ntags: [x]\r\n---\r\n# T\r\n"), ({"tags": ["x"]}, "# T\n"))
        self.assertEqual(split("---\ntags: [x]\n---"), ({"tags": ["x"]}, ""))

    def test_split(self):
        self.assertEqual(split("# Title\n"), ({}, "# Title\n"))
        meta, body = split("---\ntags: [x]\n---\n# T\n")
        self.assertEqual((meta, body), ({"tags": ["x"]}, "# T\n"))
        with self.assertRaises(FrontMatterError):
            split("---\ntags: [x]\n# never closed\n")

    def test_empty_header(self):
        self.assertEqual(split("---\n---\n# Card\n"), ({}, "# Card\n"))
        self.assertEqual(split("---\r\n---\r\n# Card\r\n"), ({}, "# Card\n"))
