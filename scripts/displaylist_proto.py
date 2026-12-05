"""
Probe for board task ``displaylist-proto``: Mermaid drawn natively, from a bounded
display list, with no raster.

    .venv/bin/python -B scripts/displaylist_proto.py selftest   # pure checks, no display
    .venv/bin/python -B scripts/displaylist_proto.py dump       # child conversion, no display

The probe once also had a ``run`` mode that drew each diagram natively beside the
raster ``FigureWidget`` and shot the window; the raster figure is gone from pptmstr
(task ``raster-removal``) and the native drawing it prototyped is
``pptmstr/figures/host.py`` now, so the mode was cut. It is in git history, and its
numbers stand in the write-up, ``notes/vector-rendering/probe-displaylist.md``.
Nothing in ``pptmstr/`` is changed by this script.

**Where the display list comes from.** merman 0.9.1's ``layout_json`` gives node
boxes, edge points and cluster boxes, but not shapes, text runs, markers or the
sequence diagram's lifelines and frames: drawing from it would mean writing
merman's SVG renderer again for each family. So the source is the SVG pptmstr
already makes (``mermaid.layout``: directives and config out, labels let
overflow, sanitised), parsed in the render child into the display list. The
child hands back the list; the GUI process never sees SVG.

**Colours are roles, never the SVG's.** Every path and text run carries a role
(node, cluster, edge, note, ...), and the colour is the current theme's for that
role, looked up each frame. A diagram's own ``style``/``classDef`` colours are
therefore not drawn: that is a fidelity loss this probe accepts and measures.
"""

from __future__ import annotations

import json
import math
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "shots" / "displaylist"

# ----------------------------------------------------------------------------------
# The schema and its bounds
# ----------------------------------------------------------------------------------

MAX_SIDE = 16_384.0
"""The largest natural width or height: the sanitiser's ``MAX_SIDE``."""
COORD_MIN, COORD_MAX = -MAX_SIDE, 2.0 * MAX_SIDE
"""Every coordinate after transforms, in diagram units. Outside it: refused."""
MAX_ITEMS = 10_000
"""Paths plus text runs, marker instances included."""
MAX_SEGS_PER_PATH = 4_096
MAX_SEGS_TOTAL = 100_000
MAX_SUBPATHS_PER_PATH = 256
MAX_TEXT_RUNS = 5_000
MAX_RUN_CHARS = 512
"""A longer run is cut, with an ellipsis: a bound on a string, not a refusal."""
MAX_TEXT_CHARS = 200_000
FONT_SIZE_MIN, FONT_SIZE_MAX = 1.0, 256.0
STROKE_MAX = 64.0
MAX_DASHES = 8
DASH_MIN, DASH_MAX = 0.5, 4_096.0
MAX_NODES = 2_000
MAX_EDGES = 5_000
MAX_HIT_POINTS = 256
MAX_ID_CHARS = 128
MAX_USE_DEPTH = 4
"""``<use>`` inside ``<use>``: the sanitiser caps the expanded tree; this caps the walk."""

# Drawing bounds, in the GUI process.
FLATTEN_TOL_PX = 0.25
MAX_CURVE_STEPS = 64
MAX_POINTS_PER_ITEM = 16_384
MAX_DASH_PIECES = 2_048
"""A dashed path that would split into more pieces is drawn solid."""

# Roles. A role names what a primitive is, and the theme picks its colour.
NODE, CLUSTER, EDGE, MARKER, LABEL, EDGE_LABEL, NOTE, FRAME, LIFELINE, SOLID, BADGE_TEXT, HOLLOW = (
    range(12)
)
ROLE_NAMES = (
    "node",
    "cluster",
    "edge",
    "marker",
    "label",
    "edge_label",
    "note",
    "frame",
    "lifeline",
    "solid",
    "badge_text",
    "hollow",
)
NONZERO, EVENODD = 0, 1
JOIN_MITER, JOIN_ROUND, JOIN_BEVEL = 0, 1, 2
CAP_BUTT, CAP_ROUND, CAP_SQUARE = 0, 1, 2
ANCHOR_START, ANCHOR_MIDDLE, ANCHOR_END = 0, 1, 2
BASE_ALPHABETIC, BASE_CENTRAL = 0, 1


@dataclass(frozen=True, slots=True)
class PathItem:
    """
    One path. ``ops`` is one character per segment (``M L C Q Z``) and ``xy`` the
    absolute coordinates they consume (2, 2, 6, 4, 0), in diagram units.
    """

    role: int
    fill: bool
    fill_rule: int
    stroke: bool
    width: float
    join: int
    cap: int
    dash: tuple[float, ...]
    ops: str
    xy: tuple[float, ...]
    bbox: tuple[float, float, float, float]
    node: int = -1
    edge: int = -1


@dataclass(frozen=True, slots=True)
class TextRun:
    """
    One axis-aligned line of text at ``(x, y)``: ``anchor`` says which end or the
    middle is at ``x``, ``baseline`` whether ``y`` is the alphabetic baseline or the
    middle. ``box`` is the width merman laid the label out in, or 0.
    """

    text: str
    x: float
    y: float
    size: float
    anchor: int
    baseline: int
    role: int
    bold: bool
    box: float
    node: int = -1
    edge: int = -1


@dataclass(frozen=True, slots=True)
class HitNode:
    id: str
    box: tuple[float, float, float, float]
    attach: tuple[tuple[float, float, float, float], ...]


@dataclass(frozen=True, slots=True)
class HitEdge:
    id: str
    points: tuple[float, ...]
    ends: tuple[int, int]


@dataclass(frozen=True, slots=True)
class DisplayList:
    width: float
    height: float
    origin: tuple[float, float]
    """The viewBox's top-left: diagram units at the figure's top-left corner."""
    items: tuple[PathItem | TextRun, ...]
    nodes: tuple[HitNode, ...]
    edges: tuple[HitEdge, ...]
    stats: dict[str, Any] = field(default_factory=dict)


class Refusal(Exception):
    """A diagram the display list will not carry, and why."""


def validate(dl: DisplayList) -> str | None:
    """
    Every bound, checked again on the GUI's side of the pipe: ``None`` or the first
    one broken. The child already refuses past these; this is the receiving end not
    trusting the sending one.
    """
    fin = math.isfinite
    if not (0 < dl.width <= MAX_SIDE and 0 < dl.height <= MAX_SIDE):
        return "size"
    if len(dl.items) > MAX_ITEMS or len(dl.nodes) > MAX_NODES or len(dl.edges) > MAX_EDGES:
        return "count"
    segs = chars = runs = 0
    for it in dl.items:
        if isinstance(it, PathItem):
            segs += len(it.ops)
            if len(it.ops) > MAX_SEGS_PER_PATH or not 0 <= it.width <= STROKE_MAX:
                return "path"
            if len(it.dash) > MAX_DASHES or any(not DASH_MIN <= d <= DASH_MAX for d in it.dash):
                return "dash"
            if any(not (fin(v) and COORD_MIN <= v <= COORD_MAX) for v in it.xy):
                return "coordinate"
        else:
            runs += 1
            chars += len(it.text)
            if len(it.text) > MAX_RUN_CHARS or not FONT_SIZE_MIN <= it.size <= FONT_SIZE_MAX:
                return "text"
            if not (fin(it.x) and fin(it.y) and COORD_MIN <= it.x <= COORD_MAX):
                return "coordinate"
        if not -1 <= it.node < len(dl.nodes) or not -1 <= it.edge < len(dl.edges):
            return "owner"
    if segs > MAX_SEGS_TOTAL or runs > MAX_TEXT_RUNS or chars > MAX_TEXT_CHARS:
        return "total"
    for n in dl.nodes:
        if len(n.id) > MAX_ID_CHARS:
            return "id"
    for e in dl.edges:
        if len(e.id) > MAX_ID_CHARS or len(e.points) > 2 * MAX_HIT_POINTS:
            return "edge"
    return None


