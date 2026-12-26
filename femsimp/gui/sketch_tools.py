"""Strumenti di schizzo: scelta del piano, disegno delle curve e loro modifica.

Lo schizzo in corso sta in `Session`, uno per finestra. Ogni curva disegnata è
una modifica del documento, quindi annulla e ripeti valgono anche qui.

Si disegna con due clic oppure trascinando. Mentre il cursore si muove i campi
del pannello mostrano le quote: scrivere un numero blocca quella quota, Invio
conferma. Esc interrompe la curva, un secondo Esc chiude lo schizzo.
"""
from __future__ import annotations

import math

from PySide6.QtWidgets import QPushButton

from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pnt

from . import query, sketch as sk, sketch_ops as so, theme
from .document import EDGE, FACE, VERTEX
from .files import compound
from .sketch import Sketch
from .tools import AXES, Tool

SKETCH_COLOR = (0.45, 0.68, 0.90)
SNAP_PIXELS = 9         # distanza sullo schermo entro cui un punto aggancia


class Session:
    """Schizzo in corso: piano, corpo che lo contiene e vista da ripristinare alla fine."""

    def __init__(self, win):
        self.win = win
        self.empty: Sketch | None = None    # piano senza curve; None = nessuno schizzo in corso
        self.body_id: int | None = None
        self.last: int | None = None        # corpo dell'ultimo schizzo chiuso, per Tira
        self._camera = None

    @property
    def data(self) -> Sketch | None:
        """Schizzo corrente. Se un annulla ha tolto il corpo, resta il piano vuoto."""
        b = self.win.doc.body(self.body_id) if self.body_id else None
        return b.sketch if b and b.sketch else self.empty

    def start(self, plane: Sketch, body_id: int | None = None) -> None:
        """Comincia uno schizzo nuovo, o riprende quello del corpo dato, e lo guarda di fronte."""
        view = self.win.view
        if self._camera is None:
            self._camera = view.camera() if self.win.doc.bodies() else {}
        self.empty, self.body_id = Sketch(plane.origin, plane.u, plane.v), body_id
        view.look_along(plane.normal)
        view.set_sketch_plane(plane.axes())
        self.win.selection.clear()

    def close(self) -> None:
        """Chiude lo schizzo e torna alla vista di prima."""
        if self.empty is None:
            return
        view, b = self.win.view, self.win.doc.body(self.body_id) if self.body_id else None
        self.last = b.id if b else None
        self.empty = self.body_id = None
        view.set_sketch_plane(None)
        if self._camera:
            view.set_camera(self._camera)
        elif self._camera is not None:
            view.set_standard("Isometrica")
        self._camera = None

    def drop(self) -> None:
        """Dimentica lo schizzo senza toccare la vista: il documento è cambiato."""
        self.empty = self.body_id = self.last = self._camera = None
        self.win.view.set_sketch_plane(None)

    def commit(self, label: str, data: Sketch) -> str | None:
        """Salva lo schizzo modificato nel suo corpo, creandolo alla prima curva."""
        doc = self.win.doc

        def run():
            """Aggiorna geometria e curve insieme."""
            b = doc.body(self.body_id) if self.body_id else None
            if b is None:
                b = doc.add_body(data.shape(), doc.unique_name("Schizzo"), color=SKETCH_COLOR, opacity=0.35)
                self.body_id = b.id
            elif not data.curves:
                return doc.remove(b.id)
            else:
                b.shape = data.shape()
            b.sketch = data
        return self.win.modify(label, run)

    def resume_or_start(self) -> None:
        """Piano per uno strumento appena attivato.

        Nell'ordine: lo schizzo già in corso, quello selezionato, la faccia
        piana selezionata, il piano XY.
        """
        if self.empty is not None:
            return
        doc, refs = self.win.doc, self.win.selection.refs
        owner = next((b for b in (doc.body(r.body) for r in refs) if b.sketch), None)
        if owner:
            return self.start(owner.sketch, owner.id)
        for r in refs:
            plane = face_plane(doc, r)
            if plane:
                return self.start(plane)
        self.start(Sketch.on_plane(gp_Pnt(), gp_Dir(0, 0, 1)))

    def references(self) -> list[tuple]:
        """Vertici e centri dei solidi visibili che stanno sul piano: anche loro agganciano."""
        out, doc = [((0.0, 0.0), "Origine")], self.win.doc
        for b in doc.bodies():
            if b.id == self.body_id or not doc.is_shown(b.id):
                continue
            for i in range(1, b.topo.count(VERTEX) + 1):
                p, d = self.empty.to_plane(BRep_Tool.Pnt_s(TopoDS.Vertex_s(b.topo.sub(VERTEX, i))))
                if abs(d) < 1e-5:
                    out.append((p, "Vertice"))
            for i in range(1, b.topo.count(EDGE) + 1):
                c = b.topo.cached(("center", i), lambda: query.circle_center(b.topo.sub(EDGE, i)))
                if c is not None:
                    p, d = self.empty.to_plane(c)
                    if abs(d) < 1e-5:
                        out.append((p, "Centro"))
        return out


