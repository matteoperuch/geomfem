"""Interfaccia a riga di comando.

Esempio:
    femsimp input.step -o output.step --hole 8 --fillet 3 --mesh 5

Il comando `femsimp` è registrato in pyproject.toml ([project.scripts]) e
chiama `main`. Si può anche lanciare con `python -m femsimp.cli`.

Codici di uscita:
    0  tutte le feature sotto soglia sono state rimosse
    1  almeno una feature non è stata rimossa (status "failed")
    2  errore: file mancante, formato non supportato, lettura fallita, ...
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .pipeline import Config, run, summary_text
from . import __version__


def build_parser() -> argparse.ArgumentParser:
    """Definisce le opzioni. Ogni nuova opzione va riportata anche nel manuale utente."""
    p = argparse.ArgumentParser(
        prog="femsimp",
        description="Semplifica una geometria CAD per l'analisi FEM (fori, raccordi, facce).")
    p.add_argument("input", help="file di ingresso .step/.stp/.brep")
    p.add_argument("-o", "--output", help="file di uscita (default: <input>_simplified.step)")
    # Soglie di semplificazione
    p.add_argument("--hole", type=float, default=0.0, metavar="D",
                   help="rimuove i fori con diametro <= D (unità del modello)")
    p.add_argument("--fillet", type=float, default=0.0, metavar="R",
                   help="rimuove i raccordi con raggio <= R")
    # Parametri geometrici
    p.add_argument("--tol", type=float, default=1e-3, help="tolleranza geometrica (default 1e-3)")
    p.add_argument("--tangency", type=float, default=3.0, metavar="DEG",
                   help="angolo massimo per considerare tangenti due facce (default 3°)")
    # Passi opzionali della pipeline
    p.add_argument("--no-heal", action="store_true", help="salta la riparazione")
    p.add_argument("--no-unify", action="store_true", help="non unire le facce complanari")
    p.add_argument("--imprint", action="store_true",
                   help="assiemi: condivide le facce a contatto tra i corpi (mesh conforme)")
    # Controlli e uscite
    p.add_argument("--max-dv", type=float, default=2.0, metavar="PCT",
                   help="avvisa se il volume cambia più di PCT%% (default 2)")
    p.add_argument("--mesh", type=float, default=0.0, metavar="H",
                   help="genera una mesh di confronto con dimensione massima H (richiede Gmsh)")
    p.add_argument("--mesh-out", help="salva la mesh (.msh, .inp, .bdf, .unv, .vtk)")
    p.add_argument("--report", help="salva il report completo in JSON")
    p.add_argument("--dry-run", action="store_true",
                   help="riconosce le feature senza modificare nulla")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="stampa solo il riepilogo finale")
    p.add_argument("--version", action="version", version=f"femsimp {__version__}")
    return p


def main(argv=None) -> int:
    """Punto di ingresso: legge gli argomenti, esegue la pipeline, stampa il riepilogo.

    `argv` permette di chiamare la CLI dai test senza toccare sys.argv.
    Restituisce il codice di uscita (vedi la docstring del modulo).
    """
    a = build_parser().parse_args(argv)
    if a.hole <= 0 and a.fillet <= 0 and not a.no_unify:
        print("Nota: nessuna soglia indicata, eseguo solo riparazione e unione facce.",
              file=sys.stderr)
    # Uscita di default accanto al file di ingresso.
    out = a.output or str(Path(a.input).with_name(Path(a.input).stem + "_simplified.step"))
    cfg = Config(input=a.input, output=out, max_hole_diameter=a.hole,
                 max_fillet_radius=a.fillet, tolerance=a.tol, tangency_deg=a.tangency,
                 heal=not a.no_heal, unify=not a.no_unify, imprint=a.imprint,
                 max_volume_change=a.max_dv, mesh_size=a.mesh, mesh_output=a.mesh_out,
                 report=a.report, dry_run=a.dry_run)
    log = (lambda *_: None) if a.quiet else print
    try:
        r = run(cfg, log=log)
    except Exception as e:
        # Qualunque errore diventa un messaggio leggibile, senza traceback.
        print(f"Errore: {e}", file=sys.stderr)
        return 2
    print(summary_text(r))
    return 1 if r["summary"]["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
