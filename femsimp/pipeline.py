"""Pipeline completa: carica -> ripara -> riconosci -> rimuovi -> unisci -> salva -> mesh."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from . import cadio, heal as _heal, recognize, defeature, mesh as _mesh, assembly
from .topo import Adjacency, stats


@dataclass
class Config:
    input: str
    output: str
    max_hole_diameter: float = 0.0     # 0 = non rimuovere fori
    max_fillet_radius: float = 0.0     # 0 = non rimuovere raccordi
    tolerance: float = 1e-3
    tangency_deg: float = 3.0
    heal: bool = True
    unify: bool = True
    imprint: bool = False             # facce condivise tra corpi a contatto
    max_volume_change: float = 2.0     # % oltre cui il report segnala un avviso
    mesh_size: float = 0.0             # 0 = nessuna mesh
    mesh_output: str | None = None
    report: str | None = None
    dry_run: bool = False


def run(cfg: Config, log=print) -> dict:
    t0 = time.perf_counter()
    report: dict = {"config": asdict(cfg), "warnings": []}

    shape = cadio.load(cfg.input)
    report["before"] = stats(shape).as_dict()
    log(f"Caricato {cfg.input}: {report['before']['faces']} facce, "
        f"volume {report['before']['volume']:.3f}")

    if cfg.heal:
        shape = _heal.heal(shape, cfg.tolerance)
        report["after_heal"] = stats(shape).as_dict()
        if not report["after_heal"]["valid"]:
            report["warnings"].append("La geometria non è valida anche dopo la riparazione.")

    adj = Adjacency(shape)
    features: list[recognize.Feature] = []
    if cfg.max_hole_diameter > 0:
        features += recognize.find_holes(shape, adj, cfg.max_hole_diameter, tol=cfg.tolerance)
    hole_faces = {i for f in features for i in f.faces}
    if cfg.max_fillet_radius > 0:
        features += recognize.find_fillets(shape, adj, cfg.max_fillet_radius,
                                           exclude=hole_faces, tangency_deg=cfg.tangency_deg)
    n_found = sum(f.status == "found" for f in features)
    log(f"Feature riconosciute: {len(features)} (da rimuovere: {n_found})")

    if not cfg.dry_run:
        shape = defeature.remove_features(shape, features)
        if cfg.unify:
            shape = defeature.unify(shape)
        if cfg.imprint:
            shape = assembly.imprint(shape, fuzzy=cfg.tolerance)
        cadio.save(shape, cfg.output)
        log(f"Salvato {cfg.output}")

    report["features"] = [f.as_dict() for f in features]
    report["summary"] = {k: sum(f.status == k for f in features)
                         for k in ("removed", "failed", "kept", "found")}
    report["after"] = stats(shape).as_dict()

    v0, v1 = report["before"]["volume"], report["after"]["volume"]
    dv = 100 * (v1 - v0) / v0 if v0 else 0.0
    report["volume_change_pct"] = round(dv, 3)
    if abs(dv) > cfg.max_volume_change:
        report["warnings"].append(
            f"Il volume è cambiato del {dv:.2f}% (soglia {cfg.max_volume_change}%).")
    if report["summary"]["failed"]:
        report["warnings"].append(
            f"{report['summary']['failed']} feature non rimosse: vedi 'features'.")
    n_sol = report["after"]["solids"]
    if n_sol > 1:
        pairs = assembly.touching_pairs(shape, cfg.tolerance)
        report["assembly"] = {"solids": n_sol, "touching_pairs": [list(p) for p in pairs],
                              "shared_faces": assembly.shared_faces(shape)}
        if pairs and not report["assembly"]["shared_faces"]:
            report["warnings"].append(
                f"{len(pairs)} coppie di corpi a contatto senza facce condivise: la mesh non "
                "sarà collegata. Usa --imprint oppure vincoli tie/bonded nel solutore.")
        if cfg.imprint and Path(cfg.output).suffix.lower() in (".step", ".stp") and not cfg.dry_run:
            report["warnings"].append(
                "Lo STEP non conserva le facce condivise dell'imprint: per una mesh conforme "
                "usa l'uscita .brep oppure --mesh-out.")
    if not report["after"]["valid"]:
        report["warnings"].append("La geometria di uscita non è valida.")

    if cfg.mesh_size > 0 and not cfg.dry_run:
        log("Mesh di confronto in corso...")
        report["mesh_before"] = _mesh.tet_mesh(cadio.load(cfg.input), cfg.mesh_size)
        report["mesh_after"] = _mesh.tet_mesh(shape, cfg.mesh_size, cfg.mesh_output)

    report["seconds"] = round(time.perf_counter() - t0, 2)
    if cfg.report:
        Path(cfg.report).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def summary_text(r: dict) -> str:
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
    if s["found"]:
        lines.insert(-1, f"Da rimuovere (dry-run, nessuna modifica): {s['found']}")
    for w in r["warnings"]:
        lines.append(f"ATTENZIONE: {w}")
    return "\n".join(lines)
