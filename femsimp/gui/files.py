"""Apertura e salvataggio dei documenti dell'interfaccia.

    .step / .stp   scambio con i CAD: conserva albero, nomi e colori (XCAF)
    .brep          geometria nativa OCCT, senza nomi né colori
    .femcad        progetto dell'interfaccia: tutto, compresi gruppi e viste

Il file .femcad è uno zip con un `document.json` e un .brep per corpo.
femsimp.cadio resta il lettore della riga di comando: legge una sola shape
senza nomi. Qui serve XCAF per ricostruire l'albero dei componenti.
"""
from __future__ import annotations

import csv
import json
import tempfile
import zipfile
from pathlib import Path

from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import (XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool,
                         XCAFDoc_ShapeTool)
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

from .. import beams, cadio
from ..assembly import solids
from .document import PALETTE, Body, Component, Document, NamedView, Ref
from .sketch import Sketch

FORMAT = 1     # versione del formato .femcad

OPEN_FILTER = "Modelli CAD (*.step *.stp *.brep *.femcad)"
SAVE_FILTER = "Progetto FEM CAD (*.femcad);;STEP (*.step);;BREP (*.brep)"


def _xcaf() -> TDocStd_Document:
    """Documento XCAF vuoto."""
    return TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))


def _label_name(label: TDF_Label) -> str:
    """Nome associato all'etichetta XCAF, stringa vuota se manca."""
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString().strip()
    return ""


def _color(tool, *labels) -> tuple | None:
    """Primo colore trovato tra le etichette, come RGB in spazio sRGB."""
    c = Quantity_Color()
    for lab in labels:
        for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
            if tool.GetColor_s(lab, kind, c):
                return tuple(c.Values(Quantity_TOC_sRGB))
    return None


# --------------------------------------------------------------- lettura

def split_bodies(shape) -> list:
    """Corpi contenuti in una shape: i solidi e gli shell che non ne fanno parte.

    Le facce sciolte restano insieme, in un corpo solo: in una geometria da
    ricucire sono centinaia, e un corpo per faccia renderebbe l'albero inutile.
    """
    def free(kind, inside) -> list:
        """Elementi del tipo dato che non stanno dentro uno di tipo superiore."""
        out, exp = [], TopExp_Explorer(shape, kind, inside)
        while exp.More():
            out.append(exp.Current())
            exp.Next()
        return out

    out = solids(shape) + [TopoDS.Shell_s(s) for s in free(TopAbs_SHELL, TopAbs_SOLID)]
    loose = [TopoDS.Face_s(f) for f in free(TopAbs_FACE, TopAbs_SHELL)]
    lines = [TopoDS.Edge_s(e) for e in free(TopAbs_EDGE, TopAbs_FACE)]
    # Le linee d'asse delle travi vanno tenute separate da solidi e superfici.
    out += [compound(items) for items in (loose, lines) if items and (out or (loose and lines))]
    return out or [shape]


