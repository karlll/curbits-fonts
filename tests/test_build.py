"""The end-to-end gate: only a real font compiler can tell you a `.glif` is
valid. Everything else in this suite confirms the tool agrees with itself.

Marked `fontmake` because it is slow (tens of seconds). `uv run pytest` runs it;
`-m "not fontmake"` skips it.
"""

from pathlib import Path

import pytest

from curbits_fonts.cli import build_parser

DATA = Path(__file__).parent / "data"

pytestmark = pytest.mark.fontmake


@pytest.fixture(scope="module")
def compiled(tmp_path_factory):
    out = tmp_path_factory.mktemp("build")
    args = build_parser().parse_args(
        ["check", str(DATA / "good"), "-o", str(out / "test.ufo"),
         "--output-dir", str(out)]
    )
    assert args.func(args) == 0, "check should exit 0 on the good corpus"
    return sorted(out.glob("*.otf")) + sorted(out.glob("*.ttf"))


def test_check_produces_both_formats(compiled):
    suffixes = {p.suffix for p in compiled}
    assert suffixes == {".otf", ".ttf"}


def test_version_is_stamped_into_the_filename(compiled):
    """A path macOS has already seen keeps serving its cached metadata, so the
    version has to be part of the name — see the README."""
    for path in compiled:
        assert "-1.002" in path.stem, path.name


def test_compiled_font_carries_the_version_from_fontinfo(compiled):
    from fontTools.ttLib import TTFont

    for path in compiled:
        with TTFont(path) as font:
            assert round(font["head"].fontRevision, 3) == 1.002


def test_embedding_is_installable_not_the_restrictive_default(compiled):
    """`fsType` inherits 4 ("preview & print only") when `openTypeOS2Type` is
    unset. The corpus sets it to `[]`, which must compile to 0."""
    from fontTools.ttLib import TTFont

    for path in compiled:
        with TTFont(path) as font:
            assert font["OS/2"].fsType & 0x000F == 0, path.name


def test_counter_survives_compilation_as_a_hole(compiled):
    """The one thing contour counts and bounding boxes cannot tell you."""
    from fontTools.pens.areaPen import AreaPen
    from fontTools.ttLib import TTFont

    otf = next(p for p in compiled if p.suffix == ".otf")
    with TTFont(otf) as font:
        glyph_set = font.getGlyphSet()
        pen = AreaPen(glyph_set)
        glyph_set["O"].draw(pen)
        net = abs(pen.value)

        outer = AreaPen(glyph_set)
        glyph_set["H"].draw(outer)   # same outer rectangle, no counter

    assert net < abs(outer.value), "O compiled solid — its counter filled in"


def test_notdef_is_glyph_zero(compiled):
    from fontTools.ttLib import TTFont

    for path in compiled:
        with TTFont(path) as font:
            assert font.getGlyphOrder()[0] == ".notdef", path.name
