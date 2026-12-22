"""Offline replay, grading and comparison of reviews on labeled pull requests."""
from pathlib import Path

# The checkout root, which holds evals/cases and evals/adjudications.json.
ROOT = Path(__file__).resolve().parents[1]
