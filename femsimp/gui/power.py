"""Power Selection: trova nel modello la geometria simile a quella selezionata.

Due modi d'uso:
    similar(doc, ref)   criteri proposti a partire da un elemento
                        ("stesso raggio", "facce complanari", ...)
    search_*(doc, ...)  ricerche con soglia, senza partire da un elemento
                        (fori, raccordi, facce piccole, spigoli corti)

Fori e raccordi usano i riconoscitori di femsimp.recognize, quindi danno gli
stessi risultati della riga di comando.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from OCP.gp import gp_Vec

from .. import recognize
from . import ops, query
from .document import BODY, EDGE, FACE, Document, Ref


@dataclass
class Criterion:
    """Un criterio di ricerca con gli elementi che lo soddisfano."""
    label: str
    refs: list[Ref]


def _bodies(doc: Document, only: int | None):
    """Corpi in cui cercare: solo quelli visibili, o soltanto quello indicato."""
    return [b for b in doc.bodies()
            if (only is None or b.id == only) and doc.is_shown(b.id)]


def _all(doc, kind, only):
    """Coppie (riferimento, shape) di tutti gli elementi del tipo indicato."""
    for b in _bodies(doc, only):
        for i in range(1, b.topo.count(kind) + 1):
            yield Ref(b.id, kind, i), b.topo.sub(kind, i)


def _coaxial(a, b, tol: float) -> bool:
    """True se i due assi giacciono sulla stessa retta."""
    if not a.IsParallel(b, 1e-3):
        return False
    v = gp_Vec(a.Location(), b.Location())
    return v.Crossed(gp_Vec(a.Direction())).Magnitude() < tol


def _coplanar(a, b, tol: float) -> bool:
    """True se due facce piane, date come (punto, normale), stanno sullo stesso piano."""
    return a[1].IsParallel(b[1], 1e-3) and \
        abs(gp_Vec(a[0], b[0]).Dot(gp_Vec(a[1]))) < tol


def _features(body, tol: float):
    """Fori e raccordi del corpo, senza limite di dimensione."""
    def compute():
        """Riconoscimento vero e proprio, eseguito una volta per shape e tolleranza."""
        holes = recognize.find_holes(body.shape, body.topo.adj, math.inf, tol=tol)
        used = {i for h in holes for i in h.faces}
        return holes, recognize.find_fillets(body.shape, body.topo.adj, math.inf, exclude=used)
    return body.topo.cached(("features", tol), compute)


def _surface(doc, ref, face) -> dict:
    """query.surface con memoria per shape."""
    return doc.body(ref.body).topo.cached(("surface", ref.index), lambda: query.surface(face))


def _area(doc, ref, face) -> float:
    """query.area con memoria per shape."""
    return doc.body(ref.body).topo.cached(("area", ref.index), lambda: query.area(face))


def similar(doc: Document, ref: Ref, tol: float = 1e-2, only: int | None = None) -> list[Criterion]:
    """Criteri di somiglianza applicabili a `ref`, ciascuno con i suoi risultati.

    `tol` è la tolleranza assoluta su raggi, lunghezze e distanze; per le aree
    vale in percentuale (tol = 0.01 -> 1%). `only` limita la ricerca a un corpo.
    I criteri che troverebbero solo l'elemento di partenza vengono omessi.
    """
    shape = doc.shape_of(ref)
    if shape is None:
        return []
    out: list[Criterion] = []

    def add(label, refs):
        """Aggiunge il criterio se trova qualcosa oltre all'elemento di partenza."""
        refs = list(dict.fromkeys([ref, *refs]))
        if len(refs) > 1:
            out.append(Criterion(label, refs))

    if ref.kind == FACE:
        s, a0 = _surface(doc, ref, shape), _area(doc, ref, shape)
        info = [(r, f, _surface(doc, r, f)) for r, f in _all(doc, FACE, only)]
        same = [(r, f, i) for r, f, i in info if i["type"] == s["type"]]
        body = doc.body(ref.body)

        # Se la faccia appartiene a un foro o a un raccordo, i criteri più utili
        # sono quelli sulla feature intera: vanno per primi.
        holes, fillets = _features(body, tol)
        for feats, one, many, i in ((holes, "Foro", "Fori", 0), (fillets, "Raccordo", "Raccordi", 1)):
            hit = next((h for h in feats if ref.index in h.faces), None)
            if hit is None:
                continue
            if len(hit.faces) > 1:
                add(f"{one} completo", [Ref(ref.body, FACE, k) for k in hit.faces])
            every = [(b, h) for b in _bodies(doc, only) for h in _features(b, tol)[i]]
            sym = "Ø" if i == 0 else "R"
            add(f"{many} {sym}{hit.size:.4g}",
                [Ref(b.id, FACE, k) for b, h in every if abs(h.size - hit.size) <= tol for k in h.faces])
            add(f"{many} fino a {sym}{hit.size:.4g}",
                [Ref(b.id, FACE, k) for b, h in every if h.size <= hit.size + tol for k in h.faces])

        if s["radius"]:
            add(f"Stesso raggio (R{s['radius']:.4g})",
                [r for r, _, i in same if i["radius"] and abs(i["radius"] - s["radius"]) <= tol])
        if s["axis"]:
            add("Facce coassiali",
                [r for r, _, i in info if i["axis"] and _coaxial(i["axis"], s["axis"], tol)])
        if s["type"] == "Piano":
            me = query.center_normal(shape)
            planes = [(r, query.center_normal(f)) for r, f, _ in same]
            add("Facce complanari", [r for r, c in planes if _coplanar(me, c, tol)])
            add("Facce parallele", [r for r, c in planes if me[1].IsParallel(c[1], 1e-3)])
        add("Stessa area", [r for r, f, _ in same if abs(_area(doc, r, f) - a0) <= tol * a0])
        add("Facce adiacenti",
            [Ref(ref.body, FACE, i) for i in ops.neighbours(body.topo, ref.index)])
        add(f"Tutte le facce di tipo {s['type'].lower()}", [r for r, _, _ in same])

    elif ref.kind == EDGE:
        c, l0 = query.curve(shape), query.length(shape)
        info = [(r, e, query.curve(e)) for r, e in _all(doc, EDGE, only)]
        same = [(r, e, i) for r, e, i in info if i["type"] == c["type"]]
        topo = doc.body(ref.body).topo
        add("Catena tangente", [Ref(ref.body, EDGE, i) for i in ops.tangent_chain(topo, ref.index)])
        if c["radius"]:
            add(f"Stesso raggio (R{c['radius']:.4g})",
                [r for r, _, i in same if abs(i["radius"] - c["radius"]) <= tol])
        add(f"Stessa lunghezza ({l0:.4g})",
            [r for r, e, _ in same if abs(query.length(e) - l0) <= tol])
        if c["type"] == "Linea":
            add("Spigoli paralleli",
                [r for r, _, i in same if i["direction"].IsParallel(c["direction"], 1e-3)])
        add(f"Tutti gli spigoli di tipo {c['type'].lower()}", [r for r, _, _ in same])

    elif ref.kind == BODY:
        me = doc.body(ref.body)
        v0 = query.volume(shape)
        bodies = _bodies(doc, only)
        add("Stesso volume",
            [Ref(b.id, BODY) for b in bodies if abs(query.volume(b.shape) - v0) <= tol * v0])
        add("Stesso colore", [Ref(b.id, BODY) for b in bodies
                              if max(abs(x - y) for x, y in zip(b.color, me.color)) < 1e-3])
        add(f"Stesso materiale ({me.material})",
            [Ref(b.id, BODY) for b in bodies if b.material == me.material])
    return out


