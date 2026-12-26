"""Avvio dell'interfaccia grafica.

    femsimp-gui [file]            oppure   python -m femsimp.gui [file]

Senza argomenti si apre un documento vuoto.
"""
from __future__ import annotations

import os
import sys


def main(argv=None) -> int:
    """Crea l'applicazione Qt, apre l'eventuale file e avvia il ciclo degli eventi."""
    argv = sys.argv if argv is None else ["femsimp-gui", *argv]
    if sys.platform.startswith("linux"):
        # Il viewer usa X11: con Wayland Qt passerebbe un handle di altro tipo.
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print('Manca Qt. Installa l\'interfaccia con: python -m pip install -e ".[gui]"', file=sys.stderr)
        return 2
    from . import theme
    from .main_window import MainWindow

    def crash(kind, value, tb):
        """Errore imprevisto: lo mostra, perché con pythonw non c'è un terminale."""
        import traceback
        from PySide6.QtWidgets import QMessageBox
        sys.__excepthook__(kind, value, tb)
        box = QMessageBox(QMessageBox.Critical, "FEM CAD", f"Errore imprevisto: {value}")
        box.setDetailedText("".join(traceback.format_exception(kind, value, tb)))
        box.exec()

    sys.excepthook = crash
    app = QApplication(argv)
    app.setApplicationName("FEM CAD")
    theme.apply(app)
    win = MainWindow()
    win.show()
    if len(argv) > 1:
        win.open_path(argv[1])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
