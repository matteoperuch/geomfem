"""Taglio, raccordo e offset delle curve di uno schizzo. Non dipende da Qt.

Linee, archi e cerchi si calcolano con formule esatte. Le spline passano da
OCCT, e un loro pezzo conserva nodi e tangenti: tagliare una spline non ne
cambia la forma.
"""
from __future__ import annotations

import math
from dataclasses import replace

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.Geom import Geom_TrimmedCurve
from OCP.Geom2dAPI import Geom2dAPI_InterCurveCurve
from OCP.GeomAPI import GeomAPI, GeomAPI_ProjectPointOnCurve
from OCP.GeomAbs import GeomAbs_Arc, GeomAbs_Circle, GeomAbs_Intersection, GeomAbs_Line
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pln, gp_Pnt

from .sketch import Sketch, _map, arc_circle, handles, same, valid

NEAR = 1e-5             # tolleranza per dire che un punto sta su una curva
FLAT = Sketch((0, 0, 0), (1, 0, 0), (0, 1, 0))      # piano XY: i calcoli non dipendono da quello vero


class SketchError(ValueError):
    """Operazione impossibile, con il motivo da mostrare all'utente."""


def _sub(p, q) -> tuple:
    """Vettore p - q."""
    return p[0] - q[0], p[1] - q[1]


def _cross(p, q) -> float:
    """Prodotto vettoriale: positivo se `q` è a sinistra di `p`."""
    return p[0] * q[1] - p[1] * q[0]


def _dot(p, q) -> float:
    """Prodotto scalare."""
    return p[0] * q[0] + p[1] * q[1]