# ----------------------------------------------------------------------------------
# SVG to display list (render child)
# ----------------------------------------------------------------------------------

Affine = tuple[float, float, float, float, float, float]
IDENTITY: Affine = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
SVG = "{http://www.w3.org/2000/svg}"


def mul(m: Affine, n: Affine) -> Affine:
    """``m`` after ``n``: a point goes through ``n`` first."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a * a2 + c * b2,
        b * a2 + d * b2,
        a * c2 + c * d2,
        b * c2 + d * d2,
        a * e2 + c * f2 + e,
        b * e2 + d * f2 + f,
    )


def apply(m: Affine, x: float, y: float) -> tuple[float, float]:
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


def parse_transform(text: str | None) -> Affine:
    if not text or text.strip() == "none":
        return IDENTITY
    m = IDENTITY
    for name, args in _TRANSFORM.findall(text):
        v = [float(x) for x in _NUM.findall(args)]
        if name == "matrix" and len(v) == 6:
            t: Affine = (v[0], v[1], v[2], v[3], v[4], v[5])
        elif name == "translate" and v:
            t = (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale" and v:
            t = (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
        elif name == "rotate" and v:
            r = math.radians(v[0])
            t = (math.cos(r), math.sin(r), -math.sin(r), math.cos(r), 0.0, 0.0)
            if len(v) == 3:
                t = mul(mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "skewX" and v:
            t = (1.0, 0.0, math.tan(math.radians(v[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and v:
            t = (1.0, math.tan(math.radians(v[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        m = mul(m, t)
    return m


_PATH_TOKEN = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


def parse_path(d: str) -> tuple[str, list[float]]:
    """
    ``d`` as absolute ``M L C Q Z`` segments: ``H V`` become ``L``, ``S T`` their
    reflected ``C Q``, and ``A`` up to four ``C`` per arc. Malformed input stops the
    parse where it went wrong, as SVG renderers do.
    """
    raw: list[str] = []
    for cmd, num in _PATH_TOKEN.findall(d):
        raw.append(cmd or num)
    ops: list[str] = []
    xy: list[float] = []
    x = y = sx = sy = 0.0
    last_c: tuple[float, float] | None = None
    last_q: tuple[float, float] | None = None
    i = 0
    cmd = ""
    while i < len(raw):
        tok = raw[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in "Zz":
                ops.append("Z")
                x, y = sx, sy
                last_c = last_q = None
                continue
        elif not cmd or cmd in "Zz":
            break
        up = cmd.upper()
        rel = cmd != up
        n = _ARGS[up]
        if up == "A":
            # Flags may be fused with what follows ("01" or "11.5").
            args: list[float] = []
            j = i
            while len(args) < 7 and j < len(raw):
                t = raw[j]
                if t.isalpha():
                    break
                if len(args) in (3, 4) and len(t) > 1 and t[0] in "01" and t[1] in "01.":
                    args.append(float(t[0]))
                    raw[j] = t[1:]
                    continue
                args.append(float(t))
                j += 1
            if len(args) < 7:
                break
            i = j
        else:
            if i + n > len(raw) or any(raw[k].isalpha() for k in range(i, i + n)):
                break
            args = [float(raw[k]) for k in range(i, i + n)]
            i += n
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if up == "M":
            x, y = args[0] + ox, args[1] + oy
            sx, sy = x, y
            ops.append("M")
            xy += [x, y]
            cmd = "l" if rel else "L"
            last_c = last_q = None
        elif up in "LHV":
            if up == "L":
                x, y = args[0] + ox, args[1] + oy
            elif up == "H":
                x = args[0] + (x if rel else 0.0)
            else:
                y = args[0] + (y if rel else 0.0)
            ops.append("L")
            xy += [x, y]
            last_c = last_q = None
        elif up in "CS":
            if up == "C":
                x1, y1 = args[0] + ox, args[1] + oy
                rest = args[2:]
            else:
                x1, y1 = (2 * x - last_c[0], 2 * y - last_c[1]) if last_c else (x, y)
                rest = args
            x2, y2 = rest[0] + ox, rest[1] + oy
            x, y = rest[2] + ox, rest[3] + oy
            ops.append("C")
            xy += [x1, y1, x2, y2, x, y]
            last_c, last_q = (x2, y2), None
        elif up in "QT":
            if up == "Q":
                x1, y1 = args[0] + ox, args[1] + oy
                x, y = args[2] + ox, args[3] + oy
            else:
                x1, y1 = (2 * x - last_q[0], 2 * y - last_q[1]) if last_q else (x, y)
                x, y = args[0] + ox, args[1] + oy
            ops.append("Q")
            xy += [x1, y1, x, y]
            last_q, last_c = (x1, y1), None
        else:  # A
            ex, ey = args[5] + ox, args[6] + oy
            for c in arc_to_cubics(
                x, y, args[0], args[1], args[2], args[3] != 0, args[4] != 0, ex, ey
            ):
                ops.append("C")
                xy += c
            x, y = ex, ey
            last_c = last_q = None
    return "".join(ops), xy


def arc_to_cubics(
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large: bool,
    sweep: bool,
    x2: float,
    y2: float,
) -> list[list[float]]:
    """SVG's endpoint arc as cubics, one per quarter turn or less (SVG 1.1 F.6.5)."""
    if (x1, y1) == (x2, y2):
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [[x1, y1, x2, y2, x2, y2]]
    phi = math.radians(phi_deg % 360)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    co = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        co = -co
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2

    def ang(ux: float, uy: float, vx: float, vy: float) -> float:
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    t1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(1, math.ceil(abs(dt) / (math.pi / 2) - 1e-9))
    step = dt / n
    k = 4 / 3 * math.tan(step / 4)
    out = []
    t = t1
    for _ in range(n):
        c1, s1 = math.cos(t), math.sin(t)
        c2, s2 = math.cos(t + step), math.sin(t + step)
        p = [
            (c1 - k * s1, s1 + k * c1),
            (c2 + k * s2, s2 - k * c2),
            (c2, s2),
        ]
        seg = []
        for ux, uy in p:
            ux, uy = ux * rx, uy * ry
            seg += [cp * ux - sp * uy + cx, sp * ux + cp * uy + cy]
        out.append(seg)
        t += step
    return out


