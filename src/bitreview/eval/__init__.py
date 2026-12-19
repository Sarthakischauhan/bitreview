"""Offline replay, grading and comparison of reviews on labeled pull requests."""
from pathlib import Path

# The checkout root, which holds eval/cases and eval/adjudications.json.
ROOT = Path(__file__).resolve().parents[3]
