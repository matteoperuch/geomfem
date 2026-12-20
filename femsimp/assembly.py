"""Assiemi: contatti tra corpi e imprint per una mesh conforme."""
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
    out, exp = [], TopExp_Explorer(shape, TopAbs_SOLID)
    while exp.More():
        out.append(TopoDS.Solid_s(exp.Current()))
        exp.Next()
    return out


def touching_pairs(shape: TopoDS_Shape, tol: float = 1e-3) -> list[tuple[int, int]]:
    """Coppie di solidi (indici 0-based) a distanza <= tol.

    Prefiltro sui bounding box, poi distanza esatta con BRepExtrema.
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
                continue
            d = BRepExtrema_DistShapeShape(sol[i], sol[j])
            d.Perform()
            if d.IsDone() and d.Value() <= tol:
                pairs.append((i, j))
    return pairs


def shared_faces(shape: TopoDS_Shape) -> int:
    """Numero di facce che appartengono a due o più solidi."""
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_FACE, TopAbs_SOLID, m)
    return sum(1 for i in range(1, m.Size() + 1) if m.FindFromIndex(i).Size() >= 2)


def imprint(shape: TopoDS_Shape, fuzzy: float = 0.0) -> TopoDS_Shape:
    """General Fuse (BRepAlgoAPI_BuilderAlgo) tra i solidi.

    Le facce a contatto vengono divise e condivise tra i corpi: la mesh risulta
    conforme (stessi nodi sull'interfaccia). I solidi restano separati, quindi
    si possono assegnare materiali diversi a ciascuno.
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
