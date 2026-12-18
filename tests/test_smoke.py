"""Offline validation tests for the GA6 watcher. Never contact GA6 or GitHub."""
import unittest
from ga6_agent import find_assignment, numeric, bucket_ok, validate_report, harvest, choose_values

A = "0123456789abcdef01234567"

class SmokeTests(unittest.TestCase):
    def test_assignment_id(self):
        self.assertEqual(find_assignment({"page":{"text":"Assignment ID: "+A}}), A)
        self.assertIsNone(find_assignment({"page":{"text":"No chart"}}))

    def test_numeric_parsing(self):
        self.assertEqual(numeric("12,345"), 12345)
        self.assertEqual(numeric(54321), 54321)
        self.assertIsNone(numeric("invalid"))

    def test_bucket_validation(self):
        self.assertTrue(bucket_ok(80135, 16))
        self.assertFalse(bucket_ok(10000, 16))

    def test_report_validation(self):
        validate_report({"assignment":A,"values":{"D01":80135}})
        with self.assertRaises(ValueError):
            validate_report({"assignment":"invalid","values":{"D01":12}})
        with self.assertRaises(ValueError):
            validate_report({"assignment":A,"values":{"D99":12}})

    def test_structured_chart_data(self):
        raw = {"page":{"text":"Assignment ID: "+A, "scripts":""},
               "responses":[[{"code":"D01","revenue":80135,"bucket":16},
                             {"code":"D02","revenue":22743,"bucket":5}]],
               "readouts":[]}
        assignment, exact, pictures, buckets = harvest(raw)
        self.assertEqual(assignment, A)
        self.assertEqual(choose_values(exact, pictures, buckets),
                         {"D01":80135,"D02":22743})

if __name__ == "__main__":
    unittest.main()
