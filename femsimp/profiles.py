"""Nome e costante di torsione di una sezione piana.

Le sezioni arrivano nel piano locale YZ con il baricentro nell'origine (vedi
femsimp.beams). Il nome dà le dimensioni in mm nell'ordine altezza, larghezza,
spessore dell'anima, spessore dell'ala, come nelle tabelle dei profilati.
"""
from __future__ import annotations

import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

# Profilati europei: h, b, tw, tf, r in mm.
STANDARD = {
    "IPE 80": (80, 46, 3.8, 5.2, 5), "IPE 100": (100, 55, 4.1, 5.7, 7), "IPE 120": (120, 64, 4.4, 6.3, 7),
    "IPE 140": (140, 73, 4.7, 6.9, 7), "IPE 160": (160, 82, 5.0, 7.4, 9), "IPE 180": (180, 91, 5.3, 8.0, 9),
    "IPE 200": (200, 100, 5.6, 8.5, 12), "IPE 220": (220, 110, 5.9, 9.2, 12), "IPE 240": (240, 120, 6.2, 9.8, 15),
    "IPE 270": (270, 135, 6.6, 10.2, 15), "IPE 300": (300, 150, 7.1, 10.7, 15), "IPE 330": (330, 160, 7.5, 11.5, 18),
    "IPE 360": (360, 170, 8.0, 12.7, 18), "IPE 400": (400, 180, 8.6, 13.5, 21), "IPE 450": (450, 190, 9.4, 14.6, 21),
    "IPE 500": (500, 200, 10.2, 16.0, 21), "IPE 550": (550, 210, 11.1, 17.2, 24), "IPE 600": (600, 220, 12.0, 19.0, 24),
    "HEA 100": (96, 100, 5.0, 8.0, 12), "HEA 120": (114, 120, 5.0, 8.0, 12), "HEA 140": (133, 140, 5.5, 8.5, 12),
    "HEA 160": (152, 160, 6.0, 9.0, 15), "HEA 180": (171, 180, 6.0, 9.5, 15), "HEA 200": (190, 200, 6.5, 10.0, 18),
    "HEA 220": (210, 220, 7.0, 11.0, 18), "HEA 240": (230, 240, 7.5, 12.0, 21), "HEA 260": (250, 260, 7.5, 12.5, 24),
    "HEA 280": (270, 280, 8.0, 13.0, 24), "HEA 300": (290, 300, 8.5, 14.0, 27),
    "HEB 100": (100, 100, 6.0, 10.0, 12), "HEB 120": (120, 120, 6.5, 11.0, 12), "HEB 140": (140, 140, 7.0, 12.0, 12),
    "HEB 160": (160, 160, 8.0, 13.0, 15), "HEB 180": (180, 180, 8.5, 14.0, 15), "HEB 200": (200, 200, 9.0, 15.0, 18),
    "HEB 220": (220, 220, 9.5, 16.0, 18), "HEB 240": (240, 240, 10.0, 17.0, 21), "HEB 260": (260, 260, 10.0, 17.5, 24),
    "HEB 280": (280, 280, 10.5, 18.0, 24), "HEB 300": (300, 300, 11.0, 19.0, 27),
}


def _curves(shape) -> list:
    """Curve degli spigoli della sezione."""
    out, exp = [], TopExp_Explorer(shape, TopAbs_EDGE)
    while exp.More():
        out.append(BRepAdaptor_Curve(TopoDS.Edge_s(exp.Current())))
        exp.Next()
    return out


