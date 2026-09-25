"""Event contract fixture with duplicated caller/provider normalization."""


def normalize(value):
    return dict(value)


class EventHistory:
    def __init__(self):
        self.events = []

    def append(self, value):
        self.events.append(normalize(value))