class Path:
    """Curva percorribile con un parametro tra `t0` e `t1`.

    Il parametro è la lunghezza per le linee, l'angolo percorso per archi e
    cerchi, quello di OCCT per le spline. `period` vale 0 per le curve aperte.
    """

    def __init__(self, curve):
        self.curve, self.kind, self.period, self.t0 = curve, curve[0], 0.0, 0.0
        if self.kind == "line":
            self.a, self.b = curve[1:]
            self.t1 = math.dist(self.a, self.b)
            self.dir = tuple(c / self.t1 for c in _sub(self.b, self.a))
        elif self.kind == "circle":
            self.c, self.r, self.start, self.way = curve[1], curve[2], 0.0, 1
            self.t1 = self.period = 2 * math.pi
        elif self.kind == "arc":
            a, b, m = curve[1:]
            self.c, self.r = arc_circle(a, b, m)
            self.way = 1 if _cross(_sub(m, a), _sub(b, a)) > 0 else -1
            self.start, end = (math.atan2(p[1] - self.c[1], p[0] - self.c[0]) for p in (a, b))
            self.t1 = (self.way * (end - self.start)) % (2 * math.pi)
        else:
            e = FLAT.edge(curve)
            self.geom = BRep_Tool.Curve_s(e, 0.0, 1.0)
            ad = BRepAdaptor_Curve(e)
            self.t0, self.t1 = ad.FirstParameter(), ad.LastParameter()
            if len(curve) == 2 and same(curve[1][0], curve[1][-1]):
                self.period = self.t1 - self.t0

    def at(self, t) -> tuple:
        """Punto al parametro `t`."""
        if self.kind == "line":
            return self.a[0] + self.dir[0] * t, self.a[1] + self.dir[1] * t
        if self.kind == "spline":
            p = self.geom.Value(t)
            return p.X(), p.Y()
        w = self.start + self.way * t
        return self.c[0] + self.r * math.cos(w), self.c[1] + self.r * math.sin(w)

    def tangent(self, t) -> tuple:
        """Direzione di percorrenza, lunga 1."""
        if self.kind == "line":
            return self.dir
        if self.kind == "spline":
            v = self.geom.DN(t, 1)
            return v.X() / v.Magnitude(), v.Y() / v.Magnitude()
        w = self.start + self.way * t
        return -self.way * math.sin(w), self.way * math.cos(w)

    def param(self, p) -> float:
        """Parametro del punto più vicino a `p`. Per linee e archi può cadere oltre gli estremi."""
        if self.kind == "line":
            return _dot(_sub(p, self.a), self.dir)
        if self.kind == "spline":
            best = min((self.t0, self.t1), key=lambda t: math.dist(p, self.at(t)))
            op = GeomAPI_ProjectPointOnCurve(gp_Pnt(*p, 0), self.geom, self.t0, self.t1)
            if op.NbPoints() and op.LowerDistance() < math.dist(p, self.at(best)):
                best = op.LowerDistanceParameter()
            return best
        w = (self.way * (math.atan2(p[1] - self.c[1], p[0] - self.c[0]) - self.start)) % (2 * math.pi)
        # Fuori dall'arco si misura dall'estremo più vicino: prima dell'inizio è negativo.
        return w - 2 * math.pi if not self.period and w - self.t1 > (2 * math.pi - self.t1) / 2 else w

    def slack(self) -> float:
        """Tolleranza `NEAR` espressa nel parametro della curva."""
        if self.kind == "line":
            return NEAR
        if self.kind == "spline":
            return NEAR * (self.t1 - self.t0) / max(sum(map(math.dist, self.curve[1], self.curve[1][1:])), NEAR)
        return NEAR / self.r

    def inside(self, t) -> bool:
        """True se il parametro sta sulla curva, estremi compresi."""
        return bool(self.period) or self.t0 - self.slack() <= t <= self.t1 + self.slack()

    def piece(self, ta, tb, a=None, b=None) -> tuple:
        """Curva tra due parametri; `a` e `b` sono gli estremi esatti, se già noti.

        In una curva chiusa `tb` può superare la fine: il pezzo passa dall'inizio.
        """
        ends = () if self.kind == "circle" else handles(self.curve)
        a = a or (ends[0] if ends and ta == self.t0 else self.at(ta))
        b = b or (ends[-1] if ends and tb == self.t1 else self.at(tb))
        if self.kind == "line":
            return "line", a, b
        if self.kind != "spline":
            return "arc", a, b, self.at((ta + tb) / 2)
        knots = [self.geom.Knot(i) for i in range(1, self.geom.NbKnots() + 1)]
        knots += [k + self.period for k in knots] if self.period else []
        gap = 1e-3 * (tb - ta)      # un nodo quasi sull'estremo darebbe due punti coincidenti
        params = [ta, *(k for k in dict.fromkeys(knots) if ta + gap < k < tb - gap), tb]
        slopes = tuple((v.X(), v.Y()) for v in (self.geom.DN(ta, 1), self.geom.DN(tb, 1)))
        return "spline", (a, *map(self.at, params[1:-1]), b), tuple(params), slopes


# ---------------------------------------------------------- intersezioni

def _support(path, shift=0.0) -> tuple:
    """Linea infinita o cerchio intero su cui sta la curva, spostati a sinistra di `shift`."""
    if path.kind == "line":
        nx, ny = -path.dir[1], path.dir[0]
        return "line", (path.a[0] + nx * shift, path.a[1] + ny * shift), path.dir
    return "circle", path.c, path.r + shift


def _meet(s, k) -> list[tuple]:
    """Punti comuni a due supporti (linee infinite o cerchi interi)."""
    if s[0] == "circle" and k[0] == "line":
        s, k = k, s
    if s[0] == k[0] == "line":
        d = _cross(s[2], k[2])
        if abs(d) < 1e-9:
            return []
        t = _cross(_sub(k[1], s[1]), k[2]) / d
        return [(s[1][0] + s[2][0] * t, s[1][1] + s[2][1] * t)]
    if s[0] == "line":
        c, r = k[1], abs(k[2])
        t = _dot(_sub(c, s[1]), s[2])
        foot, u = (s[1][0] + s[2][0] * t, s[1][1] + s[2][1] * t), s[2]
        gap = math.dist(foot, c)
    else:
        (c, r), (c2, r2) = (s[1], abs(s[2])), (k[1], abs(k[2]))
        far = math.dist(c, c2)
        if far < NEAR:
            return []
        gap = (far * far + r * r - r2 * r2) / (2 * far)
        w = tuple(x / far for x in _sub(c2, c))
        foot, u = (c[0] + w[0] * gap, c[1] + w[1] * gap), (-w[1], w[0])
        gap = abs(gap)
    if gap > r + 1e-6:
        return []
    # Curve tangenti: l'arrotondamento può far mancare o raddoppiare il contatto.
    h = 0.0 if gap > r - 1e-9 else math.sqrt(r * r - gap * gap)
    return [(foot[0] + u[0] * h * k, foot[1] + u[1] * h * k) for k in ((1, -1) if h else (1,))]


