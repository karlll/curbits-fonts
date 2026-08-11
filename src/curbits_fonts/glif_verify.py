"""Static verification of GLIF files emitted by a glyph exporter.

Checks the things an exporter asserts internally, but from the outside and with
an independent parser (fontTools), so a bug in a serializer can't hide behind an
agreeing reimplementation of itself:

- the file parses as GLIF at all;
- every contour is closed, begins on an on-curve point, and has no run of more
  than two consecutive off-curve points (a cubic has exactly two);
- coordinates are integers;
- winding follows the CFF/PostScript convention once contours are nested:
  outer contours counter-clockwise, counters clockwise.

`AreaPen` and this module both treat **counter-clockwise as positive**.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from fontTools.pens.areaPen import AreaPen
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointPen import PointToSegmentPen
from fontTools.pens.recordingPen import RecordingPointPen
from fontTools.ufoLib.glifLib import readGlyphFromString

# Curves are sampled this finely when a contour is reduced to a polygon for
# point-in-contour tests. Only nesting decisions depend on it.
FLATTEN_STEPS = 24


class _Glyph:
    """Attribute sink for `readGlyphFromString`."""

    def __init__(self) -> None:
        self.name: str | None = None
        self.width: float = 0
        self.height: float = 0
        self.unicodes: list[int] = []
        self.lib: dict = {}
        self.note: str | None = None


class _FlattenPen(BasePen):
    """Collects a contour as a polyline, sampling curves."""

    def __init__(self, steps: int = FLATTEN_STEPS) -> None:
        super().__init__(None)
        self.points: list[tuple[float, float]] = []
        self.steps = steps
        self._cur = (0.0, 0.0)

    def _moveTo(self, pt):
        self.points.append(pt)
        self._cur = pt

    def _lineTo(self, pt):
        self.points.append(pt)
        self._cur = pt

    def _curveToOne(self, c1, c2, pt):
        p0 = self._cur
        for i in range(1, self.steps + 1):
            t = i / self.steps
            u = 1 - t
            x = u**3 * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t**3 * pt[0]
            y = u**3 * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t**3 * pt[1]
            self.points.append((x, y))
        self._cur = pt

    def _closePath(self):
        pass


@dataclass
class ContourInfo:
    index: int
    point_count: int
    area: float
    bounds: tuple[float, float, float, float] | None
    depth: int = 0
    polygon: list[tuple[float, float]] = field(default_factory=list, repr=False)

    @property
    def is_counter_clockwise(self) -> bool:
        return self.area > 0

    @property
    def winding(self) -> str:
        if self.area == 0:
            return "degenerate"
        return "CCW" if self.area > 0 else "CW"

    @property
    def role(self) -> str:
        return "outer" if self.depth % 2 == 0 else "counter"


@dataclass
class GlyphInfo:
    path: Path
    name: str
    unicodes: list[int]
    width: float
    contours: list[ContourInfo]
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def bounds(self) -> tuple[float, float, float, float] | None:
        boxes = [c.bounds for c in self.contours if c.bounds]
        if not boxes:
            return None
        return (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )


def _point_in_polygon(point, polygon) -> bool:
    """Ray-cast test. Points exactly on the edge are undefined — the known
    pinch/tangency limitation: a contour that touches its parent at a single
    point may be nested either way."""
    x, y = point
    inside = False
    n = len(polygon)
    for i in range(n):
        x0, y0 = polygon[i]
        x1, y1 = polygon[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            t = (y - y0) / (y1 - y0) if y1 != y0 else 0.0
            if x < x0 + t * (x1 - x0):
                inside = not inside
    return inside


def _contains(outer: ContourInfo, inner: ContourInfo) -> bool:
    if not outer.bounds or not inner.bounds or not outer.polygon or not inner.polygon:
        return False
    ox0, oy0, ox1, oy1 = outer.bounds
    ix0, iy0, ix1, iy1 = inner.bounds
    # Bounding box is only a prefilter — a concave contour's box can enclose a
    # sibling it does not actually contain.
    if not (ox0 <= ix0 and oy0 <= iy0 and ox1 >= ix1 and oy1 >= iy1):
        return False
    return _point_in_polygon(inner.polygon[0], outer.polygon)


def _replay_contour(recorded, pen) -> None:
    """Replays one recorded contour into a segment pen."""
    point_pen = PointToSegmentPen(pen)
    point_pen.beginPath()
    for name, args, kwargs in recorded:
        if name == "addPoint":
            point_pen.addPoint(*args, **kwargs)
    point_pen.endPath()


def _split_contours(recorded_value):
    """Splits a RecordingPointPen's stream into per-contour instruction lists."""
    contours: list[list] = []
    current: list | None = None
    for name, args, kwargs in recorded_value:
        if name == "beginPath":
            current = []
        elif name == "endPath":
            if current is not None:
                contours.append(current)
            current = None
        elif current is not None:
            current.append((name, args, kwargs))
    return contours


