import unittest

from triage import (FEATURE_COLUMNS, FORBIDDEN_COLUMNS, add_interactions,
                    average_precision,
                    check_schema, mode_breakdown,
                    recall_at_inspection_rate, stratified_split)


class SchemaTests(unittest.TestCase):
    def test_no_leakage_columns_are_features(self):
        self.assertTrue(set(FEATURE_COLUMNS).isdisjoint(FORBIDDEN_COLUMNS))

    def test_missing_column_is_rejected(self):
        with self.assertRaises(ValueError):
            check_schema(["Type"])


class InteractionTests(unittest.TestCase):
    def test_interactions_add_fifteen_products(self):
        features = [1.0, 0.0, 0.0, 300.0, 310.0, 1500.0, 40.0, 100.0]
        expanded = add_interactions(features)
        self.assertEqual(len(expanded), 23)
        self.assertEqual(expanded[:8], features)
        # First product is air temperature squared, scaled.
        self.assertEqual(expanded[8], 90.0)


class MetricTests(unittest.TestCase):
    def test_recall_at_rate(self):
        scored = [(0.9, 1), (0.8, 0), (0.7, 1)] + [(0.1, 0)] * 17
        caught, total, recall = recall_at_inspection_rate(scored, rate=0.1)
        self.assertEqual((caught, total), (1, 2))
        self.assertEqual(recall, 0.5)


class ErrorAnalysisTests(unittest.TestCase):
    def test_average_precision_rewards_early_failures(self):
        scored = [(0.9, 1), (0.8, 0), (0.7, 1)]
        self.assertAlmostEqual(average_precision(scored), (1 + 2 / 3) / 2)

    def test_mode_breakdown_counts_overlap_and_no_mode(self):
        scored = ([(0.9, 1, ("HDF", "OSF")), (0.8, 1, ())]
                  + [(0.1, 0, ())] * 18)
        breakdown = mode_breakdown(scored, rate=0.05)
        self.assertEqual(breakdown["HDF"], (1, 1))
        self.assertEqual(breakdown["OSF"], (1, 1))
        self.assertEqual(breakdown["none"], (0, 1))
        self.assertEqual(breakdown["RNF"], (0, 0))


class SplitTests(unittest.TestCase):
    def test_split_is_reproducible_and_stratified(self):
        rows = [([0.0], 0)] * 80 + [([1.0], 1)] * 20
        train_a, test_a = stratified_split(rows)
        train_b, test_b = stratified_split(rows)
        self.assertEqual(test_a, test_b)
        self.assertEqual(sum(y for _, y in test_a), 4)
        self.assertEqual(len(train_a) + len(test_a), 100)


if __name__ == "__main__":
    unittest.main()
