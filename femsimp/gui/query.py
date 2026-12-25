"""Misure e descrizione di corpi, facce, spigoli e vertici.

Usato dal pannello Proprietà, dallo strumento Misura e dalla barra di stato.
"""
from __future__ import annotations

import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import (GeomAbs_BSplineSurface, GeomAbs_BezierSurface, GeomAbs_Circle,
                         GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Ellipse, GeomAbs_Line,
                         GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus)
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape
from OCP.gp import gp_Dir, gp_Pnt

from ..assembly import solids
from ..recognize import face_center_uv, face_normal, is_concave_cylinder
from .document import BODY, EDGE, FACE, VERTEX

# Densità in kg/m³. Le lunghezze del modello sono in millimetri.
MATERIALS = {"Acciaio": 7850.0, "Alluminio": 2700.0, "Titanio": 4430.0,
             "Ghisa": 7200.0, "Rame": 8960.0, "ABS": 1050.0}

SURFACES = {GeomAbs_Plane: "Piano", GeomAbs_Cylinder: "Cilindro", GeomAbs_Cone: "Cono",
            GeomAbs_Sphere: "Sfera", GeomAbs_Torus: "Toro",
            GeomAbs_BSplineSurface: "BSpline", GeomAbs_BezierSurface: "Bezier"}
CURVES = {GeomAbs_Line: "Linea", GeomAbs_Circle: "Cerchio", GeomAbs_Ellipse: "Ellisse"}


def bbox(shape: TopoDS_Shape) -> tuple | None:
    """Ingombro (xmin, ymin, zmin, xmax, ymax, zmax), None se la shape è vuota.

    AddOptimal calcola il box sulla geometria esatta: Add_s su superfici curve
    darebbe un ingombro più grande del vero.
    """
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    return None if b.IsVoid() else b.Get()


def volume(shape: TopoDS_Shape) -> float:
    """Volume della shape, in valore assoluto (vedi femsimp.topo.stats)."""
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return abs(p.Mass())


def area(shape: TopoDS_Shape) -> float:
    """Area totale delle facce."""
    p = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, p)
    return p.Mass()


def face_width(face) -> float:
    """Larghezza di una faccia: lato corto del rettangolo con stessa area e perimetro.

    È esatta per i rettangoli e una buona stima per le strisce sottili, anche
    curve. Per forme più compatte di un quadrato (un disco) quel rettangolo non
    esiste e si usa la radice dell'area.
    """
    p = GProp_GProps()
    BRepGProp.LinearProperties_s(face, p)
    a, half = area(face), p.Mass() / 2
    delta = half * half - 4 * a
    # Forma equivalente a (half - sqrt(delta)) / 2, ma senza sottrarre due
    # numeri quasi uguali quando la striscia è molto sottile.
    return 2 * a / (half + math.sqrt(delta)) if delta > 0 else math.sqrt(a)


def length(edge) -> float:
    """Lunghezza dello spigolo; 0 per uno spigolo degenere."""
    p = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, p)
    return p.Mass()


def centroid(shape: TopoDS_Shape) -> gp_Pnt:
    """Baricentro del volume."""
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return p.CentreOfMass()


def is_surface(shape: TopoDS_Shape) -> bool:
    """True se la shape è fatta di sole superfici, senza solidi."""
    return not solids(shape)


def is_line(shape: TopoDS_Shape) -> bool:
    """True se la shape è fatta di sole curve, come l'asse di una trave."""
    return not TopExp_Explorer(shape, TopAbs_FACE).More()


def is_valid(shape: TopoDS_Shape) -> bool:
    """Esito del controllo topologico di OCCT."""
    return BRepCheck_Analyzer(shape).IsValid()


