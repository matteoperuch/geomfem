"""Rimozione delle feature con BRepAlgoAPI_Defeaturing e unione delle facce."""
from __future__ import annotations

from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS_Shape

from .recognize import Feature
from .topo import Adjacency


def _remove(shape: TopoDS_Shape, faces) -> TopoDS_Shape | None:
    lst = TopTools_ListOfShape()
    for f in faces:
        lst.Append(f)
    algo = BRepAlgoAPI_Defeaturing()
    algo.SetShape(shape)
    algo.AddFacesToRemove(lst)
    algo.SetRunParallel(True)
    algo.SetToFillHistory(False)
    algo.Build()
    if not algo.IsDone():
        return None
    out = algo.Shape()
    if out.IsNull() or not BRepCheck_Analyzer(out).IsValid():
        return None
    return out


def remove_features(shape: TopoDS_Shape, features: list[Feature]) -> TopoDS_Shape:
    """Rimuove le feature con status 'found'.

    Strategia: prima tutte insieme (più veloce). Se OCCT fallisce, una alla
    volta, in modo che una feature problematica non blocchi le altre. Le facce
    sono riferite alla shape di partenza: nella modalità una-alla-volta vengono
    ritrovate per identità geometrica nella shape corrente tramite IsSame.
    """
    todo = [f for f in features if f.status == "found"]
    if not todo:
        return shape
    adj0 = Adjacency(shape)
    face_sets = {id(f): [adj0.face(i) for i in f.faces] for f in todo}

    all_faces = [fc for f in todo for fc in face_sets[id(f)]]
    out = _remove(shape, all_faces)
    if out is not None:
        for f in todo:
            f.status = "removed"
        return out

    current = shape
    for f in todo:
        adj = Adjacency(current)
        faces_now = [fc for fc in face_sets[id(f)] if adj.index(fc)]
        if len(faces_now) != len(face_sets[id(f)]):
            f.status = "failed"
            f.info["reason"] = "facce modificate da una rimozione precedente"
            continue
        res = _remove(current, faces_now)
        if res is None:
            f.status = "failed"
            f.info["reason"] = "BRepAlgoAPI_Defeaturing non riuscito"
        else:
            f.status = "removed"
            current = res
    return current


def unify(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Unisce facce e spigoli che giacciono sulla stessa superficie/curva."""
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    u.Build()
    return u.Shape()
