"""Estrazione di elementi trave (beam) da solidi allungati a sezione costante.

Come il comando Extract di SpaceClaim: da ogni solido si ricavano una linea
d'asse, che passa per il baricentro della sezione, il profilo e il suo
orientamento. Le travi con lo stesso profilo ne condividono uno solo.

    1. extract        solido -> Beam, dritta oppure piegata (tratti e archi)
    2. share          riconosce i profili uguali, anche ruotati o specchiati
    3. connect        porta le linee d'asse a incontrarsi nei nodi
    4. to_solid       ricostruisce il solido, per il controllo e la vista 3D

Assi locali: x lungo la trave, y e z nel piano della sezione. Con Iyy >= Izz
l'asse z è quello "alto" del profilo (l'anima di una IPE). Lunghezze in mm.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_BuilderAlgo, BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_Transform
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import (GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane,
                         GeomAbs_SurfaceOfExtrusion, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus)
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Lin, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec

from .assembly import solids, touching_pairs
from .defeature import unify
from .profiles import classify, torsion_constant
from .recognize import face_center_uv, face_normal
from .topo import Adjacency

ANG = 1e-4          # tolleranza sulle direzioni (seno dell'angolo)
STATIONS = 11       # sezioni di controllo lungo un solido dritto


class BeamError(RuntimeError):
    """Il solido non è una trave, con il motivo da mostrare all'utente."""


@dataclass(eq=False)
class Section:
    """Profilo condiviso da una o più travi.

    `face` è la sezione nel piano locale YZ, con il baricentro nell'origine.
    Iyy è l'integrale di z² (flessione attorno a y), Izz quello di y².
    """
    face: TopoDS_Shape
    name: str
    area: float
    iyy: float
    izz: float
    iyz: float
    size: tuple                     # ingombro (larghezza lungo y, altezza lungo z)
    _torsion: float | None = field(default=None, repr=False)

    @property
    def torsion(self) -> float:
        """Costante di torsione J; il calcolo parte solo alla prima richiesta."""
        if self._torsion is None:
            self._torsion = torsion_constant(self.face)
        return self._torsion

    @property
    def principal(self) -> tuple[float, float, float]:
        """Momenti principali (I1, I2) e angolo in gradi dell'asse forte rispetto a y."""
        mean, half = (self.iyy + self.izz) / 2, (self.iyy - self.izz) / 2
        r = math.hypot(half, self.iyz)
        angle = math.degrees(math.atan2(-self.iyz, half)) / 2 if r > 1e-6 * mean else 0.0
        return mean + r, mean - r, angle


def make_section(face, name: str = "") -> Section:
    """Profilo da una faccia già in coordinate locali; senza nome lo riconosce."""
    g, b = _props(face), _box(face)
    m = g.MatrixOfInertia()
    # Nel piano x = 0 la matrice di OCCT dà direttamente gli integrali di z² e y².
    return Section(face, name or classify(face, g.Mass()), g.Mass(), m.Value(2, 2), m.Value(3, 3),
                   -m.Value(2, 3), (b[4] - b[1], b[5] - b[2]))