def crossings(p: Path, q: Path) -> list[tuple]:
    """Punti comuni a due curve, compresi gli estremi dell'una che toccano l'altra."""
    if "spline" in (p.kind, q.kind):
        flat = [GeomAPI.To2d_s(Geom_TrimmedCurve(BRep_Tool.Curve_s(FLAT.edge(x.curve), 0.0, 1.0), x.t0, x.t1), gp_Pln())
                for x in (p, q)]
        op = Geom2dAPI_InterCurveCurve(*flat, 1e-7)
        found = [(op.Point(i).X(), op.Point(i).Y()) for i in range(1, op.NbPoints() + 1)]
    else:
        found = _meet(_support(p), _support(q))
    for x in (p, q):
        if x.kind != "circle":
            found += [handles(x.curve)[0], handles(x.curve)[-1]]
    out = []
    for z in found:
        on = all(x.inside(x.param(z)) and math.dist(x.at(x.param(z)), z) < NEAR for x in (p, q))
        if on and not any(math.dist(z, k) < NEAR for k in out):
            out.append(z)
    return out


# ----------------------------------------------------------------- taglia

def segment(s: Sketch, i: int, p) -> tuple[tuple, list]:
    """Tratto della curva `i` attorno al punto `p`, delimitato dalle altre curve, e ciò che resta.

    Con un'intersezione sola il tratto arriva fino all'estremo della curva;
    senza intersezioni è la curva intera.
    """
    path = Path(s.curves[i])
    cuts = {}
    for k, c in enumerate(s.curves):
        if k != i:
            for z in crossings(path, Path(c)):
                t = path.param(z)
                if path.period or path.t0 + path.slack() < t < path.t1 - path.slack():
                    cuts.setdefault(round(t / path.slack() / 2), (t, z))
    cuts, t = sorted(cuts.values()), path.param(p)
    if path.period:
        # Inizio e fine del giro sono lo stesso punto.
        if len(cuts) > 1 and cuts[-1][0] - cuts[0][0] > path.period - 2 * path.slack():
            cuts.pop()
        if len(cuts) < 2:
            return path.curve, []
        turn = [(k + n * path.period, z) for n in (-1, 0, 1) for k, z in cuts]
        lo, hi = max(c for c in turn if c[0] <= t), min(c for c in turn if c[0] > t)
        rest = hi[0], lo[0] + path.period, hi[1], lo[1]
        shift = path.period if hi[0] >= path.t1 else 0
        cut = (lo[0], hi[0]) if lo[0] >= path.t0 else (lo[0] + path.period, hi[0] + path.period)
        return path.piece(*cut, lo[1], hi[1]), [path.piece(rest[0] - shift, rest[1] - shift, *rest[2:])]
    lo = max((c for c in cuts if c[0] <= t), default=(path.t0, None))
    hi = min((c for c in cuts if c[0] > t), default=(path.t1, None))
    rest = []
    if lo[1]:
        rest.append(path.piece(path.t0, lo[0], None, lo[1]))
    if hi[1]:
        rest.append(path.piece(hi[0], path.t1, hi[1], None))
    return (path.piece(lo[0], hi[0], lo[1], hi[1]) if rest else path.curve), rest


def trim(s: Sketch, i: int, p) -> Sketch:
    """Toglie dalla curva `i` il tratto attorno a `p` (vedi `segment`)."""
    return replace(s, curves=(*s.curves[:i], *filter(valid, segment(s, i, p)[1]), *s.curves[i + 1:]))


# --------------------------------------------------------------- raccorda

