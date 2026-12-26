"""Test della finestra: mouse simulato sulla vista 3D vera.

Servono PySide6 e uno schermo. Su Linux senza schermo:
    xvfb-run -s "-screen 0 1440x900x24" pytest
Altrimenti questi test vengono saltati.
"""
import math
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
if sys.platform.startswith("linux"):
    if not os.environ.get("DISPLAY"):
        pytest.skip("serve uno schermo X11", allow_module_level=True)
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from OCP.gp import gp_Pnt
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from femsimp.gui import ops, query, theme
from femsimp.gui.document import BODY, EDGE, FACE, Document, Ref
from make_assembly import make_assembly


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    """Una sola finestra per tutti i test, con impostazioni in una cartella temporanea."""
    from femsimp.gui.main_window import MainWindow
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path_factory.mktemp("cfg")))
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    w = MainWindow()
    # Le impostazioni vere dell'utente non devono influenzare i test, né cambiare.
    w._settings = QSettings(str(tmp_path_factory.mktemp("ini") / "gui.ini"), QSettings.IniFormat)
    w.resize(1300, 850)
    w.show()
    for _ in range(20):
        app.processEvents()
    yield w
    w.doc.modified = False
    w.close()


@pytest.fixture
def box(window):
    """Documento con un cubo 20 x 20 x 20 centrato sull'origine, visto in isometria."""
    doc = Document()
    b = doc.add_body(ops.box(20, 20, 20), "Cubo")
    window._load(doc)
    window.view.set_filter("smart")
    window.view.set_standard("Isometrica")
    QApplication.processEvents()
    return b


def _event(w, kind, x, y, button, buttons, mod=Qt.NoModifier):
    """Invia un evento del mouse alla vista."""
    p = QPointF(x, y)
    QApplication.sendEvent(w.view, QMouseEvent(kind, p, w.view.mapToGlobal(p), button, buttons, mod))


def _pixel(w, *xyz):
    """Posizione in pixel logici di un punto del modello."""
    x, y = w.view.to_pixel(gp_Pnt(*map(float, xyz)))
    r = w.view.devicePixelRatioF()
    return x / r, y / r


def _click(w, x, y, mod=Qt.NoModifier):
    """Clic sinistro."""
    _event(w, QEvent.MouseMove, x, y, Qt.NoButton, Qt.NoButton)
    _event(w, QEvent.MouseButtonPress, x, y, Qt.LeftButton, Qt.LeftButton, mod)
    _event(w, QEvent.MouseButtonRelease, x, y, Qt.LeftButton, Qt.NoButton, mod)


def _drag(w, x0, y0, x1, y1, button=Qt.LeftButton):
    """Trascinamento in dieci passi."""
    _event(w, QEvent.MouseMove, x0, y0, Qt.NoButton, Qt.NoButton)
    _event(w, QEvent.MouseButtonPress, x0, y0, button, button)
    for i in range(1, 11):
        _event(w, QEvent.MouseMove, x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * i / 10, Qt.NoButton, button)
    _event(w, QEvent.MouseButtonRelease, x1, y1, button, Qt.NoButton)


def test_click_selects_face_and_body(window, box):
    """Clic = faccia, Ctrl + clic = aggiunge, clic nel vuoto = svuota."""
    top = _pixel(window, 0, 0, 20)
    _click(window, *top)
    assert [r.kind for r in window.selection.refs] == [FACE]
    assert query.center_normal(window.doc.shape_of(window.selection.refs[0]))[1].Z() == pytest.approx(1)
    _click(window, *_pixel(window, 10, 0, 10), Qt.ControlModifier)
    assert len(window.selection) == 2
    _click(window, 5, window.view.height() / 2)
    assert not window.selection.refs


def test_drag_pull_and_undo(window, box):
    """Trascinando verso l'alto la faccia superiore il cubo cresce; annulla lo riporta com'era."""
    window.set_tool("pull")
    x, y = _pixel(window, 0, 0, 20)
    x1, y1 = _pixel(window, 0, 0, 30)
    _drag(window, x, y, x1, y1)
    height = query.bbox(window.doc.bodies()[0].shape)[5]
    assert height == pytest.approx(30, abs=0.8)       # scatto a valori tondi
    window.actions_["undo"].trigger()
    assert query.volume(window.doc.bodies()[0].shape) == pytest.approx(8000)


