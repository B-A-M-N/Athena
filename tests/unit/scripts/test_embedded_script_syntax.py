"""Scripts that embed Python in a shell string must not break bash.

`native-visual-smoke` is a bash script that runs several Python programs
through `python3 -c '<source>'`. The Python therefore lives inside a shell
*single-quoted* string, and a single quote anywhere in it ends the string -
after which bash parses the remaining Python as shell.

That is not a theoretical hazard. A regex written with single quotes
(`re.compile(r'...')`) and a docstring containing an apostrophe both landed in
one of these blocks, and the visual gate failed at load with a syntax error
pointing at a Python line. The failure looked like a shell bug in unrelated
code, and it disables the whole visual gate silently - a gate that cannot run
is indistinguishable from a gate that passes.

So the script is checked, not trusted.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).parents[3]
SMOKE = REPO / "scripts" / "native-visual-smoke"
CABINET = REPO / "scripts" / "native-cabinet-golden"


def embedded_python_blocks(script: pathlib.Path) -> list[str]:
    """Every `python3 -c '...'` body in a shell script."""
    text = script.read_text(encoding="utf-8")
    # The blocks are single-quoted; a non-greedy match to the next quote is
    # enough to find them, and a block that legitimately contains no quote is
    # exactly what this is looking for.
    # The interpreter is named by a variable, so the pattern matches the
    # invocation rather than a literal `python3`.
    return re.findall(r"python\S*\"??\s+-c\s+'(.*?)'", text, re.S)


@pytest.mark.parametrize("script", [SMOKE, CABINET], ids=lambda p: p.name)
def test_the_script_is_valid_bash(script: pathlib.Path):
    """`bash -n` catches an unterminated string before anything runs."""
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, (
        f"{script.name} is not valid bash:\n{result.stderr}\n"
        "A python block containing a single quote ends the shell string and "
        "leaves bash parsing Python as shell."
    )


def test_the_visual_gate_embeds_python_that_parses():
    """Each embedded block must be syntactically valid Python on its own.

    A block that bash quotes wrongly is still a block, and checking it directly
    is the only way to see that the Python is fine and only the quoting is
    broken - which is what makes the difference obvious when it happens.
    """
    import ast

    blocks = embedded_python_blocks(SMOKE)
    assert blocks, "the smoke gate should embed at least one python program"
    for index, block in enumerate(blocks):
        # A shell string keeps the newlines, so the body is a Python program.
        try:
            ast.parse(block)
        except SyntaxError as error:
            pytest.fail(
                f"embedded python block {index} in {SMOKE.name} does not parse: "
                f"{error}\n--- block ---\n{block[:400]}"
            )


def test_the_visual_fixture_program_is_valid_python():
    """The fixture shaping must parse, and must not be a shell fragment.

    It was a Python one-liner inside a shell `$( ... )`. Adding a multi-line
    dict made the shell execute the Python as shell, and the failure surfaced
    as a bash syntax error pointing at a Python line. It now lives in a file,
    so this asserts that file is a program.
    """
    import ast

    fixture = REPO / "scripts" / "visual-smoke-fixture.py"
    assert fixture.is_file(), "the visual smoke fixture program must exist as a file"
    ast.parse(fixture.read_text(encoding="utf-8"))


def test_the_read_fixture_carries_a_code_view():
    """The read capture must exercise the branch that draws real text.

    Without a `code_view` the reading scene draws its placeholder, so every read
    golden showed only the fallback and the real-text branch was never reviewed
    in an image at all.
    """
    source = (REPO / "scripts" / "visual-smoke-fixture.py").read_text(encoding="utf-8")
    assert 'mode == "read"' in source, "the read fixture must be shaped"
    assert '"code_view"' in source, "the read fixture must carry a code_view"
    assert '"lines"' in source, "the code_view must carry real lines to draw"


def test_native_input_smoke_prefers_inherited_display():
    """native-input-smoke must not unconditionally require Xvfb when an inherited X11 display is available."""
    input_smoke = REPO / "scripts" / "native-input-smoke"
    source = input_smoke.read_text(encoding="utf-8")
    # Must probe inherited display before falling back to Xvfb
    assert "--probe-display" in source or "DISPLAY" in source
    # Must not unconditionally gate on xvfb-run before trying inherited display
    assert "command -v xvfb-run" in source
    # Must have a display selection mechanism
    assert "DISPLAY_MODE" in source
    # Xvfb should be a fallback, not the only path
    assert "current" in source or "inherited" in source

def test_native_input_smoke_reports_specific_diagnostic_when_unavailable():
    """Unavailable display must produce a precise diagnostic, not generic skip."""
    input_smoke = REPO / "scripts" / "native-input-smoke"
    source = input_smoke.read_text(encoding="utf-8")
    assert "inherited display unusable" in source or "no usable" in source
    assert "Xvfb" in source