def _levels(values, tol: float) -> list[float]:
    """Valori distinti in ordine crescente, uniti entro `tol`."""
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def classify(face, area: float) -> str:
    """Nome del profilo, per esempio "IPE 200", "Tubo Ø60×3" o "L 50×50×5".

    Le quote dei lati dritti danno le dimensioni. Un tipo è accettato solo se la
    sua area teorica coincide con quella vera, a meno di quella dei raccordi.
    """
    curves, holes, exp = _curves(face), -1, TopExp_Explorer(face, TopAbs_WIRE)
    while exp.More():
        holes += 1
        exp.Next()
    arcs = [c.Circle() for c in curves if c.GetType() == GeomAbs_Circle]
    lines = [c for c in curves if c.GetType() == GeomAbs_Line]
    n = lambda *v: "×".join(f"{x:.3f}".rstrip("0").rstrip(".") for x in v)
    if not lines and len(arcs) == len(curves):
        radii = _levels([a.Radius() for a in arcs], 1e-3)
        centered = all(math.hypot(a.Location().Y(), a.Location().Z()) < 1e-3 for a in arcs)
        if centered and holes == 0 and len(radii) == 1:
            return f"Tondo Ø{n(2 * radii[0])}"
        if centered and holes == 1 and len(radii) == 2:
            return f"Tubo Ø{n(2 * radii[1], radii[1] - radii[0])}"
    ys, zs, pts = [], [], []
    for c in lines:
        a, b = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
        pts += [a, b]
        if abs(a.Y() - b.Y()) < 1e-3:
            ys.append(a.Y())
        elif abs(a.Z() - b.Z()) < 1e-3:
            zs.append(a.Z())
    ys, zs = _levels(ys, 1e-2), _levels(zs, 1e-2)
    # Un raccordo di raggio r toglie o aggiunge (1 - pi/4) r².
    spare = sum((1 - math.pi / 4) * a.Radius() ** 2 for a in arcs) + 2e-3 * area
    fits = lambda value: abs(value - area) <= spare
    if len(ys) >= 2 and len(zs) >= 2:
        b, h = ys[-1] - ys[0], zs[-1] - zs[0]
        if holes == 0 and len(ys) == 2 and len(zs) == 2 and fits(b * h):
            return f"Rettangolo {n(h, b)}"
        if holes == 1 and len(ys) == 4 and len(zs) == 4:
            tw, tf = ys[1] - ys[0], zs[1] - zs[0]
            if fits(b * h - (b - 2 * tw) * (h - 2 * tf)):
                return f"Scatolare {n(h, b, tw)}" if abs(tw - tf) < 1e-2 else f"Scatolare {n(h, b, tw, tf)}"
        # Le stesse quote valgono anche per il profilo coricato, con y e z scambiate.
        for (u, w), (v, t) in (((ys, b), (zs, h)), ((zs, h), (ys, b))) if holes == 0 else ():
            if len(u) == 4 and len(v) == 4:
                tw, tf = u[2] - u[1], v[1] - v[0]
                if fits(2 * w * tf + (t - 2 * tf) * tw) and abs(u[1] + u[2] - u[0] - u[3]) < 2e-2:
                    r = max((a.Radius() for a in arcs), default=0)
                    for name, ref in STANDARD.items():
                        if math.dist(ref, (t, w, tw, tf, r)) < 0.05:
                            return name
                    return f"I {n(t, w, tw, tf)}"
            if len(u) == 3 and len(v) == 4:
                for tw in (u[1] - u[0], u[2] - u[1]):
                    if fits(2 * w * (v[1] - v[0]) + (t - 2 * (v[1] - v[0])) * tw):
                        return f"U {n(t, w, tw, v[1] - v[0])}"
            if len(u) == 4 and len(v) == 3:
                for tf in (v[1] - v[0], v[2] - v[1]):
                    if fits(w * tf + (t - tf) * (u[2] - u[1])):
                        return f"T {n(t, w, u[2] - u[1], tf)}"
            if len(u) == 3 and len(v) == 3:
                for tw in (u[1] - u[0], u[2] - u[1]):
                    for tf in (v[1] - v[0], v[2] - v[1]):
                        if fits(t * tw + (w - tw) * tf):
                            big, small = max(t, w), min(t, w)
                            return f"L {n(big, small, tw)}" if abs(tw - tf) < 1e-2 else f"L {n(big, small, tw, tf)}"
    # Forma generica: solo l'ingombro.
    pts += [c.Value(c.FirstParameter() + (c.LastParameter() - c.FirstParameter()) * k / 16)
            for c in curves if c.GetType() != GeomAbs_Line for k in range(17)]
    return "Sezione " + n(max(p.Z() for p in pts) - min(p.Z() for p in pts),
                          max(p.Y() for p in pts) - min(p.Y() for p in pts))


