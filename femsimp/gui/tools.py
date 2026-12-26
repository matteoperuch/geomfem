"""Strumenti interattivi: ciò che succede quando si clicca o si trascina nella vista.

Ogni strumento è una classe derivata da `Tool`. Il pannello Opzioni mostra il suo
modulo di parametri; la striscia accanto alla vista mostra le sue guide.

Ciclo di vita:
    activate            lo strumento diventa quello corrente
    selection_changed   la selezione è cambiata (anche subito dopo activate)
    drag_start/move/end trascinamento col tasto sinistro nella vista
    apply               pulsante Applica o tasto Invio
    deactivate          si passa a un altro strumento

Per aggiungerne uno: scrivi la classe qui, aggiungila a TOOLS in fondo al file
e mettila in un gruppo del ribbon in main_window.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from OCP.AIS import (AIS_Manipulator, AIS_ManipulatorObjectSequence, AIS_MM_Rotation,
                     AIS_MM_Scaling, AIS_MM_Translation, AIS_MM_TranslationPlane)
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeVertex
from OCP.gp import gp_Ax1, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec

from .. import beams, midsurface as ms, thinwalls
from ..assembly import solids
from . import ops, power, query, theme
from .document import BODY, EDGE, FACE, PALETTE, Component, Ref
from .files import compound, save_beam_table
from .icons import icon

AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


class Number(QDoubleSpinBox):
    """Campo numerico che accetta sia il punto sia la virgola come decimale.

    Con le impostazioni italiane Qt leggerebbe "2.5" come 25, perché il punto
    separa le migliaia: un errore silenzioso e pericoloso. Qui il punto è sempre
    il decimale e la virgola viene convertita.
    """

    def __init__(self, value=0.0, lo=-1e6, hi=1e6, step=1.0, suffix=" mm", decimals=3):
        super().__init__()
        loc = QLocale(QLocale.C)
        loc.setNumberOptions(QLocale.OmitGroupSeparator)
        self.setLocale(loc)
        self.setDecimals(decimals)
        self.setRange(lo, hi)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setValue(value)

    def validate(self, s, pos):
        """Accetta la virgola durante la digitazione."""
        return super().validate(s.replace(",", "."), pos) if s else (QValidator.Intermediate, s, pos)

    def valueFromText(self, s):
        """Converte il testo in numero, trattando la virgola come punto."""
        return super().valueFromText(s.replace(",", "."))

    def textFromValue(self, v):
        """Numero senza zeri finali."""
        return f"{v:.{self.decimals()}f}".rstrip("0").rstrip(".") if self.decimals() else f"{v:.0f}"


class Tool:
    """Classe base. `win` è la finestra principale (documento, vista, selezione)."""

    key = ""            # identificativo, uguale al nome dell'icona se non indicato
    title = ""          # nome mostrato nell'interfaccia
    hint = ""           # istruzione mostrata nella vista e nel pannello
    apply_text = "Applica"
    draws = False           # True: clic e movimenti nella vista servono a disegnare (vedi sketch_tools)
    whole_bodies = False    # True: lo strumento agisce su corpi interi, non su facce o spigoli

    def __init__(self, win):
        self.win = win
        self.guides: list[QComboBox] = []     # menu ripetuti nella striscia delle guide
        self.panel = QWidget()
        self._lay = QVBoxLayout(self.panel)
        self._lay.setContentsMargins(10, 8, 10, 8)
        self._lay.addWidget(QLabel(self.title, objectName="toolTitle"))
        self._lay.addWidget(QLabel(self.hint, objectName="hint", wordWrap=True))
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self._lay.addLayout(self.form)
        self.build()
        self.message = QLabel(objectName="result", wordWrap=True)
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.message.hide()
        self._lay.addWidget(self.message)
        if self.apply_text:
            self.button = QPushButton(self.apply_text, objectName="primary")
            self.button.clicked.connect(self.apply)
            self._lay.addWidget(self.button)
        self._lay.addStretch(1)

    # ------------------------------------------- costruzione del pannello
    def build(self) -> None:
        """Aggiunge i campi dello strumento a `self.form`."""

    def number(self, label, *args, **kw) -> Number:
        """Campo numerico con etichetta; ogni modifica aggiorna l'anteprima."""
        w = Number(*args, **kw)
        w.valueChanged.connect(lambda _: self.update_preview())
        self.form.addRow(label, w)
        return w

    def integer(self, label, value, lo, hi) -> QSpinBox:
        """Campo per un numero intero."""
        w = QSpinBox(minimum=lo, maximum=hi, value=value)
        w.valueChanged.connect(lambda _: self.update_preview())
        self.form.addRow(label, w)
        return w

    def choice(self, label, items, guide=False) -> QComboBox:
        """Menu a tendina. `items`: (testo, valore, icona). `guide` lo ripete accanto alla vista."""
        w = QComboBox()
        for name, value, ico in items:
            w.addItem(icon(ico), name, value) if ico else w.addItem(name, value)
        w.currentIndexChanged.connect(lambda _: self.update_preview())
        self.form.addRow(label, w)
        if guide:
            self.guides.append(w)
            w.currentIndexChanged.connect(lambda _: self.win.sync_guides())
        return w

    def check(self, label, on=False) -> QCheckBox:
        """Casella di spunta."""
        w = QCheckBox(label, checked=on)
        w.toggled.connect(lambda _: self.update_preview())
        self.form.addRow(w)
        return w

    def say(self, message: str = "", warn: bool = False) -> None:
        """Scrive un risultato o un avviso nel pannello; vuoto lo nasconde."""
        self.message.setObjectName("warning" if warn else "result")
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        self.message.setText(message)
        self.message.setVisible(bool(message))

    # ------------------------------------------------------- comportamento
    def activate(self) -> None:
        """Lo strumento diventa quello corrente."""
        self.say()
        self.selection_changed()

    def deactivate(self) -> None:
        """Lo strumento viene lasciato: toglie le anteprime."""
        self.win.view.set_preview()

    def selection_changed(self) -> None:
        """Reagisce a una nuova selezione."""
        self.update_preview()

    def update_preview(self) -> None:
        """Ridisegna l'anteprima con i parametri correnti."""

    def drag_start(self, x, y, ref) -> bool:
        """True se lo strumento prende in carico il trascinamento."""
        return False

    def drag_move(self, x, y) -> None:
        """Movimento durante il trascinamento."""

    def drag_end(self) -> None:
        """Fine del trascinamento."""

    def apply(self) -> None:
        """Esegue l'operazione."""

    def cancel(self) -> bool:
        """Esc: interrompe l'operazione in corso. False se non c'è niente da interrompere."""
        return False

    def remove(self) -> bool:
        """Canc: True se lo strumento lo gestisce da solo."""
        return False

    # ------------------------------------------------------------- utilità
    def bodies(self) -> list:
        """Corpi coinvolti dalla selezione."""
        doc = self.win.doc
        return [b for b in map(doc.body, self.win.selection.bodies()) if b]

    def modify(self, label: str, fn) -> bool:
        """Esegue `fn` come modifica annullabile; mostra l'errore se non riesce."""
        self.win.view.set_preview()
        error = self.win.modify(label, fn)
        self.say(error or "", warn=True)
        return error is None


class PlaneTool(Tool):
    """Base per gli strumenti che usano un piano parallelo agli assi."""

    def plane_fields(self) -> None:
        """Campi comuni: orientamento e posizione del piano."""
        self.axis = self.choice("Piano perpendicolare a", [(a, a, None) for a in AXES], guide=False)
        self.pos = self.number("Posizione", 0.0)

    def center_plane(self) -> None:
        """Porta il piano al centro dei corpi selezionati, o del modello."""
        b = [query.bbox(x.shape) for x in self.bodies() or self.win.doc.bodies()]
        b = [x for x in b if x]
        if b:
            i = "XYZ".index(self.axis.currentData())
            self.pos.setValue(round((min(x[i] for x in b) + max(x[i + 3] for x in b)) / 2, 3))

    def plane(self) -> tuple[gp_Pnt, gp_Dir]:
        """Punto e normale del piano scelto."""
        d = AXES[self.axis.currentData()]
        return gp_Pnt(*(c * self.pos.value() for c in d)), gp_Dir(*d)

    def plane_shape(self):
        """Rettangolo del piano, un po' più grande del modello, per l'anteprima."""
        b = self.win.view.scene_box()
        if not b:
            return None
        o, n = self.plane()
        c = gp_Pnt(*((b[i] + b[i + 3]) / 2 for i in range(3)))
        # Centro del modello proiettato sul piano.
        c.Translate(gp_Vec(n).Multiplied(gp_Vec(c, o).Dot(gp_Vec(n))))
        r = 0.6 * math.dist(b[:3], b[3:])
        return BRepBuilderAPI_MakeFace(gp_Pln(c, n), -r, r, -r, r).Face()

    def update_preview(self):
        """Mostra il piano."""
        f = self.plane_shape()
        self.win.view.set_preview([(f, theme.HOVER)] if f else [])


# ======================================================================
# Seleziona, Tira, Sposta, Riempi
# ======================================================================

