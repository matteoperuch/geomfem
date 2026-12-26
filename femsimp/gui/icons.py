"""Icone dell'interfaccia, disegnate in SVG su una griglia 32 x 32.

Convenzione dei colori: grigio-blu per la geometria esistente, arancio per la
parte su cui agisce il comando, blu per frecce e strumenti. Nessun file esterno.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Pezzi ricorrenti: cubo isometrico (tre facce) e freccia.
_L = 'stroke="#3f5566" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round"'
_B = 'fill="none" stroke="#1f6fb2" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"'


def _cube(x=16, y=17, s=11, top="#dfe8ef", left="#b4c4d1", right="#93a8b8") -> str:
    """Cubo isometrico centrato in (x, y) con mezzo lato `s`; un colore per faccia."""
    w, h = s * 0.87, s * 0.5
    pt = lambda *p: " ".join(f"{a:.1f},{b:.1f}" for a, b in p)
    return (f'<polygon points="{pt((x, y-s), (x+w, y-h), (x, y), (x-w, y-h))}" fill="{top}" {_L}/>'
            f'<polygon points="{pt((x-w, y-h), (x, y), (x, y+s), (x-w, y+h))}" fill="{left}" {_L}/>'
            f'<polygon points="{pt((x+w, y-h), (x, y), (x, y+s), (x+w, y+h))}" fill="{right}" {_L}/>')


_O = "#f5a13c"
_CYL = (f'<path d="M8 9v14c0 2.200 3.600 4 8 4s8-1.800 8-4V9" fill="#b4c4d1" {_L}/>'
        f'<ellipse cx="16" cy="9" rx="8" ry="4" fill="#dfe8ef" {_L}/>')

SVG = {
    # --- file e modifica
    "new": f'<path d="M8 4h11l6 6v18H8z" fill="#fff" {_L}/><path d="M19 4v6h6" fill="#dfe8ef" {_L}/>',
    "open": f'<path d="M4 8h9l3 3h12v15H4z" fill="#f2c36b" {_L}/><path d="M4 26l4-11h22l-4 11z" fill="#ffe0a3" {_L}/>',
    "save": f'<path d="M5 5h19l3 3v19H5z" fill="#6c93b5" {_L}/><path d="M10 5h11v8H10z" fill="#fff" {_L}/><path d="M9 18h14v9H9z" fill="#fff" {_L}/>',
    "undo": '<path d="M7 12h12a6 6 0 0 1 0 13h-6M12 6l-6 6 6 6" fill="none" stroke="#e8f1f8" stroke-width="2.800" stroke-linejoin="round" stroke-linecap="round"/>',
    "redo": '<path d="M25 12H13a6 6 0 0 0 0 13h6M20 6l6 6-6 6" fill="none" stroke="#e8f1f8" stroke-width="2.800" stroke-linejoin="round" stroke-linecap="round"/>',
    "copy": f'<path d="M5 5h14v17H5z" fill="#dfe8ef" {_L}/><path d="M12 10h14v17H12z" fill="#fff" {_L}/>',
    "paste": f'<path d="M6 6h20v22H6z" fill="#c9a26a" {_L}/><path d="M10 10h12v15H10z" fill="#fff" {_L}/><path d="M12 4h8v5h-8z" fill="#93a8b8" {_L}/>',
    "delete": '<path d="M8 8l16 16M24 8L8 24" fill="none" stroke="#c8402f" stroke-width="3.500" stroke-linecap="round"/>',
    # --- orientamento
    "home": f'<path d="M4 16L16 5l12 11" {_B}/><path d="M8 15v12h16V15" fill="#dfe8ef" {_L}/><path d="M14 19h5v8h-5z" fill="{_O}" {_L}/>',
    "normal": f'<path d="M4 22l9-5 15 4-9 6z" fill="{_O}" {_L}/><path d="M16 21V5M11 10l5-5 5 5" {_B}/>',
    "fit": f'{_cube(16, 16, 7)}<path d="M4 10V4h6M22 4h6v6M28 22v6h-6M10 28H4v-6" {_B}/>',
    "orbit": f'{_cube(16, 16, 6)}<path d="M5 19c-2-7 4-14 11-14s12 5 11 12M23 14l4 4 4-5" {_B}/>',
    "pan": f'<path d="M16 3v26M3 16h26M12 7l4-4 4 4M12 25l4 4 4-4M7 12l-4 4 4 4M25 12l4 4-4 4" {_B}/>',
    "zoom": f'<circle cx="13" cy="13" r="8" fill="#eef5fb" stroke="#1f6fb2" stroke-width="2.200"/><path d="M19 19l9 9M13 9v8M9 13h8" {_B}/>',
    "prev": f'<path d="M20 5L9 16l11 11" {_B}/>',
    "next": f'<path d="M12 5l11 11-11 11" {_B}/>',
    # --- schizzo (segnaposto)
    "line": f'<path d="M6 26L26 6" {_B}/><circle cx="6" cy="26" r="2.500" fill="{_O}"/><circle cx="26" cy="6" r="2.500" fill="{_O}"/>',
    "rect": f'<rect x="5" y="8" width="22" height="16" {_B}/>',
    "circle": f'<circle cx="16" cy="16" r="11" {_B}/><circle cx="16" cy="16" r="1.800" fill="{_O}"/>',
    "arc": f'<path d="M5 24C5 12 14 6 27 7" {_B}/>',
    "spline": f'<path d="M4 24C9 2 17 32 28 8" {_B}/>',
    "sketch_trim": f'<path d="M4 22H12M22 22h6M12 4v24M22 4v24" {_B}/><path d="M13.500 22h7" fill="none" stroke="#c8402f" stroke-width="3" stroke-dasharray="3 2"/>',
    "sketch_fillet": f'<path d="M6 28V16" {_B}/><path d="M16 6h12" {_B}/><path d="M6 16A10 10 0 0 1 16 6" fill="none" stroke="{_O}" stroke-width="3.200"/><path d="M6 13V6h7" fill="none" stroke="#3f5566" stroke-width="1.300" stroke-dasharray="2 2"/>',
    "sketch_offset": f'<path d="M4 28V14C4 8 8 4 14 4h14" {_B}/><path d="M12 28V17c0-3 2-5 5-5h11" fill="none" stroke="{_O}" stroke-width="2.600" stroke-linecap="round"/>',
    "sketch_edit": f'<path d="M5 25C7 10 15 6 26 7" {_B}/><circle cx="5" cy="25" r="2.800" fill="{_O}"/><circle cx="26" cy="7" r="2.800" fill="{_O}"/><path d="M15 14l10 9-4.500.5 2 4-2.200 1-2-4-3.300 2.500z" fill="#fff" {_L}/>',
    "sketch": f'<path d="M4 23l12-7 12 7-12 6z" fill="#dfe8ef" {_L}/><path d="M12 18L24 4l4 3-12 14-5 1z" fill="{_O}" {_L}/>',
    # --- strumenti
    "select": f'<path d="M9 4l16 14-8 1 5 9-4 2-5-9-5 6z" fill="#fff" {_L}/>',
    "pull": f'{_cube(16, 21, 9, top=_O)}<path d="M16 15V3M12 7l4-4 4 4" {_B}/>',
    "move": f'{_cube(12, 20, 8)}<path d="M16 16L28 4M20 4h8v8" {_B}/>',
    "fill": f'{_cube(16, 17, 13)}<ellipse cx="16" cy="10.5" rx="5.500" ry="2.900" fill="{_O}" stroke="#a85f10" stroke-width="1.300" stroke-dasharray="2 1.500"/>',
    "combine": f'<circle cx="12" cy="16" r="9" fill="#b4c4d1" {_L}/><circle cx="21" cy="16" r="9" fill="{_O}" fill-opacity=".75" {_L}/>',
    "split": f'{_cube(16, 17, 12)}<path d="M3 21L29 9v5L3 26z" fill="{_O}" fill-opacity=".8" stroke="#a85f10" stroke-width="1"/>',
    "project": f'<path d="M4 25l8-5h16l-8 5z" fill="#dfe8ef" {_L}/><circle cx="16" cy="7" r="4" fill="{_O}" {_L}/><path d="M16 13v7" {_B}/>',
    "shell": f'{_cube(16, 17, 13)}<polygon points="16,6.500 23.500,10.700 16,15 8.500,10.700" fill="#4d6476" {_L}/>',
    "mirror": f'<path d="M13 8v16L3 24z" fill="#b4c4d1" {_L}/><path d="M19 8v16l10 0z" fill="{_O}" {_L}/><path d="M16 3v26" stroke="#1f6fb2" stroke-width="1.600" stroke-dasharray="4 2"/>',
    "pattern": _cube(8, 22, 6) + _cube(17, 16, 6, top=_O) + _cube(25, 10, 6, top=_O),
    "section": f'{_cube(16, 17, 13)}<polygon points="16,17 27.300,10.500 27.300,23.500 16,30" fill="{_O}" {_L}/>',
    "insert": f'{_cube(12, 19, 10)}<path d="M25 4v12M19 10h12" {_B}/>',
    "box": _cube(16, 16, 13),
    "cylinder": _CYL,
    "cone": f'<path d="M16 4L7 24c0 2 4 4 9 4s9-2 9-4z" fill="#b4c4d1" {_L}/>',
    "sphere": f'<circle cx="16" cy="16" r="12" fill="#b4c4d1" {_L}/><path d="M4 16c0 6 24 6 24 0" fill="none" {_L}/>',
    # --- visualizzazione
    "shaded_edges": _cube(16, 16, 13),
    "shaded": '<g stroke="none"><polygon points="16,3 27,9.500 16,16 5,9.500" fill="#dfe8ef"/><polygon points="5,9.500 16,16 16,29 5,22.500" fill="#b4c4d1"/><polygon points="27,9.500 16,16 16,29 27,22.500" fill="#93a8b8"/></g>',
    "wireframe": _cube(16, 16, 13, "none", "none", "none") + f'<path d="M5 22.500l11-6.500 11 6.500M16 16V3" fill="none" {_L}/>',
    "hidden": _cube(16, 16, 13, "#fff", "#fff", "#fff"),
    "persp": f'<path d="M4 6l24 5v10L4 26z" fill="#dfe8ef" {_L}/><path d="M4 16h24" {_B}/>',
    "grid": f'<path d="M4 4h24v24H4zM12 4v24M20 4v24M4 12h24M4 20h24" fill="none" {_L}/>',
    "color": f'<path d="M16 4c5 7 8 11 8 15a8 8 0 0 1-16 0c0-4 3-8 8-15z" fill="{_O}" {_L}/>',
    "hide": f'<path d="M3 16c7-10 19-10 26 0-7 10-19 10-26 0z" fill="#fff" {_L}/><path d="M6 27L26 5" stroke="#c8402f" stroke-width="2.600" stroke-linecap="round"/>',
    "show": f'<path d="M3 16c7-10 19-10 26 0-7 10-19 10-26 0z" fill="#fff" {_L}/><circle cx="16" cy="16" r="4.500" fill="#1f6fb2"/>',
    "isolate": f'{_cube(16, 16, 7, top=_O)}<rect x="4" y="4" width="24" height="24" fill="none" stroke="#1f6fb2" stroke-width="1.800" stroke-dasharray="4 3"/>',
    "camera": f'<path d="M4 10h6l2-4h8l2 4h6v16H4z" fill="#93a8b8" {_L}/><circle cx="16" cy="17" r="5.500" fill="#fff" {_L}/>',
    # --- misura, ripara, prepara
    "measure": f'<path d="M3 21L21 3l8 8-18 18z" fill="#f2c36b" {_L}/><path d="M8 17l3 3M12 13l4 4M16 9l3 3" fill="none" {_L}/>',
    "check": f'{_cube(14, 15, 11)}<path d="M16 23l4 5 9-12" fill="none" stroke="#2e9a55" stroke-width="3.200" stroke-linecap="round" stroke-linejoin="round"/>',
    "heal": f'{_cube(16, 17, 12)}<path d="M20 4v10M15 9h10" fill="none" stroke="#2e9a55" stroke-width="3.500" stroke-linecap="round"/>',
    "merge": f'<path d="M4 20l8-5 16 0-8 5z" fill="{_O}" {_L}/><path d="M12 20l5-5" stroke="#a85f10" stroke-width="1.500" stroke-dasharray="2 2"/><path d="M8 9h7M24 9h-7M12 6l3 3-3 3M20 6l-3 3 3 3" {_B}/>',
    "small_faces": f'{_cube(14, 18, 12)}<path d="M14 18l10.400-6v2.600L14 20.600z" fill="{_O}" stroke="#a85f10" stroke-width="1"/><circle cx="24" cy="8" r="6" fill="#fff" stroke="#c8402f" stroke-width="1.800"/><path d="M21.500 5.500l5 5M26.500 5.500l-5 5" stroke="#c8402f" stroke-width="1.800" stroke-linecap="round"/>',
    "simplify": f'{_cube(12, 19, 11)}<circle cx="23" cy="9" r="6.500" fill="{_O}" {_L}/><path d="M20 9h6" stroke="#fff" stroke-width="2.200"/>',
    "imprint": f'<path d="M4 18l12-6 12 6-12 6z" fill="#b4c4d1" {_L}/><ellipse cx="16" cy="18" rx="5" ry="2.500" fill="{_O}" {_L}/>',
    "interference": f'<rect x="4" y="9" width="15" height="15" fill="#b4c4d1" {_L}/><rect x="13" y="5" width="15" height="15" fill="#c8402f" fill-opacity=".6" {_L}/>',
    "fluid": f'<path d="M9 5v22M23 5v22" fill="none" {_L}/><path d="M9 11h14v10H9z" fill="#7fbbe8" {_L}/>',
    "midsurface": f'<path d="M6 9l14-5v20L6 29z" fill="#dfe8ef" {_L}/><path d="M10 9l14-5v20l-14 5z" fill="{_O}" fill-opacity=".7" {_L}/>',
    "decompose": f'<path d="M5 3h16v5H5z" fill="{_O}" {_L}/><path d="M11 11h5v10h-5z" fill="#b4c4d1" {_L}/><path d="M5 24h16v5H5z" fill="{_O}" {_L}/><path d="M27 12V4M24 7l3-3 3 3M27 20v8M24 25l3 3 3-3" {_B}/>',
    "beams": f'<path d="M4 22l6-3v7l-6 3zM10 12l14-7v7l-14 7z" fill="#dfe8ef" stroke="none"/><path d="M4 12l14-8 10 3-14 8zM14 15v13l14-8V7z" fill="#dfe8ef" {_L}/><path d="M9 20L27 10" stroke="{_O}" stroke-width="3" stroke-linecap="round"/><circle cx="9" cy="20" r="3" fill="{_O}" {_L}/><circle cx="26" cy="11" r="3" fill="{_O}" {_L}/>',
    "sections": f'<path d="M7 5h18v5h-6.500v12H25v5H7v-5h6.500V10H7z" fill="#b4c4d1" {_L}/>',
    "side_top": f'<path d="M4 9h24M4 23h24" fill="none" {_L}/><path d="M4 9h24v14H4z" fill="#dfe8ef"/><path d="M4 9h24" stroke="#12a9b5" stroke-width="4"/>',
    "side_middle": f'<path d="M4 9h24M4 23h24" fill="none" {_L}/><path d="M4 9h24v14H4z" fill="#dfe8ef"/><path d="M4 16h24" stroke="#e07b00" stroke-width="4"/>',
    "side_bottom": f'<path d="M4 9h24M4 23h24" fill="none" {_L}/><path d="M4 9h24v14H4z" fill="#dfe8ef"/><path d="M4 23h24" stroke="#2e9a55" stroke-width="4"/>',
    # --- filtri di selezione, guide e albero
    "smart": f'{_cube(14, 18, 11, top=_O)}<path d="M20 4l8 7-4 .5 2 4-2 1-2-4-3 2z" fill="#fff" {_L}/>',
    "body": _cube(16, 16, 13, "#f8bd74", "#f0a040", "#d98a2b"),
    "face": _cube(16, 16, 13, top=_O),
    "edge": _cube(16, 16, 13) + '<path d="M16 16v13" stroke="#e07b00" stroke-width="4" stroke-linecap="round"/>',
    "vertex": _cube(16, 16, 13) + '<circle cx="16" cy="16" r="4.500" fill="#e07b00"/>',
    "component": _cube(10, 20, 8) + _cube(21, 12, 8, "#f8e3b8", "#ecc87f", "#d8ae5c"),
    "group": f'<path d="M4 8h8l3 3h13v16H4z" fill="#cfe3f4" {_L}/><path d="M12 19l3 3 6-6" {_B}/>',
    "round": f'<path d="M5 27V17C5 10 10 5 17 5h10" {_B}/><path d="M5 17V5h12" fill="none" stroke="{_O}" stroke-width="1.800" stroke-dasharray="3 2"/>',
    "chamfer": f'<path d="M5 27V16L16 5h11" {_B}/><path d="M5 16V5h11" fill="none" stroke="{_O}" stroke-width="1.800" stroke-dasharray="3 2"/>',
    "apply": '<path d="M6 17l7 8L27 7" fill="none" stroke="#2e9a55" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
}
SVG["refresh"] = f'<path d="M26 16a10 10 0 1 1-3-7M24 3v7h-7" {_B}/>'
SVG["app"] = _cube(16, 16, 14, "#7fbbe8", "#1f6fb2", "#17527f")


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """Icona con il nome dato, a più risoluzioni per gli schermi ad alta densità.

    Un nome sconosciuto solleva KeyError: meglio accorgersene all'avvio che
    avere un pulsante senza icona. Richiede una QApplication già creata.
    """
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{SVG[name]}</svg>'
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    out = QIcon()
    for size in (16, 24, 32, 48, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p, QRectF(0, 0, size, size))
        p.end()
        out.addPixmap(pm)
        # Versione disattivata sbiadita, per i comandi segnaposto.
        dim = QPixmap(size, size)
        dim.fill(Qt.transparent)
        p = QPainter(dim)
        p.setOpacity(0.38)
        p.drawPixmap(0, 0, pm)
        p.end()
        out.addPixmap(dim, QIcon.Disabled)
    return out
