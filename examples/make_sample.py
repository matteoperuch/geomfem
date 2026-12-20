"""Crea il pezzo di prova usato negli esempi e nei test.

Piastra 100 x 60 x 20 mm con:
    - raccordi R3 sui 4 spigoli verticali e R1,5 sugli spigoli superiori
      (agli angoli si formano 4 raccordi toroidali di raccordo tra i due);
    - 4 fori passanti Ø6 vicino agli angoli;
    - 1 foro passante Ø20 al centro (sopra le soglie degli esempi: resta);
    - 2 fori ciechi, Ø5 profondo 8 e Ø4 profondo 6.

In totale 27 facce e 19 feature (7 fori, 12 raccordi).

Uso:
    python examples/make_sample.py examples/bracket.step
"""
import sys
from pathlib import Path

# Permette di lanciare lo script dalla cartella del progetto senza installare
# il pacchetto: aggiunge la radice del progetto al percorso di import.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir

from femsimp.cadio import save


def make_bracket():
    """Costruisce la piastra di prova e restituisce la shape OCCT."""
    L, W, H = 100.0, 60.0, 20.0
    shape = BRepPrimAPI_MakeBox(L, W, H).Shape()

    # Raccordi: si scorrono gli spigoli del box e si sceglie il raggio in base
    # alla posizione. Spigolo verticale = estremi a quote diverse; spigolo
    # superiore = estremi alla quota H.
    fil = BRepFilletAPI_MakeFillet(shape)
    exp = TopExp_Explorer(shape, TopAbs_EDGE)
    while exp.More():
        e = TopoDS.Edge_s(exp.Current())
        c = BRepAdaptor_Curve(e)
        p0, p1 = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
        if abs(p0.Z() - p1.Z()) > 1e-6:
            fil.Add(3.0, e)               # verticale: R3
        elif abs(p0.Z() - H) < 1e-6:
            fil.Add(1.5, e)               # superiore: R1,5
        exp.Next()
    shape = fil.Shape()

    def drill(s, x, y, d, depth=None):
        """Sottrae un cilindro verticale in (x, y) di diametro d.

        Senza `depth` il foro è passante: il cilindro parte sotto la piastra
        e finisce sopra, con 1 mm di margine per lato, così la sottrazione
        non lascia pellicole di materiale. Con `depth` il foro è cieco e
        parte dalla faccia superiore.
        """
        z0 = H - depth if depth else -1
        h = depth + 1 if depth else H + 2
        cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z0), gp_Dir(0, 0, 1)), d / 2, h).Shape()
        return BRepAlgoAPI_Cut(s, cyl).Shape()

    for x, y in [(12, 12), (88, 12), (12, 48), (88, 48)]:
        shape = drill(shape, x, y, 6.0)            # 4 fori passanti Ø6
    shape = drill(shape, 50, 30, 20.0)             # foro centrale Ø20 (da tenere)
    shape = drill(shape, 30, 30, 5.0, depth=8.0)   # foro cieco Ø5
    shape = drill(shape, 70, 30, 4.0, depth=6.0)   # foro cieco Ø4
    return shape


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples/bracket.step"
    save(make_bracket(), out)
    print("Creato", out)