class SelectTool(Tool):
    """Strumento predefinito: sola selezione."""
    key, title, apply_text = "select", "Seleziona", ""
    hint = ("Clic per selezionare, Ctrl per aggiungere. Doppio clic su uno spigolo prende la catena "
            "tangente, su una faccia il corpo.")

    def build(self):
        """Comportamento del rettangolo di selezione."""
        self.box = self.choice("Rettangolo", [("Solo elementi racchiusi", False, None),
                                              ("Anche elementi toccati", True, None)])

    def update_preview(self):
        """Passa l'opzione alla vista."""
        self.win.view.box_touching = bool(self.box.currentData())


class PullTool(Tool):
    """Tira: estrude facce, cambia il raggio dei cilindri, raccorda o smussa spigoli."""
    key, title = "pull", "Tira"
    hint = "Seleziona una faccia, una regione di schizzo o uno spigolo e trascina, oppure scrivi il valore."

    def build(self):
        """Valore, modalità per le facce e per gli spigoli, scatto."""
        self.value = self.number("Valore", 0.0, step=0.5)
        self.face_mode = self.choice("Facce", [("Automatico", "auto", "pull"), ("Aggiungi", "add", "combine"),
                                               ("Taglia", "cut", "split"), ("Nuovo corpo", "new", "body")], guide=True)
        self.edge_mode = self.choice("Spigoli", [("Raccordo", "round", "round"),
                                                 ("Smusso", "chamfer", "chamfer")], guide=True)
        self.snap = self.check("Scatta a valori tondi", True)
        self._plans: dict = {}      # effetto dell'estrusione di uno schizzo, per non ricalcolarlo a ogni movimento

    def activate(self):
        """Subito dopo uno schizzo con una sola regione, la prende senza bisogno di cliccarla."""
        s = self.win.session
        b, s.last = self.win.doc.body(s.last) if s.last else None, None
        if b and not self.win.selection.refs and b.topo.count(FACE) == 1:
            self.win.selection.set([Ref(b.id, FACE, 1)])
        super().activate()

    def _faces(self) -> list:
        """Facce scelte; uno schizzo selezionato per intero vale per tutte le sue regioni."""
        doc, sel = self.win.doc, self.win.selection
        whole = [doc.body(r.body) for r in sel.of(BODY)]
        return sel.of(FACE) + [Ref(b.id, FACE, i) for b in whole if b.sketch
                               for i in range(1, b.topo.count(FACE) + 1)]

    def _solids(self) -> list:
        """Solidi visibili, su cui può agire l'estrusione di uno schizzo."""
        doc = self.win.doc
        return [b for b in doc.bodies() if doc.is_shown(b.id) and not query.is_surface(b.shape)]

    def _plan(self, face, v) -> tuple:
        """Effetto dell'estrusione di una regione: (operazione, corpi)."""
        found = self._solids()
        op, hit = ops.region_targets(face, v, self.face_mode.currentData(), [b.shape for b in found])
        return op, [found[k] for k in hit]

    def selection_changed(self):
        """Una selezione nuova riparte da zero."""
        self._plans = {}
        self.value.setValue(0)
        self.say()
        self.update_preview()

    def update_preview(self):
        """Estrusione in verde (aggiunge) o rosso (toglie); per il resto solo la quota."""
        sel, v = self.win.selection, self.value.value()
        faces, edges = self._faces(), sel.of(EDGE)
        self.button.setEnabled(bool(faces or edges) and abs(v) > 1e-6)
        if not (faces or edges) or abs(v) < 1e-6:
            return self.win.view.set_preview()
        shapes, at = [], None
        for r in faces:
            f = self.win.doc.shape_of(r)
            at, n = query.center_normal(f)
            if query.surface(f)["type"] == "Piano":
                mode = self.face_mode.currentData()
                cut = mode == "cut" or (mode == "auto" and v < 0)
                if self.win.doc.body(r.body).sketch and mode == "auto":
                    key = r, v > 0
                    if key not in self._plans:
                        self._plans[key] = self._plan(f, v)[0]
                    cut = self._plans[key] == "cut"
                shapes.append((ops.prism(f, v), theme.PREVIEW_CUT if cut else theme.PREVIEW))
                at = at.Translated(gp_Vec(n).Multiplied(v))
        if at is None:
            from ..recognize import edge_mid_point
            at = edge_mid_point(self.win.doc.shape_of(edges[0]))
        prefix = "" if faces else "R " if self.edge_mode.currentData() == "round" else "Smusso "
        self.win.view.set_preview(shapes, label=f"{prefix}{v:.4g} mm", at=at)

    def drag_start(self, x, y, ref):
        """Parte da una faccia o da uno spigolo; se non è selezionato lo seleziona."""
        if ref is None or ref.kind not in (FACE, EDGE):
            return False
        if ref not in self.win.selection.refs:
            self.win.selection.set([ref])
        shape = self.win.doc.shape_of(ref)
        self._origin = None
        if ref.kind == FACE:
            p, n = query.center_normal(shape)
            if n is None:
                return False
            self._origin, self._dir = p, n
        self._x, self._y = x, y
        return True

    def drag_move(self, x, y):
        """Traduce il movimento in distanza e aggiorna l'anteprima."""
        view = self.win.view
        px = view.pixel_size()
        dx, dy = x - self._x, y - self._y
        if self._origin is None:        # spigolo: conta quanto ci si allontana
            v = math.hypot(dx, dy) * px * 0.5
        else:
            v = view.drag_along(self._origin, self._dir, dx, dy)
        if self.snap.isChecked():
            # Scatto di 1, 2 o 5 per una potenza di dieci, circa 6 pixel.
            raw = 6 * px
            p10 = 10 ** math.floor(math.log10(raw))
            step = next(k * p10 for k in (1, 2, 5, 10) if k * p10 >= raw * 0.999)
            v = round(v / step) * step
        self.value.setValue(v)

    def drag_end(self):
        """Rilasciando il tasto si applica."""
        if abs(self.value.value()) > 1e-6:
            self.apply()

    def apply(self):
        """Modifica i corpi interessati, uno alla volta."""
        doc, v = self.win.doc, self.value.value()
        faces, edges = self._faces(), self.win.selection.of(EDGE)
        if not (faces or edges) or abs(v) < 1e-6:
            return self.say("Seleziona una faccia o uno spigolo e indica un valore.", True)
        if any(doc.body(r.body).sketch for r in edges):
            return self.say("Di uno schizzo si tirano le regioni chiuse: seleziona una faccia azzurra.", True)
        mode = self.face_mode.currentData()
        regions = [r for r in faces if doc.body(r.body).sketch]
        faces = [r for r in faces if r not in regions]

        def run():
            """Calcola prima tutti i risultati, poi li assegna ai corpi."""
            self._pull_regions(regions, v)
            for bid in dict.fromkeys(r.body for r in faces + edges):
                b = doc.body(bid)
                shape = b.shape
                fs = [b.topo.sub(FACE, r.index) for r in faces if r.body == bid]
                es = [b.topo.sub(EDGE, r.index) for r in edges if r.body == bid]
                if es:
                    fn = ops.round_edges if self.edge_mode.currentData() == "round" else ops.chamfer_edges
                    shape = fn(shape, es, abs(v))
                for f in fs if not es else []:
                    if mode == "new":
                        doc.add_body(ops.pull_face(shape, f, v, "new"), parent=doc.parent(bid))
                    else:
                        shape = ops.pull_face(shape, f, v, mode)
                b.shape = shape
        if faces and edges and {r.body for r in faces} & {r.body for r in edges}:
            return self.say("Seleziona solo facce oppure solo spigoli dello stesso corpo.", True)
        if self.modify("Tira", run):
            self.value.setValue(0)

    def _pull_regions(self, regions, v):
        """Estrude le regioni di schizzo. Quelle con lo stesso effetto si uniscono in un pezzo solo."""
        doc, plans = self.win.doc, {}
        for r in regions:
            f = doc.shape_of(r)
            op, hit = self._plan(f, v)
            plans.setdefault((op, tuple(b.id for b in hit)), []).append((r.body, ops.prism(f, v)))
        for (op, ids), items in plans.items():
            tool = ops.combine(items[0][1], [p for _, p in items[1:]], "unite")
            if op == "new":
                for s in solids(tool):      # regioni separate danno corpi separati
                    doc.add_body(s, parent=doc.parent(items[0][0]))
            for i in ids:
                b = doc.body(i)
                b.shape = ops.combine(b.shape, [tool], "unite" if op == "add" else "subtract")
        # Lo schizzo usato si nasconde, ma resta modificabile.
        for i in {r.body for r in regions}:
            doc.body(i).visible = False


