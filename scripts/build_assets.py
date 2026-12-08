#!/usr/bin/env python3
"""Build the static SVG assets for the profile README (light + dark).

Run locally when copy or layout changes; the output is committed. CI does
not run this file. All text is converted to outlines so the SVGs render
the same everywhere (GitHub serves README images as <img>, so web fonts
and system fonts cannot be relied on).

Needs fonttools and two OFL fonts from github.com/google/fonts:
  ofl/archivo/Archivo[wdth,wght].ttf
  ofl/jetbrainsmono/JetBrainsMono[wght].ttf

  pip install fonttools
  python scripts/build_assets.py --fonts path/to/font/dir

Also writes scripts/glyphs.json: the outlines profile_card.py (stdlib only,
runs in CI) needs to set its numbers and labels.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

INK = "#111111"
PAPER = "#FFF8EB"
YELLOW = "#FFD60A"
LIME = "#C6FF4D"
PINK = "#FF4D8D"

# Same chrome as banner.svg / profile-card.svg.
THEMES = {
    "light": {"bg": PAPER, "line": INK, "shadow": "#d0d7de", "text": INK, "muted": "#57606a"},
    "dark": {"bg": "#0d1117", "line": "#e6edf3", "shadow": "#000000", "text": "#e6edf3", "muted": "#8b949e"},
}

W = 1200


# ---------------------------------------------------------------- fonts ----

class Face:
    def __init__(self, path: Path, axes: dict[str, float]):
        font = TTFont(path)
        self.font = instantiateVariableFont(font, axes)
        self.upm = self.font["head"].unitsPerEm
        self.cmap = self.font.getBestCmap()
        self.glyphs = self.font.getGlyphSet()
        self.hmtx = self.font["hmtx"]
        self.kern = self._kern_pairs()

    def _kern_pairs(self) -> dict[tuple[str, str], int]:
        # Format-1 pair positioning only; good enough for display caps.
        pairs: dict[tuple[str, str], int] = {}
        if "GPOS" not in self.font:
            return pairs
        for lookup in self.font["GPOS"].table.LookupList.Lookup:
            if lookup.LookupType != 2:
                continue
            for st in lookup.SubTable:
                if getattr(st, "Format", None) != 1:
                    continue
                cov = st.Coverage.glyphs
                for i, ps in enumerate(st.PairSet):
                    for rec in ps.PairValueRecord:
                        v = getattr(rec.Value1, "XAdvance", 0) if rec.Value1 else 0
                        if v:
                            pairs.setdefault((cov[i], rec.SecondGlyph), v)
        return pairs

    def gname(self, ch: str) -> str:
        return self.cmap.get(ord(ch), ".notdef")

    def glyph_d(self, ch: str, size: float) -> tuple[str, float]:
        """Outline of one char at origin (baseline y=0), and its advance."""
        g = self.gname(ch)
        s = size / self.upm
        pen = SVGPathPen(self.glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
        self.glyphs[g].draw(TransformPen(pen, (s, 0, 0, -s, 0, 0)))
        return pen.getCommands(), self.hmtx[g][0] * s

    def width(self, text: str, size: float, track: float = 0) -> float:
        s = size / self.upm
        w = 0.0
        prev = None
        for ch in text:
            g = self.gname(ch)
            if prev:
                w += self.kern.get((prev, g), 0) * s
            w += self.hmtx[g][0] * s + track
            prev = g
        return w - track if text else 0

    def text(self, text: str, x: float, y: float, size: float, fill: str, track: float = 0) -> str:
        """Text as one <path>, baseline at y."""
        s = size / self.upm
        out = []
        cx = x
        prev = None
        for ch in text:
            g = self.gname(ch)
            if prev:
                cx += self.kern.get((prev, g), 0) * s
            pen = SVGPathPen(self.glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
            self.glyphs[g].draw(TransformPen(pen, (s, 0, 0, -s, cx, y)))
            d = pen.getCommands()
            if d:
                out.append(d)
            cx += self.hmtx[g][0] * s + track
            prev = g
        return f'<path fill="{fill}" d="{"".join(out)}"/>'


# -------------------------------------------------------------- helpers ----

def svg(w: int, h: int, title: str, body: list[str]) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">\n'
        f"  <title>{escape(title)}</title>\n  "
        + "\n  ".join(body)
        + "\n</svg>\n"
    )


def box(x, y, w, h, fill, stroke, sw=4, shadow=None, off=6) -> list[str]:
    out = []
    if shadow:
        out.append(f'<rect x="{x + off:g}" y="{y + off:g}" width="{w:g}" height="{h:g}" fill="{shadow}"/>')
    out.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    return out


def arrow_ne(x, y, size, color, sw=4) -> str:
    """↗ drawn as strokes; (x, y) is the bottom-left."""
    return (
        f'<path d="M{x:g} {y:g} L{x + size:g} {y - size:g} M{x + size * 0.3:g} {y - size:g} '
        f'H{x + size:g} V{y - size * 0.7:g}" fill="none" stroke="{color}" stroke-width="{sw}" '
        'stroke-linecap="square"/>'
    )


# ------------------------------------------------------------- sections ----

def section_header(num: str, label: str, accent: str, t: dict, D: Face, M: Face) -> str:
    h = 96
    body = []
    # accent square (projects carry the numbers, so headers don't)
    body += box(8, 22, 56, 56, accent, INK, 4, t["shadow"], 6)
    # label
    body.append(D.text(label, 96, 68, 46, t["text"], track=1))
    lw = D.width(label, 46, track=1)
    # rule to the right edge
    rx = 96 + lw + 28
    body.append(f'<rect x="{rx:g}" y="46" width="{W - 8 - rx:g}" height="6" fill="{t["line"]}"/>')
    return svg(W, h, label.title(), body)


STACK = [
    ("FRONTEND", YELLOW, ["TypeScript", "React", "Next.js", "Tailwind", "Three.js", "R3F", "GSAP"]),
    ("BACKEND", LIME, ["Node.js", "Python", "C#", "Java", "SQL", "REST", "Webhooks"]),
    ("AUTOMATION", PINK, ["n8n", "Apify", "Telegram bots"]),
    ("AI", YELLOW, ["Claude Code", "Gemini API", "Multi-agent"]),
    ("SHIPPING", PAPER, ["Vercel", "Netlify", "Cloudflare", "Git"]),
]


def stack_card(t: dict, D: Face, M: Face) -> str:
    row_h, top, pad = 74, 36, 36
    h = top + len(STACK) * row_h + 26 + 24
    body = box(12, 12, 1156, h - 40, t["bg"], t["line"], 8, t["shadow"], 16)
    label_x = 12 + pad
    chips_x = 300
    chip_h, chip_pad, gap, size = 48, 15, 12, 20
    for i, (label, color, items) in enumerate(STACK):
        y = top + 12 + i * row_h
        # label with color tab
        body += box(label_x, y + 12, 24, 24, color, t["line"] if color == PAPER else INK, 3)
        body.append(M.text(label, label_x + 40, y + 33, 22, t["text"], track=1))
        x = chips_x
        for it in items:
            tw = M.width(it, size)
            cw = tw + chip_pad * 2
            body += box(x, y, cw, chip_h, PAPER, INK, 3, t["shadow"], 4)
            body.append(M.text(it, x + chip_pad, y + 31, size, INK))
            x += cw + gap
        assert x - gap <= 1168 - pad, f"row {label} overflows: {x}"
        if i < len(STACK) - 1:
            ly = y + chip_h + (row_h - chip_h) / 2 + 2
            body.append(f'<rect x="{label_x}" y="{ly:g}" width="{1168 - pad - label_x - 8:g}" height="2" fill="{t["muted"]}" opacity="0.35"/>')
    title = "Stack: " + "; ".join(f"{l.title()}: {', '.join(it)}" for l, _, it in STACK)
    return svg(W, h, title, body)


PROJECTS = [
    {
        "slug": "rajwood",
        "num": "01",
        "title": "Rajwood",
        "desc": "One-page site for custom pergolas and timber structures.",
        "tags": ["React", "Vite", "GSAP"],
        "status": "SOON",
        "accent": YELLOW,
    },
    {
        "slug": "dlabanec",
        "num": "02",
        "title": "Jídelna Dlabanec",
        "desc": "Lunch delivery with online ordering and payment matching.",
        "tags": ["HTML", "JS", "Netlify Functions"],
        "status": "LIVE",
        "accent": LIME,
    },
    {
        "slug": "foodtrucky",
        "num": "03",
        "title": "Food-trailer configurator",
        "desc": "Interactive 3D configurator for custom food trailers.",
        "tags": ["Next.js", "Three.js", "R3F", "GSAP"],
        "status": "SOON",
        "accent": PINK,
    },
]


def project_card(p: dict, t: dict, D: Face, M: Face) -> str:
    h = 236
    body = box(12, 12, 1156, 188, t["bg"], t["line"], 8, t["shadow"], 16)
    # index block
    body += box(12, 12, 150, 188, p["accent"], t["line"], 8)
    nw = D.width(p["num"], 72)
    body.append(D.text(p["num"], 12 + (150 - nw) / 2, 134, 72, INK))
    x0 = 200
    body.append(D.text(p["title"], x0, 84, 44, t["text"]))
    body.append(M.text(p["desc"], x0, 122, 22, t["muted"]))
    # tags
    x = x0
    for tag in p["tags"]:
        tw = M.width(tag.upper(), 18, track=1)
        body += box(x, 142, tw + 24, 36, "none", t["line"], 2)
        body.append(M.text(tag.upper(), x + 12, 166, 18, t["text"], track=1))
        x += tw + 24 + 10
    # status + arrow, top right
    live = p["status"] == "LIVE"
    st = p["status"]
    sw_ = M.width(st, 18, track=2) + 28
    sx = 1168 - 40 - sw_ - 64
    body += box(sx, 44, sw_, 38, LIME if live else PAPER, INK, 3)
    if live:
        body.append(f'<circle cx="{sx - 18:g}" cy="63" r="7" fill="{LIME}" stroke="{INK}" stroke-width="2"/>')
    body.append(M.text(st, sx + 14, 70, 18, INK, track=2))
    body += box(1168 - 40 - 46, 40, 46, 46, p["accent"], INK, 3)
    body.append(arrow_ne(1168 - 40 - 46 + 13, 40 + 33, 20, INK, 4))
    title = f"{p['num']} {p['title']} ({'live' if live else 'coming soon'}): {p['desc']} Built with {', '.join(p['tags'])}."
    return svg(W, h, title, body)


CONTACTS = [
    ("email", "EMAIL", YELLOW),
    ("website", "WEBSITE", LIME),
    ("linkedin", "LINKEDIN", PINK),
]


def contact_button(label: str, color: str, t: dict, D: Face, M: Face) -> str:
    w, h = 380, 110
    body = box(8, 8, w - 30, h - 30, color, INK, 5, t["shadow"], 10)
    body.append(D.text(label, 32, 62, 30, INK, track=1))
    body.append(arrow_ne(w - 30 - 30, 62, 22, INK, 5))
    return svg(w, h, label.title(), body)


# ------------------------------------------------------------ glyph atlas --

ATLAS_CHARS = {
    "display": "0123456789,+ ",
    "mono": "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ·/-",
}


def glyph_atlas(D: Face, M: Face) -> dict:
    out = {"unitsPerEm": 1000, "faces": {}}
    for key, face in (("display", D), ("mono", M)):
        chars = {}
        for ch in ATLAS_CHARS[key]:
            d, adv = face.glyph_d(ch, 1000)
            chars[ch] = {"d": d, "adv": round(adv, 1)}
        out["faces"][key] = chars
    return out


# ------------------------------------------------------------------ main ----

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", required=True, type=Path)
    a = ap.parse_args()
    archivo = next(a.fonts.glob("Archivo*.ttf"))
    mono = next(a.fonts.glob("JetBrainsMono*.ttf"))
    D = Face(archivo, {"wght": 850, "wdth": 110})
    M = Face(mono, {"wght": 700})

    ASSETS.mkdir(exist_ok=True)
    headers = [("01", "STACK", YELLOW), ("02", "SELECTED WORK", LIME), ("03", "ON GITHUB", PINK), ("04", "CONTACT", YELLOW)]
    for theme, t in THEMES.items():
        sfx = "" if theme == "light" else "-dark"
        for num, label, accent in headers:
            slug = label.lower().replace(" ", "-")
            (ASSETS / f"h-{slug}{sfx}.svg").write_text(section_header(num, label, accent, t, D, M), encoding="utf-8")
        (ASSETS / f"stack{sfx}.svg").write_text(stack_card(t, D, M), encoding="utf-8")
        for p in PROJECTS:
            (ASSETS / f"project-{p['slug']}{sfx}.svg").write_text(project_card(p, t, D, M), encoding="utf-8")
        for slug, label, color in CONTACTS:
            (ASSETS / f"contact-{slug}{sfx}.svg").write_text(contact_button(label, color, t, D, M), encoding="utf-8")

    (ROOT / "scripts" / "glyphs.json").write_text(json.dumps(glyph_atlas(D, M), ensure_ascii=False), encoding="utf-8")
    print("assets written to", ASSETS)


if __name__ == "__main__":
    main()
