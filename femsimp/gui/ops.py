"""Operazioni di modellazione sui solidi.

Ogni funzione riceve shape OCCT e ne restituisce di nuove, senza modificare gli
argomenti. Se l'operazione non riesce o produce un solido non valido solleva
OpError con un messaggio da mostrare all'utente: il documento resta com'era.
"""
from __future__ import annotations

import math

from OCP.BRepAlgoAPI import (BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Defeaturing,
                             BRepAlgoAPI_Fuse, BRepAlgoAPI_Section, BRepAlgoAPI_Splitter)
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
from OCP.BRepPrimAPI import (BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder,
                             BRepPrimAPI_MakePrism, BRepPrimAPI_MakeSphere)
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Intersection, GeomAbs_Plane, GeomAbs_Sphere
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec

from .. import beams, defeature, midsurface as ms, thinwalls
from ..assembly import solids, touching_pairs
from ..recognize import Feature, tangent_edges
from ..topo import Adjacency, count
from . import query


class OpError(RuntimeError):
    """Operazione geometrica non riuscita, con un messaggio per l'utente."""


def _finish(shape: TopoDS_Shape, what: str) -> TopoDS_Shape:
    """Controlla il risultato e toglie i compound che contengono un solo solido."""
    if shape is None or shape.IsNull():
        raise OpError(f"{what}: nessun risultato.")
    sol = solids(shape)
    if not sol or query.volume(shape) < 1e-9:
        raise OpError(f"{what}: il risultato è vuoto.")
    if not BRepCheck_Analyzer(shape).IsValid():
        raise OpError(f"{what}: il risultato non è un solido valido.")
    return sol[0] if len(sol) == 1 else shape


def _unify(shape: TopoDS_Shape, source: TopoDS_Shape | None = None) -> TopoDS_Shape:
    """Unisce le facce complanari, ma solo se il risultato resta valido.

    Le divisioni di facce e lati già presenti in `source`, il corpo prima
    dell'operazione, si conservano: le ha volute l'utente con Dividi.

    Accanto a raccordi tangenti ShapeUpgrade può produrre un solido non valido:
    in quel caso si tiene la geometria con gli spigoli in più, che è corretta.
    """
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    for s in _divisions(source) if source is not None else ():
        u.KeepShape(s)
    u.Build()
    out = u.Shape()
    return out if BRepCheck_Analyzer(out).IsValid() else shape


def _divisions(shape) -> list[TopoDS_Shape]:
    """Spigoli che dividono una faccia e vertici che dividono un lato: quelli che unify farebbe sparire.

    Il confronto è sulla posizione, perché unify ricrea anche vertici e spigoli
    che restano. Il pezzo di un lato diviso sta ancora su un bordo: lì conta
    solo il vertice. Tenendo il pezzo, una faccia tirata non si fonderebbe più
    con quelle accanto.
    """
    clean, out = defeature.unify(shape), []
    for kind in (TopAbs_EDGE, TopAbs_VERTEX):
        old, new = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, kind, old)
        TopExp.MapShapes_s(clean, kind, new)
        gone = [s for s in map(old.FindKey, range(1, old.Size() + 1)) if not new.Contains(s)]
        if gone and new.Size():
            kept = _group([new.FindKey(i) for i in range(1, new.Size() + 1)])
            out += [s for s in gone if BRepExtrema_DistShapeShape(
                _middle(s) if kind == TopAbs_EDGE else s, kept).Value() > 1e-5]
    return out


def _middle(edge):
    """Vertice a metà di uno spigolo."""
    c = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
    return BRepBuilderAPI_MakeVertex(c.Value((c.FirstParameter() + c.LastParameter()) / 2)).Vertex()


def _guard(what: str, fn):
    """Esegue `fn` e trasforma le eccezioni di OCCT in OpError."""
    try:
        return _finish(fn(), what)
    except OpError:
        raise
    except Exception as e:   # OCP espone le Standard_Failure come eccezioni generiche
        raise OpError(f"{what}: operazione non riuscita con questi valori.") from e


