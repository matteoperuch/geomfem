"""Assiemi: contatti tra corpi e imprint per una mesh conforme.

Un assieme letto da STEP è un compound di solidi indipendenti. Due corpi a
contatto hanno ciascuno la propria faccia sull'interfaccia, quindi la mesh li
tratta come pezzi scollegati. L'imprint (General Fuse) divide le facce a
contatto e le rende condivise: i nodi della mesh sull'interfaccia diventano
gli stessi per i due corpi.

Attenzione: il formato STEP non conserva le facce condivise. Dopo l'imprint
salvare in .brep oppure generare subito la mesh (vedi pipeline.run).
"""
from __future__ import annotations

from OCP.BRepAlgoAPI import BRepAlgoAPI_BuilderAlgo
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.Bnd import Bnd_Box
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_ListOfShape, TopTools_IndexedDataMapOfShapeListOfShape


def solids(shape: TopoDS_Shape) -> list:
    """Elenco dei solidi contenuti nella shape, nell'ordine di esplorazione."""
    out, exp = [], TopExp_Explorer(shape, TopAbs_SOLID)
    while exp.More():
        out.append(TopoDS.Solid_s(exp.Current()))
        exp.Next()
    return out


def touching_pairs(shape: TopoDS_Shape, tol: float = 1e-3) -> list[tuple[int, int]]:
    """Coppie di solidi (indici 0-based, come in `solids`) a distanza <= tol.

    Il calcolo esatto della distanza è costoso, quindi prima si scartano le
    coppie i cui bounding box (allargati di `tol`) non si toccano. Il costo
    resta quadratico nel numero di corpi: va bene per assiemi di decine di
    parti, non di migliaia.
    """
    sol = solids(shape)
    boxes = []
    for s in sol:
        b = Bnd_Box()
        BRepBndLib.Add_s(s, b)
        b.Enlarge(tol)
        boxes.append(b)
    pairs = []
    for i in range(len(sol)):
        for j in range(i + 1, len(sol)):
            if boxes[i].IsOut(boxes[j]):
                continue                      # box separati: non possono toccarsi
            d = BRepExtrema_DistShapeShape(sol[i], sol[j])
            d.Perform()
            if d.IsDone() and d.Value() <= tol:
                pairs.append((i, j))
    return pairs


def shared_faces(shape: TopoDS_Shape) -> int:
    """Numero di facce che appartengono a due o più solidi.

    Vale 0 per un assieme appena letto da STEP; dopo l'imprint conta le
    interfacce collegate.
    """
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_FACE, TopAbs_SOLID, m)
    return sum(1 for i in range(1, m.Size() + 1) if m.FindFromIndex(i).Size() >= 2)


def imprint(shape: TopoDS_Shape, fuzzy: float = 0.0) -> TopoDS_Shape:
    """Esegue il General Fuse (BRepAlgoAPI_BuilderAlgo) tra i solidi.

    Le facce a contatto vengono divise e condivise tra i corpi: la mesh
    risulta conforme. A differenza di una fusione booleana i solidi restano
    separati, quindi si possono ancora assegnare materiali diversi.

    `fuzzy` è la distanza entro cui due facce sono considerate a contatto:
    utile quando il CAD ha lasciato piccoli giochi o compenetrazioni.
    Con meno di due solidi la shape viene restituita invariata.
    Solleva RuntimeError se l'algoritmo non riesce.
    """
    sol = solids(shape)
    if len(sol) < 2:
        return shape
    args = TopTools_ListOfShape()
    for s in sol:
        args.Append(s)
    gf = BRepAlgoAPI_BuilderAlgo()
    gf.SetArguments(args)
    gf.SetRunParallel(True)
    if fuzzy > 0:
        gf.SetFuzzyValue(fuzzy)
    gf.Build()
    if not gf.IsDone():
        raise RuntimeError("Imprint (General Fuse) non riuscito")
    return gf.Shape()