def _style(el: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for decl in el.get("style", "").split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _length(v: str | None, size: float = 16.0) -> float | None:
    if v is None:
        return None
    m = _NUM.match(v.strip())
    if not m:
        return None
    n = float(m.group())
    unit = v.strip()[m.end() :].strip()
    if unit == "em":
        return n * size
    if unit == "pt":
        return n * 4 / 3
    return n


def _dash_for(classes: set[str], style: dict[str, str], el: ET.Element) -> tuple[float, ...]:
    """
    The dash pattern merman's stylesheet gives a class, else an inline one. Explicit
    zero patterns (``0 0``, merman's marker-margin trick) are solid.
    """
    v = style.get("stroke-dasharray")
    if v and v != "none":
        nums = [abs(float(x)) for x in _NUM.findall(v)]
        if len(nums) == 1:
            nums *= 2
        if nums and all(n >= DASH_MIN for n in nums) and len(nums) <= MAX_DASHES:
            return tuple(min(DASH_MAX, n) for n in nums)
        # A pattern with a zero in it (`0 0 34.5 0`) is merman leaving room for a
        # marker, not a dash: the class decides.
    for name, dash in _CLASS_DASH:
        if name in classes:
            return dash
    v = el.get("stroke-dasharray")
    if v and v != "none":
        nums = [abs(float(x)) for x in _NUM.findall(v)]
        if len(nums) == 1:
            nums *= 2
        if nums and all(n >= DASH_MIN for n in nums) and len(nums) <= MAX_DASHES:
            return tuple(min(DASH_MAX, n) for n in nums)
    return ()


# merman 0.9.1's stylesheet, as far as dashes go (read from its CSS in each family).
_CLASS_DASH: tuple[tuple[str, tuple[float, ...]], ...] = (
    ("messageLine1", (2.0, 2.0)),
    ("loopLine", (2.0, 2.0)),
    ("note-edge", (5.0, 5.0)),
    ("edge-pattern-dashed", (3.0, 3.0)),
    ("edge-pattern-dotted", (2.0, 2.0)),
    ("dashed-line", (3.0, 3.0)),
    ("dotted-line", (1.0, 2.0)),
)

# Classes merman's stylesheet strokes or fills, which beat a presentation attribute
# on the same element (CSS outranks attributes): `stroke="none"` on a
# `messageLine0` is overridden by `.messageLine0{stroke:...}`.
_CSS_PAINTED = frozenset(
    {
        "messageLine0",
        "messageLine1",
        "loopLine",
        "actor-line",
        "note",
        "labelBox",
        "actor",
        "flowchart-link",
        "relation",
        "transition",
        "relationshipLine",
    }
)
_EDGE_CLASSES = frozenset(
    {"flowchart-link", "relation", "transition", "relationshipLine", "messageLine0", "messageLine1"}
)


@dataclass(slots=True)
class _Ctx:
    m: Affine
    role: int
    node: int
    edge_label: str | None
    size: float
    bold: bool
    anchor: int
    baseline: int
    box: float
    in_marker: bool
    depth: int
    marker_fill: str | None = None
    """
    ``none`` or ``hollow`` where merman's stylesheet overrides a marker's fill with
    ``!important``.
    """


class _Builder:
    def __init__(self, root: ET.Element) -> None:
        self.root = root
        self.ids: dict[str, ET.Element] = {}
        for el in root.iter():
            i = el.get("id")
            if i:
                self.ids[i] = el
        self.items: list[PathItem | TextRun] = []
        self.nodes: list[HitNode] = []
        self.node_index: dict[str, int] = {}
        self.node_boxes: list[list[float]] = []
        self.node_attach: list[list[tuple[float, float, float, float]]] = []
        self.edges: list[tuple[str, list[float]]] = []
        self.edge_index: dict[str, int] = {}
        self.pending_labels: list[tuple[int, str]] = []
        self.segs = 0
        self.chars = 0
        self.runs = 0
        self.dropped: dict[str, int] = {}

    def drop(self, why: str) -> None:
        self.dropped[why] = self.dropped.get(why, 0) + 1

    # -- nodes and edges --

    def node_for(self, nid: str) -> int:
        nid = nid[:MAX_ID_CHARS]
        got = self.node_index.get(nid)
        if got is None:
            if len(self.node_index) >= MAX_NODES:
                raise Refusal(f"more than {MAX_NODES} nodes")
            got = self.node_index[nid] = len(self.node_boxes)
            self.node_boxes.append([math.inf, math.inf, -math.inf, -math.inf])
            self.node_attach.append([])
            self.nodes.append(HitNode(nid, (0, 0, 0, 0), ()))
        return got

    def grow(self, node: int, bbox: tuple[float, float, float, float]) -> None:
        b = self.node_boxes[node]
        b[0], b[1] = min(b[0], bbox[0]), min(b[1], bbox[1])
        b[2], b[3] = max(b[2], bbox[2]), max(b[3], bbox[3])

    # -- the walk --

    def walk(self, el: ET.Element, ctx: _Ctx) -> None:
        tag = el.tag.replace(SVG, "") if isinstance(el.tag, str) else ""
        if tag in ("defs", "marker", "symbol", "style", "title", "desc", "clipPath", "mask"):
            return
        style = _style(el)
        if style.get("display") == "none" or el.get("display") == "none":
            return
        if style.get("visibility") == "hidden":
            return
        op = style.get("opacity", el.get("opacity"))
        if op is not None and _length(op) == 0:
            return
        classes = set(el.get("class", "").split())
        m = mul(ctx.m, parse_transform(el.get("transform")))
        if "transform" in style:
            m = mul(m, parse_transform(style["transform"]))
        ctx = _Ctx(**{k: getattr(ctx, k) for k in _Ctx.__slots__})
        ctx.m = m
        size = _length(style.get("font-size") or el.get("font-size"), ctx.size)
        if size:
            ctx.size = size
        weight = style.get("font-weight") or el.get("font-weight")
        if weight:
            ctx.bold = weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600)
        anchor = style.get("text-anchor") or el.get("text-anchor")
        if anchor:
            ctx.anchor = {"middle": ANCHOR_MIDDLE, "end": ANCHOR_END}.get(anchor, ANCHOR_START)
        base = style.get("dominant-baseline") or el.get("dominant-baseline")
        if base:
            ctx.baseline = BASE_CENTRAL if base in ("central", "middle") else BASE_ALPHABETIC
        # Roles from structure.
        if tag == "g" and "node" in classes and el.get("id"):
            nid = el.get("id", "").removeprefix("merman-")
            ctx.node = self.node_for(nid)
            ctx.role = NOTE if "statediagram-note" in classes else NODE
        elif el.get("data-et") == "participant" and el.get("data-id"):
            ctx.node = self.node_for(el.get("data-id", ""))
            ctx.role = NODE
        elif el.get("data-et") == "note":
            ctx.role = NOTE
        if "cluster" in classes or "statediagram-cluster" in classes:
            ctx.role = CLUSTER
            # A subgraph or composite state is something an edge can end on, so it
            # is a hit node too; hover picks the smallest box under the pointer.
            if tag == "g" and el.get("id"):
                ctx.node = self.node_for(el.get("id", "").removeprefix("merman-"))
        if "edgeLabel" in classes:
            ctx.role = EDGE_LABEL
        if tag == "g" and "label" in classes and el.get("data-id") and ctx.role == EDGE_LABEL:
            ctx.edge_label = el.get("data-id")
        if tag == "svg" and el is not self.root:
            ctx.m = mul(ctx.m, self._viewport(el))
            ctx.box = _length(el.get("width")) or 0.0
        if tag == "use":
            href = (el.get("href") or "").lstrip("#")
            target = self.ids.get(href)
            if target is None or ctx.depth >= MAX_USE_DEPTH:
                self.drop("use")
                return
            ctx.m = mul(
                ctx.m, (1, 0, 0, 1, _length(el.get("x")) or 0.0, _length(el.get("y")) or 0.0)
            )
            ctx.depth += 1
            if target.tag.replace(SVG, "") == "symbol":
                for child in target:
                    self.walk(child, ctx)
            else:
                self.walk(target, ctx)
            return
        if tag == "text":
            self.text(el, ctx, style, classes)
            return
        if tag in ("path", "rect", "circle", "ellipse", "line", "polyline", "polygon"):
            self.shape(tag, el, ctx, style, classes)
            return
        for child in el:
            self.walk(child, ctx)

    def _viewport(self, el: ET.Element) -> Affine:
        x = _length(el.get("x")) or 0.0
        y = _length(el.get("y")) or 0.0
        t: Affine = (1, 0, 0, 1, x, y)
        vb = [float(v) for v in _NUM.findall(el.get("viewBox", ""))]
        w, h = _length(el.get("width")), _length(el.get("height"))
        if len(vb) == 4 and w and h and vb[2] > 0 and vb[3] > 0:
            sx, sy = w / vb[2], h / vb[3]
            if el.get("preserveAspectRatio", "") != "none":
                sx = sy = min(sx, sy)
            t = mul(t, (sx, 0, 0, sy, -vb[0] * sx, -vb[1] * sy))
        return t

    # -- shapes --

    def shape(
        self, tag: str, el: ET.Element, ctx: _Ctx, style: dict[str, str], classes: set[str]
    ) -> None:
        def f(k: str) -> float:
            return _length(el.get(k)) or 0.0

        if tag == "path":
            ops, xy = parse_path(el.get("d", ""))
        elif tag == "rect":
            ops, xy = rect_path(
                f("x"),
                f("y"),
                f("width"),
                f("height"),
                _length(el.get("rx")),
                _length(el.get("ry")),
            )
        elif tag in ("circle", "ellipse"):
            r = f("r")
            ops, xy = ellipse_path(f("cx"), f("cy"), r or f("rx"), r or f("ry"))
        elif tag == "line":
            ops, xy = "ML", [f("x1"), f("y1"), f("x2"), f("y2")]
        else:
            pts = [float(v) for v in _NUM.findall(el.get("points", ""))]
            pts = pts[: len(pts) // 2 * 2]
            ops = "M" + "L" * (len(pts) // 2 - 1) if pts else ""
            if tag == "polygon" and pts:
                ops += "Z"
            xy = pts
        if not ops:
            return
        role = ctx.role
        if ctx.in_marker:
            role = MARKER
        elif classes & _EDGE_CLASSES or el.get("data-edge") == "true":
            role = EDGE
        elif "actor-line" in classes:
            role = LIFELINE
        elif "loopLine" in classes or "labelBox" in classes:
            role = FRAME
        elif "note" in classes:
            role = NOTE
        elif "state-start" in classes or "state-end" in classes:
            role = SOLID
        elif "actor" in classes and el.get("name"):
            ctx.node = self.node_for(el.get("name", ""))
            role = NODE
        closed = "Z" in ops or tag in ("rect", "circle", "ellipse", "polygon")
        authored = not (classes & _CSS_PAINTED)
        fill_v = style.get("fill") or (el.get("fill") if authored else None)
        stroke_v = style.get("stroke") or (el.get("stroke") if authored else None)
        default_fill = role in (NODE, CLUSTER, NOTE, MARKER, SOLID) or (role == FRAME and closed)
        default_fill = default_fill and (tag != "line")
        if role == NODE and tag == "path" and not closed:
            # merman's neo look: an open outline is ink, the fill has its own path.
            default_fill = fill_v not in (None, "none", "transparent")
        fill = default_fill if fill_v is None else fill_v not in ("none", "transparent")
        if ctx.in_marker and ctx.marker_fill == "none":
            fill = False
        elif ctx.in_marker and ctx.marker_fill == "hollow":
            role = HOLLOW
        if role in (EDGE, LIFELINE) or tag == "line":
            fill = False
        if stroke_v is not None:
            stroke = stroke_v not in ("none", "transparent")
        elif role == FRAME:
            # SVG's default stroke is none; merman strokes frames by class.
            stroke = bool(classes & _CSS_PAINTED)
        else:
            stroke = role != SOLID
        width = _length(style.get("stroke-width") or el.get("stroke-width"))
        if width is None:
            width = {EDGE: 1.5, FRAME: 1.5, LIFELINE: 0.5}.get(role, 1.0)
        if "edge-thickness-thick" in classes:
            width = 3.5
        if width <= 0:
            stroke = False
        scale = math.sqrt(abs(ctx.m[0] * ctx.m[3] - ctx.m[1] * ctx.m[2]))
        width = min(STROKE_MAX, width * scale)
        rule = EVENODD if (style.get("fill-rule") or el.get("fill-rule")) == "evenodd" else NONZERO
        dash = _dash_for(classes, style, el) if stroke else ()
        if scale != 1.0:
            dash = tuple(min(DASH_MAX, max(DASH_MIN, d * scale)) for d in dash)
        txy = self.transform(ops, xy, ctx.m)
        edge = -1
        if role == EDGE:
            eid = (el.get("data-id") or el.get("id") or f"edge{len(self.edges)}").removeprefix(
                "merman-"
            )
            edge = self.add_edge(eid[:MAX_ID_CHARS], ops, txy)
        if fill or stroke:
            self.add(
                PathItem(
                    role,
                    fill,
                    rule,
                    stroke,
                    width,
                    JOIN_MITER,
                    CAP_BUTT,
                    dash,
                    ops,
                    tuple(txy),
                    _bbox(txy),
                    ctx.node,
                    edge,
                )
            )
        for attr, at_start in (("marker-start", True), ("marker-end", False)):
            ref = style.get(attr) or el.get(attr)
            if ref:
                mm = re.search(r"url\(#([^)]+)\)", ref)
                target = self.ids.get(mm.group(1)) if mm else None
                if target is not None:
                    self.marker(target, ops, txy, at_start, width, ctx, edge)

    def transform(self, ops: str, xy: list[float], m: Affine) -> list[float]:
        out = []
        for i in range(0, len(xy), 2):
            px, py = apply(m, xy[i], xy[i + 1])
            if not (COORD_MIN <= px <= COORD_MAX and COORD_MIN <= py <= COORD_MAX):
                raise Refusal("a coordinate is out of range")
            out += [px, py]
        return out

    def marker(
        self,
        mk: ET.Element,
        ops: str,
        xy: list[float],
        at_start: bool,
        width: float,
        ctx: _Ctx,
        edge: int,
    ) -> None:
        if len(xy) < 2:
            return
        if at_start:
            px, py = xy[0], xy[1]
            dx, dy = _direction(xy, from_start=True)
        else:
            px, py = xy[-2], xy[-1]
            dx, dy = _direction(xy, from_start=False)
        orient = mk.get("orient", "0")
        if orient == "auto-start-reverse" and at_start:
            dx, dy = -dx, -dy
        if orient.startswith("auto"):
            ang = math.atan2(dy, dx)
        else:
            fixed = _NUM.match(orient)
            ang = math.radians(float(fixed.group())) if fixed else 0.0
        mw = _length(mk.get("markerWidth")) or 3.0
        mh = _length(mk.get("markerHeight")) or 3.0
        vb = [float(v) for v in _NUM.findall(mk.get("viewBox", ""))]
        s = 1.0
        if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
            s = min(mw / vb[2], mh / vb[3])
        if mk.get("markerUnits", "strokeWidth") == "strokeWidth" and width > 0:
            # At stroke-width 0 resvg draws the marker at unit scale (merman's
            # sequence numbers ride on such a line), so that is what is matched.
            s *= width
        rx, ry = _length(mk.get("refX")) or 0.0, _length(mk.get("refY")) or 0.0
        c, si = math.cos(ang), math.sin(ang)
        m = (c * s, si * s, -si * s, c * s, px, py)
        m = mul(m, (1, 0, 0, 1, -rx, -ry))
        mclass = set(mk.get("class", "").split())
        mfill = None
        if mclass & {"aggregation", "extension"} or "er" in mclass:
            mfill = "none"
        elif "lollipop" in mclass:
            mfill = "hollow"
        sub = _Ctx(
            m,
            MARKER,
            ctx.node,
            None,
            ctx.size,
            False,
            ANCHOR_START,
            BASE_ALPHABETIC,
            0.0,
            True,
            ctx.depth + 1,
            mfill,
        )
        if sub.depth > MAX_USE_DEPTH:
            return
        before = len(self.items)
        for child in mk:
            self.walk(child, sub)
        if edge >= 0:
            for i in range(before, len(self.items)):
                it = self.items[i]
                if isinstance(it, PathItem):
                    self.items[i] = PathItem(
                        it.role,
                        it.fill,
                        it.fill_rule,
                        it.stroke,
                        it.width,
                        it.join,
                        it.cap,
                        it.dash,
                        it.ops,
                        it.xy,
                        it.bbox,
                        it.node,
                        edge,
                    )

    def add_edge(self, eid: str, ops: str, xy: list[float]) -> int:
        if len(self.edges) >= MAX_EDGES:
            raise Refusal(f"more than {MAX_EDGES} edges")
        pts = flatten_units(ops, xy, 1.0)
        flat = [p for pl, _ in pts for q in pl for p in q]
        while len(flat) > 2 * MAX_HIT_POINTS:
            # Every other point, keeping the last: the ends are what attach the edge.
            last = flat[-2:]
            flat = [v for k, v in enumerate(flat) if (k // 2) % 2 == 0]
            if flat[-2:] != last:
                flat += last
        self.edge_index.setdefault(eid, len(self.edges))
        self.edges.append((eid, flat))
        return len(self.edges) - 1

    def add(self, item: PathItem | TextRun) -> None:
        if len(self.items) >= MAX_ITEMS:
            raise Refusal(f"more than {MAX_ITEMS} display items")
        if isinstance(item, PathItem):
            if len(item.ops) > MAX_SEGS_PER_PATH:
                raise Refusal(f"a path of more than {MAX_SEGS_PER_PATH} segments")
            if item.ops.count("M") > MAX_SUBPATHS_PER_PATH:
                raise Refusal(f"a path of more than {MAX_SUBPATHS_PER_PATH} subpaths")
            self.segs += len(item.ops)
            if self.segs > MAX_SEGS_TOTAL:
                raise Refusal(f"more than {MAX_SEGS_TOTAL} path segments")
            if item.node >= 0 and item.role not in (LIFELINE,):
                self.grow(item.node, item.bbox)
            if item.node >= 0:
                self.node_attach[item.node].append(item.bbox)
        else:
            self.runs += 1
            self.chars += len(item.text)
            if self.runs > MAX_TEXT_RUNS or self.chars > MAX_TEXT_CHARS:
                raise Refusal("too much text")
            if item.node >= 0:
                self.grow(item.node, (item.x, item.y, item.x, item.y))
        self.items.append(item)

    # -- text --

    def text(self, el: ET.Element, ctx: _Ctx, style: dict[str, str], classes: set[str]) -> None:
        a, b, c, d = ctx.m[:4]
        if abs(b) > 1e-6 or abs(c) > 1e-6 or a <= 0 or d <= 0:
            self.drop("transformed text")
            return
        role = ctx.role if ctx.role in (EDGE_LABEL,) else LABEL
        if "sequenceNumber" in classes:
            role = BADGE_TEXT
        x = _length(el.get("x")) or 0.0
        y = (_length(el.get("y")) or 0.0) + (_length(el.get("dy"), ctx.size) or 0.0)
        lines: list[tuple[str, float, float]] = []
        if el.text and el.text.strip():
            lines.append((el.text, x, y))
        for ts in el:
            if ts.tag.replace(SVG, "") != "tspan":
                continue
            tstyle = _style(ts)
            if "font-weight" in tstyle:
                pass
            if ts.get("x") is not None:
                x = _length(ts.get("x")) or 0.0
            if ts.get("y") is not None:
                y = _length(ts.get("y")) or 0.0
            y += _length(ts.get("dy"), ctx.size) or 0.0
            if ts.text and ts.text.strip():
                lines.append((ts.text, x, y))
        edge = self.edge_index.get(ctx.edge_label, -1) if ctx.edge_label else -1
        for s, tx, ty in lines:
            s = " ".join(s.split())
            if len(s) > MAX_RUN_CHARS:
                s = s[: MAX_RUN_CHARS - 1] + "…"
            px, py = apply(ctx.m, tx, ty)
            if not (COORD_MIN <= px <= COORD_MAX and COORD_MIN <= py <= COORD_MAX):
                raise Refusal("a coordinate is out of range")
            size = min(FONT_SIZE_MAX, max(FONT_SIZE_MIN, ctx.size * d))
            run = TextRun(
                s,
                px,
                py,
                size,
                ctx.anchor,
                ctx.baseline,
                role,
                ctx.bold,
                ctx.box * a,
                ctx.node,
                edge,
            )
            if ctx.edge_label and edge < 0:
                self.pending_labels.append((len(self.items), ctx.edge_label))
            self.add(run)

    def finish(self, width: float, height: float, origin: tuple[float, float]) -> DisplayList:
        # Edge labels drawn before their edge was seen.
        for i, eid in self.pending_labels:
            e = self.edge_index.get(eid, -1)
            it = self.items[i]
            if e >= 0 and isinstance(it, TextRun):
                self.items[i] = TextRun(
                    it.text,
                    it.x,
                    it.y,
                    it.size,
                    it.anchor,
                    it.baseline,
                    it.role,
                    it.bold,
                    it.box,
                    it.node,
                    e,
                )
        nodes = []
        for k, n in enumerate(self.nodes):
            b = self.node_boxes[k]
            box = (b[0], b[1], b[2], b[3]) if b[0] <= b[2] else (0.0, 0.0, 0.0, 0.0)
            nodes.append(HitNode(n.id, box, tuple(self.node_attach[k][:16])))
        edges = []
        for eid, pts in self.edges:
            ends = (
                (_end_node(nodes, pts[0], pts[1]), _end_node(nodes, pts[-2], pts[-1]))
                if pts
                else (-1, -1)
            )
            edges.append(HitEdge(eid, tuple(pts), ends))
        return DisplayList(
            width,
            height,
            origin,
            tuple(self.items),
            tuple(nodes),
            tuple(edges),
            {
                "segments": self.segs,
                "text_runs": self.runs,
                "chars": self.chars,
                "dropped": self.dropped,
            },
        )


ATTACH_SLOP = 24.0
"""
How far outside a node's shape an edge's end may stop and still be that node's:
merman stops an edge short of its node by the marker's margin, 17 units on a class
diagram's inheritance triangle (measured), so 16 attached none of them.
"""


def _end_node(nodes: list[HitNode], x: float, y: float) -> int:
    best, best_d = -1, ATTACH_SLOP
    for k, n in enumerate(nodes):
        for b in (n.box, *n.attach):
            dx = max(b[0] - x, 0.0, x - b[2])
            dy = max(b[1] - y, 0.0, y - b[3])
            dd = math.hypot(dx, dy)
            if dd < best_d or (
                dd == best_d == 0.0 and best >= 0 and _area(n.box) < _area(nodes[best].box)
            ):
                best, best_d = k, dd
    return best


def _area(b: tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _direction(xy: list[float], *, from_start: bool) -> tuple[float, float]:
    pts = [(xy[i], xy[i + 1]) for i in range(0, len(xy), 2)]
    if not from_start:
        pts = pts[::-1]
    p0 = pts[0]
    for q in pts[1:]:
        if abs(q[0] - p0[0]) + abs(q[1] - p0[1]) > 1e-9:
            return (q[0] - p0[0], q[1] - p0[1]) if from_start else (p0[0] - q[0], p0[1] - q[1])
    return (1.0, 0.0)


def _bbox(xy: list[float]) -> tuple[float, float, float, float]:
    xs, ys = xy[0::2], xy[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def rect_path(
    x: float, y: float, w: float, h: float, rx: float | None, ry: float | None
) -> tuple[str, list[float]]:
    if w <= 0 or h <= 0:
        return "", []
    if rx is None and ry is None:
        rx = ry = 0.0
    rx = ry if rx is None else rx
    ry = rx if ry is None else ry
    rx, ry = min(abs(rx or 0.0), w / 2), min(abs(ry or 0.0), h / 2)
    if rx == 0 or ry == 0:
        return "MLLLZ", [x, y, x + w, y, x + w, y + h, x, y + h]
    k = 0.5522847498
    ops = "MLCLCLCLCZ"
    xy = [
        x + rx,
        y,
        x + w - rx,
        y,
        x + w - rx + k * rx,
        y,
        x + w,
        y + ry - k * ry,
        x + w,
        y + ry,
        x + w,
        y + h - ry,
        x + w,
        y + h - ry + k * ry,
        x + w - rx + k * rx,
        y + h,
        x + w - rx,
        y + h,
        x + rx,
        y + h,
        x + rx - k * rx,
        y + h,
        x,
        y + h - ry + k * ry,
        x,
        y + h - ry,
        x,
        y + ry,
        x,
        y + ry - k * ry,
        x + rx - k * rx,
        y,
        x + rx,
        y,
    ]
    return ops, xy


def ellipse_path(cx: float, cy: float, rx: float, ry: float) -> tuple[str, list[float]]:
    if rx <= 0 or ry <= 0:
        return "", []
    k = 0.5522847498
    return "MCCCCZ", [
        cx + rx,
        cy,
        cx + rx,
        cy + k * ry,
        cx + k * rx,
        cy + ry,
        cx,
        cy + ry,
        cx - k * rx,
        cy + ry,
        cx - rx,
        cy + k * ry,
        cx - rx,
        cy,
        cx - rx,
        cy - k * ry,
        cx - k * rx,
        cy - ry,
        cx,
        cy - ry,
        cx + k * rx,
        cy - ry,
        cx + rx,
        cy - k * ry,
        cx + rx,
        cy,
    ]


def flatten_units(
    ops: str, xy: list[float] | tuple[float, ...], scale: float, tol: float = FLATTEN_TOL_PX
) -> list[tuple[list[tuple[float, float]], bool]]:
    """
    Subpaths as polylines at ``scale`` pixels a unit, each with whether it was closed.
    Curves get Wang's step count for ``tol`` pixels, at most ``MAX_CURVE_STEPS``.
    """
    out: list[tuple[list[tuple[float, float]], bool]] = []
    cur: list[tuple[float, float]] = []
    k = 0
    x = y = 0.0
    total = 0
    for op in ops:
        if op == "M":
            if len(cur) > 1:
                out.append((cur, False))
            x, y = xy[k] * scale, xy[k + 1] * scale
            k += 2
            cur = [(x, y)]
        elif op == "L":
            x, y = xy[k] * scale, xy[k + 1] * scale
            k += 2
            cur.append((x, y))
        elif op == "C":
            x1, y1, x2, y2, x3, y3 = (v * scale for v in xy[k : k + 6])
            k += 6
            dd = max(
                math.hypot(x - 2 * x1 + x2, y - 2 * y1 + y2),
                math.hypot(x1 - 2 * x2 + x3, y1 - 2 * y2 + y3),
            )
            n = min(MAX_CURVE_STEPS, max(1, math.ceil(math.sqrt(0.75 * dd / tol))))
            for i in range(1, n + 1):
                t = i / n
                u = 1 - t
                cur.append(
                    (
                        u * u * u * x + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3,
                        u * u * u * y + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3,
                    )
                )
            x, y = x3, y3
        elif op == "Q":
            x1, y1, x2, y2 = (v * scale for v in xy[k : k + 4])
            k += 4
            dd = math.hypot(x - 2 * x1 + x2, y - 2 * y1 + y2)
            n = min(MAX_CURVE_STEPS, max(1, math.ceil(math.sqrt(0.25 * dd / tol))))
            for i in range(1, n + 1):
                t = i / n
                u = 1 - t
                cur.append(
                    (
                        u * u * x + 2 * u * t * x1 + t * t * x2,
                        u * u * y + 2 * u * t * y1 + t * t * y2,
                    )
                )
            x, y = x2, y2
        elif op == "Z":
            if len(cur) > 1:
                out.append((cur, True))
            if cur:
                x, y = cur[0]
            cur = [(x, y)]
        total += 1
        if sum(len(c) for c, _ in out) + len(cur) > MAX_POINTS_PER_ITEM:
            break
    if len(cur) > 1:
        out.append((cur, False))
    return out


def from_svg(svg: str) -> DisplayList:
    """Sanitised SVG to a display list, or ``Refusal``."""
    root = ET.fromstring(svg)
    vb = [float(v) for v in _NUM.findall(root.get("viewBox", ""))]
    w = _length(root.get("width"))
    h = _length(root.get("height"))
    if len(vb) != 4:
        if not (w and h):
            raise Refusal("no size")
        vb = [0.0, 0.0, w, h]
    w, h = w or vb[2], h or vb[3]
    if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE):
        raise Refusal("natural size out of range")
    sx, sy = w / vb[2], h / vb[3]
    s = min(sx, sy)
    m: Affine = (s, 0, 0, s, -vb[0] * s, -vb[1] * s)
    b = _Builder(root)
    ctx = _Ctx(m, -1, -1, None, 14.0, False, ANCHOR_START, BASE_ALPHABETIC, 0.0, False, 0)
    ctx.role = FRAME
    for child in root:
        b.walk(child, ctx)
    dl = b.finish(w, h, (0.0, 0.0))
    bad = validate(dl)
    if bad:
        raise Refusal(f"display list out of bounds: {bad}")
    return dl


def child_layout(source: str) -> tuple[Any, dict[str, float]]:
    """
    In the render child: ``mermaid.layout`` (merman, post-pass, sanitiser), then
    ``from_svg``. Answers the display list, or a reason string, and where the time went.
    """
    sys.path.insert(0, str(ROOT))
    from pptmstr.figures import mermaid
    from pptmstr.figures.sanitise import Sanitised

    t0 = time.perf_counter()
    laid = mermaid.layout(source)
    t1 = time.perf_counter()
    if not isinstance(laid, Sanitised):
        return getattr(laid, "reason", "refused"), {"layout_ms": (t1 - t0) * 1e3}
    try:
        dl = from_svg(laid.svg)
    except Refusal as r:
        return str(r), {"layout_ms": (t1 - t0) * 1e3}
    t2 = time.perf_counter()
    import pickle

    size = len(pickle.dumps(dl))
    return dl, {
        "layout_ms": (t1 - t0) * 1e3,
        "convert_ms": (t2 - t1) * 1e3,
        "pickle_bytes": size,
        "svg_bytes": len(laid.svg),
    }


# ----------------------------------------------------------------------------------
# Polygon and dash helpers (what a native drawing pass needs; checked in selftest)
# ----------------------------------------------------------------------------------


def _clockwise(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    a = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        a += x0 * y1 - x1 * y0
    return pts if a >= 0 else pts[::-1]


def _convex(pts: list[tuple[float, float]]) -> bool:
    n = len(pts)
    if n < 4:
        return True
    sign = 0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        x2, y2 = pts[(i + 2) % n]
        cr = (x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)
        if abs(cr) > 1e-9:
            s = 1 if cr > 0 else -1
            if sign and s != sign:
                return False
            sign = s
    return True


def dashed(
    pts: list[tuple[float, float]], closed: bool, dash: tuple[float, ...]
) -> list[list[tuple[float, float]]] | None:
    """The polyline cut by ``dash`` (pixels), or ``None`` past ``MAX_DASH_PIECES``."""
    if closed:
        pts = pts + [pts[0]]
    pieces: list[list[tuple[float, float]]] = []
    k, left, on = 0, dash[0], True
    cur: list[tuple[float, float]] = [pts[0]]
    for i in range(1, len(pts)):
        (x0, y0), (x1, y1) = pts[i - 1], pts[i]
        seg = math.hypot(x1 - x0, y1 - y0)
        at = 0.0
        while seg - at > left:
            at += left
            t = at / seg
            p = (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            if on:
                cur.append(p)
                pieces.append(cur)
                if len(pieces) > MAX_DASH_PIECES:
                    return None
            cur = [p]
            on = not on
            k = (k + 1) % len(dash)
            left = dash[k]
        left -= seg - at
        if on:
            cur.append((x1, y1))
    if on and len(cur) > 1:
        pieces.append(cur)
    return pieces


# ----------------------------------------------------------------------------------
# Sources
# ----------------------------------------------------------------------------------


def diagrams() -> dict[str, str]:
    """The five families of ``figure_render_probe.py`` and the 21-node board graph."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import ast

    tree = ast.parse((ROOT / "scripts" / "figure_render_probe.py").read_text())
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", "") == "DIAGRAMS" for t in node.targets
        ):
            found = ast.literal_eval(node.value)
    import bundle193_probe

    found["board21"] = bundle193_probe.board_graph()
    return found


def hostile() -> dict[str, str]:
    out = {}
    out["chain-500"] = "flowchart TD\n" + "\n".join(f"    n{i} --> n{i + 1}" for i in range(500))
    out["chain-2000"] = "flowchart TD\n" + "\n".join(f"    n{i} --> n{i + 1}" for i in range(2000))
    out["fan-1000"] = "flowchart LR\n" + "\n".join(f"    hub --> n{i}" for i in range(1000))
    out["label-20k"] = "flowchart TD\n    A[" + "word " * 4000 + "] --> B"
    # Below merman's own limits: how the display list grows.
    for n in (100, 200, 400):
        out[f"chain-{n}"] = "flowchart TD\n" + "\n".join(f"    n{i} --> n{i + 1}" for i in range(n))
    for n in (200, 400):
        out[f"fan-{n}"] = "flowchart LR\n" + "\n".join(f"    hub --> n{i}" for i in range(n))
    import random

    rng = random.Random(1)
    for nodes, links in ((60, 120), (100, 250)):
        out[f"dense-{nodes}x{links}"] = "flowchart TD\n" + "\n".join(
            f"    n{rng.randrange(nodes)} --> n{rng.randrange(nodes)}" for _ in range(links)
        )
    return out


# ----------------------------------------------------------------------------------
# Modes
# ----------------------------------------------------------------------------------


def dump() -> int:
    """Each diagram through a real child: time, size, counts, refusals. No display."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    out: dict[str, Any] = {}
    srcs = {**diagrams(), **hostile()}
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pool.submit(child_layout, srcs["flowchart"]).result()  # warm the child
        for name, src in srcs.items():
            times = []
            got: Any = None
            for _ in range(3 if not name.startswith(("chain", "fan", "label", "dense")) else 1):
                t = time.perf_counter()
                got, timing = pool.submit(child_layout, src).result(timeout=120)
                times.append(((time.perf_counter() - t) * 1e3, timing))
            rec: dict[str, Any] = {
                "round_trip_ms": [round(t, 1) for t, _ in times],
                "timing": {k: round(v, 2) for k, v in times[-1][1].items()},
            }
            if isinstance(got, DisplayList):
                paths = [i for i in got.items if isinstance(i, PathItem)]
                rec.update(
                    items=len(got.items),
                    natural=(round(got.width, 1), round(got.height, 1)),
                    paths=len(paths),
                    text_runs=sum(1 for i in got.items if isinstance(i, TextRun)),
                    segments=got.stats["segments"],
                    chars=got.stats["chars"],
                    dropped=got.stats["dropped"],
                    nodes=len(got.nodes),
                    edges=len(got.edges),
                    edges_with_both_ends=sum(1 for e in got.edges if min(e.ends) >= 0),
                    roles={
                        ROLE_NAMES[r]: sum(1 for p in paths if p.role == r)
                        for r in range(len(ROLE_NAMES))
                    },
                    multi_subpath_fills=sum(1 for p in paths if p.fill and p.ops.count("M") > 1),
                    evenodd=sum(1 for p in paths if p.fill_rule == EVENODD),
                    dashed=sum(1 for p in paths if p.dash),
                    node_ids=[n.id for n in got.nodes][:30],
                )
            else:
                rec["refused"] = got
            out[name] = rec
            print(name, json.dumps(rec)[:600], flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "dump.json").write_text(json.dumps(out, indent=1))
    return 0


# ----------------------------------------------------------------------------------
# Self-test: the parts that are easy to get subtly wrong
# ----------------------------------------------------------------------------------


def selftest() -> int:
    def close(a: list[float] | tuple[float, ...], b: list[float], eps: float = 1e-6) -> bool:
        return len(a) == len(b) and all(abs(x - y) <= eps for x, y in zip(a, b, strict=True))

    # Relative, implicit lineto after M, H/V, S reflection, Z returns to start.
    ops, xy = parse_path("m10 10 20 0 v5 h-5 z l1 1")
    assert ops == "MLLLZL", ops
    assert close(xy, [10, 10, 30, 10, 30, 15, 25, 15, 11, 11]), xy
    ops, xy = parse_path("M0 0 C 0 10 10 10 10 0 S 20 -10 20 0")
    assert ops == "MCC" and close(xy[8:10], [10, -10]), xy
    # Numbers run together: "1.5.5" is 1.5 then .5; exponents.
    ops, xy = parse_path("M1.5.5L1e1-2")
    assert close(xy, [1.5, 0.5, 10, -2]), xy
    # Arc with fused flags; a half circle ends where it says and bulges the right way.
    ops, xy = parse_path("M0 0a5 5 0 0110 0")
    assert ops in ("MCC", "MC"), ops
    assert close(xy[-2:], [10, 0]), xy
    pts = flatten_units(ops, xy, 1.0)[0][0]
    assert min(p[1] for p in pts) < -4.9, "sweep 1 from (0,0) to (10,0) bulges to -y"
    # Malformed: stops, keeps what parsed.
    ops, xy = parse_path("M0 0 L 5 5 L 3")
    assert ops == "ML", ops
    # Transforms: translate then scale applies scale first to the point.
    m = parse_transform("translate(10,20) scale(2)")
    assert close(apply(m, 1, 1), [12, 22])
    m = parse_transform("rotate(90 10 10)")
    assert close(apply(m, 20, 10), [10, 20], 1e-9)
    # Rounded rect is closed and inside its box.
    ops, xy = rect_path(0, 0, 10, 4, 2, None)
    assert ops.endswith("Z") and min(xy) >= 0 and max(xy[0::2]) <= 10 and max(xy[1::2]) <= 4
    # Winding: clockwise on screen (y down) is a positive shoelace sum.
    ccw = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]
    assert _clockwise(ccw) == ccw[::-1]
    assert _convex([(0, 0), (2, 0), (2, 2), (0, 2)]) and not _convex(
        [(0, 0), (2, 0), (1, 1), (2, 2), (0, 2)]
    )
    # Dashes: a 10 px line, 2 on 3 off, gives 2 dashes of 2 px (0-2, 5-7).
    pieces = dashed([(0.0, 0.0), (10.0, 0.0)], False, (2.0, 3.0))
    assert pieces is not None and [(p[0][0], p[-1][0]) for p in pieces] == [
        (0.0, 2.0),
        (5.0, 7.0),
    ], pieces
    # A marker lands at the path end, turned along it.
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" '
        'viewBox="0 0 100 100"><defs><marker id="a" refX="10" refY="5" markerWidth="10" '
        'markerHeight="10" viewBox="0 0 10 10" markerUnits="userSpaceOnUse" orient="auto">'
        '<path d="M0 0 L10 5 L0 10 z"/></marker></defs>'
        '<g class="node default" id="merman-n-A" transform="translate(10,10)">'
        '<rect width="20" height="20"/></g>'
        '<g class="node default" id="merman-n-B" transform="translate(10,70)">'
        '<rect width="20" height="20"/></g>'
        '<path class="flowchart-link" data-id="L_A_B" d="M20 30 L20 70" marker-end="url(#a)"/>'
        '<text x="50" y="50" text-anchor="middle" dominant-baseline="central" '
        'style="font-size:12px">hi</text></svg>'
    )
    dl = from_svg(svg)
    marker = [i for i in dl.items if isinstance(i, PathItem) and i.role == MARKER][0]
    tip = max(range(0, len(marker.xy), 2), key=lambda i: marker.xy[i + 1])
    assert close(marker.xy[tip : tip + 2], [20, 70], 1e-6), marker.xy
    assert marker.edge == 0
    assert [n.id for n in dl.nodes] == ["n-A", "n-B"] and dl.edges[0].ends == (0, 1), dl.edges
    t = [i for i in dl.items if isinstance(i, TextRun)][0]
    assert (t.text, t.anchor, t.baseline, t.size) == ("hi", ANCHOR_MIDDLE, BASE_CENTRAL, 12.0)
    # Bounds: a coordinate out of range refuses; a long run is cut, not refused.
    try:
        from_svg(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
            '<path d="M0 0 L1e9 0"/></svg>'
        )
        raise AssertionError("out-of-range coordinate passed")
    except Refusal:
        pass
    long = from_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><text x="0" y="5">'
        + "x" * 5000
        + "</text></svg>"
    )
    assert len(long.items[0].text) == MAX_RUN_CHARS  # type: ignore[union-attr]
    many_nodes = "".join(
        f'<g class="node" id="merman-n{i}"><rect width="1" height="1"/></g>'
        for i in range(MAX_NODES + 1)
    )
    try:
        from_svg(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">{many_nodes}</svg>'
        )
        raise AssertionError("node cap passed")
    except Refusal:
        pass
    # validate catches what a broken child might send.
    bad = DisplayList(
        10,
        10,
        (0, 0),
        (PathItem(NODE, True, 0, True, 999.0, 0, 0, (), "ML", (0, 0, 1, 1), (0, 0, 1, 1)),),
        (),
        (),
    )
    assert validate(bad) == "path"
    print("selftest: ok")
    return 0


if __name__ == "__main__":
    modes = {"selftest": selftest, "dump": dump}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        print(f"usage: {Path(sys.argv[0]).name} {{{'|'.join(modes)}}}", file=sys.stderr)
        sys.exit(2)
    sys.exit(modes[sys.argv[1]]())
