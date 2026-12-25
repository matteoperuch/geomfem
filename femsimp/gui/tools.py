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
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from OCP.AIS import (AIS_Manipulator, AIS_ManipulatorObjectSequence, AIS_MM_Rotation,
                     AIS_MM_Scaling, AIS_MM_Translation, AIS_MM_TranslationPlane)
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax1, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec

from . import ops, power, query, theme
from .document import BODY, EDGE, FACE, Ref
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
    hint = "Seleziona una faccia o uno spigolo e trascina, oppure scrivi il valore e premi Applica."

    def build(self):
        """Valore, modalità per le facce e per gli spigoli, scatto."""
        self.value = self.number("Valore", 0.0, step=0.5)
        self.face_mode = self.choice("Facce", [("Automatico", "auto", "pull"), ("Aggiungi", "add", "combine"),
                                               ("Taglia", "cut", "split"), ("Nuovo corpo", "new", "body")], guide=True)
        self.edge_mode = self.choice("Spigoli", [("Raccordo", "round", "round"),
                                                 ("Smusso", "chamfer", "chamfer")], guide=True)
        self.snap = self.check("Scatta a valori tondi", True)

    def selection_changed(self):
        """Una selezione nuova riparte da zero."""
        self.value.setValue(0)
        self.say()
        self.update_preview()

    def update_preview(self):
        """Estrusione in verde (aggiunge) o rosso (toglie); per il resto solo la quota."""
        sel, v = self.win.selection, self.value.value()
        faces, edges = sel.of(FACE), sel.of(EDGE)
        self.button.setEnabled(bool(faces or edges) and abs(v) > 1e-6)
        if not (faces or edges) or abs(v) < 1e-6:
            return self.win.view.set_preview()
        shapes, at = [], None
        for r in faces:
            f = self.win.doc.shape_of(r)
            at, n = query.center_normal(f)
            if query.surface(f)["type"] == "Piano":
                cut = self.face_mode.currentData() == "cut" or (self.face_mode.currentData() == "auto" and v < 0)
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
        faces, edges = self.win.selection.of(FACE), self.win.selection.of(EDGE)
        if not (faces or edges) or abs(v) < 1e-6:
            return self.say("Seleziona una faccia o uno spigolo e indica un valore.", True)
        mode = self.face_mode.currentData()

        def run():
            """Calcola prima tutti i risultati, poi li assegna ai corpi."""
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
                s = ops.transform(b.shape, trsf)
                if self.copy.isChecked():
                    new.append(doc.add_body(s, doc.unique_name(b.name + "_"), doc.parent(b.id), color=b.color,
                                            opacity=b.opacity, material=b.material))
                else:
                    b.shape = s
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
    """Divide i corpi con un piano."""
    key, title, apply_text = "split", "Dividi corpo", "Dividi"
    whole_bodies = True
    hint = "Seleziona i corpi da dividere e posiziona il piano di taglio."

    def build(self):
        """Piano di taglio."""
        self.plane_fields()
        self.axis.currentIndexChanged.connect(lambda _: self.center_plane())

    def selection_changed(self):
        """Il piano parte dal centro della selezione."""
        self.button.setEnabled(bool(self.bodies()))
        self.center_plane()
        self.update_preview()

    def apply(self):
        """Il corpo originale diventa il primo pezzo, gli altri si aggiungono accanto."""
        doc, bodies = self.win.doc, self.bodies()
        if not bodies:
            return self.say("Seleziona almeno un corpo.", True)

        def run():
            """Divide ogni corpo selezionato."""
            for b in bodies:
                first, *rest = ops.split(b.shape, *self.plane())
                b.shape = first
                for s in rest:
                    doc.add_body(s, doc.unique_name(b.name + "_"), doc.parent(b.id), material=b.material)
        self.modify("Dividi corpo", run)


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
            for b in bodies:
                s = ops.mirror(b.shape, *self.plane())
                if self.copy.isChecked():
                    doc.add_body(s, doc.unique_name(b.name + "_"), doc.parent(b.id), color=b.color,
                                 opacity=b.opacity, material=b.material)
                else:
                    b.shape = s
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
                    doc.add_body(ops.translate(b.shape, *o), doc.unique_name(b.name + "_"), doc.parent(b.id),
                                 color=b.color, opacity=b.opacity, material=b.material)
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


TOOLS = [SelectTool, PullTool, MoveTool, FillTool, CombineTool, SplitTool, ShellTool, MirrorTool,
         PatternTool, SectionTool, MeasureTool, BoxTool, CylinderTool, ConeTool, SphereTool,
         SimplifyTool, SmallFacesTool]
