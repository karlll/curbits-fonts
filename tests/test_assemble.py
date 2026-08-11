"""Assembly must not alter the glyphs. That byte-for-byte property is what lets
a successful compile be read as evidence about the *exporter's* output rather
than about this tool's re-serialization of it.
"""

import plistlib
from pathlib import Path

import pytest

from curbits_fonts.ufo_assemble import AssembleError, assemble_ufo

DATA = Path(__file__).parent / "data"


@pytest.fixture
def ufo(tmp_path):
    return assemble_ufo(DATA / "good", tmp_path / "out.ufo")


def test_glif_files_are_copied_byte_for_byte(ufo):
    for source in (DATA / "good").glob("*.glif"):
        copied = ufo.ufo_path / "glyphs" / source.name
        assert copied.read_bytes() == source.read_bytes()


def test_contents_plist_maps_glyph_name_to_filename(ufo):
    contents = plistlib.loads((ufo.ufo_path / "glyphs" / "contents.plist").read_bytes())
    assert contents["O"] == "O_.glif"
    assert contents["space"] == "space.glif"


def test_notdef_is_synthesized_and_ordered_first(ufo):
    assert ufo.added_notdef
    assert ufo.glyph_names[0] == ".notdef"
    order = plistlib.loads((ufo.ufo_path / "lib.plist").read_bytes())["public.glyphOrder"]
    assert order[0] == ".notdef"


def test_synthesized_notdef_is_hollow(ufo):
    """A solid black box is a worse missing-glyph marker than a hollow one, and
    the winding is the only thing separating them."""
    from curbits_fonts.glif_verify import verify_glif

    glyph = verify_glif(ufo.ufo_path / "glyphs" / "_notdef.glif")
    assert glyph.ok, glyph.problems
    assert len(glyph.contours) == 2
    assert sum(c.area for c in glyph.contours) < max(abs(c.area) for c in glyph.contours)


def test_ufo_is_a_valid_package(ufo):
    metainfo = plistlib.loads((ufo.ufo_path / "metainfo.plist").read_bytes())
    assert metainfo["formatVersion"] == 3
    layers = plistlib.loads((ufo.ufo_path / "layercontents.plist").read_bytes())
    assert layers == [["public.default", "glyphs"]]
    assert (ufo.ufo_path / "fontinfo.plist").is_file()
    assert ufo.units_per_em == 512


def test_missing_fontinfo_is_an_error(tmp_path):
    source = tmp_path / "glyphs"
    source.mkdir()
    (source / "H_.glif").write_bytes((DATA / "good" / "H_.glif").read_bytes())
    with pytest.raises(AssembleError, match="fontinfo.plist"):
        assemble_ufo(source, tmp_path / "out.ufo")


def test_empty_directory_is_an_error(tmp_path):
    source = tmp_path / "glyphs"
    source.mkdir()
    with pytest.raises(AssembleError, match="no .glif files"):
        assemble_ufo(source, tmp_path / "out.ufo")


def test_two_files_claiming_one_glyph_name_is_an_error(tmp_path):
    source = tmp_path / "glyphs"
    source.mkdir()
    for name in ("a.glif", "b.glif"):
        (source / name).write_bytes((DATA / "good" / "H_.glif").read_bytes())
    (source / "fontinfo.plist").write_bytes((DATA / "good" / "fontinfo.plist").read_bytes())
    with pytest.raises(AssembleError, match="defined by both"):
        assemble_ufo(source, tmp_path / "out.ufo")
