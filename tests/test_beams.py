"""Test di femsimp.beams e femsimp.profiles: asse, sezione, torsione e nodi.

I valori attesi vengono dalle formule della scienza delle costruzioni o dalle
tabelle dei profilati. L'orientamento si controlla ricostruendo il solido.
"""
import math
import sys
from pathlib import Path

import pytest
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from femsimp import beams
from femsimp.gui import files, ops, query
from femsimp.gui.document import Document
from femsimp.profiles import STANDARD
from make_beam import make_beam
from make_frame import make_frame, make_rail, placed, profile
from make_thin import block


def unite(*parts):
    """Unione di più blocchi in un solido."""
    return ops.combine(parts[0], list(parts[1:]), "unite")


def channel(length=500):
    """Profilo a U 100x50, anima 6, ali 8, lungo X."""
    return unite(block(0, 0, 0, length, 50, 8), block(0, 0, 0, length, 6, 100), block(0, 0, 92, length, 50, 100))


def overlap(beam, shape):
    """Frazione del solido coperta dalla trave ricostruita: 1 se posizione e orientamento sono giusti."""
    return query.volume(ops.combine(beams.to_solid(beam), [shape], "intersect")) / query.volume(shape)


def test_ipe_matches_tables():
    """IPE 200: nome, assi e proprietà (tabelle: 28,5 cm², 1943, 142 e 6,98 cm⁴)."""
    b = beams.extract(profile("IPE 200", 1000))
    s = b.section
    assert s.name == "IPE 200" and b.length == pytest.approx(1000)
    assert s.area == pytest.approx(2848, rel=1e-3)
    assert s.iyy == pytest.approx(1943e4, rel=1e-3)
    assert s.izz == pytest.approx(142.4e4, rel=2e-3)
    assert s.torsion == pytest.approx(6.98e4, rel=0.03)      # il valore di tabella è una formula approssimata
    assert abs(b.up.Z()) == pytest.approx(1)


def test_standard_table():
    """Le dimensioni in tabella danno le aree note dei profilati."""
    for name, area in (("IPE 80", 7.64), ("IPE 300", 53.8), ("IPE 600", 156), ("HEA 100", 21.2),
                       ("HEA 300", 112.5), ("HEB 100", 26.0), ("HEB 300", 149.1)):
        h, b, tw, tf, r = STANDARD[name]
        assert (2 * b * tf + (h - 2 * tf) * tw + (4 - math.pi) * r * r) / 100 == pytest.approx(area, rel=6e-3)


@pytest.mark.parametrize("make, name, torsion", [
    (lambda: block(0, 0, 0, 500, 20, 50), "Rettangolo 50×20", 50 * 20 ** 3 * 0.24936),
    (lambda: ops.cylinder(20, 300), "Tondo Ø20", math.pi * 20 ** 4 / 32),
    (lambda: ops.combine(ops.cylinder(60, 400), [ops.cylinder(54, 400)], "subtract"),
     "Tubo Ø60×3", math.pi * (60 ** 4 - 54 ** 4) / 32),
    # Bredt: 4 A² t / perimetro medio, più il contributo delle pareti.
    (lambda: ops.combine(block(0, 0, 0, 600, 50, 100), [block(0, 4, 4, 600, 46, 96)], "subtract"),
     "Scatolare 100×50×4", 4 * (96 * 46) ** 2 * 4 / 284 + 284 * 4 ** 3 / 3),
    (channel, "U 100×50×6×8", None),
    (lambda: unite(block(0, 0, 0, 500, 50, 5), block(0, 0, 0, 500, 5, 50)), "L 50×50×5", None),
    (lambda: unite(block(0, 0, 92, 500, 80, 100), block(0, 37, 0, 500, 43, 92)), "T 100×80×6×8", None),
])
def test_profiles(make, name, torsion):
    """Riconoscimento dei profili e costante di torsione contro le formule."""
    s = beams.extract(make()).section
    assert s.name == name
    if torsion:
        assert s.torsion == pytest.approx(torsion, rel=0.025)


def test_angle_principal_axes():
    """Angolare a lati uguali: gli assi seguono le ali, quelli principali stanno a 45°."""
    s = beams.extract(unite(block(0, 0, 0, 500, 50, 5), block(0, 0, 0, 500, 5, 50))).section
    i1, i2, angle = s.principal
    assert s.iyy == pytest.approx(s.izz) and abs(angle) == pytest.approx(45)
    assert i1 + i2 == pytest.approx(2 * s.iyy) and i1 - i2 == pytest.approx(2 * abs(s.iyz))


def test_holes_and_oblique_ends():
    """Fori nell'anima e un taglio a 45° non cambiano sezione né asse."""
    s = profile("IPE 200", 1500)
    s = ops.combine(s, [block(x, -50, -20, x + 40, 50, 20) for x in (100, 700, 1100)], "subtract")
    long = max(ops.split(s, gp_Pnt(1300, 0, 0), gp_Dir(1, 0, 1)), key=query.volume)
    b = beams.extract(long)
    assert b.section.name == "IPE 200"
    assert b.length == pytest.approx(1300)        # dove l'asse incontra il taglio
    assert b.fill < 1


def test_bent_tube():
    """Tubo con due curve: cinque tratti, lunghezza esatta."""
    b = beams.extract(make_rail(d=48, t=3, r=150, length=1200, height=900))
    assert b.section.name == "Tubo Ø48×3" and len(b.path) == 5
    assert b.length == pytest.approx(2 * 750 + 900 + math.pi * 150)
    assert query.volume(beams.to_solid(b)) == pytest.approx(b.section.area * b.length)


@pytest.mark.parametrize("make, why", [
    (lambda: ops.cone(20, 40, 400), "costante"), (lambda: ops.sphere(20), "direzione"),
    (lambda: block(0, 0, 0, 300, 300, 20), "tozzo"), (make_beam, "costante")])
