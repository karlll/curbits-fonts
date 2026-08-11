"""CLI for verifying and compiling a folder of exported glyphs into a font.

    curbits-fonts verify   <glif-dir>            # static GLIF checks
    curbits-fonts assemble <glif-dir> -o F.ufo   # loose .glif -> UFO 3 package
    curbits-fonts build    <glif-dir>            # ... and compile with fontmake
    curbits-fonts check    <glif-dir>            # all of the above + read-back

See README.md for how this fits the export workflow.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from curbits_fonts.glif_verify import format_report, verify_directory
from curbits_fonts.ufo_assemble import AssembleError, assemble_ufo


def _run_fontmake(ufo: Path, output_dir: Path, formats: list[str],
                  stamp_version: bool = True) -> tuple[int, list[Path]]:
    """Compiles `ufo` and returns the status plus the binaries *this run* wrote.

    Returning the paths rather than re-globbing `output_dir` matters: the
    directory accumulates fonts from earlier runs, and reporting on a stale
    binary alongside the fresh one is exactly the kind of confusion this gate
    exists to prevent.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    before = {p: p.stat().st_mtime_ns for p in output_dir.glob("*") if p.is_file()}

    command = [sys.executable, "-m", "fontmake", "-u", str(ufo),
               "-o", *formats, "--output-dir", str(output_dir)]
    print(f"$ {' '.join(command)}")
    status = subprocess.call(command)
    if status != 0:
        return status, []

    produced = sorted(
        p for p in output_dir.glob("*")
        if p.is_file() and p.suffix.lower() in {".otf", ".ttf"}
        and before.get(p) != p.stat().st_mtime_ns
    )
    return status, [_stamp(p) for p in produced] if stamp_version else produced


def _stamp(font_path: Path) -> Path:
    """Renames a compiled font to carry its version: `X.otf` -> `X-1.001.otf`.

    Font Book caches a font's metadata keyed on **file URL + PostScript name**
    (`~/Library/Containers/com.apple.FontBook/.../LocalizedNamesCache.json`) and
    never invalidates it, so rebuilding to a stable filename means Font Book
    keeps displaying the *first* version it ever saw at that path — however many
    times you reinstall. A version in the name makes every build a fresh key.
    """
    from fontTools.ttLib import TTFont

    with TTFont(font_path) as font:
        version = f"{font['head'].fontRevision:.3f}"

    if font_path.stem.endswith(f"-{version}"):
        return font_path
    stamped = font_path.with_name(f"{font_path.stem}-{version}{font_path.suffix}")
    font_path.replace(stamped)
    return stamped


def _read_back(font_path: Path) -> list[str]:
    """Opens a compiled font and reports each glyph's contour count, bounds and
    net filled area — an independent look at what made it through the compiler.

    The area is the load-bearing number for glyphs with counters. Bounds and
    contour counts stay identical whether a counter is a hole or is filled
    solid; only the *net* area (outer minus counter, under the nonzero rule)
    distinguishes them. A hollow `O` nets less than its outer contour alone.
    """
    from fontTools.pens.areaPen import AreaPen
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.ttLib import TTFont

    lines: list[str] = []
    with TTFont(font_path) as font:
        lines.extend(_version_lines(font))
        glyph_set = font.getGlyphSet()
        for name in font.getGlyphOrder():
            recorder = RecordingPen()
            glyph_set[name].draw(recorder)
            contours = sum(1 for op, _ in recorder.value if op == "moveTo")

            bounds_pen = BoundsPen(glyph_set)
            glyph_set[name].draw(bounds_pen)
            box = ("(%g, %g, %g, %g)" % bounds_pen.bounds) if bounds_pen.bounds else "empty"

            area_pen = AreaPen(glyph_set)
            glyph_set[name].draw(area_pen)
            hollow = " hollow" if contours > 1 and abs(area_pen.value) < _outer_area(
                glyph_set, name) else ""

            lines.append(f"    {name}: contours={contours} bbox={box} "
                         f"width={glyph_set[name].width:g} area={area_pen.value:g}{hollow}")
    return lines


