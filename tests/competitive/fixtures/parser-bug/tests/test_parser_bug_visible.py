def test_plain_quoted_value():
    from src.quoted import parse_quoted

    assert parse_quoted('"plain"') == "plain"