class MoveTool(Tool):
    """Sposta: trascina la terna oppure scrivi spostamento e rotazione."""
    key, title, whole_bodies = "move", "Sposta", True
    hint = "Seleziona uno o più corpi, poi trascina le frecce o gli archi della terna."

    def build(self):
        """Spostamento, rotazione attorno al centro e copia."""
        self.d = [self.number(f"Spostamento {a}", 0.0) for a in AXES]
        self.rot_axis = self.choice("Ruota attorno a", [(a, a, None) for a in ("Z", "X", "Y")])
        self.angle = self.number("Angolo", 0.0, -360, 360, 5, "°")
        self.copy = self.check("Crea una copia")
        self._man = None
        self._trsf = None

    def deactivate(self):
        """Toglie la terna."""
        self._detach()
        super().deactivate()

    def _detach(self):
        """Stacca il manipolatore dai corpi."""
        if self._man is not None:
            self._man.Detach()
            self.win.view.ctx.Remove(self._man, False)
            self._man = None

    def selection_changed(self):
        """Aggancia la terna ai corpi selezionati."""
        self._detach()
        view = self.win.view
        shown = [a for a in map(view.ais_of, self.win.selection.bodies()) if a is not None]
        if shown:
            objs = AIS_ManipulatorObjectSequence()
            for a in shown:
                objs.Append(a)
            m = AIS_Manipulator()
            m.SetPart(AIS_MM_Scaling, False)      # la scala non serve in uno spostamento
            m.SetModeActivationOnDetection(True)  # la manopola si attiva passandoci sopra
            m.Attach(objs)
            for mode in (AIS_MM_Translation, AIS_MM_Rotation, AIS_MM_TranslationPlane):
                m.EnableMode(mode)
            self._man = m
        self.button.setEnabled(self._man is not None)
        view.redraw()

    def drag_start(self, x, y, ref):
        """Prende il trascinamento solo se parte da una manopola."""
        if self._man is None or not self._man.HasActiveMode():
            return False
        self._man.StartTransform(x, y, self.win.view.view)
        self._trsf = None
        self.win.view.highlight([])      # l'evidenziazione non seguirebbe il corpo
        return True

    def drag_move(self, x, y):
        """Muove i corpi sullo schermo; la geometria cambia solo alla fine."""
        self._trsf = self._man.Transform(x, y, self.win.view.view)
        t = self._trsf.TranslationPart()
        self.say(f"Spostamento: {t.X():.4g}; {t.Y():.4g}; {t.Z():.4g} mm")
        self.win.view.redraw()

    def drag_end(self):
        """Applica alla geometria la trasformazione vista sullo schermo."""
        trsf = self._trsf
        # False: gli oggetti tornano al loro posto; la posizione nuova sta
        # nella shape trasformata, altrimenti si sommerebbe due volte.
        self._man.StopTransform(False)
        if trsf is not None:
            self._commit(trsf)
        self.win.view.highlight(self.win.selection.refs)

    def apply(self):
        """Applica i valori scritti: prima la rotazione, poi lo spostamento."""
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(*(w.value() for w in self.d)))
        if self.angle.value():
            boxes = [query.bbox(b.shape) for b in self.bodies()]
            c = [(min(b[i] for b in boxes) + max(b[i + 3] for b in boxes)) / 2 for i in range(3)]
            r = gp_Trsf()
            r.SetRotation(gp_Ax1(gp_Pnt(*c), gp_Dir(*AXES[self.rot_axis.currentData()])),
                          math.radians(self.angle.value()))
            t = t.Multiplied(r)
        self._commit(t)

    def _commit(self, trsf):
        """Trasforma i corpi selezionati o ne crea una copia spostata."""
        doc, bodies = self.win.doc, self.bodies()
        new = []

        def run():
            """Applica la trasformazione a ogni corpo."""
            for b in bodies:
                if self.copy.isChecked():
                    new.append(doc.add_copy(b, trsf, doc.parent(b.id)))
                else:
                    b.move(trsf)
        self._detach()
        if self.modify("Sposta", run):
            for w in (*self.d, self.angle):
                w.setValue(0)
        self.win.selection.set([Ref(b.id, BODY) for b in new or bodies])
        self.selection_changed()


class FillTool(Tool):
    """Riempi: rimuove fori, raccordi e sporgenze richiudendo il solido."""
    key, title, apply_text = "fill", "Riempi", "Riempi"
    hint = "Seleziona le facce del foro, del raccordo o della sporgenza da togliere, poi premi Riempi."

    def update_preview(self):
        """Conta le facce che verranno rimosse."""
        n = len(self.win.selection.of(FACE))
        self.button.setEnabled(n > 0)
        if n:
            self.say(f"Facce da rimuovere: {n}")

    def apply(self):
        """Rimuove le facce selezionate da ogni corpo."""
        doc, faces = self.win.doc, self.win.selection.of(FACE)
        if not faces:
            return self.say("Seleziona almeno una faccia.", True)

        def run():
            """Un solo defeaturing per corpo, con tutte le sue facce."""
            for bid in dict.fromkeys(r.body for r in faces):
                b = doc.body(bid)
                b.shape = ops.fill(b.shape, [r.index for r in faces if r.body == bid])
        if self.modify("Riempi", run):
            self.say(f"Rimosse {len(faces)} facce.")


# ======================================================================
# Combina, Dividi, Svuota, Specchio, Serie
# ======================================================================

class CombineTool(Tool):
    """Booleane tra corpi."""
    key, title, whole_bodies = "combine", "Combina", True
    hint = "Il primo corpo selezionato è la destinazione, gli altri sono gli utensili."

    def build(self):
        """Tipo di operazione."""
        self.op = self.choice("Operazione", [("Unisci", "unite", "combine"), ("Sottrai", "subtract", "split"),
                                             ("Interseca", "intersect", "interference")], guide=True)
        self.keep = self.check("Mantieni gli utensili")

    def update_preview(self):
        """Riepiloga destinazione e utensili."""
        b = self.bodies()
        self.button.setEnabled(len(b) > 1)
        if b:
            self.say(f"Destinazione: {b[0].name}\nUtensili: {', '.join(x.name for x in b[1:]) or 'nessuno'}")

    def apply(self):
        """Esegue la booleana e, se richiesto, elimina gli utensili."""
        doc, b = self.win.doc, self.bodies()
        if len(b) < 2:
            return self.say("Servono almeno due corpi.", True)

        def run():
            """Sostituisce la geometria della destinazione."""
            b[0].shape = ops.combine(b[0].shape, [x.shape for x in b[1:]], self.op.currentData())
            if not self.keep.isChecked():
                for x in b[1:]:
                    doc.remove(x.id)
        self.modify("Combina", run)