def face_plane(doc, ref) -> Sketch | None:
    """Schizzo vuoto sulla faccia piana indicata, None se non è una faccia piana."""
    if ref.kind != FACE:
        return None
    f = doc.shape_of(ref)
    return Sketch.on_plane(*query.center_normal(f)) if query.surface(f)["type"] == "Piano" else None


class SketchPlaneTool(Tool):
    """Schizzo: scelta del piano su cui disegnare."""
    key, title, apply_text = "sketch", "Schizzo", "Inizia a disegnare"
    hint = "Clic su una faccia piana, oppure scegli un piano globale. Uno schizzo selezionato si riprende."

    def build(self):
        """Piano globale e sua posizione."""
        self.plane = self.choice("Piano", [("XY (dall'alto)", "Z", None), ("XZ (di fronte)", "Y", None),
                                           ("YZ (di fianco)", "X", None)])
        self.pos = self.number("Posizione", 0.0)

    def update_preview(self):
        """Dice da dove parte lo schizzo."""
        sel, doc = self.win.selection.refs, self.win.doc
        owner = next((doc.body(r.body) for r in sel if doc.body(r.body).sketch), None)
        self.say(f"Riprende {owner.name}." if owner else "Sulla faccia selezionata."
                 if any(face_plane(doc, r) for r in sel) else "")

    def apply(self):
        """Apre lo schizzo e passa alla linea."""
        s = self.win.session
        s.close()
        doc, sel = self.win.doc, self.win.selection.refs
        # Se la selezione indica già uno schizzo o una faccia piana ci pensa `resume_or_start`.
        if not any(doc.body(r.body).sketch or face_plane(doc, r) for r in sel):
            axis = self.plane.currentData()
            n = AXES[axis]
            # Fronte: si guarda da -Y, con X verso destra.
            normal = gp_Dir(0, -1, 0) if axis == "Y" else gp_Dir(*n)
            s.start(Sketch.on_plane(gp_Pnt(*(c * self.pos.value() for c in n)), normal))
        self.win.set_tool("line")


