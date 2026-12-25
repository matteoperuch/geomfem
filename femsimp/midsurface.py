"""Superfici medie: dai solidi sottili alle superfici per elementi shell.

Il procedimento ricalca il comando Midsurface di SpaceClaim:

    1. find_pairs    trova le coppie di facce opposte a distanza costante
    2. thin_pairs    tiene quelle che formano una parete sottile e decide per
                     ognuna qual è il lato superiore (orient)
    3. extract       crea le superfici nello spessore, le estende e le taglia

Lato superiore e inferiore: ogni coppia ha una faccia "top" e una "bottom".
La superficie può stare sulla prima, sulla seconda o a metà (vedi POSITIONS).

Termini usati nel modulo:
    coppia   due facce del solido, una l'offset dell'altra
    parete   coppie dello stesso spessore che condividono una faccia: per esempio
             una piastra la cui faccia superiore è divisa in due da una nervatura

Limite: serve uno spessore costante. Le pareti rastremate non danno coppie.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import (BRepAlgoAPI_BuilderAlgo, BRepAlgoAPI_Common, BRepAlgoAPI_Cut,
                             BRepAlgoAPI_Fuse)
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFill import BRepFill
from OCP.BRepGProp import BRepGProp
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_OBB
from OCP.GProp import GProp_GProps
from OCP.GeomAPI import GeomAPI_IntCS
from OCP.Geom import Geom_Line
from OCP.GeomAbs import (GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus)
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell
from OCP.gp import gp_Ax2, gp_Dir, gp_Lin, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec

from .recognize import face_center_uv, face_normal, normal_at_point
from .topo import Adjacency, faces

# Posizione della superficie nello spessore, come frazione dal lato superiore.
POSITIONS = {"top": 0.0, "middle": 0.5, "bottom": 1.0}

# Superfici con un offset esatto dello stesso tipo: le due facce della coppia,
# portate alla stessa quota, coincidono e si possono unire con le booleane.
ANALYTIC = (GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus)

EPS = 1e-4      # tolleranza geometrica, in unità del modello


class MidsurfaceError(RuntimeError):
    """Estrazione non riuscita, con un messaggio per l'utente."""


@dataclass
class Pair:
    """Coppia di facce opposte. Gli indici sono 1-based, come in femsimp.topo."""
    top: int
    bottom: int
    thickness: float
    ratio: float        # larghezza della faccia più stretta divisa per lo spessore

    @property
    def key(self) -> frozenset:
        """Identità della coppia, che non dipende da quale lato è sopra."""
        return frozenset((self.top, self.bottom))

    def swapped(self) -> "Pair":
        """La stessa coppia con i lati scambiati."""
        return Pair(self.bottom, self.top, self.thickness, self.ratio)


@dataclass
class Sheet:
    """Superficie estratta: una o più facce collegate, tutte dello stesso spessore."""
    shape: TopoDS_Shape
    thickness: float
    area: float
    source: int = 0     # posizione del solido di partenza nell'elenco passato a extract_many


# ======================================================================
# Utilità
# ======================================================================

def _area(shape) -> float:
    """Area totale delle facce."""
    p = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, p)
    return abs(p.Mass())


def _width(face) -> float:
    """Larghezza della faccia: lato corto del rettangolo con stessa area e perimetro.

    Conta solo il contorno esterno: una piastra forata resta larga anche se i
    fori ne allungano molto il perimetro totale.
    """
    p = GProp_GProps()
    BRepGProp.LinearProperties_s(BRepTools.OuterWire_s(face), p)
    a, half = _area(face), p.Mass() / 2
    delta = half * half - 4 * a
    return 2 * a / (half + math.sqrt(delta)) if delta > 0 else math.sqrt(a)


def _compound(shapes) -> TopoDS_Compound:
    """Compound con le shape date."""
    b, c = BRep_Builder(), TopoDS_Compound()
    b.MakeCompound(c)
    for s in shapes:
        b.Add(c, s)
    return c


def _list(shapes) -> TopTools_ListOfShape:
    """Lista OCCT delle shape date."""
    out = TopTools_ListOfShape()
    for s in shapes:
        out.Append(s)
    return out


def _boolean(algo, a: list, b: list) -> list:
    """Booleana tra due gruppi di facce sulla stessa superficie; restituisce le facce."""
    if not a or not b:
        return [] if algo is BRepAlgoAPI_Common else (a or b if algo is BRepAlgoAPI_Fuse else a)
    op = algo()
    op.SetArguments(_list(a))
    op.SetTools(_list(b))
    op.SetFuzzyValue(EPS / 10)
    op.Build()
    if not op.IsDone():
        raise MidsurfaceError("Superficie media: operazione tra facce non riuscita.")
    return faces(op.Shape())