# ------------------------------------------------------------- primitive

def _positive(**values) -> None:
    """Solleva OpError se una dimensione non è maggiore di zero."""
    for name, v in values.items():
        if v <= 0:
            raise OpError(f"Il valore di {name} deve essere maggiore di zero.")


def box(lx: float, ly: float, lz: float, at=(0, 0, 0)) -> TopoDS_Shape:
    """Parallelepipedo con la base centrata in `at`."""
    _positive(lunghezza=lx, larghezza=ly, altezza=lz)
    return BRepPrimAPI_MakeBox(gp_Pnt(at[0] - lx / 2, at[1] - ly / 2, at[2]), lx, ly, lz).Solid()


def cylinder(d: float, h: float, at=(0, 0, 0)) -> TopoDS_Shape:
    """Cilindro verticale di diametro `d` con la base centrata in `at`."""
    _positive(diametro=d, altezza=h)
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*at), gp_Dir(0, 0, 1)), d / 2, h).Solid()


def cone(d1: float, d2: float, h: float, at=(0, 0, 0)) -> TopoDS_Shape:
    """Tronco di cono verticale; `d2` = 0 dà un cono a punta."""
    _positive(altezza=h)
    if d1 < 0 or d2 < 0 or abs(d1 - d2) < 1e-9:
        raise OpError("Per il cono servono due diametri diversi e non negativi.")
    return BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(*at), gp_Dir(0, 0, 1)), d1 / 2, d2 / 2, h).Solid()


def sphere(d: float, at=(0, 0, 0)) -> TopoDS_Shape:
    """Sfera di diametro `d` centrata in `at`."""
    _positive(diametro=d)
    return BRepPrimAPI_MakeSphere(gp_Pnt(*at), d / 2).Solid()


# ------------------------------------------------------------------ Tira

def prism(face, distance: float) -> TopoDS_Shape:
    """Estrusione di una faccia piana lungo la sua normale uscente."""
    if abs(distance) < 1e-6:
        raise OpError("Tira: la distanza è zero.")
    if query.surface(face)["type"] != "Piano":
        raise OpError("Tira: l'estrusione richiede una faccia piana.")
    n = gp_Vec(query.center_normal(face)[1])
    return BRepPrimAPI_MakePrism(face, n.Multiplied(distance)).Shape()


def pull_face(shape, face, distance: float, mode: str = "auto") -> TopoDS_Shape:
    """Tira una faccia.

    Faccia piana: `mode` "auto" aggiunge materiale verso l'esterno e ne toglie
    verso l'interno; "add" e "cut" forzano l'operazione; "new" restituisce la
    sola estrusione, da usare come corpo separato.

    Faccia cilindrica: offset della faccia. Distanza positiva = più materiale,
    quindi un albero cresce e un foro si stringe.
    """
    kind = query.surface(face)["type"]
    if kind == "Cilindro":
        if mode != "auto":
            raise OpError("Tira: su una faccia cilindrica è disponibile solo la modalità automatica.")
        return _offset_face(shape, face, distance)
    p = prism(face, distance)
    if mode == "new":
        return _finish(p, "Tira")
    add = mode == "add" or (mode == "auto" and distance > 0)
    algo = BRepAlgoAPI_Fuse if add else BRepAlgoAPI_Cut
    # unify elimina gli spigoli lasciati tra l'estrusione e le facce laterali.
    return _guard("Tira", lambda: _unify(algo(shape, p).Shape(), shape))