class SketchTool(Tool):
    """Base degli strumenti che lavorano sul piano dello schizzo.

    Con `draws` la vista manda qui clic e movimenti invece di selezionare.
    """
    draws = True
    apply_text = "Conferma"
    needed = 2              # clic per completare una curva; 0 = finché l'utente non chiude

    def build(self):
        """Campi delle quote e opzioni di aggancio."""
        self.pts: list[tuple] = []          # punti già cliccati
        self.cur: tuple | None = None       # punto sotto il cursore, già agganciato
        self.locked: set = set()            # campi scritti a mano: quote bloccate
        self.dims = []
        self.fields()
        self.snap = self.check("Aggancia ai punti", True)
        self.round = self.check("Scatta a valori tondi", True)
        end = QPushButton("Termina schizzo", toolTip="Torna alla vista 3D (Esc)")
        end.clicked.connect(lambda: self.win.set_tool("select"))
        self.form.addRow(end)

    def fields(self):
        """Quote e varianti di ogni strumento."""

    def dimension(self, label, suffix=" mm"):
        """Quota: segue il cursore finché non la si scrive."""
        w = self.number(label, 0.0, suffix=suffix)
        w.valueChanged.connect(lambda _: self._lock(w))
        self.dims.append(w)
        return w

    def _lock(self, w):
        """Valore scritto dall'utente: da qui in poi non segue più il cursore."""
        self.locked.add(w)
        self.refresh()

    def show_value(self, w, v):
        """Aggiorna una quota senza bloccarla."""
        if w not in self.locked:
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)

    def value(self, w, free: float) -> float:
        """Quota bloccata, oppure il valore che segue il cursore."""
        return w.value() if w in self.locked else free

    # ----------------------------------------------------- ciclo di vita
    def activate(self):
        """Apre lo schizzo, se serve, e prepara gli agganci."""
        self.say()
        self.win.session.resume_or_start()
        self.reset()

    def deactivate(self):
        """Lascia la curva a metà; la sessione la chiude la finestra."""
        self.pts, self.cur = [], None
        self.locked.clear()
        super().deactivate()

    def selection_changed(self):
        """Chiamato anche dopo un annulla: i punti in sospeso potrebbero non esistere più."""
        if self.win.tool is self and self.win.session.empty is not None:
            self.reset()

    def update_preview(self):
        """I campi ridisegnano tramite `_lock`; le opzioni non cambiano nulla finché il cursore è fermo."""

    def reset(self, pts=()):
        """Ricomincia una curva, eventualmente da un punto già fissato."""
        self.pts = list(pts)
        self.locked.clear()
        s = self.win.session
        self._snaps = s.data.snaps() + s.references()
        self.refresh()

    # --------------------------------------------------------- aggancio
    def step(self) -> float:
        """Passo tondo (1, 2 o 5 per una potenza di dieci) di circa 6 pixel."""
        raw = 6 * self.win.view.pixel_size()
        p10 = 10 ** math.floor(math.log10(raw))
        return next(k * p10 for k in (1, 2, 5, 10) if k * p10 >= raw * 0.999)

    def locate(self, x, y) -> tuple | None:
        """Punto del piano sotto il cursore, agganciato: (punto, nome dell'aggancio)."""
        s = self.win.session.data
        p = self.win.view.on_plane(x, y, s.axes())
        if p is None:
            return None
        p, _ = s.to_plane(p)
        reach = SNAP_PIXELS * self.win.view.pixel_size()
        if self.snap.isChecked():
            found = [(math.dist(p, q), k) for k, (q, _) in enumerate(self._snaps + [(q, "Inizio") for q in self.pts])]
            d, k = min(found, default=(math.inf, 0))
            if d <= reach:
                return (self._snaps + [(q, "Inizio") for q in self.pts])[k]
        # Allineamento orizzontale o verticale con il punto precedente e con quello iniziale.
        u = next((q[0] for q in (*self.pts[-1:], *self.pts[:1]) if abs(p[0] - q[0]) <= reach * 0.7), None)
        v = next((q[1] for q in (*self.pts[-1:], *self.pts[:1]) if abs(p[1] - q[1]) <= reach * 0.7), None)
        if self.snap.isChecked() and u is None and v is None:
            near = s.nearest(p)
            if near and near[1] <= reach * 0.7:
                return near[2], "Sulla curva"
        if self.round.isChecked():
            k = self.step()
            p = round(round(p[0] / k) * k, 9), round(round(p[1] / k) * k, 9)
        name = "" if u is None and v is None else "Allineato"
        return (p[0] if u is None else u, p[1] if v is None else v), name

    def raw(self, x, y) -> tuple | None:
        """Punto del piano sotto il cursore, senza agganci."""
        s = self.win.session.data
        p = self.win.view.on_plane(x, y, s.axes())
        return s.to_plane(p)[0] if p else None

    def under(self, x, y) -> tuple | None:
        """Curva sotto il cursore: (indice, punto sulla curva)."""
        p = self.raw(x, y)
        near = self.win.session.data.nearest(p) if p else None
        return (near[0], near[2]) if near and near[1] <= SNAP_PIXELS * self.win.view.pixel_size() else None

    def outline(self, curves, rgb=theme.SKETCH, label="", at=None):
        """Evidenzia delle curve."""
        s = self.win.session.data
        self.win.view.set_preview(lines=[compound([s.edge(c) for c in curves])] if curves else [],
                                  label=label, at=s.to_world(at) if at else None, rgb=rgb)

    # ------------------------------------------------------------- mouse
    def hover(self, x, y):
        """Il cursore si muove: aggiorna quote e anteprima."""
        found = self.locate(x, y)
        if found is None:
            return self.say("Il piano dello schizzo è di taglio: ruota la vista o premi V.", True)
        self.cur, self._name = found
        self.refresh()

    def point(self, x, y, add=False):
        """Clic: fissa il punto sotto il cursore."""
        self.hover(x, y)
        if self.cur is not None:
            self.accept()

    def drag_start(self, x, y, ref):
        """Trascinare equivale a due clic."""
        if not self.pts:
            self.point(x, y)
        return True

    def drag_move(self, x, y):
        """Il punto finale segue il cursore."""
        self._last = x, y
        self.hover(x, y)

    def drag_end(self):
        """Rilasciando si fissa il punto."""
        self.accept()

    def accept(self):
        """Fissa il punto corrente; se la curva è completa la salva."""
        p = self.target()
        self.pts.append(p)
        if self.needed and len(self.pts) >= self.needed:
            curves = self.curves(self.pts)
            if not curves or not all(map(sk.valid, curves)):
                self.pts.pop()
                return
            self.finish(curves)
        else:
            self.locked.clear()
            self.refresh()

    def target(self):
        """Punto corrente dopo aver applicato le quote bloccate."""
        return self.cur

    def finish(self, curves):
        """Aggiunge le curve allo schizzo."""
        s = self.win.session
        error = s.commit(self.title, s.data.add(curves))
        self.reset()
        # Dopo una quota scritta il pannello ha il fuoco: le prossime cifre devono tornare alla vista.
        self.win.view.setFocus()
        self.say(error or "", bool(error))

    def close_curve(self):
        """Doppio clic: per linea e spline chiude la catena."""

    def apply(self):
        """Invio: conferma il punto; senza una curva in corso chiude lo schizzo."""
        if self.pts and self.cur is not None:
            self.accept()
        elif not self.pts:
            self.win.set_tool("select")

    def cancel(self) -> bool:
        """Esc: interrompe la curva in corso. False se non c'era niente da interrompere."""
        if not self.pts:
            return False
        self.reset()
        return True

    # --------------------------------------------------------- anteprima
    def curves(self, pts) -> list:
        """Curve che risultano da questi punti."""
        return []

    def measure(self, pts) -> str:
        """Testo delle quote accanto al cursore; aggiorna anche i campi."""
        return ""

    def refresh(self):
        """Disegna la curva in costruzione, il punto agganciato e le quote."""
        s = self.win.session.data
        if self.cur is None or s is None or self.win.tool is not self:
            return
        p = self.target()
        pts = [*self.pts, p]
        curves = [c for c in self.curves(pts) if sk.valid(c)] if self.pts else []
        text = self.measure(pts) if self.pts else ""
        name = getattr(self, "_name", "")
        marks = [BRepBuilderAPI_MakeVertex(s.to_world(p)).Vertex()] if name or not curves else []
        at = s.to_world(p)
        self.win.view.set_preview(lines=[compound([s.edge(c) for c in curves] + marks)] if curves or marks else [],
                                  label=" · ".join(filter(None, (text, name))) or " ", at=at)
        self.win.hover_label.setText(f"u {p[0]:.4g}   v {p[1]:.4g}   ")