def surface(face) -> dict:
    """Tipo e parametri della superficie di una faccia.

    Chiavi: type (nome italiano), radius (None se non definito), axis
    (gp_Ax1 per cilindri, coni e tori), concave (solo cilindri).
    """
    ad = BRepAdaptor_Surface(face)
    t = ad.GetType()
    out = {"type": SURFACES.get(t, "Altra"), "radius": None, "axis": None, "concave": None}
    if t == GeomAbs_Cylinder:
        c = ad.Cylinder()
        out.update(radius=c.Radius(), axis=c.Axis(), concave=is_concave_cylinder(face))
    elif t == GeomAbs_Cone:
        out.update(axis=ad.Cone().Axis())
    elif t == GeomAbs_Torus:
        out.update(radius=ad.Torus().MinorRadius(), axis=ad.Torus().Axis())
    elif t == GeomAbs_Sphere:
        out.update(radius=ad.Sphere().Radius())
    return out


def curve(edge) -> dict:
    """Tipo, raggio e direzione della curva di uno spigolo.

    `direction` è la direzione della linea o l'asse del cerchio, None altrimenti.
    """
    if BRep_Tool.Degenerated_s(edge):
        return {"type": "Degenere", "radius": None, "direction": None}
    ad = BRepAdaptor_Curve(edge)
    t = ad.GetType()
    out = {"type": CURVES.get(t, "Curva"), "radius": None, "direction": None}
    if t == GeomAbs_Line:
        out["direction"] = ad.Line().Direction()
    elif t == GeomAbs_Circle:
        out.update(radius=ad.Circle().Radius(), direction=ad.Circle().Axis().Direction())
    return out


def circle_center(edge) -> gp_Pnt | None:
    """Centro di uno spigolo circolare, None per gli altri."""
    if BRep_Tool.Degenerated_s(edge):
        return None
    ad = BRepAdaptor_Curve(edge)
    return ad.Circle().Location() if ad.GetType() == GeomAbs_Circle else None


def center_normal(face) -> tuple[gp_Pnt, gp_Dir | None]:
    """Punto centrale della faccia e normale uscente dal materiale."""
    u, v, _ = face_center_uv(face)
    return face_normal(face, u, v)


def direction_of(kind: str, shape) -> gp_Dir | None:
    """Direzione caratteristica: normale del piano, asse o direzione della linea."""
    if kind == FACE:
        s = surface(shape)
        if s["type"] == "Piano":
            return center_normal(shape)[1]
        return s["axis"].Direction() if s["axis"] else None
    if kind == EDGE:
        return curve(shape)["direction"]
    return None


def describe(kind: str, shape) -> str:
    """Descrizione breve, per la barra di stato e l'elenco della selezione."""
    if kind == BODY:
        return "Corpo"
    if kind == FACE:
        s = surface(shape)
        if s["radius"]:
            return f"Faccia {s['type'].lower()} R{s['radius']:.4g}"
        return f"Faccia {s['type'].lower()}"
    if kind == EDGE:
        c = curve(shape)
        return f"{c['type']} R{c['radius']:.4g}" if c["radius"] else f"{c['type']} L{length(shape):.4g}"
    return "Vertice"


def measure(kind_a: str, a, kind_b: str, b) -> dict:
    """Distanza minima e angolo tra due elementi.

    Restituisce distance, p1 e p2 (punti di minima distanza) e angle in gradi
    (None se uno dei due elementi non ha una direzione). L'angolo è quello
    acuto: il verso delle normali non conta.
    """
    d = BRepExtrema_DistShapeShape(a, b)
    d.Perform()
    if not d.IsDone() or d.NbSolution() == 0:
        raise ValueError("Distanza non calcolabile tra questi due elementi.")
    da, db = direction_of(kind_a, a), direction_of(kind_b, b)
    angle = None
    if da is not None and db is not None:
        angle = math.degrees(da.Angle(db))
        angle = min(angle, 180 - angle)
        # Un piano è rappresentato dalla normale: contro una retta o un asse
        # l'angolo cercato è il complementare.
        planes = [k == FACE and surface(s)["type"] == "Piano" for k, s in ((kind_a, a), (kind_b, b))]
        if planes[0] != planes[1]:
            angle = 90 - angle
    return {"distance": d.Value(), "p1": d.PointOnShape1(1), "p2": d.PointOnShape2(1),
            "angle": angle}