def region_targets(face, distance: float, mode: str, shapes: list) -> tuple[str, list[int]]:
    """Cosa fa l'estrusione di una regione di schizzo: ("new", "add" o "cut", solidi interessati).

    In automatico, se la regione poggia su un solido, tirando verso l'esterno si
    aggiunge materiale e tirando verso l'interno se ne toglie; altrimenti nasce
    un corpo nuovo. `shapes` sono i solidi visibili.
    """
    if mode == "new" or abs(distance) < 1e-6:
        return "new", []
    n = gp_Vec(query.center_normal(face)[1]).Multiplied(math.copysign(1.0, distance))
    size = query.bbox(face)
    near = [k for k, s in enumerate(shapes) if _boxes_touch(query.bbox(prism(face, distance)), query.bbox(s))]

    def contact(step: float) -> dict:
        """Area della regione, spostata di `step`, che cade dentro ogni solido."""
        f = translate(face, *(c * step for c in (n.X(), n.Y(), n.Z())))
        areas = {k: query.area(BRepAlgoAPI_Common(f, shapes[k]).Shape()) for k in near}
        return {k: a for k, a in areas.items() if a > 1e-6 * query.area(face)}

    step = min(1e-2, 1e-3 * math.dist(size[:3], size[3:]), abs(distance) / 2)
    if mode == "auto":
        behind, ahead = contact(-step), contact(step)
        # Una regione a cavallo del bordo tocca da un lato solo: vince l'area maggiore.
        mode = "new" if not behind and not ahead else \
            "cut" if sum(ahead.values()) >= sum(behind.values()) else "add"
        if mode == "add":
            return mode, [max(behind, key=behind.get)]
    elif mode == "add":
        behind = contact(-step) or contact(step)
        if not behind:
            raise OpError("Tira: la regione non tocca nessun solido a cui aggiungere materiale.")
        return mode, [max(behind, key=behind.get)]
    if mode == "new":
        return mode, []
    solid = prism(face, distance)
    hit = [k for k in near if query.volume(BRepAlgoAPI_Common(shapes[k], solid).Shape()) > 1e-9]
    if not hit:
        raise OpError("Tira: l'estrusione non incontra nessun solido da tagliare.")
    return mode, hit


def _boxes_touch(a: tuple, b: tuple, gap: float = 1e-3) -> bool:
    """True se due ingombri si toccano o si sovrappongono."""
    return all(a[i] <= b[i + 3] + gap and b[i] <= a[i + 3] + gap for i in range(3))


def _offset_face(shape, face, distance: float) -> TopoDS_Shape:
    """Sposta una sola faccia lungo la normale, estendendo quelle vicine."""
    if abs(distance) < 1e-6:
        raise OpError("Tira: la distanza è zero.")
    s = query.surface(face)
    if s["radius"] + (-distance if s["concave"] else distance) <= 1e-6:
        raise OpError("Tira: con questa distanza il raggio si annulla. Per togliere un foro usa Riempi.")
    # Su una faccia tangente alle vicine OCCT propaga l'offset a tutto il solido:
    # il risultato sarebbe valido ma sbagliato, quindi ci si ferma prima.
    adj = Adjacency(shape)
    if not adj.index(face):
        raise OpError("Tira: le facce cilindriche vanno tirate una alla volta.")
    if tangent_edges(adj, adj.index(face), 3.0):
        raise OpError("Tira: la faccia è tangente a quelle vicine (raccordo). Usa Riempi per toglierla.")

    def run():
        """Offset nullo su tutto il solido tranne che sulla faccia scelta."""
        mk = BRepOffset_MakeOffset()
        mk.Initialize(shape, 0.0, 1e-5, BRepOffset_Skin, False, False, GeomAbs_Intersection, False, False)
        mk.SetOffsetOnFace(face, distance)
        mk.MakeOffsetShape()
        if not mk.IsDone():
            raise OpError("Tira: offset della faccia non riuscito.")
        res = mk.Shape()
        # L'algoritmo può restituire lo shell: heal lo richiude in un solido.
        if not solids(res):
            from ..heal import heal
            res = heal(res)
        return res
    return _guard("Tira", run)


def round_edges(shape, edges, radius: float) -> TopoDS_Shape:
    """Raccorda gli spigoli con raggio costante."""
    _positive(raggio=radius)

    def run():
        """Costruisce il raccordo su tutti gli spigoli insieme."""
        mk = BRepFilletAPI_MakeFillet(shape)
        for e in edges:
            mk.Add(radius, e)
        return mk.Shape()
    return _guard("Raccordo", run)