def verify_glif(path: Path) -> GlyphInfo:
    text = path.read_text(encoding="utf-8")
    glyph = _Glyph()
    recorder = RecordingPointPen()

    problems: list[str] = []
    try:
        readGlyphFromString(text, glyphObject=glyph, pointPen=recorder)
    except Exception as exc:  # noqa: BLE001 - report, don't crash the run
        return GlyphInfo(path, path.stem, [], 0, [], [f"does not parse as GLIF: {exc}"])

    contours: list[ContourInfo] = []
    for index, recorded in enumerate(_split_contours(recorder.value)):
        points = [(args[0], args[1] if len(args) > 1 else kwargs.get("segmentType"))
                  for _, args, kwargs in recorded]
        types = [p[1] for p in points]

        if not types:
            problems.append(f"contour {index}: empty")
            continue
        if types[0] == "move":
            problems.append(f"contour {index}: open (starts with a `move` point)")
        if types[0] is None:
            problems.append(f"contour {index}: begins on an off-curve point")
        if len(points) < 3:
            problems.append(f"contour {index}: only {len(points)} points, encloses nothing")

        # No more than two consecutive off-curve points (a cubic has exactly two).
        run = 0
        for t in types:
            if t is None:
                run += 1
                if run > 2:
                    problems.append(f"contour {index}: run of {run} off-curve points")
                    break
            else:
                run = 0

        for (x, y), _ in ((args[0], kwargs) for _, args, kwargs in recorded):
            if x != int(x) or y != int(y):
                problems.append(f"contour {index}: non-integer coordinate ({x}, {y})")
                break

        if types[0] == "move":
            # Area and nesting are undefined for an open contour, and `AreaPen`
            # raises rather than returning a value. The verdict is already
            # recorded above; going on would crash the run instead of reporting
            # it, which is the one thing this module must never do.
            continue

        area_pen = AreaPen()
        bounds_pen = BoundsPen(None)
        flatten_pen = _FlattenPen()
        for pen in (area_pen, bounds_pen, flatten_pen):
            _replay_contour(recorded, pen)

        contours.append(
            ContourInfo(
                index=index,
                point_count=len(points),
                area=area_pen.value,
                bounds=bounds_pen.bounds,
                polygon=flatten_pen.points,
            )
        )

    # Nesting depth, then the CFF winding rule.
    for contour in contours:
        contour.depth = sum(1 for other in contours
                            if other is not contour and _contains(other, contour))

    for contour in contours:
        if contour.area == 0:
            problems.append(f"contour {contour.index}: zero area")
            continue
        wants_ccw = contour.depth % 2 == 0
        if contour.is_counter_clockwise != wants_ccw:
            expected = "CCW" if wants_ccw else "CW"
            problems.append(
                f"contour {contour.index}: {contour.role} at depth {contour.depth} "
                f"is {contour.winding}, CFF wants {expected}"
            )

    name = glyph.name or path.stem
    return GlyphInfo(path, name, list(glyph.unicodes), glyph.width, contours, problems)


def verify_directory(directory: Path) -> list[GlyphInfo]:
    return [verify_glif(p) for p in sorted(directory.glob("*.glif"))]


def format_report(glyphs: list[GlyphInfo], verbose: bool = False) -> str:
    lines: list[str] = []
    for glyph in glyphs:
        codepoints = " ".join(f"U+{u:04X}" for u in glyph.unicodes) or "—"
        status = "ok" if glyph.ok else "FAIL"
        lines.append(
            f"[{status}] {glyph.path.name}: name={glyph.name} {codepoints} "
            f"width={glyph.width:g} contours={len(glyph.contours)}"
        )
        if verbose:
            for contour in glyph.contours:
                box = ("bbox=(%g, %g, %g, %g)" % contour.bounds) if contour.bounds else "bbox=—"
                lines.append(
                    f"       contour {contour.index}: {contour.point_count} points, "
                    f"{contour.winding} ({contour.role}, depth {contour.depth}), "
                    f"area={contour.area:g}, {box}"
                )
        for problem in glyph.problems:
            lines.append(f"       ✗ {problem}")
    return "\n".join(lines)
