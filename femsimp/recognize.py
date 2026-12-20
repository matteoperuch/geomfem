"""Riconoscimento automatico delle feature da semplificare.

Un riconoscitore è una funzione che legge la shape (senza modificarla) e
restituisce una lista di Feature. Tutti hanno la stessa firma:

    find_xxx(shape, adj, soglia, exclude=None, **opzioni) -> list[Feature]

Per aggiungerne uno nuovo: scrivi la funzione qui, chiamala in pipeline.run
passando in `exclude` le facce già prese dagli altri riconoscitori, aggiungi
il parametro in Config e l'opzione in cli.py (vedi la guida per lo sviluppatore,
sezione "Estendere").

Riconoscitori disponibili:
    find_holes    fori cilindrici passanti e ciechi
    find_fillets  raccordi cilindrici e toroidali, concavi e convessi
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface, BRepAdaptor_Curve
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Torus
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS_Face, TopoDS_Shape
from OCP.gp import gp_Vec, gp_Dir

from .topo import Adjacency

TWO_PI = 2 * math.pi

# Margine (in radianti) per decidere che un insieme di facce cilindriche copre
# l'intero giro: la somma degli angoli può valere 2π meno un errore numerico.
FULL_TURN_EPS = 1e-3


@dataclass
class Feature:
    """Una feature riconosciuta nel modello.

    Il campo `status` evolve lungo la pipeline:
        found    riconosciuta e sotto soglia: da rimuovere
        kept     riconosciuta ma sopra soglia: resta nel modello
        removed  rimossa con successo
        failed   rimozione non riuscita (il motivo è in info["reason"])
    """
    kind: str                 # tipo: "hole" (foro) o "fillet" (raccordo)
    faces: list[int]          # indici 1-based delle facce, nella shape dopo la riparazione
    size: float               # diametro per i fori, raggio per i raccordi (unità del modello)
    info: dict = field(default_factory=dict)  # dati specifici del tipo (blind, convex, ...)
    status: str = "found"

    def as_dict(self):
        """Versione piatta per il report JSON: i campi di `info` salgono di livello."""
        return {"kind": self.kind, "faces": self.faces, "size": round(self.size, 6),
                "status": self.status, **self.info}


# ======================================================================
# Utilità geometriche
# ======================================================================

def face_normal(face: TopoDS_Face, u: float, v: float) -> tuple:
    """Punto e normale della faccia nel punto parametrico (u, v).

    La normale restituita punta sempre fuori dal materiale: la normale della
    superficie viene invertita se la faccia ha orientamento REVERSED.
    Restituisce (punto, None) se la normale non è definita (punto singolare,
    ad esempio il polo di una sfera).
    """
    ad = BRepAdaptor_Surface(face)
    props = BRepLProp_SLProps(ad, u, v, 1, 1e-7)
    if not props.IsNormalDefined():
        return props.Value(), None
    n = props.Normal()
    if face.Orientation() == TopAbs_REVERSED:
        n = n.Reversed()
    return props.Value(), n


def face_center_uv(face: TopoDS_Face):
    """Centro del dominio parametrico della faccia e sua ampiezza in u.

    Per una faccia cilindrica o toroidale u è l'angolo attorno all'asse,
    quindi l'ampiezza in u è l'angolo coperto dalla faccia (2π = giro intero).
    """
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    return (umin + umax) / 2, (vmin + vmax) / 2, umax - umin


def normal_at_point(face: TopoDS_Face, pnt) -> gp_Dir | None:
    """Normale uscente della faccia nel punto 3D `pnt`, che deve stare sulla faccia.

    Proietta il punto sulla superficie per trovare (u, v), poi usa face_normal.
    """
    surf = BRep_Tool.Surface_s(face)
    uv = ShapeAnalysis_Surface(surf).ValueOfUV(pnt, 1e-6)
    return face_normal(face, uv.X(), uv.Y())[1]


def edge_mid_point(edge):
    """Punto a metà del parametro dello spigolo."""
    c = BRepAdaptor_Curve(edge)
    return c.Value((c.FirstParameter() + c.LastParameter()) / 2)


def is_concave_cylinder(face: TopoDS_Face) -> bool:
    """True se il materiale sta fuori dal cilindro (foro o raccordo interno).

    Si confronta la normale uscente con il vettore radiale (dall'asse verso il
    punto): se puntano in versi opposti, la normale va verso l'asse e quindi
    il cilindro è "scavato" nel materiale.
    """
    cyl = BRepAdaptor_Surface(face).Cylinder()
    u, v, _ = face_center_uv(face)
    p, n = face_normal(face, u, v)
    if n is None:
        return False
    ax = cyl.Axis()
    to_p = gp_Vec(ax.Location(), p)
    d = gp_Vec(ax.Direction())
    # Componente di to_p perpendicolare all'asse: il vettore radiale.
    radial = to_p - d.Multiplied(to_p.Dot(d))
    return gp_Vec(n).Dot(radial) < 0


def tangent_edges(adj: Adjacency, fidx: int, max_angle_deg: float) -> int:
    """Conta gli spigoli della faccia in cui la faccia vicina è tangente (G1).

    Per ogni spigolo condiviso con esattamente un'altra faccia si confrontano
    le due normali a metà spigolo: se l'angolo è sotto `max_angle_deg` le
    facce sono tangenti. Il test è geometrico perché molti STEP non salvano la
    continuità sugli spigoli. Gli spigoli degeneri (ridotti a un punto) e
    quelli di bordo vengono saltati.
    """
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


# ======================================================================
# Fori
# ======================================================================

def _axis_key(cyl, tol: float):
    """Chiave che identifica asse e raggio di un cilindro, a meno della tolleranza.

    Due facce con la stessa chiave sono coassiali e hanno lo stesso raggio:
    tipicamente sono le due metà di uno stesso foro. La chiave è costruita con:
    - la direzione dell'asse, resa canonica (verso positivo), perché la
      stessa retta può essere descritta con versi opposti;
    - il punto dell'asse più vicino all'origine, che non dipende da dove il
      CAD ha messo l'origine del cilindro lungo l'asse;
    - il raggio.
    Tutti i valori sono arrotondati a multipli di `tol`.
    """
    ax = cyl.Axis()
    d = ax.Direction()
    dx, dy, dz = d.X(), d.Y(), d.Z()
    if (dx, dy, dz) < (0, 0, 0):          # confronto lessicografico: sceglie un verso
        dx, dy, dz = -dx, -dy, -dz
    o = ax.Location()
    t = o.X() * dx + o.Y() * dy + o.Z() * dz
    px, py, pz = o.X() - t * dx, o.Y() - t * dy, o.Z() - t * dz
    r = lambda x: round(x / tol)
    # La direzione è adimensionale: la moltiplichiamo per 1000 prima di
    # arrotondare, per avere una risoluzione confrontabile con le lunghezze.
    return (r(dx * 1e3), r(dy * 1e3), r(dz * 1e3), r(px), r(py), r(pz), r(cyl.Radius()))


def find_holes(shape: TopoDS_Shape, adj: Adjacency, max_diameter: float,
               tol: float = 1e-3, **_) -> list[Feature]:
    """Riconosce i fori cilindrici, passanti e ciechi.

    Algoritmo:
    1. prende le facce cilindriche concave (materiale fuori dal cilindro);
    2. le raggruppa per asse e raggio con _axis_key;
    3. tiene solo i gruppi che coprono l'intero giro (2π): un cilindro
       parziale è un raccordo, non un foro;
    4. aggiunge i "tappi": facce che confinano solo con il foro, come il fondo
       piatto o la punta conica di un foro cieco. La ricerca si ripete finché
       trova facce nuove, così una punta conica seguita da un fondo viene presa
       per intero;
    5. marca il foro come "kept" se il diametro supera `max_diameter`.

    I fori sopra soglia vengono restituiti comunque, così compaiono nel report.
    """
    groups: dict[tuple, list[int]] = {}   # chiave asse -> indici delle facce
    spans: dict[tuple, float] = {}        # chiave asse -> angolo totale coperto
    radius: dict[tuple, float] = {}       # chiave asse -> raggio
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
        if spans[key] < TWO_PI - FULL_TURN_EPS:
            continue                      # cilindro parziale: non è un foro
        d = 2 * radius[key]
        hole = set(members)
        # Ricerca dei tappi (vedi punto 4 della docstring).
        changed = True
        while changed:
            changed = False
            for f in list(hole):
                for nb in adj.neighbours(f):
                    if nb not in hole and adj.neighbours(nb) <= hole:
                        hole.add(nb)
                        changed = True
        blind = len(hole) > len(members)   # ha almeno un tappo: è cieco
        feat = Feature("hole", sorted(hole), d, {"blind": blind})
        if d > max_diameter:
            feat.status = "kept"
        feats.append(feat)
    return feats


# ======================================================================
# Raccordi
# ======================================================================

def find_fillets(shape: TopoDS_Shape, adj: Adjacency, max_radius: float,
                 exclude: set[int] | None = None, tangency_deg: float = 3.0,
                 **_) -> list[Feature]:
    """Riconosce i raccordi cilindrici e toroidali.

    Una faccia è un raccordo se:
    - è cilindrica ma non copre l'intero giro (un cilindro completo è un foro
      o un albero), oppure è toroidale;
    - ha almeno due spigoli tangenti alle facce vicine (vedi tangent_edges):
      un raccordo collega due facce in modo liscio.

    Il raggio usato per la soglia è quello del cilindro, oppure il raggio
    minore del toro. Le facce in `exclude` (già assegnate ai fori) vengono
    saltate. Per i raccordi cilindrici `info["convex"]` dice se lo spigolo era
    esterno (True) o interno (False); per i toroidali vale None.
    """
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
            if face_center_uv(f)[2] >= TWO_PI - FULL_TURN_EPS:
                continue                  # cilindro completo: albero o foro
        elif t == GeomAbs_Torus:
            r = ad.Torus().MinorRadius()
        else:
            continue                      # altri tipi di superficie: non gestiti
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
