"""Modello dati dell'interfaccia: albero dei componenti, corpi, gruppi e viste.

Non dipende da Qt né dal viewer, così si può testare da solo.

Le shape OCCT vengono trattate come immutabili: ogni operazione produce una
shape nuova e la assegna al corpo. Per questo annulla/ripeti può salvare una
copia dell'albero senza duplicare la geometria.
"""
from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field, replace
from typing import Iterator, NamedTuple

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.gp import gp_Trsf

from ..beams import Beam, moved
from ..topo import Adjacency
from .sketch import Sketch

# Tipi di elemento selezionabile. "body" indica il corpo intero (indice 0).
BODY, FACE, EDGE, VERTEX = "body", "face", "edge", "vertex"

_KIND = {FACE: TopAbs_FACE, EDGE: TopAbs_EDGE, VERTEX: TopAbs_VERTEX}
_CAST = {FACE: TopoDS.Face_s, EDGE: TopoDS.Edge_s, VERTEX: TopoDS.Vertex_s}

# Colori assegnati a rotazione ai corpi che non ne hanno uno (RGB 0..1).
PALETTE = [(0.62, 0.70, 0.78), (0.80, 0.72, 0.55), (0.60, 0.74, 0.64),
           (0.76, 0.62, 0.62), (0.66, 0.63, 0.78), (0.58, 0.74, 0.77)]

_ids = itertools.count(1)


def new_id() -> int:
    """Identificativo unico, mai riutilizzato durante l'esecuzione."""
    return next(_ids)


class Ref(NamedTuple):
    """Riferimento a un elemento selezionabile.

    `index` è 1-based come nelle mappe OCCT (vedi femsimp.topo); per un corpo
    intero vale 0. Il riferimento vale finché la shape del corpo non cambia.
    """
    body: int
    kind: str
    index: int = 0


class Topology:
    """Mappe degli elementi di una shape, calcolate solo quando servono."""

    def __init__(self, shape: TopoDS_Shape):
        self.shape = shape
        self._maps: dict[str, TopTools_IndexedMapOfShape] = {}
        self._adj: Adjacency | None = None
        self._cache: dict = {}

    def map(self, kind: str) -> TopTools_IndexedMapOfShape:
        """Mappa indicizzata delle facce, degli spigoli o dei vertici."""
        if kind not in self._maps:
            m = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(self.shape, _KIND[kind], m)
            self._maps[kind] = m
        return self._maps[kind]

    def count(self, kind: str) -> int:
        """Numero di elementi unici del tipo indicato."""
        return self.map(kind).Size()

    def index(self, kind: str, sub: TopoDS_Shape) -> int:
        """Indice 1-based dell'elemento, 0 se non appartiene alla shape."""
        return self.map(kind).FindIndex(sub)

    def sub(self, kind: str, index: int) -> TopoDS_Shape:
        """Elemento con l'indice dato, già convertito in Face, Edge o Vertex."""
        return _CAST[kind](self.map(kind).FindKey(index))

    def cached(self, key, compute):
        """Risultato di `compute()` conservato con la chiave data.

        Serve alle analisi costose (tipo e area di ogni faccia, fori, raccordi)
        che altrimenti si ripeterebbero a ogni clic. È sicuro perché la shape
        non cambia mai: se il corpo viene modificato, ha una Topology nuova.
        """
        if key not in self._cache:
            self._cache[key] = compute()
        return self._cache[key]

    @property
    def adj(self) -> Adjacency:
        """Adiacenza tra facce (la stessa usata dai riconoscitori di femsimp)."""
        if self._adj is None:
            self._adj = Adjacency(self.shape)
        return self._adj


@dataclass
class Body:
    """Un corpo dell'albero: geometria più attributi di aspetto."""
    name: str
    shape: TopoDS_Shape
    color: tuple = PALETTE[0]
    opacity: float = 1.0
    visible: bool = True
    material: str = "Acciaio"
    thickness: float = 0.0      # solo per i corpi superficie: spessore della parete, in mm
    beam: Beam | None = None    # solo per le travi: asse, profilo e orientamento
    sketch: Sketch | None = None    # solo per gli schizzi: piano e curve, da cui si ricava la shape
    id: int = field(default_factory=new_id)
    _topo: Topology | None = field(default=None, repr=False, compare=False)

    @property
    def topo(self) -> Topology:
        """Topologia della shape corrente; si ricalcola se la shape è cambiata."""
        if self._topo is None or self._topo.shape is not self.shape:
            self._topo = Topology(self.shape)
        return self._topo

    def move(self, trsf: gp_Trsf) -> None:
        """Trasforma la geometria e, per una trave, anche asse e orientamento."""
        self.shape = BRepBuilderAPI_Transform(self.shape, trsf, True).Shape()
        if self.beam:
            self.beam = moved(self.beam, trsf)
        if self.sketch:
            self.sketch = self.sketch.moved(trsf)


