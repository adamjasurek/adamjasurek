#!/usr/bin/env python3
"""Generate neo-brutalist GitHub profile cards (profile-card.svg and profile-card-dark.svg).

Dependency-free: Python 3 standard library only. Designed to run in
GitHub Actions (ubuntu-latest) or locally.

Usage:
  METRICS_TOKEN=... python3 scripts/profile_card.py
  python3 scripts/profile_card.py --mock scripts/testdata/mock_profile.json
  python3 scripts/profile_card.py --self-test

Commit counting
---------------
The commit total is the sum of
``contributionsCollection.totalCommitContributions`` over contiguous
calendar-year windows from the account ``createdAt`` to now:

  * first window: createdAt .. Dec 31 of that year (UTC)
  * middle windows: Jan 1 .. Dec 31 of each full year
  * last window: Jan 1 of this year .. now

Each window is at most one year, which is GitHub's GraphQL limit.
``totalCommitContributions`` is GitHub's own "commits" figure. When
METRICS_TOKEN has the ``repo`` scope and can see the user's private
repos, this includes private-repo commits.

We do *not* add ``restrictedContributionsCount``. That field mixes
commits with pull requests, issues, and reviews, so including it
would overstate "commits". If a window reports a non-zero restricted
count (the token could not see a private breakdown), those hidden
contributions are omitted from the total and a warning is printed.

The SVG never lists repository names — only aggregate counts
(year joined, repos, and commits). Text is drawn from the outline atlas
in scripts/glyphs.json (written by build_assets.py), so this script stays
stdlib-only and the card renders identically everywhere. The contribution calendar is
left to GitHub's native profile graph, so this card does not fetch or
draw one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

LOGIN_DEFAULT = "adamjasurek"
GRAPHQL_URL = "https://api.github.com/graphql"
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
DEFAULT_OUT = ROOT / "profile-card.svg"
GLYPHS_FILE = SCRIPT_DIR / "glyphs.json"

# Palette (matches the profile banner) — used for name plate and stat tiles
PAPER = "#FFF8EB"
INK = "#111111"
YELLOW = "#FFD60A"
LIME = "#C6FF4D"
PINK = "#FF4D8D"

# Card chrome per theme. Shadows match the page: light grey on light,
# near-black on dark. Inner block shadows use the same color.
THEMES = {
    "light": {
        "card_fill": "#FFF8EB",
        "card_stroke": "#111111",
        "card_shadow": "#d0d7de",
    },
    "dark": {
        "card_fill": "#0d1117",
        "card_stroke": "#e6edf3",
        "card_shadow": "#000000",
    },
}

# ---------------------------------------------------------------------------
# Time windows and copy
# ---------------------------------------------------------------------------

def parse_iso(ts: str) -> datetime:
    ts = ts.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(ts).astimezone(timezone.utc)


def year_windows(created: datetime, now: datetime) -> list[tuple[datetime, datetime]]:
    """Contiguous UTC windows of at most one year from created..now."""
    if now < created:
        raise ValueError("now is before createdAt")
    windows: list[tuple[datetime, datetime]] = []
    start = created
    while start < now:
        end_of_year = datetime(start.year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        end = min(end_of_year, now)
        windows.append((start, end))
        if end >= now:
            break
        start = datetime(start.year + 1, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    return windows


def years_ago_phrase(created: datetime, now: datetime) -> str:
    years = now.year - created.year - (
        (now.month, now.day) < (created.month, created.day)
    )
    if years >= 2:
        return f"Joined GitHub {years} years ago"
    if years == 1:
        return "Joined GitHub 1 year ago"
    months = (now.year - created.year) * 12 + now.month - created.month
    if now.day < created.day:
        months -= 1
    if months <= 0:
        return "Joined GitHub this month"
    if months == 1:
        return "Joined GitHub 1 month ago"
    return f"Joined GitHub {months} months ago"


def format_int(n: int) -> str:
    return f"{n:,}"


def sum_commits(windows: list[dict[str, Any]]) -> tuple[int, int]:
    """Return (commit_total, restricted_total). Commits do not include restricted."""
    commits = 0
    restricted = 0
    for w in windows:
        commits += int(w.get("totalCommitContributions") or 0)
        restricted += int(w.get("restrictedContributionsCount") or 0)
    return commits, restricted


# ---------------------------------------------------------------------------
# GitHub GraphQL
# ---------------------------------------------------------------------------

def _graphql(token: str, query: str, variables: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=body,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "adamjasurek-profile-card",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"GitHub GraphQL HTTP {exc.code}: {detail[:500]}") from exc
    if payload.get("errors"):
        raise SystemExit(f"GitHub GraphQL errors: {payload['errors']}")
    return payload["data"]


def fetch_profile(token: str, login: str, now: datetime) -> dict[str, Any]:
    data = _graphql(
        token,
        """
        query($login: String!) {
          user(login: $login) {
            createdAt
            repositories(ownerAffiliations: OWNER) { totalCount }
          }
        }
        """,
        {"login": login},
    )
    user = data["user"]
    if not user:
        raise SystemExit(f"GitHub user {login!r} not found")
    created = parse_iso(user["createdAt"])
    windows = year_windows(created, now)

    alias_parts = []
    variables: dict[str, Any] = {"login": login}
    for i, (start, end) in enumerate(windows):
        alias_parts.append(
            f"c{i}: contributionsCollection(from: $from{i}, to: $to{i})"
            " { totalCommitContributions restrictedContributionsCount }"
        )
        variables[f"from{i}"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        variables[f"to{i}"] = end.strftime("%Y-%m-%dT%H:%M:%SZ")
    var_decl = ", ".join(
        ["$login: String!"]
        + [f"$from{i}: DateTime!, $to{i}: DateTime!" for i in range(len(windows))]
    )
    year_data = _graphql(
        token,
        f"query({var_decl}) {{ user(login: $login) {{ {' '.join(alias_parts)} }} }}",
        variables,
    )
    commit_years = []
    for i, (start, end) in enumerate(windows):
        block = year_data["user"][f"c{i}"]
        commit_years.append(
            {
                "from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "totalCommitContributions": block["totalCommitContributions"],
                "restrictedContributionsCount": block["restrictedContributionsCount"],
            }
        )

    return {
        "login": login,
        "createdAt": user["createdAt"],
        "repositoryCount": int(user["repositories"]["totalCount"]),
        "commitYears": commit_years,
    }


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def load_glyphs() -> dict[str, Any]:
    return json.loads(GLYPHS_FILE.read_text(encoding="utf-8"))


def set_text(glyphs: dict[str, Any], face: str, text: str, x: float, y: float,
             size: float, fill: str, track: float = 0.0) -> tuple[str, float]:
    """Lay out text from the outline atlas (built by build_assets.py).

    Returns an SVG <g> with one path per glyph (baseline at y) and the width.
    """
    chars = glyphs["faces"][face]
    upm = glyphs["unitsPerEm"]
    s = size / upm
    parts: list[str] = []
    cx = 0.0
    for ch in text:
        g = chars.get(ch) or chars[" "]
        if g["d"]:
            parts.append(f'<path transform="translate({cx:.1f} 0)" d="{g["d"]}"/>')
        cx += g["adv"] + track / s
    width = cx * s - (track if text else 0)
    group = (
        f'<g fill="{fill}" transform="translate({x:.2f} {y:.2f}) scale({s:.5f})">'
        + "".join(parts) + "</g>"
    )
    return group, width


def set_rolling(glyphs: dict[str, Any], text: str, x: float, y: float, size: float,
                fill: str, uid: str, delay: float = 0.0) -> str:
    """Display-face number whose digits roll up to their value (odometer).

    Pure CSS animation, so it plays inside a README <img>. Each digit column
    stacks the digits it rolls through *above* the final one, so with no
    animation (or prefers-reduced-motion) the resting state is the real value.
    """
    chars = glyphs["faces"]["display"]
    s = size / glyphs["unitsPerEm"]
    line = size * 1.15
    width = sum(chars.get(ch, chars[" "])["adv"] for ch in text) * s
    top, bottom = y - size * 0.8, y + size * 0.16
    out = [
        f'<clipPath id="{uid}"><rect x="{x - 4:.1f}" y="{top:.1f}" '
        f'width="{width + 8:.1f}" height="{bottom - top:.1f}"/></clipPath>',
        f'<g clip-path="url(#{uid})" fill="{fill}">',
    ]
    digits = [ch for ch in text if ch.isdigit()]
    cx = x
    seen = 0
    for ch in text:
        g = chars.get(ch, chars[" "])
        adv = g["adv"] * s
        if not ch.isdigit():
            if g["d"]:
                out.append(f'<path transform="translate({cx:.1f} {y:.1f}) scale({s:.5f})" d="{g["d"]}"/>')
            cx += adv
            continue
        from_right = len(digits) - 1 - seen
        seen += 1
        cycles = {0: 2, 1: 1}.get(from_right, 0)
        target = int(ch)
        seq = [str(d % 10) for d in range(0, cycles * 10 + target + 1)]
        steps = len(seq) - 1
        out.append(
            f'<g class="roll" style="--from:{steps * line:.1f}px;animation-delay:{delay:.2f}s">'
        )
        for k, dch in enumerate(seq):
            dy = y - (steps - k) * line
            dx = cx + (adv - chars[dch]["adv"] * s) / 2
            out.append(f'<use href="#d{dch}" transform="translate({dx:.1f} {dy:.1f}) scale({s:.5f})"/>')
        out.append("</g>")
        cx += adv
    out.append("</g>")
    return "".join(out)


def render_svg(profile: dict[str, Any], now: datetime, theme: str = "light") -> str:
    glyphs = load_glyphs()

    created = parse_iso(profile["createdAt"])
    repos = int(profile["repositoryCount"])
    commits, restricted = sum_commits(profile.get("commitYears") or [])
    if "commitTotal" in profile and not profile.get("commitYears"):
        commits = int(profile["commitTotal"])
    joined = years_ago_phrase(created, now)

    if theme not in THEMES:
        raise ValueError(f"unknown theme: {theme!r}")
    pal = THEMES[theme]

    # One card, three stat tiles. The name lives in the banner, not here.
    vw, vh = 1200, 236
    card_x, card_y, card_w, card_h = 12, 12, 1156, 188
    shadow = 16
    pad = 36
    gap = 20
    tile_y, tile_h = card_y + 34, 120
    tile_w = (card_w - 2 * pad - 2 * gap) / 3

    tiles = [
        (YELLOW, "ON GITHUB SINCE", str(created.year)),
        (LIME, "REPOSITORIES", format_int(repos)),
        (PINK, "COMMITS", format_int(commits)),
    ]

    parts: list[str] = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    title = "Adam Jašúrek on GitHub"
    desc = (
        f"On GitHub since {created.year}. {format_int(repos)} repositories. "
        f"{format_int(commits)} commits."
    )
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{vw}" height="{vh}" '
        f'viewBox="0 0 {vw} {vh}" role="img" aria-label="{escape(desc)}">'
    )
    parts.append(f"  <title>{escape(title)}</title>")
    parts.append(f"  <desc>{escape(desc)}</desc>")
    digit_defs = "".join(
        f'<path id="d{d}" d="{glyphs["faces"]["display"][str(d)]["d"]}"/>' for d in range(10)
    )
    parts.append(f"  <defs>{digit_defs}</defs>")
    parts.append(
        "  <style>"
        # Roll for ~1.8s, hold the real value, repeat: an <img> can't start
        # on scroll, so a one-shot roll is over before anyone reaches the card.
        "@keyframes roll{0%{transform:translateY(var(--from))}"
        "26%,100%{transform:translateY(0)}}"
        ".roll{animation:roll 7s cubic-bezier(.16,.84,.24,1) infinite both}"
        "@media (prefers-reduced-motion:reduce){.roll{animation:none}}"
        "</style>"
    )
    parts.append(
        f'  <rect x="{card_x + shadow}" y="{card_y + shadow}" '
        f'width="{card_w}" height="{card_h}" fill="{pal["card_shadow"]}"/>'
    )
    parts.append(
        f'  <rect x="{card_x}" y="{card_y}" width="{card_w}" height="{card_h}" '
        f'fill="{pal["card_fill"]}" stroke="{pal["card_stroke"]}" stroke-width="8"/>'
    )

    for i, (color, caption, value) in enumerate(tiles):
        tx = card_x + pad + i * (tile_w + gap)
        parts.append(
            f'  <rect x="{tx + 6:.2f}" y="{tile_y + 6}" width="{tile_w:.2f}" '
            f'height="{tile_h}" fill="{pal["card_shadow"]}"/>'
        )
        parts.append(
            f'  <rect x="{tx:.2f}" y="{tile_y}" width="{tile_w:.2f}" height="{tile_h}" '
            f'fill="{color}" stroke="{INK}" stroke-width="4"/>'
        )
        label, _ = set_text(glyphs, "mono", caption, tx + 20, tile_y + 34, 18, INK, track=1.5)
        number = set_rolling(glyphs, value, tx + 18, tile_y + 98, 58, INK, f"n{i}", delay=4.0 + 0.15 * i)
        parts.append("  " + label)
        parts.append("  " + number)

    parts.append("</svg>")
    _ = (restricted, joined)  # reported via build() meta, kept out of the SVG
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# CLI, mock, tests
# ---------------------------------------------------------------------------

def load_mock(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build(profile: dict[str, Any], now: datetime | None = None, theme: str = "light") -> tuple[str, dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    commits, restricted = sum_commits(profile.get("commitYears") or [])
    if "commitTotal" in profile and not profile.get("commitYears"):
        commits = int(profile["commitTotal"])
    meta = {
        "createdAt": profile["createdAt"],
        "repos": int(profile["repositoryCount"]),
        "commits": commits,
        "restricted": restricted,
        "joined": years_ago_phrase(parse_iso(profile["createdAt"]), now),
    }
    return render_svg(profile, now, theme=theme), meta


def self_test() -> None:
    created = parse_iso("2024-05-07T10:34:37Z")
    now = parse_iso("2026-11-24T10:00:00Z")
    wins = year_windows(created, now)
    assert len(wins) == 3, wins
    assert wins[0][0] == created
    assert wins[0][1].year == 2024 and wins[0][1].month == 12
    assert wins[1][0] == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert wins[1][1].year == 2025 and wins[1][1].month == 12
    assert wins[2][0] == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert wins[2][1] == now
    for i in range(len(wins) - 1):
        assert wins[i][1] < wins[i + 1][0]
    assert years_ago_phrase(created, now) == "Joined GitHub 2 years ago"
    assert years_ago_phrase(parse_iso("2025-11-24T00:00:00Z"), now) == "Joined GitHub 1 year ago"
    assert years_ago_phrase(parse_iso("2026-09-24T00:00:00Z"), now) == "Joined GitHub 2 months ago"

    commits, restricted = sum_commits(
        [
            {"totalCommitContributions": 100, "restrictedContributionsCount": 50},
            {"totalCommitContributions": 200, "restrictedContributionsCount": 7},
        ]
    )
    assert commits == 300, "restricted counts must not be added to commits"
    assert restricted == 57

    fixture_path = SCRIPT_DIR / "testdata" / "mock_profile.json"
    profile = load_mock(fixture_path)
    light, meta = build(profile, now=now, theme="light")
    dark, meta_d = build(profile, now=now, theme="dark")
    assert meta == meta_d
    assert meta["repos"] == 30
    assert meta["commits"] == 2155
    assert meta["restricted"] == 0
    assert "2 years ago" in meta["joined"]
    assert "days" not in meta
    for svg in (light, dark):
        assert "On GitHub since 2024. 30 repositories. 2,155 commits." in svg
        assert YELLOW in svg and LIME in svg and PINK in svg
        assert "<script" not in svg and "<text" not in svg
        assert svg.count('class="roll"') == 4 + 2 + 4  # 2024, 30, 2155
        assert "prefers-reduced-motion" in svg
        assert 'viewBox="0 0 1200 236"' in svg
        for banned in ("rajwood", "arealmorkov", "dlabanec", "foodtrucky", "plzenskydvur"):
            assert banned.lower() not in svg.lower()
    assert THEMES["light"]["card_fill"] in light
    assert THEMES["dark"]["card_fill"] in dark
    assert THEMES["dark"]["card_shadow"] not in light
    # outer card + 3 tiles
    assert light.count(THEMES["light"]["card_shadow"]) == 4
    assert dark.count('fill="#000000"') == 4
    print("self-test ok:", meta)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a neo-brutalist GitHub profile card SVG."
    )
    parser.add_argument(
        "--mock",
        nargs="?",
        const=str(SCRIPT_DIR / "testdata" / "mock_profile.json"),
        help="Load a mock JSON profile instead of calling the API",
    )
    parser.add_argument("--output", "-o", default=str(DEFAULT_OUT))
    parser.add_argument("--login", default=os.environ.get("GITHUB_LOGIN", LOGIN_DEFAULT))
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--dump-json", help="Write the fetched/mock profile JSON to this path")
    args = parser.parse_args(argv)

    if args.self_test:
        self_test()
        return 0

    now = datetime.now(timezone.utc)
    if args.mock:
        profile = load_mock(Path(args.mock))
        print(f"loaded mock profile from {args.mock}", file=sys.stderr)
    else:
        token = os.environ.get("METRICS_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise SystemExit("Set METRICS_TOKEN (or GITHUB_TOKEN) or pass --mock")
        profile = fetch_profile(token, args.login, now)

    if args.dump_json:
        Path(args.dump_json).write_text(json.dumps(profile, indent=2), encoding="utf-8")

    svg_light, meta = build(profile, now=now, theme="light")
    svg_dark, _ = build(profile, now=now, theme="dark")
    if meta["restricted"]:
        print(
            f"warning: {meta['restricted']} restricted (hidden private) contributions "
            f"were reported and are NOT included in the commit total of {meta['commits']}",
            file=sys.stderr,
        )
    out_light = Path(args.output)
    if out_light.suffix:
        out_dark = out_light.with_name(out_light.stem + "-dark" + out_light.suffix)
    else:
        out_dark = Path(str(out_light) + "-dark")
    out_light.write_text(svg_light, encoding="utf-8")
    out_dark.write_text(svg_dark, encoding="utf-8")
    print(f"wrote {out_light} ({out_light.stat().st_size} bytes)", file=sys.stderr)
    print(f"wrote {out_dark} ({out_dark.stat().st_size} bytes)", file=sys.stderr)
    print(json.dumps(meta, default=str), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
