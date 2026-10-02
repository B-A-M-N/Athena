def test_reuse_task():
    from reuse_task import second_task

    assert second_task([{"x": 1}]) == [{"x": 1}]
