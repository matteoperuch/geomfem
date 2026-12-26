"""I gruppi seguono la geometria: ritrova facce, spigoli, vertici e corpi dopo una modifica.

Un gruppo ricorda le shape (document.Group). Un'operazione di OCCT lascia la
stessa shape solo agli elementi che non tocca: basta tirare una faccia perché
quella e le sue vicine siano oggetti nuovi, e spostare un corpo li cambia tutti.
Senza questo modulo un vincolo definito in FemSuite su un gruppo perderebbe la
sua faccia alla prima quota cambiata.

Per ogni elemento sparito si prova, dal criterio più sicuro al meno sicuro:

1. il corpo è solo spostato, ruotato o specchiato: stesso numero d'ordine;
2. l'elemento nuovo sta sopra il vecchio: si è ridotto, allungato, unito a un
   altro o diviso (e allora si prendono tutte le parti, anche nei corpi nuovi).
   Di un foro allungato si prende anche il pezzo aggiunto;
3. ha gli stessi vicini: è la faccia tirata, il foro con un altro diametro, lo
   spigolo tra le due facce di prima. Vale solo se il candidato è uno.

Nel dubbio l'elemento risulta perso e il pannello Gruppi lo dice: meglio un
carico da riassegnare che uno sulla faccia sbagliata. Lunghezze in mm.
"""
from __future__ import annotations

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Lin, gp_Pnt2d

from . import query
from .document import BODY, EDGE, FACE, VERTEX, Topology

GAP = 1e-3          # distanza entro cui due elementi stanno nello stesso posto
OVERLAP = 0.5       # quota di una faccia sopra l'altra oltre la quale sono la stessa
ALIGNED = 0.9       # coseno oltre il quale due normali guardano dalla stessa parte


def follow(items: list, before: dict[int, Topology], after: dict[int, Topology]) -> list:
    """Elementi di un gruppo aggiornati dopo una modifica.

    items: come in document.Group; before, after: topologia di ogni corpo prima
    e dopo, per id. Un elemento che non si ritrova resta com'era, così il
    pannello può contarlo tra quelli persi.
    """
    out, trackers = [], {}
    fresh = [i for i in after if i not in before]

    def add(item) -> None:
        """Aggiunge un elemento, senza ripetizioni: due facce possono essersi unite."""
        same = lambda o: o[:2] == item[:2] and (o[2] is item[2] or None not in (o[2], item[2])
                                                and o[2].IsSame(item[2]))
        if not any(same(o) for o in out):
            out.append(item)

    for item in items:
        bid, kind, shape = item
        old, new = before.get(bid), after.get(bid)
        if old is None or new is not None and new.shape is old.shape:
            add(item)
            continue
        if bid not in trackers:
            # I pezzi di un corpo diviso sono corpi nuovi; se il corpo è sparito
            # (unito a un altro) le sue facce stanno in uno di quelli cambiati.
            ids = fresh if new else [i for i in after if i in fresh or after[i].shape is not before[i].shape]
            trackers[bid] = Tracker(old, ([(bid, new)] if new else []) + [(i, after[i]) for i in ids])
        if kind == BODY:
            found = ([item] if new else []) + [(i, BODY, None) for i in fresh if _within(after[i], old)]
        else:
            index = old.index(kind, shape)
            found = [(i, kind, topo.sub(kind, k)) for i, topo, k in trackers[bid].find(kind, index)] if index else []
        for f in found or [item]:
            add(f)
    return out


