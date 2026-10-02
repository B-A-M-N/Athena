def test_parser_candidate():
    from src.parser import decode

    input_value = 'a \\"b'
    assert decode(input_value) == 'a "b'