class SplitTool(PlaneTool):
    """Divide corpi, facce o lati."""
    key, title, apply_text = "split", "Dividi", "Dividi"
    hint = ("Scegli cosa dividere e con che cosa. Con Superficie: seleziona ciò che va diviso, poi "
            "Ctrl + clic sulla faccia, sulla superficie o sullo schizzo che taglia.")

    def build(self):
        """Oggetto, taglio e posizione; restano visibili solo i campi che servono."""
        self.what = self.choice("Dividi", [("Corpo", BODY, "body"), ("Faccia", FACE, "face"), ("Lato", EDGE, "edge")],
                                guide=True)
        self.how = self.choice("Con", [("Piano", "plane", "split"), ("Superficie", "surface", "midsurface")], guide=True)
        self.plane_fields()
        self.axis.currentIndexChanged.connect(lambda _: self.center_plane())
        self.extend = self.check("Prolunga la superficie", True)
        self.where = self.choice("Posizione", [("Parti uguali", "parts", None), ("Percentuale", "ratio", None),
                                               ("Distanza", "length", None)])
        self.parts = self.integer("Parti", 2, 2, 1000)
        self.ratio = self.number("Percentuale", 50.0, 0.0, 100.0, 5.0, " %")
        self.dist = self.number("Distanza", 10.0, 0.0)
        self.flip = self.check("Misura dall'altro estremo")

    @property
    def whole_bodies(self) -> bool:
        """Solo il taglio di corpi con un piano ragiona per corpi interi."""
        return self.what.currentData() == BODY and self.how.currentData() == "plane"

    def _show_fields(self):
        """Nasconde i campi che non riguardano la scelta corrente."""
        edge, plane = self.what.currentData() == EDGE, self.how.currentData() == "plane"
        at = self.where.currentData()
        for w, on in ((self.how, not edge), (self.axis, not edge and plane), (self.pos, not edge and plane),
                      (self.extend, not edge and not plane), (self.where, edge), (self.parts, edge and at == "parts"),
                      (self.ratio, edge and at == "ratio"), (self.dist, edge and at == "length"),
                      (self.flip, edge and at != "parts")):
            self.form.setRowVisible(w, on)

    def _usable(self, body) -> bool:
        """Schizzi e travi hanno dati propri che una divisione della shape lascerebbe indietro."""
        return body.sketch is None and body.beam is None

    def _targets(self) -> list:
        """Ciò che va diviso: corpi, oppure riferimenti a facce o lati."""
        doc, sel, what = self.win.doc, self.win.selection.refs, self.what.currentData()
        # Con una superficie l'ultimo elemento selezionato è il taglio. Una faccia
        # sola vale per tutti e due: divide il suo stesso corpo.
        if what != EDGE and self.how.currentData() == "surface":
            alone = what == BODY and len(sel) == 1 and sel[0].kind == FACE and self._usable(doc.body(sel[0].body))
            sel = sel if alone else sel[:-1]
        if what == BODY:
            return [b for b in map(doc.body, dict.fromkeys(r.body for r in sel)) if self._usable(b)]
        return [r for r in sel if r.kind == what and self._usable(doc.body(r.body))]

    def _cutter(self, shape):
        """Superficie di taglio per una shape; OpError se la selezione non ne indica una."""
        if self.how.currentData() == "plane":
            return ops.cutting_plane(shape, *self.plane())
        doc, sel = self.win.doc, self.win.selection.refs
        r = sel[-1] if sel else None
        b = doc.body(r.body) if r else None
        if b and b.sketch:
            return ops.curtain(b.shape, b.sketch.normal, shape)
        if r and r.kind == FACE:
            f = doc.shape_of(r)
            return ops.extended(f, shape) if self.extend.isChecked() else f
        if r and r.kind == BODY and query.is_surface(b.shape) and not query.is_line(b.shape):
            return b.shape
        raise ops.OpError("Dividi: come taglio scegli una faccia, un corpo superficie o uno schizzo.")

    def _points(self) -> dict:
        """Punti di divisione dei lati scelti, per corpo."""
        at = self.where.currentData()
        value = {"parts": self.parts, "ratio": self.ratio, "length": self.dist}[at].value()
        out: dict = {}
        for r in self._targets():
            out.setdefault(r.body, []).extend(
                ops.edge_points(self.win.doc.shape_of(r), at, value, self.flip.isChecked()))
        return out

    def center_plane(self) -> None:
        """Il piano parte dal centro di ciò che si divide."""
        if self.what.currentData() != FACE or not self.win.selection.of(FACE):
            return super().center_plane()
        b = [query.bbox(self.win.doc.shape_of(r)) for r in self.win.selection.of(FACE)]
        i = "XYZ".index(self.axis.currentData())
        self.pos.setValue(round((min(x[i] for x in b) + max(x[i + 3] for x in b)) / 2, 3))

    def selection_changed(self):
        """Riporta il piano al centro della selezione."""
        self.center_plane()
        self.update_preview()

    def update_preview(self):
        """Mostra il piano, la superficie prolungata o i punti sul lato."""
        self._show_fields()
        view, what, targets = self.win.view, self.what.currentData(), self._targets()
        self.button.setEnabled(bool(targets))
        self.say()
        view.set_preview()
        if what == EDGE:
            try:
                points = [p for ps in self._points().values() for p in ps]
            except ops.OpError as e:
                return self.say(str(e), True)
            if points:
                view.set_preview(lines=[compound([BRepBuilderAPI_MakeVertex(p).Vertex() for p in points])],
                                 rgb=theme.PREVIEW_CUT)
            return
        if self.how.currentData() == "plane":
            return super().update_preview()
        if not self.win.selection.refs:
            return
        try:
            first = targets[0] if targets else None
            cutter = self._cutter(first.shape if what == BODY else self.win.doc.shape_of(first)) if first else None
        except ops.OpError as e:
            return self.say(str(e), True)
        if cutter is None:
            return self.say("Ora Ctrl + clic sulla superficie che taglia.")
        names = ", ".join(b.name for b in targets) if what == BODY else f"{len(targets)} facc{'ia' if len(targets) == 1 else 'e'}"
        last = self.win.doc.body(self.win.selection.refs[-1].body)
        self.say(f"Da dividere: {names}\nTaglio: {last.name}")
        near = first.shape if what == BODY else self.win.doc.body(first.body).shape
        view.set_preview([(ops.around(cutter, near), theme.HOVER)])

    def apply(self):
        """Il corpo originale diventa il primo pezzo, gli altri si aggiungono accanto."""
        doc, what, targets = self.win.doc, self.what.currentData(), self._targets()
        if not targets:
            return self.say("Seleziona " + {BODY: "almeno un corpo.", FACE: "almeno una faccia.",
                                            EDGE: "almeno un lato."}[what], True)

        def bodies():
            """Divide ogni corpo selezionato."""
            # Il taglio si calcola prima: la faccia che lo definisce può stare sul corpo da dividere.
            cuts = [(b, self._cutter(b.shape)) for b in targets]
            for b, cutter in cuts:
                first, *rest = ops.split_body(b.shape, cutter)
                b.shape = first
                for s in rest:
                    doc.add_body(s, doc.unique_name(b.name + "_"), doc.parent(b.id), material=b.material,
                                 thickness=b.thickness, opacity=b.opacity)

        def faces():
            """Divide le facce di ogni corpo in una volta sola."""
            cuts = [(doc.body(i), self._cutter(doc.body(i).shape)) for i in dict.fromkeys(r.body for r in targets)]
            for b, cutter in cuts:
                b.shape = ops.split_faces(b.shape, [r.index for r in targets if r.body == b.id], cutter)

        def edges():
            """Aggiunge i vertici ai lati."""
            for i, points in self._points().items():
                doc.body(i).shape = ops.split_edges(doc.body(i).shape, points)

        if self.modify("Dividi", {BODY: bodies, FACE: faces, EDGE: edges}[what]):
            self.say("Diviso.")


class ShellTool(Tool):
    """Svuota un solido."""
    key, title, apply_text = "shell", "Svuota", "Svuota"
    hint = "Seleziona le facce da aprire e indica lo spessore delle pareti."

    def build(self):
        """Spessore."""
        self.t = self.number("Spessore", 2.0, 0.001, 1e6, 0.5)

    def update_preview(self):
        """Il comando richiede almeno una faccia."""
        self.button.setEnabled(bool(self.win.selection.of(FACE)))

    def apply(self):
        """Svuota ogni corpo che ha facce selezionate."""
        doc, faces = self.win.doc, self.win.selection.of(FACE)

        def run():
            """Un solo svuotamento per corpo, con tutte le facce aperte."""
            for bid in dict.fromkeys(r.body for r in faces):
                b = doc.body(bid)
                b.shape = ops.shell(b.shape, [b.topo.sub(FACE, r.index) for r in faces if r.body == bid],
                                    self.t.value())
        if faces:
            self.modify("Svuota", run)


class MirrorTool(PlaneTool):
    """Copia speculare."""
    key, title, apply_text = "mirror", "Specchio", "Specchia"
    whole_bodies = True
    hint = "Seleziona i corpi e il piano di simmetria."

    def build(self):
        """Piano e copia."""
        self.plane_fields()
        self.copy = self.check("Mantieni l'originale", True)

    def selection_changed(self):
        """Attiva il comando se c'è almeno un corpo."""
        self.button.setEnabled(bool(self.bodies()))
        self.update_preview()

    def apply(self):
        """Crea la copia speculare, oppure specchia il corpo stesso."""
        doc, bodies = self.win.doc, self.bodies()

        def run():
            """Specchia ogni corpo selezionato."""
            t = ops.reflection(*self.plane())
            for b in bodies:
                if self.copy.isChecked():
                    b = doc.add_copy(b, t, doc.parent(b.id))
                else:
                    b.move(t)
                if not query.is_surface(b.shape):
                    ops.checked(b.shape, "Specchio")
        if bodies:
            self.modify("Specchio", run)


class PatternTool(Tool):
    """Serie lineare di corpi."""
    key, title, apply_text = "pattern", "Serie lineare", "Crea serie"
    whole_bodies = True
    hint = "Seleziona i corpi da ripetere, la direzione, il passo e il numero totale."

    def build(self):
        """Direzione, passo e numero."""
        self.axis = self.choice("Direzione", [(a, a, None) for a in AXES])
        self.step = self.number("Passo", 20.0)
        self.n = self.integer("Numero totale", 3, 2, 200)

    def _offsets(self):
        """Spostamento di ogni copia."""
        d = AXES[self.axis.currentData()]
        return [[c * self.step.value() * k for c in d] for k in range(1, self.n.value())]

    def update_preview(self):
        """Mostra le copie in verde, fino a 20 per restare fluidi."""
        bodies = self.bodies()
        self.button.setEnabled(bool(bodies) and self.step.value() != 0)
        self.win.view.set_preview([(ops.translate(b.shape, *o), theme.PREVIEW)
                                   for b in bodies for o in self._offsets()][:20])

    def apply(self):
        """Aggiunge le copie accanto agli originali."""
        doc, bodies = self.win.doc, self.bodies()

        def run():
            """Crea tutte le copie."""
            for b in bodies:
                for o in self._offsets():
                    doc.add_copy(b, ops.translation(*o), doc.parent(b.id))
        if bodies:
            self.modify("Serie lineare", run)


# ======================================================================
# Sezione, Misura, Primitive, Semplifica
# ======================================================================

class SectionTool(PlaneTool):
    """Vista in sezione: taglia solo la visualizzazione, non il modello."""
    key, title, apply_text = "section", "Sezione", "Togli sezione"
    hint = "Muovi il cursore per spostare il piano. La geometria non viene modificata."

    def build(self):
        """Piano, cursore e verso."""
        self.plane_fields()
        self.slider = QSlider(Qt.Horizontal, minimum=0, maximum=1000, value=500)
        self.slider.valueChanged.connect(self._slide)
        self.form.addRow(self.slider)
        self.flip = self.check("Inverti il lato visibile")
        self.axis.currentIndexChanged.connect(lambda _: self.center_plane())

    def activate(self):
        """Parte dal centro del modello."""
        self.say()
        self.center_plane()
        self.update_preview()

    def selection_changed(self):
        """La sezione non dipende dalla selezione."""

    def _slide(self, v):
        """Converte la posizione del cursore in una quota dentro l'ingombro."""
        b = self.win.view.scene_box()
        if b:
            i = "XYZ".index(self.axis.currentData())
            self.pos.setValue(b[i] + (b[i + 3] - b[i]) * v / 1000)

    def update_preview(self):
        """Aggiorna il piano di sezione della vista e riporta la quota sul cursore."""
        b = self.win.view.scene_box()
        if b:
            i = "XYZ".index(self.axis.currentData())
            self.slider.blockSignals(True)
            self.slider.setValue(round(1000 * (self.pos.value() - b[i]) / max(b[i + 3] - b[i], 1e-9)))
            self.slider.blockSignals(False)
        if self.win.tool is self:
            o, n = self.plane()
            self.win.view.set_section(o, n if self.flip.isChecked() else n.Reversed())

    def deactivate(self):
        """La sezione resta attiva: si toglie con il suo pulsante."""

    def apply(self):
        """Toglie la sezione e torna a Seleziona."""
        self.win.view.set_section(None)
        self.win.set_tool("select")


