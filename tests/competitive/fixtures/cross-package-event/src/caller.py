from .events import EventHistory


def call(history: EventHistory, value):
    history.append({"source": "caller", **value})
