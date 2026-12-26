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

from femsimp.gui import files, ops, query, sketch_ops as so
from femsimp.gui.document import FACE, Body, Document, Topology
from femsimp.gui.sketch import Sketch, arc_circle, is_large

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


# ------------------------------------------------- Offset, Taglia, Raccorda

def line(x0, y0, x1, y1):
    """Linea tra due punti."""
    return "line", (x0, y0), (x1, y1)


def test_trim_between_intersections():
    """Tra due intersezioni sparisce il tratto, con una sola la coda, senza nessuna la curva."""
    cross = [line(10, -5, 10, 5), line(20, -5, 20, 5)]
    s = XY.add([line(0, 0, 30, 0), *cross])
    assert so.trim(s, 0, (15, 0)).curves[:2] == (line(0, 0, 10, 0), line(20, 0, 30, 0))
    assert so.trim(s, 0, (25, 0)).curves[0] == line(0, 0, 20, 0)
    assert so.trim(XY.add([line(0, 0, 30, 0)]), 0, (15, 0)).curves == ()


def test_trim_circles():
    """Tagliando le parti interne di due cerchi resta il contorno dell'unione."""
    s = XY.add([("circle", (0, 0), 10), ("circle", (10, 0), 10)])
    s = so.trim(so.trim(s, 0, (10, 0)), 1, (0, 0))
    lens = 100 * (2 * math.pi / 3 - math.sqrt(3) / 2)
    assert areas(s) == pytest.approx([200 * math.pi - lens])
    half = so.trim(XY.add([("circle", (0, 0), 10), line(-20, 0, 20, 0)]), 0, (0, 10))
    assert areas(half) == pytest.approx([50 * math.pi])


def test_trim_keeps_arc_side():
    """Un arco tagliato resta sullo stesso cerchio e dalla stessa parte, in tutti e due i versi."""
    for arc in (("arc", (20, 0), (20, 20), (30, 10)), ("arc", (20, 20), (20, 0), (30, 10))):
        s = so.trim(XY.add([arc, line(15, 10, 40, 10)]), 0, (27, 3))
        _, a, b, m = s.curves[0]
        assert {tuple(round(c, 6) for c in p) for p in (a, b)} == {(30, 10), (20, 20)}
        assert math.dist(m, (20, 10)) == pytest.approx(10) and m[0] > 20 and m[1] > 10


def test_trim_spline_keeps_shape():
    """Il pezzo di spline che resta coincide con l'originale; anche dopo salvataggio e lettura."""
    spline = "spline", ((0, 0), (10, 10), (20, -10), (30, 0))
    s = so.trim(XY.add([spline, line(12, -20, 12, 20)]), 0, (25, 0))
    s = Sketch.from_json(json.loads(json.dumps(s.to_json())))
    old, new = so.Path(spline), so.Path(s.curves[0])
    assert new.at(new.t1)[0] == pytest.approx(12)
    assert max(math.dist(old.at(new.t1 * k / 20), new.at(new.t1 * k / 20)) for k in range(21)) < 1e-9


def test_fillet_corners():
    """Quattro raccordi su un rettangolo tolgono (4 - pi) r^2."""
    s = XY.add(rect(0, 0, 40, 20))
    for p in ((0, 0), (40, 0), (40, 20), (0, 20)):
        _, i, k = so.corner(s, p, 1)
        s, _ = so.fillet(s, i, k, 5, (p, p))
    assert areas(s) == pytest.approx([800 - (4 - math.pi) * 25])


def test_fillet_two_curves():
    """Linee che si incrociano si accorciano sulla parte cliccata, linee staccate si allungano."""
    s = XY.add([line(-20, 0, 20, 0), line(0, -20, 0, 20)])
    new, arc = so.fillet(s, 0, 1, 5, ((-10, 0), (0, 10)))
    assert arc[1:3] == ((-5, 0), (0, 5))
    assert new.curves[:2] == (line(-20, 0, -5, 0), line(0, 5, 0, 20))
    new, _ = so.fillet(XY.add([line(5, 0, 20, 0), line(0, 3, 0, 20)]), 0, 1, 2, ((10, 0), (0, 10)))
    assert new.curves[:2] == (line(2, 0, 20, 0), line(0, 2, 0, 20))


