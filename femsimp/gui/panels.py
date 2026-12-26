"""Pannelli laterali: Struttura, Selezione, Gruppi, Viste, Opzioni e Proprietà.

Ogni pannello riceve la finestra principale (`win`) e ha un metodo `refresh`
che lo riallinea al documento o alla selezione. I pannelli non modificano mai
il documento da soli: passano da `win.modify`, che gestisce annulla e aggiornamenti.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QColorDialog, QComboBox, QGridLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QScrollArea, QSlider, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import power, query
from .document import BODY, EDGE, FACE, VERTEX, Body, Component, NamedView, Ref
from .icons import icon
from .tools import Number
from .viewer import STANDARD_VIEWS

ID = Qt.UserRole            # ruolo Qt in cui le righe conservano l'id del nodo
KIND_ICON = {"body": "body", "face": "face", "edge": "edge", "vertex": "vertex"}


def swatch(rgb) -> QIcon:
    """Quadratino colorato da usare come icona."""
    pm = QPixmap(16, 16)
    pm.fill(QColor.fromRgbF(*rgb))
    return QIcon(pm)


def small_button(name: str, tip: str, slot) -> QToolButton:
    """Pulsante con sola icona per le barre dei pannelli."""
    b = QToolButton(autoRaise=True, toolTip=tip)
    b.setIcon(icon(name))
    b.setIconSize(QSize(18, 18))
    b.clicked.connect(lambda: slot())
    return b


# ======================================================================
# Struttura
# ======================================================================

class StructureTree(QTreeWidget):
    """Albero dei componenti: casella = visibilità, F2 = rinomina, trascina = sposta."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self._busy = False      # True mentre il codice aggiorna le righe: ignora i segnali
        self.setHeaderHidden(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemChanged.connect(self._changed)
        self.itemSelectionChanged.connect(self._to_selection)
        self.itemDoubleClicked.connect(lambda it, _: win.view.fit_refs(self._refs([it.data(0, ID)])))

    def refresh(self) -> None:
        """Ricostruisce le righe conservando i nodi chiusi e la posizione."""
        self._busy = True
        closed = {it.data(0, ID) for it in self._items() if it.childCount() and not it.isExpanded()}
        scroll = self.verticalScrollBar().value()
        self.clear()
        doc = self.win.doc
        active = doc.active_component().id

        def add(node, parent):
            """Aggiunge la riga del nodo e quelle dei suoi figli."""
            it = QTreeWidgetItem(parent, [node.name])
            if getattr(node, "beam", None):
                it.setToolTip(0, f"Trave, profilo {node.beam.section.name}")
            it.setData(0, ID, node.id)
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsUserCheckable
            if node is not doc.root:
                flags |= Qt.ItemIsDragEnabled
            if isinstance(node, Component):
                flags |= Qt.ItemIsDropEnabled
                it.setIcon(0, icon("component"))
            else:
                it.setIcon(0, swatch(node.color))
            it.setFlags(flags)
            it.setCheckState(0, Qt.Checked if node.visible else Qt.Unchecked)
            if node.id == active:
                f = QFont(it.font(0))
                f.setBold(True)
                it.setFont(0, f)
                it.setToolTip(0, "Componente attivo: qui si aggiungono i nuovi corpi")
            if not doc.is_shown(node.id):
                it.setForeground(0, QBrush(QColor("#9aa6b0")))
            if isinstance(node, Component):
                for ch in node.children:
                    add(ch, it)
                it.setExpanded(node.id not in closed)
        add(doc.root, self)
        self.verticalScrollBar().setValue(scroll)
        self._busy = False
        self.from_selection()

    def _items(self):
        """Tutte le righe, in profondità."""
        todo = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while todo:
            it = todo.pop()
            yield it
            todo += [it.child(i) for i in range(it.childCount())]

    def _refs(self, ids) -> list[Ref]:
        """Corpi corrispondenti ai nodi: un componente vale per tutto il suo contenuto."""
        out = []
        for i in ids:
            n = self.win.doc.node(i)
            if isinstance(n, Body):
                out.append(Ref(n.id, BODY))
            elif n is not None:
                out += [Ref(c.id, BODY) for c in n.walk() if isinstance(c, Body)]
        return out

    def _to_selection(self):
        """Righe selezionate -> selezione nella vista."""
        if not self._busy:
            self._busy = True
            self.win.selection.set(self._refs([it.data(0, ID) for it in self.selectedItems()]))
            self._busy = False

    def from_selection(self) -> None:
        """Selezione nella vista -> righe selezionate."""
        if self._busy:
            return
        self._busy = True
        ids = set(self.win.selection.bodies())
        for it in self._items():
            it.setSelected(it.data(0, ID) in ids)
        self._busy = False

    def _changed(self, it, _):
        """Riga modificata dall'utente: nuovo nome oppure casella di visibilità."""
        node = None if self._busy else self.win.doc.node(it.data(0, ID))
        if node is None:
            return
        visible = it.checkState(0) == Qt.Checked
        name = it.text(0).strip() or node.name
        # Rimandato: refresh() ricrea le righe, e farlo dentro il segnale
        # cancellerebbe l'elemento che Qt sta ancora usando.
        if visible != node.visible:
            QTimer.singleShot(0, lambda: self.win.modify(
                "Mostra" if visible else "Nascondi", lambda: setattr(self.win.doc.node(node.id), "visible", visible)))
        elif name != node.name:
            QTimer.singleShot(0, lambda: self.win.rename(node.id, name))

    def dropEvent(self, e):
        """Spostamento di nodi tra componenti, fatto sul documento e non sulle righe."""
        target = self.itemAt(e.position().toPoint())
        ids = [it.data(0, ID) for it in self.selectedItems()]
        e.setDropAction(Qt.IgnoreAction)
        e.accept()
        if target is None:
            return
        node = self.win.doc.node(target.data(0, ID))
        # Rilasciare su un corpo equivale a rilasciare sul suo componente.
        comp = node if isinstance(node, Component) else self.win.doc.parent(node.id)
        QTimer.singleShot(0, lambda: self.win.modify(
            "Sposta nell'albero", lambda: [self.win.doc.move_node(i, comp.id) for i in ids]))

    def _menu(self, pos):
        """Menu contestuale della riga."""
        it = self.itemAt(pos)
        if it is None:
            return
        node = self.win.doc.node(it.data(0, ID))
        m = QMenu(self)
        if isinstance(node, Component):
            m.addAction("Attiva componente", lambda: self.win.activate_component(node.id))
            m.addAction("Nuovo componente", lambda: self.win.new_component(node.id))
            m.addSeparator()
        m.addAction("Rinomina\tF2", lambda: self.editItem(it))
        m.addAction(self.win.actions_["isolate"])
        m.addAction(self.win.actions_["show_all"])
        m.addAction(self.win.actions_["color"])
        if node is not self.win.doc.root:
            m.addSeparator()
            m.addAction("Elimina", lambda: self.win.modify("Elimina", lambda: self.win.doc.remove(node.id)))
        m.exec(self.viewport().mapToGlobal(pos))


# ======================================================================
# Selezione (Power Selection)
# ======================================================================

class SelectionPanel(QWidget):
    """Elementi selezionati, criteri "Trova simili" e ricerche con soglia."""

    SEARCHES = [("Fori con Ø fino a", power.search_holes, 8.0),
                ("Raccordi con R fino a", power.search_fillets, 3.0),
                ("Facce con area fino a", power.search_small_faces, 10.0),
                ("Spigoli lunghi fino a", power.search_short_edges, 2.0)]

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self.head = QLabel("Nessuna selezione")
        lay.addWidget(self.head)

        lay.addWidget(QLabel("<b>Power Selection</b>: trova elementi simili"))
        self.list = QListWidget(toolTip="Clic: seleziona gli elementi trovati. Ctrl + clic: aggiungili.")
        self.list.itemClicked.connect(self._choose)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Tolleranza"))
        self.tol = Number(0.01, 0, 100, 0.01, "", 4)
        self.tol.valueChanged.connect(lambda _: self.later())
        row.addWidget(self.tol)
        self.scope = QComboBox()
        self.scope.addItems(["Tutto il modello", "Stesso corpo"])
        self.scope.currentIndexChanged.connect(lambda _: self.later())
        row.addWidget(self.scope, 1)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.what = QComboBox()
        self.what.addItems([s[0] for s in self.SEARCHES])
        self.limit = Number(self.SEARCHES[0][2], 0, 1e9, 1, "")
        self.what.currentIndexChanged.connect(lambda i: self.limit.setValue(self.SEARCHES[i][2]))
        go = QPushButton("Trova")
        go.clicked.connect(self._search)
        row.addWidget(self.what, 1)
        row.addWidget(self.limit)
        row.addWidget(go)
        lay.addLayout(row)

        # Il calcolo parte poco dopo l'ultimo clic, non a ogni clic: su modelli
        # grandi analizzare tutte le facce richiede tempo.
        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(self._fill)

    def refresh(self) -> None:
        """Aggiorna il riepilogo e programma il calcolo dei criteri."""
        refs = self.win.selection.refs
        names = {"body": ("corpo", "corpi"), "face": ("faccia", "facce"),
                 "edge": ("spigolo", "spigoli"), "vertex": ("vertice", "vertici")}
        parts = [f"{n} {names[k][n != 1]}" for k in names if (n := sum(r.kind == k for r in refs))]
        self.head.setText("Selezionati: " + ", ".join(parts) if parts else "Nessuna selezione")
        self.later()

    def later(self):
        """Riavvia il conto alla rovescia del calcolo."""
        self._timer.start()

    def showEvent(self, e):
        """Il pannello nascosto non calcola: recupera quando torna visibile."""
        super().showEvent(e)
        self.later()

    def _only(self) -> int | None:
        """Corpo a cui limitare la ricerca, None per tutto il modello."""
        refs = self.win.selection.refs
        return refs[0].body if refs and self.scope.currentIndex() == 1 else None

    def _fill(self):
        """Calcola i criteri a partire dal primo elemento selezionato."""
        if not self.isVisible():
            return
        self.list.clear()
        refs = self.win.selection.refs
        if not refs:
            self.list.addItem("Seleziona una faccia, uno spigolo o un corpo.")
            self.list.item(0).setFlags(Qt.NoItemFlags)
            return
        for c in power.similar(self.win.doc, refs[0], self.tol.value(), self._only()):
            it = QListWidgetItem(icon(KIND_ICON[c.refs[0].kind]), f"{c.label}  ({len(c.refs)})")
            it.setData(ID, c.refs)
            self.list.addItem(it)
        if not self.list.count():
            self.list.addItem("Nessun elemento simile.")
            self.list.item(0).setFlags(Qt.NoItemFlags)

    def _choose(self, it):
        """Seleziona gli elementi del criterio cliccato."""
        refs = [Ref(*r) for r in it.data(ID) or []]
        from PySide6.QtWidgets import QApplication
        if QApplication.keyboardModifiers() & Qt.ControlModifier:
            self.win.selection.add(refs)
        elif refs:
            self.win.selection.set(refs)

    def _search(self):
        """Ricerca con soglia, senza un elemento di partenza."""
        fn = self.SEARCHES[self.what.currentIndex()][1]
        refs = fn(self.win.doc, self.limit.value(), self._only())
        self.win.selection.set(refs)
        self.win.status(f"Trovati {len(refs)} elementi." if refs else "Nessun elemento sotto questa soglia.")


# ======================================================================
# Gruppi e Viste
# ======================================================================

class GroupsPanel(QWidget):
    """Selezioni con nome, le stesse che FemSuite usa per vincoli, carichi e contatti."""

    KINDS = {FACE: ("faccia", "facce"), EDGE: ("spigolo", "spigoli"), VERTEX: ("vertice", "vertici"),
             BODY: ("corpo", "corpi")}

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        row = QHBoxLayout()
        add = QPushButton(icon("group"), "Crea gruppo")
        add.clicked.connect(lambda: win.create_group())
        row.addWidget(add)
        row.addStretch(1)
        row.addWidget(small_button("refresh", "Cambia il gruppo: clic sul gruppo, Ctrl + clic nella vista per "
                                   "aggiungere o togliere elementi, poi questo pulsante", self.edit))
        row.addWidget(small_button("delete", "Elimina il gruppo", self._delete))
        lay.addLayout(row)
        self.list = QListWidget(toolTip="Clic: riseleziona gli elementi. Doppio clic: rinomina.")
        self.list.itemClicked.connect(self._select)
        self.list.itemDoubleClicked.connect(self._rename)
        lay.addWidget(self.list, 1)
        self.note = QLabel("Salvando il progetto (.femcad) i gruppi arrivano in FemSuite, dove si usano per "
                           "vincoli, carichi e contatti.", wordWrap=True, objectName="hint")
        lay.addWidget(self.note)

    def refresh(self) -> None:
        """Riscrive l'elenco; segnala gli elementi persi dopo una modifica."""
        row = self.list.currentRow()
        self.list.clear()
        for g in self.win.doc.groups:
            refs = self.win.doc.group_refs(g)
            lost = len(g.items) - len(refs)
            count = {k: n for k in self.KINDS if (n := sum(r.kind == k for r in refs))}
            text = ", ".join(f"{n} {self.KINDS[k][n != 1]}" for k, n in count.items()) or "vuoto"
            item = QListWidgetItem(icon(KIND_ICON[next(iter(count))] if len(count) == 1 else "group"),
                                   f"{g.name}  ({text})" + (f"  ⚠ {lost} non più presenti" if lost else ""))
            if len(count) > 1:
                item.setToolTip("Contiene elementi di tipo diverso: in FemSuite diventa un gruppo per ogni tipo.")
            self.list.addItem(item)
        self.list.setCurrentRow(min(row, self.list.count() - 1))

    def _current(self):
        """Gruppo della riga corrente, None se l'elenco è vuoto."""
        i = self.list.currentRow()
        return self.win.doc.groups[i] if 0 <= i < len(self.win.doc.groups) else None

    def edit(self) -> None:
        """Il gruppo scelto prende gli elementi della selezione corrente al posto dei suoi."""
        g, refs = self._current(), list(self.win.selection.refs)
        if g is None or not refs:
            return self.win.status("Scegli un gruppo nell'elenco e seleziona gli elementi nella vista.")
        self.win.modify("Modifica gruppo", lambda: self.win.doc.edit_group(g, refs), keep=True)

    def _select(self):
        """Riseleziona il contenuto del gruppo."""
        self.win.selection.set(self.win.doc.group_refs(self._current()))

    def _rename(self):
        """Chiede il nuovo nome."""
        g = self._current()
        name, ok = QInputDialog.getText(self, "Rinomina gruppo", "Nome:", text=g.name)
        if ok and name.strip():
            self.win.modify("Rinomina gruppo",
                            lambda: setattr(g, "name", self.win.doc.group_name(name.strip(), g)), keep=True)

    def _delete(self):
        """Elimina il gruppo, non la geometria."""
        g = self._current()
        if g:
            i = self.win.doc.groups.index(g)
            self.win.modify("Elimina gruppo", lambda: self.win.doc.groups.pop(i))


class ViewsPanel(QWidget):
    """Viste standard e viste salvate dall'utente."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        lay.addWidget(QLabel("<b>Viste standard</b>"))
        grid = QGridLayout()
        grid.setSpacing(3)
        for i, name in enumerate(STANDARD_VIEWS):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: win.view.set_standard(n))
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        row = QHBoxLayout()
        row.addWidget(QLabel("<b>Viste salvate</b>"))
        row.addStretch(1)
        row.addWidget(small_button("camera", "Salva la vista corrente", self._add))
        row.addWidget(small_button("refresh", "Aggiorna la vista scelta con quella corrente", self._update))
        row.addWidget(small_button("delete", "Elimina la vista scelta", self._delete))
        lay.addLayout(row)
        self.list = QListWidget(toolTip="Clic: richiama la vista. Doppio clic: rinomina.")
        self.list.itemClicked.connect(self._go)
        self.list.itemDoubleClicked.connect(self._rename)
        lay.addWidget(self.list, 1)

    def refresh(self) -> None:
        """Riscrive l'elenco delle viste salvate."""
        row = self.list.currentRow()
        self.list.clear()
        for v in self.win.doc.views:
            self.list.addItem(QListWidgetItem(icon("camera"), v.name))
        self.list.setCurrentRow(min(row, self.list.count() - 1))

    def _current(self) -> NamedView | None:
        """Vista della riga corrente."""
        i = self.list.currentRow()
        return self.win.doc.views[i] if 0 <= i < len(self.win.doc.views) else None

    def _touch(self):
        """Segna il documento come modificato: le viste si salvano nel .femcad."""
        self.win.doc.modified = True
        self.refresh()
        self.win.update_title()

    def _add(self):
        """Salva la vista corrente con un nome."""
        name, ok = QInputDialog.getText(self, "Salva vista", "Nome:", text=f"Vista {len(self.win.doc.views) + 1}")
        if ok and name.strip():
            self.win.doc.views.append(NamedView(name.strip(), self.win.view.camera()))
            self._touch()

    def _go(self):
        """Richiama la vista scelta."""
        v = self._current()
        if v:
            self.win.view.set_camera(v.camera)
            self.win.actions_["persp"].setChecked(v.camera["perspective"])

    def _update(self):
        """Sostituisce la vista scelta con quella corrente."""
        v = self._current()
        if v:
            v.camera = self.win.view.camera()
            self._touch()
            self.win.status(f"Vista «{v.name}» aggiornata.")

    def _rename(self):
        """Chiede il nuovo nome."""
        v = self._current()
        name, ok = QInputDialog.getText(self, "Rinomina vista", "Nome:", text=v.name)
        if ok and name.strip():
            v.name = name.strip()
            self._touch()

    def _delete(self):
        """Elimina la vista scelta."""
        v = self._current()
        if v:
            self.win.doc.views.remove(v)
            self._touch()


# ======================================================================
# Opzioni e Proprietà
# ======================================================================

class OptionsPanel(QScrollArea):
    """Contenitore del modulo di opzioni dello strumento attivo."""

    def __init__(self):
        super().__init__(widgetResizable=True)
        self.setFrameShape(QScrollArea.NoFrame)

    def show_tool(self, tool) -> None:
        """Sostituisce il modulo. takeWidget evita che Qt distrugga il precedente."""
        self.takeWidget()
        self.setWidget(tool.panel)
        tool.panel.show()


class PropertiesPanel(QTreeWidget):
    """Proprietà dell'elemento selezionato; nome, aspetto e materiale si modificano qui."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self._busy = False
        self.setColumnCount(2)
        self.setHeaderLabels(["Proprietà", "Valore"])
        self.setRootIsDecorated(False)
        self.setIndentation(10)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.itemChanged.connect(self._renamed)
        self.itemDoubleClicked.connect(lambda it, col: self.editItem(it, 1) if it.flags() & Qt.ItemIsEditable else None)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)

    def refresh(self) -> None:
        """Mostra il primo elemento selezionato, o il documento se non c'è selezione."""
        self._busy = True
        self.clear()
        refs, doc = self.win.selection.refs, self.win.doc
        if not refs:
            bodies = doc.bodies()
            self._section("Documento", [("Nome", doc.root.name), ("Corpi", str(len(bodies))),
                                        ("Facce", str(sum(b.topo.count(FACE) for b in bodies))),
                                        ("Unità", "mm")])
        else:
            if len(refs) > 1:
                self._section("Selezione", [("Elementi", str(len(refs))), ("Mostrato", "il primo selezionato")])
            r = refs[0]
            b = doc.body(r.body)
            if r.kind == BODY:
                self._body(b, [doc.body(i) for i in self.win.selection.bodies()])
            else:
                self._section("Corpo", [("Nome", b.name)])
            for name, rows in query.properties(r.kind, doc.shape_of(r), b.material, b.thickness, b.beam):
                self._section(name, rows)
        self.expandAll()
        self._busy = False

    def _section(self, title: str, rows) -> QTreeWidgetItem:
        """Aggiunge una categoria con le sue righe (nome, valore)."""
        top = QTreeWidgetItem(self, [title])
        top.setFirstColumnSpanned(True)
        f = QFont(top.font(0))
        f.setBold(True)
        top.setFont(0, f)
        top.setBackground(0, QBrush(QColor("#e6edf3")))
        for k, v in rows:
            it = QTreeWidgetItem(top, [k, v])
            it.setToolTip(1, v)
        return top

    def _body(self, b: Body, group: list[Body]) -> None:
        """Righe modificabili di un corpo. Aspetto e materiale valgono per tutti i selezionati."""
        top = self._section("Generale", [("Nome", b.name)])
        name = top.child(0)
        name.setFlags(name.flags() | Qt.ItemIsEditable)
        name.setData(1, ID, b.id)
        name.setToolTip(1, "Doppio clic per rinominare")

        def row(label, widget):
            """Riga con un controllo al posto del testo."""
            it = QTreeWidgetItem(top, [label])
            it.setSizeHint(1, QSize(0, 28))
            self.setItemWidget(it, 1, widget)

        color = QPushButton(swatch(b.color), "Cambia...")
        color.clicked.connect(lambda: self.win.choose_color())
        row("Colore", color)
        # La modifica parte al rilascio, così un trascinamento è un solo "annulla".
        op = QSlider(Qt.Horizontal, minimum=10, maximum=100, value=round(b.opacity * 100))
        op.setToolTip("Opacità")
        op.sliderReleased.connect(lambda: self._set(group, "opacity", op.value() / 100))
        row("Opacità", op)
        mat = QComboBox()
        mat.addItems(query.MATERIALS)
        mat.setCurrentText(b.material)
        mat.activated.connect(lambda _: self._set(group, "material", mat.currentText()))
        row("Materiale", mat)
        if b.sketch:
            QTreeWidgetItem(top, ["Curve", str(len(b.sketch.curves))])
            QTreeWidgetItem(top, ["Regioni chiuse", str(b.topo.count(FACE))])
        elif query.is_surface(b.shape) and not query.is_line(b.shape):
            sheets = [x for x in group if query.is_surface(x.shape) and not query.is_line(x.shape) and not x.sketch]
            t = Number(b.thickness, 0, 1e6)
            t.setToolTip("Spessore della parete rappresentata da questa superficie")
            # editingFinished arriva anche quando il campo perde il fuoco senza modifiche.
            t.editingFinished.connect(lambda: t.value() != b.thickness and self._set(sheets, "thickness", t.value()))
            row("Spessore", t)

    def _set(self, group, attr, value):
        """Cambia un attributo su tutti i corpi selezionati."""
        ids = [b.id for b in group]
        # Rimandato: refresh() distrugge il controllo che ha emesso il segnale.
        QTimer.singleShot(0, lambda: self.win.modify(
            "Proprietà", lambda: [setattr(self.win.doc.body(i), attr, value) for i in ids], keep=True))

    def _renamed(self, it, col):
        """Nome modificato con un doppio clic."""
        bid = it.data(1, ID)
        if not self._busy and col == 1 and bid:
            name = it.text(1).strip()
            QTimer.singleShot(0, lambda: self.win.rename(bid, name))


def pick_color(parent, rgb) -> tuple | None:
    """Finestra di scelta del colore; None se l'utente annulla."""
    c = QColorDialog.getColor(QColor.fromRgbF(*rgb), parent, "Colore del corpo")
    return (c.redF(), c.greenF(), c.blueF()) if c.isValid() else None
