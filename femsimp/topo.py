"""Utilità topologiche: elenco delle facce, adiacenza, statistiche.

Convenzione sugli indici: OCCT numera gli elementi delle sue mappe indicizzate
da 1 a N. Qui manteniamo la stessa convenzione, così l'indice di una faccia
nel report coincide con quello di TopTools_IndexedMapOfShape e lo 0 può
significare "faccia non trovata".
"""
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
    """Facce uniche della shape, in ordine stabile.

    L'elemento i della lista corrisponde all'indice OCCT i + 1. Le facce
    condivise (ad esempio tra due solidi dopo un imprint) compaiono una volta.
    """
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, m)
    return [TopoDS.Face_s(m.FindKey(i)) for i in range(1, m.Size() + 1)]


def count(shape: TopoDS_Shape, kind) -> int:
    """Numero di elementi unici di un tipo (TopAbs_FACE, TopAbs_EDGE, ...)."""
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return m.Size()


class Adjacency:
    """Relazioni di vicinanza tra facce, calcolate una volta per shape.

    Contiene due mappe OCCT:
        edge_faces  spigolo -> lista delle facce che lo contengono
        face_index  faccia  -> indice stabile 1..N

    Due facce sono vicine se hanno almeno uno spigolo in comune. L'oggetto
    va ricostruito ogni volta che la shape cambia: gli indici di una shape
    non valgono per un'altra.
    """

    def __init__(self, shape: TopoDS_Shape):
        self.shape = shape
        self.edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, self.edge_faces)
        self.face_index = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, TopAbs_FACE, self.face_index)

    def index(self, face: TopoDS_Shape) -> int:
        """Indice 1-based della faccia, 0 se la faccia non appartiene alla shape.

        Il confronto è per identità topologica (IsSame), non per geometria:
        serve a ritrovare una faccia della shape originale in una shape
        modificata, se l'algoritmo l'ha lasciata intatta.
        """
        return self.face_index.FindIndex(face)

    def face(self, idx: int) -> TopoDS_Face:
        """Faccia con indice 1-based `idx`."""
        return TopoDS.Face_s(self.face_index.FindKey(idx))

    def edges_of(self, face: TopoDS_Face):
        """Genera le coppie (chiave_spigolo, spigolo) della faccia, senza ripetizioni.

        Uno spigolo può comparire due volte nello stesso wire (ad esempio la
        cucitura di un cilindro): il set `seen` evita di contarlo due volte.
        """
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
        """Indici delle facce che contengono lo spigolo con chiave `edge_key`."""
        lst = self.edge_faces.FindFromIndex(edge_key)
        return sorted({self.index(f) for f in lst})

    def neighbours(self, face_idx: int) -> set[int]:
        """Indici delle facce che condividono almeno uno spigolo con `face_idx`."""
        out: set[int] = set()
        for k, _ in self.edges_of(self.face(face_idx)):
            out.update(self.faces_of_edge(k))
        out.discard(face_idx)   # una faccia non è vicina di sé stessa
        return out


@dataclass
class ShapeStats:
    """Fotografia numerica di una shape, usata nel report prima e dopo."""
    solids: int      # numero di solidi
    faces: int       # numero di facce uniche
    edges: int       # numero di spigoli unici
    volume: float    # volume totale, in unità del modello al cubo
    area: float      # area totale delle facce
    valid: bool      # esito di BRepCheck_Analyzer: True se la topologia è corretta

    def as_dict(self):
        """Versione dizionario, serializzabile in JSON."""
        return asdict(self)


def stats(shape: TopoDS_Shape) -> ShapeStats:
    """Calcola le statistiche di una shape.

    Il volume è preso in valore assoluto perché un solido con orientamento
    invertito darebbe un volume negativo.
    """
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