@dataclass(eq=False)
class Beam:
    """Una trave: tratti dell'asse in sequenza, profilo e direzione locale z iniziale.

    Un tratto dritto è (inizio, fine). Un arco è (inizio, fine, asse di
    rotazione, angolo in radianti): la sezione ruota con lui.
    """
    path: list
    section: Section
    up: gp_Dir
    fill: float = 1.0               # volume del solido / (area per lunghezza)

    @property
    def length(self) -> float:
        """Lunghezza dell'asse."""
        return sum(s[0].Distance(s[1]) if len(s) == 2 else gp_Lin(s[2]).Distance(s[0]) * s[3] for s in self.path)

    def tangent(self, end: int) -> gp_Vec:
        """Direzione dell'asse che esce dalla trave: end = 0 all'inizio, 1 alla fine."""
        s = self.path[-end]
        if len(s) == 2:
            t = gp_Vec(s[0], s[1])
        else:
            t = gp_Vec(s[2].Direction()).Crossed(gp_Vec(s[2].Location(), s[end]))
        return t.Normalized().Multiplied(1 if end else -1)

    def stations(self) -> list[tuple]:
        """Per ogni tratto: (inizio, punto medio, fine, lunghezza, z locale all'inizio)."""
        out, up = [], self.up
        for s in self.path:
            if len(s) == 2:
                mid = gp_Pnt(*((getattr(s[0], c)() + getattr(s[1], c)()) / 2 for c in "XYZ"))
            else:
                mid = s[0].Rotated(s[2], s[3] / 2)
            out.append((s[0], mid, s[1], Beam([s], self.section, up).length, up))
            up = _carry(s, up)
        return out

    def edges(self) -> list:
        """Uno spigolo OCCT per ogni tratto."""
        out = []
        for s in self.path:
            if len(s) == 2:
                out.append(BRepBuilderAPI_MakeEdge(s[0], s[1]).Edge())
                continue
            line = gp_Lin(s[2])
            foot = s[2].Location().Translated(
                gp_Vec(s[2].Direction()).Multiplied(gp_Vec(s[2].Location(), s[0]).Dot(gp_Vec(s[2].Direction()))))
            circle = gp_Circ(gp_Ax2(foot, s[2].Direction(), gp_Dir(gp_Vec(foot, s[0]))), line.Distance(s[0]))
            out.append(BRepBuilderAPI_MakeEdge(circle, 0.0, s[3]).Edge())
        return out


# ------------------------------------------------------------- utilità

def _props(shape, kind: str = "area") -> GProp_GProps:
    """Proprietà di massa di una superficie ("area") o di un solido ("volume")."""
    p = GProp_GProps()
    (BRepGProp.SurfaceProperties_s if kind == "area" else BRepGProp.VolumeProperties_s)(shape, p)
    return p


def _explore(shape, kind, cast) -> list:
    """Sottoelementi del tipo dato."""
    out, exp = [], TopExp_Explorer(shape, kind)
    while exp.More():
        out.append(cast(exp.Current()))
        exp.Next()
    return out


def _box(shape) -> tuple:
    """Ingombro esatto, senza il margine di tolleranza."""
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    return b.Get()


def _to_local(p: gp_Pnt, x: gp_Dir, z: gp_Dir) -> gp_Trsf:
    """Trasformazione dalle coordinate globali a quelle con origine `p` e assi x, z."""
    t = gp_Trsf()
    t.SetTransformation(gp_Ax3(p, z, x))
    return t


def _parallel(a: gp_Dir, b: gp_Dir) -> bool:
    """True se due direzioni sono parallele, in un verso o nell'altro."""
    return gp_Vec(a).Crossed(gp_Vec(b)).Magnitude() < ANG


def _is_lateral(face, d: gp_Dir) -> bool:
    """True se la faccia è un'estrusione lungo `d`, cioè un fianco della trave."""
    ad = BRepAdaptor_Surface(face)
    t = ad.GetType()
    if t == GeomAbs_Plane:
        return abs(ad.Plane().Axis().Direction().Dot(d)) < ANG
    if t == GeomAbs_Cylinder:
        return _parallel(ad.Cylinder().Axis().Direction(), d)
    if t == GeomAbs_SurfaceOfExtrusion:
        return _parallel(ad.Direction(), d)
    if t in (GeomAbs_Cone, GeomAbs_Torus):
        return False
    # Superficie generica (molti STEP salvano così le estrusioni): decide la normale.
    a, b, c, e = ad.FirstUParameter(), ad.LastUParameter(), ad.FirstVParameter(), ad.LastVParameter()
    for u in (0.1, 0.5, 0.9):
        for v in (0.1, 0.5, 0.9):
            n = face_normal(face, a + u * (b - a), c + v * (e - c))[1]
            if n is None or abs(n.Dot(d)) > 1e-3:
                return False
    return True


# ------------------------------------------------------------- profilo

