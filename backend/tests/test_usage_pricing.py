"""Acceptance test for credit pricing.

Validates that compute_credits() produces the expected credits for every model
in MODEL_PRICING against hand-calculated values. Catches:
  - Accidental edits to MODEL_PRICING (e.g. price typos).
  - Regressions in the credits formula.
  - Drift between the pricing table and the published rate card.

Run as:
    python -m unittest backend/tests/test_usage_pricing.py
or:
    pytest backend/tests/test_usage_pricing.py

Each model is tested against a fixed (input_tokens, output_tokens) pair where
the expected credits were computed by hand:
    credits = (in_tok * in_price + out_tok * out_price) / 1e6 * 1000
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.usage_tracker import (  # noqa: E402
    MODEL_PRICING,
    CREDITS_PER_DOLLAR,
    compute_credits,
)


# (model, input_tokens, output_tokens, expected_credits)
# Expected = (in_tok * in_$ + out_tok * out_$) / 1_000_000 * 1000
EXPECTED_CASES: list[tuple[str, int, int, float]] = [
    # 1000 input, 1000 output
    ("deepseek/deepseek-v3.2", 1_000_000, 1_000_000, (0.25 + 0.38) * 1000),
    # Price updated in MODEL_PRICING to (1.521, 3.042); expectation was stale.
    ("deepseek/deepseek-v4-pro", 1_000_000, 1_000_000, (1.521 + 3.042) * 1000),
    ("anthropic/claude-sonnet-5", 1_000_000, 1_000_000, (2.0 + 10.0) * 1000),
    ("anthropic/claude-opus-4-6", 1_000_000, 1_000_000, (6.0 + 30.0) * 1000),
    ("google/gemini-3-flash-preview", 1_000_000, 1_000_000, (0.50 + 3.00) * 1000),
    ("moonshotai/kimi-k2", 1_000_000, 1_000_000, (0.75 + 3.50) * 1000),
    # Realistic small-call sizes to confirm precision at low end
    ("anthropic/claude-sonnet-5", 5_000, 1_500, (5_000 * 2.0 + 1_500 * 10.0) / 1e6 * 1000),
    ("deepseek/deepseek-v3.2", 12_000, 4_000, (12_000 * 0.25 + 4_000 * 0.38) / 1e6 * 1000),
    ("moonshotai/kimi-k2", 8_000, 2_400, (8_000 * 0.75 + 2_400 * 3.50) / 1e6 * 1000),
    # Nano Banana image model — billed per token like everything else.
    ("google/gemini-2.5-flash-image", 1_000_000, 1_000_000, (0.30 + 30.0) * 1000),
    # One image ≈ 1290 output tokens → ~38.7 credits (~$0.039).
    ("google/gemini-2.5-flash-image", 0, 1_290, (1_290 * 30.0) / 1e6 * 1000),
]


class TestPricingAcceptance(unittest.TestCase):
    def test_credits_per_dollar_constant(self):
        self.assertEqual(CREDITS_PER_DOLLAR, 1000, "1000 credits = $1 is the pricing contract")

    def test_every_model_has_pricing_entry(self):
        # Sanity: catch additions/removals
        required = {
            "deepseek/deepseek-v3.2",
            "deepseek/deepseek-v4-pro",
            "anthropic/claude-sonnet-5",
            "anthropic/claude-opus-4-6",
            "google/gemini-3-flash-preview",
            "moonshotai/kimi-k2",
            "google/gemini-2.5-flash-image",
        }
        missing = required - set(MODEL_PRICING.keys())
        self.assertFalse(missing, f"Missing pricing for: {missing}")

    def test_expected_credit_values(self):
        for model, in_tok, out_tok, expected in EXPECTED_CASES:
            with self.subTest(model=model, in_tok=in_tok, out_tok=out_tok):
                got = compute_credits(model, in_tok, out_tok)
                self.assertAlmostEqual(
                    got, expected, places=4,
                    msg=f"{model} {in_tok}in/{out_tok}out → got {got}, expected {expected}",
                )

    def test_unknown_model_falls_back_to_sonnet(self):
        # Unknown models should default to Sonnet pricing (2.0/10.0) and log
        # a warning. We only assert the numeric outcome here.
        got = compute_credits("nonexistent/model-xyz", 1_000_000, 1_000_000)
        self.assertAlmostEqual(got, (2.0 + 10.0) * 1000, places=4)


if __name__ == "__main__":
    unittest.main()