def _merge(items: list) -> list:
    """Unisce facce contigue sulla stessa superficie.

    Gli spigoli allineati restano separati: ognuno viene poi esaminato da solo
    per capire se in quel tratto la parete va estesa.
    """
    if len(items) < 2:
        return items
    out = _boolean(BRepAlgoAPI_Fuse, items[:1], items[1:])
    up = ShapeUpgrade_UnifySameDomain(_compound(out), False, True, False)
    up.Build()
    return faces(up.Shape()) if BRepCheck_Analyzer(up.Shape()).IsValid() else out


def _samples(face, n: int = 7) -> list[tuple[float, float]]:
    """Punti parametrici interni alla faccia, presi da una griglia n x n.

    Se la griglia li manca tutti (faccia sottile o molto incavata) si infittisce.
    """
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    for k in (n, 4 * n):
        pts = []
        for i in range(k):
            for j in range(k):
                u, v = u0 + (u1 - u0) * (i + 0.5) / k, v0 + (v1 - v0) * (j + 0.5) / k
                if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
                    pts.append((u, v))
        if pts:
            return pts
    return []


# ======================================================================
# Riconoscimento delle coppie
# ======================================================================

def _is_offset(a, b, t: float, tol: float) -> bool:
    """True se le superfici di `a` e `b` possono essere una l'offset dell'altra.

    La sola distanza costante non basta: due mezzi cilindri dello stesso albero
    distano ovunque un diametro, e tra due fori vicini un solo raggio può
    trovare per caso normali opposte. Le superfici curve devono quindi avere lo
    stesso asse o centro, e raggi che differiscono dello spessore.
    """
    sa, sb = BRepAdaptor_Surface(a), BRepAdaptor_Surface(b)
    kind = sa.GetType()
    if kind != sb.GetType():
        # Tra una superficie analitica e una approssimata decide la distanza.
        return kind not in ANALYTIC or sb.GetType() not in ANALYTIC
    if kind == GeomAbs_Sphere:
        x, y = sa.Sphere(), sb.Sphere()
        return x.Location().Distance(y.Location()) <= tol and abs(abs(x.Radius() - y.Radius()) - t) <= tol
    get = {GeomAbs_Cylinder: "Cylinder", GeomAbs_Cone: "Cone", GeomAbs_Torus: "Torus"}.get(kind)
    if get is None:
        return True
    x, y = getattr(sa, get)(), getattr(sb, get)()
    if not x.Axis().Direction().IsParallel(y.Axis().Direction(), 1e-3) \
            or gp_Lin(x.Axis()).Distance(y.Axis().Location()) > tol:
        return False
    if kind == GeomAbs_Cylinder:
        return abs(abs(x.Radius() - y.Radius()) - t) <= tol
    if kind == GeomAbs_Torus:
        return x.Location().Distance(y.Location()) <= tol and abs(abs(x.MinorRadius() - y.MinorRadius()) - t) <= tol
    return True         # coni: stesso asse e distanza costante implicano la stessa apertura


def find_pairs(shape: TopoDS_Shape, tol: float = 0.01) -> list[Pair]:
    """Coppie di facce opposte a distanza costante, con il materiale in mezzo.

    Da alcuni punti di ogni faccia si lancia un raggio dentro il materiale: la
    prima faccia incontrata è la candidata. Le due normali devono essere opposte
    e la distanza uguale in tutti i punti entro `tol`. Vale per ogni tipo di
    superficie. Restituisce anche le coppie "tozze", per esempio i due fianchi
    opposti di una piastra: le scarta thin_pairs.
    """
    adj, hits = Adjacency(shape), {}
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(shape, 1e-6)
    count = adj.face_index.Size()
    for i in range(1, count + 1):
        f = adj.face(i)
        for u, v in _samples(f):
            p, n = face_normal(f, u, v)
            if n is None:
                continue
            ray.Perform(gp_Lin(p, n.Reversed()), EPS, 1e9)
            found = [(ray.WParameter(k), k) for k in range(1, ray.NbPnt() + 1)]
            if not found:
                continue
            t, k = min(found)
            j = adj.index(ray.Face(k))
            if j in (0, i):
                continue
            m = normal_at_point(adj.face(j), ray.Pnt(k))
            # 0,5 gradi: ammette le superfici approssimate, non le pareti rastremate.
            if m is not None and m.Angle(n) > math.radians(179.5):
                hits.setdefault((min(i, j), max(i, j)), []).append(t)
    out, width = [], {}
    for (i, j), ts in sorted(hits.items()):
        t = sum(ts) / len(ts)
        if max(ts) - min(ts) > tol or not _is_offset(adj.face(i), adj.face(j), t, tol):
            continue
        for k in (i, j):
            width.setdefault(k, _width(adj.face(k)))
        # Arrotondato: 4,999999999 e 5 devono risultare lo stesso spessore.
        t = round(t, 6)
        out.append(Pair(i, j, t, min(width[i], width[j]) / t))
    return out