class Tracker:
    """Ritrova gli elementi di un corpo (`old`) nei corpi che ne derivano.

    Un risultato è una lista di (id corpo, topologia, indice).
    """

    def __init__(self, old: Topology, new: list[tuple[int, Topology]]):
        self.old, self.new = old, new
        self._found: dict = {}
        self._moved: bool | None = None

    def find(self, kind: str, index: int) -> list[tuple]:
        """Dove è finito l'elemento; lista vuota se non c'è più."""
        return self._in_place(kind, index) or \
            (self._pulled_face(index) if kind == FACE else self._between(kind, index))

    def moved(self) -> bool:
        """True se il corpo è solo spostato: stesse misure nello stesso ordine e nessun elemento in comune.

        Un elemento in comune vuol dire che il resto è fermo: allora si è mosso
        solo un dettaglio, e due fori uguali potrebbero essersi scambiati il numero.
        """
        if self._moved is None:
            old, new = self.old, self.new[0][1] if self.new else None
            # Un corpo di sole linee non ha facce: si guardano gli spigoli.
            kind = FACE if old.count(FACE) else EDGE
            same = lambda k, size: all(abs(size(old.sub(k, i)) - size(new.sub(k, i))) <= 1e-6 * size(old.sub(k, i)) + 1e-9
                                       for i in range(1, old.count(k) + 1))
            self._moved = bool(
                new and all(old.count(k) == new.count(k) for k in (FACE, EDGE, VERTEX))
                and not any(new.index(kind, old.sub(kind, i)) for i in range(1, old.count(kind) + 1))
                and same(EDGE, query.length) and same(FACE, query.area))
        return self._moved

    def _in_place(self, kind: str, index: int) -> list[tuple]:
        """Criteri 1 e 2 (e l'elemento rimasto identico)."""
        key = kind, index
        if key not in self._found:
            shape = self.old.sub(kind, index)
            out = [(i, t, k) for i, t in self.new if (k := t.index(kind, shape))]
            if not out and self.moved():
                out = [(*self.new[0], index)]
            if not out:
                box = query.bbox(shape)
                out = [(i, t, k) for i, t in self.new for k in range(1, t.count(kind) + 1)
                       if _near(box, _box(t, kind, k)) and _same_place(kind, shape, t.sub(kind, k))]
            if kind == FACE and not self.moved():
                out += self._longer(shape, out)
            self._found[key] = out
        return self._found[key]

    def _longer(self, face, found: list[tuple]) -> list[tuple]:
        """Pezzi che allungano una faccia cilindrica.

        Tirando una faccia forata OCCT lascia il foro in due cilindri, uno sopra
        l'altro: il gruppo del foro li vuole tutti e due.
        """
        s = query.surface(face)
        if s["type"] != "Cilindro":
            return []
        out = []
        for i, t, k in found:
            for j in self._neighbours(t, k):
                new = t.sub(FACE, j)
                other = query.surface(new)
                if other["type"] == "Cilindro" and abs(other["radius"] - s["radius"]) < GAP and \
                        s["axis"].IsParallel(other["axis"], 1e-4) and \
                        gp_Lin(s["axis"]).Distance(other["axis"].Location()) < GAP and \
                        not any(f[0] == i and f[2] == j for f in [*found, *out]) and not self._was_there(new):
                    out.append((i, t, j))
        return out

    def _pulled_face(self, index: int) -> list[tuple]:
        """Criterio 3 per le facce: l'unica nuova, dello stesso tipo, con gli stessi vicini."""
        face, out = self.old.sub(FACE, index), []
        around = [self._in_place(FACE, n) for n in self._neighbours(self.old, index)]
        for i, t in self.new:
            sets = [set().union(*(self._neighbours(t, k) for j, _, k in found if j == i))
                    for found in around if any(j == i for j, *_ in found)]
            for k in set.intersection(*sets) if sets else ():
                new = t.sub(FACE, k)
                if _alike(face, new) and not self._was_there(new):
                    out.append((i, t, k))
        return out if len(out) == 1 else []

    def _was_there(self, new) -> bool:
        """True se una faccia del corpo nuovo è già quella di un'altra faccia vecchia."""
        box = query.bbox(new)
        return bool(self.old.index(FACE, new)) or any(
            _near(box, _box(self.old, FACE, k)) and _same_place(FACE, self.old.sub(FACE, k), new)
            for k in range(1, self.old.count(FACE) + 1))

    def _between(self, kind: str, index: int) -> list[tuple]:
        """Criterio 3 per spigoli e vertici: quello tra le stesse facce, il più vicino se sono più d'uno."""
        shape, best = self.old.sub(kind, index), None
        faces = [self.find(FACE, k) for k in _faces_of(self.old, kind, index)]
        if not faces or not all(faces):
            return []
        for i, t in self.new:
            wanted = [{k for j, _, k in found if j == i} for found in faces]
            for k in range(1, t.count(kind) + 1):
                around = _faces_of(t, kind, k)
                if len(around) != len(faces) or not all(w & around for w in wanted):
                    continue
                new = t.sub(kind, k)
                if kind == EDGE and query.curve(new)["type"] != query.curve(shape)["type"]:
                    continue
                d = _point(kind, shape).Distance(_point(kind, new))
                if best is None or d < best[0]:
                    best = d, (i, t, k)
        return [best[1]] if best else []

    @staticmethod
    def _neighbours(topo: Topology, index: int) -> set[int]:
        """Facce con uno spigolo in comune con quella data."""
        adj = topo.adj
        return topo.cached(("vicine", index), lambda: {
            adj.index(f) for _, e in adj.edges_of(adj.face(index))
            for f in adj.edge_faces.FindFromKey(e)} - {index})


