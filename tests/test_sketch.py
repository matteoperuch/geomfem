"""Test dello schizzo 2D senza finestra: regioni, quote, estrusione e salvataggio.

Aree e volumi attesi sono calcolati a mano.
"""
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from OCP.gp import gp_Dir, gp_Pnt

from femsimp.gui import files, ops, query
from femsimp.gui.document import FACE, Body, Document, Topology
from femsimp.gui.sketch import Sketch, is_large

XY = Sketch.on_plane(gp_Pnt(), gp_Dir(0, 0, 1))
SLOT = [("line", (0, 0), (30, 0)), ("arc", (30, 0), (30, 10), (35, 5)),
        ("line", (30, 10), (0, 10)), ("arc", (0, 10), (0, 0), (-5, 5))]


def rect(x0, y0, x1, y1):
    """Quattro linee che formano un rettangolo."""
    p = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [("line", p[k], p[(k + 1) % 4]) for k in range(4)]


def regions(s):
    """Facce delle regioni chiuse di uno schizzo."""
    t = Topology(s.shape())
    return [t.sub(FACE, i) for i in range(1, t.count(FACE) + 1)]


def areas(s):
    """Aree delle regioni, in ordine crescente."""
    return sorted(query.area(f) for f in regions(s))


@pytest.mark.parametrize("curves, expected", [
    ([], []),
    ([("line", (0, 0), (5, 5))], []),
    (rect(0, 0, 40, 20), [800]),
    (rect(0, 0, 40, 20) + [("circle", (10, 10), 5)], [25 * math.pi, 800 - 25 * math.pi]),
    ([("circle", (0, 0), 5), ("circle", (0, 0), 10)], [25 * math.pi, 75 * math.pi]),
    (rect(0, 0, 40, 20) + [("line", (-5, 10), (45, 10))], [400, 400]),
    (SLOT, [300 + 25 * math.pi]),
])
def test_regions(curves, expected):
    """Contorni chiusi, fori, curve che si incrociano e contorni aperti."""
    assert areas(XY.add(curves)) == pytest.approx(sorted(expected), rel=1e-6)


def test_crossing_circles():
    """Due cerchi uguali che si intersecano danno tre regioni: due lune e la lente."""
    lens = 100 * (2 * math.pi / 3 - math.sqrt(3) / 2)
    moon = 100 * math.pi - lens
    s = XY.add([("circle", (0, 0), 10), ("circle", (10, 0), 10)])
    assert areas(s) == pytest.approx(sorted([lens, moon, moon]), rel=1e-6)
    assert sum(name == "Intersezione" for _, name in s.snaps()) == 2


def test_dimensions_keep_the_shape():
    """Cambiare una quota non apre il contorno: rettangolo e asola restano tali."""
    r = XY.add(rect(0, 0, 40, 20))
    assert areas(r.set_line(0, 55, 0)) == pytest.approx([1100])
    assert areas(r.set_line(1, 7, 90)) == pytest.approx([280])
    assert areas(XY.add(SLOT).set_line(0, 50, 0)) == pytest.approx([500 + 25 * math.pi])
    c = XY.add([("circle", (0, 0), 5)])
    assert areas(c.set_radius(0, 10)) == pytest.approx([100 * math.pi])


def test_arc_radius():
    """Un arco tiene gli estremi; un raggio più corto della semicorda è impossibile."""
    s = XY.add([("arc", (0, 0), (10, 0), (5, 8))])
    assert is_large(s.curves[0])
    assert s.set_radius(0, 20).curves[0][1:3] == ((0, 0), (10, 0))
    assert s.set_radius(0, 3) is None


@pytest.mark.parametrize("normal", [(0, 0, 1), (0, -1, 0), (1, 0, 0), (1, 1, 1)])
def test_planes(normal):
    """Su ogni piano le facce guardano lungo la normale e le coordinate tornano indietro."""
    s = Sketch.on_plane(gp_Pnt(3, -7, 2), gp_Dir(*normal)).add(rect(0, 0, 4, 2))
    (f,) = regions(s)
    assert query.center_normal(f)[1].IsEqual(gp_Dir(*normal), 1e-9)
    p, d = s.to_plane(s.to_world((3, 1)))
    assert (*p, d) == pytest.approx((3, 1, 0), abs=1e-9)


def test_move_body_moves_the_sketch():
    """Spostando il corpo il piano lo segue: la forma ricalcolata coincide con quella spostata."""
    s = XY.add(rect(0, 0, 40, 20))
    b = Body("Schizzo1", s.shape(), sketch=s)
    b.move(ops.translation(5, 6, 7))
    assert query.bbox(b.shape) == pytest.approx((5, 6, 7, 45, 26, 7), abs=1e-3)
    assert query.bbox(b.sketch.shape()) == pytest.approx(query.bbox(b.shape), abs=1e-3)


def test_circle_center():
    """Il centro si trova sui bordi di un cilindro, non sulla generatrice."""
    t = Topology(ops.cylinder(10, 5, at=(1, 2, 0)))
    found = [query.circle_center(t.sub("edge", i)) for i in range(1, t.count("edge") + 1)]
    assert sorted(p.Z() for p in found if p) == pytest.approx([0, 5])
    assert found.count(None) == 1


def test_region_targets():
    """Estrusione di una regione poggiata su un cubo: verso fuori aggiunge, verso dentro toglie."""
    cube, far = ops.box(20, 20, 20), ops.box(5, 5, 5, at=(100, 0, 0))
    (top,) = regions(Sketch.on_plane(gp_Pnt(0, 0, 20), gp_Dir(0, 0, 1)).add([("circle", (0, 0), 5)]))
    (away,) = regions(Sketch.on_plane(gp_Pnt(0, 0, 60), gp_Dir(0, 0, 1)).add([("circle", (0, 0), 5)]))
    both = [far, cube]
    assert ops.region_targets(top, 8, "auto", both) == ("add", [1])
    assert ops.region_targets(top, -8, "auto", both) == ("cut", [1])
    assert ops.region_targets(top, 8, "new", both) == ("new", [])
    assert ops.region_targets(away, 8, "auto", both) == ("new", [])
    assert ops.region_targets(away, -50, "cut", both) == ("cut", [1])
    for mode in ("add", "cut"):
        with pytest.raises(ops.OpError):
            ops.region_targets(away, 8, mode, both)


def test_project_round_trip(tmp_path):
    """Lo schizzo si salva nel progetto con le sue curve, ma non finisce nello STEP dei solidi."""
    s = XY.add(SLOT)
    assert Sketch.from_json(json.loads(json.dumps(s.to_json()))) == s
    doc = Document()
    doc.add_body(s.shape(), "Schizzo1").sketch = s
    doc.add_body(ops.box(20, 20, 20), "Cubo")
    files.save_document(doc, tmp_path / "p.femcad")
    back = files.open_document(tmp_path / "p.femcad")
    assert [b.sketch for b in back.bodies()] == [s, None]
    files.save_document(doc, tmp_path / "p.step")
    assert [b.name for b in files.open_document(tmp_path / "p.step").bodies()] == ["Cubo"]