def test_round_from_options(window, box):
    """Spigolo selezionato, valore scritto, Applica."""
    window.set_tool("pull")
    window.selection.set([Ref(box.id, EDGE, 1)])
    window.tool.value.setValue(2)
    window.tool.apply()
    assert query.volume(window.doc.bodies()[0].shape) == pytest.approx(8000 - (4 - math.pi) * 20)


def test_failed_operation_keeps_document(window, box):
    """Un'operazione impossibile mostra un avviso e non lascia tracce."""
    window.set_tool("pull")
    window.selection.set([Ref(box.id, EDGE, 1)])
    window.tool.value.setValue(500)
    window.tool.apply()
    assert window.tool.message.text() and window.doc.undo_label() is None
    assert query.volume(window.doc.bodies()[0].shape) == pytest.approx(8000)


def test_move_with_values(window, box):
    """Sposta con valori scritti; la selezione resta sul corpo."""
    window.selection.set([Ref(box.id, FACE, 1)])
    window.set_tool("move")
    assert window.selection.refs == [Ref(box.id, BODY)]     # la faccia vale per il corpo
    window.tool.d[0].setValue(15)
    window.tool.apply()
    assert query.bbox(window.doc.bodies()[0].shape)[0] == pytest.approx(5)
    assert window.selection.refs == [Ref(box.id, BODY)]


def test_box_selection_and_tree(window):
    """Il rettangolo prende tutti i corpi e l'albero li evidenzia; la visibilità li toglie."""
    window._load(make_assembly())
    QApplication.processEvents()
    v = window.view
    _drag(window, 2, 2, v.width() - 3, v.height() - 3)
    assert len(window.selection.bodies()) == 7
    assert len(window.tree.selectedItems()) == 7
    plate = window.doc.bodies()[0]
    window.modify("Nascondi", lambda: setattr(plate, "visible", False))
    assert v.ais_of(plate.id) is None


def test_simplify_tool(window):
    """Semplifica trova le feature della piastra e della flangia e le rimuove."""
    window._load(make_assembly())
    window.set_tool("simplify")
    window.tool.find()
    assert len(window.selection) == 26       # 14 facce di fori e 12 di raccordi
    window.tool.apply()
    v = [query.volume(b.shape) for b in window.doc.bodies()]
    import math
    assert v[0] == pytest.approx(100 * 60 * 20 - math.pi * 100 * 20)
    assert v[2] == pytest.approx(math.pi * (25 ** 2 - 10 ** 2) * 8)


def test_small_faces_tool(window):
    """Facce piccole: trova, elenca, elimina; annulla riporta la geometria."""
    doc = Document()
    doc.add_body(ops.combine(ops.box(40, 40, 10), [ops.box(0.5, 0.5, 0.2, (5, 5, 10))], "unite"))
    window._load(doc)
    window.set_tool("small_faces")
    window.tool.find()
    assert len(window.selection) == window.tool.list.count() == 5
    window.tool.apply()
    assert query.volume(window.doc.bodies()[0].shape) == pytest.approx(16000)
    assert "5" in window.tool.message.text() and not window.selection.refs
    window.actions_["undo"].trigger()
    assert query.volume(window.doc.bodies()[0].shape) == pytest.approx(16000.05)