# ------------------------------------------------------------- torsione

def _triangles(face, size: float) -> tuple[list, list]:
    """Triangoli della sezione con lati lunghi al massimo `size`: (punti, triangoli).

    La tassellazione di OCCT usa solo i punti del contorno e dà triangoli molto
    allungati. Dividendo sempre a metà il lato più lungo la forma migliora.
    """
    # Copia: BRepMesh scrive la tassellazione nella shape, che qui è condivisa.
    face = BRepBuilderAPI_Copy(face).Shape()
    exp = TopExp_Explorer(face, TopAbs_FACE)
    face = TopoDS.Face_s(exp.Current())
    BRepMesh_IncrementalMesh(face, size / 10, False, 0.2)
    mesh = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    pts, ids, index = [], {}, {}
    for i in range(1, mesh.NbNodes() + 1):
        p = mesh.Node(i)
        key = round(p.Y(), 6), round(p.Z(), 6)
        if key not in ids:
            ids[key] = len(pts)
            pts.append((p.Y(), p.Z()))
        index[i] = ids[key]
    cross = lambda a, b, c: ((pts[b][0] - pts[a][0]) * (pts[c][1] - pts[a][1])
                             - (pts[c][0] - pts[a][0]) * (pts[b][1] - pts[a][1]))
    tris: dict[int, tuple] = {}
    owner: dict[frozenset, set] = {}

    def add(k, a, b, c):
        """Registra un triangolo, in senso antiorario."""
        tris[k] = (a, b, c)
        for e in ((a, b), (b, c), (c, a)):
            owner.setdefault(frozenset(e), set()).add(k)

    for k in range(1, mesh.NbTriangles() + 1):
        a, b, c = (index[i] for i in mesh.Triangle(k).Get())
        area = cross(a, b, c)
        if abs(area) > 1e-12:
            add(k, *((a, b, c) if area > 0 else (a, c, b)))
    fresh = mesh.NbTriangles() + 1

    def longest(k) -> tuple:
        """Lato più lungo di un triangolo; a parità decide la coppia di punti."""
        a, b, c = tris[k]
        return max((math.dist(pts[i], pts[j]), max(i, j), min(i, j)) for i, j in ((a, b), (b, c), (c, a)))

    stack = list(tris)
    while stack:
        k = stack[-1]
        if k not in tris or longest(k)[0] <= size:
            stack.pop()
            continue
        # Si risale ai vicini finché il lato è il più lungo per tutti e due:
        # dividerlo lì non lascia nodi appesi.
        while True:
            _, i, j = longest(k)
            others = owner[frozenset((i, j))] - {k}
            step = next(iter(others), None)
            if step is None or longest(step)[1:] == (i, j):
                break
            k = step
        m = len(pts)
        pts.append(((pts[i][0] + pts[j][0]) / 2, (pts[i][1] + pts[j][1]) / 2))
        for q in list(owner[frozenset((i, j))]):
            a, b, c = tris.pop(q)
            for e in ((a, b), (b, c), (c, a)):
                owner[frozenset(e)].discard(q)
            while {a, b} != {i, j}:
                a, b, c = b, c, a
            for t in ((a, m, c), (m, b, c)):
                add(fresh, *t)
                stack.append(fresh)
                fresh += 1
    return pts, list(tris.values())


