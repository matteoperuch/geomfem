"""Crea la trave usata per provare Scomponi e Superficie media.

IPE 200 lunga 600 mm (raccordi R12), con piastra di testa da 12 mm e una coppia
di irrigidimenti da 8 mm saldati con cordoni d'angolo: tutto in un solido unico.

Uso:
    python examples/make_beam.py examples/trave.step
"""
import sys
from pathlib import Path

# Permette di lanciare lo script senza installare il pacchetto.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Pnt, gp_Vec

from femsimp.gui import files, ops, query
from femsimp.gui.document import EDGE, Document, Topology
from make_thin import block

H, B, TW, TF, R, L = 200, 100, 5.6, 8.5, 12, 600      # IPE 200


def make_ipe(radius=R):
    """Profilo IPE 200 lungo X; radius = 0 per le travi saldate senza raccordi."""
    y0, y1 = (B - TW) / 2, (B + TW) / 2
    s = ops.combine(block(0, 0, 0, L, B, TF),
                    [block(0, y0, 0, L, y1, H), block(0, 0, H - TF, L, B, H)], "unite")
    if not radius:
        return s
    t, roots = Topology(s), []
    for e in (t.sub(EDGE, i) for i in range(1, t.count(EDGE) + 1)):
        b = query.bbox(e)
        if b[3] - b[0] > L - 1 and min(abs(b[1] - y0), abs(b[1] - y1)) < 1e-3 \
                and min(abs(b[2] - TF), abs(b[2] - H + TF)) < 1e-3:
            roots.append(e)
    return ops.round_edges(s, roots, radius)


def weld(x, side, y0, y1, z, leg):
    """Cordone triangolare lungo Y, accanto a una piastra in `x`, sul lato `side` (1 o -1)."""
    poly = BRepBuilderAPI_MakePolygon()
    for px, pz in ((x, z), (x + side * leg, z), (x, z + leg)):
        poly.Add(gp_Pnt(px, y0, pz))
    poly.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(poly.Wire()).Face(), gp_Vec(0, y1 - y0, 0)).Shape()


def make_beam():
    """Trave completa: profilo, piastra di testa, irrigidimenti e cordoni."""
    parts = [block(-12, -20, -20, 0, B + 20, H + 20), block(300, 0, 0, 308, B, H)]
    # Cordoni tra irrigidimento e ala inferiore, sulla parte piana dell'ala.
    parts += [weld(x, side, y0, y1, TF, 5) for x, side in ((300, -1), (308, 1))
              for y0, y1 in ((0, 30), (B - 30, B))]
    return ops.combine(make_ipe(), parts, "unite")


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples/trave.step"
    # Dal documento e non da cadio: così lo STEP conserva il nome del corpo.
    doc = Document("Trave saldata")
    doc.add_body(make_beam(), "IPE 200")
    print(files.save_document(doc, out))