def section_rows(beam) -> list[tuple[str, list]]:
    """Categoria con il profilo di una trave; elenco vuoto se `beam` è None."""
    if beam is None:
        return []
    s, f = beam.section, lambda x: f"{x:.6g}"
    rows = [("Profilo", s.name), ("Area", f(s.area) + " mm²"), ("Iyy (asse forte)", f(s.iyy) + " mm⁴"),
            ("Izz", f(s.izz) + " mm⁴"), ("J (torsione)", f(s.torsion) + " mm⁴")]
    # Fuori dagli assi principali (angolari) Iyy e Izz non bastano.
    if abs(s.iyz) > 1e-4 * s.iyy:
        i1, i2, angle = s.principal
        rows += [("Iyz", f(s.iyz) + " mm⁴"), ("Principali", f"{f(i1)}; {f(i2)} mm⁴ a {angle:.4g}°")]
    z = beam.up
    # + 0.0 toglie il segno agli zeri negativi.
    rows.append(("Asse z locale", "; ".join(f"{round(v, 6) + 0.0:.4g}" for v in (z.X(), z.Y(), z.Z()))))
    return [("Sezione", rows)]


def properties(kind: str, shape, material: str = "Acciaio", thickness: float = 0.0,
               beam=None) -> list[tuple[str, list]]:
    """Proprietà geometriche raggruppate per categoria: [(categoria, [(nome, testo)])].

    `thickness` serve solo ai corpi superficie, per calcolarne la massa; `beam`
    (femsimp.beams.Beam) solo alle travi, per la sezione.
    """
    f = lambda x: f"{x:.6g}"
    p = lambda q: f"{q.X():.4g}; {q.Y():.4g}; {q.Z():.4g}"
    if kind == FACE:
        s = surface(shape)
        rows = [("Tipo", s["type"]), ("Area", f(area(shape)) + " mm²")]
        if s["radius"]:
            rows += [("Raggio", f(s["radius"]) + " mm"), ("Diametro", f(2 * s["radius"]) + " mm")]
        if s["concave"] is not None:
            rows.append(("Lato", "Concavo (foro o raccordo interno)" if s["concave"] else "Convesso"))
        c, n = center_normal(shape)
        rows.append(("Punto centrale", p(c)))
        if n is not None and s["type"] == "Piano":
            rows.append(("Normale", p(n)))
        return [("Faccia", rows)]
    if kind == EDGE:
        c = curve(shape)
        rows = [("Tipo", c["type"]), ("Lunghezza", f(length(shape)) + " mm")]
        if c["radius"]:
            rows += [("Raggio", f(c["radius"]) + " mm"), ("Diametro", f(2 * c["radius"]) + " mm")]
        if c["direction"]:
            rows.append(("Direzione", p(c["direction"])))
        return [("Spigolo", rows)]
    if kind == VERTEX:
        return [("Vertice", [("Posizione", p(BRep_Tool.Pnt_s(shape)))])]
    b = bbox(shape)
    if is_line(shape):
        mass = [("Lunghezza", f(beam.length if beam else length(shape)) + " mm")]
        if beam:
            v = beam.length * beam.section.area
            mass += [("Volume", f(v) + " mm³"), ("Massa", f(v * 1e-9 * MATERIALS.get(material, 0)) + " kg")]
    elif is_surface(shape):
        # Il volume di una superficie aperta non ha senso: conta area per spessore.
        a = area(shape)
        mass = [("Area", f(a) + " mm²")]
        if thickness:
            mass += [("Volume", f(a * thickness) + " mm³"),
                     ("Massa", f(a * thickness * 1e-9 * MATERIALS.get(material, 0)) + " kg")]
    else:
        v = volume(shape)
        mass = [("Volume", f(v) + " mm³"), ("Area", f(area(shape)) + " mm²"),
                ("Massa", f(v * 1e-9 * MATERIALS.get(material, 0)) + " kg"),
                ("Baricentro", p(centroid(shape)))]
    size = [("Dimensioni", f"{b[3]-b[0]:.5g} × {b[4]-b[1]:.5g} × {b[5]-b[2]:.5g} mm")] if b else []
    return section_rows(beam) + [("Proprietà di massa", mass), ("Ingombro", size),
            ("Controllo", [("Geometria valida", "Sì" if is_valid(shape) else "No")])]
