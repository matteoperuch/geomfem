"""Vista 3D: un widget Qt in cui disegna direttamente Open CASCADE.

Comandi del mouse, come in SpaceClaim:
    clic sinistro           seleziona (Ctrl aggiunge o toglie)
    trascina col sinistro   strumento attivo, oppure selezione a rettangolo
    trascina col centrale   ruota; con Ctrl trasla; con Maiusc zoom
    rotella                 zoom verso il cursore
    clic destro             menu contestuale

Il widget converte ciò che OCCT rileva sotto il cursore in `Ref`: gli altri
moduli non vedono mai gli oggetti interni del viewer. La selezione viene
disegnata da qui (non dal meccanismo di OCCT), così può arrivare anche
dall'albero o dalla Power Selection.
"""
from __future__ import annotations

import math
import sys

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QWidget

from OCP.AIS import (AIS_InteractiveContext, AIS_NListOfEntityOwner, AIS_RubberBand, AIS_Shaded,
                     AIS_Shape, AIS_TextLabel, AIS_ViewCube, AIS_WireFrame)
from OCP.Aspect import (Aspect_DisplayConnection, Aspect_GDM_Lines, Aspect_GFM_VER,
                        Aspect_GT_Rectangular, Aspect_POM_Fill, Aspect_TODT_SUBTITLE, Aspect_TOL_SOLID,
                        Aspect_TOTP_LEFT_LOWER)
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.Graphic3d import (Graphic3d_Camera, Graphic3d_ClipPlane, Graphic3d_NOM_SHINY_PLASTIC,
                           Graphic3d_MaterialAspect, Graphic3d_TMF_2d,
                           Graphic3d_TMF_TriedronPers, Graphic3d_TransformPers, Graphic3d_Vec2i,
                           Graphic3d_ZLayerId_Top, Graphic3d_ZLayerId_Topmost)
from OCP.OpenGl import OpenGl_GraphicDriver
from OCP.Prs3d import (Prs3d_LineAspect, Prs3d_PointAspect, Prs3d_TypeOfHighlight_Dynamic,
                       Prs3d_TypeOfHighlight_LocalDynamic)
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.V3d import (V3d_TypeOfOrientation, V3d_Viewer, V3d_ZBUFFER)
from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Vec

from .. import beams
from . import theme
from .document import BODY, EDGE, FACE, VERTEX, Document, Ref
from .files import compound
from .query import is_line

# Modalità di selezione di AIS_Shape: 0 shape intera, 1 vertici, 2 spigoli, 4 facce.
FILTERS = {"smart": (4, 2, 1), "body": (0,), "face": (4,), "edge": (2,), "vertex": (1,)}
_KIND_OF = {TopAbs_FACE: FACE, TopAbs_EDGE: EDGE, TopAbs_VERTEX: VERTEX}

# Viste standard: direzione dello sguardo (dall'occhio verso il modello, opposta) e alto.
_T = V3d_TypeOfOrientation
STANDARD_VIEWS = {
    "Isometrica": _T.V3d_XposYnegZpos, "Iso sinistra": _T.V3d_XnegYnegZpos,
    "Fronte": _T.V3d_Yneg, "Retro": _T.V3d_Ypos, "Sinistra": _T.V3d_Xneg,
    "Destra": _T.V3d_Xpos, "Alto": _T.V3d_Zpos, "Basso": _T.V3d_Zneg,
}
DISPLAY_MODES = ("shaded_edges", "shaded", "wireframe", "hidden")


def color(rgb) -> Quantity_Color:
    """Colore OCCT da una terna sRGB 0..1."""
    return Quantity_Color(*rgb, Quantity_TOC_sRGB)


def text(s: str) -> TCollection_ExtendedString:
    """Stringa OCCT da testo Python; True = il testo è UTF-8 (lettere accentate)."""
    return TCollection_ExtendedString(s, True)


