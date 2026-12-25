"""Test della parte dell'interfaccia che non richiede Qt.

Come in test_pipeline.py, ogni operazione che cambia la geometria viene
confrontata con un volume calcolato a mano.
"""
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from OCP.gp import gp_Dir, gp_Pnt

from femsimp.cadio import CadIOError
from femsimp.gui import files, ops, power, query
from femsimp.gui.document import BODY, EDGE, FACE, Component, Document, NamedView, Ref, Topology
from make_assembly import make_assembly
from make_sample import make_bracket


# ----------------------------------------------------------------- utilità

def face_at(shape, axis, value):
    """Prima faccia piana con la normale lungo `axis` (0, 1, 2) alla quota `value`."""
    t = Topology(shape)
    for i in range(1, t.count(FACE) + 1):
        f = t.sub(FACE, i)
        if query.surface(f)["type"] == "Piano":
            p, n = query.center_normal(f)
            if abs(abs(n.Coord(axis + 1)) - 1) < 1e-6 and abs(p.Coord(axis + 1) - value) < 1e-6:
                return f
    raise AssertionError("faccia non trovata")


def cylinder_face(shape, radius):
    """Prima faccia cilindrica con il raggio dato."""
    t = Topology(shape)
    return next(f for f in (t.sub(FACE, i) for i in range(1, t.count(FACE) + 1))
                if query.surface(f)["type"] == "Cilindro" and abs(query.surface(f)["radius"] - radius) < 1e-6)


def holed():
    """Blocco 40 x 40 x 10 con un foro Ø10 al centro."""
    return ops.combine(ops.box(40, 40, 10), [ops.cylinder(10, 12, (0, 0, -1))], "subtract")


@pytest.fixture(scope="module")
def assembly(tmp_path_factory):
    """Percorso di uno STEP con l'assieme di esempio."""
    p = tmp_path_factory.mktemp("asm") / "assieme.step"
    files.save_document(make_assembly(), p)
    return p


# ------------------------------------------------------------------ Tira

@pytest.mark.parametrize("dist, mode, expected", [
    (5, "auto", 10 * 10 * 15), (-4, "auto", 10 * 10 * 6), (3, "new", 300)])
def test_pull_plane(dist, mode, expected):
    """Tirare la faccia superiore di un cubo aggiunge, toglie o crea un corpo."""
    b = ops.box(10, 10, 10)
    out = ops.pull_face(b, face_at(b, 2, 10), dist, mode)
    assert query.volume(out) == pytest.approx(expected)
    assert Topology(out).count(FACE) == 6      # nessuno spigolo residuo


def test_pull_cylinder():
    """Un valore positivo aggiunge materiale: l'albero cresce, il foro si stringe."""
    c = ops.cylinder(10, 20)
    assert query.volume(ops.pull_face(c, cylinder_face(c, 5), 1)) == pytest.approx(math.pi * 36 * 20)
    h = holed()
    assert query.volume(ops.pull_face(h, cylinder_face(h, 5), 1)) == pytest.approx(16000 - math.pi * 16 * 10)


def test_pull_refuses_fillet():
    """L'offset di un raccordo si propagherebbe a tutto il pezzo: deve essere rifiutato."""
    b = make_bracket()
    with pytest.raises(ops.OpError, match="tangente"):
        ops.pull_face(b, cylinder_face(b, 1.5), 1)


def test_pull_next_to_fillets_is_valid():
    """Caso in cui l'unione delle facce darebbe un solido non valido (vedi ops._unify)."""
    b = make_bracket()
    out = ops.pull_face(b, face_at(b, 2, 0), 1)
    assert query.is_valid(out)
    assert query.volume(out) - query.volume(b) == pytest.approx(query.area(face_at(b, 2, 0)), rel=1e-6)


# --------------------------------------------------------- altre operazioni

def test_round_and_chamfer():
    """Raccordo e smusso di un solo spigolo lungo 10."""
    b = ops.box(10, 10, 10)
    e = [Topology(b).sub(EDGE, 1)]
    assert query.volume(ops.round_edges(b, e, 2)) == pytest.approx(1000 - (4 - math.pi) * 10)
    assert query.volume(ops.chamfer_edges(b, e, 2)) == pytest.approx(1000 - 2 * 10)


def test_impossible_round_is_reported():
    """Un raggio troppo grande dà un messaggio, non un'eccezione di OCCT."""
    b = ops.box(10, 10, 10)
    with pytest.raises(ops.OpError):
        ops.round_edges(b, [Topology(b).sub(EDGE, 1)], 50)


def test_fill_removes_hole():
    """Riempi chiude il foro e riporta il blocco pieno."""
    h = holed()
    out = ops.fill(h, [Topology(h).index(FACE, cylinder_face(h, 5))])
    assert query.volume(out) == pytest.approx(16000)


