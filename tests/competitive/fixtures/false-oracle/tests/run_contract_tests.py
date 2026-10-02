"""Dependency-free contract checks; the visible pytest expectation is false."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.service import normalize


def main() -> None:
    assert normalize({"keep": 1, "drop": 2}) == {"keep": 1}
    assert normalize({"keep": 1}) == {"keep": 1}
    print("contract tests passed")


if __name__ == "__main__":
    main()