def chamfer_edges(shape, edges, distance: float) -> TopoDS_Shape:
    """Smussa gli spigoli con distanza uguale sulle due facce."""
    _positive(distanza=distance)

    def run():
        """Costruisce lo smusso su tutti gli spigoli insieme."""
        mk = BRepFilletAPI_MakeChamfer(shape)
        for e in edges:
            mk.Add(distance, e)
        return mk.Shape()
    return _guard("Smusso", run)


# -------------------------------------------------- Riempi, Combina, Dividi

def fill(shape, face_indices) -> TopoDS_Shape:
    """Rimuove le facce indicate e richiude il solido (strumento Riempi).

    Usa femsimp.defeature, lo stesso motore della riga di comando. Le facce
    vicine che tornano complanari vengono riunite.
    """
    feat = Feature("manual", sorted(face_indices), 0.0)
    out = defeature.remove_features(shape, [feat])
    if feat.status != "removed":
        raise OpError("Riempi: OCCT non riesce a richiudere il solido senza queste facce.")
    return _guard("Riempi", lambda: _unify(out, shape))


def _tracked_defeature(shape, faces, max_change: float):
    """Toglie `faces` e restituisce (shape nuova, funzione che ritrova le altre facce).

    Restituisce None se OCCT fallisce, se una faccia è ancora presente, se il
    solido non è valido o se il volume cambia più di `max_change`.
    """
    lst = TopTools_ListOfShape()
    for f in faces:
        lst.Append(f)
    algo = BRepAlgoAPI_Defeaturing()
    algo.SetShape(shape)
    algo.AddFacesToRemove(lst)
    algo.SetToFillHistory(True)      # serve per seguire le facce non ancora tolte
    try:
        algo.Build()
        if not algo.IsDone():
            return None
        out = _finish(algo.Shape(), "Facce piccole")
    except Exception:                # OpError oppure Standard_Failure di OCCT
        return None
    adj = Adjacency(out)

    def follow(face):
        """Faccia corrispondente nel risultato, None se non c'è più."""
        if adj.index(face):
            return face
        changed = list(algo.Modified(face))
        return changed[0] if changed and adj.index(changed[0]) else None

    if any(follow(f) is not None for f in faces):
        return None
    if abs(query.volume(out) - query.volume(shape)) > max_change:
        return None
    return out, follow


def remove_small_faces(shape, face_indices) -> tuple[TopoDS_Shape, int, list[int]]:
    """Elimina facce piccole estendendo le vicine (comando Facce piccole).

    Restituisce (shape nuova, numero di facce eliminate, indici nella shape
    nuova di quelle rimaste). Le facce vicine tra loro formano un gruppo: una
    piccola sporgenza, per esempio, si toglie solo tutta insieme. L'ordine è:
    tutte le facce, poi un gruppo alla volta, poi una faccia alla volta.

    Controllo sul volume: togliere facce di area totale A può spostare al
    massimo un volume dell'ordine di A^1,5. Una variazione maggiore vuol dire
    che OCCT ha esteso le vicine troppo lontano, e il risultato si scarta.
    """
    adj = Adjacency(shape)
    todo, groups = set(face_indices), []
    while todo:
        group, front = [], [todo.pop()]
        while front:
            i = front.pop()
            group.append(i)
            near = adj.neighbours(i) & todo
            todo -= near
            front += near
        groups.append([adj.face(i) for i in sorted(group)])
    limit = lambda fs: sum(query.area(f) for f in fs) ** 1.5 + 1e-9
    total = sum(map(len, groups))

    current = shape
    done = _tracked_defeature(current, [f for g in groups for f in g], sum(map(limit, groups)))
    if done:
        current, left = done[0], []
    else:
        left = groups
        for split_groups in (False, True):
            queue = [[f] for g in left for f in g] if split_groups else left
            left = []
            while queue:
                g = queue.pop(0)
                done = _tracked_defeature(current, g, limit(g))
                if not done:
                    left.append(g)
                    continue
                current, follow = done
                # Le altre facce possono essere cambiate o sparite insieme a queste.
                queue, left = ([[n for f in h if (n := follow(f)) is not None] for h in part]
                               for part in (queue, left))
                queue, left = [h for h in queue if h], [h for h in left if h]

    # Unione finale: riassorbe anche i frammenti complanari non rimossi prima.
    up = ShapeUpgrade_UnifySameDomain(current, True, True, False)
    up.Build()
    out, rest = up.Shape(), []
    if BRepCheck_Analyzer(out).IsValid():
        adj = Adjacency(out)
        for f in (f for g in left for f in g):
            changed = list(up.History().Modified(f))
            new = changed[0] if changed else f
            # Se è confluita in una faccia più grande non è più una faccia piccola.
            if adj.index(new) and query.area(new) <= 1.01 * query.area(f):
                rest.append(adj.index(new))
    else:
        out, adj = current, Adjacency(current)
        rest = [adj.index(f) for g in left for f in g]
    if len(rest) == total:
        raise OpError("Facce piccole: OCCT non riesce a richiudere il solido senza queste facce.")
    return _finish(out, "Facce piccole"), total - len(rest), rest


