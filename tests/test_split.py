"""Test di Dividi: corpi, facce e lati. Volumi e aree attesi sono calcolati a mano."""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from OCP.gp import gp_Dir, gp_Pnt

from femsimp.gui import ops, query
from femsimp.gui.document import EDGE, FACE, VERTEX, Topology
from femsimp.gui.sketch import Sketch

X, Z = gp_Dir(1, 0, 0), gp_Dir(0, 0, 1)
CUBE = ops.box(20, 20, 20)          # base centrata sull'origine, z da 0 a 20


def counts(shape):
    """Numero di facce, spigoli e vertici."""
    t = Topology(shape)
    return t.count(FACE), t.count(EDGE), t.count(VERTEX)


def face(shape, normal):
    """Indice della prima faccia piana con la normale data."""
    t = Topology(shape)
    return next(i for i in range(1, t.count(FACE) + 1) if query.surface(t.sub(FACE, i))["type"] == "Piano"
                and query.center_normal(t.sub(FACE, i))[1].IsEqual(normal, 1e-6))


def curved(shape):
    """Prima faccia non piana."""
    t = Topology(shape)
    return next(t.sub(FACE, i) for i in range(1, t.count(FACE) + 1) if query.surface(t.sub(FACE, i))["type"] != "Piano")


def volumes(parts):
    """Volumi in ordine crescente."""
    return sorted(map(query.volume, parts))


def test_body_with_plane():
    """Un piano a x = 2 divide il cubo in 12 e 8 mm."""
    assert volumes(ops.split(CUBE, gp_Pnt(2, 0, 0), X)) == pytest.approx([3200, 4800])
    with pytest.raises(ops.OpError):
        ops.split(CUBE, gp_Pnt(50, 0, 0), X)


@pytest.mark.parametrize("tool, inner", [
    (ops.cylinder(10, 5, at=(0, 0, 40)), 25 * math.pi * 20),
    (ops.sphere(10), 2 / 3 * math.pi * 125),
    (ops.cone(10, 5, 10), math.pi * 20 / 3 * 25),
])
def test_body_with_extended_surface(tool, inner):
    """Cilindro, sfera e cono si prolungano fino ad attraversare il cubo."""
    parts = ops.split_body(CUBE, ops.extended(curved(tool), CUBE))
    assert volumes(parts) == pytest.approx([inner, 8000 - inner], rel=1e-5)


def test_surface_body():
    """Un corpo superficie si divide in pezzi separati; una scatola aperta resta collegata per parte."""
    t = Topology(CUBE)
    top = t.sub(FACE, face(CUBE, Z))
    assert sorted(map(query.area, ops.split(top, gp_Pnt(2, 0, 0), X))) == pytest.approx([160, 240])
    from femsimp.gui.files import compound
    tray = compound([t.sub(FACE, i) for i in range(1, 7) if i != face(CUBE, Z)])
    assert sorted(map(query.area, ops.split(tray, gp_Pnt(2, 0, 0), X))) == pytest.approx([880, 1120])


def test_face_with_plane():
    """Si divide solo la faccia scelta: una faccia, tre spigoli e due vertici in più."""
    out = ops.split_faces(CUBE, [face(CUBE, Z)], ops.cutting_plane(CUBE, gp_Pnt(2, 0, 0), X))
    assert counts(out) == (7, 15, 10)
    assert query.volume(out) == pytest.approx(8000)


def test_face_with_sketch():
    """Un cerchio chiuso divide la faccia; una linea che si ferma a metà no."""
    s = Sketch.on_plane(gp_Pnt(0, 0, 20), Z)
    circle = ops.curtain(s.add([("circle", (0, 0), 5)]).shape(), Z, CUBE)
    out = ops.split_faces(CUBE, [face(CUBE, Z)], circle)
    t = Topology(out)
    assert any(query.area(t.sub(FACE, i)) == pytest.approx(25 * math.pi) for i in range(1, 8))
    half = ops.curtain(s.add([("line", (-20, 0), (0, 0))]).shape(), Z, CUBE)
    with pytest.raises(ops.OpError):
        ops.split_faces(CUBE, [face(CUBE, Z)], half)


def test_edges():
    """Parti uguali, percentuale e distanza dall'uno o dall'altro estremo."""
    e = Topology(CUBE).sub(EDGE, 1)
    assert counts(ops.split_edges(CUBE, ops.edge_points(e, "parts", 4))) == (6, 15, 11)
    (a,), (b,) = ops.edge_points(e, "ratio", 25), ops.edge_points(e, "length", 5)
    (c,) = ops.edge_points(e, "length", 15, flip=True)
    assert a.Distance(b) < 1e-9 and a.Distance(c) < 1e-9
    rim = ops.cylinder(10, 5)
    circle = next(k for k in range(1, 4) if query.circle_center(Topology(rim).sub(EDGE, k)))
    out = ops.split_edges(rim, ops.edge_points(Topology(rim).sub(EDGE, circle), "parts", 3))
    assert counts(out) == (3, 5, 4)
    for value in (0, 20, 30):
        with pytest.raises(ops.OpError):
            ops.edge_points(e, "length", value)


def test_divisions_survive_other_operations():
    """Un foro in un'altra zona non cancella la divisione; una faccia tirata si fonde con i fianchi."""
    cut = ops.split_faces(CUBE, [face(CUBE, Z)], ops.cutting_plane(CUBE, gp_Pnt(2, 0, 0), X))
    hole = ops.cylinder(4, 60, at=(-5, 0, -5))
    assert counts(ops.combine(cut, [hole], "subtract"))[0] == counts(ops.combine(CUBE, [hole], "subtract"))[0] + 1
    step = ops.pull_face(cut, Topology(cut).sub(FACE, face(cut, Z)), 5)
    assert counts(step) == (8, 18, 12)              # un gradino, senza spigoli superflui
