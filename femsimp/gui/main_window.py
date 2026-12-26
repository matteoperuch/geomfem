"""Finestra principale: collega documento, vista, selezione, strumenti e pannelli.

Regola unica per le modifiche: tutto passa da `modify`, che salva lo stato per
annulla, esegue l'operazione, ripristina se fallisce e aggiorna l'interfaccia.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDockWidget, QFileDialog, QFrame,
                               QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMenu, QMessageBox,
                               QToolButton, QVBoxLayout, QWidget)

from OCP.gp import gp_Trsf

from .. import __version__, defeature, heal
from ..cadio import CadIOError
from . import files, ops, query, sketch_tools, tools
from .document import BODY, FACE, Component, Document, Ref
from .icons import icon
from .panels import (GroupsPanel, OptionsPanel, PropertiesPanel, SelectionPanel, StructureTree,
                     ViewsPanel, pick_color)
from .ribbon import Ribbon, RibbonGroup
from .selection import Selection
from .viewer import STANDARD_VIEWS, OccView

FILTER_BUTTONS = [("smart", "smart", "Facce, spigoli e vertici (rettangolo: corpi)"),
                  ("body", "body", "Solo corpi"), ("face", "face", "Solo facce"),
                  ("edge", "edge", "Solo spigoli"), ("vertex", "vertex", "Solo vertici")]


class MainWindow(QMainWindow):
    """Finestra principale dell'applicazione."""

    LAYOUT_VERSION = 2      # da aumentare quando cambiano i pannelli

    def __init__(self):
        super().__init__()
        self.setWindowIcon(icon("app"))
        self.doc = Document()
        self.selection = Selection()
        self.actions_: dict[str, QAction] = {}
        self._clipboard: list = []
        self._settings = QSettings("FEM Simplifier", "gui")

        self._guide_buttons: list = []
        self.view = OccView()
        self.session = sketch_tools.Session(self)
        self.tools = {T.key: T(self) for T in (*tools.TOOLS, *sketch_tools.TOOLS)}
        self.tool: tools.Tool | None = None
        self._build_actions()
        self._build_ribbon()
        self._build_center()
        self._build_docks()
        self._build_status()

        self.selection.changed.connect(self._selection_changed)
        self.view.hovered.connect(self._hover)
        self.view.picked.connect(self._picked)
        self.view.double_picked.connect(self._double_picked)
        self.view.box_picked.connect(lambda refs, add: (self.selection.add if add else self.selection.set)(refs))
        self.view.menu_requested.connect(self._view_menu)
        self.setAcceptDrops(True)
        # Su un portatile, o con lo schermo ingrandito, 1440 x 900 può non starci.
        room = self.screen().availableGeometry()
        self.resize(min(1440, room.width() - 20), min(900, room.height() - 60))
        self._default_state = self.saveState(self.LAYOUT_VERSION)
        geometry, state = self._settings.value("geometry"), self._settings.value("state")
        if geometry:
            self.restoreGeometry(geometry)
        if state:
            self.restoreState(state, self.LAYOUT_VERSION)
        self.set_tool("select")
        self.refresh()

    # =============================================================== comandi
    def _action(self, key, text, ico, slot, shortcut=None, tip="", checkable=False) -> QAction:
        """Crea un comando e lo registra in `actions_`."""
        a = QAction(icon(ico), text, self, checkable=checkable)
        if checkable:
            a.toggled.connect(slot)
        else:
            a.triggered.connect(lambda: slot())
        if shortcut:
            a.setShortcut(shortcut)
        flat = text.replace("\n", " ")
        keys = f" ({a.shortcut().toString(QKeySequence.NativeText)})" if shortcut else ""
        a.setToolTip(f"<b>{flat}</b>{keys}" + (f"<br>{tip}" if tip else ""))
        a.setStatusTip(tip or flat)
        self.addAction(a)
        self.actions_[key] = a
        return a

    def _soon(self, text, ico, tip="") -> QAction:
        """Comando segnaposto: visibile nel layout ma non ancora sviluppato."""
        a = QAction(icon(ico), text, self, enabled=False)
        a.setProperty("placeholder", True)
        a.setToolTip(f"<b>{text}</b><br>Segnaposto: non ancora disponibile." + (f"<br>{tip}" if tip else ""))
        return a

    def _build_actions(self) -> None:
        """Definisce tutti i comandi, con le scorciatoie di SpaceClaim dove esistono."""
        A, V = self._action, self.view
        A("new", "Nuovo", "new", self.new_document, QKeySequence.New)
        A("open", "Apri...", "open", self.open_dialog, QKeySequence.Open, "STEP, BREP o progetto .femcad")
        A("insert", "File", "insert", self.insert_dialog, None, "Aggiunge un file CAD al componente attivo")
        A("save", "Salva", "save", self.save, QKeySequence.Save)
        A("save_as", "Salva con nome...", "save", lambda: self.save(True), "Ctrl+Shift+S",
          "STEP, BREP o progetto .femcad (conserva gruppi e viste)")
        A("image", "Esporta\nimmagine", "camera", self.export_image, None, "Salva la vista corrente come PNG")
        A("undo", "Annulla", "undo", lambda: self._history(self.doc.undo, "Annullato"), QKeySequence.Undo)
        A("redo", "Ripeti", "redo", lambda: self._history(self.doc.redo, "Ripetuto"), QKeySequence.Redo)
        A("copy", "Copia", "copy", self.copy, QKeySequence.Copy, "Copia i corpi selezionati")
        A("paste", "Incolla", "paste", self.paste, QKeySequence.Paste, "Incolla nel componente attivo")
        A("delete", "Elimina", "delete", self.delete, QKeySequence.Delete,
          "Corpi: li elimina. Facce: le rimuove richiudendo il solido")
        A("component", "Componente", "component", lambda: self.new_component(self.doc.active_component().id),
          None, "Nuovo componente nell'albero")
        A("group", "Crea gruppo", "group", self.create_group, "Ctrl+G", "Dà un nome alla selezione corrente, per ritrovarla qui e usarla in FemSuite")

        # Viste
        A("home", "Home", "home", lambda: V.set_standard("Isometrica"), "H", "Vista isometrica di tutto il modello")
        A("fit", "Adatta", "fit", V.fit, "F", "Inquadra tutto")
        A("fit_sel", "Adatta selezione", "zoom", lambda: V.fit_refs(self.selection.refs), "Shift+F")
        A("normal", "Vista\nnormale", "normal", self.look_normal, "V", "Guarda di fronte la faccia piana selezionata")
        A("prev", "Precedente", "prev", lambda: V.step_history(-1), "Alt+Left", "Vista precedente")
        A("next", "Successiva", "next", lambda: V.step_history(1), "Alt+Right", "Vista successiva")
        for key, text, ico in (("orbit", "Ruota", "orbit"), ("pan", "Trasla", "pan"), ("zoom", "Zoom", "zoom")):
            A(key, text, ico, lambda on, k=key: self._nav(k, on), None,
              "Usa il tasto sinistro; oppure trascina col centrale (Ctrl trasla, Maiusc zoom)", True)
        for name in STANDARD_VIEWS:
            A("view_" + name, name, "box", lambda n=name: V.set_standard(n))
        A("persp", "Prospettiva", "persp", V.set_perspective, "P", "Passa tra prospettica e ortografica", True)
        A("grid", "Griglia", "grid", V.set_grid, "G", "Griglia sul piano XY", True)
        modes = QActionGroup(self)
        for key, text in (("shaded_edges", "Ombreggiato\ncon spigoli"), ("shaded", "Ombreggiato"),
                          ("wireframe", "Reticolo"), ("hidden", "Linee\nnascoste")):
            a = A(key, text, key, lambda on, k=key: V.set_display_mode(k) if on else None, checkable=True)
            modes.addAction(a)
        self.actions_["shaded_edges"].setChecked(True)
        A("hide", "Nascondi", "hide", lambda: self._show_only(hide=True), "Ctrl+H", "Nasconde i corpi selezionati")
        A("isolate", "Isola", "isolate", lambda: self._show_only(hide=False), "Ctrl+I", "Mostra solo i corpi selezionati")
        A("show_all", "Mostra tutto", "show", self.show_all, "Ctrl+Shift+H")
        A("color", "Colore", "color", self.choose_color, None, "Cambia il colore dei corpi selezionati")

        # Strumenti: uno solo attivo alla volta
        group = QActionGroup(self)
        keys = {"select": "S", "pull": "T", "move": "M", "fill": "R", "combine": "I", "section": "X", "measure": "D",
                "sketch": "K", "line": "L", "circle": "C"}
        for key, tool in self.tools.items():
            a = QAction(icon(key), tool.title, self, checkable=True)
            if key in keys:
                a.setShortcut(keys[key])
            a.setToolTip(f"<b>{tool.title}</b>" + (f" ({keys[key]})" if key in keys else "") + f"<br>{tool.hint}")
            a.triggered.connect(lambda _=False, k=key: self.set_tool(k))
            group.addAction(a)
            self.addAction(a)
            self.actions_[key] = a

        # Ripara e prepara
        A("sections", "Mostra\nsezioni", "sections", V.set_sections, None,
          "Disegna le travi con il loro profilo, oltre alla linea d'asse", True)
        A("heal", "Ripara\ngeometria", "heal", self.heal, None, "Corregge i difetti e ricostruisce i solidi")
        A("merge", "Unisci\nfacce", "merge", self.merge_faces, None, "Unisce le facce complanari e gli spigoli allineati")
        A("check", "Controlla\ngeometria", "check", self.check_geometry, None, "Verifica la validità di ogni corpo")
        A("reset", "Ripristina layout dei pannelli", "refresh", lambda: self.restoreState(self._default_state, self.LAYOUT_VERSION))
        A("about", "Informazioni", "app", self.about)


    def _build_ribbon(self) -> None:
        """Compone le schede del ribbon."""
        a, soon = self.actions_, self._soon
        r = self.ribbon = Ribbon()
        menu = QMenu(self)
        for k in ("new", "open", "save", "save_as", None, "insert", "image", None, "reset", "about"):
            menu.addAction(a[k]) if k else menu.addSeparator()
        menu.addSeparator()
        menu.addAction("Esci", self.close)
        r.file_button.setMenu(menu)
        r.quick(a["open"], a["save"], a["undo"], a["redo"])
        G = RibbonGroup
        r.page(
            "Progettazione",
            G("Appunti").large(a["paste"]).small(a["copy"], a["delete"], a["component"]),
            G("Orienta").large(a["home"], a["normal"]).small(
                a["orbit"], a["pan"], a["zoom"]).small(a["fit"], a["prev"], a["next"], text=False),
            G("Schizzo").large(a["sketch"]).small(
                a["line"], a["rect"], a["circle"], text=False).small(
                a["arc"], a["spline"], a["sketch_edit"], text=False).small(
                a["sketch_offset"], a["sketch_trim"], a["sketch_fillet"], text=False),
            G("Modifica").large(a["select"], a["pull"], a["move"], a["fill"], a["split"]),
            G("Interseca").large(a["combine"]).small(soon("Proietta", "project"), a["section"]),
            G("Crea").small(a["shell"], a["mirror"], a["pattern"]),
            G("Inserisci").small(a["insert"], a["box"], a["cylinder"], a["cone"], a["sphere"]))
        r.page(
            "Visualizza",
            G("Stile").large(a["shaded_edges"], a["shaded"], a["wireframe"], a["hidden"]),
            G("Aspetto").large(a["color"]).small(a["hide"], a["isolate"], a["show_all"]),
            G("Viste").small(*(a["view_" + n] for n in STANDARD_VIEWS)),
            G("Inquadra").small(a["fit"], a["fit_sel"], a["persp"], a["prev"], a["next"], a["grid"]),
            G("Sezione").large(a["section"]), G("Immagine").large(a["image"]))
        r.page(
            "Misura",
            G("Ispeziona").large(a["measure"]),
            G("Qualità").large(a["check"], soon("Interferenze", "interference")))
        r.page(
            "Ripara",
            G("Solidi").large(a["heal"], a["check"]),
            G("Facce").large(a["small_faces"], a["merge"], a["fill"]).small(soon("Facce mancanti", "face"), soon("Cuci", "line"),
                                                         soon("Spigoli piccoli", "edge")))
        r.page(
            "Prepara",
            G("Semplifica").large(a["simplify"], a["fill"], a["merge"]),
            G("Parti sottili").large(a["decompose"], a["midsurface"]),
            G("Travi").large(a["beams"], a["sections"]),
            G("Analisi").large(soon("Imprint", "imprint", "Per ora dalla riga di comando: --imprint"),
                               soon("Volume\nfluido", "fluid")),
            G("Gruppi").large(a["group"]))

    # ================================================================ layout
    def _build_center(self) -> None:
        """Ribbon in alto; sotto, striscia delle guide e vista 3D."""
        self.setMenuWidget(self.ribbon)
        center = QWidget()
        row = QHBoxLayout(center)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.guides = QFrame(objectName="guides")
        self.guides.setFixedWidth(38)
        self._guides = QVBoxLayout(self.guides)
        self._guides.setContentsMargins(3, 6, 3, 6)
        self._guides.setSpacing(2)
        row.addWidget(self.guides)
        row.addWidget(self.view, 1)
        self.setCentralWidget(center)

    def _build_docks(self) -> None:
        """Colonna di sinistra come in SpaceClaim: schede in alto, opzioni, proprietà."""
        self.tree, self.power = StructureTree(self), SelectionPanel(self)
        self.groups, self.views = GroupsPanel(self), ViewsPanel(self)
        self.options, self.props = OptionsPanel(), PropertiesPanel(self)
        # Invio applica, Esc torna indietro. Valgono solo nella vista e nelle
        # opzioni: altrove Invio ed Esc servono a chiudere la modifica di un nome.
        for w, ctx in ((self.view, Qt.WidgetShortcut), (self.options, Qt.WidgetWithChildrenShortcut)):
            for seq in ("Return", "Enter"):
                QShortcut(seq, w, activated=lambda: self.tool.apply(), context=ctx)
            QShortcut("Escape", w, activated=self.escape, context=ctx)
        self.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)
        self.docks = {}
        for title, w in (("Struttura", self.tree), ("Selezione", self.power), ("Gruppi", self.groups),
                         ("Viste", self.views), ("Opzioni", self.options), ("Proprietà", self.props)):
            d = QDockWidget(title, self, objectName=title)
            d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
            w.setAttribute(Qt.WA_StyledBackground)
            d.setWidget(w)
            self.addDockWidget(Qt.LeftDockWidgetArea, d)
            self.docks[title] = d
        for t in ("Selezione", "Gruppi", "Viste"):
            self.tabifyDockWidget(self.docks["Struttura"], self.docks[t])
        self.docks["Struttura"].raise_()
        self.resizeDocks([self.docks[t] for t in ("Struttura", "Opzioni", "Proprietà")], [200, 375, 160], Qt.Vertical)
        self.resizeDocks([self.docks["Struttura"]], [320], Qt.Horizontal)

    def _build_status(self) -> None:
        """Barra di stato: elemento sotto il cursore, conteggio, filtro di selezione."""
        bar = self.statusBar()
        self.hover_label, self.count_label = QLabel(), QLabel()
        bar.addPermanentWidget(self.hover_label)
        bar.addPermanentWidget(self.count_label)
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(8, 0, 4, 0)
        row.setSpacing(1)
        row.addWidget(QLabel("Filtro:"))
        self.filters = QButtonGroup(self)
        for key, ico, tip in FILTER_BUTTONS:
            b = QToolButton(checkable=True, autoRaise=True, toolTip=tip, icon=icon(ico))
            b.setIconSize(QSize(18, 18))
            b.setChecked(key == "smart")
            b.clicked.connect(lambda _=False, k=key: self.view.set_filter(k))
            self.filters.addButton(b)
            row.addWidget(b)
        bar.addPermanentWidget(box)

    def status(self, message: str) -> None:
        """Messaggio nella barra di stato."""
        self.statusBar().showMessage(message, 8000)

    # ============================================================= strumenti
    def set_tool(self, key: str) -> None:
        """Attiva uno strumento e ne mostra opzioni e guide."""
        for k in ("orbit", "pan", "zoom"):
            self.actions_[k].setChecked(False)
        if self.tool is not None:
            self.tool.deactivate()
        if not self.tools[key].draws:
            self.session.close()
        t = self.tool = self.view.tool = self.tools[key]
        self.actions_[key].setChecked(True)
        self.options.show_tool(t)
        self.docks["Opzioni"].setWindowTitle(f"Opzioni - {t.title}")
        self._fill_guides(t)
        self.view.set_hint(t.hint if key != "select" else "Clic su un oggetto per selezionarlo")
        self._selection_changed()       # converte la selezione, se serve
        t.activate()
        self.view.setFocus()

    def _fill_guides(self, tool) -> None:
        """Ripete accanto alla vista i menu principali dello strumento, come icone."""
        while self._guides.count():
            w = self._guides.takeAt(0).widget()
            if w:
                # Nascosto subito: deleteLater agisce solo al prossimo giro di eventi.
                w.hide()
                w.deleteLater()
        self._guide_buttons = []        # (menu, indice della voce, pulsante)
        for n, combo in enumerate(tool.guides):
            if n:
                line = QFrame()
                line.setFrameShape(QFrame.HLine)
                self._guides.addWidget(line)
            for i in range(combo.count()):
                b = self._guide(combo.itemIcon(i), combo.itemText(i), lambda c=combo, k=i: c.setCurrentIndex(k))
                b.setCheckable(True)
                self._guide_buttons.append((combo, i, b))
        if tool.apply_text:
            self._guide(icon("apply"), f"{tool.apply_text} (Invio)", tool.apply)
        self._guides.addStretch(1)
        self.sync_guides()

    def _guide(self, ico, tip: str, slot) -> QToolButton:
        """Aggiunge un pulsante alla striscia delle guide."""
        b = QToolButton(icon=ico, toolTip=tip)
        b.setIconSize(QSize(22, 22))
        b.clicked.connect(lambda: (slot(), self.sync_guides()))
        self._guides.addWidget(b)
        return b

    def sync_guides(self) -> None:
        """Evidenzia le guide corrispondenti alle voci scelte nei menu."""
        for combo, i, b in self._guide_buttons:
            b.setChecked(combo.currentIndex() == i)

    def _nav(self, key: str, on: bool) -> None:
        """Usa il tasto sinistro per ruotare, traslare o zoomare."""
        if on:
            for k in ("orbit", "pan", "zoom"):
                if k != key:
                    self.actions_[k].setChecked(False)
            self.view.nav_mode = key
        elif self.view.nav_mode == key:
            self.view.nav_mode = None

    def escape(self) -> None:
        """Esc: esce dalla navigazione, poi svuota la selezione, poi torna a Seleziona."""
        if self.view.nav_mode:
            self.actions_[self.view.nav_mode].setChecked(False)
        elif self.tool.cancel():
            pass
        elif self.selection.refs:
            self.selection.clear()
        elif self.tool is not self.tools["select"]:
            self.set_tool("select")

    # ============================================================= selezione
    def _selection_changed(self) -> None:
        """Riallinea vista e pannelli alla nuova selezione."""
        if self.tool.whole_bodies and any(r.kind != BODY for r in self.selection.refs):
            # Lo strumento lavora su corpi interi: cliccare una faccia vale per il
            # suo corpo. `set` richiama questo metodo con la selezione convertita.
            return self.selection.set(self.selection.body_refs())
        self.view.highlight(self.selection.refs)
        self.tree.from_selection()
        self.power.refresh()
        self.props.refresh()
        n = len(self.selection)
        self.count_label.setText(f"{n} selezionat{'o' if n == 1 else 'i'}  " if n else "")
        self.tool.selection_changed()

    def _hover(self, ref) -> None:
        """Descrive nella barra di stato l'elemento sotto il cursore."""
        s = self.doc.shape_of(ref) if ref else None
        self.hover_label.setText(f"{self.doc.body(ref.body).name} · {query.describe(ref.kind, s)}   " if s else "")

    def _picked(self, ref, add: bool) -> None:
        """Clic nella vista."""
        if ref is None:
            if not add:
                self.selection.clear()
        elif add:
            self.selection.toggle(ref)
        else:
            self.selection.set([ref])

    def _double_picked(self, ref, add: bool) -> None:
        """Doppio clic: catena tangente per uno spigolo, corpo intero per una faccia."""
        if ref.kind == "edge":
            topo = self.doc.body(ref.body).topo
            refs = [Ref(ref.body, "edge", i) for i in ops.tangent_chain(topo, ref.index)]
        else:
            refs = [Ref(ref.body, BODY)]
        (self.selection.add if add else self.selection.set)(refs)

    def _view_menu(self, pos) -> None:
        """Menu contestuale della vista."""
        m = QMenu(self)
        a = self.actions_
        if self.selection.refs:
            for k in ("pull", "move", "fill"):
                m.addAction(a[k])
            m.addSeparator()
            for k in ("hide", "isolate", "color", "group", "delete"):
                m.addAction(a[k])
            m.addSeparator()
        for k in ("show_all", "fit", "home", "normal"):
            m.addAction(a[k])
        m.exec(pos)

    # ============================================================== modifiche
    def modify(self, label: str, fn, keep: bool = False) -> str | None:
        """Esegue una modifica annullabile. Restituisce il messaggio d'errore o None.

        Se `fn` solleva OpError il documento torna com'era. `keep` conserva la
        selezione: va usato solo se la geometria non cambia.
        """
        kept = list(self.selection.refs)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.doc.checkpoint(label)
        try:
            fn()
            self.doc.follow_groups()
        except ops.OpError as e:
            self.doc.discard_checkpoint()
            self.status(str(e))
            return str(e)
        except Exception:
            # Errore imprevisto: il documento va ripristinato comunque.
            self.doc.discard_checkpoint()
            raise
        finally:
            QApplication.restoreOverrideCursor()
        if not keep:
            self.selection.clear()
        self.refresh()
        if keep:
            self.selection.refs = [r for r in kept if self.doc.shape_of(r) is not None]
            self._selection_changed()
        self.status(f"{label}: fatto.")
        return None

    def refresh(self) -> None:
        """Riallinea tutta l'interfaccia al documento."""
        # Dopo un annulla la selezione può indicare elementi che non esistono più.
        self.selection.set([r for r in self.selection.refs if self.doc.shape_of(r) is not None])
        self.view.sync(self.doc)
        self.view.highlight(self.selection.refs)
        for p in (self.tree, self.groups, self.views, self.props, self.power):
            p.refresh()
        for k, text, label in (("undo", "Annulla", self.doc.undo_label()), ("redo", "Ripeti", self.doc.redo_label())):
            self.actions_[k].setEnabled(bool(label))
            self.actions_[k].setToolTip(f"{text}: {label}" if label else text)
        self.update_title()

    def update_title(self) -> None:
        """Nome del file nel titolo; il pallino segnala modifiche non salvate."""
        name = Path(self.doc.path).name if self.doc.path else self.doc.root.name
        mark = " ●" if self.doc.modified else ""
        self.setWindowTitle(f"{name}{mark} - FEM CAD")
        self.ribbon.title.setText(f"{name}{mark}")

    def _history(self, step, verb: str) -> None:
        """Annulla o ripete."""
        self.selection.clear()      # gli indici delle facce potrebbero cambiare
        label = step()
        if label:
            self.refresh()
            self.tool.selection_changed()
            self.status(f"{verb}: {label}")

    def rename(self, node_id: int, name: str) -> None:
        """Rinomina un nodo dell'albero; un nome vuoto viene ignorato."""
        if name:
            self.modify("Rinomina", lambda: setattr(self.doc.node(node_id), "name", name), keep=True)
        else:
            self.refresh()

    def activate_component(self, node_id: int) -> None:
        """Sceglie il componente che riceve i nuovi corpi."""
        self.doc.active = node_id
        self.tree.refresh()

    def new_component(self, parent_id: int) -> None:
        """Aggiunge un componente vuoto e lo attiva."""
        def run():
            """Crea il nodo sotto il genitore."""
            c = Component(self.doc.unique_name("Componente"))
            self.doc.node(parent_id).children.append(c)
            self.doc.active = c.id
        self.modify("Nuovo componente", run)

    def create_group(self) -> None:
        """Chiede un nome e crea un gruppo dalla selezione."""
        refs = list(self.selection.refs)
        if not refs:
            return self.status("Seleziona prima gli elementi da mettere nel gruppo.")
        name, ok = QInputDialog.getText(self, "Crea gruppo", "Nome:", text=f"Gruppo{len(self.doc.groups) + 1}")
        if ok and name.strip():
            self.modify("Crea gruppo", lambda: self.doc.make_group(name.strip(), refs), keep=True)
            self.docks["Gruppi"].raise_()
            self.groups.list.setCurrentRow(len(self.doc.groups) - 1)

    def copy(self) -> None:
        """Copia i corpi selezionati negli appunti dell'applicazione."""
        self._clipboard = [self.doc.body(i) for i in self.selection.bodies()]
        self.status(f"Copiati {len(self._clipboard)} corpi." if self._clipboard else "Seleziona almeno un corpo.")

    def paste(self) -> None:
        """Incolla i corpi copiati, nella stessa posizione, e li seleziona."""
        if not self._clipboard:
            return self.status("Non c'è niente da incollare.")
        new = []

        def run():
            """Aggiunge una copia di ogni corpo."""
            for b in self._clipboard:
                # Copia vera della geometria: due corpi con le stesse facce
                # confonderebbero selezione e gruppi.
                new.append(self.doc.add_copy(b, gp_Trsf()))
        self.modify("Incolla", run)
        self.selection.set([Ref(b.id, BODY) for b in new])

    def delete(self) -> None:
        """Canc: elimina i corpi selezionati; con sole facce equivale a Riempi."""
        ids = [r.body for r in self.selection.of(BODY)]
        if self.tool.remove():
            return
        if ids:
            self.modify("Elimina", lambda: [self.doc.remove(i) for i in ids])
        elif self.selection.of(FACE):
            self.tools["fill"].apply()

    def choose_color(self) -> None:
        """Cambia il colore dei corpi selezionati."""
        ids = self.selection.bodies()
        if not ids:
            return self.status("Seleziona almeno un corpo.")
        c = pick_color(self, self.doc.body(ids[0]).color)
        if c:
            self.modify("Colore", lambda: [setattr(self.doc.body(i), "color", c) for i in ids], keep=True)

    def _show_only(self, hide: bool) -> None:
        """Nasconde i corpi selezionati, oppure tutti gli altri."""
        ids = set(self.selection.bodies())
        if not ids:
            return self.status("Seleziona almeno un corpo.")

        def run():
            """Cambia la visibilità dei corpi interessati."""
            for b in self.doc.bodies():
                if (b.id in ids) == hide:
                    b.visible = False
        self.modify("Nascondi" if hide else "Isola", run)

    def show_all(self) -> None:
        """Rende visibili tutti i nodi dell'albero."""
        self.modify("Mostra tutto", lambda: [setattr(n, "visible", True) for n in (self.doc.root, *self.doc.root.walk())])

    def look_normal(self) -> None:
        """Orienta la vista di fronte alla prima faccia selezionata."""
        faces = self.selection.of(FACE)
        n = query.center_normal(self.doc.shape_of(faces[0]))[1] if faces else None
        if n is None:
            return self.status("Seleziona una faccia.")
        self.view.look_along(n)

    # =========================================================== ripara
    def _targets(self, only_solids: bool = False) -> list:
        """Corpi selezionati, o tutti se non c'è selezione.

        Con `only_solids` si saltano i corpi superficie: una riparazione su tutto
        il documento non deve fallire perché ci sono anche superfici medie.
        """
        bodies = [self.doc.body(i) for i in self.selection.bodies()] or self.doc.bodies()
        return [b for b in bodies if not (only_solids and query.is_surface(b.shape))]

    def _per_body(self, label: str, fn) -> None:
        """Applica `fn` alla geometria dei corpi e riporta come cambiano le facce."""
        bodies = self._targets(only_solids=True)
        if not bodies:
            return self.status(f"{label}: non ci sono solidi su cui lavorare.")
        before = sum(b.topo.count(FACE) for b in bodies)

        def run():
            """Sostituisce la geometria di ogni corpo."""
            for b in bodies:
                b.shape = ops.checked(fn(b.shape), label)
        if self.modify(label, run) is None:
            self.status(f"{label}: facce da {before} a {sum(b.topo.count(FACE) for b in bodies)}.")

    def heal(self) -> None:
        """Riparazione di femsimp.heal su ogni corpo."""
        self._per_body("Ripara geometria", heal.heal)

    def merge_faces(self) -> None:
        """Unione delle facce complanari (femsimp.defeature.unify)."""
        self._per_body("Unisci facce", defeature.unify)

    def check_geometry(self) -> None:
        """Seleziona i corpi non validi e mostra l'esito."""
        bodies = self._targets()
        bad = [b for b in bodies if not query.is_valid(b.shape)]
        self.selection.set([Ref(b.id, BODY) for b in bad])
        text = (f"Non validi: {', '.join(b.name for b in bad)}. Prova con Ripara geometria." if bad
                else f"Tutti i corpi controllati ({len(bodies)}) sono validi.")
        QMessageBox.information(self, "Controlla geometria", text)

    # ================================================================== file
    def _confirm_discard(self) -> bool:
        """Chiede cosa fare delle modifiche non salvate. False = l'utente annulla."""
        if not self.doc.modified:
            return True
        B = QMessageBox
        ans = B.question(self, "Modifiche non salvate", "Vuoi salvare le modifiche?", B.Save | B.Discard | B.Cancel)
        return self.save() if ans == B.Save else ans == B.Discard

    def _load(self, doc: Document) -> None:
        """Sostituisce il documento corrente."""
        self.selection.clear()
        self.view.set_section(None)
        self.session.drop()
        self.doc = doc
        self.refresh()
        self.set_tool("select")

    def new_document(self) -> None:
        """Documento vuoto."""
        if self._confirm_discard():
            self._load(Document())

    def _dir(self) -> str:
        """Ultima cartella usata."""
        return self._settings.value("dir", str(Path.home()))

    def open_dialog(self) -> None:
        """Sceglie un file e lo apre."""
        path, _ = QFileDialog.getOpenFileName(self, "Apri", self._dir(), files.OPEN_FILTER)
        if path and self._confirm_discard():
            self.open_path(path)

    def _read(self, fn, path):
        """Legge un file mostrando l'attesa; in caso di errore avvisa e dà None."""
        self._settings.setValue("dir", str(Path(path).parent))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return fn(path)
        except CadIOError as e:
            error = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.warning(self, "Apri", error)
        return None

    def open_path(self, path: str) -> None:
        """Apre il file indicato."""
        doc = self._read(files.open_document, path)
        if doc:
            self._load(doc)
            self.status(f"Aperto {path}: {len(doc.bodies())} corpi.")

    def insert_dialog(self) -> None:
        """Aggiunge il contenuto di un file al componente attivo."""
        path, _ = QFileDialog.getOpenFileName(self, "Inserisci file", self._dir(), "Modelli CAD (*.step *.stp *.brep)")
        tree = self._read(files.load_tree, path) if path else None
        if tree:
            self.modify("Inserisci file", lambda: self.doc.active_component().children.append(tree))
            self.view.fit()

    def save(self, ask: bool = False) -> bool:
        """Salva; chiede il nome la prima volta o se `ask`. False se non ha salvato."""
        path = self.doc.path
        if ask or not path:
            start = str(Path(self._dir()) / (Path(path).stem if path else self.doc.root.name))
            path, flt = QFileDialog.getSaveFileName(self, "Salva con nome", start, files.SAVE_FILTER)
            if not path:
                return False
            if not Path(path).suffix:
                path += ".femcad" if "femcad" in flt else ".step" if "step" in flt else ".brep"
        try:
            files.save_document(self.doc, path)
        except (CadIOError, OSError) as e:
            QMessageBox.warning(self, "Salva", str(e))
            return False
        self.doc.path, self.doc.modified = path, False
        self._settings.setValue("dir", str(Path(path).parent))
        self.update_title()
        # Gli altri formati non hanno dove mettere gruppi e viste: va detto.
        lost = (self.doc.groups or self.doc.views) and not path.lower().endswith(".femcad")
        self.status(f"Salvato {path}" + (": gruppi e viste si conservano solo nel formato .femcad" if lost else ""))
        return True

    def export_image(self) -> None:
        """Salva la vista corrente come PNG."""
        path, _ = QFileDialog.getSaveFileName(self, "Esporta immagine", self._dir(), "Immagine PNG (*.png)")
        if path:
            path = path if path.lower().endswith(".png") else path + ".png"
            ok = self.view.snapshot(path)
            self.status(f"Immagine salvata in {path}" if ok else "Immagine non salvata.")

    def about(self) -> None:
        """Informazioni sull'applicazione."""
        QMessageBox.about(self, "FEM CAD", f"<b>FEM CAD</b>, interfaccia di FEM Simplifier {__version__}"
                                           "<br>Geometria e vista 3D: Open CASCADE. Interfaccia: Qt.")

    # ========================================================= eventi finestra
    def dragEnterEvent(self, e):
        """Accetta i file trascinati sulla finestra."""
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        """Apre il primo file trascinato."""
        path = e.mimeData().urls()[0].toLocalFile()
        if path and self._confirm_discard():
            self.open_path(path)

    def closeEvent(self, e):
        """Chiede conferma se ci sono modifiche e salva la disposizione dei pannelli."""
        if not self._confirm_discard():
            return e.ignore()
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("state", self.saveState(self.LAYOUT_VERSION))
        e.accept()