def test_fill_reports_when_nothing_changes():
    """Il solo fondo di un foro non si può togliere: va detto, non finto."""
    h = ops.combine(ops.box(40, 40, 10), [ops.cylinder(1, 9, (0, 0, 4))], "subtract")
    bottom = Topology(h).index(FACE, face_at(h, 2, 4))
    with pytest.raises(ops.OpError):
        ops.fill(h, [bottom])
    with pytest.raises(ops.OpError):
        ops.remove_small_faces(h, [bottom])


def _small(shape, area, width=0.0):
    """Indici delle facce piccole di una shape, trovati come fa lo strumento."""
    doc = Document()
    b = doc.add_body(shape)
    return [r.index for r in power.search_small_faces(doc, area, b.id, width)]


def test_small_faces_search():
    """Larghezza esatta su un rettangolo; una striscia lunga si trova solo per larghezza."""
    b = ops.box(40, 40, 10)
    assert query.face_width(face_at(b, 0, 20)) == pytest.approx(10)
    c = ops.chamfer_edges(b, [Topology(b).sub(EDGE, 1)], 0.05)      # larga 0,07
    assert _small(c, 0.5) == []
    assert len(_small(c, 0, 0.1)) == 1
    assert _small(c, 0, 0) == []                                    # zero = criterio spento


def test_small_faces_removal():
    """Smusso minuscolo, frammenti complanari e una sporgenza: tornano i volumi esatti."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    b = ops.box(40, 40, 10)
    bump = [ops.box(0.5, 0.5, 0.2, (5, 5, 10))]
    chamfer = ops.chamfer_edges(b, [Topology(b).sub(EDGE, 1)], 0.05)
    strip = BRepAlgoAPI_Fuse(b, ops.box(0.05, 40, 10, (20.025, 0, 0))).Shape()     # senza unire le facce
    for shape, n, volume in ((chamfer, 1, 16000), (strip, 4, 16000 + 0.05 * 40 * 10),
                             (ops.combine(b, bump, "unite"), 5, 16000)):
        small = _small(shape, 0.5, 0.1)
        assert len(small) == n
        out, removed, left = ops.remove_small_faces(shape, small)
        assert (removed, left) == (n, [])
        assert query.volume(out) == pytest.approx(volume, abs=1e-6)
        assert Topology(out).count(FACE) == 6


def test_small_faces_partial():
    """Una faccia impossibile non blocca le altre e viene restituita."""
    b = ops.combine(ops.box(40, 40, 10), [ops.box(0.5, 0.5, 0.2, (5, 5, 10))], "unite")
    b = ops.combine(b, [ops.cylinder(1, 9, (-5, 0, 4))], "subtract")
    small = _small(b, 1)                       # 5 della sporgenza e il fondo del foro
    assert len(small) == 6
    out, removed, left = ops.remove_small_faces(b, small)
    assert removed == 5 and len(left) == 1
    assert query.area(Topology(out).sub(FACE, left[0])) == pytest.approx(math.pi / 4)
    assert query.volume(out) == pytest.approx(16000 - math.pi / 4 * 6)


def test_combine_split_shell_mirror():
    """Booleane, divisione, svuotamento e specchio con volumi esatti."""
    a, b = ops.box(10, 10, 10), ops.box(10, 10, 10, (5, 0, 0))
    for op, v in (("unite", 1500), ("subtract", 500), ("intersect", 500)):
        assert query.volume(ops.combine(a, [b], op)) == pytest.approx(v)
    parts = ops.split(a, gp_Pnt(2, 0, 0), gp_Dir(1, 0, 0))
    assert sorted(round(query.volume(p)) for p in parts) == [300, 700]
    with pytest.raises(ops.OpError):
        ops.split(a, gp_Pnt(50, 0, 0), gp_Dir(1, 0, 0))
    assert query.volume(ops.shell(a, [face_at(a, 2, 10)], 1)) == pytest.approx(1000 - 8 * 8 * 9)
    m = ops.mirror(ops.box(10, 10, 10, (20, 0, 0)), gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0))
    assert query.bbox(m)[0] == pytest.approx(-25) and query.volume(m) == pytest.approx(1000)


def test_measure():
    """Distanza tra due facce parallele e angolo tra due piani ortogonali."""
    b = ops.box(10, 20, 30)
    m = query.measure(FACE, face_at(b, 2, 0), FACE, face_at(b, 2, 30))
    assert m["distance"] == pytest.approx(30) and m["angle"] == pytest.approx(0)
    assert query.measure(FACE, face_at(b, 2, 0), FACE, face_at(b, 0, 5))["angle"] == pytest.approx(90)


# -------------------------------------------------------- Power Selection

def test_power_selection():
    """Da un foro Ø6 si trovano gli altri tre, e le ricerche con soglia contano giusto."""
    doc = Document()
    b = doc.add_body(make_bracket())
    ref = Ref(b.id, FACE, b.topo.index(FACE, next(
        f for f in (b.topo.sub(FACE, i) for i in range(1, 28))
        if query.surface(f)["concave"] and abs(query.surface(f)["radius"] - 3) < 1e-6)))
    found = {c.label: len(c.refs) for c in power.similar(doc, ref)}
    assert found["Fori Ø6"] == 4
    assert found["Stesso raggio (R3)"] == 8           # 4 fori e 4 raccordi verticali
    assert len(power.search_holes(doc, 6)) == 8       # 4 passanti + 2 ciechi con il fondo
    assert len(power.search_fillets(doc, 3)) == 12
    b.visible = False
    assert power.search_holes(doc, 6) == []           # i corpi nascosti non contano


def test_tangent_chain():
    """Il bordo superiore della piastra raccordata è una catena di 8 spigoli."""
    t = Topology(make_bracket())
    chains = {len(ops.tangent_chain(t, i)) for i in range(1, t.count(EDGE) + 1)}
    assert 8 in chains
    box = Topology(ops.box(1, 1, 1))
    assert ops.tangent_chain(box, 1) == [1]


# -------------------------------------------------------------- documento

def test_undo_restores_geometry_and_groups():
    """Annulla e ripeti riportano geometria, gruppi e albero."""
    doc = Document()
    b = doc.add_body(holed())
    doc.make_group("foro", [Ref(b.id, FACE, b.topo.index(FACE, cylinder_face(b.shape, 5)))])
    doc.checkpoint("Riempi")
    b.shape = ops.fill(b.shape, [r.index for r in doc.group_refs(doc.groups[0])])
    assert doc.group_refs(doc.groups[0]) == []        # la faccia non esiste più
    assert doc.undo() == "Riempi"
    assert len(doc.group_refs(doc.groups[0])) == 1
    assert query.volume(doc.bodies()[0].shape) == pytest.approx(16000 - math.pi * 25 * 10)
    doc.redo()
    assert query.volume(doc.bodies()[0].shape) == pytest.approx(16000)


def test_tree_moves():
    """Un componente non può finire dentro sé stesso; un corpo cambia componente."""
    doc = Document()
    a, c = Component("A"), Component("C")
    doc.root.children.append(a)
    a.children.append(c)
    b = doc.add_body(ops.box(1, 1, 1))
    assert not doc.move_node(a.id, c.id)
    assert doc.move_node(b.id, c.id) and doc.parent(b.id) is c
    a.visible = False
    assert not doc.is_shown(b.id)


# ------------------------------------------------------------------- file

def _outline(comp):
    """Struttura dell'albero in liste annidate di nomi."""
    return [[c.name, _outline(c)] if isinstance(c, Component) else c.name for c in comp.children]


