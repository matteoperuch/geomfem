"""Crea il telaio usato per provare Estrai travi.

Quattro colonne HEB 200, quattro travi IPE 200 a filo in alto, un corrimano in
tubo curvato e quattro piastre di base, che sono tozze e quindi non sono travi.
Ogni pezzo è un solido separato.

Uso:
    python examples/make_frame.py examples/telaio.step
"""
import math
import sys
from pathlib import Path

# Permette di lanciare lo script senza installare il pacchetto.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf

from femsimp.gui import files, ops, query
from femsimp.gui.document import EDGE, Component, Document, Topology
from femsimp.profiles import STANDARD
from make_thin import block

LX, LY, H = 3000, 2000, 2500      # interassi delle colonne e altezza


def profile(name, length):
    """Profilato di tabella lungo X, con il baricentro della sezione sull'asse X."""
    h, b, tw, tf, r = STANDARD[name]
    s = ops.combine(block(0, -b / 2, -h / 2, length, b / 2, tf - h / 2),
                    [block(0, -tw / 2, -h / 2, length, tw / 2, h / 2),
                     block(0, -b / 2, h / 2 - tf, length, b / 2, h / 2)], "unite")
    t, roots = Topology(s), []
    for e in (t.sub(EDGE, i) for i in range(1, t.count(EDGE) + 1)):
        q = query.bbox(e)
        if q[3] - q[0] > length - 1 and abs(abs(q[1]) - tw / 2) < 1e-3 and abs(abs(q[2]) - h / 2 + tf) < 1e-3:
            roots.append(e)
    return ops.round_edges(s, roots, r)


def placed(shape, at, *turns):
    """Ruota la shape attorno agli assi globali, poi la sposta in `at`."""
    for axis, degrees in turns:
        t = gp_Trsf()
        t.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(*axis)), math.radians(degrees))
        shape = ops.transform(shape, t)
    return ops.translate(shape, *at)


def make_rail(d=48, t=3, r=150, length=1200, height=900):
    """Corrimano: tubo a U rovesciata, con due curve di raggio medio `r`."""
    w = BRepBuilderAPI_MakeWire()
    w.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0), gp_Pnt(0, 0, height - r)).Edge())
    w.Add(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(r, 0, height - r), gp_Dir(0, 1, 0), gp_Dir(-1, 0, 0)), r),
                                  0, math.pi / 2).Edge())
    w.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(r, 0, height), gp_Pnt(length - r, 0, height)).Edge())
    w.Add(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(length - r, 0, height - r), gp_Dir(0, 1, 0),
                                                 gp_Dir(0, 0, 1)), r), 0, math.pi / 2).Edge())
    w.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(length, 0, height - r), gp_Pnt(length, 0, 0)).Edge())

    def rod(radius):
        """Tondo pieno lungo il percorso."""
        ring = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1)), radius)).Edge()
        return BRepOffsetAPI_MakePipe(w.Wire(), BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(ring).Wire()).Face()).Shape()
    return ops.combine(rod(d / 2), [rod(d / 2 - t)], "subtract")


def make_frame():
    """Elenco (nome, solido) dei pezzi del telaio."""
    h, tw = STANDARD["HEB 200"][0], STANDARD["HEB 200"][2]
    column, z = profile("HEB 200", H), H - STANDARD["IPE 200"][0] / 2
    along_x, along_y = profile("IPE 200", LX - h), profile("IPE 200", LY - tw)
    corners = [(x, y) for x in (0, LX) for y in (0, LY)]
    out = [(f"Colonna {k}", placed(column, (x, y, 0), ((0, 1, 0), -90))) for k, (x, y) in enumerate(corners, 1)]
    out += [(f"Trave X{k}", placed(along_x, (h / 2, y, z))) for k, y in enumerate((0, LY), 1)]
    out += [(f"Trave Y{k}", placed(along_y, (x, tw / 2, z), ((0, 0, 1), 90))) for k, x in enumerate((0, LX), 1)]
    out += [("Corrimano", placed(make_rail(), (900, -400, 0)))]
    out += [(f"Piastra {k}", block(x - 150, y - 150, -20, x + 150, y + 150, 0)) for k, (x, y) in enumerate(corners, 1)]
    return out


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples/telaio.step"
    doc = Document("Telaio")
    doc.root = Component("Telaio")
    for name, shape in make_frame():
        doc.add_body(shape, name, doc.root)
    print(files.save_document(doc, out))