def _frame(face, x: gp_Dir) -> tuple[gp_Pnt, gp_Dir]:
    """Baricentro e direzione z della sezione.

    Gli assi seguono i lati dritti più lunghi, non gli assi principali: per un
    angolare sono le ali, come nelle tabelle dei profili. Tra i due lati vince
    quello con Iyy maggiore; a parità (quadrati, tubi) quello più vicino alla
    verticale globale.
    """
    p = _props(face)
    c, m = p.CentreOfMass(), p.MatrixOfInertia()
    world = min((gp_Dir(0, 0, 1), gp_Dir(0, 1, 0)), key=lambda w: abs(w.Dot(x)) > 0.99)
    base = gp_Dir(gp_Vec(world).Subtracted(gp_Vec(x).Multiplied(world.Dot(x))))
    side = x.Crossed(base)
    weight: dict[int, list] = {}
    for e in _explore(face, TopAbs_EDGE, TopoDS.Edge_s):
        k = BRepAdaptor_Curve(e)
        if k.GetType() == GeomAbs_Line:
            d = k.Line().Direction()
            a = math.degrees(math.atan2(d.Dot(side), d.Dot(base))) % 90
            w = weight.setdefault(round(a, 2) % 90, [0.0, a])
            w[0] += abs(k.LastParameter() - k.FirstParameter())
    angle = math.radians(max(weight.values())[1]) if weight else 0.0

    def turned(a: float) -> gp_Dir:
        """`base` ruotata di `a` attorno a x."""
        return gp_Dir(gp_Vec(base).Multiplied(math.cos(a)).Added(gp_Vec(side).Multiplied(math.sin(a))))

    def moment(z: gp_Dir) -> float:
        """Integrale di z², cioè l'inerzia attorno all'asse y = z ^ x."""
        y = z.Crossed(x)
        v = [y.X(), y.Y(), y.Z()]
        return sum(v[i] * v[j] * m.Value(i + 1, j + 1) for i in range(3) for j in range(3))

    options = [turned(angle + k * math.pi / 2) for k in range(4)]
    top = max(map(moment, options))
    return c, max((z for z in options if moment(z) > top * (1 - 1e-4)), key=lambda z: round(z.Dot(base), 6))


def _section(face, p: gp_Pnt, x: gp_Dir, z: gp_Dir) -> Section:
    """Profilo in coordinate locali, con nome e proprietà."""
    local = BRepBuilderAPI_Transform(face, _to_local(p, x, z), True).Shape()
    return make_section(_explore(local, TopAbs_FACE, TopoDS.Face_s)[0])


def _signature(face) -> list[tuple]:
    """Punti che descrivono il contorno; i cerchi interi danno centro e raggio.

    Il vertice di un cerchio intero può stare ovunque, quindi non si può usare.
    """
    out = []
    for e in _explore(face, TopAbs_EDGE, TopoDS.Edge_s):
        k = BRepAdaptor_Curve(e)
        a, b = k.FirstParameter(), k.LastParameter()
        if k.GetType() == GeomAbs_Circle and b - a > 2 * math.pi - 1e-6:
            c = k.Circle().Location()
            out.append((c.Y(), c.Z(), k.Circle().Radius()))
        else:
            out += [(q.Y(), q.Z(), 0.0) for q in (k.Value(a), k.Value((a + b) / 2), k.Value(b))]
    return out


def _same(a: list, b: list, tol: float) -> bool:
    """True se due contorni coincidono: ogni punto dell'uno sta anche nell'altro."""
    near = lambda p, pts: any(math.dist(p, q) <= tol for q in pts)
    return len(a) == len(b) and all(near(p, b) for p in a) and all(near(p, a) for p in b)


def share(items: list[Beam], tol: float = 0.02) -> list[Section]:
    """Fa usare lo stesso profilo alle travi che lo hanno uguale; restituisce i profili.

    Un profilo a C può essere girato di 180° o visto dall'altro capo: si provano
    le rotazioni e il verso opposto dell'asse, poi si adegua la trave.
    """
    known: list[tuple[Section, list]] = []
    for b in items:
        pts = _signature(b.section.face)
        for s, ref in known:
            if abs(s.area - b.section.area) > 1e-3 * s.area + tol * tol:
                continue
            found = None
            for flip in (False, True):
                for k in range(4):
                    # Coordinate nella terna ruotata di k * 90°; col verso opposto y cambia segno.
                    cs, sn = ((1, 0), (0, 1), (-1, 0), (0, -1))[k]
                    moved = [((-1 if flip else 1) * (cs * y + sn * z), cs * z - sn * y, r) for y, z, r in pts]
                    if _same(moved, ref, tol):
                        found = flip, cs, sn
                        break
                if found:
                    break
            if found:
                flip, cs, sn = found
                if (cs, sn) != (1, 0):
                    x, z = b.tangent(0).Reversed(), gp_Vec(b.up)
                    y = z.Crossed(x)
                    b.up = gp_Dir(z.Multiplied(cs).Subtracted(y.Multiplied(sn)))
                if flip:
                    _reverse(b)
                b.section = s
                break
        else:
            known.append((b.section, pts))
    return [s for s, _ in known]