def test_midsurface_tool(window):
    """Superficie media: clic su una faccia, creazione, annulla."""
    doc = Document()
    solid = doc.add_body(ops.combine(ops.box(100, 60, 6), [ops.box(4, 60, 40)], "unite"), "T")
    window._load(doc)
    window.view.set_standard("Isometrica")
    QApplication.processEvents()
    window.set_tool("midsurface")
    t = window.tool
    _click(window, *_pixel(window, 30, 0, 6))
    assert t.list.count() == 1                      # le due metà della piastra, stesso spessore
    assert sum(v[1] for v in t.pairs[solid.id].values()) == 2
    _click(window, *_pixel(window, 30, 0, 6))       # secondo clic: esclude la coppia
    assert sum(v[1] for v in t.pairs[solid.id].values()) == 1
    t.find()
    assert t.list.count() == 2
    t.apply()
    made = [b for b in window.doc.bodies() if b.thickness]
    assert sorted(b.name for b in made) == ["T 4 mm", "T 6 mm"]
    assert sum(query.area(b.shape) for b in made) == pytest.approx(100 * 60 + 37 * 60)
    assert not window.doc.body(solid.id).visible
    window.heal()                                   # non deve fallire per le superfici
    window.actions_["undo"].trigger()
    window.actions_["undo"].trigger()
    assert [b.name for b in window.doc.bodies()] == ["T"] and window.doc.bodies()[0].visible


def test_decompose_tool(window):
    """Scomponi, poi Superficie media sugli elementi: tutto collegato, con annulla."""
    from make_beam import make_ipe
    doc = Document()
    doc.add_body(make_ipe(), "IPE")
    window._load(doc)
    window.set_tool("decompose")
    window.tool.find()
    assert len(window.selection) == 4               # i raccordi tra anima e ali
    window.tool.apply()
    assert [b.name for b in window.doc.bodies()] == ["IPE.1", "IPE.2", "IPE.3"]
    assert sum(query.volume(b.shape) for b in window.doc.bodies()) == pytest.approx(600 * (183 * 5.6 + 1700))
    window.set_tool("midsurface")
    window.tool.find()
    window.tool.apply()
    made = [b for b in window.doc.bodies() if b.thickness]
    assert sorted(b.thickness for b in made) == [5.6, 8.5, 8.5]
    assert sum(query.area(b.shape) for b in made) == pytest.approx(600 * (191.5 + 200))
    assert "collegate" not in window.tool.message.text()
    window.actions_["undo"].trigger()
    window.actions_["undo"].trigger()
    assert [b.name for b in window.doc.bodies()] == ["IPE"]


def test_beam_tool(window):
    """Estrai travi: due profili collegati, vista delle sezioni, spostamento e annulla."""
    from make_thin import block
    doc = Document()
    doc.add_body(block(0, 0, 0, 40, 40, 1000), "Colonna")
    doc.add_body(block(40, 0, 940, 800, 40, 1000), "Trave")
    doc.add_body(block(-50, -50, -10, 90, 90, 0), "Piastra")
    window._load(doc)
    window.set_tool("beams")
    window.tool.find()
    assert [len(r[1]) for r in window.tool.rows] == [1, 1]
    assert "Piastra" in window.tool.message.text()
    window.tool.apply()
    made = [b for b in window.doc.bodies() if b.beam]
    assert [b.name for b in made] == ["Colonna (Rettangolo 40×40)", "Trave (Rettangolo 60×40)"]
    assert [round(b.beam.length, 6) for b in made] == [970, 780]
    assert window.doc.bodies()[0].visible is False
    assert dict(query.properties(BODY, made[1].shape, beam=made[1].beam))["Sezione"][0] == ("Profilo", "Rettangolo 60×40")
    window.actions_["sections"].trigger()
    assert len(window.view._sections) == 2
    window.selection.set([Ref(made[1].id, BODY)])
    window.set_tool("move")
    window.tool.d[0].setValue(100)
    window.tool.apply()
    moved = window.doc.body(made[1].id)
    assert moved.beam.path[0][0].X() == pytest.approx(120)
    assert query.bbox(moved.shape)[0] == pytest.approx(120, abs=1e-3)
    window.actions_["undo"].trigger()
    assert window.doc.body(made[1].id).beam.path[0][0].X() == pytest.approx(20)
    window.actions_["sections"].trigger()
    assert not window.view._sections
    window.actions_["undo"].trigger()
    assert len(window.doc.bodies()) == 3