@dataclass
class Component:
    """Un nodo dell'assieme: contiene corpi e altri componenti."""
    name: str
    children: list = field(default_factory=list)
    visible: bool = True
    id: int = field(default_factory=new_id)

    def walk(self) -> Iterator:
        """Tutti i discendenti (corpi e componenti), in profondità."""
        for ch in self.children:
            yield ch
            if isinstance(ch, Component):
                yield from ch.walk()

    def clone(self) -> "Component":
        """Copia dell'albero per annulla/ripeti: stessi id, stesse shape."""
        return replace(self, children=[
            c.clone() if isinstance(c, Component) else replace(c) for c in self.children])


@dataclass
class Group:
    """Selezione con nome. Conserva le shape, non gli indici.

    Così, dopo una modifica, gli elementi rimasti intatti si ritrovano per
    identità topologica anche se la numerazione del corpo è cambiata; quelli
    modificati li ritrova `Document.follow_groups`.

    FemSuite importa i gruppi dal progetto .femcad e li riconosce da `id`: per
    questo l'id si salva e non cambia mai, neanche se il gruppo cambia nome.
    """
    name: str
    items: list = field(default_factory=list)   # (id corpo, tipo, shape o None)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


@dataclass
class NamedView:
    """Vista salvata: parametri della camera in valori semplici."""
    name: str
    camera: dict


