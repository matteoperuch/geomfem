"""Mesh tetraedrica di confronto con Gmsh.

Serve a misurare l'effetto della semplificazione (numero di elementi, qualità)
e, con `out`, a esportare la mesh per il solutore. Gmsh usa lo stesso kernel
OCCT, quindi la geometria viene passata tramite un file BREP temporaneo, che
conserva anche le facce condivise create dall'imprint.

Gmsh è facoltativo (`pip install -e ".[mesh]"`): si importa solo quando serve
una mesh, così il resto del programma funziona anche senza.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from .cadio import save

# Soglia di qualità sotto cui un elemento è considerato scadente.
# minSICN vale 1 per un tetraedro regolare e tende a 0 per uno schiacciato.
BAD_QUALITY = 0.1


class MeshError(Exception):
    """La mesh non si può creare; il messaggio è pensato per l'utente."""


def load_gmsh():
    """Importa Gmsh e restituisce il modulo.

    Solleva MeshError, con il comando per installarlo, se Gmsh non c'è. Gli
    altri errori di importazione (ad esempio una libreria di sistema mancante
    su Linux) passano invariati: installare di nuovo Gmsh non li risolverebbe.
    """
    try:
        import gmsh
    except ModuleNotFoundError as e:
        if e.name != "gmsh":
            raise
        raise MeshError(
            "per creare la mesh serve Gmsh, che non è installato. Per aggiungerlo, dalla "
            'cartella del progetto: python -m pip install -e ".[mesh]". '
            "Senza --mesh la semplificazione funziona anche senza Gmsh.") from e
    return gmsh


def tet_mesh(shape, size: float, out: str | Path | None = None,
             order: int = 1) -> dict:
    """Genera una mesh tetraedrica della shape e restituisce i suoi numeri.

    Parametri:
        size   lato massimo degli elementi (unità del modello); il minimo è
               size / 20, per permettere l'affinamento sulle curvature
        out    se indicato, salva la mesh; il formato dipende dall'estensione:
               .msh (Gmsh), .inp (Abaqus), .bdf (Nastran), .unv, .vtk
        order  ordine degli elementi: 1 lineari, 2 quadratici

    Restituisce un dizionario con:
        volumes          volumi (corpi) visti da Gmsh
        shared_surfaces  superfici condivise da due volumi (interfacce collegate)
        nodes, elements  numero di nodi e di elementi 3D
        min_quality      qualità minima (minSICN) tra gli elementi
        bad_elements     elementi con qualità sotto BAD_QUALITY

    Solleva MeshError se Gmsh non è installato.
    """
    gmsh = load_gmsh()
    with tempfile.TemporaryDirectory() as tmp:
        brep = save(shape, Path(tmp) / "part.brep")
        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)            # niente log a schermo
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", size / 20)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)  # 12 elementi per giro
            gmsh.option.setNumber("Mesh.ElementOrder", order)
            gmsh.model.add("part")
            gmsh.model.occ.importShapes(str(brep))
            gmsh.model.occ.synchronize()

            # Topologia vista da Gmsh: una superficie con due volumi "sopra"
            # è un'interfaccia condivisa, quindi la mesh sarà collegata lì.
            n_vol = len(gmsh.model.getEntities(3))
            n_shared = sum(1 for _, t in gmsh.model.getEntities(2)
                           if len(gmsh.model.getAdjacencies(2, t)[0]) >= 2)

            gmsh.model.mesh.generate(3)
            node_tags, _, _ = gmsh.model.mesh.getNodes()
            types, tags, _ = gmsh.model.mesh.getElements(dim=3)
            n_el = sum(len(t) for t in tags)

            # Qualità degli elementi 3D (solo se la mesh non è vuota).
            q = []
            if n_el:
                all_tags = [int(t) for ts in tags for t in ts]
                q = gmsh.model.mesh.getElementQualities(all_tags, "minSICN")

            if out:
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                gmsh.write(str(out))
        finally:
            # Gmsh ha uno stato globale: va sempre chiuso, anche in caso di errore,
            # altrimenti la chiamata successiva troverebbe il modello precedente.
            gmsh.finalize()
    return {
        "volumes": n_vol,
        "shared_surfaces": n_shared,
        "nodes": len(node_tags),
        "elements": n_el,
        "min_quality": round(float(min(q)), 4) if len(q) else None,
        "bad_elements": int(sum(1 for x in q if x < BAD_QUALITY)),
    }