class LineTool(SketchTool):
    """Catena di linee."""
    key, title = "line", "Linea"
    hint = "Clic per ogni punto. Doppio clic o Esc finisce la catena; sul punto iniziale la chiude."

    def fields(self):
        """Lunghezza e angolo."""
        self.length = self.dimension("Lunghezza")
        self.angle = self.dimension("Angolo", "°")
        self._first = None

    def target(self):
        """Il cursore dà la direzione, le quote bloccate la correggono."""
        if not self.pts or not self.locked:
            return self.cur
        a, p = self.pts[-1], self.cur
        w = p[0] - a[0], p[1] - a[1]
        angle = math.radians(self.value(self.angle, math.degrees(math.atan2(w[1], w[0]))))
        # Con il solo angolo bloccato la lunghezza è la proiezione del cursore.
        free = max(w[0] * math.cos(angle) + w[1] * math.sin(angle), 0.0)
        size = self.value(self.length, math.hypot(*w) if self.angle not in self.locked else free)
        return a[0] + size * math.cos(angle), a[1] + size * math.sin(angle)

    def curves(self, pts):
        """Un solo segmento, dall'ultimo punto al cursore."""
        return [("line", pts[-2], pts[-1])]

    def measure(self, pts):
        """Lunghezza e angolo rispetto all'asse orizzontale."""
        w = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
        size, angle = math.hypot(*w), math.degrees(math.atan2(w[1], w[0]))
        self.show_value(self.length, size)
        self.show_value(self.angle, angle)
        return f"{size:.4g} mm  {angle:.4g}°"

    def finish(self, curves):
        """Salva il segmento e riparte dalla sua fine, a meno che la catena sia chiusa."""
        a, b = curves[0][1:]
        first = self._first or a
        super().finish(curves)
        if sk.same(b, first):
            self._first = None
        else:
            self._first = first
            self.reset([b])

    def reset(self, pts=()):
        """Una catena interrotta non ha più un punto iniziale."""
        if not pts:
            self._first = None
        super().reset(pts)

    def close_curve(self):
        """Doppio clic: il segmento l'ha già salvato il primo dei due."""
        self.reset()


class RectTool(SketchTool):
    """Rettangolo con i lati paralleli agli assi del piano."""
    key, title = "rect", "Rettangolo"
    hint = "Clic su due angoli opposti, oppure sul centro e su un angolo."

    def fields(self):
        """Variante e lati."""
        self.mode = self.choice("Da", [("Angolo", "corner", "rect"), ("Centro", "center", "circle")], guide=True)
        self.w = self.dimension("Larghezza")
        self.h = self.dimension("Altezza")

    def target(self):
        """Angolo opposto, dalla parte del cursore."""
        if not self.pts or not self.locked:
            return self.cur
        a, p, k = self.pts[0], self.cur, 0.5 if self.mode.currentData() == "center" else 1
        out = []
        for i, w in enumerate((self.w, self.h)):
            d = p[i] - a[i]
            out.append(a[i] + (math.copysign(w.value() * k, d) if w in self.locked else d))
        return tuple(out)

    def curves(self, pts):
        """Quattro linee con gli estremi in comune."""
        (a, b), (c, d) = pts[0], pts[-1]
        if self.mode.currentData() == "center":
            a, b = 2 * a - c, 2 * b - d
        q = [(a, b), (c, b), (c, d), (a, d)]
        return [("line", q[i], q[(i + 1) % 4]) for i in range(4)]

    def measure(self, pts):
        """Larghezza e altezza."""
        k = 2 if self.mode.currentData() == "center" else 1
        w, h = (k * abs(pts[-1][i] - pts[0][i]) for i in (0, 1))
        self.show_value(self.w, w)
        self.show_value(self.h, h)
        return f"{w:.4g} × {h:.4g} mm"


