"""Riparazione della geometria importata.

I file che arrivano da altri CAD hanno spesso piccoli difetti: wire non chiusi,
facce orientate male, tolleranze incoerenti, modelli fatti solo di superfici.
Gli algoritmi successivi (riconoscimento, defeaturing, mesh) lavorano bene solo
su solidi validi, quindi la riparazione è il primo passo della pipeline.
"""
from __future__ import annotations

from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
from OCP.ShapeFix import ShapeFix_Shape, ShapeFix_Solid
from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Compound
from OCP.BRep import BRep_Builder

from .topo import count


def heal(shape: TopoDS_Shape, tolerance: float = 1e-3) -> TopoDS_Shape:
    """Ripara la shape e, se serve, ricostruisce i solidi.

    Passi:
    1. ShapeFix_Shape corregge wire aperti, orientamenti, tolleranze e facce
       piccole. `tolerance` è la precisione di lavoro; la tolleranza massima
       ammessa sugli elementi riparati è 10 volte quel valore.
    2. Se dopo la correzione non c'è nessun solido ma solo shell (tipico di
       IGES o STEP esportati come superfici), cuce le facce con
       BRepBuilderAPI_Sewing e trasforma ogni shell chiuso in un solido.

    Restituisce la shape riparata; se la ricostruzione dei solidi non riesce,
    restituisce il risultato del solo passo 1.
    """
    # --- Passo 1: correzioni generali -------------------------------------
    fixer = ShapeFix_Shape(shape)
    fixer.SetPrecision(tolerance)
    fixer.SetMaxTolerance(tolerance * 10)
    fixer.Perform()
    fixed = fixer.Shape()

    # --- Passo 2: da superfici a solidi -----------------------------------
    if count(fixed, TopAbs_SOLID) == 0:
        # Il sewing unisce gli spigoli liberi che distano meno di `tolerance`.
        sew = BRepBuilderAPI_Sewing(tolerance)
        sew.Add(fixed)
        sew.Perform()
        sewn = sew.SewedShape()

        # Raccoglie i solidi ricostruiti in un compound.
        builder, comp = BRep_Builder(), TopoDS_Compound()
        builder.MakeCompound(comp)
        exp = TopExp_Explorer(sewn, TopAbs_SHELL)
        n = 0
        while exp.More():
            mk = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(exp.Current()))
            if mk.IsDone():
                # ShapeFix_Solid sistema l'orientamento dello shell, così il
                # volume risulta positivo e il materiale sta "dentro".
                sf = ShapeFix_Solid(mk.Solid())
                sf.Perform()
                builder.Add(comp, sf.Solid())
                n += 1
            exp.Next()
        # Sostituisce il risultato solo se almeno un solido è stato creato.
        if n:
            fixed = comp
    return fixed
