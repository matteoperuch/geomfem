"""Test dei gruppi: seguono la geometria quando cambia e si salvano per FemSuite."""
import json
import math
import sys
import zipfile
from pathlib import Path

import pytest
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from femsimp.gui import files, ops, query
from femsimp.gui.document import BODY, EDGE, FACE, VERTEX, Document, Ref, Topology


def face(topo, normal=None, radius=None) -> int:
    """Indice della faccia piana con quella normale o del cilindro con quel raggio."""
    for i in range(1, topo.count(FACE) + 1):
        s = query.surface(topo.sub(FACE, i))
        if radius is not None and s["radius"] and abs(s["radius"] - radius) < 1e-6:
            return i
        if normal and s["type"] == "Piano" and query.center_normal(topo.sub(FACE, i))[1].Dot(gp_Dir(*normal)) > 0.999:
            return i
    raise AssertionError("faccia non trovata")


def plate(*holes):
    """Piastra 60 x 40 x 10 con la base a z = 0, con fori passanti (x, y, diametro)."""
    shape = ops.box(60, 40, 10)
    for x, y, d in holes:
        shape = ops.combine(shape, [ops.cylinder(d, 30, (x, y, -15))], "subtract")
    return shape


def edited(shape, picks, change):
    """Applica `change(doc, corpo)` a un documento con un gruppo per ogni voce di `picks`.

    picks: {nome: (tipo, indice)}. Restituisce documento e {nome: riferimenti}.
    """
    doc = Document()
    b = doc.add_body(shape, "Piastra")
    for name, (kind, index) in picks.items():
        doc.make_group(name, [Ref(b.id, kind, index)])
    doc.checkpoint("Modifica")
    change(doc, b)
    doc.follow_groups()
    return doc, {g.name: doc.group_refs(g) for g in doc.groups}


def assign(fn):
    """Modifica che sostituisce la shape del corpo con fn(shape)."""
    return lambda doc, b: setattr(b, "shape", fn(b.shape))


def z_of(doc, ref) -> float:
    """Quota del centro di una faccia."""
    return query.center_normal(doc.shape_of(ref))[0].Z()


def test_pulled_face_and_its_neighbours():
    """Tirata la faccia superiore, si ritrovano lei, un fianco, uno spigolo e un vertice."""
    t = Topology(plate((10, 0, 8)))
    top, side = face(t, (0, 0, 1)), face(t, (1, 0, 0))
    edge = next(i for i in range(1, t.count(EDGE) + 1)
                if (b := query.bbox(t.sub(EDGE, i)))[0] > 29.9 and b[2] > 4.9)
    corner = next(i for i in range(1, t.count(VERTEX) + 1)
                  if all(v > w for v, w in zip(query.bbox(t.sub(VERTEX, i)), (29.9, 19.9, 4.9))))
    doc, got = edited(t.shape, {"sopra": (FACE, top), "fianco": (FACE, side), "foro": (FACE, face(t, radius=4)),
                                "spigolo": (EDGE, edge), "vertice": (VERTEX, corner)},
                      assign(lambda s: ops.pull_face(s, t.sub(FACE, top), 7)))
    assert {n: len(r) for n, r in got.items()} == {"sopra": 1, "fianco": 1, "foro": 2, "spigolo": 1, "vertice": 1}
    now = doc.bodies()[0].topo
    assert got["sopra"][0].index == face(now, (0, 0, 1)) and z_of(doc, got["sopra"][0]) == pytest.approx(17)
    assert got["fianco"][0].index == face(now, (1, 0, 0))
    # Tirando, OCCT lascia il foro in due pezzi: il gruppo li ha entrambi.
    assert sum(query.area(doc.shape_of(r)) for r in got["foro"]) == pytest.approx(math.pi * 8 * 17)
    for name, size in (("spigolo", 40), ("vertice", 0)):
        box = query.bbox(doc.shape_of(got[name][0]))
        assert (box[0], box[5]) == (pytest.approx(30, abs=1e-3), pytest.approx(17, abs=1e-3))
        assert box[4] - box[1] == pytest.approx(size, abs=1e-3)


def test_moved_body_keeps_everything():
    """Una rotazione ricrea tutte le shape, nello stesso ordine."""
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(5, 0, 0), gp_Dir(0, 1, 1)), 1.0)
    for trsf in (turn, ops.translation(20, 0, 0)):      # 20 mm: le facce nuove si sovrappongono alle vecchie
        doc, got = edited(plate(), {f"{k}{i}": (k, i) for k, n in ((FACE, 6), (EDGE, 12), (VERTEX, 8))
                                    for i in range(1, n + 1)}, lambda doc, b: b.move(trsf))
        assert {name: [f"{r.kind}{r.index}" for r in refs] for name, refs in got.items()} == {n: [n] for n in got}


def test_changed_and_removed_holes():
    """Un foro allargato resta nel gruppo; uno riempito risulta perso e si conta."""
    t = Topology(plate((-15, 0, 8), (15, 0, 10)))
    picks = {"a": (FACE, face(t, radius=4)), "b": (FACE, face(t, radius=5))}
    doc, got = edited(t.shape, picks,
                      assign(lambda s: ops.combine(s, [ops.cylinder(12, 30, (-15, 0, -15))], "subtract")))
    now = doc.bodies()[0].topo
    assert [got[n][0].index for n in "ab"] == [face(now, radius=6), face(now, radius=5)]
    doc, got = edited(t.shape, picks, assign(lambda s: ops.fill(s, [picks["a"][1]])))
    assert got["a"] == [] and len(doc.groups[0].items) == 1
    assert [r.index for r in got["b"]] == [face(doc.bodies()[0].topo, radius=5)]


