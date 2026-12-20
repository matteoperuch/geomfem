"""Utilità topologiche: iterazione, adiacenza, statistiche."""
from __future__ import annotations

from dataclasses import dataclass, asdict

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Face
from OCP.TopTools import (
    TopTools_IndexedMapOfShape,
    TopTools_IndexedDataMapOfShapeListOfShape,
)


def faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    """Facce uniche della shape, in ordine stabile (indice 1..N come in OCCT)."""
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, m)
    return [TopoDS.Face_s(m.FindKey(i)) for i in range(1, m.Size() + 1)]


def count(shape: TopoDS_Shape, kind) -> int:
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return m.Size()


class Adjacency:
    """Mappa spigolo -> facce e faccia -> facce vicine."""

    def __init__(self, shape: TopoDS_Shape):
        self.shape = shape
        self.edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, self.edge_faces)
        self.face_index = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, TopAbs_FACE, self.face_index)

    def index(self, face: TopoDS_Shape) -> int:
        """Indice 1-based della faccia (0 se assente)."""
        return self.face_index.FindIndex(face)

    def face(self, idx: int) -> TopoDS_Face:
        return TopoDS.Face_s(self.face_index.FindKey(idx))

    def edges_of(self, face: TopoDS_Face):
        exp = TopExp_Explorer(face, TopAbs_EDGE)
        seen = set()
        while exp.More():
            e = TopoDS.Edge_s(exp.Current())
            k = self.edge_faces.FindIndex(e)
            if k and k not in seen:
                seen.add(k)
                yield k, e
            exp.Next()

    def faces_of_edge(self, edge_key: int) -> list[int]:
        lst = self.edge_faces.FindFromIndex(edge_key)
        return sorted({self.index(f) for f in lst})

    def neighbours(self, face_idx: int) -> set[int]:
        out: set[int] = set()
        for k, _ in self.edges_of(self.face(face_idx)):
            out.update(self.faces_of_edge(k))
        out.discard(face_idx)
        return out


@dataclass
class ShapeStats:
    solids: int
    faces: int
    edges: int
    volume: float
    area: float
    valid: bool

    def as_dict(self):
        return asdict(self)


def stats(shape: TopoDS_Shape) -> ShapeStats:
    vp, sp = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, vp)
    BRepGProp.SurfaceProperties_s(shape, sp)
    return ShapeStats(
        solids=count(shape, TopAbs_SOLID),
        faces=count(shape, TopAbs_FACE),
        edges=count(shape, TopAbs_EDGE),
        volume=abs(vp.Mass()),
        area=sp.Mass(),
        valid=BRepCheck_Analyzer(shape).IsValid(),
    )