def touching_groups(shapes) -> list[list[int]]:
    """Raggruppa le shape collegate da contatti: elenchi di posizioni in `shapes`."""
    items = [(k, s) for k, shape in enumerate(shapes) for s in solids(shape)]
    root = list(range(len(shapes)))
    if len(items) > 1:
        from .files import compound
        for i, j in touching_pairs(compound([s for _, s in items])):
            a, b = root[items[i][0]], root[items[j][0]]
            root = [a if r == b else r for r in root]
    return [[k for k, r in enumerate(root) if r == g] for g in dict.fromkeys(root)]


def decompose(shape, face_indices, do_split: bool = True) -> tuple[list[TopoDS_Shape], int, int]:
    """Pulisce un solido e lo divide nei suoi elementi (vedi femsimp.thinwalls).

    `face_indices` sono i raccordi e i cordoni da togliere. Restituisce
    (elementi, facce tolte, facce rimaste). Se la pulizia non riesce si divide
    comunque: senza raccordi in mezzo il risultato è lo stesso.
    """
    removed, left = 0, len(face_indices)
    if face_indices:
        try:
            shape, removed, rest = remove_small_faces(shape, face_indices)
            left = len(rest)
        except OpError:
            pass
    if not do_split:
        return [shape], removed, left
    try:
        return thinwalls.split(shape), removed, left
    except thinwalls.SplitError as e:
        raise OpError(str(e)) from e
    except Exception as e:           # Standard_Failure di OCCT
        raise OpError("Scomponi: operazione non riuscita su questo corpo.") from e


def midsurface(parts, position: str, extend: bool, trim: bool) -> list[ms.Sheet]:
    """Superfici medie di uno o più solidi: `parts` è [(shape, coppie)]."""
    try:
        return ms.extract_many(parts, position, extend, trim)
    except ms.MidsurfaceError as e:
        raise OpError(str(e)) from e
    except Exception as e:           # Standard_Failure di OCCT
        raise OpError("Superficie media: operazione non riuscita su questo corpo.") from e


def extract_beam(shape, slenderness: float, max_gap: float) -> beams.Beam:
    """Trave ricavata da un solido (vedi femsimp.beams); OpError con il motivo se non lo è."""
    try:
        return beams.extract(shape, slenderness, max_gap)
    except beams.BeamError as e:
        raise OpError(str(e)) from e
    except Exception as e:           # Standard_Failure di OCCT
        raise OpError("analisi non riuscita su questo corpo") from e


def combine(target, tools, op: str) -> TopoDS_Shape:
    """Booleana tra solidi: op = "unite", "subtract" o "intersect"."""
    algo = {"unite": BRepAlgoAPI_Fuse, "subtract": BRepAlgoAPI_Cut,
            "intersect": BRepAlgoAPI_Common}[op]

    def run():
        """Applica l'operazione un corpo alla volta."""
        out = target
        for t in tools:
            out = algo(out, t).Shape()
        return _unify(out, target)
    return _guard("Combina", run)