def test_fillet_line_and_arc():
    """Raccordo tra una linea e un arco: tangente a tutti e due."""
    s = XY.add([line(0, 0, 20, 0), ("arc", (20, 0), (30, 10), (30 - 50 ** .5, 50 ** .5))])
    _, arc = so.fillet(s, 0, 1, 3, ((10, 0), (30, 10)))
    x = 30 - math.sqrt(13 ** 2 - 3 ** 2)            # centro: 3 sopra la linea, 13 dal centro dell'arco
    c, r = arc_circle(*arc[1:])
    assert (*c, r) == pytest.approx((x, 3, 3))


def test_fillet_errors():
    """Raggio troppo grande, spline e curva con se stessa danno un messaggio."""
    s = XY.add(rect(0, 0, 40, 20) + [("spline", ((0, 0), (-5, -5), (-9, 0)))])
    for i, k, r in ((0, 1, 50), (0, 4, 1), (0, 0, 1)):
        with pytest.raises(so.SketchError):
            so.fillet(s, i, k, r, ((40, 0), (40, 0)))


def test_offset_closed_chain():
    """Offset di un rettangolo e di un'asola, verso fuori e verso dentro."""
    s = XY.add(rect(0, 0, 40, 20))
    items = so.chain(s, 2)
    assert len(items) == 4
    assert so.side(s, items, (20, 30)) == (pytest.approx(10), 1)
    assert so.side(s, items, (20, 18)) == (pytest.approx(2), -1)
    assert areas(XY.add(so.offset(s, items, 3))) == pytest.approx([46 * 26])
    assert areas(XY.add(so.offset(s, items, 3, sharp=False))) == pytest.approx([800 + 360 + 9 * math.pi])
    assert areas(XY.add(so.offset(s, items, -3))) == pytest.approx([34 * 14])
    with pytest.raises(so.SketchError):
        so.offset(s, items, -11)
    slot = XY.add(SLOT)
    assert areas(XY.add(so.offset(slot, so.chain(slot, 0), 2))) == pytest.approx([30 * 14 + 49 * math.pi])


def test_offset_side_of_open_curves():
    """Per linee e archi l'offset cade dalla parte indicata da `side`, in tutti e due i versi."""
    cases = [(line(0, 0, 10, 0), (5, 1)), (line(10, 0, 0, 0), (5, 1)),
             (("arc", (0, 0), (10, 0), (5, 5)), (5, 6)), (("arc", (10, 0), (0, 0), (5, 5)), (5, 6)),
             (("arc", (0, 0), (10, 0), (5, 5)), (5, 4)), (("circle", (5, 0), 5), (5, 4))]
    for curve, p in cases:
        s = XY.add([curve])
        d, way = so.side(s, [(0, False)], p)
        assert d == pytest.approx(1)
        assert XY.add(so.offset(s, [(0, False)], d * way)).nearest(p)[1] < 1e-6, (curve, p)


def test_offset_open_chain():
    """Catena aperta di due linee: gli spigoli si prolungano fino a incontrarsi."""
    s = XY.add([line(0, 0, 40, 0), line(40, 20, 40, 0)])
    items = so.chain(s, 1)
    d, way = so.side(s, items, (41, -1))            # fuori dall'angolo
    out = so.offset(s, items, 3 * way)
    assert any(math.dist(e, (43, -3)) < 1e-6 for c in out for e in c[1:])
    assert sum(math.dist(*c[1:]) for c in out) == pytest.approx(43 + 23)


def test_offset_spline():
    """I punti dell'offset di una spline distano tutti quanto richiesto."""
    s = XY.add([("spline", ((0, 0), (10, 5), (20, 0)))])
    for c in so.offset(s, [(0, False)], 2):
        path = so.Path(c)
        for k in range(11):
            assert s.nearest(path.at(path.t0 + (path.t1 - path.t0) * k / 10))[1] == pytest.approx(2, abs=1e-3)
