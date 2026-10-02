def test_visible_adapter_contract():
    from src.adapter import adapt

    assert adapt({"value": 4}) == {"value": 4, "source": "adapter"}