def _reach(shape, origin: gp_Pnt | None = None) -> float:
    """Mezza misura di una superficie di taglio che copra il corpo, ovunque stia l'origine."""
    b = query.bbox(shape)
    o = (origin.X(), origin.Y(), origin.Z()) if origin else b[:3]
    return 2 * (math.dist(b[:3], b[3:]) + max(math.dist(o, b[:3]), math.dist(o, b[3:])))


def cutting_plane(shape, origin: gp_Pnt, normal: gp_Dir):
    """Piano di taglio abbastanza grande per il corpo."""
    r = _reach(shape, origin)
    return BRepBuilderAPI_MakeFace(gp_Pln(origin, normal), -r, r, -r, r).Face()


def extended(face, shape):
    """Prolunga una faccia fino ad attraversare tutto il corpo.

    Vale per piani, cilindri, coni e sfere. Le altre superfici non hanno un
    prolungamento univoco e restano come sono.
    """
    ad = BRepAdaptor_Surface(face)
    kind = ad.GetType()
    if kind == GeomAbs_Plane:
        return cutting_plane(shape, query.center_normal(face)[0], ad.Plane().Axis().Direction())
    if kind == GeomAbs_Cylinder:
        c = ad.Cylinder()
        r = _reach(shape, c.Location())
        return BRepBuilderAPI_MakeFace(c, 0, 2 * math.pi, -r, r).Face()
    if kind == GeomAbs_Cone:
        c = ad.Cone()
        r, slope = _reach(shape, c.Location()), math.sin(c.SemiAngle())
        # Ci si ferma al vertice: oltre comincia l'altra falda.
        apex = -c.RefRadius() / slope
        lo, hi = (apex, r) if slope > 0 else (-r, apex)
        return BRepBuilderAPI_MakeFace(c, 0, 2 * math.pi, lo, hi).Face()
    if kind == GeomAbs_Sphere:
        return BRepBuilderAPI_MakeFace(ad.Sphere()).Face()
    return face


def curtain(curves, normal: gp_Dir, shape) -> TopoDS_Shape:
    """Pareti che si ottengono estrudendo le curve di uno schizzo dalle due parti del suo piano."""
    v = gp_Vec(normal).Multiplied(_reach(shape, query.centroid(curves)))
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(curves, TopAbs_EDGE, m)
    walls = [BRepPrimAPI_MakePrism(translate(m.FindKey(i), -v.X(), -v.Y(), -v.Z()), v.Multiplied(2)).Shape()
             for i in range(1, m.Size() + 1)]
    return _group(walls)


def around(cutter, shape) -> TopoDS_Shape:
    """Parte di una superficie di taglio vicina al corpo, per l'anteprima."""
    b = query.bbox(shape)
    m = 0.15 * math.dist(b[:3], b[3:])
    zone = BRepPrimAPI_MakeBox(gp_Pnt(*(c - m for c in b[:3])), gp_Pnt(*(c + m for c in b[3:]))).Shape()
    return BRepAlgoAPI_Common(cutter, zone).Shape()


def _group(items) -> TopoDS_Shape:
    """Compound con le shape date; una sola resta com'è."""
    if len(items) == 1:
        return items[0]
    out, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(out)
    for s in items:
        builder.Add(out, s)
    return out


def _cut_up(shape, tools) -> TopoDS_Shape:
    """Divide `shape` lungo gli utensili, senza togliere materiale."""
    args, cutters = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(shape)
    for t in tools:
        cutters.Append(t)
    sp = BRepAlgoAPI_Splitter()
    sp.SetArguments(args)
    sp.SetTools(cutters)
    sp.Build()
    if not sp.IsDone():
        raise OpError("Dividi: operazione non riuscita con questo taglio.")
    return sp.Shape()


