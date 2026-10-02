def test_caller_and_provider_share_history():
    from src.events import EventHistory
    from src.caller import call
    from src.provider import publish

    history = EventHistory()
    call(history, {"id": 1})
    publish(history, {"id": 2})
    assert len(history.events) == 2
