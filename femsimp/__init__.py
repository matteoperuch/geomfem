"""FEM Simplifier: semplificazione di geometrie CAD per l'analisi FEM, basata su OCCT.

Il pacchetto è organizzato come una pipeline di moduli indipendenti:

    cadio      lettura e scrittura dei file (STEP, BREP)
    topo       adiacenza tra facce e statistiche geometriche
    heal       riparazione della geometria importata
    recognize  riconoscimento automatico delle feature (fori, raccordi)
    defeature  rimozione delle feature e unione delle facce
    assembly   contatti tra corpi e imprint per gli assiemi
    midsurface superfici medie delle parti sottili, per elementi shell
    beams      estrazione di travi: asse, profilo, nodi
    profiles   nome e costante di torsione delle sezioni
    thinwalls  scomposizione di profili e travi saldate in elementi sottili
    mesh       mesh tetraedrica di confronto con Gmsh (facoltativo)
    pipeline   orchestrazione dei passi e costruzione del report
    cli        interfaccia a riga di comando (comando `femsimp`)
    gui        interfaccia grafica CAD (comando `femsimp-gui`), senza mesh

Uso tipico da Python:

    from femsimp.pipeline import Config, run
    report = run(Config(input="pezzo.step", output="pezzo_s.step", max_hole_diameter=8))
"""

# Versione del pacchetto: tenerla allineata a `pyproject.toml` e ai documenti.
__version__ = "0.3.1"