def test_views(window, box):
    """Vista standard, vista salvata e ritorno alla precedente."""
    v = window.view
    v.set_standard("Alto")
    top = v.camera()
    v.set_standard("Fronte")
    assert v.camera()["up"] == pytest.approx([0, 0, 1], abs=1e-6)
    v.set_camera(top)
    assert v.camera()["eye"] == pytest.approx(top["eye"], abs=1e-3)
    v.step_history(-1)
    assert v.camera()["up"] == pytest.approx([0, 0, 1], abs=1e-6)


def test_every_tool_opens(window, box):
    """Ogni strumento si attiva con e senza selezione, e Applica non solleva errori."""
    for key in window.tools:
        window.selection.clear()
        window.set_tool(key)
        window.tool.apply()
        window.selection.set([Ref(box.id, BODY)])
        window.set_tool(key)
    window.view.set_section(None)


def test_decimal_comma(window):
    """Virgola e punto sono entrambi separatori decimali."""
    n = window.tools["pull"].value
    assert n.valueFromText("2,5") == n.valueFromText("2.5") == 2.5


def _at(w, u, v):
    """Pixel di un punto dello schizzo in corso."""
    p = w.session.data.to_world((u, v))
    return _pixel(w, p.X(), p.Y(), p.Z())


def test_sketch_on_face_and_pull(window, box):
    """Cerchio disegnato su una faccia, tirato verso l'interno: diventa un foro."""
    before = window.view.camera()
    window.set_tool("sketch")
    _click(window, *_pixel(window, 0, 0, 20))
    window.tool.apply()
    assert window.tool.key == "line" and window.session.data.origin[2] == pytest.approx(20)
    window.set_tool("circle")
    _click(window, *_at(window, 0, 0))
    _click(window, *_at(window, 5, 0))
    window.set_tool("pull")
    assert window.view.camera()["eye"] == pytest.approx(before["eye"], abs=1e-3)
    sketch = next(b for b in window.doc.bodies() if b.sketch)
    assert window.selection.refs == [Ref(sketch.id, FACE, 1)]
    # La regione è complanare alla faccia del cubo: il clic deve prendere la regione.
    window.selection.clear()
    _click(window, *_pixel(window, 2, 0, 20))
    assert window.selection.refs == [Ref(sketch.id, FACE, 1)]
    window.tool.value.setValue(-20)
    window.tool.apply()
    r = sketch.sketch.curves[0][2]
    assert query.volume(window.doc.body(box.id).shape) == pytest.approx(8000 - 20 * math.pi * r * r, rel=1e-4)
    assert not window.doc.body(sketch.id).visible


def test_sketch_dimensions_undo_and_edit(window, box):
    """Quota scritta a mano, annulla, Esc e modifica di una curva già disegnata."""
    window.set_tool("line")
    _click(window, *_at(window, 0, 0))
    _event(window, QEvent.MouseMove, *_at(window, 6, 0), Qt.NoButton, Qt.NoButton)
    window.tool.length.setValue(12.5)
    window.tool.apply()
    assert window.session.data.curves == (("line", (0, 0), (12.5, 0)),)
    window.escape()                 # finisce la catena
    assert window.tool.key == "line"
    window.actions_["undo"].trigger()
    assert window.session.data.curves == ()
    window.set_tool("circle")
    _click(window, *_at(window, 0, 0))
    _event(window, QEvent.MouseMove, *_at(window, 4, 0), Qt.NoButton, Qt.NoButton)
    window.tool.d.setValue(8)
    window.tool.apply()
    window.set_tool("sketch_edit")
    _click(window, *_at(window, 4, 0))
    window.tool.a.setValue(11)
    window.tool.apply()
    assert window.session.data.curves[0][2] == pytest.approx(5.5)
    window.delete()
    assert window.session.data.curves == ()
    window.escape()
    assert window.tool.key == "select" and window.session.empty is None