class CircleTool(SketchTool):
    """Cerchio per centro e diametro."""
    key, title = "circle", "Cerchio"
    hint = "Clic sul centro, poi su un punto del cerchio o scrivi il diametro."

    def fields(self):
        """Diametro."""
        self.d = self.dimension("Diametro")

    def _radius(self, pts) -> float:
        """Raggio: quota bloccata, punto agganciato, oppure diametro tondo."""
        r = math.dist(pts[0], pts[-1])
        if self.round.isChecked() and not self._name:
            k = self.step()
            r = round(2 * r / k) * k / 2
        return self.value(self.d, 2 * r) / 2

    def curves(self, pts):
        """Il cerchio."""
        return [("circle", pts[0], self._radius(pts))]

    def measure(self, pts):
        """Diametro."""
        d = 2 * self._radius(pts)
        self.show_value(self.d, d)
        return f"Ø {d:.4g} mm"


class ArcTool(SketchTool):
    """Arco per tre punti, oppure per centro ed estremi."""
    key, title = "arc", "Arco"
    hint = "Clic su inizio, fine e un punto dell'arco. Con Centro: centro, inizio, fine."
    needed = 3

    def fields(self):
        """Variante e raggio."""
        self.mode = self.choice("Per", [("Tre punti", "three", "arc"), ("Centro ed estremi", "center", "circle")], guide=True)
        self.r = self.dimension("Raggio")

    def target(self):
        """Con il centro, il secondo punto sta alla distanza bloccata."""
        if self.mode.currentData() == "center" and len(self.pts) == 1 and self.r in self.locked:
            c, p = self.pts[0], self.cur
            a = math.atan2(p[1] - c[1], p[0] - c[0])
            return c[0] + self.r.value() * math.cos(a), c[1] + self.r.value() * math.sin(a)
        return self.cur

    def curves(self, pts):
        """Una linea guida dopo il primo clic, poi l'arco."""
        if len(pts) == 2:
            return [("line", pts[0], pts[1])]
        a, b, p = pts
        if self.mode.currentData() == "center":
            c, r = a, math.dist(a, b)
            t0, t1 = (math.atan2(q[1] - c[1], q[0] - c[0]) for q in (b, p))
            # Verso più breve: oltre i 180 gradi serve la variante per tre punti.
            sweep = (t1 - t0 + math.pi) % (2 * math.pi) - math.pi
            at = lambda t: (c[0] + r * math.cos(t), c[1] + r * math.sin(t))
            # L'estremo agganciato si copia com'è, così resta collegato.
            end = p if abs(math.dist(c, p) - r) < sk.TOL else at(t0 + sweep)
            return [("arc", b, end, at(t0 + sweep / 2))]
        if self.r in self.locked:
            arc = sk.arc_by_radius(a, b, p, self.r.value(), sk.is_large(("arc", a, b, p)))
            return [arc] if arc else []
        return [("arc", a, b, p)]

    def measure(self, pts):
        """Raggio dell'arco, o distanza dopo il primo clic."""
        if len(pts) == 2:
            r = math.dist(*pts)
            if self.mode.currentData() == "center":
                self.show_value(self.r, r)
            return f"{r:.4g} mm"
        found = [sk.arc_circle(*c[1:]) for c in self.curves(pts) if sk.valid(c)]
        if not found or found[0] is None:
            return "Raggio troppo piccolo" if self.r in self.locked else ""
        self.show_value(self.r, found[0][1])
        return f"R {found[0][1]:.4g} mm"


class SplineTool(SketchTool):
    """Curva liscia per punti."""
    key, title, apply_text = "spline", "Spline", "Finisci la curva"
    hint = "Clic per ogni punto. Doppio clic o Invio finisce; sul punto iniziale la chiude."
    needed = 0

    def curves(self, pts):
        """Spline per tutti i punti, senza quelli doppi del doppio clic."""
        out = [p for i, p in enumerate(pts) if not i or not sk.same(p, pts[i - 1])]
        return [("spline", tuple(out))] if len(out) > 1 else []

    def accept(self):
        """Aggiunge un punto; cliccare il primo chiude la curva."""
        p = self.cur
        if self.pts and sk.same(p, self.pts[-1]):
            return
        self.pts.append(p)
        if len(self.pts) > 3 and sk.same(p, self.pts[0]):
            return self.finish(self.curves(self.pts))
        self.refresh()

    def close_curve(self):
        """Finisce la curva con i punti già cliccati."""
        c = self.curves(self.pts)
        if c and sk.valid(c[0]):
            self.finish(c)
        else:
            self.reset()

    def apply(self):
        """Invio finisce la curva, o chiude lo schizzo se non è iniziata."""
        self.close_curve() if self.pts else super().apply()


