"""Schizzo 2D: curve su un piano, regioni chiuse e agganci. Non dipende da Qt.

Uno schizzo è immutabile, come le shape: ogni modifica ne crea uno nuovo, così
annulla e ripeti funzionano senza altro lavoro. Le curve sono tuple semplici in
coordinate del piano (u, v), in millimetri:

    ("line", p, q)
    ("circle", centro, raggio)
    ("arc", inizio, fine, punto intermedio)
    ("spline", (p1, p2, ...))        chiusa se il primo e l'ultimo coincidono
    ("spline", punti, parametri, (tangente iniziale, tangente finale))
                                     pezzo di spline: i dati in più ne conservano la forma

Le curve non hanno vincoli permanenti. Due curve sono collegate quando i loro
estremi coincidono: spostando un estremo si spostano tutte e due.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from OCP.BOPAlgo import BOPAlgo_Tools
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_BuilderAlgo
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeVertex
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.GC import GC_MakeArcOfCircle
from OCP.GeomAPI import GeomAPI_Interpolate
from OCP.TColStd import TColStd_HArray1OfReal
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from ..recognize import face_center_uv, face_normal

TOL = 1e-6      # due punti più vicini di così sono lo stesso punto


def same(p, q) -> bool:
    """True se due punti del piano coincidono."""
    return math.dist(p, q) <= TOL


def _map(shape, kind) -> list:
    """Sottoelementi unici di un tipo."""
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return [m.FindKey(i) for i in range(1, m.Size() + 1)]


def _compound(items) -> TopoDS_Compound:
    """Compound con le shape date."""
    out, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(out)
    for s in items:
        builder.Add(out, s)
    return out


# ---------------------------------------------------------------- curve

def arc_circle(a, b, m) -> tuple | None:
    """Centro e raggio dell'arco per tre punti; None se sono allineati."""
    (ax, ay), (bx, by), (cx, cy) = a, b, m
    d = 2 * ((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
    if abs(d) < 1e-9 * max(1.0, math.dist(a, b) ** 2):
        return None
    b2, c2 = (bx - ax) ** 2 + (by - ay) ** 2, (cx - ax) ** 2 + (cy - ay) ** 2
    u, v = ((cy - ay) * b2 - (by - ay) * c2) / d, ((bx - ax) * c2 - (cx - ax) * b2) / d
    return (ax + u, ay + v), math.hypot(u, v)


def arc_by_radius(a, b, side, r: float, large: bool = False) -> tuple | None:
    """Arco da `a` a `b` di raggio `r`, dalla parte del punto `side`; None se il raggio è troppo piccolo.

    `large` sceglie l'arco maggiore, oltre i 180 gradi.
    """
    half = math.dist(a, b) / 2
    if half <= TOL or r < half * (1 - 1e-9):
        return None
    nx, ny = -(b[1] - a[1]) / (2 * half), (b[0] - a[0]) / (2 * half)
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    if (side[0] - mx) * nx + (side[1] - my) * ny < 0:
        nx, ny = -nx, -ny
    depth = math.sqrt(max(r * r - half * half, 0.0))
    rise = r + depth if large else r - depth          # freccia: distanza dalla corda alla cima
    return "arc", a, b, (mx + nx * rise, my + ny * rise)


def is_large(arc) -> bool:
    """True se un arco supera i 180 gradi."""
    _, a, b, m = arc
    mid = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    found = arc_circle(a, b, m)
    if not found:
        return False
    c = found[0]
    # Il punto intermedio e il centro stanno dalla stessa parte della corda.
    nx, ny = -(b[1] - a[1]), b[0] - a[0]
    return ((m[0] - mid[0]) * nx + (m[1] - mid[1]) * ny) * ((c[0] - mid[0]) * nx + (c[1] - mid[1]) * ny) > 1e-12


def handles(curve) -> list[tuple]:
    """Punti che definiscono la curva e che si possono trascinare."""
    kind = curve[0]
    return [curve[1]] if kind == "circle" else list(curve[1]) if kind == "spline" else [curve[1], curve[2]]


def valid(curve) -> bool:
    """False per curve degeneri: lunghezza o raggio nulli, tre punti allineati."""
    kind = curve[0]
    if kind == "line":
        return not same(curve[1], curve[2])
    if kind == "circle":
        return curve[2] > TOL
    if kind == "arc":
        return not same(curve[1], curve[2]) and arc_circle(*curve[1:]) is not None
    pts = curve[1]
    closed = len(pts) > 2 and same(pts[0], pts[-1])
    return len(pts) >= (4 if closed else 2) and not any(same(p, q) for p, q in zip(pts, pts[1:]))


def reshape(curve, move) -> tuple:
    """Curva con ogni punto definitorio trasformato da `move(p)`.

    Il punto intermedio di un arco segue la corda: ruota e si ridimensiona con
    lei, così l'arco conserva l'apertura.
    """
    kind = curve[0]
    if kind == "line":
        return kind, move(curve[1]), move(curve[2])
    if kind == "circle":
        return kind, move(curve[1]), curve[2]
    if kind == "spline":
        return kind, tuple(move(p) for p in curve[1]), *curve[2:]
    a, b, m = (complex(*p) for p in curve[1:])
    p, q = move(curve[1]), move(curve[2])
    z = complex(*p) + (m - a) * (complex(*q) - complex(*p)) / (b - a)
    return kind, p, q, (z.real, z.imag)


# --------------------------------------------------------------- schizzo

@dataclass(frozen=True)
class Sketch:
    """Piano (origine, assi u e v) e curve. La normale è u ^ v."""
    origin: tuple
    u: tuple
    v: tuple
    curves: tuple = ()

    @staticmethod
    def on_plane(point: gp_Pnt, normal: gp_Dir) -> "Sketch":
        """Schizzo vuoto sul piano dato, con gli assi come si vedono guardandolo di fronte.

        L'origine è la proiezione di quella globale: sul piano XY le coordinate
        dello schizzo sono quelle del modello.
        """
        up = gp_Dir(0, 1, 0) if abs(normal.Z()) > 0.95 else gp_Dir(0, 0, 1)
        u = up.Crossed(normal)
        v = normal.Crossed(u)
        d = gp_Vec(gp_Pnt(), point).Dot(gp_Vec(normal))
        xyz = lambda w, k=1.0: tuple(round(c * k, 12) + 0.0 for c in (w.X(), w.Y(), w.Z()))
        return Sketch(xyz(normal, d), xyz(u), xyz(v))

    @property
    def normal(self) -> gp_Dir:
        """Normale del piano."""
        return gp_Dir(*self.u).Crossed(gp_Dir(*self.v))

    def axes(self) -> gp_Ax3:
        """Sistema di riferimento del piano."""
        return gp_Ax3(gp_Pnt(*self.origin), self.normal, gp_Dir(*self.u))

    def to_world(self, p) -> gp_Pnt:
        """Punto dello spazio corrispondente a (u, v)."""
        return gp_Pnt(*(o + p[0] * a + p[1] * b for o, a, b in zip(self.origin, self.u, self.v)))

    def to_plane(self, p: gp_Pnt) -> tuple[tuple, float]:
        """Coordinate (u, v) della proiezione di un punto, e sua distanza dal piano."""
        w = gp_Vec(gp_Pnt(*self.origin), p)
        return (w.Dot(gp_Vec(*self.u)), w.Dot(gp_Vec(*self.v))), w.Dot(gp_Vec(self.normal))

    def moved(self, t: gp_Trsf) -> "Sketch":
        """Schizzo trasformato. In uno specchio la normale si inverte, le curve restano uguali."""
        d = lambda v: gp_Vec(*v).Transformed(t).Normalized()
        o, u, v = gp_Pnt(*self.origin).Transformed(t), d(self.u), d(self.v)
        return replace(self, origin=(o.X(), o.Y(), o.Z()), u=(u.X(), u.Y(), u.Z()), v=(v.X(), v.Y(), v.Z()))

    # -------------------------------------------------------- geometria
    def edge(self, curve):
        """Spigolo OCCT di una curva."""
        kind, w = curve[0], self.to_world
        if kind == "line":
            return BRepBuilderAPI_MakeEdge(w(curve[1]), w(curve[2])).Edge()
        if kind == "circle":
            return BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(w(curve[1]), self.normal, gp_Dir(*self.u)), curve[2])).Edge()
        if kind == "arc":
            return BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(w(curve[1]), w(curve[3]), w(curve[2])).Value()).Edge()
        pts = curve[1]
        closed = len(curve) == 2 and same(pts[0], pts[-1])
        pts = pts[:-1] if closed else pts
        array = TColgp_HArray1OfPnt(1, len(pts))
        for i, p in enumerate(pts, 1):
            array.SetValue(i, w(p))
        if len(curve) > 2:
            params = TColStd_HArray1OfReal(1, len(pts))
            for i, t in enumerate(curve[2], 1):
                params.SetValue(i, t)
            op = GeomAPI_Interpolate(array, params, False, 1e-7)
            # False: le tangenti sono derivate vere, non solo direzioni da riscalare.
            op.Load(*(gp_Vec(w((0, 0)), w(d)) for d in curve[3]), False)
        else:
            op = GeomAPI_Interpolate(array, closed, 1e-7)
        op.Perform()
        return BRepBuilderAPI_MakeEdge(op.Curve()).Edge()

    def _pieces(self) -> list:
        """Spigoli divisi nei punti in cui le curve si incrociano."""
        edges = [self.edge(c) for c in self.curves]
        if len(edges) < 2:
            return edges
        args, op = TopTools_ListOfShape(), BRepAlgoAPI_BuilderAlgo()
        for e in edges:
            args.Append(e)
        op.SetArguments(args)
        op.SetFuzzyValue(1e-5)
        op.Build()
        return _map(op.Shape(), TopAbs_EDGE) if op.IsDone() else edges

    def shape(self):
        """Compound con le regioni chiuse, come facce, e le curve che non ne delimitano nessuna.

        Curve che si incrociano danno più regioni: due cerchi concentrici, per
        esempio, un anello e un disco, da usare insieme o separati.
        """
        pieces = self._pieces()
        wires, areas, found = TopoDS_Compound(), TopoDS_Compound(), []
        if pieces:
            BOPAlgo_Tools.EdgesToWires_s(_compound(pieces), wires, True)
            if BOPAlgo_Tools.WiresToFaces_s(wires, areas):
                found = [TopoDS.Face_s(f) for f in _map(areas, TopAbs_FACE)]
        faces = []
        for f in found:
            if not BRepCheck_Analyzer(f).IsValid():
                continue
            u, v, _ = face_center_uv(f)
            # Verso uguale per tutte: Tira usa la normale per il segno della distanza.
            faces.append(f if face_normal(f, u, v)[1].Dot(self.normal) > 0 else TopoDS.Face_s(f.Reversed()))
        used = _map(_compound(faces), TopAbs_EDGE)
        loose = [e for e in pieces if not any(e.IsSame(x) for x in used)]
        return _compound(faces + loose)

    # ---------------------------------------------------------- agganci
    def snaps(self) -> list[tuple]:
        """Punti notevoli dello schizzo: [(punto, nome)], prima i più importanti."""
        out = []
        for c in self.curves:
            if c[0] == "circle":
                (x, y), r = c[1], c[2]
                out += [((x, y), "Centro")]
                out += [((x + r * a, y + r * b), "Quadrante") for a, b in ((1, 0), (0, 1), (-1, 0), (0, -1))]
                continue
            out += [(p, "Estremo" if c[0] != "spline" or p in (c[1][0], c[1][-1]) else "Punto") for p in handles(c)]
            if c[0] == "line":
                out.append((((c[1][0] + c[2][0]) / 2, (c[1][1] + c[2][1]) / 2), "Punto medio"))
            elif c[0] == "arc":
                out.append((arc_circle(*c[1:])[0], "Centro"))
        # I vertici in più, dopo la divisione degli spigoli, sono le intersezioni.
        for v in _map(_compound(self._pieces()), TopAbs_VERTEX):
            p, _ = self.to_plane(BRep_Tool.Pnt_s(TopoDS.Vertex_s(v)))
            if not any(math.dist(p, q) < 1e-4 for q, _ in out):
                out.append((p, "Intersezione"))
        return out

    def nearest(self, p, curves=None) -> tuple | None:
        """Curva più vicina a un punto: (indice, distanza, punto sulla curva), None se non ce ne sono."""
        best, vertex = None, BRepBuilderAPI_MakeVertex(self.to_world(p)).Vertex()
        for i, c in enumerate(self.curves):
            if curves is not None and i not in curves:
                continue
            d = BRepExtrema_DistShapeShape(vertex, self.edge(c))
            if d.IsDone() and d.NbSolution() and (best is None or d.Value() < best[1] - 1e-9):
                best = i, d.Value(), self.to_plane(d.PointOnShape2(1))[0]
        return best

    # --------------------------------------------------------- modifiche
    def add(self, curves) -> "Sketch":
        """Aggiunge curve, saltando quelle degeneri o già presenti."""
        out = list(self.curves)
        for c in curves:
            twin = c[0] == "line" and any(
                k[0] == "line" and ((same(k[1], c[1]) and same(k[2], c[2])) or (same(k[1], c[2]) and same(k[2], c[1])))
                for k in out)
            if valid(c) and not twin and c not in out:
                out.append(c)
        return replace(self, curves=tuple(out))

    def without(self, indices) -> "Sketch":
        """Toglie le curve indicate."""
        return replace(self, curves=tuple(c for i, c in enumerate(self.curves) if i not in set(indices)))

    def move_points(self, points, d) -> "Sketch":
        """Sposta di `d` tutti gli estremi che coincidono con uno dei punti dati.

        Un arco con tutti e due gli estremi tra i punti si sposta senza deformarsi.
        """
        hit = lambda p: any(same(p, q) for q in points)
        move = lambda p: (p[0] + d[0], p[1] + d[1]) if hit(p) else p
        return replace(self, curves=tuple(reshape(c, move) if any(map(hit, handles(c))) else c for c in self.curves))

    def set_line(self, i: int, length: float, angle: float) -> "Sketch":
        """Cambia lunghezza e angolo (gradi) di una linea, tenendo fermo il primo estremo.

        Le curve collegate seguono. Se cambia solo la lunghezza, un lato
        perpendicolare si sposta tutto intero: un rettangolo resta un rettangolo.
        """
        _, a, b = self.curves[i]
        q = a[0] + length * math.cos(math.radians(angle)), a[1] + length * math.sin(math.radians(angle))
        d = q[0] - b[0], q[1] - b[1]
        size = math.hypot(*d)
        if size <= TOL:
            return self
        points, front = [b], [b]
        along = abs((b[0] - a[0]) * d[1] - (b[1] - a[1]) * d[0]) < 1e-6 * math.dist(a, b) * size
        while along and front:
            p = front.pop()
            for k, c in enumerate(self.curves):
                ends = handles(c)
                if k == i or c[0] in ("circle", "spline") or not any(same(p, e) for e in ends):
                    continue
                other = ends[1] if same(p, ends[0]) else ends[0]
                w = other[0] - p[0], other[1] - p[1]
                rigid = c[0] == "arc" or abs(w[0] * d[0] + w[1] * d[1]) < 1e-6 * math.hypot(*w) * size
                if rigid and not any(same(other, e) for e in points):
                    points.append(other)
                    front.append(other)
        # Catena che torna al punto fermo: si sposta solo l'estremo.
        if any(same(a, p) for p in points):
            points = [b]
        return self.move_points(points, d)

    def set_radius(self, i: int, r: float) -> "Sketch | None":
        """Cambia il raggio di un cerchio o di un arco; None se per l'arco è troppo piccolo."""
        c = self.curves[i]
        new = ("circle", c[1], r) if c[0] == "circle" else arc_by_radius(c[1], c[2], c[3], r, is_large(c))
        if new is None or not valid(new):
            return None
        return replace(self, curves=(*self.curves[:i], new, *self.curves[i + 1:]))

    # ------------------------------------------------------------- file
    def to_json(self) -> dict:
        """Versione salvabile in JSON; le tuple diventano liste."""
        return {"origin": self.origin, "u": self.u, "v": self.v, "curves": self.curves}

    @staticmethod
    def from_json(d: dict) -> "Sketch":
        """Ricostruisce uno schizzo salvato."""
        fix = lambda x: tuple(map(fix, x)) if isinstance(x, list) else x
        return Sketch(fix(d["origin"]), fix(d["u"]), fix(d["v"]), fix(d["curves"]))
