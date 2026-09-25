def normalize(value):
    return dict(value)


def publish(history, value):
    history.append(normalize({"source": "provider", **value}))


class ProviderHistory:
    """Duplicate authority intentionally present before repair."""

    def __init__(self):
        self.events = []
