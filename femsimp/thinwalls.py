"""Scomposizione di solidi complessi in elementi a parete sottile.

Un profilo IPE, una trave saldata o una piastra nervata arrivano spesso come un
solido unico. Qui si preparano per le superfici medie in due passi:

    1. find_blends   trova raccordi e cordoni di saldatura tra le pareti
    2. split         divide il solido in anime, ali, nervature e tubi

Le pieghe delle lamiere non si toccano: sono pareti curve, non raccordi, e un
profilo piegato resta un elemento solo.

La rimozione delle facce trovate al passo 1 spetta a chi chiama.
"""
from __future__ import annotations

import math

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse, BRepAlgoAPI_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_SHELL, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Solid
from OCP.gp import gp_Pnt, gp_Vec

from . import midsurface as ms
from .assembly import solids
from .defeature import unify
from .midsurface import EPS
from .recognize import edge_mid_point, face_center_uv, face_normal, find_fillets, normal_at_point
from .topo import Adjacency


class SplitError(RuntimeError):
    """Scomposizione non riuscita, con un messaggio per l'utente."""


def _volume(shape) -> float:
    """Volume in valore assoluto."""
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return abs(p.Mass())


def _surface_key(face) -> tuple | None:
    """Identità della superficie (piano o cilindro), con il verso uscente.

    Due facce con la stessa chiave sono parti della stessa parete, interrotta
    da un altro elemento. None per gli altri tipi di superficie.
    """
    plane = ms._plane_key(face)
    if plane:
        return plane
    ad = BRepAdaptor_Surface(face)
    if ad.GetType() != GeomAbs_Cylinder:
        return None
    cyl = ad.Cylinder()
    d, o = gp_Vec(cyl.Axis().Direction()), gp_Vec(gp_Pnt(), cyl.Location())
    # L'asse ha due versi possibili: si sceglie sempre lo stesso.
    if next(x for x in (d.X(), d.Y(), d.Z()) if abs(x) > 1e-6) < 0:
        d.Reverse()
    foot = o - d.Multiplied(o.Dot(d))       # punto dell'asse più vicino all'origine
    u, v, _ = face_center_uv(face)
    p, n = face_normal(face, u, v)
    radial = gp_Vec(cyl.Location(), p)
    outer = radial.Dot(gp_Vec(n)) > 0
    return ("cil", outer, *(round(x, 3) + 0.0 for x in (
        cyl.Radius(), d.X(), d.Y(), d.Z(), foot.X(), foot.Y(), foot.Z())))


# ======================================================================
# Raccordi e cordoni
# ======================================================================

def _concave(material: ms.Material, f, g, e, step: float) -> list | None:
    """Direzioni in cui `f` e `g` proseguono nel materiale oltre lo spigolo `e`.

    None se lo spigolo non è concavo o se le due facce sono tangenti.
    """
    c, p, t = BRepAdaptor_Curve(e), gp_Pnt(), gp_Vec()
    c.D1((c.FirstParameter() + c.LastParameter()) / 2, p, t)
    n, m = normal_at_point(f, p), normal_at_point(g, p)
    if n is None or m is None or n.Angle(m) < math.radians(5):
        return None
    out = [ms._outward(x, p, t, step) for x in (f, g)]
    if None in out or not all(material.inside(p.Translated(d.Multiplied(step))) for d in out):
        return None
    return out