def test_rejected(make, why):
    """Ciò che non è una trave viene scartato con il motivo."""
    with pytest.raises(beams.BeamError, match=why):
        beams.extract(make())


def test_shared_profile_keeps_orientation():
    """La stessa U girata in vari modi usa un solo profilo e resta al suo posto."""
    turns = [(), (((1, 0, 0), 180),), (((0, 0, 1), 180),), (((1, 0, 0), 90), ((0, 1, 0), 37))]
    shapes = [placed(channel(), (0, 300 * k, 0), *t) for k, t in enumerate(turns)]
    items = [beams.extract(s) for s in shapes]
    assert len(beams.share(items)) == 1
    for b, s in zip(items, shapes):
        assert overlap(b, s) == pytest.approx(1, abs=1e-6)


def test_moved_and_mirrored():
    """Rotazione e specchio portano con sé asse, profilo e orientamento."""
    shape = placed(channel(), (10, 20, 30), ((1, 1, 0), 25))
    b = beams.extract(shape)
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(5, 0, 0), gp_Dir(1, 2, 3)), 0.7)
    for t in (turn, ops.reflection(gp_Pnt(0, 7, 0), gp_Dir(0, 1, 0)), ops.reflection(gp_Pnt(), gp_Dir(1, 1, 1))):
        assert overlap(beams.moved(b, t), ops.transform(shape, t)) == pytest.approx(1, abs=1e-6)
    rail = make_rail()
    t = ops.reflection(gp_Pnt(), gp_Dir(1, 0, 0))
    new = beams.moved(beams.extract(rail), t)
    assert query.bbox(beams.to_solid(new)) == pytest.approx(query.bbox(ops.transform(rail, t)), abs=1e-3)


def test_frame_is_connected():
    """Telaio: gli assi arrivano ai nodi, le piastre di base sono tozze."""
    pieces = dict(make_frame())
    bars = {n: s for n, s in pieces.items() if not n.startswith("Piastra")}
    items = [beams.extract(s) for s in bars.values()]
    assert [s.name for s in beams.share(items)] == ["HEB 200", "IPE 200", "Tubo Ø48×3"]
    moved, clusters = beams.connect(items, list(bars.values()))
    assert (moved, clusters) == (12, 2)              # telaio e corrimano
    assert [round(b.length, 6) for b in items[:8]] == [2400] * 4 + [3000] * 2 + [2000] * 2
    assert beams.groups(beams.wires(items)) == 2


def test_joint_in_the_middle_splits_the_line():
    """Una trave che arriva a metà di un'altra crea un nodo; assi eccentrici restano staccati."""
    column = placed(block(0, -20, -20, 1000, 20, 20), (0, 0, 0), ((0, 1, 0), -90))
    side = block(20.5, -20, 480, 600, 20, 520)
    items = [beams.extract(s) for s in (column, side)]
    assert beams.connect(items, [column, side])[0] == 1
    lines = beams.wires(items)
    assert [len(beams._explore(s, beams.TopAbs_EDGE, beams.TopoDS.Edge_s)) for s in lines] == [2, 1]
    assert items[1].length == pytest.approx(600) and beams.groups(lines) == 1
    over = [block(0, 0, 0, 1000, 40, 40), block(480, -500, 40, 520, 500, 80)]
    items = [beams.extract(s) for s in over]
    assert beams.connect(items, over) == (0, 1) and beams.groups(beams.wires(items)) == 2


def test_files(tmp_path):
    """Il progetto conserva le travi; STEP e BREP solo le linee; il CSV la tabella."""
    doc = Document("Prova")
    shapes = [placed(channel(), (0, 0, 0)), placed(channel(), (0, 0, 500), ((1, 0, 0), 180)), make_rail()]
    items = [beams.extract(s) for s in shapes]
    beams.share(items)
    for k, (b, line) in enumerate(zip(items, beams.wires(items))):
        doc.add_body(line, f"T{k}", beam=b)
    doc.add_body(block(0, 0, 0, 10, 10, 10), "Cubo")
    back = files.open_document(files.save_document(doc, tmp_path / "a.femcad")).bodies()
    assert back[0].beam.section is back[1].beam.section and back[3].beam is None
    for old, new in zip(items, back):
        assert new.beam.length == pytest.approx(old.length)
        assert query.bbox(beams.to_solid(new.beam)) == pytest.approx(query.bbox(beams.to_solid(old)), abs=1e-4)
    step = files.open_document(files.save_document(doc, tmp_path / "a.step")).bodies()
    assert [query.is_line(b.shape) for b in step] == [True, True, True, False]
    brep = files.open_document(files.save_document(doc, tmp_path / "a.brep")).bodies()
    assert sum(query.length(b.shape) for b in brep if query.is_line(b.shape)) == pytest.approx(sum(b.length for b in items))
    assert files.save_beam_table(doc, tmp_path / "t.csv") == 3
    rows = (tmp_path / "t.csv").read_text("utf-8-sig").splitlines()
    assert len(rows) == 1 + 1 + 1 + 5 and rows[1].split(";")[13] == "500"


def test_copies_keep_attributes():
    """Una copia conserva spessore, materiale e trave, con un id nuovo."""
    doc, b = Document(), beams.extract(channel())
    a = doc.add_body(beams.wires([b])[0], "U", beam=b, material="Alluminio", thickness=2.0)
    c = doc.add_copy(a, ops.translation(0, 0, 50))
    assert c.id != a.id and (c.material, c.thickness) == ("Alluminio", 2.0)
    assert c.beam.section is b.section and c.beam.path[0][0].Z() - b.path[0][0].Z() == pytest.approx(50)