def _carry(seg, d: gp_Dir) -> gp_Dir:
    """Direzione della sezione alla fine di un tratto: in un arco ruota con lui."""
    return d if len(seg) == 2 else d.Rotated(seg[2], seg[3])


def _reverse(b: Beam) -> None:
    """Percorre la trave dall'altro capo, senza spostarla."""
    for s in b.path:
        b.up = _carry(s, b.up)
    b.path = [(s[1], s[0]) if len(s) == 2 else (s[1], s[0], s[2].Reversed(), s[3]) for s in reversed(b.path)]


# ----------------------------------------------------------- estrazione

def _direction(adj: Adjacency) -> gp_Dir:
    """Direzione dell'asse: quella con la maggiore area di fianchi paralleli."""
    options: list[gp_Dir] = []
    found = []
    for k in range(1, adj.edge_faces.Size() + 1):
        e = TopoDS.Edge_s(adj.edge_faces.FindKey(k))
        if not BRep_Tool.Degenerated_s(e):
            c = BRepAdaptor_Curve(e)
            if c.GetType() == GeomAbs_Line:
                found.append((c.LastParameter() - c.FirstParameter(), c.Line().Direction()))
    faces = [adj.face(i) for i in range(1, adj.face_index.Size() + 1)]
    for f in faces:
        ad = BRepAdaptor_Surface(f)
        if ad.GetType() == GeomAbs_Cylinder:
            found.append((ad.LastVParameter() - ad.FirstVParameter(), ad.Cylinder().Axis().Direction()))
    # Prima gli spigoli lunghi; oltre un certo numero le direzioni non aggiungono nulla.
    for _, d in sorted(found, key=lambda x: -x[0]):
        if len(options) < 12 and not any(_parallel(d, o) for o in options):
            options.append(d)
    if not options:
        raise BeamError("non c'è una direzione d'asse")
    areas = [_props(f).Mass() for f in faces]
    d = max(options, key=lambda o: sum(a for f, a in zip(faces, areas) if _is_lateral(f, o)))
    # Verso ripetibile: la componente maggiore è positiva.
    big = max((d.X(), d.Y(), d.Z()), key=lambda v: round(abs(v), 6))
    return d if big > 0 else d.Reversed()