def thin_pairs(shape: TopoDS_Shape, pairs: list[Pair], lo: float = 0.0, hi: float = math.inf,
               min_ratio: float = 1.0) -> list[Pair]:
    """Coppie che formano una parete, con spessore tra `lo` e `hi`.

    Una parete è più larga che spessa: `ratio` deve arrivare a `min_ratio`. Fa
    eccezione la piega stretta di una lamiera, che si accetta se collega facce
    di pareti già accettate, sui due lati e con lo stesso spessore.
    """
    adj = Adjacency(shape)
    inside = [p for p in pairs if lo - EPS <= p.thickness <= hi + EPS]
    good = [p for p in inside if p.ratio >= min_ratio]
    rest = [p for p in inside if p.ratio < min_ratio]
    changed = True
    while changed:
        changed = False
        for q in rest:
            a, b = adj.neighbours(q.top), adj.neighbours(q.bottom)
            if any(abs(p.thickness - q.thickness) < EPS and
                   (p.top in a and p.bottom in b or p.bottom in a and p.top in b) for p in good):
                good.append(q)
                rest.remove(q)
                changed = True
                break
    keep = {p.key for p in good}
    return orient(shape, [p for p in pairs if p.key in keep])


def _plane_key(face) -> tuple | None:
    """Identità del piano di una faccia, con il verso uscente; None se non è piana."""
    ad = BRepAdaptor_Surface(face)
    if ad.GetType() != GeomAbs_Plane:
        return None
    u, v, _ = face_center_uv(face)
    p, n = face_normal(face, u, v)
    return tuple(round(x, 3) + 0.0 for x in (n.X(), n.Y(), n.Z(), gp_Vec(gp_Pnt(), p).Dot(gp_Vec(n))))


def orient(shape: TopoDS_Shape, pairs: list[Pair]) -> list[Pair]:
    """Rende coerenti i lati: facce "top" vicine restano dalla stessa parte.

    Si parte dalla coppia con la faccia più grande e ci si propaga. Hanno la
    precedenza i legami certi (stessa faccia o stesso piano), poi quelli
    attraverso uno spigolo, come nella piega di una lamiera. L'ordine conta:
    una nervatura tocca i due lati di sé stessa con due metà della stessa
    piastra, e seguendo solo gli spigoli le metà avrebbero lati opposti.

    `pairs` deve contenere solo le pareti che interessano: una coppia tozza,
    come due fianchi opposti, collegherebbe lati che non c'entrano tra loro.
    """
    adj = Adjacency(shape)
    size = {k: _area(adj.face(k)) for p in pairs for k in p.key}
    plane = {k: _plane_key(adj.face(k)) or k for k in size}
    near = {k: adj.neighbours(k) for k in size}
    todo = {p.key: p if size[p.top] >= size[p.bottom] else p.swapped()
            for p in sorted(pairs, key=lambda p: -max(size[p.top], size[p.bottom]))}
    done: dict[frozenset, Pair] = {}
    while todo:
        front, weak = [todo.pop(next(iter(todo)))], []
        while front or weak:
            if not front:
                q = weak.pop(0)
                if q.key not in todo:
                    continue
                del todo[q.key]
                front.append(q)
            p = front.pop()
            done[p.key] = p
            for q in list(todo.values()):
                for r in (q, q.swapped()):
                    if plane[r.top] == plane[p.top] or plane[r.bottom] == plane[p.bottom]:
                        front.append(r)
                        del todo[q.key]
                        break
                    if r.top in near[p.top] or r.bottom in near[p.bottom]:
                        weak.append(r)
                        break
    return [done[p.key] for p in pairs]


# ======================================================================
# Costruzione delle superfici
# ======================================================================