def _faces_of(topo: Topology, kind: str, index: int) -> set[int]:
    """Indici delle facce che contengono uno spigolo o un vertice."""
    def compute() -> dict:
        """Per ogni spigolo o vertice del corpo, le sue facce."""
        out: dict[int, set] = {}
        for k in range(1, topo.count(FACE) + 1):
            part = Topology(topo.sub(FACE, k))
            for j in range(1, part.count(kind) + 1):
                out.setdefault(topo.index(kind, part.sub(kind, j)), set()).add(k)
        return out
    return topo.cached(("facce di", kind), compute).get(index, set())


def _box(topo: Topology, kind: str, index: int):
    """Ingombro di un elemento, calcolato una volta sola."""
    return topo.cached(("ingombro", kind, index), lambda: query.bbox(topo.sub(kind, index)))


def _near(a, b) -> bool:
    """True se due ingombri si toccano; scarta in fretta gli elementi lontani."""
    return bool(a and b) and all(a[k] <= b[k + 3] + GAP and b[k] <= a[k + 3] + GAP for k in range(3))


def _alike(a, b) -> bool:
    """True se due facce hanno lo stesso tipo di superficie e, se piane, lo stesso verso."""
    if query.surface(a)["type"] != query.surface(b)["type"]:
        return False
    m, n = query.center_normal(a)[1], query.center_normal(b)[1]
    return query.surface(a)["type"] != "Piano" or None in (m, n) or m.Dot(n) > ALIGNED


def _same_place(kind: str, old, new) -> bool:
    """True se uno dei due elementi sta sopra l'altro."""
    if kind == VERTEX:
        return _point(kind, old).Distance(_point(kind, new)) <= GAP
    if kind == EDGE:
        return any(p and _share(p, s) == 1 for p, s in ((_edge_points(new), old), (_edge_points(old), new)))
    return _alike(old, new) and any(_share(_face_points(a), b) >= OVERLAP for a, b in ((new, old), (old, new)))


def _within(piece: Topology, whole: Topology) -> bool:
    """True se un corpo nuovo è un pezzo di quello vecchio, o la sua superficie media o il suo asse."""
    points = [p for k in range(1, piece.count(FACE) + 1) for p in _face_points(piece.sub(FACE, k))] or \
        [p for k in range(1, piece.count(EDGE) + 1) for p in _edge_points(piece.sub(EDGE, k))]
    # Bastano una cinquantina di punti. Le superfici medie si prolungano fino a
    # toccarsi, quindi una parte può uscire dal solido.
    return _share(points[::max(1, len(points) // 50)], whole.shape) > OVERLAP


def _share(points: list, shape) -> float:
    """Quota (0-1) dei punti che stanno sulla shape, o dentro se è un solido."""
    near = [BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(p).Vertex(), shape) for p in points]
    return sum(d.IsDone() and d.Value() <= GAP for d in near) / len(points) if points else 0.0


def _point(kind: str, shape):
    """Posizione di un vertice o punto a metà di uno spigolo."""
    if kind == VERTEX:
        return BRep_Tool.Pnt_s(shape)
    if BRep_Tool.Degenerated_s(shape):
        return query.centroid(shape)
    c = BRepAdaptor_Curve(shape)
    return c.Value((c.FirstParameter() + c.LastParameter()) / 2)


def _edge_points(edge) -> list:
    """Tre punti interni a uno spigolo; nessuno se è degenere, come il polo di una sfera."""
    if BRep_Tool.Degenerated_s(edge):
        return []
    c = BRepAdaptor_Curve(edge)
    a, b = c.FirstParameter(), c.LastParameter()
    return [c.Value(a + t * (b - a)) for t in (0.2, 0.5, 0.8)]


def _face_points(face) -> list:
    """Al più una ventina di punti interni a una faccia.

    La griglia si infittisce finché ne cade dentro qualcuno: una faccia stretta
    o forata può evitare del tutto una griglia rada.
    """
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    good = []
    for n in (5, 9, 25, 61):
        t = [(k + 0.5) / n for k in range(n)]
        uv = [(u0 + a * (u1 - u0), v0 + b * (v1 - v0)) for a in t for b in t]
        good = [p for p in uv if BRepClass_FaceClassifier(face, gp_Pnt2d(*p), 1e-9).State() == TopAbs_IN]
        if len(good) >= 4:
            break
    surface = BRepAdaptor_Surface(face)
    return [surface.Value(*p) for p in good[::max(1, len(good) // 20)]]
