"""Lettura e scrittura di geometrie CAD.

Formati supportati:
    .step / .stp  scambio con i CAD commerciali (AP214, scritto "as is")
    .brep         formato nativo di OCCT: conserva esattamente la topologia,
                  comprese le facce condivise tra solidi create da `--imprint`
                  (lo STEP invece le perde, vedi assembly.py)

Il nome del modulo è `cadio` e non `io` per non confondersi con il modulo
standard `io` di Python.
"""
from __future__ import annotations

from pathlib import Path

from OCP.BRepTools import BRepTools
from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader, STEPControl_Writer, STEPControl_AsIs
from OCP.TopoDS import TopoDS_Shape
from OCP.Message import Message

# OCCT stampa su stdout un riepilogo di ogni traduzione STEP ("Statistics on
# Transfer..."). Togliendo le stampanti dal messenger globale il terminale
# resta pulito; gli errori veri arrivano comunque come codici di ritorno.
Message.DefaultMessenger_s().ChangePrinters().Clear()


class CadIOError(RuntimeError):
    """Errore di lettura o scrittura, con un messaggio leggibile per l'utente.

    La CLI intercetta questa eccezione e la mostra come "Errore: ..." con
    codice di uscita 2.
    """


def load(path: str | Path) -> TopoDS_Shape:
    """Carica uno STEP (.step/.stp) o un BREP (.brep) e restituisce un'unica shape.

    Un assieme STEP con più corpi diventa un TopoDS_Compound che contiene un
    solido per corpo. I nomi dei componenti non vengono letti (servirebbe
    XCAF): è un limite noto della versione attuale.

    Solleva CadIOError se il file manca, il formato non è supportato o la
    lettura fallisce.
    """
    path = Path(path)
    if not path.exists():
        raise CadIOError(f"File non trovato: {path}")
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise CadIOError(f"Lettura STEP fallita: {path}")
        # Trasferisce tutte le radici del file nel modello OCCT e le unisce
        # in una sola shape (un compound se le radici sono più di una).
        reader.TransferRoots()
        shape = reader.OneShape()
    elif ext == ".brep":
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
            raise CadIOError(f"Lettura BREP fallita: {path}")
    else:
        raise CadIOError(f"Formato non supportato: {ext} (usa .step, .stp o .brep)")
    # Un file sintatticamente corretto ma senza entità geometriche dà una
    # shape nulla: meglio fermarsi subito con un messaggio chiaro.
    if shape.IsNull():
        raise CadIOError(f"Il file non contiene geometria: {path}")
    return shape


def save(shape: TopoDS_Shape, path: str | Path) -> Path:
    """Salva la shape in STEP o BREP, scegliendo il formato dall'estensione.

    Crea le cartelle mancanti del percorso. Restituisce il percorso scritto,
    comodo per concatenare le chiamate (vedi mesh.py).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        writer = STEPControl_Writer()
        # STEPControl_AsIs: scrive la shape così com'è (solidi come solidi,
        # superfici come superfici), senza conversioni.
        writer.Transfer(shape, STEPControl_AsIs)
        if writer.Write(str(path)) != IFSelect_RetDone:
            raise CadIOError(f"Scrittura STEP fallita: {path}")
    elif ext == ".brep":
        if not BRepTools.Write_s(shape, str(path)):
            raise CadIOError(f"Scrittura BREP fallita: {path}")
    else:
        raise CadIOError(f"Formato non supportato: {ext}")
    return path