def corner(s: Sketch, p, reach: float) -> tuple | None:
    """Vertice entro `reach` da `p` dove si incontrano due sole curve: (punto, i, k)."""
    ends = [(math.dist(p, e), e) for c in s.curves if c[0] != "circle" for e in (handles(c)[0], handles(c)[-1])]
    d, e = min(ends, default=(math.inf, None))
    if d > reach:
        return None
    at = [i for i, c in enumerate(s.curves) if c[0] != "circle" and (same(handles(c)[0], e) or same(handles(c)[-1], e))]
    return (e, *at) if len(at) == 2 else None


def fillet(s: Sketch, i: int, k: int, r: float, near) -> tuple[Sketch, tuple]:
    """Raccorda due curve con un arco di raggio `r`: (schizzo nuovo, arco).

    `near` sono i punti cliccati sulle due curve. Se le curve hanno un estremo
    in comune si raccorda quel vertice; altrimenti di ognuna resta la parte
    cliccata, e una linea si allunga se non arriva al raccordo. I cerchi interi
    non si tagliano.
    """
    if i == k:
        raise SketchError("Scegli due curve diverse.")
    paths = [Path(s.curves[i]), Path(s.curves[k])]
    if any(p.kind == "spline" for p in paths):
        raise SketchError("Raccorda funziona tra linee, archi e cerchi, non con le spline.")
    ends = [() if p.kind == "circle" else handles(p.curve) for p in paths]
    shared = [e for e in ends[0] if any(same(e, z) for z in ends[1])]
    shared = min(shared, key=lambda e: math.dist(e, near[0]) + math.dist(e, near[1]), default=None)
    best = None
    for a in (r, -r):
        for b in (r, -r):
            for c in _meet(_support(paths[0], a), _support(paths[1], b)):
                found = _fillet_at(paths, c, r, near, shared)
                if found and (best is None or found[0] < best[0]):
                    best = found
    if best is None:
        raise SketchError("Nessun raccordo con questo raggio: prova un valore più piccolo.")
    _, kept, arc = best
    curves = list(s.curves)
    curves[i], curves[k] = kept
    return replace(s, curves=(*curves, arc)), arc


def _fillet_at(paths, c, r, near, shared) -> tuple | None:
    """Raccordo con centro `c`: (distanza dai clic, curve accorciate, arco), None se non è tangente."""
    feet, kept, toward = [], [], []
    for path, click in zip(paths, near):
        if path.kind == "line":
            foot = path.at(path.param(c))
        else:
            far = math.dist(c, path.c)
            if far < NEAR:
                return None
            # Il contatto è dalla parte di `c`, tranne quando il raccordo avvolge l'arco.
            foot = min(((path.c[0] + (c[0] - path.c[0]) * g, path.c[1] + (c[1] - path.c[1]) * g)
                        for g in (path.r / far, -path.r / far)), key=lambda z: abs(math.dist(z, c) - r))
        if abs(math.dist(foot, c) - r) > NEAR:
            return None
        feet.append(foot)
        if path.period:
            kept.append(path.curve)
            toward.append(None)
            continue
        t, eps = path.param(foot), path.slack()
        if shared:
            low = same(shared, handles(path.curve)[-1])     # il vertice è alla fine: resta l'inizio
            if not path.t0 + eps < t < path.t1 - eps:
                return None
        else:
            low = min(max(path.param(click), path.t0), path.t1) < t
            if (path.kind == "arc" and not path.inside(t)) or (t <= path.t0 + eps if low else t >= path.t1 - eps):
                return None
        kept.append(path.piece(path.t0, t, None, foot) if low else path.piece(t, path.t1, foot, None))
        d = path.tangent(t)
        toward.append((-d[0], -d[1]) if low else d)
    rays = [_sub(f, c) for f in feet]
    sweep = math.atan2(_cross(*rays), _dot(*rays))      # sempre l'arco minore
    if abs(sweep) * r < NEAR or abs(sweep) > math.pi - 1e-6:
        return None
    way = math.copysign(1.0, sweep)
    # L'arco lascia la prima curva e raggiunge la seconda senza spigoli.
    for ray, d, k in zip(rays, toward, (-1, 1)):
        if d and _dot((-ray[1] * way * k, ray[0] * way * k), d) <= 0:
            return None
    w = math.atan2(rays[0][1], rays[0][0]) + sweep / 2
    arc = "arc", feet[0], feet[1], (c[0] + r * math.cos(w), c[1] + r * math.sin(w))
    return sum(math.dist(f, shared or z) for f, z in zip(feet, near)), kept, arc


