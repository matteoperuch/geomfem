"""Test automatici della pipeline.

Tutte le geometrie sono generate dal codice (nessun file esterno), e ogni test
controlla, oltre ai conteggi, un valore esatto di volume: è il modo più
semplice per accorgersi che il defeaturing ha esteso le facce in modo sbagliato.

Esecuzione:
    pytest            (dalla radice del progetto)
"""
import math
import subprocess
import sys
from pathlib import Path

import pytest

# Rende importabili il pacchetto e lo script di esempio senza installarli.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt

from femsimp import cadio, cli
from femsimp.pipeline import Config, run
from femsimp.topo import stats
from make_sample import make_bracket

# Volumi di riferimento della piastra di esempio.
PLATE = 100 * 60 * 20                 # box pieno, senza raccordi né fori
BIG_HOLE = math.pi * 10 ** 2 * 20     # foro Ø20 passante, alto 20


# ----------------------------------------------------------------- utilità

@pytest.fixture(scope="module")
def bracket(tmp_path_factory):
    """Piastra di esempio salvata in STEP, creata una volta per tutto il modulo."""
    p = tmp_path_factory.mktemp("in") / "bracket.step"
    cadio.save(make_bracket(), p)
    return p


def _run(src, tmp_path, **kw):
    """Esegue la pipeline in silenzio, con uscita STEP nella cartella temporanea."""
    cfg = Config(input=str(src), output=str(tmp_path / "out.step"), **kw)
    return run(cfg, log=lambda *_: None)


# ----------------------------------------------------------------- pezzo singolo

def test_full_simplification(bracket, tmp_path):
    """Fori fino a Ø8 e raccordi fino a R3: resta solo il box con il foro Ø20."""
    r = _run(bracket, tmp_path, max_hole_diameter=8, max_fillet_radius=3)
    assert r["after"]["valid"]
    assert r["after"]["faces"] == 7            # 6 facce del box + foro Ø20
    assert r["summary"] == {"removed": 18, "failed": 0, "kept": 1, "found": 0}
    assert r["after"]["volume"] == pytest.approx(PLATE - BIG_HOLE, rel=1e-4)
    assert (tmp_path / "out.step").exists()


def test_hole_threshold(bracket, tmp_path):
    """Con soglia 5,5 vengono tolti solo i fori ciechi Ø4 e Ø5."""
    r = _run(bracket, tmp_path, max_hole_diameter=5.5)
    removed = sorted(f["size"] for f in r["features"] if f["status"] == "removed")
    assert removed == [4.0, 5.0]
    kept = sorted(f["size"] for f in r["features"] if f["status"] == "kept")
    assert kept == [6.0, 6.0, 6.0, 6.0, 20.0]


def test_fillets_only_keep_holes(bracket, tmp_path):
    """Solo raccordi: i 12 raccordi spariscono, tutti i fori restano."""
    r = _run(bracket, tmp_path, max_fillet_radius=3)
    assert all(f["kind"] == "fillet" for f in r["features"])
    assert r["summary"]["removed"] == 12
    assert r["after"]["faces"] == 6 + 5 + 4    # box + 5 fori passanti + 2 ciechi (cilindro + fondo)


def test_dry_run_writes_nothing(bracket, tmp_path):
    """In dry-run le feature vengono solo riconosciute e nessun file viene scritto."""
    r = _run(bracket, tmp_path, max_hole_diameter=8, dry_run=True)
    assert not (tmp_path / "out.step").exists()
    assert r["summary"]["found"] == 6


def _l_bracket():
    """Profilo a L (60 x 40 x 10 + 10 x 40 x 40) con raccordo concavo R4 nello spigolo interno."""
    a = BRepPrimAPI_MakeBox(60, 40, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 10), 10, 40, 40).Shape()
    fused = BRepAlgoAPI_Fuse(a, b)
    fused.SimplifyResult()                     # unisce le facce complanari della fusione
    s = fused.Shape()
    fil = BRepFilletAPI_MakeFillet(s)
    exp = TopExp_Explorer(s, TopAbs_EDGE)
    while exp.More():
        e = TopoDS.Edge_s(exp.Current())
        c = BRepAdaptor_Curve(e)
        p = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
        # Lo spigolo interno della L sta a x = 10, z = 10.
        if abs(p.X() - 10) < 1e-6 and abs(p.Z() - 10) < 1e-6:
            fil.Add(4.0, e)
        exp.Next()
    return fil.Shape()


