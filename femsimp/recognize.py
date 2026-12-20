"""Riconoscimento automatico delle feature da semplificare.

Ogni riconoscitore riceve la shape e un'Adjacency e restituisce una lista di
Feature. Per aggiungerne uno nuovo: scrivi una funzione con la stessa firma e
registrala in RECOGNIZERS (vedi la guida per lo sviluppatore).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface, BRepAdaptor_Curve
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Torus, GeomAbs_Plane
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS_Face, TopoDS_Shape
from OCP.gp import gp_Vec, gp_Dir

from .topo import Adjacency

TWO_PI = 2 * math.pi


@dataclass
class Feature:
    kind: str                 # "hole" | "fillet" | ...
    faces: list[int]          # indici 1-based delle facce nella shape di partenza
    size: float               # diametro (fori) o raggio (raccordi), in unità del modello
    info: dict = field(default_factory=dict)
    status: str = "found"     # found | removed | failed | kept

    def as_dict(self):
        return {"kind": self.kind, "faces": self.faces, "size": round(self.size, 6),
                "status": self.status, **self.info}


# ---------------------------------------------------------------- geometria

def face_normal(face: TopoDS_Face, u: float, v: float) -> tuple:
    """Punto e normale uscente dal materiale (tiene conto dell'orientamento)."""
    ad = BRepAdaptor_Surface(face)
    props = BRepLProp_SLProps(ad, u, v, 1, 1e-7)
    if not props.IsNormalDefined():
        return props.Value(), None
    n = props.Normal()
    if face.Orientation() == TopAbs_REVERSED:
        n = n.Reversed()
    return props.Value(), n


def face_center_uv(face: TopoDS_Face):
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    return (umin + umax) / 2, (vmin + vmax) / 2, umax - umin


def normal_at_point(face: TopoDS_Face, pnt) -> gp_Dir | None:
    surf = BRep_Tool.Surface_s(face)
    uv = ShapeAnalysis_Surface(surf).ValueOfUV(pnt, 1e-6)
    return face_normal(face, uv.X(), uv.Y())[1]


def edge_mid_point(edge):
    c = BRepAdaptor_Curve(edge)
    return c.Value((c.FirstParameter() + c.LastParameter()) / 2)


def is_concave_cylinder(face: TopoDS_Face) -> bool:
    """True se la normale uscente punta verso l'asse (materiale fuori dal cilindro)."""
    cyl = BRepAdaptor_Surface(face).Cylinder()
    u, v, _ = face_center_uv(face)
    p, n = face_normal(face, u, v)
    if n is None:
        return False
    ax = cyl.Axis()
    to_p = gp_Vec(ax.Location(), p)
    d = gp_Vec(ax.Direction())
    radial = to_p - d.Multiplied(to_p.Dot(d))      # dall'asse verso il punto
    return gp_Vec(n).Dot(radial) < 0


def tangent_edges(adj: Adjacency, fidx: int, max_angle_deg: float) -> int:
    """Quanti spigoli della faccia sono tangenti (G1) alla faccia vicina."""
    face = adj.face(fidx)
    limit = math.radians(max_angle_deg)
    n_tan = 0
    for k, edge in adj.edges_of(face):
        others = [f for f in adj.faces_of_edge(k) if f != fidx]
        if len(others) != 1 or BRep_Tool.Degenerated_s(edge):
            continue
        p = edge_mid_point(edge)
        n1 = normal_at_point(face, p)
        n2 = normal_at_point(adj.face(others[0]), p)
        if n1 is not None and n2 is not None and n1.Angle(n2) < limit:
            n_tan += 1
    return n_tan


# ---------------------------------------------------------------- fori

def _axis_key(cyl, tol: float):
    """Chiave per raggruppare cilindri coassiali con lo stesso raggio."""
    ax = cyl.Axis()
    d = ax.Direction()
    dx, dy, dz = d.X(), d.Y(), d.Z()
    # orientamento canonico della direzione
    if (dx, dy, dz) < (0, 0, 0):
        dx, dy, dz = -dx, -dy, -dz
    # punto dell'asse più vicino all'origine
    o = ax.Location()
    t = o.X() * dx + o.Y() * dy + o.Z() * dz
    px, py, pz = o.X() - t * dx, o.Y() - t * dy, o.Z() - t * dz
    r = lambda x: round(x / tol)
    return (r(dx * 1e3), r(dy * 1e3), r(dz * 1e3), r(px), r(py), r(pz), r(cyl.Radius()))


def find_holes(shape: TopoDS_Shape, adj: Adjacency, max_diameter: float,
               tol: float = 1e-3, **_) -> list[Feature]:
    groups: dict[tuple, list[int]] = {}
    spans: dict[tuple, float] = {}
    radius: dict[tuple, float] = {}
    for i in range(1, adj.face_index.Size() + 1):
        f = adj.face(i)
        ad = BRepAdaptor_Surface(f)
        if ad.GetType() != GeomAbs_Cylinder or not is_concave_cylinder(f):
            continue
        cyl = ad.Cylinder()
        key = _axis_key(cyl, tol)
        groups.setdefault(key, []).append(i)
        spans[key] = spans.get(key, 0.0) + face_center_uv(f)[2]
        radius[key] = cyl.Radius()

    feats = []
    for key, members in groups.items():
        if spans[key] < TWO_PI - 1e-3:
            continue                      # cilindro parziale: non è un foro
        d = 2 * radius[key]
        hole = set(members)
        # tappi (fondo di un foro cieco, punta conica): facce che toccano solo il foro
        changed = True
        while changed:
            changed = False
            for f in list(hole):
                for nb in adj.neighbours(f):
                    if nb not in hole and adj.neighbours(nb) <= hole:
                        hole.add(nb)
                        changed = True
        blind = len(hole) > len(members)
        feat = Feature("hole", sorted(hole), d, {"blind": blind})
        if d > max_diameter:
            feat.status = "kept"
        feats.append(feat)
    return feats


# ---------------------------------------------------------------- raccordi

def find_fillets(shape: TopoDS_Shape, adj: Adjacency, max_radius: float,
                 exclude: set[int] | None = None, tangency_deg: float = 3.0,
                 **_) -> list[Feature]:
    exclude = exclude or set()
    feats = []
    for i in range(1, adj.face_index.Size() + 1):
        if i in exclude:
            continue
        f = adj.face(i)
        ad = BRepAdaptor_Surface(f)
        t = ad.GetType()
        if t == GeomAbs_Cylinder:
            r = ad.Cylinder().Radius()
            if face_center_uv(f)[2] >= TWO_PI - 1e-3:
                continue                  # cilindro completo: albero o foro
        elif t == GeomAbs_Torus:
            r = ad.Torus().MinorRadius()
        else:
            continue
        if tangent_edges(adj, i, tangency_deg) < 2:
            continue                      # non raccorda due facce
        convex = None
        if t == GeomAbs_Cylinder:
            convex = not is_concave_cylinder(f)
        feat = Feature("fillet", [i], r, {"surface": "cylinder" if t == GeomAbs_Cylinder else "torus",
                                          "convex": convex})
        if r > max_radius:
            feat.status = "kept"
        feats.append(feat)
    return feats
