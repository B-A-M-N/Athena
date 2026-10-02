def test_adapter_contract():
    from src.adapter import adapt

    assert adapt({"value": 2})["adapter"] is True
