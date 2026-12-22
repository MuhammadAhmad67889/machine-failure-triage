import unittest

from web import band_for, check_run, dispatch, parse_batch, score_run

NORMAL = {"Type": "M", "Air temperature [K]": "298",
          "Process temperature [K]": "310",
          "Rotational speed [rpm]": "1500", "Torque [Nm]": "40",
          "Tool wear [min]": "100"}
RISKY = {"Type": "L", "Air temperature [K]": "300",
         "Process temperature [K]": "307",
         "Rotational speed [rpm]": "1200", "Torque [Nm]": "65",
         "Tool wear [min]": "220"}


class ScoreTests(unittest.TestCase):
    def test_risky_run_scores_above_normal(self):
        self.assertGreater(score_run(RISKY), score_run(NORMAL))
        self.assertEqual(band_for(score_run(RISKY))[0], "Inspect first")
        self.assertEqual(band_for(score_run(NORMAL))[0], "Lower risk")

    def test_out_of_range_is_rejected_plainly(self):
        bad = dict(NORMAL, **{"Torque [Nm]": "999"})
        self.assertIn("Torque", check_run(bad))
        self.assertIsNone(check_run(NORMAL))


class BatchTests(unittest.TestCase):
    def test_batch_ranks_riskiest_first(self):
        ranked, ignored, problem = parse_batch(
            "type,air,process,rpm,torque,wear\n"
            "M,298,310,1500,40,100\nL,300,307,1200,65,220\n")
        self.assertIsNone(problem)
        self.assertEqual(ranked[0][1]["Type"], "L")

    def test_failure_mode_columns_are_ignored_not_scored(self):
        ranked, ignored, problem = parse_batch(
            "type,air,process,rpm,torque,wear,HDF,TWF\n"
            "M,298,310,1500,40,100,1,1\n")
        self.assertIsNone(problem)
        self.assertEqual(ignored, ["HDF", "TWF"])
        self.assertAlmostEqual(ranked[0][0], score_run(NORMAL))

    def test_missing_column_is_named(self):
        _, _, problem = parse_batch("type,air\nM,298\n")
        self.assertIn("Missing columns", problem)


class PageTests(unittest.TestCase):
    def test_home_page_labels_data_synthetic(self):
        status, text = dispatch("GET", "/", {})
        self.assertEqual(status, 200)
        self.assertIn("synthetic", text)
        self.assertIn("not a", text)  # not a calibrated probability

    def test_bad_score_post_is_400(self):
        status, _ = dispatch("POST", "/score", {"type": ["X"]})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