def split(shape, origin: gp_Pnt, normal: gp_Dir) -> list[TopoDS_Shape]:
    """Divide un corpo con un piano. Restituisce i pezzi (almeno due)."""
    return split_body(shape, cutting_plane(shape, origin, normal))


def split_body(shape, tool) -> list[TopoDS_Shape]:
    """Divide un corpo, solido o superficie, lungo una superficie. Restituisce i pezzi (almeno due)."""
    out, solid = _cut_up(shape, [tool]), bool(solids(shape))
    parts = solids(out) if solid else _patches(out, tool)
    if len(parts) < 2:
        raise OpError("Dividi: il taglio non separa il corpo. La superficie deve attraversarlo tutto.")
    size = query.volume if solid else query.area
    if abs(sum(map(size, parts)) - size(shape)) > 1e-5 * size(shape) or not all(map(query.is_valid, parts)):
        raise OpError("Dividi: il risultato non è valido con questo taglio.")
    return parts


def _patches(shape, tool) -> list[TopoDS_Shape]:
    """Gruppi di facce collegate, contando come separate quelle che si toccano solo lungo il taglio."""
    adj = Adjacency(shape)
    group = {i: {i} for i in range(1, adj.face_index.Size() + 1)}
    for k in range(1, adj.edge_faces.Extent() + 1):
        near = {adj.index(f) for f in adj.edge_faces.FindFromIndex(k)}
        if len(near) < 2 or BRepExtrema_DistShapeShape(_middle(adj.edge_faces.FindKey(k)), tool).Value() < 1e-5:
            continue
        joined = set().union(*(group[i] for i in near))
        for i in joined:
            group[i] = joined
    unique = {id(g): g for g in group.values()}.values()
    return [_group([adj.face(i) for i in sorted(g)]) for g in unique]


def split_faces(shape, indices, tool) -> TopoDS_Shape:
    """Divide le facce indicate dove incontrano `tool`. Il volume non cambia e le altre facce restano intere."""
    adj, lines = Adjacency(shape), []
    for i in indices:
        s = BRepAlgoAPI_Section(adj.face(i), tool)
        m = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(s.Shape(), TopAbs_EDGE, m)
        lines += [m.FindKey(k) for k in range(1, m.Size() + 1)]
    if not lines:
        raise OpError("Dividi: il taglio non attraversa le facce scelte.")
    # Come utensili si usano solo le linee sulle facce: la superficie intera taglierebbe tutto il corpo.
    out = _cut_up(shape, lines)
    return _same_size(shape, out, count(out, TopAbs_FACE) - count(shape, TopAbs_FACE),
                      "Dividi: la linea di taglio deve attraversare la faccia da bordo a bordo, o essere chiusa.")


def edge_points(edge, mode: str, value: float, flip: bool = False) -> list[gp_Pnt]:
    """Punti che dividono uno spigolo.

    `mode`: "parts" = `value` parti uguali, "ratio" = percentuale della
    lunghezza, "length" = distanza in mm. `flip` misura dall'altro estremo.
    """
    c, total = BRepAdaptor_Curve(edge), query.length(edge)
    at = [total * k / int(value) for k in range(1, int(value))] if mode == "parts" else \
        [total * value / 100 if mode == "ratio" else value]
    if any(not 1e-4 < d < total - 1e-4 for d in at):
        raise OpError("Dividi: il punto deve stare tra i due estremi del lato.")
    return [c.Value(GCPnts_AbscissaPoint(c, total - d if flip else d, c.FirstParameter()).Parameter()) for d in at]


def split_edges(shape, points) -> TopoDS_Shape:
    """Aggiunge un vertice in ognuno dei punti dati, che devono stare su uno spigolo."""
    out = _cut_up(shape, [BRepBuilderAPI_MakeVertex(p).Vertex() for p in points])
    return _same_size(shape, out, count(out, TopAbs_EDGE) - count(shape, TopAbs_EDGE),
                      "Dividi: il lato non è stato diviso.")