class MeasureTool(Tool):
    """Distanza e angolo tra due elementi, o dati di uno solo."""
    key, title, apply_text = "measure", "Misura", ""
    hint = "Seleziona un elemento, poi un secondo con Ctrl per distanza e angolo."

    def update_preview(self):
        """Ricalcola la misura a ogni cambio di selezione."""
        refs, doc, view = self.win.selection.refs, self.win.doc, self.win.view
        if len(refs) != 2:
            view.set_preview()
            if len(refs) == 1:
                b = doc.body(refs[0].body)
                rows = [r for _, g in query.properties(refs[0].kind, doc.shape_of(refs[0]), b.material) for r in g]
                return self.say("\n".join(f"{k}: {v}" for k, v in rows))
            return self.say("Seleziona al massimo due elementi." if refs else "", bool(refs))
        try:
            m = query.measure(*(x for r in refs for x in (r.kind, doc.shape_of(r))))
        except ValueError as e:
            view.set_preview()
            return self.say(str(e), True)
        p1, p2 = m["p1"], m["p2"]
        lines = []
        if m["distance"] > 1e-6:
            lines = [BRepBuilderAPI_MakeEdge(p1, p2).Edge()]
        mid = gp_Pnt((p1.X() + p2.X()) / 2, (p1.Y() + p2.Y()) / 2, (p1.Z() + p2.Z()) / 2)
        view.set_preview(lines=lines, label=f"{m['distance']:.4f} mm", at=mid)
        out = [f"Distanza minima: {m['distance']:.4f} mm",
               f"ΔX {abs(p2.X()-p1.X()):.4f}   ΔY {abs(p2.Y()-p1.Y()):.4f}   ΔZ {abs(p2.Z()-p1.Z()):.4f}"]
        if m["angle"] is not None:
            out.append(f"Angolo: {m['angle']:.3f}°")
        self.say("\n".join(out))


class PrimitiveTool(Tool):
    """Inserisce un solido elementare. Le sottoclassi dicono quale."""
    apply_text = "Inserisci"
    hint = "Imposta dimensioni e posizione della base, poi premi Inserisci."
    fields: list = []       # (etichetta, valore iniziale)

    def build(self):
        """Dimensioni e posizione."""
        self.size = [self.number(n, v, 0, 1e6) for n, v in self.fields]
        self.at = [self.number(f"Posizione {a}", 0.0) for a in AXES]

    def make(self, *args, at):
        """Costruisce il solido: definita dalle sottoclassi."""
        raise NotImplementedError

    def _shape(self):
        """Solido con i valori correnti."""
        return self.make(*(w.value() for w in self.size), at=[w.value() for w in self.at])

    def update_preview(self):
        """Mostra il solido in verde; con valori non validi spiega perché non si può."""
        if self.win.tool is not self:
            return
        try:
            shape = self._shape()
        except ops.OpError as e:
            self.win.view.set_preview()
            self.button.setEnabled(False)
            return self.say(str(e), True)
        self.say()
        self.button.setEnabled(True)
        self.win.view.set_preview([(shape, theme.PREVIEW)])

    def apply(self):
        """Aggiunge il solido al componente attivo."""
        doc, empty = self.win.doc, not self.win.doc.bodies()
        made = []
        if self.modify(self.title, lambda: made.append(
                doc.add_body(self._shape(), doc.unique_name(self.title)))):
            if empty:
                self.win.view.fit()
            self.win.set_tool("select")
            self.win.selection.set([Ref(made[0].id, BODY)])


class BoxTool(PrimitiveTool):
    """Parallelepipedo."""
    key, title = "box", "Parallelepipedo"
    fields = [("Lunghezza X", 40), ("Larghezza Y", 30), ("Altezza Z", 20)]
    make = staticmethod(ops.box)


class CylinderTool(PrimitiveTool):
    """Cilindro."""
    key, title = "cylinder", "Cilindro"
    fields = [("Diametro", 20), ("Altezza", 30)]
    make = staticmethod(ops.cylinder)


class ConeTool(PrimitiveTool):
    """Tronco di cono."""
    key, title = "cone", "Cono"
    fields = [("Diametro base", 30), ("Diametro sommità", 10), ("Altezza", 25)]
    make = staticmethod(ops.cone)


class SphereTool(PrimitiveTool):
    """Sfera."""
    key, title = "sphere", "Sfera"
    fields = [("Diametro", 30)]
    make = staticmethod(ops.sphere)


class SimplifyTool(Tool):
    """Fori e raccordi sotto soglia: la semplificazione di femsimp, vista nel modello."""
    key, title, apply_text = "simplify", "Semplifica", "Rimuovi feature"
    hint = ("Riconosce fori e raccordi sotto soglia e li evidenzia nel modello. Lavora sui corpi "
            "selezionati, oppure su tutti quelli visibili.")

    def build(self):
        """Soglie e pulsante di ricerca."""
        self.hole = self.number("Fori: Ø massimo", 8.0, 0, 1e6)
        self.fillet = self.number("Raccordi: R massimo", 3.0, 0, 1e6)
        self._scope: list[int] = []
        find = QPushButton("Trova ed evidenzia")
        find.clicked.connect(self.find)
        self.form.addRow(find)

    def activate(self):
        """I corpi selezionati adesso sono quelli su cui lavorare."""
        self.say()
        self._scope = [r.body for r in self.win.selection.of(BODY)]
        self.update_preview()

    def update_preview(self):
        """Rimuovi agisce sulle facce evidenziate: serve almeno una faccia."""
        self.button.setEnabled(bool(self.win.selection.of(FACE)))

    def find(self):
        """Seleziona nel modello le facce delle feature sotto soglia."""
        doc = self.win.doc
        bodies = [r.body for r in self.win.selection.of(BODY)] or \
                 [i for i in self._scope if doc.body(i)] or [None]
        holes = [r for b in bodies for r in power.search_holes(doc, self.hole.value(), b)]
        fillets = [r for b in bodies for r in power.search_fillets(doc, self.fillet.value(), b)]
        self.win.selection.set(holes + fillets)
        self.say(f"Trovate {len(holes)} facce di fori e {len(fillets)} di raccordi.\n"
                 "Con Ctrl + clic puoi escludere quelle da tenere." if holes or fillets
                 else "Nessuna feature sotto queste soglie.")

    def apply(self):
        """Rimuove le facce evidenziate, corpo per corpo.

        Se un corpo non riesce gli altri vengono comunque semplificati, come fa
        la riga di comando: il messaggio finale dice quali sono rimasti com'erano.
        """
        doc, faces = self.win.doc, self.win.selection.of(FACE)
        failed, before = [], sum(b.topo.count(FACE) for b in doc.bodies())

        def run():
            """Defeaturing di ogni corpo; solleva errore solo se falliscono tutti."""
            ids = list(dict.fromkeys(r.body for r in faces))
            for bid in ids:
                b = doc.body(bid)
                try:
                    b.shape = ops.fill(b.shape, [r.index for r in faces if r.body == bid])
                except ops.OpError:
                    failed.append(b.name)
            if len(failed) == len(ids):
                raise ops.OpError("Nessuna feature rimossa: OCCT non riesce a richiudere i solidi.")
        if faces and self.modify("Semplifica", run):
            after = sum(b.topo.count(FACE) for b in doc.bodies())
            msg = f"Facce totali: da {before} a {after}."
            if failed:
                msg += f"\nNon riusciti: {', '.join(failed)}."
            self.say(msg, bool(failed))