def _find_welds(shape, adj: Adjacency, max_size: float, exclude: set[int]) -> list[int]:
    """Facce piane dei cordoni d'angolo: strisce oblique tra due pareti.

    Una faccia è un cordone se ha due spigoli concavi con due pareti diverse e
    la sua larghezza non supera quella di un cordone con lato `max_size`.
    """
    out, material = [], ms.Material([shape])
    for i in range(1, adj.face_index.Size() + 1):
        f = adj.face(i)
        if i in exclude or BRepAdaptor_Surface(f).GetType() != GeomAbs_Plane:
            continue
        width = ms._width(f)
        if width > max_size * math.sqrt(2) + EPS:
            continue
        sides = []
        for k, e in adj.edges_of(f):
            near = [j for j in adj.faces_of_edge(k) if j != i]
            # Solo spigoli lunghi quanto la striscia: le estremità non contano.
            c = BRepAdaptor_Curve(e)
            span = c.Value(c.FirstParameter()).Distance(c.Value(c.LastParameter()))
            if len(near) == 1 and span > width + EPS and _concave(material, f, adj.face(near[0]), e, 0.02 * width):
                sides.append(normal_at_point(adj.face(near[0]), edge_mid_point(e)))
        if len(sides) == 2 and sides[0].Angle(sides[1]) > math.radians(20) \
                and not sides[0].IsOpposite(sides[1], math.radians(20)):
            out.append(i)
    return out


def find_blends(shape: TopoDS_Shape, max_radius: float, max_weld: float = 0.0) -> tuple[list[int], list[int]]:
    """Indici delle facce da togliere: (raccordi, cordoni di saldatura).

    max_radius   raggio massimo dei raccordi, interni ed esterni; 0 = nessuno
    max_weld     lato massimo dei cordoni a sezione triangolare; 0 = nessuno

    Le facce che appartengono a una parete non si toccano mai: la piega di una
    lamiera ha la forma di un raccordo, ma le sue due facce formano una coppia.
    """
    adj = Adjacency(shape)
    walls = {k for p in ms.thin_pairs(shape, ms.find_pairs(shape)) for k in p.key}
    fillets = [i for f in find_fillets(shape, adj, max_radius, walls) if f.status == "found" for i in f.faces] \
        if max_radius > 0 else []
    welds = _find_welds(shape, adj, max_weld, walls) if max_weld > 0 else []
    return fillets, welds


# ======================================================================
# Scomposizione
# ======================================================================

def _clean_solid(solid) -> TopoDS_Shape:
    """Toglie da un solido le facce rimaste dentro dopo un taglio parziale."""
    b, out, exp = BRep_Builder(), TopoDS_Solid(), TopExp_Explorer(solid, TopAbs_SHELL)
    b.MakeSolid(out)
    while exp.More():
        if BRep_Tool.IsClosed_s(exp.Current()):
            b.Add(out, exp.Current())
        exp.Next()
    return out


def _lengthen(e, material: ms.Material, step: float, covered) -> TopoDS_Shape:
    """Allunga uno spigolo rettilineo dove un terzo elemento copre l'angolo.

    Per esempio un fazzoletto tra ala e anima: il taglio che separa l'anima deve
    passare anche sotto di lui. `covered(punto)` dice se a quell'estremo la
    faccia del taglio è continua anche rispetto al terzo elemento; se invece è
    lei a fermarsi, il taglio non deve proseguire.
    """
    c = BRepAdaptor_Curve(e)
    if not ms._straight(c):
        return e
    ends = [c.Value(c.FirstParameter()), c.Value(c.LastParameter())]
    along = gp_Vec(*ends).Normalized()
    new = []
    for p, d in ((ends[0], along.Reversed()), (ends[1], along)):
        under = covered(ms._spot(p)) and material.inside(p.Translated(d.Multiplied(step)))
        new.append(p.Translated(d.Multiplied(material.leave(p, d, step))) if under else p)
    return e if new[0].IsEqual(ends[0], EPS) and new[1].IsEqual(ends[1], EPS) \
        else BRepBuilderAPI_MakeEdge(*new).Edge()


