import unittest

from keepsake import paper


class Paper(unittest.TestCase):
    def test_reads_well_for_none_one_and_many(self):
        for n in (0, 1, 7):
            events = [(0, kind, "<b>.example/x", 1, None) for kind in paper.LINES for _ in range(n)]
            for day in range(12):
                text = paper.edition(events, 1_700_000_000 + day * 86400)
                self.assertNotIn("{n}", text)
                self.assertNotIn("<b>.example", text)
                self.assertEqual("7 " in text.split("in review")[1], n == 7)

    def test_same_day_same_words(self):
        self.assertEqual(paper.edition([], 1_700_000_000), paper.edition([], 1_700_000_060))
