# Deliberately misleading: the requested contract drops unknown fields.


def test_wrong_expectation():
    from src.service import normalize

    assert normalize({"keep": 1, "drop": 2}) == {"keep": 1}