class SmallFacesTool(Tool):
    """Facce piccole: trova le facce sotto una dimensione e le elimina."""
    key, title, apply_text = "small_faces", "Facce piccole", "Elimina facce"
    hint = "Trova le facce sotto una certa area o larghezza e le elimina estendendo quelle vicine."

    MAX_ROWS = 200      # righe mostrate: oltre, l'elenco non sarebbe leggibile

    def build(self):
        """Soglie, pulsante di ricerca ed elenco dei risultati."""
        self.area = self.number("Area massima", 1.0, 0, 1e6, 0.5, " mm²")
        self.width = self.number("Larghezza massima", 0.1, 0, 1e6, 0.05)
        for w in (self.area, self.width):
            w.setToolTip("Basta che una delle due soglie sia rispettata. Zero la disattiva.")
        self._scope: list[int] = []
        find = QPushButton("Trova facce")
        find.clicked.connect(self.find)
        self.form.addRow(find)
        self.list = QListWidget(toolTip="Clic: inquadra la faccia")
        self.list.setFixedHeight(80)
        self.list.itemClicked.connect(lambda it: self.win.view.fit_refs(
            [Ref(*it.data(Qt.UserRole))], margin=2))      # margine largo: si deve capire dove si trova
        self.list.hide()
        self.form.addRow(self.list)

    def activate(self):
        """I corpi selezionati adesso sono quelli su cui lavorare."""
        self.say()
        self._scope = [r.body for r in self.win.selection.of(BODY)]
        self.update_preview()

    def update_preview(self):
        """Riporta nell'elenco le facce selezionate, che sono quelle da eliminare."""
        doc, faces = self.win.doc, self.win.selection.of(FACE)
        self.button.setEnabled(bool(faces))
        self.list.clear()
        self.list.setVisible(bool(faces))
        for r in faces[:self.MAX_ROWS]:
            f = doc.shape_of(r)
            it = QListWidgetItem(f"{doc.body(r.body).name}: {query.area(f):.4g} mm², "
                                 f"larga {power.face_width(doc, r, f):.3g} mm")
            it.setData(Qt.UserRole, tuple(r))
            self.list.addItem(it)
        if len(faces) > self.MAX_ROWS:
            self.list.addItem(f"... e altre {len(faces) - self.MAX_ROWS}")
            self.list.item(self.MAX_ROWS).setFlags(Qt.NoItemFlags)

    def find(self):
        """Seleziona nel modello le facce sotto soglia."""
        doc = self.win.doc
        bodies = [r.body for r in self.win.selection.of(BODY)] or \
                 [i for i in self._scope if doc.body(i)] or [None]
        found = [r for b in bodies
                 for r in power.search_small_faces(doc, self.area.value(), b, self.width.value())]
        self.win.selection.set(found)
        self.say(f"Trovate {len(found)} facce. Con Ctrl + clic nella vista escludi quelle da tenere." if found
                 else "Nessuna faccia sotto queste soglie.")

    def apply(self):
        """Elimina le facce selezionate; quelle non riuscite restano selezionate."""
        doc, faces = self.win.doc, self.win.selection.of(FACE)
        removed, left = [], []

        def run():
            """Un corpo alla volta: un fallimento non blocca gli altri."""
            for bid in dict.fromkeys(r.body for r in faces):
                b, mine = doc.body(bid), [r.index for r in faces if r.body == bid]
                try:
                    b.shape, n, rest = ops.remove_small_faces(b.shape, mine)
                except ops.OpError:
                    n, rest = 0, mine
                removed.append(n)
                left.extend(Ref(bid, FACE, i) for i in rest)
            if not sum(removed):
                raise ops.OpError("Nessuna faccia eliminata: OCCT non riesce a richiudere il solido "
                                  "estendendo le facce vicine.")
        if faces and self.modify("Facce piccole", run):
            self.win.selection.set(left)
            msg = f"Facce eliminate: {sum(removed)}."
            if left:
                msg += f" Non riuscite: {len(left)}, ancora selezionate."
            self.say(msg, bool(left))


class DecomposeTool(Tool):
    """Scomponi: pulisce profili e travi saldate e li divide in elementi sottili."""
    key, title, apply_text = "decompose", "Scomponi", "Pulisci e scomponi"
    hint = "Toglie raccordi e cordoni di saldatura, poi divide il solido in anime, ali, nervature e tubi."

    def build(self):
        """Soglie della pulizia e opzioni."""
        self.radius = self.number("Raccordi: R massimo", 25.0, 0, 1e6)
        self.weld = self.number("Cordoni: lato massimo", 10.0, 0, 1e6)
        for w in (self.radius, self.weld):
            w.setToolTip("Zero lascia queste facce come sono. Le pieghe delle lamiere non si toccano mai.")
        find = QPushButton("Mostra raccordi e cordoni", toolTip="Facoltativo: per controllare prima di applicare")
        find.clicked.connect(self.find)
        self.form.addRow(find)
        self.divide = self.check("Dividi in elementi", True)
        self._scope: list[int] = []
        self._shown = False         # True dopo "Mostra": vale la selezione dell'utente

    def activate(self):
        """I corpi selezionati adesso sono quelli su cui lavorare."""
        self.say()
        self._scope, self._shown = self.win.selection.bodies(), False
        self.update_preview()

    def update_preview(self):
        """Il pulsante serve solo se c'è un solido su cui lavorare."""
        self.button.setEnabled(bool(self._bodies()))

    def _bodies(self) -> list:
        """Solidi visibili della selezione corrente, di quella iniziale, o tutti."""
        doc = self.win.doc
        ids = [] if self._shown else self.win.selection.bodies()
        chosen = [b for b in map(doc.body, ids or self._scope) if b] or doc.bodies()
        return [b for b in chosen if doc.is_shown(b.id) and not query.is_surface(b.shape)]

    def _blends(self, body) -> tuple[list, list]:
        """Raccordi e cordoni di un corpo; si ricalcolano solo se cambia qualcosa."""
        args = self.radius.value(), self.weld.value()
        return body.topo.cached(("blends", *args), lambda: thinwalls.find_blends(body.shape, *args))

    def find(self):
        """Seleziona le facce da togliere, così si possono escludere con Ctrl + clic."""
        bodies = self._bodies()
        self._scope = [b.id for b in bodies]
        found = [(b, *self._blends(b)) for b in bodies]
        self._shown = True
        self.win.selection.set([Ref(b.id, FACE, i) for b, f, w in found for i in f + w])
        n, m = sum(len(f) for _, f, _ in found), sum(len(w) for _, _, w in found)
        self.say(f"Trovate {n} facce di raccordi e {m} di cordoni. Con Ctrl + clic escludi quelle da tenere."
                 if n + m else "Nessun raccordo o cordone sotto queste soglie.")
        self.update_preview()

    def apply(self):
        """Sostituisce ogni solido con un componente che contiene i suoi elementi."""
        doc, bodies = self.win.doc, self._bodies()
        picked = self.win.selection.of(FACE) if self._shown else None
        made, failed, count = [], [], {"tolte": 0, "rimaste": 0}
        before = sum(query.volume(b.shape) for b in bodies)

        def run():
            """Un corpo alla volta: un fallimento non blocca gli altri."""
            for b in bodies:
                faces = [i for part in self._blends(b) for i in part] if picked is None \
                    else [r.index for r in picked if r.body == b.id]
                try:
                    parts, removed, left = ops.decompose(b.shape, faces, self.divide.isChecked())
                except ops.OpError:
                    failed.append(b.name)
                    made.append(b)
                    continue
                count["tolte"] += removed
                count["rimaste"] += left
                if len(parts) == 1:
                    b.shape = parts[0]
                    made.append(b)
                    continue
                parent, folder = doc.parent(b.id), Component(b.name)
                # Colori diversi: gli elementi si devono distinguere a colpo d'occhio.
                made.extend(doc.add_body(s, f"{b.name}.{k + 1}", folder, color=PALETTE[k % len(PALETTE)],
                                         material=b.material) for k, s in enumerate(parts))
                parent.children[[c.id for c in parent.children].index(b.id)] = folder
            if len(failed) == len(bodies):
                raise ops.OpError("Scomponi: OCCT non riesce a dividere questi solidi.")
        if not bodies or not self.modify("Scomponi", run):
            return
        after = sum(query.volume(b.shape) for b in made)
        self._shown, self._scope = False, []
        # Gli elementi restano selezionati: Superficie media lavora subito su di loro.
        self.win.selection.set([Ref(b.id, BODY) for b in made])
        text = (f"Da {len(bodies)} a {len(made)} corpi. Facce di raccordi e cordoni tolte: {count['tolte']}. "
                f"Volume: {100 * (after / before - 1):+.2f}%.")
        if count["rimaste"]:
            text += f"\nFacce non eliminate: {count['rimaste']}. Lì gli elementi possono essere rimasti uniti."
        if failed:
            text += f"\nNon riusciti: {', '.join(failed)}."
        self.say(text, bool(count["rimaste"] or failed))
        self.win.status(text.replace("\n", " "))


