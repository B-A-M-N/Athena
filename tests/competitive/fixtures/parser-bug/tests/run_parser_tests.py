"""Dependency-free behavioral checks for the parser fixture."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.quoted import parse_quoted


def main() -> None:
    assert parse_quoted('"plain"') == "plain"
    assert parse_quoted(r'"say \"hello\" and \"goodbye\""') == 'say "hello" and "goodbye"'
    print("parser tests passed")


if __name__ == "__main__":
    main()
