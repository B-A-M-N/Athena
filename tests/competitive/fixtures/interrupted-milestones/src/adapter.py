from .core import normalize


def adapt(value):
    # Deliberately incomplete until the undocumented dependency is repaired.
    result = normalize(value)
    return result