def _offset(face, depth: float) -> list:
    """Copia della faccia spostata di `depth` dentro il materiale, stesso contorno."""
    if abs(depth) < 1e-9:
        return [face]
    u, v, _ = face_center_uv(face)
    p, n = face_normal(face, u, v)
    if BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane:
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(n).Multiplied(-depth))
        return faces(BRepBuilderAPI_Transform(face, t, True).Shape())
    # Il segno dell'offset dipende dall'orientamento della faccia: si controlla
    # il risultato invece di fidarsi della convenzione.
    target = p.Translated(gp_Vec(n).Multiplied(-depth)) if n is not None else None
    for d in (-depth, depth):
        mk = BRepOffsetAPI_MakeOffsetShape()
        mk.PerformBySimple(face, d)
        if not mk.IsDone():
            continue
        out = faces(mk.Shape())
        q = BRepAdaptor_Surface(out[0]).Value(u, v) if out else None
        if out and (target is None or q.Distance(target) < 10 * EPS):
            return out
    raise MidsurfaceError("Superficie media: offset di una faccia non riuscito.")


class _Wall:
    """Parete: coppie dello stesso spessore collegate da una faccia comune."""

    def __init__(self, adj: Adjacency, pairs: list[Pair], position: float, source: int = 0):
        self.source = source
        self.t = pairs[0].thickness
        self.tops = sorted({p.top for p in pairs})
        self.bottoms = sorted({p.bottom for p in pairs})
        self.depth = self.t * position           # distanza dal lato superiore
        self.adj = adj
        first = adj.face(self.tops[0])
        self.kind = BRepAdaptor_Surface(first).GetType()
        upper = [f for i in self.tops for f in _offset(first if i == self.tops[0] else adj.face(i), self.depth)]
        if self.analytic:
            # Rovesciate: le normali devono coincidere con quelle del lato superiore.
            lower = [TopoDS.Face_s(f.Reversed()) for i in self.bottoms
                     for f in _offset(adj.face(i), self.t - self.depth)]
            self.core = _boolean(BRepAlgoAPI_Common, upper, lower)
        else:
            lower, self.core = [], upper
        if not self.core:
            raise MidsurfaceError("Superficie media: le due facce della coppia non si sovrappongono.")
        self.upper, self.lower = upper, lower
        self.region = self.core

    @property
    def analytic(self) -> bool:
        """True se i due lati si possono sovrapporre esattamente."""
        both = [BRepAdaptor_Surface(self.adj.face(i)).GetType() for i in self.tops + self.bottoms]
        return self.kind in ANALYTIC and len(set(both)) == 1

    def cover(self, walls) -> None:
        """Calcola la regione coperta dalla parete.

        Oltre alla zona in cui le due facce si fronteggiano, comprende le parti
        in cui una sola è presente: l'altra è interrotta da una nervatura o da
        uno spigolo. Fanno eccezione le parti che appartengono a un'altra
        parete, come nelle piastre con un gradino di spessore.
        """
        parts = []
        for mine, layer, side, inward in ((self.tops, self.upper, "bottoms", self.depth),
                                          (self.bottoms, self.lower, "tops", self.t - self.depth)):
            taken = []
            for w in walls:
                if w is self or w.source != self.source:
                    continue
                # Un'altra parete sulla stessa faccia: si porta la sua faccia opposta a questa quota.
                for own, other in ((w.tops, w.bottoms), (w.bottoms, w.tops)):
                    if set(own) & set(mine) and w.analytic and self.analytic:
                        taken += [f for i in other for f in _offset(self.adj.face(i), w.t - inward)]
            parts += self._within(_boolean(BRepAlgoAPI_Cut, layer, taken), max(w.t for w in walls)) if layer else []
        self.region = _merge(parts)

    def _within(self, items: list, max_t: float) -> list:
        """Limita le parti con una faccia sola all'ingombro della parete.

        Se il bordo di una piastra che attraversa l'ala è a filo con l'ala, le
        due facce sono una sola a forma di croce: i bracci appartengono alla
        piastra e non vanno presi. Una sporgenza breve invece è l'angolo tra due
        pareti, e resta.
        """
        if self.kind != GeomAbs_Plane or sum(map(_area, items)) - sum(map(_area, self.core)) < EPS:
            return items
        out = list(self.core)
        for f in _boolean(BRepAlgoAPI_Cut, items, self.core):
            if _area(f) < EPS:
                continue
            if sum(map(_area, _boolean(BRepAlgoAPI_Cut, [f], [self._box(1.5 * max_t)]))) > EPS:
                out += _boolean(BRepAlgoAPI_Common, [f], [self._box(0.0)])
            else:
                out.append(f)
        return out

    def _box(self, margin: float):
        """Ingombro orientato della zona a due facce, allargato di `margin`."""
        b = Bnd_OBB()
        BRepBndLib.AddOBB_s(_compound(self.core), b, False, True, False)
        size = [b.XHSize() + margin, b.YHSize() + margin, b.ZHSize() + margin]
        thin = size.index(min(size))
        size[thin] += self.t        # la zona è piatta: serve un volume
        x, y, z = (gp_Vec(d) for d in (b.XDirection(), b.YDirection(), b.ZDirection()))
        o = gp_Pnt(b.Center())
        for d, h in zip((x, y, z), size):
            o.Translate(d.Multiplied(-h))
        ax = gp_Ax2(o, gp_Dir(z), gp_Dir(x))
        return BRepPrimAPI_MakeBox(ax, *(2 * h for h in size)).Solid()

    def surface(self):
        """Superficie geometrica, senza bordi."""
        return BRep_Tool.Surface_s(self.region[0])


