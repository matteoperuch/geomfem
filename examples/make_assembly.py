"""Crea l'assieme di prova usato dall'interfaccia grafica.

Riduttore schematico, con nomi e colori, in tre componenti:
    Basamento    la piastra di make_sample.py (fori, raccordi, fori ciechi)
    Rotazione    albero Ø20 nel foro centrale e flangia con 6 fori Ø5
    Viteria      4 viti M6 nei fori d'angolo della piastra

Uso:
    python examples/make_assembly.py examples/assieme.step
"""
import math
import sys
from pathlib import Path

# Permette di lanciare lo script senza installare il pacchetto.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from femsimp.gui import files, ops
from femsimp.gui.document import Component, Document
from make_sample import make_bracket


def make_assembly() -> Document:
    """Costruisce l'assieme e lo restituisce come documento dell'interfaccia."""
    doc = Document("Riduttore")
    base, rot, bolts = (Component(n) for n in ("Basamento", "Rotazione", "Viteria"))
    doc.root.children += [base, rot, bolts]
    doc.add_body(make_bracket(), "Piastra", base, color=(0.60, 0.68, 0.76))
    # L'albero sporge di 10 mm sotto e di 50 sopra la piastra (alta 20).
    doc.add_body(ops.cylinder(20, 80, (50, 30, -10)), "Albero", rot, color=(0.78, 0.79, 0.80))
    flange = ops.combine(ops.cylinder(50, 8, (50, 30, 26)), [ops.cylinder(20, 10, (50, 30, 25))], "subtract")
    holes = [ops.cylinder(5, 10, (50 + 17 * math.cos(a), 30 + 17 * math.sin(a), 25))
             for a in (k * math.pi / 3 for k in range(6))]
    doc.add_body(ops.combine(flange, holes, "subtract"), "Flangia", rot, color=(0.85, 0.65, 0.36))
    for i, (x, y) in enumerate([(12, 12), (88, 12), (12, 48), (88, 48)], 1):
        screw = ops.combine(ops.cylinder(6, 24, (x, y, -4)), [ops.cylinder(10, 5, (x, y, 20))], "unite")
        doc.add_body(screw, f"Vite M6.{i}", bolts, color=(0.45, 0.48, 0.52))
    return doc


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples/assieme.step"
    files.save_document(make_assembly(), out)
    print("Creato", out)