def _version_lines(font) -> list[str]:
    """The identity macOS installs the font *by*.

    A rebuild that keeps the previous version is, to the system, the same font:
    Font Book previews the file you opened but keeps serving the copy already in
    `~/Library/Fonts`. `head.fontRevision` comes from the UFO's
    `versionMajor`/`versionMinor`; name ID 3 (unique ID) and name ID 5 (the
    "Version" string Font Book shows) are derived from it. All three reading
    0.000 means no version was set at all.
    """
    names = {record.nameID: record.toUnicode() for record in font["name"].names}
    lines = [f"    version: fontRevision={font['head'].fontRevision:.3f} "
             f"name5={names.get(5, '<unset>')!r} uniqueID={names.get(3, '<unset>')!r}"]
    if abs(font["head"].fontRevision) < 0.0005:
        lines.append("      ^ WARNING: version 0.000 — installing this over an existing "
                     "build will not replace it. Set versionMajor/versionMinor.")
    lines.extend(_credit_lines(font, names))
    return lines


# fsType is a bitfield, but the embedding permission occupies mutually exclusive
# low bits. Anything else is a font that set more than one and means none of them.
_FSTYPE = {
    0: "installable (no restriction)",
    2: "restricted — no embedding",
    4: "preview & print only",
    8: "editable embedding",
}


def _credit_lines(font, names: dict[int, str]) -> list[str]:
    """Authorship, licensing and embedding — what a user sees in Font Book.

    `fsType` is the one worth printing even when unset: with `openTypeOS2Type`
    absent from the UFO the toolchain emits 4, "preview & print only", so a font
    ends up restricted without anyone choosing that.
    """
    embedding = font["OS/2"].fsType & 0x000F
    lines = [f"    embedding: fsType={embedding} "
             f"({_FSTYPE.get(embedding, 'multiple bits set — treated as restricted')}) "
             f"vendor={font['OS/2'].achVendID!r}"]
    if embedding == 4:
        lines.append("      ^ note: 'preview & print only' is the default when "
                     "openTypeOS2Type is unset — set it deliberately.")

    for label, name_id in (("copyright", 0), ("designer", 9), ("designerURL", 12),
                           ("license", 13), ("licenseURL", 14)):
        if names.get(name_id):
            lines.append(f"    {label} (name {name_id}): {names[name_id]!r}")
    return lines


def _outer_area(glyph_set, name) -> float:
    """Absolute area of the glyph's largest single contour."""
    from fontTools.pens.areaPen import AreaPen
    from fontTools.pens.recordingPen import RecordingPen

    recorder = RecordingPen()
    glyph_set[name].draw(recorder)

    areas: list[float] = []
    current: list = []
    for op, args in recorder.value:
        if op == "moveTo" and current:
            areas.append(_replay_area(current))
            current = []
        current.append((op, args))
    if current:
        areas.append(_replay_area(current))
    return max(areas) if areas else 0.0


def _replay_area(instructions) -> float:
    from fontTools.pens.areaPen import AreaPen

    pen = AreaPen()
    for op, args in instructions:
        getattr(pen, op)(*args)
    if instructions and instructions[-1][0] != "closePath":
        pen.closePath()
    return abs(pen.value)


def cmd_verify(args) -> int:
    glyphs = verify_directory(args.directory)
    if not glyphs:
        print(f"no .glif files found in {args.directory}", file=sys.stderr)
        return 1
    print(format_report(glyphs, verbose=args.verbose))
    failed = [g for g in glyphs if not g.ok]
    print(f"\n{len(glyphs) - len(failed)}/{len(glyphs)} glyphs ok")
    return 1 if failed else 0


