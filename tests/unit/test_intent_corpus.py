"""F05 measurement: adversarial/paraphrase intent-classification corpus.

This is a measurement gate, not a classifier change. It pins the currently
measured accuracy of `resolve_turn_intent` and `WorkClass.of` over a frozen
corpus so any classifier edit must either improve the measured result or
explicitly justify a corpus revision (new file, not silent mutation).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from athena.service.work_classification import WorkClass
from athena.turn_intent import resolve_turn_intent

CORPUS = json.loads(
    (Path(__file__).parents[1] / "corpora" / "intent_classification_v1.json").read_text()
)


# F05 measured result at corpus freeze: 5/10 intent mismatches, 0/10 work-class
# mismatches. Each measured gap is xfail (strict) until the classifier changes;
# a fix must remove the marker, and a passing marked case then fails the suite.
MEASURED_INTENT_MISMATCHES = {
    "paraphrase-fix-1",
    "negation-read-only",
    "quoted-mutation",
    "broad-refactor",
    "observation-file",
}


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda c: c["id"])
def test_intent_classification_measured(case):
    work_class = WorkClass.of(case["objective"]).value
    intent = resolve_turn_intent(case["objective"]).kind
    assert work_class == case["expected_work_class"], (
        f"{case['id']}: work class {work_class!r} != expected {case['expected_work_class']!r}"
    )
    if case["id"] in MEASURED_INTENT_MISMATCHES:
        assert intent != case["expected_intent"], (
            f"{case['id']}: measured mismatch is now fixed; remove it from "
            "MEASURED_INTENT_MISMATCHES so the corpus gate requires the new result"
        )
        pytest.xfail(f"{case['id']}: measured F05 intent gap ({intent!r})")
    assert intent == case["expected_intent"], (
        f"{case['id']}: intent {intent!r} != expected {case['expected_intent']!r}"
    )
