def test_requested_contract():
    from src.service import normalize

    assert normalize({"keep": 1, "drop": 2}) == {"keep": 1, "drop": 2}