# ----------------------------------------------------------------- offset

def chain(s: Sketch, i: int) -> list[tuple[int, bool]]:
    """Curve collegate alla `i` estremo con estremo, in ordine: [(indice, percorsa al contrario)].

    Si ferma dove si incontrano più di due curve, perché lì la strada è ambigua.
    """
    def ends(k):
        """Estremi di una curva aperta, niente per quelle chiuse."""
        c = s.curves[k]
        return () if c[0] == "circle" or same(handles(c)[0], handles(c)[-1]) else (handles(c)[0], handles(c)[-1])

    def walk(k, back):
        """Continua dalla fine della curva `k` finché c'è una sola strada."""
        out, seen = [], {i}
        while ends(k):
            p = ends(k)[0 if back else 1]
            nxt = [j for j in range(len(s.curves)) if j != k and any(same(p, e) for e in ends(j))]
            if len(nxt) != 1 or nxt[0] in seen:
                break
            k = nxt[0]
            back = same(p, ends(k)[1])
            seen.add(k)
            out.append((k, back))
        return out

    ahead = walk(i, False)
    if ends(i) and len(ahead) and same(_end(s, *ahead[-1]), ends(i)[0]):
        return [(i, False), *ahead]
    return [(k, not b) for k, b in reversed(walk(i, True))] + [(i, False), *ahead]


def _end(s, k, back) -> tuple:
    """Punto finale di una curva percorsa nel verso dato."""
    return handles(s.curves[k])[0 if back else -1]