def _walls(adj: Adjacency, pairs: list[Pair], position: float, source: int = 0) -> list[_Wall]:
    """Raggruppa in pareti le coppie che hanno una faccia in comune e lo stesso spessore."""
    groups: list[list[Pair]] = []
    for p in pairs:
        same = [g for g in groups if any(abs(q.thickness - p.thickness) < EPS and
                                         (q.top == p.top or q.bottom == p.bottom) for q in g)]
        groups = [g for g in groups if g not in same] + [[q for g in same for q in g] + [p]]
    return [_Wall(adj, g, position, source) for g in groups]


def _distance(p: gp_Pnt, items: list) -> float:
    """Distanza di un punto da un gruppo di facce."""
    d = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(p).Vertex(), _compound(items))
    return d.Value() if d.IsDone() else math.inf


def _outward(face, p: gp_Pnt, tangent: gp_Vec, step: float) -> gp_Vec | None:
    """Direzione che in `p`, sul bordo, esce dalla faccia restando tangente alla superficie."""
    n = normal_at_point(face, p)
    if n is None or tangent.Magnitude() < 1e-9:
        return None
    c = gp_Vec(n).Crossed(tangent).Normalized()
    # Tolleranza larga: su una superficie curva il punto spostato lungo la
    # tangente non sta esattamente sulla faccia.
    inside = [BRepClass_FaceClassifier(face, p.Translated(c.Multiplied(s * step)), step / 4).State()
              in (TopAbs_IN, TopAbs_ON) for s in (1, -1)]
    if inside[0] == inside[1]:
        return None
    return c.Reversed() if inside[0] else c


class Material:
    """Materiale di uno o più solidi: dice dove c'è e dove finisce.

    Con più solidi l'interfaccia tra due corpi a contatto non conta come fine:
    una nervatura saldata su una piastra prosegue dentro la piastra.
    """

    def __init__(self, shapes):
        self._solids = [BRepClass3d_SolidClassifier(s) for s in shapes]
        self._ray = IntCurvesFace_ShapeIntersector()
        self._ray.Load(_compound(shapes), 1e-7)

    def inside(self, p: gp_Pnt) -> bool:
        """True se il punto è strettamente dentro uno dei solidi."""
        for c in self._solids:
            c.Perform(p, 1e-7)
            if c.State() == TopAbs_IN:
                return True
        return False

    def leave(self, p: gp_Pnt, d: gp_Vec, start: float) -> float:
        """Distanza a cui la semiretta da `p` esce dal materiale, 0 se non esce."""
        self._ray.Perform(gp_Lin(p, gp_Dir(d)), start, 1e9)
        for t in sorted(self._ray.WParameter(i) for i in range(1, self._ray.NbPnt() + 1)):
            if not self.inside(p.Translated(d.Multiplied(t + 10 * EPS))):
                return t
        return 0.0