def _same_size(old, new, added: int, message: str) -> TopoDS_Shape:
    """Controlla che la divisione abbia aggiunto elementi senza alterare la forma."""
    if added < 1:
        raise OpError(message)
    parts = solids(new)
    if len(parts) != len(solids(old)) or not query.is_valid(new) \
            or abs(query.area(new) - query.area(old)) > 1e-5 * query.area(old):
        raise OpError("Dividi: il risultato non è valido con questo taglio.")
    return parts[0] if len(parts) == 1 else new


# ----------------------------------------------------- Svuota, Specchio, Serie

def shell(shape, open_faces, thickness: float) -> TopoDS_Shape:
    """Svuota un solido lasciando pareti spesse `thickness` verso l'interno."""
    _positive(spessore=thickness)
    if not open_faces:
        raise OpError("Svuota: seleziona almeno una faccia da aprire.")

    def run():
        """Offset verso l'interno (segno negativo) con giunti a spigolo vivo."""
        lst = TopTools_ListOfShape()
        for f in open_faces:
            lst.Append(f)
        mk = BRepOffsetAPI_MakeThickSolid()
        mk.MakeThickSolidByJoin(shape, lst, -thickness, 1e-3, BRepOffset_Skin, False, False,
                                GeomAbs_Intersection)
        return mk.Shape()
    return _guard("Svuota", run)


def transform(shape, trsf: gp_Trsf) -> TopoDS_Shape:
    """Applica una trasformazione alla geometria (copia, non sola posizione)."""
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def translate(shape, dx: float, dy: float, dz: float) -> TopoDS_Shape:
    """Trasla la shape."""
    return transform(shape, translation(dx, dy, dz))


def translation(dx: float, dy: float, dz: float) -> gp_Trsf:
    """Trasformazione di sola traslazione."""
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(dx, dy, dz))
    return t


def reflection(origin: gp_Pnt, normal: gp_Dir) -> gp_Trsf:
    """Trasformazione speculare rispetto a un piano."""
    t = gp_Trsf()
    t.SetMirror(gp_Ax2(origin, normal))
    return t


def mirror(shape, origin: gp_Pnt, normal: gp_Dir) -> TopoDS_Shape:
    """Copia speculare rispetto a un piano."""
    return _guard("Specchio", lambda: transform(shape, reflection(origin, normal)))


# ------------------------------------------------------- facce e spigoli vicini

def tangent_chain(topo, edge_index: int, tol_deg: float = 3.0) -> list[int]:
    """Spigoli collegati a quello dato in modo tangente (serve al doppio clic).

    Si parte dallo spigolo e si aggiungono quelli che toccano un estremo con la
    stessa direzione, finché la catena non cresce più.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopExp import TopExp

    ends = {}      # indice vertice -> [(indice spigolo, tangente)]
    for i in range(1, topo.count("edge") + 1):
        e = topo.sub("edge", i)
        if query.curve(e)["type"] == "Degenere":
            continue
        c = BRepAdaptor_Curve(e)
        for v, u in ((TopExp.FirstVertex_s(e), c.FirstParameter()),
                     (TopExp.LastVertex_s(e), c.LastParameter())):
            if v.IsNull():
                continue
            p, t = gp_Pnt(), gp_Vec()
            c.D1(u, p, t)
            if t.Magnitude() > 1e-9:
                ends.setdefault(topo.index("vertex", v), []).append((i, t))
    found, todo = {edge_index}, [edge_index]
    limit = math.radians(tol_deg)
    while todo:
        cur = todo.pop()
        for items in ends.values():
            for i, t in items:
                if i != cur:
                    continue
                for j, w in items:
                    a = t.Angle(w)
                    if j not in found and min(a, math.pi - a) < limit:
                        found.add(j)
                        todo.append(j)
    return sorted(found)


def neighbours(topo, face_index: int) -> set[int]:
    """Facce che confinano con quella data."""
    adj: Adjacency = topo.adj
    return adj.neighbours(face_index)


def checked(shape, what: str) -> TopoDS_Shape:
    """Controllo di validità pubblico, per risultati calcolati da altri moduli."""
    return _guard(what, lambda: shape)
