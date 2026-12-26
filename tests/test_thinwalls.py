"""Test di femsimp.thinwalls: pulizia e scomposizione di profili e travi saldate.

I volumi attesi sono quelli delle singole lastre, calcolati a mano. L'ultimo
controllo confronta due strade: le superfici medie degli elementi separati
devono avere la stessa area di quelle ricavate dal solido intero.
"""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from femsimp import midsurface as ms, thinwalls
from femsimp.gui import ops, query
from make_beam import make_beam, make_ipe
from make_sample import make_bracket
from make_thin import block, make_thin


def volumes(parts):
    """Volumi degli elementi, dal più grande."""
    return [query.volume(p) for p in parts]


def pairs(shape):
    """Coppie di facce delle pareti."""
    return ms.thin_pairs(shape, ms.find_pairs(shape))


def test_ipe_is_cleaned_and_split():
    """IPE 200: via i 4 raccordi, poi anima e due ali."""
    s = make_ipe()
    fillets, welds = thinwalls.find_blends(s, 25, 10)
    assert (len(fillets), len(welds)) == (4, 0)
    parts, removed, left = ops.decompose(s, fillets)
    assert (removed, left) == (4, 0)
    assert volumes(parts) == pytest.approx([600 * 183 * 5.6, 600 * 100 * 8.5, 600 * 100 * 8.5])
    # Sotto la soglia di raggio i raccordi restano.
    assert thinwalls.find_blends(s, 11)[0] == []


def test_welded_beam():
    """Trave con piastra, irrigidimenti e cordoni: sei lastre rettangolari."""
    s = make_beam()
    fillets, welds = thinwalls.find_blends(s, 25, 10)
    assert (len(fillets), len(welds)) == (8, 8)
    parts, _, left = ops.decompose(s, fillets + welds)
    rib = 47.2 * 183 * 8
    assert left == 0
    assert volumes(parts) == pytest.approx(
        [600 * 183 * 5.6, 510000, 510000, 140 * 240 * 12, rib, rib])


def test_bends_are_not_fillets():
    """Le pieghe restano: la lamiera è un elemento solo, con nervature e tubo a parte."""
    s = make_thin()
    assert thinwalls.find_blends(s, 25, 10) == ([], [])
    parts = thinwalls.split(s)
    assert len(parts) == 4
    sheet = (152 + 72) * 100 * 5 + math.pi / 4 * (8 ** 2 - 3 ** 2) * 100
    assert volumes(parts)[0] == pytest.approx(sheet)


def test_corner_under_a_gusset():
    """Fazzoletto in un angolo: il taglio tra base e parete passa anche sotto di lui."""
    s = ops.combine(block(0, 0, 0, 100, 50, 6),
                    [block(0, 0, 0, 6, 50, 60), block(0, 23, 0, 40, 27, 40)], "unite")
    assert volumes(thinwalls.split(s)) == pytest.approx([100 * 50 * 6, 54 * 50 * 6, 34 * 34 * 4])


def test_crossing_ribs_keep_the_larger_one_whole():
    """Incrocio passante: la nervatura più grande resta intera, l'altra si divide."""
    s = ops.combine(block(0, 0, 0, 100, 100, 6),
                    [block(48, 0, 0, 52, 100, 40), block(0, 48, 0, 100, 52, 30)], "unite")
    assert volumes(thinwalls.split(s)) == pytest.approx(
        [100 * 100 * 6, 100 * 34 * 4, 48 * 24 * 4, 48 * 24 * 4])


def test_nothing_to_split():
    """Un blocco con fori ciechi e raccordi non ha elementi da separare."""
    assert len(thinwalls.split(make_bracket())) == 1


@pytest.mark.parametrize("position", ["top", "middle", "bottom"])
def test_midsurfaces_across_bodies(position):
    """Le superfici proseguono da un elemento all'altro e la trave resta collegata."""
    s = make_ipe(0)
    parts = [(p, pairs(p)) for p in thinwalls.split(s)]
    out = ms.extract_many(parts, position)
    assert {x.source for x in out} == {0, 1, 2}
    assert ms.disconnected(out) == 1
    if position == "middle":
        area = 600 * 191.5 + 2 * 600 * 100
        assert sum(x.area for x in out) == pytest.approx(area)
        assert sum(x.area for x in ms.extract(s, pairs(s))) == pytest.approx(area)


def test_corner_between_bodies_has_no_stub():
    """Due piastre separate ad angolo: la superficie non sporge oltre l'incrocio."""
    a, b = block(0, 0, 0, 100, 50, 5), block(0, 0, 5, 5, 50, 60)
    out = ms.extract_many([(a, pairs(a)), (b, pairs(b))])
    assert sum(x.area for x in out) == pytest.approx((97.5 + 57.5) * 50)
    assert ops.touching_groups([a, b, block(200, 0, 0, 210, 10, 10)]) == [[0, 1], [2]]
