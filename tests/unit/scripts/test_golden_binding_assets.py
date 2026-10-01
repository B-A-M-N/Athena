"""Golden-image bindings must cover every input that can change a pixel.

The source-binding scripts derived their revision from Rust modules alone. A
pixel-affecting asset outside the module set - concretely `chassis_noise.ppm`,
which is `include_bytes!`'d and supplies the graphite grain over the whole
enclosure - could therefore change without invalidating the recorded approval.
The approval stayed valid while every approved pixel moved, which is the exact
combination the binding exists to prevent.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import pathlib
import re
import shutil
import tempfile

import pytest

REPO = pathlib.Path(__file__).parents[3]
BINDING = REPO / "scripts" / "cabinet-golden-binding"
SMOKE = REPO / "scripts" / "native-visual-smoke"

ASSET = "native/assets/athenabox/chassis_noise.ppm"


def _load(path: pathlib.Path):
    loader = importlib.machinery.SourceFileLoader(path.stem, str(path))
    spec = importlib.util.spec_from_loader(path.stem, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def binding():
    return _load(BINDING)


def test_the_embedded_texture_is_bound(binding):
    """The graphite texture must be part of the revision."""
    assert (REPO / ASSET).is_file(), "the fixture asset must exist"
    files = binding.renderer_files(REPO)
    assert ASSET in files, (
        f"{ASSET} supplies the enclosure grain but is not bound to the golden "
        f"approval; bound inputs are {files}"
    )


def test_assets_are_derived_from_include_bytes(binding):
    """The set must come from the sources, not from a hand-written list.

    A list rots. The module set is derived from the drawing primitives for
    exactly this reason, and the assets must be derived the same way - from the
    `include_bytes!` calls themselves - so an asset added later is covered the
    day it is written.
    """
    assets = binding.embedded_assets(REPO)
    assert ASSET in assets
    # Every derived asset must actually exist.
    for relative in assets:
        assert (REPO / relative).is_file(), f"{relative} was derived but is missing"


def test_changing_the_texture_changes_the_revision(binding):
    """Editing the asset must invalidate the recorded approval.

    This is the property the whole mechanism rests on. The revision is a digest
    of the bound inputs, so an asset edit has to move it; if it does not, the
    approval survives a full-surface appearance change.
    """
    before = binding.renderer_revision(REPO)
    with tempfile.TemporaryDirectory() as tmp:
        # Work on a copy so the real texture is never modified.
        copy_root = pathlib.Path(tmp) / "repo"
        copy_root.mkdir()
        shutil.copytree(REPO / "native", copy_root / "native")
        after_copy = binding.renderer_revision(copy_root)
        assert after_copy == before, "copying must not change the revision"

        asset = copy_root / ASSET
        asset.write_bytes(asset.read_bytes() + b"\x00")
        after_edit = binding.renderer_revision(copy_root)
        assert after_edit != before, (
            "editing a pixel-affecting asset did not change the revision; the "
            "approval would survive an appearance change"
        )


def test_changing_a_drawing_module_changes_the_revision(binding):
    """The original guarantee must still hold."""
    before = binding.renderer_revision(REPO)
    with tempfile.TemporaryDirectory() as tmp:
        copy_root = pathlib.Path(tmp) / "repo"
        copy_root.mkdir()
        shutil.copytree(REPO / "native", copy_root / "native")
        module = copy_root / "native" / "src" / "render" / "chassis.rs"
        module.write_text(module.read_text() + "\n// a comment\n", encoding="utf-8")
        assert binding.renderer_revision(copy_root) != before


def test_the_smoke_gate_derives_assets_too():
    """Both bindings had the same gap, so both must close it.

    The OI visual smoke and the cabinet golden are separate gates with separate
    scripts. Fixing only one leaves the other accepting a stale approval.
    """
    text = SMOKE.read_text(encoding="utf-8")
    assert "include_bytes" in text, (
        "native-visual-smoke does not derive embedded assets; an asset change "
        "would leave the OI golden approval valid"
    )
    assert re.search(r"embedded_assets\(\)", text), (
        "native-visual-smoke must fold the assets into renderer_files()"
    )