class OccView(QWidget):
    """Widget della vista 3D."""

    hovered = Signal(object)              # Ref sotto il cursore, oppure None
    picked = Signal(object, bool)         # Ref cliccato (o None), True se Ctrl è premuto
    double_picked = Signal(object, bool)  # come picked, per il doppio clic
    box_picked = Signal(list, bool)       # Ref trovati dal rettangolo
    menu_requested = Signal(QPoint)       # clic destro, in coordinate globali
    camera_changed = Signal()             # fine di un movimento della vista

    DRAG_PIXELS = 4      # spostamento oltre il quale un clic diventa trascinamento

    def __init__(self, parent=None):
        super().__init__(parent)
        # OCCT disegna da solo nella finestra nativa: Qt non deve ridipingerla
        # né tenere un proprio buffer, altrimenti la vista sfarfalla.
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_PaintOnScreen)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(300, 200)

        self.doc: Document | None = None
        self.tool = None                  # strumento attivo (vedi tools.Tool)
        self.nav_mode: str | None = None  # "orbit", "pan" o "zoom" col tasto sinistro
        self.filter = "smart"
        self.box_touching = False         # True: il rettangolo prende anche chi è solo toccato
        self.mode = "shaded_edges"

        self._items: dict[int, tuple] = {}   # id corpo -> (AIS, shape, aspetto)
        self._sections: dict[int, tuple] = {}   # id trave -> (AIS del solido, trave, aspetto)
        self.show_sections = False
        self._plane: gp_Ax3 | None = None      # piano dello schizzo in corso
        self._highlight: list = []
        self._preview: list = []
        self._clip: Graphic3d_ClipPlane | None = None
        self._grid = False
        self._press = None        # (x, y, tasto, modificatori) del tasto premuto
        self._action = None       # azione in corso durante il trascinamento
        self._last = (0, 0)
        self._history: list[dict] = []    # viste precedenti e successive
        self._history_pos = -1
        self._create_viewer()

    # ================================================================ avvio
    def _create_viewer(self) -> None:
        """Crea viewer, vista e contesto OCCT e li aggancia alla finestra nativa."""
        self._display = Aspect_DisplayConnection()
        self._driver = OpenGl_GraphicDriver(self._display)
        self.viewer = V3d_Viewer(self._driver)
        self.viewer.SetDefaultLights()
        self.viewer.SetLightOn()
        self.view = self.viewer.CreateView()
        self.view.SetWindow(self._native_window())
        self.view.SetBgGradientColors(color(theme.VIEW_TOP), color(theme.VIEW_BOTTOM),
                                      Aspect_GFM_VER, False)
        params = self.view.ChangeRenderingParams()
        params.NbMsaaSamples = 4
        self.view.TriedronDisplay(Aspect_TOTP_LEFT_LOWER, color((0.2, 0.25, 0.3)), 0.07, V3d_ZBUFFER)

        self.ctx = AIS_InteractiveContext(self.viewer)
        for kind in (Prs3d_TypeOfHighlight_Dynamic, Prs3d_TypeOfHighlight_LocalDynamic):
            self.ctx.HighlightStyle(kind).SetColor(color(theme.HOVER))
        self.ctx.SetPixelTolerance(4)

        self._cube = AIS_ViewCube()
        self._cube.SetSize(52)
        self._cube.SetFontHeight(11)
        self._cube.SetBoxColor(color((0.88, 0.91, 0.94)))
        self._cube.SetTextColor(color((0.15, 0.25, 0.35)))
        self._cube.SetDrawAxes(False)
        self._cube.SetTransformPersistence(
            Graphic3d_TransformPers(Graphic3d_TMF_TriedronPers, self._corner(1, 1), Graphic3d_Vec2i(75, 75)))
        for side, name in ((_T.V3d_Xpos, "DESTRA"), (_T.V3d_Xneg, "SINISTRA"), (_T.V3d_Yneg, "FRONTE"),
                           (_T.V3d_Ypos, "RETRO"), (_T.V3d_Zpos, "ALTO"), (_T.V3d_Zneg, "BASSO")):
            self._cube.SetBoxSideLabel(side, TCollection_AsciiString(name))
        self.ctx.Display(self._cube, False)

        self._hint = self._label(13, (0.20, 0.30, 0.40))
        self._hint.SetTransformPersistence(
            Graphic3d_TransformPers(Graphic3d_TMF_2d, self._corner(-1, 1), Graphic3d_Vec2i(14, 26)))
        self._band = AIS_RubberBand(color((0.12, 0.44, 0.70)), Aspect_TOL_SOLID,
                                    color((0.12, 0.44, 0.70)), 0.85, 1.0)
        self.set_standard("Isometrica", fit=False)

    @staticmethod
    def _corner(x: int, y: int):
        """Angolo della finestra per gli elementi fissi: -1/+1 = sinistra/destra, basso/alto."""
        from OCP.Aspect import (Aspect_TOTP_LEFT_UPPER, Aspect_TOTP_RIGHT_UPPER)
        return Aspect_TOTP_RIGHT_UPPER if x > 0 else Aspect_TOTP_LEFT_UPPER

    def _native_window(self):
        """Finestra OCCT costruita sull'handle nativo del widget.

        Su Windows WNT_Window accetta l'handle solo come PyCapsule, che si crea
        con ctypes; su Linux Xw_Window accetta l'intero.
        """
        handle = int(self.winId())
        if sys.platform == "win32":
            import ctypes
            from OCP.WNT import WNT_Window
            make = ctypes.pythonapi.PyCapsule_New
            make.restype = ctypes.py_object
            make.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
            return WNT_Window(make(handle, None, None))
        if sys.platform == "darwin":
            raise RuntimeError("L'interfaccia grafica funziona su Windows e Linux, non su macOS.")
        from OCP.Xw import Xw_Window
        win = Xw_Window(self._display, handle)
        if not win.IsMapped():
            win.Map()
        return win

    # ================================================== integrazione con Qt
    def paintEngine(self):
        """None: Qt non deve disegnare in questo widget."""
        return None

    def paintEvent(self, _):
        """Ridisegna la scena quando il sistema lo chiede."""
        self.view.InvalidateImmediate()
        self.redraw()

    def resizeEvent(self, _):
        """Adegua la vista alle nuove dimensioni.

        Si ripete a eventi esauriti: quando Qt manda questo evento la finestra
        nativa può avere ancora la dimensione vecchia, ed è quella che OCCT legge.
        """
        self._fit_window()
        QTimer.singleShot(0, self._fit_window)

    def _fit_window(self) -> None:
        """Fa rileggere a OCCT la dimensione della finestra nativa."""
        self.view.MustBeResized()
        self.view.Redraw()

    def redraw(self) -> None:
        """Ridisegna la scena."""
        self.view.Redraw()

    def _xy(self, event) -> tuple[int, int]:
        """Posizione del mouse in pixel fisici.

        Qt lavora in pixel logici: con lo schermo di Windows al 125% o 150%
        OCCT ha bisogno della posizione moltiplicata per il fattore di scala.
        """
        r = self.devicePixelRatioF()
        return round(event.position().x() * r), round(event.position().y() * r)

    # =============================================================== scena
    def sync(self, doc: Document) -> None:
        """Allinea la scena al documento, aggiornando solo ciò che è cambiato."""
        first = doc is not self.doc
        self.doc = doc
        wanted = {b.id: b for b in doc.bodies() if doc.is_shown(b.id)}
        for bid in [i for i in self._items if i not in wanted or self._items[i][1] is not wanted[i].shape]:
            self.ctx.Remove(self._items.pop(bid)[0], False)
        for bid, b in wanted.items():
            look = (b.color, b.opacity, self.mode, b.sketch is not None)
            if bid in self._items:
                ais, shape, old = self._items[bid]
                if old != look:
                    self._style(ais, *look)
                    self.ctx.Redisplay(ais, False)
                    self._items[bid] = (ais, shape, look)
                continue
            ais = AIS_Shape(b.shape)
            # Tassellazione più fine del valore predefinito: i fori piccoli
            # devono sembrare rotondi anche da vicino.
            ais.Attributes().SetDeviationAngle(math.radians(10))
            self._style(ais, *look)
            # Modo di selezione 0 e non -1: con -1 OCCT non registra l'oggetto nel
            # selettore e le attivazioni successive non hanno effetto.
            self.ctx.Display(ais, ais.DisplayMode(), 0, False)
            self._items[bid] = (ais, b.shape, look)
            self._activate(ais)
        self._sync_sections()
        self._draw_grid()
        if first:
            self.fit()
        self.redraw()

    def _sync_sections(self) -> None:
        """Disegna le travi visibili con il loro profilo, se richiesto.

        Il solido è semitrasparente e non selezionabile: si seleziona la linea.
        """
        wanted = {b.id: b for b in self.doc.bodies() if b.beam and b.id in self._items} \
            if self.show_sections and self.doc else {}
        for bid, (ais, beam, look) in list(self._sections.items()):
            b = wanted.get(bid)
            if b is None or b.beam is not beam or b.color != look:
                self.ctx.Remove(ais, False)
                del self._sections[bid]
        for bid, b in wanted.items():
            if bid not in self._sections:
                ais = AIS_Shape(beams.to_solid(b.beam))
                self._style(ais, b.color, 0.55, "shaded_edges")
                self.ctx.Display(ais, AIS_Shaded, -1, False)
                self._sections[bid] = (ais, b.beam, b.color)

    def set_sections(self, on: bool) -> None:
        """Mostra o nasconde i profili delle travi."""
        self.show_sections = on
        if self.doc:
            self._sync_sections()
        self.redraw()

    def _style(self, ais, rgb, opacity: float, mode: str, sketch: bool = False) -> None:
        """Applica colore, trasparenza e modo di visualizzazione a un corpo."""
        d = ais.Attributes()
        if sketch:
            # Curve sempre visibili e spesse, qualunque sia il modo scelto per i solidi.
            ais.SetColor(color(rgb))
            line = Prs3d_LineAspect(color(theme.SKETCH), Aspect_TOL_SOLID, 2.5)
            d.SetFaceBoundaryDraw(True)
            d.SetFaceBoundaryAspect(line)
            d.SetWireAspect(line)
            d.SetFreeBoundaryAspect(line)
            ais.SetTransparency(1.0 - opacity)
            # Uno schizzo su una faccia ha la stessa profondità: va disegnato davanti.
            ais.SetPolygonOffsets(int(Aspect_POM_Fill), -1.0, -1.0)
            ais.SetDisplayMode(AIS_Shaded)
            return
        if not ais.Shape().IsNull() and is_line(ais.Shape()):
            # Linee d'asse: spesse, altrimenti non si distinguono dagli spigoli.
            ais.SetColor(color(rgb))
            ais.SetWidth(4.0)
            ais.SetDisplayMode(AIS_WireFrame)
            return
        d.SetFaceBoundaryDraw(mode in ("shaded_edges", "hidden"))
        ais.SetMaterial(Graphic3d_MaterialAspect(Graphic3d_NOM_SHINY_PLASTIC))
        # "Linee nascoste" è ottenuto con facce bianche che coprono gli spigoli dietro.
        ais.SetColor(color((1.0, 1.0, 1.0) if mode == "hidden" else rgb))
        # Va dopo SetColor, che altrimenti colorerebbe anche gli spigoli.
        d.SetFaceBoundaryAspect(Prs3d_LineAspect(color((0.13, 0.18, 0.23)), Aspect_TOL_SOLID, 1.0))
        ais.SetTransparency(1.0 - opacity)
        ais.SetDisplayMode(AIS_WireFrame if mode == "wireframe" else AIS_Shaded)

    def set_display_mode(self, mode: str) -> None:
        """Cambia il modo di visualizzazione (vedi DISPLAY_MODES)."""
        self.mode = mode
        for bid, (ais, shape, look) in self._items.items():
            look = (*look[:2], mode, look[3])
            self._style(ais, *look)
            self.ctx.SetDisplayMode(ais, ais.DisplayMode(), False)
            self.ctx.Redisplay(ais, False)
            self._items[bid] = (ais, shape, look)
        self.redraw()

    def ais_of(self, body_id: int):
        """Oggetto grafico di un corpo visibile, None se non è in scena."""
        item = self._items.get(body_id)
        return item[0] if item else None

    def _overlay(self, ais, layer=Graphic3d_ZLayerId_Top):
        """Mostra un oggetto ausiliario, non selezionabile, sopra il modello."""
        self.ctx.Display(ais, ais.DisplayMode() if ais.HasDisplayMode() else 0, -1, False)
        self.ctx.SetZLayer(ais, layer)
        return ais

    def _solid_overlay(self, shape, rgb, alpha=0.0):
        """Shape ombreggiata in tinta unita, per evidenziazioni e anteprime."""
        a = AIS_Shape(shape)
        a.SetColor(color(rgb))
        a.SetTransparency(alpha)
        a.SetDisplayMode(AIS_Shaded)
        return self._overlay(a)

    def _line_overlay(self, shape, rgb, width):
        """Spigoli o vertici in evidenza."""
        from OCP.Aspect import Aspect_TOM_O_POINT
        a = AIS_Shape(shape)
        a.SetColor(color(rgb))
        a.SetWidth(width)
        a.Attributes().SetPointAspect(Prs3d_PointAspect(Aspect_TOM_O_POINT, color(rgb), 3.0))
        a.SetDisplayMode(AIS_WireFrame)
        return self._overlay(a)

    def highlight(self, refs) -> None:
        """Evidenzia in arancio la selezione corrente."""
        for a in self._highlight:
            self.ctx.Remove(a, False)
        self._highlight = []
        by_kind: dict[str, list] = {}
        for r in refs:
            s = self.doc.shape_of(r) if r.body in self._items else None
            if s is not None:
                by_kind.setdefault(EDGE if r.kind == BODY and is_line(s) else r.kind, []).append(s)
        for kind in (BODY, FACE):
            if kind in by_kind:
                self._highlight.append(self._solid_overlay(compound(by_kind[kind]), theme.SELECT, 0.25))
        for kind in (EDGE, VERTEX):
            if kind in by_kind:
                self._highlight.append(self._line_overlay(compound(by_kind[kind]), theme.SELECT, 4.0))
        self.redraw()

    # ------------------------------------------------- anteprime e testi
    def _label(self, height: float, rgb) -> AIS_TextLabel:
        """Testo OCCT con il carattere giusto per il sistema operativo."""
        t = AIS_TextLabel()
        t.SetFont("Arial" if sys.platform == "win32" else "DejaVu Sans")
        t.SetHeight(height)
        t.SetColor(color(rgb))
        t.SetInfiniteState(True)      # non conta nel calcolo di "Adatta"
        return t

    def set_hint(self, message: str) -> None:
        """Istruzione dello strumento attivo, in alto a sinistra nella vista."""
        self._hint.SetText(text(message))
        self.ctx.Redisplay(self._hint, False) if self.ctx.IsDisplayed(self._hint) \
            else self._overlay(self._hint, Graphic3d_ZLayerId_Topmost)
        self.redraw()

    def set_preview(self, shapes=(), lines=(), label: str = "", at=None, rgb=(0.12, 0.44, 0.70)) -> None:
        """Mostra l'anteprima dello strumento; senza argomenti la toglie.

        `shapes` è una lista di (shape, colore), `lines` di shape a filo
        di colore `rgb`, `label` un testo nel punto `at` (gp_Pnt).
        """
        for a in self._preview:
            self.ctx.Remove(a, False)
        self._preview = [self._solid_overlay(s, c, 0.45) for s, c in shapes]
        self._preview += [self._line_overlay(s, rgb, 2.5) for s in lines]
        if label and at is not None:
            t = self._label(16, (0.10, 0.16, 0.22))
            t.SetDisplayType(Aspect_TODT_SUBTITLE)      # testo su fondo chiaro, leggibile ovunque
            t.SetColorSubTitle(color((1.0, 0.95, 0.70)))
            t.SetText(text(label))
            t.SetPosition(at)
            self._preview.append(self._overlay(t, Graphic3d_ZLayerId_Topmost))
        self.redraw()

    # ------------------------------------------------------ sezione e griglia
    def set_section(self, origin: gp_Pnt | None, normal: gp_Dir | None = None) -> None:
        """Attiva la vista in sezione; None la toglie. Non modifica la geometria."""
        if self._clip is not None:
            self.view.RemoveClipPlane(self._clip)
            self._clip = None
        if origin is not None:
            self._clip = Graphic3d_ClipPlane(gp_Pln(origin, normal))
            self._clip.SetCapping(True)
            self._clip.SetUseObjectMaterial(True)   # la sezione prende il colore del corpo
            self._clip.SetOn(True)
            self.view.AddClipPlane(self._clip)
        self.redraw()

    def scene_box(self) -> tuple | None:
        """Ingombro dei corpi visibili, None se la scena è vuota."""
        b = Bnd_Box()
        for _, shape, _ in self._items.values():
            BRepBndLib.Add_s(shape, b)
        return None if b.IsVoid() else b.Get()

    def set_grid(self, on: bool) -> None:
        """Mostra o nasconde la griglia."""
        self._grid = on
        self._draw_grid()
        self.redraw()

    def set_sketch_plane(self, axes: gp_Ax3 | None) -> None:
        """Piano dello schizzo in corso: la griglia si sposta lì. None torna al piano XY."""
        self._plane = axes
        self.ctx.ClearDetected(False)       # disegnando non si evidenzia più nulla
        self.viewer.SetPrivilegedPlane(axes or gp_Ax3())
        self._draw_grid()
        self.redraw()

    def _draw_grid(self) -> None:
        """Griglia in scala con il modello; durante uno schizzo c'è sempre."""
        self.viewer.DeactivateGrid()
        if self._grid or self._plane is not None:
            b = self.scene_box()
            size = max((abs(v) for v in b), default=50) if b else 50
            step = 10 ** math.floor(math.log10(max(size, 1e-3)))
            step = step / 5 if size / step < 3 else step / 2
            half = step * math.ceil(size * 1.3 / step)
            self.viewer.SetRectangularGridValues(0, 0, step, step, 0)
            self.viewer.SetRectangularGridGraphicValues(half, half, 0)
            self.viewer.ActivateGrid(Aspect_GT_Rectangular, Aspect_GDM_Lines)
            # Tinte chiare: la griglia è un riferimento, non deve coprire il pezzo.
            self.viewer.Grid(True).SetColors(color((0.70, 0.76, 0.81)), color((0.55, 0.62, 0.68)))

    # ============================================================== camera
    def fit(self) -> None:
        """Inquadra tutto il modello; se è vuoto, 150 mm attorno all'origine."""
        if self._items:
            self.view.FitAll(0.08, False)
        else:
            c = self.view.Camera()
            c.MoveEyeTo(gp_Pnt(*(300 * v for v in self._eye_direction())))
            c.SetCenter(gp_Pnt(0, 0, 0))
            c.SetScale(150)
        self.view.ZFitAll()
        self.redraw()
        self._moved()

    def _eye_direction(self) -> tuple[float, float, float]:
        """Versore che va dal modello verso l'occhio."""
        d = self.view.Camera().Direction()
        return -d.X(), -d.Y(), -d.Z()

    def fit_refs(self, refs, margin: float = 0.15) -> None:
        """Inquadra gli elementi indicati, con un bordo pari a `margin` volte la loro dimensione."""
        b = Bnd_Box()
        for r in refs:
            s = self.doc.shape_of(r)
            if s is not None:
                BRepBndLib.Add_s(s, b)
        if b.IsVoid():
            return self.fit()
        # Un vertice o una faccia minuscola darebbero uno zoom eccessivo.
        b.Enlarge(max(1e-3, margin * math.sqrt(b.SquareExtent())))
        self.view.FitAll(b, 0.1, False)
        self.view.ZFitAll()
        self.redraw()
        self._moved()

    def set_standard(self, name: str, fit: bool = True) -> None:
        """Orienta la vista come una di STANDARD_VIEWS."""
        self.view.SetProj(STANDARD_VIEWS[name], False)
        if fit:
            self.fit()

    def look_along(self, normal: gp_Dir) -> None:
        """Guarda una faccia frontalmente, tenendo la vista il più dritta possibile."""
        self.view.SetProj(normal.X(), normal.Y(), normal.Z())
        up = gp_Dir(0, 1, 0) if abs(normal.Z()) > 0.95 else gp_Dir(0, 0, 1)
        self.view.Camera().SetUp(up)
        self.view.Camera().OrthogonalizeUp()
        self.redraw()
        self._moved()

    def is_perspective(self) -> bool:
        """True se la proiezione è prospettica."""
        return not self.view.Camera().IsOrthographic()

    def set_perspective(self, on: bool) -> None:
        """Passa tra proiezione prospettica e ortografica."""
        P = Graphic3d_Camera.Projection_e
        self.view.Camera().SetProjectionType(P.Projection_Perspective if on else P.Projection_Orthographic)
        self.view.ZFitAll()
        self.redraw()

    def camera(self) -> dict:
        """Stato della camera in valori semplici, salvabile in JSON."""
        c = self.view.Camera()
        xyz = lambda p: [p.X(), p.Y(), p.Z()]
        return {"eye": xyz(c.Eye()), "center": xyz(c.Center()), "up": xyz(c.Up()),
                "scale": c.Scale(), "perspective": self.is_perspective()}

    def set_camera(self, s: dict, record: bool = True) -> None:
        """Ripristina uno stato restituito da `camera`."""
        self.set_perspective(s["perspective"])
        c = self.view.Camera()
        c.SetEyeAndCenter(gp_Pnt(*s["eye"]), gp_Pnt(*s["center"]))
        c.SetUp(gp_Dir(*s["up"]))
        c.SetScale(s["scale"])
        self.view.ZFitAll()
        self.redraw()
        if record:
            self._moved()

    def _moved(self) -> None:
        """Registra la vista nella cronologia di "precedente" e "successiva"."""
        s = self.camera()
        if self._history_pos >= 0 and self._history[self._history_pos] == s:
            return
        self._history = [*self._history[:self._history_pos + 1], s][-30:]
        self._history_pos = len(self._history) - 1
        self.camera_changed.emit()

    def step_history(self, delta: int) -> None:
        """Torna alla vista precedente (-1) o avanza alla successiva (+1)."""
        i = self._history_pos + delta
        if 0 <= i < len(self._history):
            self._history_pos = i
            self.set_camera(self._history[i], record=False)

    def snapshot(self, path: str) -> bool:
        """Salva l'immagine della vista su file."""
        return self.view.Dump(path)

    # --------------------------------------------- conversioni schermo-modello
    def to_pixel(self, p: gp_Pnt) -> tuple[float, float]:
        """Posizione sullo schermo di un punto del modello."""
        return self.view.Convert(p.X(), p.Y(), p.Z())

    def on_plane(self, x: int, y: int, axes: gp_Ax3) -> gp_Pnt | None:
        """Punto del piano sotto un pixel; None se il piano si vede quasi di taglio."""
        px, py, pz, dx, dy, dz = self.view.ConvertWithProj(x, y)
        n, d, eye = gp_Vec(axes.Direction()), gp_Vec(dx, dy, dz), gp_Pnt(px, py, pz)
        along = n.Dot(d)
        if abs(along) < 0.05 * d.Magnitude():
            return None
        return eye.Translated(d.Multiplied(gp_Vec(eye, axes.Location()).Dot(n) / along))

    def pixel_size(self) -> float:
        """Lunghezza nel modello corrispondente a un pixel, al centro della vista."""
        return self.view.Convert(1000) / 1000

    def drag_along(self, origin: gp_Pnt, direction: gp_Dir, dx: int, dy: int) -> float:
        """Distanza lungo `direction` che corrisponde a un movimento del mouse.

        Si proietta la direzione sullo schermo e si misura quanto il mouse si
        è mosso in quel verso. Se la direzione punta verso chi guarda, sullo
        schermo è quasi un punto: allora vale il movimento verticale.
        """
        px = self.pixel_size()
        step = 200 * px
        x0, y0 = self.to_pixel(origin)
        x1, y1 = self.to_pixel(gp_Pnt(origin.X() + direction.X() * step,
                                      origin.Y() + direction.Y() * step,
                                      origin.Z() + direction.Z() * step))
        vx, vy = x1 - x0, y1 - y0
        n2 = vx * vx + vy * vy
        if n2 < 20 ** 2:
            return -dy * px
        return (dx * vx + dy * vy) / n2 * step

    # =========================================================== selezione
    def _activate(self, ais) -> None:
        """Rende selezionabili gli elementi del corpo previsti dal filtro."""
        self.ctx.Deactivate(ais)
        for m in FILTERS[self.filter]:
            self.ctx.Activate(ais, m)
        if any(item[0] is ais and item[2][3] for item in self._items.values()):
            # A parità di profondità vince lo schizzo, altrimenti disegnato sulla
            # faccia di un solido non si potrebbe cliccare.
            owners = AIS_NListOfEntityOwner()
            self.ctx.MainSelector().ActiveOwners(owners)
            for o in owners:
                if o.Selectable() is ais:
                    o.SetPriority({TopAbs_VERTEX: 9, TopAbs_EDGE: 8}.get(o.Shape().ShapeType(), 6))

    def set_filter(self, name: str) -> None:
        """Cambia il filtro di selezione (vedi FILTERS)."""
        self.filter = name
        for ais, _, _ in self._items.values():
            self._activate(ais)

    def _ref_of(self, owner) -> Ref | None:
        """Riferimento corrispondente a ciò che OCCT ha rilevato."""
        if owner is None or not hasattr(owner, "Shape"):
            return None               # cubo delle viste, manipolatore, griglia
        obj = owner.Selectable()
        for bid, (ais, _, _) in self._items.items():
            if ais is obj:
                s = owner.Shape()
                body = self.doc.body(bid)
                # Una trave è un oggetto unico: ogni suo tratto seleziona il corpo.
                if s.IsSame(body.shape) or (body.beam and s.ShapeType() == TopAbs_EDGE):
                    return Ref(bid, BODY)
                kind = _KIND_OF.get(s.ShapeType())
                i = body.topo.index(kind, s) if kind else 0
                return Ref(bid, kind, i) if i else None
        return None

    def detect(self, x: int, y: int) -> Ref | None:
        """Elemento sotto il punto dello schermo; lo evidenzia."""
        self.ctx.MoveTo(x, y, self.view, True)
        return self._ref_of(self.ctx.DetectedOwner()) if self.ctx.HasDetected() else None

    def _pick_box(self, x0, y0, x1, y1) -> list[Ref]:
        """Elementi nel rettangolo. Con il filtro "smart" prende i corpi interi."""
        smart = self.filter == "smart"
        if smart:
            self.set_filter("body")
        self.ctx.MainSelector().AllowOverlapDetection(self.box_touching)
        self.ctx.SelectRectangle(Graphic3d_Vec2i(min(x0, x1), min(y0, y1)),
                                 Graphic3d_Vec2i(max(x0, x1), max(y0, y1)), self.view)
        refs = []
        self.ctx.InitSelected()
        while self.ctx.MoreSelected():
            r = self._ref_of(self.ctx.SelectedOwner())
            if r is not None:
                refs.append(r)
            self.ctx.NextSelected()
        # L'evidenziazione la gestisce `highlight`: quella di OCCT va tolta.
        self.ctx.ClearSelected(False)
        self.ctx.MainSelector().AllowOverlapDetection(False)
        if smart:
            self.set_filter("smart")
        return refs

    # =============================================================== mouse
    def mousePressEvent(self, e):
        """Memorizza il punto di partenza; l'azione si decide al primo movimento."""
        x, y = self._xy(e)
        self._press = (x, y, e.button(), e.modifiers())
        self._last = (x, y)
        if e.button() == Qt.MiddleButton:
            mod = e.modifiers()
            self._start_nav("pan" if mod & Qt.ControlModifier else
                            "zoom" if mod & Qt.ShiftModifier else "orbit", x, y)
        elif e.button() == Qt.LeftButton and self.nav_mode:
            self._start_nav(self.nav_mode, x, y)

    def _start_nav(self, what: str, x: int, y: int) -> None:
        """Comincia a ruotare, traslare o zoomare."""
        self._action = what
        if what == "orbit":
            self.view.StartRotation(x, y)

    def mouseMoveEvent(self, e):
        """Trascinamento in corso, oppure evidenziazione sotto il cursore."""
        x, y = self._xy(e)
        lx, ly = self._last
        if self._press is None:
            self._last = (x, y)
            if self._drawing():
                self.tool.hover(x, y)
            else:
                self.hovered.emit(self.detect(x, y))
            return
        x0, y0, button, _ = self._press
        if self._action is None:
            if button != Qt.LeftButton or max(abs(x - x0), abs(y - y0)) < self.DRAG_PIXELS:
                return
            # Lo strumento attivo ha la precedenza; se rifiuta, è un rettangolo.
            ref = None if self._drawing() else self.detect(x0, y0)
            if self.tool is not None and self.tool.drag_start(x0, y0, ref):
                self._action = "tool"
            else:
                self._action = "box"
        if self._action == "orbit":
            self.view.Rotation(x, y)
        elif self._action == "pan":
            self.view.Pan(x - lx, ly - y)
        elif self._action == "zoom":
            self.view.Zoom(0, 0, round(ly - y), 0)
        elif self._action == "tool":
            self.tool.drag_move(x, y)
        elif self._action == "box":
            h = round(self.height() * self.devicePixelRatioF())
            # AIS_RubberBand conta le y dal basso, Qt dall'alto.
            self._band.SetRectangle(min(x0, x), h - max(y0, y), max(x0, x), h - min(y0, y))
            if self.ctx.IsDisplayed(self._band):
                self.ctx.Redisplay(self._band, False)
            else:
                self.ctx.Display(self._band, 0, -1, False)
            self.redraw()
        self._last = (x, y)

    def mouseReleaseEvent(self, e):
        """Conclude il trascinamento o registra il clic."""
        if self._press is None or e.button() != self._press[2]:
            return
        x, y = self._xy(e)
        x0, y0, button, mod = self._press
        add = bool(mod & Qt.ControlModifier)
        action, self._action, self._press = self._action, None, None
        if action in ("orbit", "pan", "zoom"):
            self.view.ZFitAll()
            self._moved()
        elif action == "tool":
            self.tool.drag_end()
        elif action == "box":
            self.ctx.Remove(self._band, False)
            self.box_picked.emit(self._pick_box(x0, y0, x, y), add)
            self.redraw()
        elif button == Qt.LeftButton:
            self._click(x, y, add)
        elif button == Qt.RightButton:
            self.detect(x, y)
            self.menu_requested.emit(e.globalPosition().toPoint())

    def _click(self, x: int, y: int, add: bool) -> None:
        """Clic sinistro: cubo delle viste, manopole dello strumento o selezione."""
        ref = self.detect(x, y)
        if ref is None and self.ctx.HasDetected():
            owner = self.ctx.DetectedOwner()
            if owner.Selectable() is self._cube:
                self.view.SetProj(owner.MainOrientation(), False)
                self.fit()
            return
        if self._drawing():
            self.tool.point(x, y, add)
        else:
            self.picked.emit(ref, add)

    def _drawing(self) -> bool:
        """True se clic e movimenti servono a disegnare, non a selezionare."""
        return self.tool is not None and self.tool.draws and self._plane is not None

    def keyPressEvent(self, e):
        """Una cifra scritta durante il disegno va nella prima quota dello strumento."""
        if self._drawing() and e.text() and e.text() in "0123456789.,-" and self.tool.dims:
            field = next((w for w in self.tool.dims if w.isVisible() and w not in self.tool.locked), None)
            if field:
                field.setFocus()
                field.selectAll()
                return QApplication.sendEvent(field, e)
        super().keyPressEvent(e)

    def mouseDoubleClickEvent(self, e):
        """Doppio clic: estende la selezione (catena di spigoli, corpo intero)."""
        if e.button() == Qt.LeftButton and self._drawing():
            return self.tool.close_curve()
        if e.button() == Qt.LeftButton and not self.nav_mode:
            ref = self.detect(*self._xy(e))
            if ref is not None:
                self.double_picked.emit(ref, bool(e.modifiers() & Qt.ControlModifier))

    def wheelEvent(self, e):
        """Zoom centrato sul cursore."""
        x, y = self._xy(e)
        d = e.angleDelta().y() / 8
        self.view.StartZoomAtPoint(x, y)
        self.view.ZoomAtPoint(0, 0, round(d), 0)
        self.view.ZFitAll()
        self.redraw()
        self._moved()

    def leaveEvent(self, _):
        """Toglie l'evidenziazione quando il cursore esce dalla vista."""
        if self._press is None:
            self.ctx.ClearDetected(True)
            self.hovered.emit(None)