def test_split_body_gives_all_the_pieces():
    """Dividi: la faccia tagliata prende le due metà, il gruppo del corpo i due corpi, una faccia intera resta una."""
    t = Topology(plate())

    def split(doc, b):
        """Taglia a metà lungo x, come lo strumento Dividi."""
        first, second = ops.split(b.shape, gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0))
        b.shape = first
        doc.add_body(second, "Piastra_1")

    doc, got = edited(t.shape, {"sopra": (FACE, face(t, (0, 0, 1))), "destra": (FACE, face(t, (1, 0, 0))),
                                "tutto": (BODY, 0)}, split)
    ids = {b.id for b in doc.bodies()}
    assert {r.body for r in got["sopra"]} == ids and {r.body for r in got["tutto"]} == ids
    assert sum(query.area(doc.shape_of(r)) for r in got["sopra"]) == pytest.approx(2400)
    (right,) = got["destra"]
    assert query.center_normal(doc.shape_of(right))[0].X() == pytest.approx(30)


def test_joined_bodies_and_untouched_copies():
    """Unione: le facce del corpo assorbito stanno in quello unito. Una copia non entra nei gruppi."""
    t = Topology(ops.box(10, 10, 10, (30, 0, 0)))   # per metà dentro la piastra
    doc = Document()
    a, b = doc.add_body(plate(), "A"), doc.add_body(t.shape, "B")
    doc.make_group("destra", [Ref(b.id, FACE, face(t, (1, 0, 0)))])
    doc.make_group("corpo", [Ref(a.id, BODY)])
    doc.checkpoint("Copia")
    doc.add_copy(a, ops.translation(0, 0, 0))
    doc.follow_groups()
    assert doc.group_refs(doc.groups[1]) == [Ref(a.id, BODY)]
    doc.checkpoint("Unisci")
    a.shape = ops.combine(a.shape, [b.shape], "unite")
    doc.remove(b.id)
    doc.follow_groups()
    (found,) = doc.group_refs(doc.groups[0])
    assert found.body == a.id and query.bbox(doc.shape_of(found))[0] == pytest.approx(35, abs=1e-3)
    doc.undo()
    assert doc.group_refs(doc.groups[0])[0].body == b.id


def test_midsurface_replaces_the_body():
    """Il gruppo di un solido passa alla superficie che lo sostituisce."""
    def sheet(doc, b):
        """Superficie media al posto del solido."""
        t = b.topo
        lower, upper = face(t, (0, 0, -1)), face(t, (0, 0, 1))
        s = ops.translate(t.sub(FACE, lower), 0, 0, 5)
        assert upper != lower
        doc.remove(b.id)
        doc.add_body(s, "Media", thickness=10)

    doc, got = edited(plate(), {"corpo": (BODY, 0)}, sheet)
    assert got["corpo"] == [Ref(doc.bodies()[0].id, BODY)]


def test_names_and_editing():
    """Nomi unici, contenuto sostituito, id che non cambia nemmeno con annulla."""
    doc = Document()
    b = doc.add_body(plate())
    g = doc.make_group("Appoggio", [Ref(b.id, FACE, 1), Ref(b.id, FACE, 1)])
    assert len(g.items) == 1 and doc.make_group("Appoggio", []).name == "Appoggio (2)"
    assert doc.group_name("Appoggio", g) == "Appoggio"
    doc.checkpoint("Modifica gruppo")
    doc.edit_group(g, [Ref(b.id, FACE, 2), Ref(b.id, EDGE, 3)])
    assert [r[1:] for r in doc.group_refs(g)] == [(FACE, 2), (EDGE, 3)]
    doc.undo()
    assert doc.groups[0].id == g.id and [r.index for r in doc.group_refs(doc.groups[0])] == [1]


def test_file_for_femsuite(tmp_path):
    """Formato letto da FemSuite: id stabile, corpo del file, tipo, indice. Senza id vale il nome."""
    doc = Document()
    b = doc.add_body(plate())
    g = doc.make_group("Appoggio", [Ref(b.id, FACE, 3), Ref(b.id, VERTEX, 2), Ref(b.id, BODY)])
    path = files.save_document(doc, tmp_path / "p.femcad")
    with zipfile.ZipFile(path) as z:
        data, body = json.loads(z.read("document.json")), z.read(f"bodies/{b.id}.brep")
    assert body and data["groups"] == [{"id": g.id, "name": "Appoggio", "refs": [
        [b.id, "face", 3], [b.id, "vertex", 2], [b.id, "body", 0]]}]
    assert files.open_document(path).groups[0].id == g.id

    del data["groups"][0]["id"]
    old = tmp_path / "vecchio.femcad"
    with zipfile.ZipFile(old, "w") as z:
        z.writestr("document.json", json.dumps(data))
        z.writestr(f"bodies/{b.id}.brep", body)
    assert files.open_document(old).groups[0].id == "Appoggio"