class SketchEditTool(SketchTool):
    """Modifica: quote, spostamento ed eliminazione delle curve già disegnate."""
    key, title, apply_text = "sketch_edit", "Modifica schizzo", "Applica quote"
    hint = "Clic su una curva per le sue quote (Ctrl ne aggiunge). Trascina un estremo o una curva; Canc elimina."

    def fields(self):
        """Quote della curva scelta: l'etichetta cambia con il tipo."""
        self.a = self.dimension("Lunghezza")
        self.b = self.dimension("Angolo", "°")
        self.erase = QPushButton("Elimina curve", toolTip="Canc")
        self.erase.clicked.connect(self.remove)
        self.form.addRow(self.erase)
        self.picked: list[int] = []
        self._drag = None

    def reset(self, pts=()):
        """Dopo ogni modifica gli indici possono non valere più."""
        self.picked = [i for i in self.picked if i < len(self.win.session.data.curves)]
        self._drag = None
        super().reset()
        self._show_dims()

    def activate(self):
        """Parte senza curve scelte."""
        self.picked = []
        super().activate()

    def _curve_at(self, x, y) -> int | None:
        """Curva sotto il cursore."""
        found = self.under(x, y)
        return found[0] if found else None

    def _show_dims(self):
        """Mostra le quote dell'unica curva scelta."""
        s, one = self.win.session.data, None
        self.locked.clear()
        if len(self.picked) == 1:
            one = s.curves[self.picked[0]]
        kind = one[0] if one else ""
        self.form.setRowVisible(self.a, kind in ("line", "circle", "arc"))
        self.form.setRowVisible(self.b, kind == "line")
        if kind == "line":
            w = one[2][0] - one[1][0], one[2][1] - one[1][1]
            self.form.labelForField(self.a).setText("Lunghezza")
            self.show_value(self.a, math.hypot(*w))
            self.show_value(self.b, math.degrees(math.atan2(w[1], w[0])))
        elif kind == "circle":
            self.form.labelForField(self.a).setText("Diametro")
            self.show_value(self.a, 2 * one[2])
        elif kind == "arc":
            self.form.labelForField(self.a).setText("Raggio")
            self.show_value(self.a, sk.arc_circle(*one[1:])[1])
        self.erase.setEnabled(bool(self.picked))
        self.button.setEnabled(kind in ("line", "circle", "arc"))

    def hover(self, x, y):
        """Evidenzia la curva sotto il cursore insieme a quelle scelte."""
        i = self._curve_at(x, y)
        self.refresh([] if i is None else [i])

    def refresh(self, more=()):
        """Disegna in evidenza le curve scelte, con la quota se è una sola."""
        s = self.win.session.data
        if s is None or self.win.tool is not self:
            return
        curves = [s.curves[i] for i in dict.fromkeys([*self.picked, *more]) if i < len(s.curves)]
        text, at = "", None
        if len(curves) == 1:
            c = curves[0]
            if c[0] == "line":
                text = f"{math.dist(c[1], c[2]):.4g} mm"
                at = (c[1][0] + c[2][0]) / 2, (c[1][1] + c[2][1]) / 2
            elif c[0] == "circle":
                text, at = f"Ø {2 * c[2]:.4g} mm", (c[1][0] + c[2], c[1][1])
            elif c[0] == "arc":
                text, at = f"R {sk.arc_circle(*c[1:])[1]:.4g} mm", c[3]
        marks = [BRepBuilderAPI_MakeVertex(s.to_world(p)).Vertex() for c in curves for p in sk.handles(c)]
        self.win.view.set_preview(lines=[compound([s.edge(c) for c in curves] + marks)] if curves else [],
                                  label=text, at=s.to_world(at) if at else None)

    def point(self, x, y, add=False):
        """Sceglie la curva cliccata; con Ctrl la aggiunge o la toglie."""
        i = self._curve_at(x, y)
        if i is None:
            self.picked = self.picked if add else []
        elif add:
            self.picked = [k for k in self.picked if k != i] if i in self.picked else [*self.picked, i]
        else:
            self.picked = [i]
        self._show_dims()
        self.refresh()

    def drag_start(self, x, y, ref):
        """Prende un estremo, oppure tutta la curva sotto il cursore."""
        s = self.win.session.data
        p = self.win.view.on_plane(x, y, s.axes())
        if p is None:
            return True
        p = s.to_plane(p)[0]
        reach = SNAP_PIXELS * self.win.view.pixel_size()
        grips = [(math.dist(p, q), q) for c in s.curves for q in sk.handles(c)]
        d, q = min(grips, default=(math.inf, None))
        i = self._curve_at(x, y)
        if d <= reach:
            points, start = [q], q
        elif i is not None:
            chosen = self.picked if i in self.picked else [i]
            points, start = [q for k in chosen for q in sk.handles(s.curves[k])], p
        else:
            return False                # nel vuoto: niente da trascinare
        # Agganciarsi al punto che si sta spostando lo terrebbe fermo.
        self._snaps = [(q, n) for q, n in self._snaps if not any(sk.same(q, k) for k in points)]
        self._drag = points, start, s, s
        return True

    def drag_move(self, x, y):
        """Mostra lo schizzo con i punti spostati."""
        if self._drag is None:
            return
        found = self.locate(x, y)
        if found is None:
            return
        points, start, s, _ = self._drag
        (u, v), name = found
        d = u - start[0], v - start[1]
        if len(points) > 1 and self.round.isChecked() and not name:
            k = self.step()
            d = tuple(round(round(c / k) * k, 9) for c in d)
        new = s.move_points(points, d)
        self._drag = points, start, s, new
        edges = [new.edge(c) for c in new.curves if sk.valid(c)]
        self.win.view.set_preview(lines=[compound(edges)] if edges else [],
                                  label=" · ".join(filter(None, (f"{d[0]:.4g}; {d[1]:.4g} mm", name))), at=s.to_world((u, v)))

    def drag_end(self):
        """Salva la nuova posizione."""
        if self._drag is None:
            return
        *_, old, new = self._drag
        self._drag = None
        if new != old and all(map(sk.valid, new.curves)):
            self.win.session.commit("Sposta curve", new)
        self.reset()

    def apply(self):
        """Applica le quote scritte alla curva scelta."""
        if not self.locked:
            return self.win.set_tool("select") if not self.picked else None
        s, i = self.win.session.data, self.picked[0]
        kind = s.curves[i][0]
        if self.a.value() <= sk.TOL:
            return self.say("Il valore deve essere maggiore di zero.", True)
        new = s.set_line(i, self.a.value(), self.b.value()) if kind == "line" else \
            s.set_radius(i, self.a.value() / (2 if kind == "circle" else 1))
        if new is None:
            return self.say("Raggio troppo piccolo per collegare gli estremi dell'arco.", True)
        if not all(map(sk.valid, new.curves)):
            return self.say("Con questa quota una curva collegata si annulla.", True)
        error = self.win.session.commit("Quota", new)
        self.reset()
        self.say(error or "", bool(error))

    def remove(self) -> bool:
        """Elimina le curve scelte."""
        if self.picked:
            gone, self.picked = self.picked, []
            self.win.session.commit("Elimina curve", self.win.session.data.without(gone))
            self.reset()
        return True

    def cancel(self):
        """Esc: prima toglie la scelta, poi chiude lo schizzo."""
        if not self.picked:
            return False
        self.picked = []
        self.reset()
        self.win.view.set_preview()
        return True

    def accept(self):
        """Qui i clic scelgono, non aggiungono punti."""