def torsion_constant(face) -> float:
    """Costante di torsione J di Saint-Venant, valida per qualsiasi sezione.

    Risolve la funzione di Prandtl con elementi triangolari quadratici: zero sul
    contorno esterno, costante incognita sul bordo di ogni foro. Nello spessore
    di una parete la soluzione è una parabola, che questi elementi descrivono
    esattamente: basta quindi circa un elemento nello spessore.
    """
    g, line = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, g)
    BRepGProp.LinearProperties_s(face, line)
    area = g.Mass()
    # 2A/P è lo spessore medio delle pareti. Il secondo limite tiene i triangoli sotto qualche migliaio.
    pts, tris = _triangles(face, max(min(3 * area / line.Mass(), math.sqrt(area) / 6), math.sqrt(area / 1500)))

    # Nodi a metà lato e lati di contorno, che appartengono a un solo triangolo.
    mids, uses, shape = {}, {}, []
    for t in tris:
        for i in range(3):
            e = frozenset((t[i], t[(i + 1) % 3]))
            mids.setdefault(e, len(pts) + len(mids))
            uses.setdefault(e, []).append((t[i], t[(i + 1) % 3]))
        shape.append((*t, *(mids[frozenset((t[i], t[(i + 1) % 3]))] for i in range(3))))
    root: dict[int, int] = {}

    def find(i: int) -> int:
        """Capogruppo di un nodo di contorno."""
        while root.setdefault(i, i) != i:
            i = root[i]
        return i

    border = [(e, v[0]) for e, v in uses.items() if len(v) == 1]
    for e, (a, b) in border:
        root[find(a)] = find(b)
        root[find(mids[e])] = find(b)
    enclosed: dict[int, float] = {}
    for _, (a, b) in border:
        r = find(a)
        enclosed[r] = enclosed.get(r, 0.0) + (pts[a][0] * pts[b][1] - pts[b][0] * pts[a][1]) / 2
    outer = max(enclosed, key=enclosed.get)      # i fori girano al contrario: area negativa

    # Incognite: i nodi interni e una per ogni foro. -1 = bloccato a zero.
    unknown: dict[int, int] = {}
    count = len(pts) + len(mids)
    dof = []
    for i in range(count):
        r = find(i) if i in root else i
        dof.append(-1 if r == outer else unknown.setdefault(r, len(unknown)))
    rows: list[dict] = [{} for _ in unknown]
    load = [0.0] * len(unknown)
    for r, a in enclosed.items():
        if r != outer:
            load[unknown[r]] -= 2 * a
    for el in shape:
        (x0, y0), (x1, y1), (x2, y2) = (pts[i] for i in el[:3])
        twice = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        grad = (((y1 - y2) / twice, (x2 - x1) / twice), ((y2 - y0) / twice, (x0 - x2) / twice),
                ((y0 - y1) / twice, (x1 - x0) / twice))
        k = [[0.0] * 6 for _ in range(6)]
        for s in ((0.5, 0.5, 0.0), (0.0, 0.5, 0.5), (0.5, 0.0, 0.5)):       # punti di Gauss
            d = [((4 * s[i] - 1) * grad[i][0], (4 * s[i] - 1) * grad[i][1]) for i in range(3)]
            d += [tuple(4 * (s[i] * grad[j][c] + s[j] * grad[i][c]) for c in (0, 1)) for i, j in ((0, 1), (1, 2), (2, 0))]
            for i in range(6):
                for j in range(6):
                    k[i][j] += (d[i][0] * d[j][0] + d[i][1] * d[j][1]) * twice / 6
        for i in range(6):
            a = dof[el[i]]
            if a < 0:
                continue
            if i > 2:
                load[a] += twice / 3                # 2 * (area / 3): il carico va sui nodi a metà lato
            for j in range(6):
                b = dof[el[j]]
                if b >= 0:
                    rows[a][b] = rows[a].get(b, 0.0) + k[i][j]

    # Gradiente coniugato con precondizionatore diagonale: la matrice è sparsa e definita positiva.
    table = [list(r.items()) for r in rows]
    diag = [r[i] for i, r in enumerate(rows)]
    x, r = [0.0] * len(load), load[:]
    z = [a / b for a, b in zip(r, diag)]
    p, rz = z[:], sum(a * b for a, b in zip(r, z))
    stop = 1e-14 * rz
    for _ in range(10 * len(load) + 10):
        if rz <= stop:
            break
        ap = [sum(v * p[j] for j, v in row) for row in table]
        alpha = rz / sum(a * b for a, b in zip(p, ap))
        x = [a + alpha * b for a, b in zip(x, p)]
        r = [a - alpha * b for a, b in zip(r, ap)]
        z = [a / b for a, b in zip(r, diag)]
        new = sum(a * b for a, b in zip(r, z))
        p = [a + new / rz * b for a, b in zip(z, p)]
        rz = new
    return sum(a * b for a, b in zip(load, x))
