# curbits-fonts

Turns a folder of exported `.glif` glyphs into an installable font — and checks, before and
after compiling, that what you get is what you drew.

```
folder of .glif + fontinfo.plist  ──►  .ufo  ──►  .otf / .ttf
                (assemble)              (fontmake)
```

It exists for Curbits, a macOS drawing app that exports one canvas as one glyph: a `.glif`
file per glyph plus a shared `fontinfo.plist`, accumulated in a folder. That folder is
deliberately *not* a UFO — assembling the package and compiling the binary are external steps,
which is what lives here. Nothing in the tool is Curbits-specific, though, so any exporter that
writes loose GLIF files can use it.

## Use it

No clone needed. With [uv](https://docs.astral.sh/uv/) installed:

```sh
uvx --from git+https://github.com/karlll/curbits-fonts curbits-fonts check ./my-glyphs
```

Pin a tag if you want a reproducible result: `...curbits-fonts@v0.1.0 curbits-fonts check ...`

## Commands

```sh
curbits-fonts verify   <glif-dir> [-v]   # static checks, no compilation
curbits-fonts assemble <glif-dir>        # loose .glif files -> UFO 3 package
curbits-fonts build    <glif-dir>        # ... and compile with fontmake
curbits-fonts check    <glif-dir>        # all of it, plus read back the result
```

`check` is the full gate and the one to reach for. It runs four stages and stops at the first
failure:

1. **verify** — parse every `.glif` with fontTools and check the invariants (below).
2. **assemble** — build a UFO 3 package. The `.glif` files are copied **byte for byte**, so
   what fontmake compiles is exactly what your exporter wrote. A `.notdef` is synthesized if
   one is missing (OpenType requires glyph 0 to be `.notdef`); pass `--no-notdef` to opt out.
3. **compile** — `fontmake -u <ufo> -o otf ttf`.
4. **read back** — reopen the compiled binaries and report each glyph's contour count, bounds,
   advance and net filled area.

The finished fonts land in `build/`, named with their version.

### What `verify` checks

Deliberately re-derived with an independent parser rather than trusting the exporter's own
view of its output:

- the file parses as GLIF at all;
- every contour is closed and begins on an **on-curve** point;
- no run of more than two consecutive off-curve points (a cubic has exactly two);
- coordinates are integers;
- **winding follows the CFF/PostScript convention** — contours are nested by containment
  (bounding box as a prefilter, then a point-in-contour test), and outer contours must be
  counter-clockwise, counters clockwise.

That last one is the check worth having. Get it wrong and you get a font whose counters fill
in solid — visible only once the font is installed.

### Reading the output

Net **area** is the number that matters for glyphs with counters. Contour counts and bounding
boxes are identical whether a counter is a hole or is filled solid; only the net area under
the nonzero fill rule tells them apart, so a genuinely hollow glyph is flagged `hollow`:

```
O: contours=2 bbox=(64, 0, 384, 384) width=512 area=73728 hollow
```

122880 (outer) − 49152 (counter) = 73728. Filled solid it would read 172032.

Areas come out **negative for the TTF** and positive for the OTF. That is expected, and a good
sign: TrueType uses the opposite winding convention, and fontmake flips it during
cubic→quadratic conversion. Emit the CFF orientation and let the toolchain handle TrueType.

## Installing a build to look at it

`build`/`check` append the compiled version to the filename, so every build lands at a path the
system has not seen before (`--no-version-stamp` opts out):

```sh
curbits-fonts build ./my-glyphs
open build/MyFont-Regular-1.002.otf      # Font Book -> Install
```

That is not cosmetic. Two independent traps sit between "I rebuilt the font" and "I can see the
change", and they fail separately.

### Trap 1: a rebuild doesn't replace the installed font

Symptom: Font Book's **preview** of the file you just opened shows the new outlines, but under
*My Fonts* the glyphs are still the previous build's.

macOS identifies an installed font by its **PostScript name**, not by file path. Installing a
second file that claims the same name is a duplicate, and macOS resolves duplicates **by
version** — so a rebuild that carries the same version as the installed copy is, to the system,
the same font, and the copy already in `~/Library/Fonts` keeps winning. The preview pane reads
your file directly and so is never fooled; everything downstream of registration is.

A font with no version set compiles to `0.000`, which never beats anything. The `check`/`build`
read-back prints the version and warns on `0.000`:

```
version: fontRevision=1.002 name5='Version 1.002' uniqueID='1.002;TEST;MyFont-Regular'
```

**Bump the version on every build you intend to install.** It comes from `versionMajor` /
`versionMinor` in `fontinfo.plist`; fontmake turns them into `head.fontRevision`, name ID 5
(the string Font Book shows) and name ID 3 (the unique ID). `versionMinor` is in
**thousandths** — `versionMinor = 7` reads as `1.007`, not `1.7`.

### Trap 2: Font Book caches metadata by path, and never invalidates it

This one survives a correct version bump. Font Book keeps a metadata cache at

```
~/Library/Containers/com.apple.FontBook/Data/Library/Application Support/LocalizedNamesCache.json
```

keyed on **file URL + PostScript name**:

```json
"file:///Users/you/Library/Fonts/myfont.otf#postscript-name=My-Font":
  {"CTFontVersionName": "Version 0.000", "CTFontUniqueName": "0.000;NONE;My-Font", ...}
```

Neither half of that key changes when you rebuild, so nothing ever invalidates the entry. Font
Book asks CoreText once per (path, name) pair and displays that answer forever — the *first*
version it ever saw at that path, however many times you reinstall. Quitting the app doesn't
help; the staleness is on disk.

**This is why the version is stamped into the filename.** A new path is a new cache key, so the
entry can't go stale in the first place.

To clean up an entry that is already poisoned, quit Font Book and delete the cache — it
regenerates on next launch (~5 MB, a few seconds):

```sh
osascript -e 'quit app "Font Book"'
rm ~/Library/Containers/com.apple.FontBook/Data/Library/Application\ Support/LocalizedNamesCache.json
open -a "Font Book"
```

### Working out which layer is actually stale

They fail independently, so check top to bottom rather than reaching for `atsutil` first:

```sh
curbits-fonts check <glif-dir>                           # 1. what you built
python -c "from fontTools.ttLib import TTFont; \
    print(TTFont('$HOME/Library/Fonts/<font>.otf')['head'].fontRevision)"   # 2. what got installed
```

For 3 — what CoreText, the registry Font Book reads, actually believes — query it directly.
`system_profiler SPFontsDataType` is **not** a substitute: it parses the font files itself, so
it agrees with the file whether or not registration succeeded.

```sh
cat > /tmp/ctq.swift <<'SWIFT'
import CoreText
let desc = CTFontDescriptorCreateWithAttributes(
    [kCTFontNameAttribute: "My-Font" as CFString] as CFDictionary)
for d in CTFontDescriptorCreateMatchingFontDescriptors(desc, nil) as? [CTFontDescriptor] ?? [] {
    let font = CTFontCreateWithFontDescriptor(d, 0, nil)
    print(CTFontCopyName(font, kCTFontVersionNameKey) as String? ?? "<none>",
          CTFontDescriptorCopyAttribute(d, kCTFontURLAttribute) as? URL ?? "<none>")
}
SWIFT
swift /tmp/ctq.swift
```

If CoreText reports the new version but Font Book shows the old one, it's the JSON cache above.
Only if **CoreText itself** is stale is this a font-cache problem, and only then is the big
hammer warranted:

```sh
rm ~/Library/Fonts/<font>.otf     # or Font Book -> right-click -> Remove
sudo atsutil databases -remove    # clear the system + user font caches
atsutil server -shutdown && atsutil server -ping
```

Log out and back in if the old glyphs still appear; apps that already had the font open hold
their own copy for the life of the process.

For iterating fast, skipping Font Book entirely is the least fiddly loop — copy the file in
place, since nothing has to resolve a duplicate:

```sh
curbits-fonts build ./my-glyphs --no-version-stamp && cp build/MyFont-Regular.otf ~/Library/Fonts/
```

## Authorship, licensing and embedding

These come from `fontinfo.plist`, and `check` reports them back:

| `fontinfo.plist` key | Compiles to |
| --- | --- |
| `copyright` | name ID 0 (+ CFF `Copyright`) — Font Book's **Copyright** field |
| `openTypeNameDesigner` | name ID 9 — the font's author |
| `openTypeNameDesignerURL` | name ID 12 |
| `openTypeNameLicense` | name ID 13 |
| `openTypeNameLicenseURL` | name ID 14 |
| `openTypeOS2VendorID` | `OS/2.achVendID`, and the middle field of name ID 3 |
| `openTypeOS2Type` | `OS/2.fsType` |

Two traps here, both verified against fontmake:

**`fsType` defaults to 4 — "preview & print only".** With `openTypeOS2Type` absent the
toolchain marks the font so documents embedding it must be opened read-only. Nobody chooses
that; it is simply inherited. Always write the key. `check` prints the decoded value and flags
a 4.

**`openTypeOS2Type` holds *bit numbers*, not the `fsType` value:** `[] → 0`, `[1] → 2`,
`[2] → 4`, `[3] → 8`. Writing `[4]` for "preview & print" would compile to `fsType = 16`,
silently granting the wrong permission.

One more, cosmetic: an OTF stores the copyright twice, and the CFF copy is ASCII-only.
`© 2026 X` is normalized to `Copyright 2026 X`, which still reads correctly — but `(c) 2026 X`
becomes `c 2026 X`, because parentheses delimit strings in PostScript. Prefer `©`. Name ID 0
keeps whatever you typed either way.

## Development

```sh
git clone https://github.com/karlll/curbits-fonts && cd curbits-fonts
uv sync
uv run pytest              # fast: verification + assembly
uv run pytest -m fontmake  # slow: compiles the test corpus end to end
```

`tests/data/` holds a small corpus chosen for the cases that break: `O` is a ring with a
counter (winding), `period` is an all-curve contour (cubic emission), `space` is empty with
only an advance, and `tests/data/bad/` holds one file per rejection the verifier must make.

| Module | Purpose |
| --- | --- |
| `cli.py` | the `verify` / `assemble` / `build` / `check` commands |
| `glif_verify.py` | GLIF parsing, nesting, winding and structure checks |
| `ufo_assemble.py` | loose `.glif` + `fontinfo.plist` → UFO 3 package |

## Built on

The hard parts are not this tool's. It orchestrates, and re-derives the checks independently:

- **[fontmake](https://github.com/googlefonts/fontmake)** (Apache-2.0) compiles the UFO into an
  OTF and TTF.
- **[fontTools](https://github.com/fonttools/fonttools)** (MIT) parses the GLIF files, computes
  the areas and windings, and reads the compiled binaries back.

Both are installed from PyPI when you run the tool; nothing is vendored here.

## License

MIT — see [LICENSE](LICENSE).

The `.notdef` glyph the assembler synthesizes is a plain hollow rectangle and carries no claim on
the fonts you build. Neither this tool nor its dependencies place any condition on your output:
compiling a font with it leaves the font entirely yours.
