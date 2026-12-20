import math
import sys
from pathlib import Path

import pytest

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
from make_sample import make_bracket

PLATE = 100 * 60 * 20
BIG_HOLE = math.pi * 10 ** 2 * 20


@pytest.fixture(scope="module")
def bracket(tmp_path_factory):
    p = tmp_path_factory.mktemp("in") / "bracket.step"
    cadio.save(make_bracket(), p)
    return p


def _run(src, tmp_path, **kw):
    cfg = Config(input=str(src), output=str(tmp_path / "out.step"), **kw)
    return run(cfg, log=lambda *_: None)


def test_full_simplification(bracket, tmp_path):
    r = _run(bracket, tmp_path, max_hole_diameter=8, max_fillet_radius=3)
    assert r["after"]["valid"]
    assert r["after"]["faces"] == 7            # 6 facce del box + foro Ø20
    assert r["summary"] == {"removed": 18, "failed": 0, "kept": 1, "found": 0}
    assert r["after"]["volume"] == pytest.approx(PLATE - BIG_HOLE, rel=1e-4)
    assert (tmp_path / "out.step").exists()


def test_hole_threshold(bracket, tmp_path):
    r = _run(bracket, tmp_path, max_hole_diameter=5.5)
    removed = sorted(f["size"] for f in r["features"] if f["status"] == "removed")
    assert removed == [4.0, 5.0]               # solo i fori ciechi
    kept = sorted(f["size"] for f in r["features"] if f["status"] == "kept")
    assert kept == [6.0, 6.0, 6.0, 6.0, 20.0]


def test_fillets_only_keep_holes(bracket, tmp_path):
    r = _run(bracket, tmp_path, max_fillet_radius=3)
    assert all(f["kind"] == "fillet" for f in r["features"])
    assert r["summary"]["removed"] == 12
    assert r["after"]["faces"] == 6 + 5 + 4    # box + 5 fori passanti + 2 ciechi (cilindro + fondo)


def test_dry_run_writes_nothing(bracket, tmp_path):
    r = _run(bracket, tmp_path, max_hole_diameter=8, dry_run=True)
    assert not (tmp_path / "out.step").exists()
    assert r["summary"]["found"] == 6


def _l_bracket():
    """Profilo a L con raccordo concavo R4 nello spigolo interno."""
    a = BRepPrimAPI_MakeBox(60, 40, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 10), 10, 40, 40).Shape()
    fused = BRepAlgoAPI_Fuse(a, b)
    fused.SimplifyResult()
    s = fused.Shape()
    fil = BRepFilletAPI_MakeFillet(s)
    exp = TopExp_Explorer(s, TopAbs_EDGE)
    while exp.More():
        e = TopoDS.Edge_s(exp.Current())
        c = BRepAdaptor_Curve(e)
        p = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
        if abs(p.X() - 10) < 1e-6 and abs(p.Z() - 10) < 1e-6:
            fil.Add(4.0, e)
        exp.Next()
    return fil.Shape()


def test_concave_fillet(tmp_path):
    src = tmp_path / "l.step"
    cadio.save(_l_bracket(), src)
    r = _run(src, tmp_path, max_fillet_radius=5)
    assert r["summary"]["removed"] == 1
    assert r["features"][0]["convex"] is False
    assert r["after"]["volume"] == pytest.approx(60 * 40 * 10 + 10 * 40 * 40, rel=1e-4)


def test_cli_exit_codes(bracket, tmp_path):
    assert cli.main([str(bracket), "-o", str(tmp_path / "c.step"), "--hole", "8", "-q"]) == 0
    assert cli.main([str(tmp_path / "missing.step"), "-q"]) == 2


def _two_boxes(path):
    """Due blocchi impilati a contatto, come compound di solidi separati."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    b, comp = BRep_Builder(), TopoDS_Compound()
    b.MakeCompound(comp)
    b.Add(comp, BRepPrimAPI_MakeBox(40, 40, 10).Shape())
    b.Add(comp, BRepPrimAPI_MakeBox(gp_Pnt(10, 10, 10), 20, 20, 30).Shape())
    cadio.save(comp, path)
    return path


def test_assembly_warns_without_imprint(tmp_path):
    src = _two_boxes(tmp_path / "a.step")
    r = _run(src, tmp_path)
    assert r["assembly"]["touching_pairs"] == [[0, 1]]
    assert r["assembly"]["shared_faces"] == 0
    assert any("--imprint" in w for w in r["warnings"])


def test_assembly_imprint_conformal_mesh(tmp_path):
    src = _two_boxes(tmp_path / "a.step")
    cfg = Config(input=str(src), output=str(tmp_path / "a.brep"), imprint=True, mesh_size=5)
    r = run(cfg, log=lambda *_: None)
    assert r["assembly"]["shared_faces"] == 1
    assert r["mesh_after"]["volumes"] == 2
    assert r["mesh_after"]["shared_surfaces"] == 1
    assert r["mesh_before"]["shared_surfaces"] == 0
    assert r["after"]["volume"] == pytest.approx(40 * 40 * 10 + 20 * 20 * 30, rel=1e-6)
    assert not r["warnings"]