class Document:
    """Documento aperto: albero, gruppi, viste e cronologia delle modifiche."""

    MAX_UNDO = 50

    def __init__(self, name: str = "Progetto1"):
        self.root = Component(name)
        self.groups: list[Group] = []
        self.views: list[NamedView] = []
        self.path: str | None = None
        self.active: int = self.root.id      # componente che riceve i nuovi corpi
        self.modified = False
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # ------------------------------------------------------------ ricerca
    def bodies(self) -> list[Body]:
        """Tutti i corpi del documento, nell'ordine dell'albero."""
        return [n for n in self.root.walk() if isinstance(n, Body)]

    def node(self, node_id: int):
        """Corpo o componente con l'id dato, None se non esiste."""
        if node_id == self.root.id:
            return self.root
        return next((n for n in self.root.walk() if n.id == node_id), None)

    def body(self, body_id: int) -> Body | None:
        """Corpo con l'id dato, None se non esiste o se è un componente."""
        n = self.node(body_id)
        return n if isinstance(n, Body) else None

    def parent(self, node_id: int) -> Component | None:
        """Componente che contiene il nodo, None per la radice."""
        for c in [self.root, *(n for n in self.root.walk() if isinstance(n, Component))]:
            if any(ch.id == node_id for ch in c.children):
                return c
        return None

    def is_shown(self, node_id: int) -> bool:
        """True se il nodo e tutti i componenti che lo contengono sono visibili."""
        n = self.node(node_id)
        while n is not None:
            if not n.visible:
                return False
            n = self.parent(n.id)
        return True

    def shape_of(self, ref: Ref) -> TopoDS_Shape | None:
        """Shape indicata dal riferimento, None se non è più valida."""
        b = self.body(ref.body)
        if b is None:
            return None
        if ref.kind == BODY:
            return b.shape
        if not 1 <= ref.index <= b.topo.count(ref.kind):
            return None
        return b.topo.sub(ref.kind, ref.index)

    # ---------------------------------------------------------- modifiche
    def active_component(self) -> Component:
        """Componente attivo; torna alla radice se quello attivo è sparito."""
        n = self.node(self.active)
        return n if isinstance(n, Component) else self.root

    def add_body(self, shape: TopoDS_Shape, name: str | None = None,
                 parent: Component | None = None, **attrs) -> Body:
        """Aggiunge un corpo al componente indicato (o a quello attivo)."""
        n = len(self.bodies())
        attrs.setdefault("color", PALETTE[n % len(PALETTE)])
        b = Body(name or self.unique_name("Solido"), shape, **attrs)
        (parent or self.active_component()).children.append(b)
        return b

    def add_copy(self, b: Body, trsf: gp_Trsf, parent: Component | None = None) -> Body:
        """Aggiunge una copia trasformata di un corpo, con tutti i suoi attributi."""
        new = replace(b, id=new_id(), name=self.unique_name(b.name + "_"), visible=True, _topo=None)
        new.move(trsf)
        (parent or self.active_component()).children.append(new)
        return new

    def unique_name(self, base: str) -> str:
        """Nome del tipo "Solido3" non ancora usato nell'albero."""
        used = {n.name for n in self.root.walk()}
        return next(f"{base}{i}" for i in itertools.count(1) if f"{base}{i}" not in used)

    def remove(self, node_id: int) -> None:
        """Toglie un nodo e tutto il suo contenuto. La radice non si può togliere."""
        p = self.parent(node_id)
        if p is not None:
            p.children = [c for c in p.children if c.id != node_id]

    def move_node(self, node_id: int, target_id: int) -> bool:
        """Sposta un nodo dentro un altro componente. False se non è possibile.

        Non si può spostare un componente dentro sé stesso o un suo discendente.
        """
        node, target = self.node(node_id), self.node(target_id)
        if node is None or not isinstance(target, Component) or node is target or node is self.root:
            return False
        if isinstance(node, Component) and any(n is target for n in node.walk()):
            return False
        self.parent(node_id).children = [
            c for c in self.parent(node_id).children if c.id != node_id]
        target.children.append(node)
        return True

    # ------------------------------------------------------------- gruppi
    def make_group(self, name: str, refs, gid: str | None = None) -> Group:
        """Crea un gruppo dalla selezione e lo aggiunge al documento. gid: id letto da un file."""
        g = Group(self.group_name(name), self._items(refs), **({"id": gid} if gid else {}))
        self.groups.append(g)
        return g

    def _items(self, refs) -> list:
        """Elementi di un gruppo dai riferimenti, senza ripetizioni."""
        return [(r.body, r.kind, None if r.kind == BODY else self.shape_of(r)) for r in dict.fromkeys(refs)]

    def group_name(self, name: str, group: Group | None = None) -> str:
        """Il nome, con un numero in fondo se lo ha già un altro gruppo: in FemSuite si scelgono per nome."""
        used = {g.name for g in self.groups if g is not group}
        return next(n for n in itertools.chain([name], (f"{name} ({i})" for i in itertools.count(2)))
                    if n not in used)

    def edit_group(self, group: Group, refs) -> None:
        """Sostituisce il contenuto di un gruppo; escono anche gli elementi che non esistono più."""
        group.items = self._items(refs)

    def follow_groups(self) -> None:
        """Dopo una modifica cerca nella geometria nuova gli elementi dei gruppi (vedi follow.py).

        Confronta con lo stato salvato dall'ultimo `checkpoint`.
        """
        from .follow import follow      # follow.py usa questo modulo

        if not self.groups or not self._undo:
            return
        before = {n.id: n.topo for n in self._undo[-1][1].walk() if isinstance(n, Body)}
        after = {b.id: b.topo for b in self.bodies()}
        for g in self.groups:
            g.items = follow(g.items, before, after)

    def group_refs(self, group: Group) -> list[Ref]:
        """Riferimenti ancora validi del gruppo; gli elementi spariti si saltano."""
        out = []
        for bid, kind, shape in group.items:
            b = self.body(bid)
            if b is None:
                continue
            if kind == BODY:
                out.append(Ref(bid, BODY))
            else:
                i = b.topo.index(kind, shape)
                if i:
                    out.append(Ref(bid, kind, i))
        return out

    # ----------------------------------------------------- annulla/ripeti
    def _state(self, label: str) -> tuple:
        """Fotografia dello stato; le shape sono condivise, quindi costa poco."""
        return (label, self.root.clone(),
                [replace(g, items=list(g.items)) for g in self.groups], self.active)

    def checkpoint(self, label: str) -> None:
        """Salva lo stato corrente. Va chiamato prima di ogni modifica."""
        self._undo.append(self._state(label))
        del self._undo[:-self.MAX_UNDO]
        self._redo.clear()
        self.modified = True

    def discard_checkpoint(self) -> None:
        """Annulla l'ultimo checkpoint se l'operazione che lo ha creato è fallita."""
        if self._undo:
            _, self.root, self.groups, self.active = self._undo.pop()

    def _swap(self, src: list, dst: list) -> str | None:
        """Passa lo stato corrente a `dst` e ripristina l'ultimo di `src`."""
        if not src:
            return None
        label, root, groups, active = src.pop()
        dst.append(self._state(label))
        self.root, self.groups, self.active = root, groups, active
        self.modified = True
        return label

    def undo(self) -> str | None:
        """Annulla l'ultima modifica. Restituisce il suo nome, None se non ce ne sono."""
        return self._swap(self._undo, self._redo)

    def redo(self) -> str | None:
        """Ripete l'ultima modifica annullata."""
        return self._swap(self._redo, self._undo)

    def undo_label(self) -> str | None:
        """Nome della modifica che verrebbe annullata."""
        return self._undo[-1][0] if self._undo else None

    def redo_label(self) -> str | None:
        """Nome della modifica che verrebbe ripetuta."""
        return self._redo[-1][0] if self._redo else None