class OffsetTool(SketchTool):
    """Curve parallele a quelle già disegnate."""
    key, title = "sketch_offset", "Offset"
    hint = "Clic su una curva, poi sposta il cursore dal lato voluto e clicca di nuovo, o scrivi la distanza."

    def fields(self):
        """Distanza, estensione alla catena e forma degli angoli."""
        self.d = self.dimension("Distanza")
        self.corners = self.choice("Angoli", [("Vivi", True, "rect"), ("Arrotondati", False, "round")], guide=True)
        self.whole = self.check("Catena collegata", True)
        self.items: list = []

    def hover(self, x, y):
        """Prima del clic evidenzia la catena, poi mostra l'offset."""
        if self.pts:
            return super().hover(x, y)
        found = self.under(x, y)
        s = self.win.session.data
        self.items = [] if found is None else so.chain(s, found[0]) if self.whole.isChecked() else [(found[0], False)]
        self.outline([s.curves[k] for k, _ in self.items])

    def point(self, x, y, add=False):
        """Primo clic: sceglie le curve. Secondo: conferma."""
        self.hover(x, y)
        if self.pts:
            if self.cur is not None:
                self.accept()
        elif self.items:
            self.pts = [self.under(x, y)[1]]
            self.cur = None

    def locate(self, x, y):
        """Come negli altri strumenti, ma il clic sulla curva non è un punto a cui allinearsi."""
        kept, self.pts = self.pts, []
        try:
            return super().locate(x, y)
        finally:
            self.pts = kept

    def _distance(self, p) -> float:
        """Distanza con segno: quota bloccata, punto agganciato, oppure valore tondo."""
        d, way = so.side(self.win.session.data, self.items, p)
        if self.round.isChecked() and not self._name:
            k = self.step()
            d = round(d / k) * k
        return way * self.value(self.d, d)

    def curves(self, pts):
        """Offset dalla parte del cursore."""
        d = self._distance(pts[-1])
        if abs(d) <= sk.TOL:
            return []
        try:
            out = so.offset(self.win.session.data, self.items, d, self.corners.currentData())
        except so.SketchError as e:
            self.say(str(e), True)
            return []
        self.say()
        return out

    def measure(self, pts):
        """Distanza."""
        d = abs(self._distance(pts[-1]))
        self.show_value(self.d, d)
        return f"{d:.4g} mm"