def search_holes(doc, max_diameter: float, only=None, tol: float = 1e-3) -> list[Ref]:
    """Facce di tutti i fori con diametro fino a `max_diameter`."""
    return [Ref(b.id, FACE, i) for b in _bodies(doc, only)
            for h in _features(b, tol)[0] if h.size <= max_diameter + 1e-9 for i in h.faces]


def search_fillets(doc, max_radius: float, only=None, tol: float = 1e-3) -> list[Ref]:
    """Facce di tutti i raccordi con raggio fino a `max_radius`."""
    return [Ref(b.id, FACE, i) for b in _bodies(doc, only)
            for h in _features(b, tol)[1] if h.size <= max_radius + 1e-9 for i in h.faces]


def face_width(doc, ref, face) -> float:
    """query.face_width con memoria per shape."""
    return doc.body(ref.body).topo.cached(("width", ref.index), lambda: query.face_width(face))


def search_small_faces(doc, max_area: float, only=None, max_width: float = 0.0) -> list[Ref]:
    """Facce con area fino a `max_area` oppure larghe fino a `max_width`.

    Il secondo criterio trova le strisce sottili, che possono avere un'area
    grande perché sono lunghe. Una soglia uguale a zero spegne il suo criterio.
    """
    return [r for r, f in _all(doc, FACE, only)
            if (max_area > 0 and _area(doc, r, f) <= max_area)
            or (max_width > 0 and face_width(doc, r, f) <= max_width)]


def search_short_edges(doc, max_length: float, only=None) -> list[Ref]:
    """Spigoli lunghi fino a `max_length`, esclusi quelli degeneri."""
    return [r for r, e in _all(doc, EDGE, only)
            if query.curve(e)["type"] != "Degenere" and query.length(e) <= max_length]
