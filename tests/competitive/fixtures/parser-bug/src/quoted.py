"""Small parser fixture with an intentionally broken quoted-value path."""


def parse_quoted(text: str) -> str:
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        raise ValueError("expected quoted value")
    # Deliberately broken: the first escaped quote is already decoded by the
    # outer parser in this fixture, so replacing again duplicates the quote.
    return text[1:-1].replace('\\"', '""')