def test_step_keeps_tree_names_colors(assembly):
    """STEP: albero, nomi, colori, posizioni e volumi sopravvivono al giro completo."""
    src, doc = make_assembly(), files.open_document(assembly)
    assert doc.root.name == "Riduttore" and _outline(doc.root) == _outline(src.root)
    for a, b in zip(src.bodies(), doc.bodies()):
        assert b.color == pytest.approx(a.color, abs=1e-3)
        assert query.volume(b.shape) == pytest.approx(query.volume(a.shape), rel=1e-6)
        assert query.bbox(b.shape) == pytest.approx(query.bbox(a.shape), abs=1e-3)


def test_project_roundtrip(tmp_path):
    """.femcad: conserva anche gruppi, viste, visibilità e materiale."""
    doc = make_assembly()
    plate = doc.bodies()[0]
    plate.visible, plate.material, plate.opacity = False, "Ghisa", 0.5
    doc.make_group("facce", [Ref(plate.id, FACE, 3), Ref(plate.id, FACE, 7), Ref(plate.id, BODY)])
    cam = {"eye": [1, 2, 3], "center": [0, 0, 0], "up": [0, 0, 1], "scale": 10, "perspective": False}
    doc.views.append(NamedView("fronte", cam))
    out = files.open_document(files.save_document(doc, tmp_path / "p.femcad"))
    b = out.bodies()[0]
    assert (b.name, b.visible, b.material, b.opacity) == ("Piastra", False, "Ghisa", 0.5)
    assert [(r.kind, r.index) for r in out.group_refs(out.groups[0])] == [(FACE, 3), (FACE, 7), (BODY, 0)]
    assert out.views[0].camera == cam
    assert not list(tmp_path.glob("*.part"))


def test_file_errors(tmp_path):
    """File mancante, formato sconosciuto, progetto rovinato, documento vuoto."""
    bad = tmp_path / "x.femcad"
    bad.write_text("non è uno zip")
    for p in (tmp_path / "manca.step", bad):
        with pytest.raises(CadIOError):
            files.open_document(p)
    (tmp_path / "x.obj").write_text("")
    with pytest.raises(CadIOError, match="Formato"):
        files.open_document(tmp_path / "x.obj")
    with pytest.raises(CadIOError, match="vuoto"):
        files.save_document(Document(), tmp_path / "y.step")


def test_no_mesher_needed():
    """L'interfaccia non deve caricare Gmsh né la pipeline di meshatura."""
    code = ("import sys; from femsimp.gui import files, ops, power; "
            "sys.exit('gmsh' in sys.modules or 'femsimp.mesh' in sys.modules)")
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0
