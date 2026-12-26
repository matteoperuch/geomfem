"""Rimozione delle feature e unione delle facce.

Usa due algoritmi OCCT:
    BRepAlgoAPI_Defeaturing       toglie un insieme di facce ed estende le
                                  facce vicine fino a richiudere il solido
    ShapeUpgrade_UnifySameDomain  fonde le facce e gli spigoli che stanno
                                  sulla stessa superficie o curva
"""
from __future__ import annotations

from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS_Shape

from .recognize import Feature
from .topo import Adjacency


def _remove(shape: TopoDS_Shape, faces) -> TopoDS_Shape | None:
    """Prova a togliere le facce indicate. Restituisce None se non riesce.

    Il risultato viene accettato solo se l'algoritmo termina e la shape
    ottenuta è topologicamente valida: meglio non rimuovere una feature che
    produrre un solido rotto.
    """
    lst = TopTools_ListOfShape()
    for f in faces:
        lst.Append(f)
    algo = BRepAlgoAPI_Defeaturing()
    algo.SetShape(shape)
    algo.AddFacesToRemove(lst)
    algo.SetRunParallel(True)      # usa più core quando ci sono molte facce
    algo.SetToFillHistory(False)   # la cronologia delle modifiche non ci serve
    algo.Build()
    if not algo.IsDone():
        return None
    out = algo.Shape()
    if out.IsNull() or not BRepCheck_Analyzer(out).IsValid():
        return None
    # Se non sa estendere le facce vicine OCCT può terminare "con successo"
    # restituendo il solido invariato: le facce vanno cercate nel risultato.
    adj = Adjacency(out)
    if any(adj.index(f) for f in faces):
        return None
    return out


def remove_features(shape: TopoDS_Shape, features: list[Feature]) -> TopoDS_Shape:
    """Rimuove le feature con status "found" e aggiorna lo status di ciascuna.

    Strategia:
    1. prova a togliere tutte le feature in una sola chiamata (più veloce);
    2. se OCCT fallisce, le toglie una alla volta, così una feature
       problematica non blocca le altre. Quelle che non riescono passano a
       "failed" con il motivo in info["reason"].

    Gli indici delle facce si riferiscono alla shape di partenza. Nella
    modalità una-alla-volta la shape cambia a ogni passo, quindi le facce
    vengono ritrovate per identità topologica (Adjacency.index): se una faccia
    è stata modificata da una rimozione precedente non è più ritrovabile e la
    feature viene marcata "failed".

    Restituisce la nuova shape (o quella di partenza se non c'è nulla da fare).
    """
    todo = [f for f in features if f.status == "found"]
    if not todo:
        return shape

    # Converte gli indici in oggetti faccia una volta sola, sulla shape originale.
    adj0 = Adjacency(shape)
    face_sets = {id(f): [adj0.face(i) for i in f.faces] for f in todo}

    # --- Tentativo 1: tutte insieme ------------------------------------
    all_faces = [fc for f in todo for fc in face_sets[id(f)]]
    out = _remove(shape, all_faces)
    if out is not None:
        for f in todo:
            f.status = "removed"
        return out

    # --- Tentativo 2: una alla volta -------------------------------------
    current = shape
    for f in todo:
        adj = Adjacency(current)
        faces_now = [fc for fc in face_sets[id(f)] if adj.index(fc)]
        if len(faces_now) != len(face_sets[id(f)]):
            f.status = "failed"
            f.info["reason"] = "facce modificate da una rimozione precedente"
            continue
        res = _remove(current, faces_now)
        if res is None:
            f.status = "failed"
            f.info["reason"] = "BRepAlgoAPI_Defeaturing non riuscito"
        else:
            f.status = "removed"
            current = res
    return current


def unify(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Unisce facce e spigoli che giacciono sulla stessa superficie o curva.

    Dopo la rimozione dei raccordi, ad esempio, una faccia laterale resta
    spezzata in più pezzi complanari: qui tornano un'unica faccia, e la mesh
    non è costretta a seguire spigoli che non servono più.
    Argomenti di ShapeUpgrade_UnifySameDomain: unisci facce (True), unisci
    spigoli (True), concatena B-spline (False, per non alterare la geometria).
    """
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    u.Build()
    return u.Shape()