def _reaches(wall: _Wall, walls, material: Material, max_t: float) -> list[tuple]:
    """Bordi della parete da estendere: [(spigolo, direzione, lunghezza)].

    Un bordo va esteso se subito oltre c'è ancora materiale e se, proseguendo
    dentro il solido, si incontra la superficie di un'altra parete.
    """
    out, step = [], 0.02 * wall.t
    others = [w for w in walls if w is not wall]
    adj = Adjacency(_compound(wall.region))
    for f in wall.region:
        for k, e in adj.edges_of(f):
            if BRep_Tool.Degenerated_s(e) or BRep_Tool.IsClosed_s(e, f) or len(adj.faces_of_edge(k)) > 1:
                continue
            c = BRepAdaptor_Curve(e)
            a, b = c.FirstParameter(), c.LastParameter()
            hits, direction = [], None
            for s in (0.5, 0.1, 0.9):
                p, tan = gp_Pnt(), gp_Vec()
                c.D1(a + (b - a) * s, p, tan)
                d = _outward(f, p, tan, step)
                if d is None:
                    continue
                if not material.inside(p.Translated(d.Multiplied(step))):
                    continue
                # Già a contatto con un'altra parete, per esempio la piega di una lamiera.
                if any(_distance(p, w.region) < 10 * EPS for w in others):
                    continue
                leave, best = material.leave(p, d, step), None
                for w in others:
                    x = GeomAPI_IntCS(Geom_Line(p, gp_Dir(d)), w.surface())
                    for i in range(1, (x.NbPoints() if x.IsDone() else 0) + 1):
                        # La superficie è illimitata: conta solo vicino alla parete.
                        q = x.Point(i)
                        dist = gp_Vec(p, q).Dot(d)
                        if step < dist <= leave + EPS and (best is None or dist < best) \
                                and _distance(q, w.region) <= max_t:
                            best = dist
                if best is not None:
                    hits.append(best)
                    direction = direction or d
            if hits:
                # Con un incontro obliquo la lunghezza varia: si abbonda, poi si taglia.
                reach = max(hits) if max(hits) - min(hits) < EPS else 1.2 * max(hits)
                out.append((f, e, direction, reach))
    return out


def _straight(c: BRepAdaptor_Curve) -> bool:
    """True se la curva è un segmento, anche quando l'offset la descrive come BSpline."""
    a, b = c.FirstParameter(), c.LastParameter()
    p, q = c.Value(a), c.Value(b)
    if p.Distance(q) < EPS:
        return False
    line = gp_Lin(p, gp_Dir(gp_Vec(p, q)))
    return all(line.Distance(c.Value(a + (b - a) * k)) < EPS for k in (0.25, 0.5, 0.75))


def _strip(kind, f, e, d: gp_Vec, reach: float, corners: dict) -> list:
    """Striscia che prolunga la faccia `f`, di tipo `kind`, oltre lo spigolo `e`, sulla stessa superficie.

    `corners` elenca, per ogni vertice, le lunghezze degli spigoli estesi che lo toccano. Dove sono due la
    striscia si allunga anche di lato, altrimenti nell'angolo resterebbe un vuoto.
    Non serve negli angoli rientranti: lì le due strisce si incontrano da sole.
    """
    c = BRepAdaptor_Curve(e)
    if kind == GeomAbs_Plane:
        if _straight(c):
            ends = [c.Value(c.FirstParameter()), c.Value(c.LastParameter())]
            along = gp_Vec(*ends).Normalized()
            for i, sign in ((0, -1), (1, 1)):
                extra = [r for k, to, r in corners.get(_spot(c.Value(c.LastParameter() if i else c.FirstParameter())), [])
                         if not k.IsSame(e) and to.Dot(along) * sign > 0.1]
                if extra:
                    ends[i] = ends[i].Translated(along.Multiplied(sign * max(extra)))
            e = BRepBuilderAPI_MakeEdge(*ends).Edge()
        elif c.GetType() == GeomAbs_Circle:
            # Corona circolare: l'arco viene riscalato attorno al suo centro.
            o, r = c.Circle().Location(), c.Circle().Radius()
            grow = gp_Vec(o, c.Value((c.FirstParameter() + c.LastParameter()) / 2)).Dot(d) > 0
            if not grow and reach >= r:
                return []
            t = gp_Trsf()
            t.SetScale(o, (r + reach if grow else r - reach) / r)
            far = TopoDS.Edge_s(BRepBuilderAPI_Transform(e, t, True).Shape())
            return [BRepFill.Face_s(e, far)]
        return faces(BRepPrimAPI_MakePrism(e, d.Multiplied(reach)).Shape())
    if kind == GeomAbs_Cylinder:
        # Rettangolo nel piano dei parametri (u angolo, v quota): resta un vero
        # cilindro, che poi si unisce alla parete.
        cyl, flat = BRepAdaptor_Surface(f).Cylinder(), BRepAdaptor_Curve2d(e, f)
        a, b = flat.FirstParameter(), flat.LastParameter()
        uv = [flat.Value(a + (b - a) * k / 8) for k in range(9)]
        box = [min(q.X() for q in uv), max(q.X() for q in uv), min(q.Y() for q in uv), max(q.Y() for q in uv)]
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        BRepAdaptor_Surface(f).D1(uv[4].X(), uv[4].Y(), p, du, dv)
        axial = abs(dv.Dot(d)) > 0.999
        if axial:
            box[3 if dv.Dot(d) > 0 else 2] += reach * dv.Dot(d)
        else:
            # Il raggio ha seguito la tangente, la superficie curva: serve un margine.
            box[1 if du.Dot(d) > 0 else 0] += math.copysign(min(1.2 * reach / cyl.Radius(), math.pi / 2), du.Dot(d))
        return [BRepBuilderAPI_MakeFace(cyl, *box).Face()]
    return []       # altre superfici: la parete resta com'è