def side(s: Sketch, items, p) -> tuple[float, int]:
    """Distanza di `p` dalla catena, e lato: +1 all'esterno (o a destra, se è aperta), -1 dall'altra parte."""
    paths = [(Path(s.curves[k]), back) for k, back in items]
    flat = []
    for path, back in paths:
        ts = [path.t0 + (path.t1 - path.t0) * n / 48 for n in range(49)]
        flat += [path.at(t) for t in (reversed(ts) if back else ts)]
    k, d, foot = s.nearest(p, {k for k, _ in items})
    if same(flat[0], flat[-1]):
        # Chiusa: punto dentro il poligono che approssima il contorno.
        odd = sum((a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                  for a, b in zip(flat, flat[1:])) % 2
        return d, -1 if odd else 1
    way = (0.0, 0.0)
    for path, back in paths:
        t = min(max(path.param(foot), path.t0), path.t1)
        if math.dist(path.at(t), foot) < NEAR:      # in un vertice conta la media delle due direzioni
            v = path.tangent(t)
            way = (way[0] - v[0], way[1] - v[1]) if back else (way[0] + v[0], way[1] + v[1])
    return d, 1 if _cross(way, _sub(p, foot)) <= 0 else -1


def offset(s: Sketch, items, distance: float, sharp: bool = True) -> list[tuple]:
    """Curve parallele alla catena `items` (vedi `chain`), a distanza con segno (vedi `side`).

    `sharp` prolunga gli spigoli fino a incontrarsi, altrimenti li arrotonda.
    I tratti che la distanza fa sparire non compaiono nel risultato.
    """
    curves = [s.curves[k] for k, _ in items]
    first = Path(curves[0])
    # Linee tutte allineate non definiscono un piano, e OCCT si fermerebbe.
    straight = all(c[0] == "line" and abs(_cross(_sub(c[2], c[1]), _sub(curves[0][2], curves[0][1]))) < 1e-9 for c in curves)
    if straight or (len(curves) == 1 and first.kind != "spline"):
        out = [_parallel(Path(c), -distance if back else distance) for c, (_, back) in zip(curves, items)]
        if None in out:
            raise SketchError("Distanza troppo grande: la curva si annulla.")
        return out
    wire = BRepBuilderAPI_MakeWire()
    for c, (_, back) in zip(curves, items):
        e = FLAT.edge(c)
        wire.Add(TopoDS.Edge_s(e.Reversed()) if back else e)
    if not wire.IsDone():
        raise SketchError("La catena di curve non è collegata.")
    closed = same(_end(s, *items[-1]), handles(curves[0])[-1 if items[0][1] else 0])
    # Con le spline OCCT non sa prolungare gli spigoli: in quel caso si arrotondano.
    for join in ((GeomAbs_Intersection, GeomAbs_Arc) if sharp else (GeomAbs_Arc,)):
        try:
            op = BRepOffsetAPI_MakeOffset(BRepBuilderAPI_MakeFace(gp_Pln(), wire.Wire(), True).Face(), join, False) \
                if closed else BRepOffsetAPI_MakeOffset(wire.Wire(), join, True)
            op.Perform(distance)
            found = [c for c in map(_from_edge, _map(op.Shape(), TopAbs_EDGE)) if valid(c)] if op.IsDone() else []
        except Exception:       # OCCT solleva tipi diversi a seconda di dove si ferma
            found = []
        if found and _complete(found, closed):
            return _weld(found)
    raise SketchError("Offset non riuscito: prova una distanza più piccola.")


def _parallel(path, d) -> tuple | None:
    """Offset di una curva sola, verso destra (o verso l'esterno, per un cerchio); None se si annulla."""
    if path.kind == "line":
        w = path.dir[1] * d, -path.dir[0] * d
        return "line", *((p[0] + w[0], p[1] + w[1]) for p in (path.a, path.b))
    r = path.r + d * path.way
    if r <= NEAR:
        return None
    if path.kind == "circle":
        return "circle", path.c, r
    return "arc", *((path.c[0] + (p[0] - path.c[0]) * r / path.r, path.c[1] + (p[1] - path.c[1]) * r / path.r)
                    for p in path.curve[1:])


def _from_edge(edge) -> tuple:
    """Curva di schizzo equivalente a uno spigolo OCCT sul piano XY."""
    ad = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
    a, b = ad.FirstParameter(), ad.LastParameter()
    at = lambda t: (ad.Value(t).X(), ad.Value(t).Y())
    if ad.GetType() == GeomAbs_Line:
        return "line", at(a), at(b)
    if ad.GetType() == GeomAbs_Circle:
        if b - a > 2 * math.pi - 1e-9:
            c = ad.Circle().Location()
            return "circle", (c.X(), c.Y()), ad.Circle().Radius()
        return "arc", at(a), at(b), at((a + b) / 2)
    ts = [a + (b - a) * n / 8 for n in range(9)]
    slopes = tuple((v.X(), v.Y()) for v in (ad.DN(a, 1), ad.DN(b, 1)))
    return "spline", tuple(map(at, ts)), tuple(ts), slopes


def _complete(curves, closed) -> bool:
    """True se il risultato ha gli estremi liberi attesi: nessuno se chiuso, almeno due se aperto."""
    ends = [e for c in curves if c[0] != "circle" for e in (handles(c)[0], handles(c)[-1])]
    free = sum(sum(math.dist(e, z) < 1e-4 for z in ends) == 1 for e in ends)
    return free == 0 if closed else free == 2


def _weld(curves) -> list[tuple]:
    """Porta a coincidere esattamente gli estremi che differiscono solo per arrotondamento."""
    seen = []

    def snap(p):
        """Primo punto già visto entro la tolleranza, altrimenti il punto stesso."""
        for q in seen:
            if math.dist(p, q) < 1e-4:
                return q
        seen.append(p)
        return p

    out = []
    for c in curves:
        if c[0] == "circle":
            out.append(c)
        elif c[0] == "spline":
            out.append((c[0], (snap(c[1][0]), *c[1][1:-1], snap(c[1][-1])), *c[2:]))
        else:
            out.append((c[0], snap(c[1]), snap(c[2]), *c[3:]))
    return out
