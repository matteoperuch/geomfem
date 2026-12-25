"""Barra multifunzione (ribbon): schede, gruppi e pulsanti.

Il ribbon non conosce i comandi: riceve QAction già pronte dalla finestra
principale. Una QAction disabilitata con proprietà "placeholder" è un comando
previsto ma non ancora sviluppato: ha il bordo tratteggiato e un suggerimento
che lo dice.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QScrollArea, QStackedWidget,
                               QTabBar, QToolButton, QVBoxLayout, QWidget)


class RibbonGroup(QWidget):
    """Gruppo di pulsanti con la didascalia in basso."""

    def __init__(self, title: str):
        super().__init__(objectName="ribbonGroup")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 2)
        lay.setSpacing(1)
        self._row = QHBoxLayout()
        self._row.setSpacing(2)
        lay.addLayout(self._row, 1)
        lay.addWidget(QLabel(title, objectName="ribbonCaption", alignment=Qt.AlignCenter))

    def _button(self, action: QAction, big: bool) -> QToolButton:
        """Pulsante collegato all'azione, grande (icona sopra) o piccolo (a lato)."""
        b = QToolButton()
        b.setDefaultAction(action)
        b.setIconSize(QSize(32, 32) if big else QSize(18, 18))
        b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if big else Qt.ToolButtonTextBesideIcon)
        if big:
            # Il foglio di stile aggiunge margini che Qt non conta nella misura
            # del pulsante: senza un minimo il testo verrebbe abbreviato.
            lines = action.text().split("\n")
            b.setMinimumWidth(max(50, 14 + max(b.fontMetrics().horizontalAdvance(t) for t in lines)))
        b.setProperty("placeholder", bool(action.property("placeholder")))
        return b

    def large(self, *actions: QAction) -> "RibbonGroup":
        """Aggiunge pulsanti grandi, uno accanto all'altro."""
        for a in actions:
            self._row.addWidget(self._button(a, True), 0, Qt.AlignTop)
        return self

    def small(self, *actions: QAction, text: bool = True) -> "RibbonGroup":
        """Aggiunge pulsanti piccoli, in colonne di tre; senza `text` solo l'icona."""
        grid = QGridLayout()
        grid.setSpacing(0)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, a in enumerate(actions):
            b = self._button(a, False)
            if not text:
                b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            grid.addWidget(b, i % 3, i // 3, Qt.AlignLeft)
        grid.setRowStretch(3, 1)
        self._row.addLayout(grid)
        return self


class Ribbon(QWidget):
    """Ribbon completo: riga in alto (File, accesso rapido, schede) e pagine."""

    PAGE_HEIGHT = 100

    def __init__(self):
        super().__init__(objectName="ribbon")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        top = QWidget(objectName="ribbonTop")
        top.setAttribute(Qt.WA_StyledBackground)
        row = QHBoxLayout(top)
        row.setContentsMargins(0, 0, 10, 0)
        row.setSpacing(2)
        self.file_button = QToolButton(objectName="fileButton", text="File")
        self.file_button.setPopupMode(QToolButton.InstantPopup)
        row.addWidget(self.file_button)
        self._quick = QHBoxLayout()
        self._quick.setSpacing(1)
        self._quick.setContentsMargins(6, 0, 10, 0)
        row.addLayout(self._quick)
        self.tabs = QTabBar(objectName="ribbonTabs", drawBase=False)
        row.addWidget(self.tabs, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.title = QLabel()
        row.addWidget(self.title)
        lay.addWidget(top)

        self._pages = QStackedWidget()
        self._pages.setFixedHeight(self.PAGE_HEIGHT)
        lay.addWidget(self._pages)
        self.tabs.currentChanged.connect(self._pages.setCurrentIndex)

    def quick(self, *actions: QAction) -> None:
        """Aggiunge pulsanti alla barra di accesso rapido."""
        for a in actions:
            b = QToolButton(objectName="qat")
            b.setDefaultAction(a)
            b.setIconSize(QSize(18, 18))
            self._quick.addWidget(b)

    def page(self, title: str, *groups: RibbonGroup) -> None:
        """Aggiunge una scheda con i suoi gruppi.

        La pagina scorre in orizzontale se la finestra è troppo stretta,
        altrimenti il ribbon imporrebbe una larghezza minima alla finestra.
        """
        inner = QWidget()
        row = QHBoxLayout(inner)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(0)
        for g in groups:
            row.addWidget(g)
        row.addStretch(1)
        area = QScrollArea(widgetResizable=True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inner)
        # Le pagine vanno aggiunte prima della scheda: la prima addTab fa
        # partire currentChanged e la pagina deve già esistere.
        self._pages.addWidget(area)
        self.tabs.addTab(title)