def load_step(path) -> Component:
    """Legge uno STEP e ricostruisce l'albero con nomi, colori e posizioni.

    Una parte con più corpi diventa un componente con un corpo per solido o superficie.
    """
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise cadio.CadIOError(f"Lettura STEP fallita: {path}")
    xdoc = _xcaf()
    reader.Transfer(xdoc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(xdoc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(xdoc.Main())
    root = Component(Path(path).stem)
    count = 0

    def visit(label: TDF_Label, loc: TopLoc_Location, into: Component) -> None:
        """Aggiunge a `into` il contenuto dell'etichetta, nella posizione `loc`."""
        nonlocal count
        # Un'istanza punta alla definizione: il nome dell'istanza ha la precedenza,
        # ma molti CAD ci scrivono un codice tipo "NAUO1" e allora serve l'altro.
        target = TDF_Label()
        is_ref = XCAFDoc_ShapeTool.GetReferredShape_s(label, target)
        ref = target if is_ref else label
        if is_ref:
            loc = loc.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
        name = _label_name(label)
        if not name or name.startswith(("NAUO", "=>")):
            name = _label_name(ref) or name
        if XCAFDoc_ShapeTool.IsAssembly_s(ref):
            comp = Component(name or "Componente")
            into.children.append(comp)
            seq = TDF_LabelSequence()
            XCAFDoc_ShapeTool.GetComponents_s(ref, seq)
            for i in range(1, seq.Length() + 1):
                visit(seq.Value(i), loc, comp)
            return
        shape = XCAFDoc_ShapeTool.GetShape_s(ref)
        if shape.IsNull():
            return
        shape = shape.Moved(loc)
        parts = split_bodies(shape)
        color = _color(ct, label, ref)
        name = name or "Solido"
        if len(parts) > 1:
            comp = Component(name)
            into.children.append(comp)
            into = comp
        for k, s in enumerate(parts, 1):
            into.children.append(Body(name if len(parts) == 1 else f"{name}.{k}", s,
                                      color or PALETTE[count % len(PALETTE)]))
            count += 1

    seq = TDF_LabelSequence()
    st.GetFreeShapes(seq)
    for i in range(1, seq.Length() + 1):
        visit(seq.Value(i), TopLoc_Location(), root)
    if not count:
        raise cadio.CadIOError(f"Il file non contiene geometria: {path}")
    # Se l'unico figlio è l'assieme principale, la radice ne prende il posto.
    if len(root.children) == 1 and isinstance(root.children[0], Component):
        root = root.children[0]
    return root


def load_tree(path) -> Component:
    """Albero dei componenti di uno STEP o di un BREP (anche per "Inserisci file")."""
    path = Path(path)
    if not path.exists():
        raise cadio.CadIOError(f"File non trovato: {path}")
    if path.suffix.lower() in (".step", ".stp"):
        return load_step(path)
    shape = cadio.load(path)       # BREP, oppure errore "formato non supportato"
    root = Component(path.stem)
    for i, s in enumerate(split_bodies(shape)):
        root.children.append(Body(f"Solido{i + 1}", s, PALETTE[i % len(PALETTE)]))
    return root


def open_document(path) -> Document:
    """Apre un file in uno dei formati supportati e crea il documento."""
    path = Path(path)
    if path.suffix.lower() == ".femcad":
        doc = _load_project(path)
    else:
        doc = Document()
        doc.root = load_tree(path)
        doc.active = doc.root.id
    doc.path = str(path)
    return doc


# ------------------------------------------------------------- scrittura

def save_document(doc: Document, path) -> Path:
    """Salva il documento scegliendo il formato dall'estensione."""
    path = Path(path)
    ext = path.suffix.lower()
    if not doc.bodies():
        raise cadio.CadIOError("Il documento è vuoto: non c'è niente da salvare.")
    if ext == ".femcad":
        _save_project(doc, path)
    elif ext in (".step", ".stp"):
        _save_step(doc, path)
    elif ext == ".brep":
        cadio.save(compound([b.shape for b in doc.bodies() if _exported(doc, b)]), path)
    else:
        raise cadio.CadIOError(f"Formato non supportato: {ext}")
    return path


def compound(shapes):
    """Compound con le shape date; una sola shape viene restituita com'è."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    if len(shapes) == 1:
        return shapes[0]
    builder, comp = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(comp)
    for s in shapes:
        builder.Add(comp, s)
    return comp


def _exported(doc: Document, b: Body) -> bool:
    """Gli schizzi sono costruzione: nei formati di scambio vanno solo se non c'è altro."""
    return b.sketch is None or all(x.sketch for x in doc.bodies())


def _save_step(doc: Document, path: Path) -> None:
    """Scrive uno STEP AP214 con la struttura dell'assieme, i nomi e i colori."""
    xdoc = _xcaf()
    st = XCAFDoc_DocumentTool.ShapeTool_s(xdoc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(xdoc.Main())

    def name(label, text):
        """Assegna il nome all'etichetta."""
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(text, True))

    def build(comp: Component) -> TDF_Label:
        """Crea l'etichetta dell'assieme e quelle dei suoi figli."""
        lab = st.NewShape()
        name(lab, comp.name)
        for ch in comp.children:
            if isinstance(ch, Component):
                if not any(isinstance(n, Body) and _exported(doc, n) for n in ch.walk()):
                    continue          # lo STEP non ha componenti vuoti
                part = build(ch)
            elif not _exported(doc, ch):
                continue
            else:
                part = st.AddShape(ch.shape, False)
                name(part, ch.name)
                ct.SetColor(part, Quantity_Color(*ch.color, Quantity_TOC_sRGB), XCAFDoc_ColorSurf)
            name(st.AddComponent(lab, part, TopLoc_Location()), ch.name)
        return lab

    build(doc.root)
    st.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not writer.Transfer(xdoc, STEPControl_AsIs) or writer.Write(str(path)) != IFSelect_RetDone:
        raise cadio.CadIOError(f"Scrittura STEP fallita: {path}")


def _save_project(doc: Document, path: Path) -> None:
    """Scrive il progetto .femcad.

    Lo zip viene composto accanto alla destinazione e rinominato solo alla fine:
    se il salvataggio si interrompe, il file precedente resta intatto.
    """
    sections: list = []        # profili delle travi: una copia sola anche se condivisi
    xyz = lambda p: [p.X(), p.Y(), p.Z()]

    def beam(b) -> dict | None:
        """Versione JSON di una trave; il profilo è un indice in `sections`."""
        if b is None:
            return None
        if b.section not in sections:
            sections.append(b.section)
        return {"section": sections.index(b.section), "up": xyz(b.up), "fill": b.fill,
                "path": [[xyz(s[0]), xyz(s[1])] + ([xyz(s[2].Location()), xyz(s[2].Direction()), s[3]]
                                                   if len(s) > 2 else []) for s in b.path]}

    def node(n) -> dict:
        """Versione JSON di un corpo o di un componente."""
        if isinstance(n, Component):
            return {"type": "component", "id": n.id, "name": n.name, "visible": n.visible,
                    "children": [node(c) for c in n.children]}
        return {"type": "body", "id": n.id, "name": n.name, "visible": n.visible,
                "color": list(n.color), "opacity": n.opacity, "material": n.material,
                "thickness": n.thickness, "beam": beam(n.beam),
                "sketch": n.sketch.to_json() if n.sketch else None}

    data = {"format": FORMAT, "tree": node(doc.root),
            "groups": [{"id": g.id, "name": g.name, "refs": [list(r) for r in doc.group_refs(g)]}
                       for g in doc.groups],
            "views": [{"name": v.name, "camera": v.camera} for v in doc.views]}
    data["sections"] = [{"name": s.name, "torsion": s.torsion} for s in sections]
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with tempfile.TemporaryDirectory() as tmp, \
            zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("document.json", json.dumps(data, indent=1, ensure_ascii=False))
        for b in doc.bodies():
            z.write(cadio.save(b.shape, Path(tmp) / f"{b.id}.brep"), f"bodies/{b.id}.brep")
        for k, s in enumerate(sections):
            z.write(cadio.save(s.face, Path(tmp) / f"s{k}.brep"), f"sections/{k}.brep")
    part.replace(path)


def _load_project(path: Path) -> Document:
    """Legge un progetto .femcad. Gli id vengono rinumerati per restare unici."""
    if not path.exists():
        raise cadio.CadIOError(f"File non trovato: {path}")
    doc = Document()
    ids: dict[int, int] = {}
    try:
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as z:
            data = json.loads(z.read("document.json"))

            def shape(name):
                """Geometria di un file .brep dello zip."""
                f = Path(tmp) / "shape.brep"
                f.write_bytes(z.read(name))
                return cadio.load(f)

            # Assenti nei progetti più vecchi, come "beam" e "thickness" più sotto.
            sections = [beams.make_section(shape(f"sections/{k}.brep"), s["name"])
                        for k, s in enumerate(data.get("sections", []))]
            for s, d in zip(sections, data.get("sections", [])):
                s._torsion = d["torsion"]

            def beam(d):
                """Ricostruisce una trave dal JSON."""
                path = [(gp_Pnt(*s[0]), gp_Pnt(*s[1])) if len(s) == 2 else
                        (gp_Pnt(*s[0]), gp_Pnt(*s[1]), gp_Ax1(gp_Pnt(*s[2]), gp_Dir(*s[3])), s[4]) for s in d["path"]]
                return beams.Beam(path, sections[d["section"]], gp_Dir(*d["up"]), d["fill"])

            def node(d):
                """Ricostruisce un corpo o un componente dal JSON."""
                if d["type"] == "component":
                    n = Component(d["name"], [node(c) for c in d["children"]], d["visible"])
                else:
                    n = Body(d["name"], shape(f"bodies/{int(d['id'])}.brep"), tuple(d["color"]), d["opacity"],
                             d["visible"], d["material"],
                             d.get("thickness", 0.0), beam(d["beam"]) if d.get("beam") else None,
                             Sketch.from_json(d["sketch"]) if d.get("sketch") else None)
                ids[d["id"]] = n.id
                return n

            doc.root = node(data["tree"])
    except (zipfile.BadZipFile, KeyError, ValueError, IndexError) as e:
        raise cadio.CadIOError(f"Progetto non leggibile: {path}") from e
    doc.active = doc.root.id
    for g in data["groups"]:
        # I progetti più vecchi non hanno l'id: vale il nome, come in FemSuite che li ha già letti.
        doc.make_group(g["name"], [Ref(ids[b], k, i) for b, k, i in g["refs"]], g.get("id") or g["name"])
    doc.views = [NamedView(v["name"], v["camera"]) for v in data["views"]]
    return doc


def save_beam_table(doc: Document, path) -> int:
    """Scrive la tabella delle travi in CSV; restituisce il numero di travi.

    Una riga per tratto. Né STEP né BREP conservano sezione e orientamento: con
    questa tabella si riportano nel programma di calcolo. Separatore ";" e
    virgola decimale, il formato che Excel in italiano apre direttamente.
    """
    head = ["Trave", "Profilo", "Materiale", "Tratto", "X1", "Y1", "Z1", "X2", "Y2", "Z2", "Xm", "Ym", "Zm",
            "Lunghezza", "zx", "zy", "zz", "Area", "Iyy", "Izz", "Iyz", "J"]
    found = [b for b in doc.bodies() if b.beam]
    if not found:
        raise cadio.CadIOError("Il documento non contiene travi.")
    text = lambda v: v if isinstance(v, str) else f"{round(v, 6) + 0.0:.10g}".replace(".", ",")
    # utf-8-sig: senza la firma iniziale Excel sbaglia "×" e "Ø".
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f, delimiter=";")
        out.writerow(head)
        for b in found:
            s = b.beam.section
            for k, (a, m, c, size, z) in enumerate(b.beam.stations(), 1):
                out.writerow([text(v) for v in (
                    b.name, s.name, b.material, k, *(q for p in (a, c, m) for q in (p.X(), p.Y(), p.Z())), size,
                    z.X(), z.Y(), z.Z(), s.area, s.iyy, s.izz, s.iyz, s.torsion)])
    return len(found)
