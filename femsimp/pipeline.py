"""Pipeline completa e report.

Ordine dei passi in `run`:

    1. carica          cadio.load
    2. ripara          heal.heal                      (se Config.heal)
    3. riconosci       recognize.find_holes / find_fillets
    4. rimuovi         defeature.remove_features      (saltato con dry_run)
    5. unisci facce    defeature.unify                (se Config.unify)
       imprint         assembly.imprint               (se Config.imprint)
    6. salva           cadio.save
    7. mesh            mesh.tet_mesh, prima e dopo    (se Config.mesh_size > 0; richiede Gmsh)

Ogni passo aggiunge i suoi dati al dizionario `report`, che alla fine viene
restituito e, se richiesto, salvato in JSON.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from . import cadio, heal as _heal, recognize, defeature, mesh as _mesh, assembly
from .topo import Adjacency, stats


@dataclass
class Config:
    """Parametri di una esecuzione. Le misure sono in unità del modello."""
    input: str                           # file di ingresso (.step, .stp, .brep)
    output: str                          # file di uscita (.step o .brep)
    max_hole_diameter: float = 0.0       # fori con diametro <= valore vengono rimossi; 0 = spento
    max_fillet_radius: float = 0.0       # raccordi con raggio <= valore vengono rimossi; 0 = spento
    tolerance: float = 1e-3              # tolleranza per riparazione, raggruppamenti e contatti
    tangency_deg: float = 3.0            # angolo massimo tra normali per considerare tangenti due facce
    heal: bool = True                    # esegue la riparazione iniziale
    unify: bool = True                   # unisce le facce complanari alla fine
    imprint: bool = False                # rende condivise le facce a contatto tra corpi
    max_volume_change: float = 2.0       # % di variazione del volume oltre cui il report avvisa
    mesh_size: float = 0.0               # lato massimo della mesh di confronto; 0 = nessuna mesh
    mesh_output: str | None = None       # file in cui salvare la mesh finale
    report: str | None = None            # file JSON in cui salvare il report
    dry_run: bool = False                # solo riconoscimento: nessuna modifica, nessun file scritto


def run(cfg: Config, log=print) -> dict:
    """Esegue la pipeline e restituisce il report come dizionario.

    `log` riceve i messaggi di avanzamento (print per la CLI, una funzione
    vuota per i test o per l'uso silenzioso). Le eccezioni di lettura
    (cadio.CadIOError) non vengono intercettate qui: le gestisce il chiamante.
    Lo stesso vale per mesh.MeshError, sollevata prima di iniziare se la mesh è
    richiesta e Gmsh non è installato.
    """
    t0 = time.perf_counter()
    # Controllo anticipato: la mesh è l'ultimo passo, e scoprire solo alla fine
    # che Gmsh manca farebbe perdere il tempo della semplificazione e il report.
    if cfg.mesh_size > 0 and not cfg.dry_run:
        _mesh.load_gmsh()
    report: dict = {"config": asdict(cfg), "warnings": []}

    # --- 1. Caricamento -------------------------------------------------
    shape = cadio.load(cfg.input)
    report["before"] = stats(shape).as_dict()
    log(f"Caricato {cfg.input}: {report['before']['faces']} facce, "
        f"volume {report['before']['volume']:.3f}")

    # --- 2. Riparazione -------------------------------------------------
    if cfg.heal:
        shape = _heal.heal(shape, cfg.tolerance)
        report["after_heal"] = stats(shape).as_dict()
        if not report["after_heal"]["valid"]:
            report["warnings"].append("La geometria non è valida anche dopo la riparazione.")

    # --- 3. Riconoscimento ----------------------------------------------
    # L'adiacenza si calcola una volta e serve a tutti i riconoscitori.
    adj = Adjacency(shape)
    features: list[recognize.Feature] = []
    if cfg.max_hole_diameter > 0:
        features += recognize.find_holes(shape, adj, cfg.max_hole_diameter, tol=cfg.tolerance)
    # Le facce già assegnate ai fori non devono essere prese anche come raccordi
    # (ad esempio la metà di un foro diviso in due semicilindri).
    hole_faces = {i for f in features for i in f.faces}
    if cfg.max_fillet_radius > 0:
        features += recognize.find_fillets(shape, adj, cfg.max_fillet_radius,
                                           exclude=hole_faces, tangency_deg=cfg.tangency_deg)
    n_found = sum(f.status == "found" for f in features)
    log(f"Feature riconosciute: {len(features)} (da rimuovere: {n_found})")

    # --- 4-6. Rimozione, unione, imprint, salvataggio --------------------
    if not cfg.dry_run:
        shape = defeature.remove_features(shape, features)
        if cfg.unify:
            shape = defeature.unify(shape)
        if cfg.imprint:
            # L'imprint va dopo l'unione: unify potrebbe altrimenti fondere
            # di nuovo le facce che l'imprint ha diviso.
            shape = assembly.imprint(shape, fuzzy=cfg.tolerance)
        cadio.save(shape, cfg.output)
        log(f"Salvato {cfg.output}")

    # --- Report: feature e statistiche finali ----------------------------
    report["features"] = [f.as_dict() for f in features]
    report["summary"] = {k: sum(f.status == k for f in features)
                         for k in ("removed", "failed", "kept", "found")}
    report["after"] = stats(shape).as_dict()

    # Variazione di volume: un controllo semplice ma efficace per accorgersi
    # che il defeaturing ha esteso le facce in modo inatteso.
    v0, v1 = report["before"]["volume"], report["after"]["volume"]
    dv = 100 * (v1 - v0) / v0 if v0 else 0.0
    report["volume_change_pct"] = round(dv, 3)
    if abs(dv) > cfg.max_volume_change:
        report["warnings"].append(
            f"Il volume è cambiato del {dv:.2f}% (soglia {cfg.max_volume_change}%).")
    if report["summary"]["failed"]:
        report["warnings"].append(
            f"{report['summary']['failed']} feature non rimosse: vedi 'features'.")

    # Controlli specifici per gli assiemi (più di un solido).
    n_sol = report["after"]["solids"]
    if n_sol > 1:
        pairs = assembly.touching_pairs(shape, cfg.tolerance)
        report["assembly"] = {"solids": n_sol, "touching_pairs": [list(p) for p in pairs],
                              "shared_faces": assembly.shared_faces(shape)}
        # Corpi che si toccano senza facce condivise: la mesh sarà scollegata.
        if pairs and not report["assembly"]["shared_faces"]:
            report["warnings"].append(
                f"{len(pairs)} coppie di corpi a contatto senza facce condivise: la mesh non "
                "sarà collegata. Usa --imprint oppure vincoli tie/bonded nel solutore.")
        # L'imprint è stato fatto, ma lo STEP salvato lo perderà alla rilettura.
        if cfg.imprint and Path(cfg.output).suffix.lower() in (".step", ".stp") and not cfg.dry_run:
            report["warnings"].append(
                "Lo STEP non conserva le facce condivise dell'imprint: per una mesh conforme "
                "usa l'uscita .brep oppure --mesh-out.")
    if not report["after"]["valid"]:
        report["warnings"].append("La geometria di uscita non è valida.")

    # --- 7. Mesh di confronto --------------------------------------------
    # La mesh "prima" usa il file originale ricaricato, senza riparazione,
    # così il confronto riflette il modello come arriva dal CAD.
    if cfg.mesh_size > 0 and not cfg.dry_run:
        log("Mesh di confronto in corso...")
        report["mesh_before"] = _mesh.tet_mesh(cadio.load(cfg.input), cfg.mesh_size)
        report["mesh_after"] = _mesh.tet_mesh(shape, cfg.mesh_size, cfg.mesh_output)

    report["seconds"] = round(time.perf_counter() - t0, 2)
    if cfg.report:
        Path(cfg.report).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def summary_text(r: dict) -> str:
    """Testo di riepilogo per il terminale, costruito dal report di `run`.

    Mostra una tabella prima/dopo, i dati dell'assieme se presenti, la
    variazione di volume, i conteggi delle feature e tutti gli avvisi.
    """
    b, a = r["before"], r["after"]
    lines = [
        "",
        f"{'':18}{'prima':>12}{'dopo':>12}",
        f"{'Facce':18}{b['faces']:>12}{a['faces']:>12}",
        f"{'Spigoli':18}{b['edges']:>12}{a['edges']:>12}",
        f"{'Volume':18}{b['volume']:>12.2f}{a['volume']:>12.2f}",
    ]
    if "mesh_after" in r:
        mb, ma = r["mesh_before"], r["mesh_after"]
        lines += [f"{'Elementi tet':18}{mb['elements']:>12}{ma['elements']:>12}",
                  f"{'Superfici cond.':18}{mb['shared_surfaces']:>12}{ma['shared_surfaces']:>12}",
                  f"{'Nodi':18}{mb['nodes']:>12}{ma['nodes']:>12}"]
    s = r["summary"]
    if "assembly" in r:
        a_ = r["assembly"]
        lines += ["", f"Assieme: {a_['solids']} corpi, {len(a_['touching_pairs'])} coppie a contatto, "
                      f"{a_['shared_faces']} facce condivise"]
    lines += ["",
              f"Variazione volume: {r['volume_change_pct']:+.3f}%",
              f"Feature rimosse: {s['removed']}  fallite: {s['failed']}  "
              f"mantenute (sopra soglia): {s['kept']}",
              f"Tempo: {r['seconds']} s"]
    # In dry-run le feature restano "found": lo diciamo esplicitamente,
    # inserendo la riga prima di quella del tempo.
    if s["found"]:
        lines.insert(-1, f"Da rimuovere (dry-run, nessuna modifica): {s['found']}")
    for w in r["warnings"]:
        lines.append(f"ATTENZIONE: {w}")
    return "\n".join(lines)
