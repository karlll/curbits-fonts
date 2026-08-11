"""Assembles a folder of loose `.glif` files into a valid UFO 3 package.

Curbits' font export writes one `.glif` per glyph plus a shared
`fontinfo.plist` into a folder of the user's choosing — deliberately *not* a
UFO, to keep the app free of package assembly. This is the external step that
turns that pile into something `fontmake` can compile.

The `.glif` files are copied **byte for byte**. Nothing here re-serializes
them, so what fontmake compiles is exactly what the editor wrote — which is the
point of using this as a verification gate.
"""

from __future__ import annotations

import plistlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from fontTools.ufoLib.glifLib import readGlyphFromString

UFO_FORMAT_VERSION = 3
CREATOR = "app.curbits"


class AssembleError(Exception):
    pass


@dataclass
class AssembleResult:
    ufo_path: Path
    glyph_names: list[str]
    added_notdef: bool
    units_per_em: int | None


class _NameOnlyGlyph:
    def __init__(self) -> None:
        self.name: str | None = None
        self.width: float = 0
        self.unicodes: list[int] = []
        self.lib: dict = {}


def _glyph_name(path: Path) -> str:
    glyph = _NameOnlyGlyph()
    try:
        readGlyphFromString(path.read_text(encoding="utf-8"), glyphObject=glyph)
    except Exception as exc:  # noqa: BLE001
        raise AssembleError(f"{path.name}: not a readable GLIF ({exc})") from exc
    if not glyph.name:
        raise AssembleError(f"{path.name}: GLIF has no `name` attribute")
    return glyph.name


def _notdef_glif(units_per_em: int) -> tuple[str, str]:
    """A conventional hollow-box `.notdef`, sized off the em square.

    OpenType requires glyph 0 to be `.notdef`; a font without one compiles but
    substitutes an arbitrary glyph for missing characters.
    """
    width = round(units_per_em * 0.5)
    x0, x1 = round(units_per_em * 0.08), round(units_per_em * 0.42)
    y0, y1 = 0, round(units_per_em * 0.7)
    inset = round(units_per_em * 0.04)

    def contour(a, b, c, d):
        return "\n".join(
            f'      <point x="{x}" y="{y}" type="line"/>' for x, y in (a, b, c, d)
        )

    # Outer counter-clockwise, inner clockwise: a hollow rectangle under the
    # nonzero fill rule.
    outer = contour((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    inner = contour(
        (x0 + inset, y0 + inset), (x0 + inset, y1 - inset),
        (x1 - inset, y1 - inset), (x1 - inset, y0 + inset),
    )
    text = f"""<?xml version="1.0" encoding="UTF-8"?>
<glyph name=".notdef" format="2">
  <advance width="{width}"/>
  <outline>
    <contour>
{outer}
    </contour>
    <contour>
{inner}
    </contour>
  </outline>
</glyph>
"""
    return "_notdef.glif", text


def assemble_ufo(source: Path, output: Path, add_notdef: bool = True,
                 overwrite: bool = True) -> AssembleResult:
    if not source.is_dir():
        raise AssembleError(f"{source} is not a directory")

    glif_paths = sorted(source.glob("*.glif"))
    if not glif_paths:
        raise AssembleError(f"no .glif files in {source}")

    fontinfo = source / "fontinfo.plist"
    if not fontinfo.is_file():
        raise AssembleError(
            f"{source} has no fontinfo.plist — the exporter writes one alongside the glyphs"
        )

    # Glyph name → filename, and a duplicate check. Two files claiming one
    # glyph name would silently drop a glyph.
    contents: dict[str, str] = {}
    for path in glif_paths:
        name = _glyph_name(path)
        if name in contents:
            raise AssembleError(
                f"glyph {name!r} is defined by both {contents[name]} and {path.name}"
            )
        contents[name] = path.name

    if output.exists():
        if not overwrite:
            raise AssembleError(f"{output} already exists")
        shutil.rmtree(output)

    glyphs_dir = output / "glyphs"
    glyphs_dir.mkdir(parents=True)

    with fontinfo.open("rb") as handle:
        info = plistlib.load(handle)
    units_per_em = info.get("unitsPerEm")

    added_notdef = False
    if add_notdef and ".notdef" not in contents:
        if not isinstance(units_per_em, (int, float)):
            raise AssembleError("cannot synthesize .notdef: fontinfo.plist has no unitsPerEm")
        filename, text = _notdef_glif(int(units_per_em))
        (glyphs_dir / filename).write_text(text, encoding="utf-8")
        contents[".notdef"] = filename
        added_notdef = True

    for path in glif_paths:
        shutil.copyfile(path, glyphs_dir / path.name)

    shutil.copyfile(fontinfo, output / "fontinfo.plist")

    _write_plist(output / "metainfo.plist",
                 {"creator": CREATOR, "formatVersion": UFO_FORMAT_VERSION})
    _write_plist(output / "layercontents.plist", [["public.default", "glyphs"]])
    _write_plist(glyphs_dir / "contents.plist", contents)

    # .notdef must be glyph 0; the rest follow in a stable, readable order.
    order = ([".notdef"] if ".notdef" in contents else []) + sorted(
        n for n in contents if n != ".notdef"
    )
    _write_plist(output / "lib.plist", {"public.glyphOrder": order})

    return AssembleResult(
        ufo_path=output,
        glyph_names=order,
        added_notdef=added_notdef,
        units_per_em=int(units_per_em) if isinstance(units_per_em, (int, float)) else None,
    )


def _write_plist(path: Path, value) -> None:
    with path.open("wb") as handle:
        plistlib.dump(value, handle)
