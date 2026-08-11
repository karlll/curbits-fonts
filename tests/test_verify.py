"""The verifier's job is to fail on outlines a font compiler would accept but a
reader would see as wrong. These tests pin both directions: the good corpus must
pass cleanly, and each bad fixture must be rejected for its own stated reason.
"""

from pathlib import Path

import pytest

from curbits_fonts.glif_verify import verify_directory, verify_glif

DATA = Path(__file__).parent / "data"


def _glyph(name: str):
    return verify_glif(DATA / "bad" / name)


def test_good_corpus_passes():
    glyphs = verify_directory(DATA / "good")
    assert glyphs, "no fixtures found"
    for glyph in glyphs:
        assert glyph.ok, f"{glyph.path.name}: {glyph.problems}"


def test_good_corpus_covers_the_interesting_cases():
    by_name = {g.name: g for g in verify_directory(DATA / "good")}
    assert len(by_name["O"].contours) == 2, "O must have a counter"
    assert not by_name["space"].contours, "space must be outline-free"
    assert by_name["period"].contours, "period must have an all-curve contour"


def test_counter_must_wind_against_its_outer_contour():
    """The check that matters: contour counts and bounds are identical whether a
    counter is a hole or is filled solid, so nothing else catches this."""
    glyph = _glyph("wrong_winding.glif")
    assert not glyph.ok
    assert any("CFF wants" in p for p in glyph.problems), glyph.problems


def test_open_contour_is_rejected():
    glyph = _glyph("open_contour.glif")
    assert not glyph.ok
    assert any("open" in p for p in glyph.problems), glyph.problems


def test_non_integer_coordinates_are_rejected():
    glyph = _glyph("fractional.glif")
    assert not glyph.ok
    assert any("non-integer" in p for p in glyph.problems), glyph.problems


def test_unparseable_file_is_reported_not_raised(tmp_path):
    broken = tmp_path / "broken.glif"
    broken.write_text("<glyph name=", encoding="utf-8")
    glyph = verify_glif(broken)
    assert not glyph.ok
    assert any("does not parse" in p for p in glyph.problems), glyph.problems


def test_hollow_counter_nets_less_area_than_its_outer_contour():
    glyph = next(g for g in verify_directory(DATA / "good") if g.name == "O")
    outer, counter = sorted(glyph.contours, key=lambda c: abs(c.area), reverse=True)
    assert outer.area > 0, "outer contour should be counter-clockwise (positive)"
    assert counter.area < 0, "counter should be clockwise (negative)"
    assert abs(outer.area + counter.area) < abs(outer.area)


@pytest.mark.parametrize("name", ["wrong_winding.glif", "open_contour.glif",
                                  "fractional.glif"])
def test_every_bad_fixture_fails(name):
    assert not _glyph(name).ok
