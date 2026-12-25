"""Selezione corrente, condivisa da vista, albero, pannelli e strumenti."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .document import BODY, Ref


class Selection(QObject):
    """Elenco ordinato di riferimenti, senza ripetizioni.

    L'ordine conta: il primo elemento è il riferimento della Power Selection e
    il corpo di destinazione dello strumento Combina. Ogni modifica emette
    `changed` una sola volta.
    """
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.refs: list[Ref] = []

    def __len__(self):
        return len(self.refs)

    def set(self, refs) -> None:
        """Sostituisce la selezione."""
        refs = list(dict.fromkeys(refs))
        if refs != self.refs:
            self.refs = refs
            self.changed.emit()

    def add(self, refs) -> None:
        """Aggiunge elementi alla selezione."""
        self.set([*self.refs, *refs])

    def toggle(self, ref: Ref) -> None:
        """Aggiunge l'elemento, o lo toglie se c'è già (Ctrl + clic)."""
        self.set([r for r in self.refs if r != ref] if ref in self.refs else [*self.refs, ref])

    def clear(self) -> None:
        """Svuota la selezione."""
        self.set([])

    def of(self, *kinds) -> list[Ref]:
        """Elementi selezionati dei tipi indicati."""
        return [r for r in self.refs if r.kind in kinds]

    def bodies(self) -> list[int]:
        """Id dei corpi coinvolti: selezionati per intero o tramite un loro elemento."""
        return list(dict.fromkeys(r.body for r in self.refs))

    def body_refs(self) -> list[Ref]:
        """Come `bodies`, ma sotto forma di riferimenti a corpi interi."""
        return [Ref(b, BODY) for b in self.bodies()]