def test_sketch_offset_trim_and_fillet(window, box):
    """I tre comandi con il mouse su un rettangolo tagliato da una linea."""
    window.set_tool("rect")
    _click(window, *_at(window, 0, 0))
    _click(window, *_at(window, 8, 6))
    window.set_tool("line")
    _click(window, *_at(window, 4, -2))
    _click(window, *_at(window, 4, 8))
    window.set_tool("sketch_trim")
    _click(window, *_at(window, 4, 7))
    _click(window, *_at(window, 4, -1))
    line = window.session.data.curves[-1]
    assert math.dist(*line[1:]) == pytest.approx(6)
    _click(window, *_at(window, 4, 3))
    assert len(window.session.data.curves) == 4
    window.set_tool("sketch_fillet")
    window.tool.r.setValue(2)
    _click(window, *_at(window, 8, 6))
    assert window.session.data.curves[-1][0] == "arc"
    window.set_tool("sketch_offset")
    _click(window, *_at(window, 4, 0))
    _event(window, QEvent.MouseMove, *_at(window, 4, -2), Qt.NoButton, Qt.NoButton)
    window.tool.d.setValue(1)
    window.tool.apply()
    sketch = next(b for b in window.doc.bodies() if b.sketch)
    # Tra i due contorni: perimetro per 1, più i tre angoli vivi e il quarto di cerchio.
    ring = (28 - 4 + math.pi) + 3 + math.pi / 4
    got = sorted(query.area(sketch.topo.sub(FACE, i)) for i in range(1, sketch.topo.count(FACE) + 1))
    assert got == pytest.approx(sorted([ring, 48 - (4 - math.pi)]), rel=1e-5)


def test_split_tool(window, box):
    """Corpo con un piano, faccia con una superficie di un altro corpo, lato in parti uguali."""
    window.set_tool("split")
    t = window.tool
    _click(window, *_pixel(window, 0, 0, 20))
    t.apply()
    assert [round(query.volume(b.shape)) for b in window.doc.bodies()] == [4000, 4000]
    window.actions_["undo"].trigger()
    other = window.doc.add_body(ops.cylinder(6, 5, at=(0, 0, 40)), "Cilindro")
    side = next(i for i in range(1, 4) if query.surface(other.topo.sub(FACE, i))["type"] == "Cilindro")
    window.refresh()
    t.what.setCurrentIndex(1)
    t.how.setCurrentIndex(1)
    _click(window, *_pixel(window, 7, 7, 20))
    window.selection.add([Ref(other.id, FACE, side)])
    t.apply()
    assert window.doc.body(box.id).topo.count(FACE) == 7
    t.what.setCurrentIndex(2)
    window.selection.set([Ref(box.id, EDGE, 1)])
    edges = window.doc.body(box.id).topo.count(EDGE)
    t.parts.setValue(3)
    t.apply()
    assert window.doc.body(box.id).topo.count(EDGE) == edges + 2
    t.what.setCurrentIndex(0)
    t.how.setCurrentIndex(0)


def test_groups_panel(window, box, monkeypatch):
    """Crea un gruppo, tira la sua faccia: il gruppo la segue. Il contenuto si cambia dal pannello."""
    from PySide6.QtWidgets import QInputDialog
    w, b = window, box
    top = next(i for i in range(1, 7) if query.bbox(b.topo.sub(FACE, i))[2] > 19.9)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Carico", True))
    w.selection.set([Ref(b.id, FACE, top)])
    w.create_group()
    row = lambda: w.groups.list.item(0).text()
    assert row() == "Carico  (1 faccia)" and w.groups.list.currentRow() == 0
    w.modify("Tira", lambda: setattr(b, "shape", ops.pull_face(b.shape, b.topo.sub(FACE, top), 5)))
    assert row() == "Carico  (1 faccia)"
    w.groups._select()
    (ref,) = w.selection.refs
    assert query.bbox(w.doc.shape_of(ref))[2] == pytest.approx(25, abs=1e-3)
    w.selection.add([Ref(b.id, BODY)])
    w.groups.edit()
    assert row() == "Carico  (1 faccia, 1 corpo)" and "ogni tipo" in w.groups.list.item(0).toolTip()
    w.doc.undo()
    w.refresh()
    assert row() == "Carico  (1 faccia)"
