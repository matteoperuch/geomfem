"""Colori e foglio di stile dell'interfaccia.

Tutti i colori stanno qui: gli altri moduli non ne definiscono di propri.
"""
from PySide6.QtGui import QColor, QPalette

ACCENT = "#1f6fb2"          # blu: strumento attivo, schede, evidenziazioni
SELECT = (1.0, 0.55, 0.0)   # arancio: geometria selezionata nella vista
HOVER = (0.10, 0.60, 0.95)  # azzurro: geometria sotto il cursore
PREVIEW = (0.20, 0.65, 0.35)      # verde: anteprima che aggiunge materiale
PREVIEW_CUT = (0.85, 0.25, 0.20)  # rosso: anteprima che toglie materiale
SKETCH = (0.10, 0.35, 0.65)       # blu: curve degli schizzi
SIDE_TOP = (0.10, 0.80, 0.85)      # ciano: lato superiore di una parete (come in SpaceClaim)
SIDE_BOTTOM = (0.20, 0.70, 0.25)   # verde: lato inferiore
VIEW_TOP = (0.80, 0.86, 0.92)     # sfondo della vista, in alto
VIEW_BOTTOM = (0.97, 0.98, 0.99)  # sfondo della vista, in basso

QSS = """
QMainWindow, QWidget { font-family: "Segoe UI", "DejaVu Sans", sans-serif; font-size: 9pt; color: #22303c; }
QMainWindow { background: #dfe5ea; }
QMainWindow::separator { background: #dfe5ea; width: 5px; height: 5px; }
QMainWindow::separator:hover { background: #a9c4da; }

#ribbon { background: #f6f8fa; border-bottom: 1px solid #c3ccd4; }
#ribbonTop { background: #2b4a63; }
#ribbonTop QLabel { color: #dce7f0; }
#fileButton { background: %(a)s; color: white; border: none; padding: 5px 18px; font-weight: 600; }
#fileButton:hover, #fileButton:pressed { background: #2f86cf; }
#fileButton::menu-indicator { image: none; width: 0; }
#qat { background: transparent; border: none; border-radius: 3px; padding: 3px; }
#qat:hover { background: #46708f; }
QTabBar#ribbonTabs { background: #2b4a63; }
QTabBar#ribbonTabs::tab { background: transparent; color: #dce7f0; padding: 6px 15px; border: none; }
QTabBar#ribbonTabs::tab:hover { background: #3d627f; }
QTabBar#ribbonTabs::tab:selected { background: #f6f8fa; color: %(a)s; font-weight: 600; }
#ribbonGroup { border-right: 1px solid #d5dce2; }
#ribbonCaption { color: #6b7a87; font-size: 8pt; }
#ribbonGroup QToolButton { border: 1px solid transparent; border-radius: 3px; padding: 2px 4px; background: transparent; }
#ribbonGroup QToolButton:hover { background: #e2edf6; border-color: #a9c9e3; }
#ribbonGroup QToolButton:checked { background: #cfe3f4; border-color: %(a)s; }
#ribbonGroup QToolButton:pressed { background: #bcd8ef; }
#ribbonGroup QToolButton:disabled { color: #8c99a4; }
#ribbonGroup QToolButton[placeholder="true"] { border: 1px dashed #c5ced6; }
#ribbon QScrollBar:horizontal { height: 6px; background: transparent; }
#ribbon QScrollBar::handle:horizontal { background: #b9c4cd; border-radius: 3px; }
#ribbon QScrollBar::add-line, #ribbon QScrollBar::sub-line { width: 0; }

QDockWidget { titlebar-close-icon: none; }
QDockWidget::title { background: #cfd9e1; padding: 5px 8px; text-align: left; }
QDockWidget > QWidget { background: #ffffff; }
QTabBar::tab { background: #dfe5ea; padding: 4px 9px; border: 1px solid #c3ccd4; }
QTabBar::tab:selected { background: #ffffff; color: %(a)s; }

QTreeWidget, QListWidget { background: white; border: none; outline: 0; }
QTreeWidget::item, QListWidget::item { padding: 2px 0; }
QTreeWidget::item:hover, QListWidget::item:hover { background: #eaf2f9; }
QTreeWidget::item:selected, QListWidget::item:selected { background: #cfe3f4; color: #22303c; }
QHeaderView::section { background: #eef2f5; border: none; border-bottom: 1px solid #d5dce2; padding: 3px 6px; }

QPushButton { background: #f3f6f8; border: 1px solid #b9c4cd; border-radius: 3px; padding: 4px 10px; }
QPushButton:hover { background: #e2edf6; border-color: #7fb0d6; }
QPushButton:disabled { color: #9aa6b0; }
QPushButton#primary { background: %(a)s; border-color: %(a)s; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #2f86cf; }
QPushButton#primary:disabled { background: #b8cbd9; border-color: #b8cbd9; }
#toolTitle { font-size: 11pt; font-weight: 600; color: %(a)s; }
#hint { color: #566673; }
#result { background: #eef5fb; border: 1px solid #c4dced; border-radius: 3px; padding: 6px; }
#warning { background: #fff4e0; border: 1px solid #eccf97; border-radius: 3px; padding: 6px; }

#guides { background: #f0f3f6; border-right: 1px solid #c3ccd4; }
#guides QToolButton { border: 1px solid transparent; border-radius: 3px; padding: 4px; }
#guides QToolButton:hover { background: #e2edf6; border-color: #a9c9e3; }
#guides QToolButton:checked { background: #cfe3f4; border-color: %(a)s; }
QStatusBar { background: #eef2f5; border-top: 1px solid #c3ccd4; }
QStatusBar::item { border: none; }
QToolTip { background: #ffffff; color: #22303c; border: 1px solid #a9b6c1; padding: 4px; }
""" % {"a": ACCENT}


def apply(app) -> None:
    """Imposta stile, tavolozza chiara e foglio di stile sull'applicazione.

    La tavolozza va forzata: con Windows in tema scuro i controlli non coperti
    dal foglio di stile avrebbero testo chiaro su sfondo chiaro.
    """
    app.setStyle("Fusion")
    p = QPalette()
    for role, color in ((QPalette.Window, "#f6f8fa"), (QPalette.Base, "#ffffff"),
                        (QPalette.AlternateBase, "#f3f6f9"), (QPalette.Button, "#f3f6f8"),
                        (QPalette.Text, "#22303c"), (QPalette.WindowText, "#22303c"),
                        (QPalette.ButtonText, "#22303c"), (QPalette.Highlight, "#cfe3f4"),
                        (QPalette.HighlightedText, "#22303c"), (QPalette.PlaceholderText, "#8c99a4")):
        p.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor("#9aa6b0"))
    app.setPalette(p)
    app.setStyleSheet(QSS)
