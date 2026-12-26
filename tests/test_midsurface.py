"""Test di femsimp.midsurface: coppie di facce e superfici medie.

Ogni area attesa è calcolata a mano sulla quota media delle pareti, quindi un
bordo non esteso o un moncone non tagliato fanno fallire il confronto.
"""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from femsimp import midsurface as ms
from femsimp.gui import files, ops, query
from femsimp.gui.document import Document
from make_sample import make_bracket
from make_thin import block, make_thin


def unite(*parts):
    """Unione di più solidi."""
    return ops.combine(parts[0], parts[1:], "unite")


def sheets(shape, position="middle", **options):
    """Superfici di tutte le pareti riconosciute."""
    return ms.extract(shape, ms.thin_pairs(shape, ms.find_pairs(shape)), position, **options)


def area(items):
    """Area totale delle superfici."""
    return sum(s.area for s in items)


def tee():
    """Piastra spessa 6 con una nervatura da 4 al centro."""
    return unite(block(0, 0, 0, 100, 50, 6), block(48, 0, 0, 52, 50, 40))


def angle():
    """Profilo a L a spigolo vivo, spesso 5."""
    return unite(block(0, 0, 0, 100, 50, 5), block(0, 0, 0, 5, 50, 60))


@pytest.mark.parametrize("position, z", [("top", 5), ("middle", 2.5), ("bottom", 0)])
def test_plate_positions(position, z):
    """Piastra forata: la superficie sta alla quota giusta e conserva il foro."""
    plate = ops.combine(block(0, 0, 0, 100, 60, 5), [ops.cylinder(20, 20, (50, 30, -5))], "subtract")
    pairs = ms.thin_pairs(plate, ms.find_pairs(plate))
    assert [p.thickness for p in pairs] == [5]
    # Il lato superiore di una piastra è arbitrario: qui si sceglie la faccia in alto.
    adj = ms.Adjacency(plate)
    if query.bbox(adj.face(pairs[0].top))[2] < 1:
        pairs = [pairs[0].swapped()]
    out = ms.extract(plate, pairs, position)
    b = query.bbox(out[0].shape)
    assert (b[2], b[5]) == pytest.approx((z, z))
    assert area(out) == pytest.approx(6000 - math.pi * 100)


@pytest.mark.parametrize("position, expected", [("top", 8000), ("middle", 7750), ("bottom", 7500)])
def test_angle(position, expected):
    """Profilo a L: i lati sono coerenti e le due ali si incontrano nell'angolo."""
    out = sheets(angle(), position)
    assert len(out) == 1 and out[0].thickness == 5
    assert area(out) == pytest.approx(expected)


def test_rib_is_extended_and_connected():
    """Nervatura: arriva alla quota media della piastra e ne condivide lo spigolo."""
    out = sheets(tee())
    assert area(out) == pytest.approx(100 * 50 + 37 * 50)
    assert sorted(s.thickness for s in out) == [4, 6]
    assert ms.disconnected(out) == 1


def test_options_extend_and_trim():
    """Senza estensione la nervatura si ferma sulla piastra; senza taglio la L ha i monconi."""
    out = sheets(tee(), extend=False)
    assert area(out) == pytest.approx(100 * 50 + 34 * 50)
    assert ms.disconnected(out) == 2
    assert area(sheets(angle(), trim=False)) == pytest.approx(100 * 50 + 60 * 50)


def test_ribs_crossing():
    """Nervature incrociate su una piastra: gli angoli dell'incrocio restano chiusi."""
    s = unite(block(0, 0, 0, 100, 100, 6), block(48, 0, 0, 52, 100, 40), block(0, 48, 0, 100, 52, 40))
    out = sheets(s)
    assert area(out) == pytest.approx(100 * 100 + 2 * 100 * 37)
    assert ms.disconnected(out) == 1