def _straight(solid) -> Beam:
    """Trave dritta. Fori, intagli e tagli obliqui alle estremità sono ammessi.

    La sezione è quella che si ripete più spesso tagliando il solido in più
    punti: un foro o un intaglio cambia solo alcune di queste sezioni.
    """
    adj = Adjacency(solid)
    d = _direction(adj)
    helper = gp_Dir(1, 0, 0) if abs(d.X()) < 0.9 else gp_Dir(0, 1, 0)
    z = d.Crossed(helper)
    box = _box(BRepBuilderAPI_Transform(solid, _to_local(gp_Pnt(), d, z), True).Shape())
    lo, hi = box[0], box[3]
    back = _to_local(gp_Pnt(), d, z).Inverted()
    cuts = []
    for k in range(STATIONS):
        # Posizioni non simmetriche: evitano di cadere tutte su fori a passo costante.
        s = lo + (hi - lo) * (k + 0.5 + 0.13 * math.sin(7 * k)) / STATIONS
        o = gp_Pnt(s, (box[1] + box[4]) / 2, (box[2] + box[5]) / 2).Transformed(back)
        r = math.dist(box[1:3], box[4:6])
        op = BRepAlgoAPI_Common(BRepBuilderAPI_MakeFace(gp_Pln(o, d), -r, r, -r, r).Face(), solid)
        faces = _explore(op.Shape(), TopAbs_FACE, TopoDS.Face_s) if op.IsDone() else []
        if len(faces) == 1:
            g = _props(faces[0])
            c = g.CentreOfMass().Transformed(back.Inverted())
            cuts.append((g.Mass(), c.Y(), c.Z(), faces[0]))
    groups: list[list] = []
    for c in cuts:
        span = 1e-3 * math.sqrt(c[0]) + 1e-3
        for g in groups:
            if abs(g[0][0] - c[0]) < 2e-3 * c[0] and math.dist(g[0][1:3], c[1:3]) < span:
                g.append(c)
                break
        else:
            groups.append([c])
    best = max(groups, key=lambda g: (len(g), g[0][0]), default=[])
    if len(best) < STATIONS / 3:
        raise BeamError("la sezione non è costante")
    area, cy, cz, face = best[len(best) // 2]
    face = _explore(unify(face), TopAbs_FACE, TopoDS.Face_s)[0]

    # Estremità: la faccia di testa taglia l'asse, anche se è obliqua. Se non c'è
    # una testa piana abbastanza grande (intagli) vale l'ingombro del solido.
    ends, heads = [lo, hi], ([], [])
    axis = gp_Pnt(0, cy, cz).Transformed(back)
    for i in range(1, adj.face_index.Size() + 1):
        f = adj.face(i)
        if BRepAdaptor_Surface(f).GetType() != GeomAbs_Plane:
            continue
        q, n = face_normal(f, *face_center_uv(f)[:2])
        cos = n.Dot(d)
        if abs(cos) < 0.17 or _props(f).Mass() * abs(cos) < 0.6 * area:
            continue
        s = gp_Vec(axis, q).Dot(gp_Vec(n)) / cos
        if abs(s - ends[cos > 0]) < (hi - lo) / 2:
            heads[cos > 0].append(s)
    # Più facce parallele (irrigidimenti, piastre): la testa è la più esterna.
    ends = [min(heads[0], default=lo), max(heads[1], default=hi)]
    if ends[1] - ends[0] < 1e-6:
        raise BeamError("la sezione non è costante")
    p, q = (axis.Translated(gp_Vec(d).Multiplied(s)) for s in ends)
    c, up = _frame(face, d)
    b = Beam([(p, q)], _section(face, c, d, up), up)
    b.fill = abs(_props(solid, "volume").Mass()) / (b.section.area * b.length)
    return b


def _revolution_axis(faces) -> gp_Ax1 | None:
    """Asse comune di rotazione delle facce, None se non sono un tratto curvo."""
    axis, flat = None, []
    for f in faces:
        ad = BRepAdaptor_Surface(f)
        t = ad.GetType()
        if t == GeomAbs_Plane:
            flat.append(ad.Plane().Axis().Direction())
            continue
        a = ad.Cylinder().Axis() if t == GeomAbs_Cylinder else ad.Cone().Axis() if t == GeomAbs_Cone \
            else ad.Torus().Axis() if t == GeomAbs_Torus else ad.AxeOfRevolution() \
            if t == GeomAbs_SurfaceOfRevolution else None
        if a is None:
            return None
        if axis is None:
            axis = a
        elif not _parallel(axis.Direction(), a.Direction()) or gp_Lin(axis).Distance(a.Location()) > 1e-3:
            return None
    return axis if axis and all(_parallel(d, axis.Direction()) for d in flat) else None


def _walk(adj: Adjacency, start: int) -> list:
    """Percorre il solido dalla faccia di testa `start`, un tratto alla volta.

    A ogni passo le facce attorno alla sezione corrente sono tutte estrusioni
    (tratto dritto) o tutte di rotazione attorno allo stesso asse (arco). I loro
    spigoli non condivisi formano la sezione successiva.
    """
    def edges_of(i) -> set:
        """Indici degli spigoli di una faccia, senza quelli di cucitura."""
        ids = [adj.edge_faces.FindIndex(e) for e in _explore(adj.face(i), TopAbs_EDGE, TopoDS.Edge_s)]
        return {k for k in ids if ids.count(k) == 1}

    def points(ids) -> list:
        """Punti campione degli spigoli."""
        out = []
        for k in ids:
            c = BRepAdaptor_Curve(TopoDS.Edge_s(adj.edge_faces.FindKey(k)))
            a, b = c.FirstParameter(), c.LastParameter()
            out += [c.Value(a + (b - a) * t) for t in (0.0, 0.35, 0.7)]
        return out

    cap = adj.face(start)
    p, n = _props(cap).CentreOfMass(), face_normal(cap, *face_center_uv(cap)[:2])[1]
    d, loop, used, path = n.Reversed(), edges_of(start), {start}, []
    total = adj.face_index.Size()
    while True:
        ring = {i for k in loop for i in adj.faces_of_edge(k)} - used
        if len(ring) == 1:
            last = adj.face(next(iter(ring)))
            if BRepAdaptor_Surface(last).GetType() == GeomAbs_Plane and not _is_lateral(last, d):
                used |= ring
                break
        if not ring:
            raise BeamError("la sezione non è costante")
        used |= ring
        faces = [adj.face(i) for i in ring]
        count: dict[int, int] = {}
        for i in ring:
            for k in edges_of(i):
                count[k] = count.get(k, 0) + 1
        ahead = {k for k, c in count.items() if c == 1} - loop
        pts = points(ahead)
        if not pts:
            raise BeamError("la sezione non è costante")
        if all(_is_lateral(f, d) for f in faces):
            s = [gp_Vec(p, q).Dot(gp_Vec(d)) for q in pts]
            if max(s) - min(s) > 1e-3 or min(s) < 1e-6:
                raise BeamError("la sezione non è costante")
            q = p.Translated(gp_Vec(d).Multiplied(s[0]))
            path.append((p, q))
        else:
            axis = _revolution_axis(faces)
            if axis is None or abs(axis.Direction().Dot(d)) > ANG:
                raise BeamError("la sezione non è costante")
            a = gp_Vec(axis.Direction())
            radial = gp_Vec(axis.Location(), p)
            radial.Subtract(a.Multiplied(radial.Dot(a)))
            # Verso dell'asse tale che la rotazione positiva vada avanti.
            if a.Crossed(radial).Dot(gp_Vec(d)) < 0:
                axis, a = axis.Reversed(), a.Reversed()
            forward = a.Crossed(radial)
            if forward.Magnitude() < 1e-6 or abs(forward.Normalized().Dot(gp_Vec(d)) - 1) > 1e-6:
                raise BeamError("la sezione non è costante")
            angles = []
            for q in pts:
                v = gp_Vec(axis.Location(), q)
                angles.append(math.atan2(v.Dot(forward), v.Dot(radial)) % (2 * math.pi))
            if max(angles) - min(angles) > 1e-4 or min(angles) < 1e-6:
                raise BeamError("la sezione non è costante")
            q = p.Rotated(axis, angles[0])
            path.append((p, q, axis, angles[0]))
            d = d.Rotated(axis, angles[0])
        p, loop = q, ahead
    if len(used) != total:
        raise BeamError("la sezione non è costante")
    return path


def _bent(solid) -> Beam:
    """Trave piegata: tratti dritti e archi di cerchio, come un tubo curvato."""
    adj = Adjacency(solid)
    flat = [i for i in range(1, adj.face_index.Size() + 1)
            if BRepAdaptor_Surface(adj.face(i)).GetType() == GeomAbs_Plane]
    for i in flat:
        try:
            path = _walk(adj, i)
        except BeamError:
            continue
        x = gp_Dir(gp_Vec(path[0][0], path[0][1])) if len(path[0]) == 2 else \
            gp_Dir(gp_Vec(path[0][2].Direction()).Crossed(gp_Vec(path[0][2].Location(), path[0][0])))
        c, up = _frame(adj.face(i), x)
        b = Beam(path, _section(adj.face(i), c, x, up), up)
        b.fill = abs(_props(solid, "volume").Mass()) / (b.section.area * b.length)
        if abs(b.fill - 1) < 0.01:
            return b
    raise BeamError("la sezione non è costante")


def extract(shape: TopoDS_Shape, slenderness: float = 3.0, max_gap: float = 0.2) -> Beam:
    """Ricava la trave da un solido, o solleva BeamError con il motivo.

    `slenderness` è il rapporto minimo tra lunghezza e lato maggiore della
    sezione: sotto, il solido è tozzo e una trave lo descriverebbe male.
    `max_gap` è lo scarto ammesso tra il volume del solido e area per lunghezza:
    copre fori e intagli, ma scarta i pezzi che travi non sono.
    """
    found = solids(shape)
    if len(found) != 1:
        raise BeamError("non è un solido unico")
    solid = solids(unify(found[0]))[0]
    reason = None
    for method in (_straight, _bent):
        try:
            b = method(solid)
        except BeamError as e:
            reason = reason or e
            continue
        if abs(b.fill - 1) > max_gap:
            reason = reason or BeamError(
                f"la sezione non è costante (volume {100 * b.fill:.0f}% di area per lunghezza)")
        elif b.length < slenderness * max(b.section.size) * (1 - 1e-6):
            reason = reason or BeamError(
                f"è tozzo: lunghezza {b.length:.4g} mm, sezione {max(b.section.size):.4g} mm")
        else:
            return b
    raise reason


# ---------------------------------------------------------- collegamenti

def _closest(p: gp_Pnt, t: gp_Vec, a: gp_Pnt, u: gp_Vec) -> tuple | None:
    """Minima distanza tra due rette: (s, r, distanza), None se sono parallele."""
    w, b = gp_Vec(a, p), t.Dot(u)
    det = 1 - b * b
    if det < 1e-4:
        return None
    s, r = (b * w.Dot(u) - w.Dot(t)) / det, (w.Dot(u) - b * w.Dot(t)) / det
    return s, r, p.Translated(t.Multiplied(s)).Distance(a.Translated(u.Multiplied(r)))


def connect(items: list[Beam], shapes: list, gap: float = 1.0) -> tuple[int, int]:
    """Allunga o accorcia le estremità fino ai nodi.

    Restituisce quante ne ha spostate e in quanti insiemi di solidi a contatto
    si dividono le travi: con assi tutti collegati, `groups` dà lo stesso numero.

    Gli assi di due travi a contatto di solito non si toccano: quello di una
    traversa finisce sulla faccia del montante, non sul suo asse. Ogni estremità
    dritta scorre lungo il proprio asse fino a quello della trave toccata, al
    massimo di quanto è grande la sezione dell'altra. Gli assi che si evitano di
    più di `gap` restano come sono: spostarli cambierebbe la struttura.
    """
    moves = {}
    near: dict[int, set] = {}
    holder, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(holder)
    for s in shapes:
        builder.Add(holder, solids(s)[0])
    for i, j in touching_pairs(holder, gap):
        near.setdefault(i, set()).add(j)
        near.setdefault(j, set()).add(i)
    left, clusters = set(range(len(items))), 0
    while left:
        clusters += 1
        front = [left.pop()]
        while front:
            more = near.get(front.pop(), set()) & left
            left -= more
            front += more
    for i, b in enumerate(items):
        for end in (0, 1):
            seg = b.path[-end]
            if len(seg) != 2:
                continue
            p, t = seg[end], b.tangent(end)
            options = []
            for j in near.get(i, ()):
                other = items[j]
                half = math.hypot(*other.section.size) / 2
                for k, o in enumerate(other.path):
                    if len(o) != 2:
                        continue
                    u, size = gp_Vec(o[0], o[1]).Normalized(), o[0].Distance(o[1])
                    hit = _closest(p, t, o[0], u)
                    if hit is None:
                        # Stessa retta, testa contro testa: il nodo sta a metà del gioco.
                        w = gp_Vec(p, o[0])
                        if w.Crossed(t).Magnitude() < gap:
                            s = min((gp_Vec(p, q).Dot(t) for q in o), key=abs) / 2
                            if abs(s) <= gap:
                                options.append((abs(s), s))
                        continue
                    s, r, dist = hit
                    limit = half / math.sqrt(1 - t.Dot(u) ** 2) + gap
                    own = math.hypot(*b.section.size) / 2 / math.sqrt(1 - t.Dot(u) ** 2) + gap
                    # L'altra trave può a sua volta allungarsi, ma solo ai suoi capi.
                    before = own if k == 0 else 0
                    after = own if k == len(other.path) - 1 else 0
                    if dist <= gap and abs(s) <= limit and -before <= r <= size + after:
                        options.append((abs(s), s))
            if options:
                s = min(options)[1]
                if abs(s) > 1e-6 and s > -0.5 * seg[0].Distance(seg[1]):
                    moves[i, end] = p.Translated(t.Multiplied(s))
    # Si sposta alla fine: ogni calcolo usa le posizioni di partenza.
    for (i, end), q in moves.items():
        path = items[i].path
        seg = path[-end]
        path[-end] = (seg[0], q) if end else (q, seg[1])
    return len(moves), clusters


def wires(items: list[Beam], tol: float = 1e-3) -> list[TopoDS_Shape]:
    """Linee d'asse, una shape per trave, con i vertici in comune nei nodi.

    Dove una trave ne incontra un'altra a metà, la linea si divide in due
    spigoli: così la mesh ha un nodo proprio lì.
    """
    parts = [b.edges() for b in items]
    flat = [e for p in parts for e in p]
    images = {}
    if len(flat) > 1:
        args, op = TopTools_ListOfShape(), BRepAlgoAPI_BuilderAlgo()
        for e in flat:
            args.Append(e)
        op.SetArguments(args)
        op.SetFuzzyValue(tol)
        op.Build()
        if op.IsDone():
            images = {k: [TopoDS.Edge_s(s) for s in op.Modified(e)] for k, e in enumerate(flat)}
    out, k = [], 0
    for p in parts:
        mine = []
        for e in p:
            mine += images.get(k) or [e]
            k += 1
        holder, builder = TopoDS_Compound(), BRep_Builder()
        builder.MakeCompound(holder)
        for e in mine:
            builder.Add(holder, e)
        out.append(mine[0] if len(mine) == 1 else holder)
    return out


def groups(shapes: list) -> int:
    """Numero di insiemi di linee che non si toccano (1 = struttura tutta collegata)."""
    root: dict[int, int] = {}

    def find(i: int) -> int:
        """Capogruppo di un vertice."""
        while root.setdefault(i, i) != i:
            i = root[i]
        return i

    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    index = TopTools_IndexedMapOfShape()
    for s in shapes:
        for e in _explore(s, TopAbs_EDGE, TopoDS.Edge_s):
            a, b = (index.Add(v) for v in (TopExp.FirstVertex_s(e), TopExp.LastVertex_s(e)))
            root[find(a)] = find(b)
    return len({find(i) for i in list(root)})


def to_solid(b: Beam) -> TopoDS_Shape:
    """Solido della trave, ricostruito dal profilo lungo l'asse: un pezzo per tratto."""
    holder, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(holder)
    up, x = b.up, gp_Dir(b.tangent(0).Reversed())
    for s in b.path:
        face = BRepBuilderAPI_Transform(b.section.face, _to_local(s[0], x, up).Inverted(), True).Shape()
        if len(s) == 2:
            builder.Add(holder, BRepPrimAPI_MakePrism(face, gp_Vec(s[0], s[1])).Shape())
        else:
            builder.Add(holder, BRepPrimAPI_MakeRevol(face, s[2], s[3]).Shape())
        up, x = _carry(s, up), _carry(s, x)
    return holder


def moved(b: Beam, t: gp_Trsf) -> Beam:
    """Trave trasformata insieme al suo corpo: spostata, ruotata o specchiata."""
    flip = t.IsNegative()

    def segment(s):
        """Tratto trasformato; in uno specchio il verso di rotazione si inverte."""
        out = (s[0].Transformed(t), s[1].Transformed(t))
        if len(s) == 2:
            return out
        axis = s[2].Transformed(t)
        return (*out, axis.Reversed() if flip else axis, s[3])

    new = replace(b, path=[segment(s) for s in b.path], up=gp_Dir(gp_Vec(b.up).Transformed(t)))
    if flip:
        m = gp_Trsf()
        m.SetMirror(gp_Ax2(gp_Pnt(), gp_Dir(0, 1, 0)))
        face = _explore(BRepBuilderAPI_Transform(b.section.face, m, True).Shape(), TopAbs_FACE, TopoDS.Face_s)[0]
        new.section = make_section(face, b.section.name)
        new.section._torsion = b.section._torsion
        # Se il profilo è simmetrico, o basta girarlo, resta quello condiviso.
        share([replace(b), new])
    return new


def copy(b: Beam) -> Beam:
    """Copia indipendente: connect e share cambiano la trave, il profilo resta in comune."""
    return replace(b, path=list(b.path))
