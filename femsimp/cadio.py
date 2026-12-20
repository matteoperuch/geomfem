"""Lettura e scrittura di geometrie (STEP, BREP)."""
from __future__ import annotations

from pathlib import Path

from OCP.BRepTools import BRepTools
from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader, STEPControl_Writer, STEPControl_AsIs
from OCP.TopoDS import TopoDS_Shape
from OCP.Message import Message

# silenzia i messaggi di traduzione STEP stampati da OCCT su stdout
Message.DefaultMessenger_s().ChangePrinters().Clear()


class CadIOError(RuntimeError):
    pass


def load(path: str | Path) -> TopoDS_Shape:
    """Carica uno STEP (.step/.stp) o un BREP (.brep) e restituisce un'unica shape."""
    path = Path(path)
    if not path.exists():
        raise CadIOError(f"File non trovato: {path}")
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise CadIOError(f"Lettura STEP fallita: {path}")
        reader.TransferRoots()
        shape = reader.OneShape()
    elif ext == ".brep":
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
            raise CadIOError(f"Lettura BREP fallita: {path}")
    else:
        raise CadIOError(f"Formato non supportato: {ext} (usa .step, .stp o .brep)")
    if shape.IsNull():
        raise CadIOError(f"Il file non contiene geometria: {path}")
    return shape


def save(shape: TopoDS_Shape, path: str | Path) -> Path:
    """Salva in STEP o BREP in base all'estensione."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        writer = STEPControl_Writer()
        writer.Transfer(shape, STEPControl_AsIs)
        if writer.Write(str(path)) != IFSelect_RetDone:
            raise CadIOError(f"Scrittura STEP fallita: {path}")
    elif ext == ".brep":
        if not BRepTools.Write_s(shape, str(path)):
            raise CadIOError(f"Scrittura BREP fallita: {path}")
    else:
        raise CadIOError(f"Formato non supportato: {ext}")
    return path
