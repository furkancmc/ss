import unittest
from unittest.mock import patch

from ip2_dataset.src import rag_backend as rag


class EvaluationTests(unittest.TestCase):
    def test_special_article_identity(self):
        article = "KANUN:657:ISLENEMEYEN:KHK_351:GECICI_MADDE:1"
        self.assertEqual(rag.article(article + ":FIKRA:2:BENT:A"), article)
        self.assertNotEqual(rag.article("KANUN:657:EK_MADDE:1"), "KANUN:657:MADDE:1")

    def test_partial_multi_article_match_and_separate_abstention_denominator(self):
        rows = [
            {"category": "multi_hop", "question": "a", "gold_node_ids": [
                "KANUN:1:MADDE:1:FIKRA:3", "KANUN:1:EK_MADDE:2"]},
            {"category": "single_article", "question": "b", "gold_node_ids": ["KANUN:1:MADDE:3"]},
            {"category": "abstention", "question": "c", "gold_node_ids": [], "must_abstain": True},
        ]
        result = {"chunks": [{"node_id": "KANUN:1:MADDE:8"}, {"node_id": "KANUN:1:MADDE:1:BENT:A"}],
                  "answer": {"abstained": True}}
        with patch.object(rag, "query", return_value=result):
            scores = rag.measurements(rows, rag.Options("graph", 2, "", "", False))
        self.assertEqual(scores["total"], {"hit": .5, "mrr": .25, "recall": .25,
                                            "any": 1, "all": 0, "abstention": 1})
        self.assertEqual(scores["abstention"], {"abstention": 1})
