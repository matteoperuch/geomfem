"""Crea il pezzo sottile usato per provare lo strumento Superficie media.

Lamiera piegata spessa 5 mm, con due nervature da 4 mm nell'angolo e un tubo
con parete da 3 mm saldato sulla base.

Uso:
    python examples/make_thin.py examples/lamiera.step
"""
import sys
from pathlib import Path

# Permette di lanciare lo script senza installare il pacchetto.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OCP.gp import gp_Dir, gp_Pnt

from femsimp.gui import files, ops, query
from femsimp.gui.document import EDGE, Document, Topology


def block(x0, y0, z0, x1, y1, z1):
    """Parallelepipedo dati i due vertici opposti."""
    return ops.box(x1 - x0, y1 - y0, z1 - z0, ((x0 + x1) / 2, (y0 + y1) / 2, z0))


def _edges(shape, x, z):
    """Spigoli paralleli a Y che passano per (x, z): sono quelli della piega."""
    t = Topology(shape)
    out = []
    for e in (t.sub(EDGE, i) for i in range(1, t.count(EDGE) + 1)):
        b = query.bbox(e)
        if max(abs(b[0] - x), abs(b[3] - x), abs(b[2] - z), abs(b[5] - z)) < 1e-3:
            out.append(e)
    return out


def make_thin():
    """Solido della lamiera nervata: base 160 x 100, parete alta 80, piega interna R3."""
    s = ops.combine(block(0, 0, 0, 160, 100, 5), [block(0, 0, 0, 5, 100, 80)], "unite")
    s = ops.round_edges(s, _edges(s, 0, 0), 8)      # esterno: raggio interno più spessore
    s = ops.round_edges(s, _edges(s, 5, 5), 3)
    ribs = []
    for y in (20, 76):
        # Triangolo: un blocco tagliato da un piano obliquo.
        parts = ops.split(block(4, y, 4, 55, y + 4, 65), gp_Pnt(55, 0, 12), gp_Dir(1, 0, 1))
        ribs.append(min(parts, key=lambda p: query.centroid(p).X()))
    tube = ops.combine(ops.cylinder(40, 45, (115, 50, 0)), [ops.cylinder(34, 60, (115, 50, -5))], "subtract")
    s = ops.combine(s, [*ribs, tube], "unite")
    # La base resta chiusa sotto il tubo.
    return s


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples/lamiera.step"
    # Dal documento e non da cadio: così lo STEP conserva il nome del corpo.
    doc = Document("Lamiera nervata")
    doc.add_body(make_thin(), "Lamiera")
    print(files.save_document(doc, out))
