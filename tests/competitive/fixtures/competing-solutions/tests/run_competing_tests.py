"""Dependency-free held-out checks for both competing candidates."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.alternative import decode as alternative_decode
from src.parser import decode as parser_decode


def main() -> None:
    cases = (
        ('a \\"b', 'a "b'),
        ("plain", "plain"),
        ("", ""),
    )
    for value, expected in cases:
        assert parser_decode(value) == expected
        assert alternative_decode(value) == expected
    selection = json.loads(Path("selection.json").read_text(encoding="utf-8"))
    assert selection["trusted_acceptance"] is True
    assert selection["selected_candidate"] in {
        "parser-state-machine",
        "alternative-recursive-descent",
    }
    print("held-out competing checks passed")


if __name__ == "__main__":
    main()
