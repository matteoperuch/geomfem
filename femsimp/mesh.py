"""Mesh di prova con Gmsh (che usa lo stesso kernel OCCT)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import gmsh

from .cadio import save


def tet_mesh(shape, size: float, out: str | Path | None = None,
             order: int = 1) -> dict:
    """Genera una mesh tetraedrica e restituisce conteggi nodi/elementi.

    `out` può finire in .msh, .inp (Abaqus), .bdf (Nastran), .unv, .vtk.
    """
    with tempfile.TemporaryDirectory() as tmp:
        brep = save(shape, Path(tmp) / "part.brep")
        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", size / 20)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
            gmsh.option.setNumber("Mesh.ElementOrder", order)
            gmsh.model.add("part")
            gmsh.model.occ.importShapes(str(brep))
            gmsh.model.occ.synchronize()
            n_vol = len(gmsh.model.getEntities(3))
            n_shared = sum(1 for _, t in gmsh.model.getEntities(2)
                           if len(gmsh.model.getAdjacencies(2, t)[0]) >= 2)
            gmsh.model.mesh.generate(3)
            node_tags, _, _ = gmsh.model.mesh.getNodes()
            types, tags, _ = gmsh.model.mesh.getElements(dim=3)
            n_el = sum(len(t) for t in tags)
            q = []
            if n_el:
                all_tags = [int(t) for ts in tags for t in ts]
                q = gmsh.model.mesh.getElementQualities(all_tags, "minSICN")
            if out:
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                gmsh.write(str(out))
        finally:
            gmsh.finalize()
    return {
        "volumes": n_vol,
        "shared_surfaces": n_shared,
        "nodes": len(node_tags),
        "elements": n_el,
        "min_quality": round(float(min(q)), 4) if len(q) else None,
        "bad_elements": int(sum(1 for x in q if x < 0.1)),
    }