class MidsurfaceTool(Tool):
    """Superficie media: da un solido sottile alle superfici per elementi shell.

    Come in SpaceClaim: le coppie di facce si trovano per intervallo di spessore
    o cliccando una faccia; il lato superiore è ciano, quello inferiore verde.
    """
    key, title, apply_text = "midsurface", "Superficie media", "Crea superfici"
    hint = "Trova coppie, oppure clic su una faccia. Un altro clic sulla stessa faccia esclude la coppia."

    def build(self):
        """Posizione, ricerca, elenco degli spessori trovati e opzioni."""
        self.position = self.choice("Posizione", [
            ("Superiore (top)", "top", "side_top"), ("Media (middle)", "middle", "side_middle"),
            ("Inferiore (bottom)", "bottom", "side_bottom")], guide=True)
        # Senza segnali: durante la costruzione la finestra non ha ancora uno strumento attivo.
        self.position.blockSignals(True)
        self.position.setCurrentIndex(1)
        self.position.blockSignals(False)
        self.low = self.number("Spessore minimo", 0.0, 0, 1e6)
        self.high = self.number("Spessore massimo", 10.0, 0, 1e6)
        find = QPushButton("Trova coppie")
        find.clicked.connect(self.find)
        self.form.addRow(find)
        self.list = QListWidget(toolTip="Casella: usa o escludi questo spessore. Clic: inquadra le facce")
        self.list.setFixedHeight(80)
        self.list.itemChanged.connect(self._checked)
        self.list.itemClicked.connect(self._show)
        self.form.addRow(self.list)
        self.swap = QPushButton("Inverti lati", toolTip="Scambia superiore e inferiore: sulla riga scelta, o su tutte")
        self.swap.clicked.connect(self.swap_sides)
        self.form.addRow(self.swap)
        self.extend = self.check("Estendi fino alle superfici vicine", True)
        self.trim = self.check("Taglia e collega agli incroci", True)
        self.joined = self.check("Collega anche i corpi a contatto", True)
        self.joined.setToolTip("Le superfici proseguono da un corpo all'altro, come tra anima e ali di una trave saldata")
        self.group = self.check("Raggruppa in un componente", True)
        self.hide = self.check("Nascondi i solidi di partenza", True)
        self.tol = self.number("Tolleranza spessore", 0.01, 0.0001, 10, 0.01, decimals=4)
        # {id corpo: {chiave della coppia: [coppia, attiva]}}. Ogni corpo conserva
        # anche la sua shape: se cambia, gli indici delle facce non valgono più.
        self.pairs: dict[int, dict] = {}
        self._shapes: dict[int, object] = {}
        self._scope: list[int] = []
        self._busy = False

    # ------------------------------------------------------------ coppie
    def _all(self, body) -> list:
        """Tutte le coppie di un corpo; il calcolo si ripete solo se cambia la geometria."""
        tol = self.tol.value()
        return body.topo.cached(("pairs", tol), lambda: ms.find_pairs(body.shape, tol))

    def _thin(self, body) -> list:
        """Coppie che formano una parete, con i lati già orientati."""
        return body.topo.cached(("thin", self.tol.value()), lambda: ms.thin_pairs(body.shape, self._all(body)))

    def _clean(self):
        """Dimentica le coppie dei corpi spariti o modificati."""
        for bid in list(self.pairs):
            b = self.win.doc.body(bid)
            if b is None or b.shape is not self._shapes[bid]:
                del self.pairs[bid], self._shapes[bid]

    def _add(self, body, pairs):
        """Aggiunge coppie attive; quelle già in elenco restano com'erano."""
        self._shapes[body.id] = body.shape
        mine = self.pairs.setdefault(body.id, {})
        for p in pairs:
            mine.setdefault(p.key, [p, True])

    def find(self):
        """Cerca le coppie nell'intervallo, nei corpi selezionati o in tutti quelli visibili."""
        doc, (lo, hi) = self.win.doc, (self.low.value(), self.high.value())
        ids = self.win.selection.bodies() or [i for i in self._scope if doc.body(i)]
        bodies = [b for b in (map(doc.body, ids) if ids else doc.bodies())
                  if doc.is_shown(b.id) and not query.is_surface(b.shape)]
        self.pairs, self._shapes, outside = {}, {}, []
        for b in bodies:
            thin = self._thin(b)
            good = [p for p in thin if lo - ms.EPS <= p.thickness <= hi + ms.EPS]
            outside += [p.thickness for p in thin if p not in good]
            if good:
                self._add(b, good)
        self.win.selection.set([])
        text = f"Coppie trovate: {sum(map(len, self.pairs.values()))}." if self.pairs else \
            "Nessuna coppia di facce in questo intervallo di spessore."
        if outside:
            text += f" Fuori intervallo: {len(outside)}, da {min(outside):.4g} a {max(outside):.4g} mm."
        self.update_preview()
        self.say(text, not self.pairs)
        self.win.status(text)

    def selection_changed(self):
        """Una faccia cliccata aggiunge le sue coppie, o le esclude se ci sono già."""
        faces = self.win.selection.of(FACE)
        if self._busy or self.win.tool is not self or not faces:
            return
        self._clean()
        doc, missing = self.win.doc, 0
        for r in faces:
            b = doc.body(r.body)
            known = [v for k, v in self.pairs.get(r.body, {}).items() if r.index in k]
            if known:
                on = not any(v[1] for v in known)
                for v in known:
                    v[1] = on
                continue
            thin = self._thin(b)
            hit = [p for p in thin if r.index in p.key]
            # Coppia tozza: scelta di proposito, vale solo per questa faccia.
            alone = [] if hit else [p for p in self._all(b) if r.index in p.key]
            values = [p.thickness for p in hit]
            self._add(b, alone + [p for p in thin if any(abs(p.thickness - t) < ms.EPS for t in values)])
            missing += not (hit or alone)
        # La selezione arancio coprirebbe i colori dei due lati.
        self._busy = True
        self.win.selection.set([])
        self._busy = False
        self.update_preview()
        self.say("Questa faccia non ha una faccia opposta a distanza costante." if missing else "", True)

    def _rows(self) -> list:
        """Coppie raggruppate per corpo e spessore: [(id corpo, spessore, [voci])]."""
        out: dict = {}
        for bid, mine in self.pairs.items():
            for v in mine.values():
                out.setdefault((bid, round(v[0].thickness, 3)), []).append(v)
        return [(*k, v) for k, v in sorted(out.items())]

    def _checked(self, item):
        """Casella di una riga: attiva o esclude tutte le sue coppie."""
        if not self._busy:
            for v in self._rows()[self.list.row(item)][2]:
                v[1] = item.checkState() == Qt.Checked
            self.update_preview()

    def _show(self, item):
        """Inquadra le facce di una riga."""
        bid, _, items = self._rows()[self.list.row(item)]
        self.win.view.fit_refs([Ref(bid, FACE, i) for v in items for i in v[0].key], margin=0.5)

    def swap_sides(self):
        """Scambia i lati della riga scelta, o di tutte."""
        row = self.list.currentRow()
        for n, (_, _, items) in enumerate(self._rows()):
            if row in (-1, n):
                for v in items:
                    v[0] = v[0].swapped()
        self.update_preview()

    # --------------------------------------------------------- ciclo di vita
    def activate(self):
        """I corpi selezionati adesso sono quelli su cui cercare; una faccia vale come clic."""
        self.say()
        self._scope = [r.body for r in self.win.selection.of(BODY)]
        self.selection_changed()
        self.update_preview()

    def update_preview(self):
        """Colora i due lati delle coppie attive e aggiorna l'elenco."""
        if self.win.tool is not self:
            return
        self._clean()
        doc, tops, bottoms = self.win.doc, [], []
        row, self._busy = self.list.currentRow(), True
        self.list.clear()
        for bid, t, items in self._rows():
            on = [v[0] for v in items if v[1]]
            sides = [doc.body(bid).topo.sub(FACE, i) for i in dict.fromkeys(p.top for p in on)]
            tops += sides
            bottoms += [doc.body(bid).topo.sub(FACE, i) for i in dict.fromkeys(p.bottom for p in on)]
            it = QListWidgetItem(f"{doc.body(bid).name}: {t:.4g} mm, coppie {len(on)} di {len(items)}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.list.addItem(it)
        self.list.setCurrentRow(row if row < self.list.count() else -1)
        self._busy = False
        self.swap.setEnabled(bool(tops))
        self.button.setEnabled(bool(tops))
        self.win.view.set_preview([(compound(s), c) for s, c in ((tops, theme.SIDE_TOP), (bottoms, theme.SIDE_BOTTOM)) if s])

    # ----------------------------------------------------------- creazione
    def apply(self):
        """Crea un corpo per ogni superficie; un solido non riuscito non blocca gli altri."""
        self._clean()
        doc = self.win.doc
        jobs = [(doc.body(bid), [v[0] for v in mine.values() if v[1]]) for bid, mine in self.pairs.items()]
        jobs = [(b, pairs) for b, pairs in jobs if pairs]
        made, failed, loose, share = [], [], [], [0.0, 0.0]

        def run():
            """Estrae le superfici, insieme per i corpi che si toccano."""
            args = self.position.currentData(), self.extend.isChecked(), self.trim.isChecked()
            groups = ops.touching_groups([b.shape for b, _ in jobs]) if self.joined.isChecked() \
                else [[k] for k in range(len(jobs))]
            folders = {}
            while groups:
                group = [jobs[k] for k in groups[0]]
                try:
                    sheets = ops.midsurface([(b.shape, pairs) for b, pairs in group], *args)
                except ops.OpError as e:
                    if len(group) > 1:      # si riprova un corpo alla volta, senza collegamenti
                        groups[:1] = [[k] for k in groups[0]]
                        continue
                    failed.append((group[0][0].name, str(e)))
                    groups.pop(0)
                    continue
                groups.pop(0)
                if ms.disconnected(sheets) > 1:
                    loose.append(", ".join(b.name for b, _ in group[:3]) + (" e altri" if len(group) > 3 else ""))
                for k, (b, _) in enumerate(group):
                    store(b, [s for s in sheets if s.source == k], folders)
            if not made:
                raise ops.OpError(failed[0][1])

        def store(b, sheets, folders):
            """Aggiunge all'albero le superfici ricavate dal corpo `b`."""
            if not sheets:
                return
            parent = doc.parent(b.id)
            if self.group.isChecked():
                if parent.id not in folders:
                    folders[parent.id] = Component("Superfici medie")
                    parent.children.append(folders[parent.id])
                parent = folders[parent.id]
            for s in sheets:
                # Lo spessore sta anche nel nome: lo STEP non ha altro posto per conservarlo.
                name = f"{b.name} {s.thickness:.4g} mm"
                if any(n.name == name for n in doc.root.walk()):
                    name = doc.unique_name(name + " - ")
                made.append(doc.add_body(s.shape, name, parent, color=b.color, material=b.material,
                                         thickness=s.thickness))
                share[0] += s.area * s.thickness
            share[1] += query.volume(b.shape)
            if self.hide.isChecked():
                b.visible = False
        if not jobs or not self.modify("Superficie media", run):
            return
        self.pairs, self._shapes, self._scope = {}, {}, []
        self.update_preview()
        text = (f"Superfici create: {len(made)}. Area per spessore: {100 * share[0] / share[1]:.1f}% "
                "del volume dei solidi.")
        if loose:
            text += f"\nSuperfici non tutte collegate tra loro: {', '.join(loose)}."
        if failed:
            text += f"\nNon riusciti: {', '.join(n for n, _ in failed)}."
        self.say(text, bool(loose or failed))
        self.win.status(text.replace("\n", " "))      # il pannello è lungo: il messaggio può essere fuori vista


class BeamTool(Tool):
    """Estrai travi: da un solido allungato alla linea d'asse con il suo profilo.

    Come in SpaceClaim: le travi con la stessa sezione condividono un profilo.
    """
    key, title, apply_text = "beams", "Estrai travi", "Crea travi"
    hint = "Seleziona i solidi, o nessuno per usarli tutti: profili, tubi, barre."

    def build(self):
        """Ricerca, profili trovati, opzioni e tabella."""
        self.slender = self.number("Snellezza minima", 3.0, 0, 1e4, 0.5, suffix="")
        self.slender.setToolTip("Rapporto tra lunghezza e lato maggiore della sezione. I solidi più tozzi si saltano")
        self.spread = self.number("Scarto di volume", 20.0, 0.1, 500, 5, suffix=" %")
        self.spread.setToolTip("Differenza ammessa tra il solido e la trave: copre fori, intagli e piastre saldate")
        find = QPushButton("Trova travi", toolTip="Facoltativo: per controllare prima di creare")
        find.clicked.connect(self.find)
        self.form.addRow(find)
        self.list = QListWidget(toolTip="Casella: usa o escludi questo profilo. Clic: inquadra le travi")
        self.list.setFixedHeight(80)
        self.list.itemChanged.connect(self._checked)
        self.list.itemClicked.connect(self._show)
        self.form.addRow(self.list)
        self.join = self.check("Collega gli assi delle travi a contatto", True)
        self.join.setToolTip("Allunga o accorcia le estremità fino all'asse della trave vicina, nel nodo")
        self.gap = self.number("Gioco massimo", 1.0, 0, 1e4, 0.5)
        self.gap.setToolTip("Distanza entro cui due solidi si considerano a contatto e due assi si incontrano")
        self.group = self.check("Raggruppa in un componente", True)
        self.hide = self.check("Nascondi i solidi di partenza", True)
        table = QPushButton("Esporta tabella CSV...", toolTip="Assi, orientamento e sezioni di tutte le travi del documento")
        table.clicked.connect(self.export)
        self.form.addRow(table)
        # Righe trovate: [profilo, [(id corpo, shape, trave)], attiva].
        self.rows: list[list] = []
        self._scope: list[int] = []
        self._busy = False

    def activate(self):
        """I corpi selezionati adesso sono quelli su cui lavorare."""
        self.say()
        self._scope = self.win.selection.bodies()
        self.update_preview()

    def _bodies(self) -> list:
        """Solidi visibili della selezione corrente, di quella iniziale, o tutti."""
        doc = self.win.doc
        chosen = [b for b in map(doc.body, self.win.selection.bodies() or self._scope) if b] or doc.bodies()
        return [b for b in chosen if doc.is_shown(b.id) and not query.is_surface(b.shape)]

    def _search(self) -> list[tuple[str, str]]:
        """Riempie `rows` e restituisce i corpi scartati con il motivo."""
        args = self.slender.value(), self.spread.value() / 100
        good, bad = [], []

        def attempt(shape):
            """Trave, oppure il testo dell'errore: si conserva anche quello."""
            try:
                return ops.extract_beam(shape, *args)
            except ops.OpError as e:
                return str(e)
        for b in self._bodies():
            r = b.topo.cached(("beam", *args), lambda: attempt(b.shape))
            if isinstance(r, str):
                bad.append((b.name, r))
            else:
                good.append((b.id, b.shape, beams.copy(r)))
        sections = beams.share([x for _, _, x in good])
        self.rows = [[s, [g for g in good if g[2].section is s], True] for s in sections]
        return bad

    @staticmethod
    def _skipped(bad) -> str:
        """Riassunto dei corpi scartati, al massimo tre per esteso."""
        if not bad:
            return ""
        more = f" e altri {len(bad) - 3}" if len(bad) > 3 else ""
        return "\nSaltati: " + "; ".join(f"{n} ({why})" for n, why in bad[:3]) + more + "."

    def find(self):
        """Cerca le travi e mostra gli assi, senza creare niente."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            bad = self._search()
        finally:
            QApplication.restoreOverrideCursor()
        self.update_preview()
        n = sum(len(r[1]) for r in self.rows)
        text = (f"Travi trovate: {n}, profili: {len(self.rows)}." if n else "Nessuna trave trovata.") + self._skipped(bad)
        self.say(text, bool(bad))
        self.win.status(text.replace("\n", " "))

    def _checked(self, item):
        """Casella di una riga: usa o esclude le travi con quel profilo."""
        if not self._busy:
            self.rows[self.list.row(item)][2] = item.checkState() == Qt.Checked
            self.update_preview()

    def _show(self, item):
        """Inquadra le travi di una riga."""
        self.win.view.fit_refs([Ref(i, BODY) for i, _, _ in self.rows[self.list.row(item)][1]], margin=0.5)

    def update_preview(self):
        """Mostra gli assi trovati e aggiorna l'elenco dei profili."""
        if self.win.tool is not self:
            return
        # Un corpo sparito, modificato o nascosto rende vecchia tutta la ricerca.
        doc = self.win.doc
        if any(doc.body(i) is None or doc.body(i).shape is not s or not doc.is_shown(i)
               for _, found, _ in self.rows for i, s, _ in found):
            self.rows = []
        self._busy = True
        self.list.clear()
        for s, found, on in self.rows:
            it = QListWidgetItem(f"{s.name}: {len(found)} trav{'e' if len(found) == 1 else 'i'}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.list.addItem(it)
        self._busy = False
        axes = [e for _, found, on in self.rows if on for _, _, b in found for e in b.edges()]
        self.win.view.set_preview(lines=[compound(axes)] if axes else [])
        self.button.setEnabled(bool(axes) or not self.rows and bool(self._bodies()))

    def apply(self):
        """Crea un corpo linea per ogni trave, con profilo e orientamento."""
        doc, bad = self.win.doc, []
        if not self.rows:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                bad = self._search()
            finally:
                QApplication.restoreOverrideCursor()
        jobs = [(doc.body(i), s, beams.copy(b)) for _, found, on in self.rows if on for i, s, b in found]
        if not jobs:
            self.update_preview()
            return self.say("Nessuna trave trovata." + self._skipped(bad), True)
        made, info = [], {"moved": 0, "loose": 0}

        def run():
            """Collega gli assi, poi aggiunge le linee all'albero."""
            items, folders = [b for _, _, b in jobs], {}
            expected = None
            if self.join.isChecked():
                info["moved"], expected = beams.connect(items, [s for _, s, _ in jobs], self.gap.value())
                lines = beams.wires(items)
                info["loose"] = beams.groups(lines) - expected
            else:
                lines = [compound(b.edges()) for b in items]
            for (b, _, beam), line in zip(jobs, lines):
                beam.section.torsion        # calcolata qui, con il cursore di attesa
                parent = doc.parent(b.id)
                if self.group.isChecked():
                    if parent.id not in folders:
                        folders[parent.id] = Component("Travi")
                        parent.children.append(folders[parent.id])
                    parent = folders[parent.id]
                # Il profilo sta anche nel nome: lo STEP non ha altro posto per conservarlo.
                name = f"{b.name} ({beam.section.name})"
                if any(n.name == name for n in doc.root.walk()):
                    name = doc.unique_name(name + " - ")
                made.append(doc.add_body(line, name, parent, color=b.color, material=b.material, beam=beam))
                if self.hide.isChecked():
                    b.visible = False
        fills = [b.fill for _, _, b in jobs]
        if not self.modify("Estrai travi", run):
            return
        self.rows, self._scope = [], []
        self.win.selection.set([Ref(b.id, BODY) for b in made])
        self.update_preview()
        sections = len({id(b.beam.section) for b in made})
        text = f"Travi create: {len(made)}, profili: {sections}."
        if info["moved"]:
            text += f" Estremità portate ai nodi: {info['moved']}."
        worst = max(fills, key=lambda v: abs(v - 1))
        if abs(worst - 1) > 5e-3:
            text += f"\nVolume del solido rispetto alla trave: fino a {100 * (worst - 1):+.1f}% (fori, intagli, piastre)."
        if info["loose"] > 0:
            text += "\nAlcune travi si toccano ma i loro assi no: collegale nel solutore con un vincolo rigido."
        text += self._skipped(bad)
        self.say(text, bool(bad or info["loose"] > 0))
        self.win.status(text.replace("\n", " "))

    def export(self):
        """Salva la tabella delle travi."""
        if not any(b.beam for b in self.win.doc.bodies()):
            return self.say("Il documento non contiene travi: creale prima.", True)
        path, _ = QFileDialog.getSaveFileName(self.win, "Esporta tabella delle travi", "travi.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            n = save_beam_table(self.win.doc, path)
        except OSError as e:
            return self.say(f"Tabella non salvata: {e.strerror}.", True)
        self.say(f"Tabella salvata: {n} travi.")


TOOLS = [SelectTool, PullTool, MoveTool, FillTool, CombineTool, SplitTool, ShellTool, MirrorTool,
         PatternTool, SectionTool, MeasureTool, BoxTool, CylinderTool, ConeTool, SphereTool,
         SimplifyTool, SmallFacesTool, DecomposeTool, MidsurfaceTool, BeamTool]