class TrimTool(SketchTool):
    """Taglia: cancella il tratto di curva tra due intersezioni."""
    key, title, apply_text = "sketch_trim", "Taglia", "Fine"
    hint = "Clic sul tratto da cancellare: sparisce fino alle intersezioni vicine, o fino all'estremo della curva."

    def hover(self, x, y):
        """Mostra in rosso il tratto che sparirebbe."""
        found, s = self.under(x, y), self.win.session.data
        self.outline([so.segment(s, *found)[0]] if found else [], theme.PREVIEW_CUT)

    def point(self, x, y, add=False):
        """Cancella il tratto cliccato."""
        found, s = self.under(x, y), self.win.session.data
        if found:
            error = self.win.session.commit("Taglia", so.trim(s, *found))
            self.reset()
            self.say(error or "", bool(error))
            self.hover(x, y)

    def drag_start(self, x, y, ref):
        """Un clic con la mano poco ferma vale come clic."""
        self.point(x, y)
        return True

    def drag_move(self, x, y):
        """Trascinando non si cancella altro."""

    def drag_end(self):
        """Il tratto è già stato cancellato."""

    def refresh(self):
        """Non c'è una curva in costruzione da disegnare."""


class FilletTool(SketchTool):
    """Raccorda due curve con un arco."""
    key, title, apply_text = "sketch_fillet", "Raccorda", "Fine"
    hint = "Scrivi il raggio, poi clicca un vertice, oppure le due curve sulla parte da conservare."

    def fields(self):
        """Raggio: resta lo stesso per i raccordi successivi."""
        self.r = self.number("Raggio", 0.0, 0.0)
        self.r.valueChanged.connect(lambda _: setattr(self, "_auto", False))
        self.dims = [self.r]
        self._auto = True           # finché non lo si scrive, il raggio si adatta alla scala della vista
        self.first: tuple | None = None

    def activate(self):
        """Propone un raggio proporzionato a ciò che si vede."""
        super().activate()
        if self._auto:
            self.r.setValue(5 * self.step())
            self._auto = True

    def reset(self, pts=()):
        """Dimentica la prima curva scelta."""
        self.first = None
        super().reset()

    def _target(self, x, y) -> tuple | None:
        """Curve da raccordare sotto il cursore: (i, k, punti cliccati)."""
        s, p = self.win.session.data, self.raw(x, y)
        if p is None:
            return None
        if self.first is None:
            c = so.corner(s, p, 1.5 * SNAP_PIXELS * self.win.view.pixel_size())
            return (c[1], c[2], (c[0], c[0])) if c else None
        found = self.under(x, y)
        return (self.first[0], found[0], (self.first[1], found[1])) if found and found[0] != self.first[0] else None

    def hover(self, x, y):
        """Anteprima del raccordo, o evidenza della curva che si sta per scegliere."""
        s, target = self.win.session.data, self._target(x, y)
        self.say()
        if target:
            try:
                arc = so.fillet(s, *target[:2], self.r.value(), target[2])[1]
                return self.outline([arc], label=f"R {self.r.value():.4g} mm", at=arc[3])
            except so.SketchError as e:
                self.say(str(e), True)
        found = self.under(x, y)
        chosen = [k for k in (self.first and self.first[0], found and found[0]) if k is not None]
        self.outline([s.curves[k] for k in dict.fromkeys(chosen)])

    def point(self, x, y, add=False):
        """Vertice: raccorda subito. Curva: la prima si ricorda, la seconda conclude."""
        s, target = self.win.session.data, self._target(x, y)
        if target is None:
            self.first = self.under(x, y)
            return self.hover(x, y)
        try:
            new = so.fillet(s, *target[:2], self.r.value(), target[2])[0]
        except so.SketchError as e:
            return self.say(str(e), True)
        error = self.win.session.commit("Raccorda", new)
        self.reset()
        self.outline([])
        self.say(error or "", bool(error))

    def drag_start(self, x, y, ref):
        """Un clic con la mano poco ferma vale come clic."""
        self.point(x, y)
        return True

    def drag_move(self, x, y):
        """Il raggio si scrive, non si trascina."""

    def drag_end(self):
        """Il raccordo è già stato fatto."""

    def apply(self):
        """Invio nel campo del raggio torna alla vista; altrimenti chiude lo schizzo."""
        if self.r.hasFocus():
            self.win.view.setFocus()
        else:
            super().apply()

    def cancel(self):
        """Esc: prima dimentica la curva scelta, poi chiude lo schizzo."""
        if self.first is None:
            return False
        self.reset()
        self.outline([])
        return True

    def refresh(self):
        """L'anteprima dipende dalla posizione del cursore: la disegna `hover`."""


TOOLS = [SketchPlaneTool, LineTool, RectTool, CircleTool, ArcTool, SplineTool, SketchEditTool,
         OffsetTool, TrimTool, FilletTool]