def test_ribs_of_different_height():
    """Incrocio con altezze diverse: nessuna striscia sporge sopra la nervatura alta."""
    s = unite(block(0, 0, 0, 100, 100, 6), block(48, 0, 0, 52, 100, 40), block(0, 48, 0, 100, 52, 30))
    assert area(sheets(s)) == pytest.approx(100 * 100 + 100 * 37 + 100 * 27)


def test_plate_flush_with_the_flange():
    """Piastra a filo con l'ala: la faccia comune a croce non allarga l'ala."""
    s = unite(block(0, 0, 0, 200, 60, 6), block(98, 30, -40, 102, 160, 6))
    assert area(sheets(s)) == pytest.approx(200 * 60 + (130 * 46 - 30 * 3))


def test_curved_walls():
    """Tubo su piastra e semisfera cava: cilindri e sfere alla quota media."""
    tube = ops.combine(ops.cylinder(40, 50), [ops.cylinder(34, 60)], "subtract")
    out = sheets(unite(block(-50, -50, 0, 50, 50, 6), tube))
    assert area(out) == pytest.approx(100 * 100 + math.pi * 37 * 47)
    dome = ops.combine(ops.sphere(60), [ops.sphere(52), block(-50, -50, -50, 50, 50, 0)], "subtract")
    assert area(sheets(dome)) == pytest.approx(2 * math.pi * 28 ** 2)


def test_thickness_step():
    """Gradino di spessore: due pareti, ognuna alla sua quota, segnalate come scollegate."""
    out = sheets(unite(block(0, 0, 0, 100, 50, 6), block(60, 0, 0, 100, 50, 12)))
    assert sorted((s.thickness, round(s.area)) for s in out) == [(6, 3000), (12, 2000)]
    assert ms.disconnected(out) == 2


def test_solid_parts_have_no_pairs():
    """Un albero pieno non è una parete, e due fori vicini non formano una coppia."""
    shaft = ops.cylinder(20, 100)
    assert not ms.thin_pairs(shaft, ms.find_pairs(shaft))
    with pytest.raises(ms.MidsurfaceError):
        ms.extract(shaft, [])
    s = make_bracket()
    assert [p.thickness for p in ms.thin_pairs(s, ms.find_pairs(s))] == [20]


def test_bent_sheet_with_ribs_and_tube():
    """Lamiera piegata di esempio: la piega stretta è riconosciuta e tutto è collegato."""
    s = make_thin()
    pairs = ms.thin_pairs(s, ms.find_pairs(s), hi=10)
    assert sorted({p.thickness for p in pairs}) == [3, 4, 5]
    out = ms.extract(s, pairs)
    by = {t: sum(x.area for x in out if x.thickness == t) for t in (3, 5)}
    assert by[5] == pytest.approx((152 + 72 + math.pi * 5.5 / 2) * 100)
    assert by[3] == pytest.approx(math.pi * 37 * 42.5)
    assert ms.disconnected(out) == 1


def test_surface_bodies_in_files(tmp_path):
    """Solidi e superfici convivono nei file; lo spessore resta nel progetto .femcad."""
    doc = Document("Prova")
    doc.add_body(tee(), "Solido")
    for s in sheets(tee()):
        doc.add_body(s.shape, f"Parete {s.thickness:g} mm", thickness=s.thickness)
    for name in ("p.femcad", "p.step", "p.brep"):
        back = files.open_document(files.save_document(doc, tmp_path / name)).bodies()
        assert [query.is_surface(b.shape) for b in back] == [False, True, True]
        assert sum(query.area(b.shape) for b in back[1:]) == pytest.approx(6850)
        if name == "p.femcad":
            assert [b.thickness for b in back] == [b.thickness for b in doc.bodies()]
    # La massa di una superficie è area x spessore x densità.
    b = doc.bodies()[1]
    rows = dict(query.properties("body", b.shape, b.material, b.thickness)[0][1])
    assert float(rows["Massa"].split()[0]) == pytest.approx(query.area(b.shape) * b.thickness * 7850e-9, rel=1e-4)