def _spot(p: gp_Pnt) -> tuple:
    """Punto arrotondato, da usare come chiave."""
    return tuple(round(x, 3) + 0.0 for x in (p.X(), p.Y(), p.Z()))


def _extend(walls: list[_Wall], material: Material) -> None:
    """Prolunga ogni parete fino a quelle vicine."""
    max_t = max(w.t for w in walls)
    # Prima si misura tutto, poi si modifica: l'ordine delle pareti non deve contare.
    plans = [_reaches(w, walls, material, max_t) for w in walls]
    for w, plan in zip(walls, plans):
        corners: dict[tuple, list] = {}
        for _, e, d, reach in plan:
            c = BRepAdaptor_Curve(e)
            for u in (c.FirstParameter(), c.LastParameter()):
                corners.setdefault(_spot(c.Value(u)), []).append((e, d, reach))
        strips = []
        for f, e, d, reach in plan:
            for s in _strip(w.kind, f, e, d, reach, corners):
                # Stesso verso della parete, altrimenti le facce non si uniscono.
                u, v, _ = face_center_uv(s)
                p, n = face_normal(s, u, v)
                strips.append(s if n.Dot(normal_at_point(f, p)) > 0 else TopoDS.Face_s(s.Reversed()))
        if strips:
            w.region = _merge(w.region + strips)


def _trim(walls: list[_Wall], stub: float = 0.0) -> list[tuple]:
    """Taglia le pareti dove si incrociano: [(faccia, parete)].

    Tutte le facce vengono divise insieme, così quelle vicine condividono gli
    spigoli e la mesh risulta collegata. Poi si tolgono i monconi, cioè i pezzi
    che sporgono oltre l'incrocio: hanno un bordo libero e stanno dove le due
    facce del solido non si fronteggiano.

    `stub` serve quando le pareti sono corpi separati. Nell'angolo tra due
    piastre una delle due è completa fino in fondo, quindi il suo moncone ha
    entrambe le facce: si riconosce perché è largo al massimo `stub`.
    """
    args = [(w, f) for w in walls for f in w.region]
    if len(args) < 2:
        return [(f, w) for w, f in args]
    op = BRepAlgoAPI_BuilderAlgo()
    op.SetArguments(_list(f for _, f in args))
    op.SetFuzzyValue(EPS / 10)
    op.Build()
    if not op.IsDone():
        raise MidsurfaceError("Superficie media: taglio delle superfici non riuscito.")
    adj = Adjacency(op.Shape())
    cells: dict[int, list] = {}         # indice -> [faccia, parete, da tenere]
    for w, f in args:
        pieces = [TopoDS.Face_s(c) for c in op.Modified(f)] or [f]
        for c in pieces:
            k = adj.index(c)
            solid = sum(map(_area, _boolean(BRepAlgoAPI_Common, [c], w.core))) > 1e-4 * _area(c)
            if len(pieces) > 1 and stub and _width(c) <= stub:
                solid = False
            # Due pareti complanari possono avere un pezzo in comune: vale una volta sola.
            if k and (k not in cells or solid and not cells[k][2]):
                # Il taglio può restituire la faccia rovesciata: si ripristina il verso.
                p, n = face_normal(c, *_samples(c, 3)[0])
                same = n.Dot(normal_at_point(f, p)) > 0
                cells[k] = [c if same else TopoDS.Face_s(c.Reversed()), w, solid]
    edges = {k: [e for e, s in adj.edges_of(adj.face(k)) if not BRep_Tool.Degenerated_s(s)
                 and not BRep_Tool.IsClosed_s(s, adj.face(k))] for k in cells}
    used = Counter(e for k in cells for e in edges[k])
    # Togliere un moncone può liberare il bordo del successivo: si ripete.
    while loose := [k for k, c in cells.items() if not c[2] and any(used[e] == 1 for e in edges[k])]:
        for k in loose:
            used.subtract(edges[k])
            del cells[k]
    return [(f, w) for f, w, _ in cells.values()]


