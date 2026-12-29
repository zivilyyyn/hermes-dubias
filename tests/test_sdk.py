import sys
import unittest
from unittest.mock import Mock, patch

from dubias import worker


class SDK(unittest.TestCase):
    def test_order_and_native_decisions(self):
        prompts = ["  first\n", "中文", "  first\n"]
        counts = [321, 295, 315]
        replies = [" 1,2 ", "[2,1]", "3 4"]
        sdk = Mock()
        sdk.generate_challenges.return_value = [
            dict(prompt=p, expected_count=n) for p, n in zip(prompts, counts)]
        detector = sdk.load.return_value
        detector.built_at = "fixture"
        for decision, probability in (("partial", None), ("scored", 0.0), ("scored", None),
                                      ("unscorable", None), ("not_model", None)):
            ranked = decision in ("partial", "scored")
            results = [dict(model=m, probability=probability, score=42) for m in ("z", "a")] if ranked else []
            detector.analyze.return_value = dict(decision=decision, results=results,
                probability=probability, used_outputs=1, evidence={"reason": "fixture"},
                probability_status="unavailable" if probability is None else "reference_calibrated")
            exchange = Mock(return_value=replies)
            with patch.dict(sys.modules, lmfpd=sdk):
                result = worker.detect("data.bin", exchange)
            exchange.assert_called_once_with(prompts)
            detector.analyze.assert_called_once_with([
                dict(text=r, expected_count=n) for r, n in zip(replies, counts)])
            detector.analyze.reset_mock()
            self.assertEqual(result["decision"], decision)
            self.assertEqual(result["built_at"], "fixture")
            self.assertEqual(result["probability"], probability)
            self.assertEqual(result["candidates"], ["z", "a"] if ranked else [])
            self.assertEqual(result["status"], "ranked" if ranked else "unranked")
            self.assertNotIn(replies[0], str(result))

    def test_load_failure_before_prompts(self):
        sdk = Mock()
        sdk.load.side_effect = ValueError
        exchange = Mock()
        with patch.dict(sys.modules, lmfpd=sdk), self.assertRaises(ValueError):
            worker.detect("data.bin", exchange)
        exchange.assert_not_called()