def _cuts(shape) -> tuple[list, bool]:
    """Strisce con cui tagliare il solido, e se ci sono incroci passanti.

    A ogni spigolo concavo si incontrano due elementi. Uno è quello continuo e
    il taglio segue la sua faccia, separando l'altro. È continuo quello la cui
    faccia ricompare dall'altra parte: l'ala rispetto all'anima. Se ricompaiono
    tutte e due è un incrocio, e si taglia lungo entrambe. Se non ricompare
    nessuna è un angolo, e vince l'elemento più grande.

    Contano solo gli spigoli tra pareti sottili: il fondo di un foro cieco, per
    esempio, è un angolo concavo ma non separa due elementi.
    """
    adj, material = Adjacency(shape), ms.Material([shape])
    count = adj.face_index.Size()
    keys = {i: _surface_key(adj.face(i)) for i in range(1, count + 1)}
    group: dict[tuple, list] = {}
    for i, k in keys.items():
        if k:
            group.setdefault(k, []).append(adj.face(i))
    size = {k: sum(map(ms._area, fs)) for k, fs in group.items()}
    thin = {k for p in ms.thin_pairs(shape, ms.find_pairs(shape)) for k in p.key}
    plans, crossing = [], False
    # Per ogni (punto, faccia): gli spigoli che vi arrivano e se la faccia lì è continua.
    ends: dict[tuple, dict] = {}
    for k in range(1, adj.edge_faces.Size() + 1):
        near = adj.faces_of_edge(k)
        e = TopoDS.Edge_s(adj.edge_faces.FindKey(k))
        if len(near) != 2 or BRep_Tool.Degenerated_s(e) or not any(keys[i] for i in near) \
                or not thin & set(near):
            continue
        c = BRepAdaptor_Curve(e)
        a, b = c.FirstParameter(), c.LastParameter()
        step = min(0.05, 0.01 * c.Value(a).Distance(c.Value((a + b) / 2)))
        if step < 1e-3 or not _concave(material, adj.face(near[0]), adj.face(near[1]), e, step):
            continue
        options = []
        for i in near:
            if not keys[i]:
                continue
            f, reach, through, d0 = adj.face(i), [], False, None
            for s in (0.5, 0.1, 0.9):
                p, t = gp_Pnt(), gp_Vec()
                c.D1(a + (b - a) * s, p, t)
                d = ms._outward(f, p, t, step)
                if d is None or not material.inside(p.Translated(d.Multiplied(step))):
                    continue
                out = material.leave(p, d, step)
                if out:
                    reach.append(out)
                    d0 = d0 or d
                    through |= ms._distance(p.Translated(d.Multiplied(out + step)), group[keys[i]]) < 10 * EPS
            if reach:
                # Uscita obliqua: si abbonda un poco, il taglio nel vuoto non ha effetto.
                far = max(reach) if max(reach) - min(reach) < EPS else 1.1 * max(reach)
                options.append((through, size[keys[i]], i, d0, far))
        if not options:
            continue
        chosen = [o for o in options if o[0]]
        if not chosen:
            if not thin.issuperset(near):
                continue
            chosen = [max(options, key=lambda o: o[1])]
        crossing |= len(chosen) > 1
        wins = {o[2] for o in chosen}
        for u in (a, b):
            for i in near:
                ends.setdefault((ms._spot(c.Value(u)), i), {})[k] = i in wins
        plans += [(k, e, *o[2:]) for o in chosen]
    strips = []
    for k, e, i, d, far in plans:
        f = adj.face(i)
        kind = BRepAdaptor_Surface(f).GetType()
        if kind == GeomAbs_Plane:
            # Solo sui piani: su un cilindro la striscia usa la curva nel piano dei
            # parametri della faccia, che uno spigolo nuovo non avrebbe.
            e = _lengthen(e, material, step=0.01, covered=lambda spot: any(
                on for j, on in ends.get((spot, i), {}).items() if j != k))
        strips += ms._strip(kind, f, e, d, far, {})
    return strips, crossing