def cmd_assemble(args) -> int:
    output = args.output or args.directory.parent / f"{args.directory.name}.ufo"
    try:
        result = assemble_ufo(args.directory, output, add_notdef=not args.no_notdef)
    except AssembleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    note = " (synthesized .notdef)" if result.added_notdef else ""
    print(f"wrote {result.ufo_path} — {len(result.glyph_names)} glyphs{note}")
    print(f"  glyph order: {', '.join(result.glyph_names)}")
    return 0


def cmd_build(args) -> int:
    output = args.output or args.directory.parent / f"{args.directory.name}.ufo"
    try:
        result = assemble_ufo(args.directory, output, add_notdef=not args.no_notdef)
    except AssembleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"assembled {result.ufo_path} ({len(result.glyph_names)} glyphs)")
    status, produced = _run_fontmake(result.ufo_path, args.output_dir, args.formats,
                                     stamp_version=not args.no_version_stamp)
    for path in produced:
        print(f"wrote {path}")
    return status


def cmd_check(args) -> int:
    print("== 1. verifying GLIF files ==")
    glyphs = verify_directory(args.directory)
    if not glyphs:
        print(f"no .glif files found in {args.directory}", file=sys.stderr)
        return 1
    print(format_report(glyphs, verbose=True))
    if any(not g.ok for g in glyphs):
        print("\nGLIF verification failed — not compiling.", file=sys.stderr)
        return 1
    print(f"{len(glyphs)}/{len(glyphs)} glyphs ok")

    print("\n== 2. assembling UFO ==")
    output = args.output or args.directory.parent / f"{args.directory.name}.ufo"
    try:
        result = assemble_ufo(args.directory, output, add_notdef=not args.no_notdef)
    except AssembleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {result.ufo_path} — glyph order: {', '.join(result.glyph_names)}")

    print("\n== 3. compiling with fontmake ==")
    status, compiled = _run_fontmake(result.ufo_path, args.output_dir, args.formats,
                                     stamp_version=not args.no_version_stamp)
    if status != 0:
        print("fontmake failed.", file=sys.stderr)
        return status

    print("\n== 4. reading back the compiled font ==")
    if not compiled:
        print("fontmake reported success but produced no font file.", file=sys.stderr)
        return 1
    for font_path in compiled:
        print(f"  {font_path.name}:")
        for line in _read_back(font_path):
            print(line)

    print("\nAll checks passed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="curbits-fonts",
        description="Verify and compile Curbits' Tier 0 glyph export.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_fontmake_options(sub):
        sub.add_argument("--output-dir", type=Path, default=Path("build"),
                         help="where fontmake writes binaries (default: ./build)")
        sub.add_argument("-f", "--formats", nargs="+", default=["otf", "ttf"],
                         help="fontmake output formats (default: otf ttf)")
        sub.add_argument("--no-version-stamp", action="store_true",
                         help="keep fontmake's filename instead of appending the "
                              "version (X.otf -> X-1.001.otf). The version in the "
                              "name is what stops Font Book serving a cached "
                              "entry for a path it has seen before.")

    verify = subparsers.add_parser("verify", help="static checks on the .glif files")
    verify.add_argument("directory", type=Path,
                        help="folder of exported .glif files")
    verify.add_argument("-v", "--verbose", action="store_true",
                        help="list every contour's winding, depth and bounds")
    verify.set_defaults(func=cmd_verify)

    for name, help_text, func in (
        ("assemble", "loose .glif files -> UFO 3 package", cmd_assemble),
        ("build", "assemble a UFO and compile it with fontmake", cmd_build),
        ("check", "verify + assemble + compile + read back", cmd_check),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("directory", type=Path,
                         help="folder of exported .glif files (plus fontinfo.plist)")
        sub.add_argument("-o", "--output", type=Path,
                         help="output .ufo path (default: <directory>.ufo)")
        sub.add_argument("--no-notdef", action="store_true",
                         help="don't synthesize a .notdef glyph if one is missing")
        if name != "assemble":
            add_fontmake_options(sub)
        sub.set_defaults(func=func)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