def test_concave_fillet(tmp_path):
    """Il raccordo interno viene riconosciuto come concavo e rimosso; il volume torna quello della L."""
    src = tmp_path / "l.step"
    cadio.save(_l_bracket(), src)
    r = _run(src, tmp_path, max_fillet_radius=5)
    assert r["summary"]["removed"] == 1
    assert r["features"][0]["convex"] is False
    assert r["after"]["volume"] == pytest.approx(60 * 40 * 10 + 10 * 40 * 40, rel=1e-4)


def test_cli_exit_codes(bracket, tmp_path):
    """La CLI restituisce 0 se tutto va bene e 2 se il file non esiste."""
    assert cli.main([str(bracket), "-o", str(tmp_path / "c.step"), "--hole", "8", "-q"]) == 0
    assert cli.main([str(tmp_path / "missing.step"), "-q"]) == 2


# ----------------------------------------------------------------- assiemi

def _two_boxes(path):
    """Due blocchi impilati a contatto (40x40x10 sotto, 20x20x30 sopra), come solidi separati."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    b, comp = BRep_Builder(), TopoDS_Compound()
    b.MakeCompound(comp)
    b.Add(comp, BRepPrimAPI_MakeBox(40, 40, 10).Shape())
    b.Add(comp, BRepPrimAPI_MakeBox(gp_Pnt(10, 10, 10), 20, 20, 30).Shape())
    cadio.save(comp, path)
    return path


def test_assembly_warns_without_imprint(tmp_path):
    """Senza imprint il report trova il contatto, nessuna faccia condivisa, e avvisa."""
    src = _two_boxes(tmp_path / "a.step")
    r = _run(src, tmp_path)
    assert r["assembly"]["touching_pairs"] == [[0, 1]]
    assert r["assembly"]["shared_faces"] == 0
    assert any("--imprint" in w for w in r["warnings"])


def test_assembly_imprint_conformal_mesh(tmp_path):
    """Con imprint e uscita BREP: una faccia condivisa e una mesh collegata, volume invariato."""
    src = _two_boxes(tmp_path / "a.step")
    cfg = Config(input=str(src), output=str(tmp_path / "a.brep"), imprint=True, mesh_size=5)
    r = run(cfg, log=lambda *_: None)
    assert r["assembly"]["shared_faces"] == 1
    assert r["mesh_after"]["volumes"] == 2
    assert r["mesh_after"]["shared_surfaces"] == 1
    assert r["mesh_before"]["shared_surfaces"] == 0
    assert r["after"]["volume"] == pytest.approx(40 * 40 * 10 + 20 * 20 * 30, rel=1e-6)
    assert not r["warnings"]


# ------------------------------------------------------------ senza Gmsh


def test_simplify_without_gmsh(tmp_path, monkeypatch):
    """Senza Gmsh la riga di comando semplifica lo stesso, con il volume atteso."""
    monkeypatch.setitem(sys.modules, "gmsh", None)      # `import gmsh` fallisce
    src, out = _two_boxes(tmp_path / "a.step"), tmp_path / "b.step"
    assert cli.main([str(src), "-o", str(out), "-q"]) == 0
    volume = stats(cadio.load(out)).volume
    assert volume == pytest.approx(40 * 40 * 10 + 20 * 20 * 30, rel=1e-6)


def test_import_does_not_load_gmsh():
    """Importare la riga di comando non carica Gmsh, anche quando è installato."""
    code = "import sys; import femsimp.cli; sys.exit('gmsh' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0


def test_mesh_without_gmsh_explains(tmp_path, monkeypatch, capsys):
    """Con --mesh ma senza Gmsh: errore subito, con il comando da usare e nessun file scritto."""
    monkeypatch.setitem(sys.modules, "gmsh", None)
    src, out = _two_boxes(tmp_path / "a.step"), tmp_path / "b.step"
    assert cli.main([str(src), "-o", str(out), "--mesh", "5", "-q"]) == 2
    assert 'pip install -e ".[mesh]"' in capsys.readouterr().err
    assert not out.exists()
