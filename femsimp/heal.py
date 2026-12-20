"""Riparazione della geometria importata."""
from __future__ import annotations

from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
from OCP.ShapeFix import ShapeFix_Shape, ShapeFix_Solid
from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Compound
from OCP.BRep import BRep_Builder

from .topo import count


def heal(shape: TopoDS_Shape, tolerance: float = 1e-3) -> TopoDS_Shape:
    """Ripara la shape.

    1. ShapeFix_Shape: wire aperti, orientamenti, tolleranze, facce piccole.
    2. Se non ci sono solidi ma solo shell (tipico di IGES/STEP di superfici),
       cuce le facce (sewing) e costruisce i solidi.
    """
    fixer = ShapeFix_Shape(shape)
    fixer.SetPrecision(tolerance)
    fixer.SetMaxTolerance(tolerance * 10)
    fixer.Perform()
    fixed = fixer.Shape()

    if count(fixed, TopAbs_SOLID) == 0:
        sew = BRepBuilderAPI_Sewing(tolerance)
        sew.Add(fixed)
        sew.Perform()
        sewn = sew.SewedShape()
        builder, comp = BRep_Builder(), TopoDS_Compound()
        builder.MakeCompound(comp)
        exp = TopExp_Explorer(sewn, TopAbs_SHELL)
        n = 0
        while exp.More():
            mk = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(exp.Current()))
            if mk.IsDone():
                sf = ShapeFix_Solid(mk.Solid())
                sf.Perform()
                builder.Add(comp, sf.Solid())
                n += 1
            exp.Next()
        if n:
            fixed = comp
    return fixed