def _rejoin(cells: list, shape) -> list:
    """Dopo un incrocio passante riassegna il pezzo centrale a uno dei due elementi.

    Il pezzo centrale sta nello spessore di entrambe le pareti: va con quella di
    area maggiore, che così resta continua, e l'altra resta divisa in due.
    """
    adj, slabs, seen = Adjacency(shape), {}, set()
    for p in ms.thin_pairs(shape, ms.find_pairs(shape)):
        k = ms._plane_key(adj.face(p.top))
        if not k:
            continue
        n, top = gp_Vec(*k[:3]), k[3]
        if next(x for x in k[:3] if abs(x) > 1e-6) < 0:      # verso unico per i due lati
            n, top = n.Reversed(), p.thickness - k[3]
        key = (*(round(x, 3) + 0.0 for x in (n.X(), n.Y(), n.Z(), top)), p.thickness)
        # Una faccia può stare in più coppie: la sua area conta una volta sola.
        slabs[key] = slabs.get(key, 0.0) + (0.0 if p.top in seen else ms._area(adj.face(p.top)))
        seen.add(p.top)

    def within(cell) -> set:
        """Pareti il cui spessore contiene tutto il pezzo."""
        pts, exp = [], TopExp_Explorer(cell, TopAbs_VERTEX)
        while exp.More():
            pts.append(gp_Vec(gp_Pnt(), BRep_Tool.Pnt_s(TopoDS.Vertex_s(exp.Current()))))
            exp.Next()
        return {k for k in slabs if all(k[3] - k[4] - 1e-3 <= q.Dot(gp_Vec(*k[:3])) <= k[3] + 1e-3 for q in pts)}

    where = [within(c) for c in cells]
    # Ogni pezzo centrale sceglie una parete; poi si fondono i vicini della stessa.
    pick = [max(w, key=slabs.get) if len(w) > 1 else next(iter(w), None) for w in where]
    central = {i for i, w in enumerate(where) if len(w) > 1}
    adjacency = Adjacency(ms._compound(cells))
    owner: dict[int, list] = {}
    for i, c in enumerate(cells):
        for f in ms.faces(c):
            owner.setdefault(adjacency.index(f), []).append(i)
    root = list(range(len(cells)))

    def find(i: int) -> int:
        """Capogruppo del pezzo."""
        while root[i] != i:
            i = root[i]
        return i

    for pair in owner.values():
        if len(pair) == 2 and pick[pair[0]] and pick[pair[0]] == pick[pair[1]] and central & set(pair):
            root[find(pair[0])] = find(pair[1])
    merged: dict[int, TopoDS_Shape] = {}
    for i, c in enumerate(cells):
        r = find(i)
        merged[r] = BRepAlgoAPI_Fuse(merged[r], c).Shape() if r in merged else c
    return [s for m in merged.values() for s in solids(m)]


def split(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    """Divide un solido nei suoi elementi; un solo elemento se non c'è niente da dividere.

    I tagli seguono le facce delle pareti continue, quindi ogni elemento è una
    piastra, un tubo o una lamiera piegata. Raccordi e cordoni vanno tolti prima:
    dove restano, le pareti si toccano senza spigolo vivo e non si dividono.

    La somma dei volumi deve restare quella di partenza, altrimenti SplitError.
    """
    strips, crossing = _cuts(shape)
    if not strips:
        return [shape]
    op = BRepAlgoAPI_Splitter()
    op.SetArguments(ms._list([shape]))
    op.SetTools(ms._list(strips))
    op.SetFuzzyValue(EPS / 10)
    op.Build()
    cells = [_clean_solid(s) for s in solids(op.Shape())] if op.IsDone() else []
    if crossing and len(cells) > 1:
        cells = _rejoin(cells, shape)
    out = []
    for c in cells:
        u = unify(c)
        parts = solids(u) if BRepCheck_Analyzer(u).IsValid() else []
        out += parts if len(parts) == 1 else [c]
    total = _volume(shape)
    if not out or abs(sum(map(_volume, out)) - total) > 1e-5 * total \
            or not all(BRepCheck_Analyzer(s).IsValid() for s in out):
        raise SplitError("Scomponi: OCCT non riesce a dividere questo solido.")
    return sorted(out, key=_volume, reverse=True)