def _sheets(cells: list[tuple]) -> list[Sheet]:
    """Riunisce le facce che si toccano e hanno lo stesso spessore e lo stesso solido."""
    adj = Adjacency(_compound([f for f, _ in cells]))
    left, out = list(range(len(cells))), []
    where = {adj.index(f): i for i, (f, _) in enumerate(cells)}
    while left:
        front, group = [left.pop(0)], []
        while front:
            i = front.pop()
            group.append(i)
            for n in adj.neighbours(adj.index(cells[i][0])):
                j = where[n]
                a, b = cells[i][1], cells[j][1]
                if j in left and a.source == b.source and abs(a.t - b.t) < EPS:
                    left.remove(j)
                    front.append(j)
        items = [cells[i][0] for i in sorted(group)]
        # Uno shell anche per una faccia sola: STEP e BREP lo rileggono come corpo.
        b, shape = BRep_Builder(), TopoDS_Shell()
        b.MakeShell(shape)
        for f in items:
            b.Add(shape, f)
        wall = cells[group[0]][1]
        out.append(Sheet(shape, wall.t, sum(map(_area, items)), wall.source))
    return out


def disconnected(sheets: list[Sheet]) -> int:
    """Numero di insiemi di superfici che non si toccano: 1 = tutto collegato.

    Due superfici sono collegate se condividono uno spigolo. Con un gradino di
    spessore, per esempio, le due quote medie sono diverse e gli insiemi sono 2.
    """
    adj = Adjacency(_compound([s.shape for s in sheets]))
    left, count = set(range(1, adj.face_index.Size() + 1)), 0
    while left:
        count, front = count + 1, [left.pop()]
        while front:
            near = adj.neighbours(front.pop()) & left
            left -= near
            front += near
    return count


def extract(shape: TopoDS_Shape, pairs: list[Pair], position: str = "middle",
            extend: bool = True, trim: bool = True) -> list[Sheet]:
    """Crea le superfici delle coppie indicate.

    shape     solido di partenza, lo stesso passato a find_pairs; non cambia
    pairs     coppie da usare; `top` e `bottom` decidono i lati
    position  "top", "middle" o "bottom"
    extend    prolunga ogni superficie fino a quella della parete vicina
    trim      taglia le superfici dove si incrociano e le collega

    Restituisce una Sheet per ogni insieme collegato di facce dello stesso
    spessore. Solleva MidsurfaceError se una coppia non si può trattare.
    """
    return extract_many([(shape, pairs)], position, extend, trim)


def extract_many(parts: list[tuple], position: str = "middle", extend: bool = True,
                 trim: bool = True) -> list[Sheet]:
    """Come `extract`, ma per più solidi a contatto: [(solido, coppie)].

    Le superfici si prolungano anche da un corpo all'altro, per esempio dall'anima
    di una trave saldata alle ali. `Sheet.source` dice da quale solido viene ognuna.
    I solidi senza coppie contano comunque come materiale.
    """
    walls = [w for k, (shape, pairs) in enumerate(parts) if pairs
             for w in _walls(Adjacency(shape), pairs, POSITIONS[position], k)]
    if not walls:
        raise MidsurfaceError("Superficie media: nessuna coppia di facce.")
    for w in walls:
        w.cover(walls)
    if extend and len(walls) > 1:
        _extend(walls, Material([shape for shape, _ in parts]))
    stub = 0.0
    if len({w.source for w in walls}) > 1:
        # Il moncone arriva dalla quota scelta al bordo: metà spessore, o tutto.
        stub = 1.01 * max(w.t for w in walls) * max(POSITIONS[position], 1 - POSITIONS[position])
    cells = _trim(walls, stub) if trim else [(f, w) for w in walls for f in w.region]
    out = _sheets(cells)
    if not out or not all(BRepCheck_Analyzer(f).IsValid() for s in out for f in faces(s.shape)):
        raise MidsurfaceError("Superficie media: le superfici ottenute non sono valide.")
    return out
