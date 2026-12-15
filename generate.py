#!/usr/bin/env python3
"""
profile-alive: rebuilds an animated 3D contribution city and a stats panel
for a GitHub profile README. No third-party dependencies.

  python3 generate.py              rebuild assets/*.svg and update README.md
  python3 generate.py --preview    also write preview.html (open it locally)
  python3 generate.py --html f     read the contribution calendar from a saved file
"""
import argparse
import base64
import datetime as dt
import html
import json
import math
import os
import random
import re
import sys
import urllib.request
from collections import deque

USER = os.environ.get("GH_USER", "kritiray41")
ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
W = 960  # shared panel width

LEVEL = {1: "#3aa0c8", 2: "#1fd1b8", 3: "#8f7bff", 4: "#ff5ca8"}
FONT = "'Avenir Next','Segoe UI',Ubuntu,'Helvetica Neue',Arial,sans-serif"


# ----------------------------------------------------------------- helpers
def n(x):
    return ("%.1f" % x).rstrip("0").rstrip(".")


def pts(points):
    return " ".join("%s,%s" % (n(x), n(y)) for x, y in points)


def shade(hexc, f):
    h = hexc.lstrip("#")
    rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c * f))) for c in rgb)


def esc(s):
    return html.escape(str(s), quote=True)


def http_get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "profile-alive", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def short_date(d):
    return "%s %d" % (d.strftime("%b"), d.day)


# -------------------------------------------------------------------- data
def parse_calendar(page):
    tips = {}
    for cid, c in re.findall(r'for="(contribution-day-component-\d+-\d+)"[^>]*>\s*(No|\d+) contributions? on', page):
        tips[cid] = 0 if c == "No" else int(c)
    days = []
    for tag in re.findall(r"<td[^>]*contribution-day-component[^>]*>", page):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if "data-date" not in a:
            continue
        row, col = re.search(r"component-(\d+)-(\d+)", a["id"]).groups()
        level = int(a.get("data-level", 0))
        days.append({
            "date": dt.date.fromisoformat(a["data-date"]),
            "dow": int(row),
            "week": int(col),
            "level": level,
            "count": tips.get(a["id"], level),
        })
    if not days:
        raise RuntimeError("no contribution cells found in the calendar HTML")
    days.sort(key=lambda d: d["date"])
    w0 = min(d["week"] for d in days)
    for d in days:
        d["week"] -= w0
    return days


def fetch_profile(user):
    """Repos, followers, stars. Needs the API; returns None when unavailable."""
    h = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    try:
        u = json.loads(http_get("https://api.github.com/users/" + user, h))
        stars, page = 0, 1
        while page <= 5:
            repos = json.loads(http_get(
                "https://api.github.com/users/%s/repos?per_page=100&page=%d&type=owner" % (user, page), h))
            stars += sum(r.get("stargazers_count", 0) for r in repos if not r.get("fork"))
            if len(repos) < 100:
                break
            page += 1
        return {"repos": u["public_repos"], "followers": u["followers"], "stars": stars}
    except Exception as e:  # rate limit, offline, etc.
        print("profile stats skipped:", e, file=sys.stderr)
        return None


def compute(days):
    total = sum(d["count"] for d in days)
    active = [d for d in days if d["count"] > 0]
    longest, run, run_start, best_range = 0, 0, None, None
    for d in days:
        if d["count"] > 0:
            if run == 0:
                run_start = d["date"]
            run += 1
            if run > longest:
                longest, best_range = run, (run_start, d["date"])
        else:
            run = 0
    i = len(days) - 1
    if days[i]["count"] == 0:  # today may still be in progress
        i -= 1
    current = 0
    while i >= 0 and days[i]["count"] > 0:
        current += 1
        i -= 1
    best = max(days, key=lambda d: d["count"])
    weeks = max(d["week"] for d in days) + 1
    weekly = [0] * weeks
    for d in days:
        weekly[d["week"]] += d["count"]
    return {
        "total": total,
        "active": len(active),
        "empty": len(days) - len(active),
        "longest": longest,
        "longest_range": best_range,
        "current": current,
        "best": best,
        "weeks": weeks,
        "weekly": weekly,
        "avg": (total / len(active)) if active else 0,
    }


# -------------------------------------------------------------- fish route
def fish_route(empty):
    """Walk over empty days only, nearest uneaten one first. Returns [(cell, jumped)]."""
    if not empty:
        return []
    cur = min(empty)
    eaten = {cur}
    route = [(cur, False)]
    nbrs = [(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1) if (a, b) != (0, 0)]
    while len(eaten) < len(empty):
        prev, q, target = {cur: None}, deque([cur]), None
        while q:
            c = q.popleft()
            if c not in eaten:
                target = c
                break
            for da, db in nbrs:
                m = (c[0] + da, c[1] + db)
                if m in empty and m not in prev:
                    prev[m] = c
                    q.append(m)
        if target:
            chain, c = [], target
            while c != cur:
                chain.append(c)
                c = prev[c]
            route += [(c, False) for c in reversed(chain)]
            eaten.add(target)
            cur = target
        else:  # cut off by busy days: the fish hops to the nearest pond
            tgt = min((c for c in empty if c not in eaten),
                      key=lambda c: (c[0] - cur[0]) ** 2 + (c[1] - cur[1]) ** 2)
            route.append((tgt, True))
            eaten.add(tgt)
            cur = tgt
    return route


# -------------------------------------------------------------------- city
def panel_defs(prefix):
    return f"""
  <linearGradient id="{prefix}bg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#070b1c"/><stop offset=".55" stop-color="#15103b"/><stop offset="1" stop-color="#08243a"/>
  </linearGradient>
  <radialGradient id="{prefix}g1" cx=".86" cy=".12" r=".6">
    <stop offset="0" stop-color="#1fd1b8" stop-opacity=".30"/><stop offset="1" stop-color="#1fd1b8" stop-opacity="0"/>
  </radialGradient>
  <radialGradient id="{prefix}g2" cx=".08" cy=".95" r=".55">
    <stop offset="0" stop-color="#ff5ca8" stop-opacity=".24"/><stop offset="1" stop-color="#ff5ca8" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="{prefix}ln" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#1fd1b8" stop-opacity=".6"/><stop offset=".5" stop-color="#8f7bff" stop-opacity=".35"/>
    <stop offset="1" stop-color="#ff5ca8" stop-opacity=".55"/>
  </linearGradient>"""


def panel_frame(prefix, h):
    return f"""
  <rect width="{W}" height="{h}" rx="20" fill="url(#{prefix}bg)"/>
  <rect width="{W}" height="{h}" rx="20" fill="url(#{prefix}g1)"/>
  <rect width="{W}" height="{h}" rx="20" fill="url(#{prefix}g2)"/>"""


def build_city(days, st, updated):
    N = st["weeks"]
    UX, UY, VX, VY = 16.0, -2.2, -7.5, 8.5
    MAXH, SC, TILE, THK = 64.0, 0.74, 0.94, 8.0
    corners = [(-.5, -.5), (N - .5, -.5), (-.5, 6.5), (N - .5, 6.5)]
    minx = min(i * UX + j * VX for i, j in corners)
    maxx = max(i * UX + j * VX for i, j in corners)
    ox = (W - (maxx - minx)) / 2 - minx
    oy = 44 + MAXH + (N - 1) * (-UY) + 4
    H = round(oy + (-.5) * UY + 6.5 * VY + THK + 50)

    def P(i, j):
        return (ox + i * UX + j * VX, oy + i * UY + j * VY)

    def quad(c, s, h=0.0):
        cx, cy = c
        hu = (UX * s / 2, UY * s / 2)
        hv = (VX * s / 2, VY * s / 2)
        A = (cx - hu[0] - hv[0], cy - hu[1] - hv[1] - h)
        B = (cx + hu[0] - hv[0], cy + hu[1] - hv[1] - h)
        C = (cx + hu[0] + hv[0], cy + hu[1] + hv[1] - h)
        D = (cx - hu[0] + hv[0], cy - hu[1] + hv[1] - h)
        return A, B, C, D

    rnd = random.Random(41)
    cell = {(d["week"], d["dow"]): d for d in days}
    maxc = max(1, max(d["count"] for d in days))
    empty = {k for k, d in cell.items() if d["count"] == 0}

    # fish timeline
    route = fish_route(empty)
    path, cum, tmap = [], [0.0], {}
    if route:
        p0 = P(*route[0][0])
        path.append("M%s %s" % (n(p0[0]), n(p0[1])))
        prev = p0
        tmap[route[0][0]] = 0.0
        for k in range(1, len(route)):
            c, jumped = route[k]
            p = P(*c)
            if jumped:
                path.append("M%s %s" % (n(p[0]), n(p[1])))
                cum.append(cum[-1])
            else:
                path.append("L%s %s" % (n(p[0]), n(p[1])))
                cum.append(cum[-1] + math.hypot(p[0] - prev[0], p[1] - prev[1]))
            prev = p
            tmap[c] = cum[-1]
    total_len = cum[-1] if cum[-1] > 0 else 1.0
    dur = max(24.0, min(110.0, total_len / 50.0))
    pathd = " ".join(path)

    out = []
    A = out.append
    A(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
      f'aria-labelledby="t d" font-family="{FONT}">')
    A(f'<title id="t">{esc(USER)} contribution city</title>')
    A(f'<desc id="d">A 3D city where each tower is a day of contributions. {st["total"]} contributions in the last year. '
      f'A fish swims over the {st["empty"]} empty days and eats them.</desc>')
    A("<defs>")
    A(panel_defs("c"))
    A(f'<clipPath id="cc"><rect width="{W}" height="{H}" rx="20"/></clipPath>')
    A('<linearGradient id="plate" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0f1c44"/>'
      '<stop offset="1" stop-color="#0a3552"/></linearGradient>')
    A('<linearGradient id="fishb" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ff6b6b"/>'
      '<stop offset="1" stop-color="#ffc15e"/></linearGradient>')
    A('<filter id="glow" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="2.2" result="b"/>'
      '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    for lv, col in LEVEL.items():
        A(f'<linearGradient id="f{lv}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{shade(col, .74)}"/>'
          f'<stop offset="1" stop-color="{shade(col, .36)}"/></linearGradient>')
        A(f'<linearGradient id="l{lv}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{shade(col, .95)}"/>'
          f'<stop offset="1" stop-color="{shade(col, .5)}"/></linearGradient>')
    A("</defs>")
    A('<g clip-path="url(#cc)">')
    A(panel_frame("c", H))

    # stars
    for _ in range(70):
        x, y, r = rnd.uniform(10, W - 10), rnd.uniform(8, 170), rnd.choice([.7, .9, 1.2])
        a, b = rnd.uniform(.25, .6), rnd.uniform(2.5, 6)
        A(f'<circle cx="{n(x)}" cy="{n(y)}" r="{r}" fill="#cfe3ff" opacity="{n(a)}">'
          f'<animate attributeName="opacity" values="{n(a)};1;{n(a)}" dur="{n(b)}s" begin="-{n(rnd.uniform(0, b))}s" '
          f'repeatCount="indefinite"/></circle>')

    # title
    tot = st["total"]
    A(f'<text x="34" y="54" font-size="27" font-weight="700" fill="#f4f7ff">'
      f'{tot:,} contribution{"s" if tot != 1 else ""} built this city</text>')
    A(f'<text x="34" y="80" font-size="14.5" fill="#9fb3d9">Taller towers are busier days. '
      f'The fish only eats the {st["empty"]} empty ones.</text>')

    # plate
    a, b = P(-.5, -.5), P(N - .5, -.5)
    c, d = P(N - .5, 6.5), P(-.5, 6.5)
    dn = lambda p: (p[0], p[1] + THK)
    A(f'<polygon points="{pts([d, c, dn(c), dn(d)])}" fill="#081029"/>')
    A(f'<polygon points="{pts([a, d, dn(d), dn(a)])}" fill="#0b1536"/>')
    A(f'<polygon points="{pts([a, b, c, d])}" fill="url(#plate)" stroke="#2fd4c4" stroke-opacity=".35" stroke-width="1"/>')

    # cells, farthest first
    order = sorted(cell, key=lambda k: (k[1] - k[0], k[0]))
    for k in order:
        dday = cell[k]
        ctr = P(*k)
        base = quad(ctr, TILE)
        if dday["count"] == 0:
            A(f'<polygon points="{pts(base)}" fill="#1a5a8a" fill-opacity=".42" stroke="#52b4ea" stroke-opacity=".32" stroke-width=".7"/>')
            t = tmap.get(k, 0.0) / total_len
            t = min(0.985 - 0.012, max(0.004, t))
            A(f'<g transform="translate({n(ctr[0])} {n(ctr[1])})"><animate attributeName="opacity" '
              f'values="1;1;0;0" keyTimes="0;{t:.4f};{t + 0.012:.4f};1" dur="{n(dur)}s" repeatCount="indefinite"/>'
              f'<circle r="4.6" fill="#6ee7ff" opacity=".2"/><circle r="1.9" fill="#bff8ff"/></g>')
            continue
        A(f'<polygon points="{pts(base)}" fill="#0b1431" stroke="#22377a" stroke-opacity=".6" stroke-width=".7"/>')
        lv = max(1, min(4, dday["level"]))
        h = 5 + (MAXH - 5) * (dday["count"] / maxc) ** 0.65
        Ab, Bb, Cb, Db = quad(ctr, SC)
        At, Bt, Ct, Dt = quad(ctr, SC, h)
        col = LEVEL[lv]
        A(f'<polygon points="{pts([Ab, Db, Dt, At])}" fill="url(#l{lv})"/>')
        A(f'<polygon points="{pts([Db, Cb, Ct, Dt])}" fill="url(#f{lv})"/>')
        A(f'<polygon points="{pts([At, Bt, Ct, Dt])}" fill="{shade(col, 1.12)}" stroke="#ffffff" stroke-opacity=".22" stroke-width=".6"/>')
        if h >= 14:  # lit windows on the front face
            r = 0
            while 4 + r * 6 + 2.4 <= h - 3:
                v0 = 4 + r * 6
                for t0, t1 in ((.16, .38), (.62, .84)):
                    if rnd.random() < .55:
                        q = []
                        for tt, vv in ((t0, v0), (t1, v0), (t1, v0 + 2.4), (t0, v0 + 2.4)):
                            q.append((Db[0] + tt * (Cb[0] - Db[0]), Db[1] + tt * (Cb[1] - Db[1]) - vv))
                        if rnd.random() < .12:
                            bd = rnd.uniform(3, 7)
                            A(f'<polygon points="{pts(q)}" fill="#ffe9a6" opacity=".85"><animate attributeName="opacity" '
                              f'values=".85;.12;.85" dur="{n(bd)}s" begin="-{n(rnd.uniform(0, bd))}s" repeatCount="indefinite"/></polygon>')
                        else:
                            A(f'<polygon points="{pts(q)}" fill="#ffe9a6" opacity=".8"/>')
                r += 1

    # the fish
    if route:
        A(f'<g><animateMotion dur="{n(dur)}s" repeatCount="indefinite" rotate="auto" path="{pathd}"/>'
          f'<g filter="url(#glow)" transform="scale(.95)">'
          '<path d="M-7 0 L-15 -5.5 Q-11.5 0 -15 5.5 Z" fill="#ff7a6b">'
          '<animateTransform attributeName="transform" type="rotate" values="-14 -7 0;14 -7 0;-14 -7 0" dur=".55s" repeatCount="indefinite"/></path>'
          '<path d="M0 -3.4 L-3.5 -8.5 L-6 -3.2 Z M0 3.4 L-3.5 8.5 L-6 3.2 Z" fill="#ff9a5e"/>'
          '<ellipse rx="9.5" ry="4.4" fill="url(#fishb)"/>'
          '<circle cx="5.2" cy="-2.1" r="1.25" fill="#0b1228"/><circle cx="5.2" cy="2.1" r="1.25" fill="#0b1228"/>'
          '<circle cx="5.55" cy="-2.4" r=".4" fill="#fff"/><circle cx="5.55" cy="1.8" r=".4" fill="#fff"/>'
          '</g></g>')
        for k, (lag, r) in enumerate(((.35, 2.6), (.7, 1.9), (1.05, 1.3))):
            A(f'<circle r="{r}" fill="#9be9ff" opacity="0"><set attributeName="opacity" to="{n(.5 - .13 * k)}" begin="{lag}s"/>'
              f'<animateMotion begin="{lag}s" dur="{n(dur)}s" repeatCount="indefinite" path="{pathd}"/></circle>')
    else:
        A('<text x="480" y="150" text-anchor="middle" font-size="14" fill="#ffc15e">'
          'No empty days this year. The fish is on a very full stomach.</text>')

    # footer
    A(f'<text x="34" y="{H - 22}" font-size="12.5" fill="#7f93bd">Updated {updated} (UTC). Rebuilt every day by GitHub Actions.</text>')
    x = W - 34
    A(f'<text x="{x}" y="{H - 22}" font-size="12.5" fill="#7f93bd" text-anchor="end">More</text>')
    x -= 40
    for lv in (4, 3, 2, 1):
        A(f'<rect x="{x - 12}" y="{H - 33}" width="12" height="12" rx="3" fill="{LEVEL[lv]}"/>')
        x -= 17
    A(f'<rect x="{x - 12}" y="{H - 33}" width="12" height="12" rx="3" fill="#1a5a8a" fill-opacity=".6" stroke="#52b4ea" stroke-opacity=".5"/>')
    A(f'<text x="{x - 18}" y="{H - 22}" font-size="12.5" fill="#7f93bd" text-anchor="end">Less</text>')

    A(f'<rect x=".6" y=".6" width="{W - 1.2}" height="{H - 1.2}" rx="19.4" fill="none" stroke="url(#cln)" stroke-width="1.2"/>')
    A("</g></svg>")
    return "\n".join(out)


# ------------------------------------------------------------------- stats
def build_stats(days, st, prof, updated):
    H = 352
    out = []
    A = out.append
    A(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
      f'aria-labelledby="t" font-family="{FONT}">')
    A(f'<title id="t">{esc(USER)} contribution stats</title>')
    A("<defs>")
    A(panel_defs("s"))
    A('<linearGradient id="num" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#7df9e6"/>'
      '<stop offset=".6" stop-color="#b3a6ff"/><stop offset="1" stop-color="#ff8cc4"/></linearGradient>')
    A('<linearGradient id="bar" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#1fd1b8"/>'
      '<stop offset=".55" stop-color="#8f7bff"/><stop offset="1" stop-color="#ff5ca8"/></linearGradient>')
    A(f'<clipPath id="sc"><rect width="{W}" height="{H}" rx="20"/></clipPath>')
    A("</defs>")
    A('<g clip-path="url(#sc)">')
    A(panel_frame("s", H))

    pad, gap = 28, 16
    tw = (W - 2 * pad - 3 * gap) / 4
    th = 112

    def card(x, y, w, h):
        A(f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" rx="14" fill="#ffffff" fill-opacity=".045" '
          f'stroke="#9bb8ff" stroke-opacity=".2"/>')

    lr = st["longest_range"]
    if st["current"] > 0:
        cur_sub = "still going"
    else:
        cur_sub = "a commit today starts one"
    tiles = [
        ("Contributions", f'{st["total"]:,}', "", "in the last 12 months"),
        ("Current streak", str(st["current"]), " days" if st["current"] != 1 else " day", cur_sub),
        ("Longest streak", str(st["longest"]), " days" if st["longest"] != 1 else " day",
         ("%s to %s" % (short_date(lr[0]), short_date(lr[1]))) if lr else "none yet"),
        ("Busiest day", str(st["best"]["count"]), "", short_date(st["best"]["date"]) if st["best"]["count"] else "none yet"),
    ]
    for k, (label, val, unit, sub) in enumerate(tiles):
        x = pad + k * (tw + gap)
        card(x, pad, tw, th)
        A(f'<text x="{n(x + 20)}" y="{pad + 31}" font-size="13.5" fill="#8fa3c7">{esc(label)}</text>')
        unit_svg = f'<tspan font-size="16" font-weight="500" fill="#9fb3d9">{esc(unit)}</tspan>' if unit else ""
        A(f'<text x="{n(x + 20)}" y="{pad + 74}" font-size="38" font-weight="700" fill="url(#num)">{esc(val)}{unit_svg}</text>')
        A(f'<text x="{n(x + 20)}" y="{pad + 98}" font-size="12.5" fill="#7f93bd">{esc(sub)}</text>')

    # weekly skyline
    y2 = pad + th + gap
    h2 = H - y2 - pad
    lw = 600
    card(pad, y2, lw, h2)
    A(f'<text x="{pad + 20}" y="{y2 + 30}" font-size="13.5" fill="#8fa3c7">Weekly activity</text>')
    weekly = st["weekly"]
    mx = max(1, max(weekly))
    bx0, bw_total = pad + 20, lw - 40
    step = bw_total / len(weekly)
    base_y = y2 + h2 - 34
    top_y = y2 + 46
    for k, v in enumerate(weekly):
        bh = 2 if v == 0 else 4 + (base_y - top_y - 4) * (v / mx) ** 0.8
        x = bx0 + k * step
        fill = "#2a3a6e" if v == 0 else "url(#bar)"
        extra = ""
        if k == len(weekly) - 1:
            extra = '<animate attributeName="opacity" values="1;.45;1" dur="2.4s" repeatCount="indefinite"/>'
        A(f'<rect x="{n(x)}" y="{n(base_y - bh)}" width="{n(step - 2.6)}" height="{n(bh)}" rx="2" fill="{fill}">{extra}</rect>')
    last_label_x = -99
    for k in range(len(weekly)):
        first = next((d for d in days if d["week"] == k and d["date"].day <= 7 and d["date"].day == 1), None)
        if first and bx0 + k * step - last_label_x > 38:
            last_label_x = bx0 + k * step
            A(f'<text x="{n(last_label_x)}" y="{n(base_y + 20)}" font-size="11.5" fill="#7f93bd">{first["date"].strftime("%b")}</text>')

    # numbers panel
    rx = pad + lw + gap
    rw = W - pad - rx
    card(rx, y2, rw, h2)
    rows = [("Active days", str(st["active"])),
            ("Empty days (fish menu)", str(st["empty"])),
            ("Average on active days", "%.1f" % st["avg"])]
    if prof:
        rows += [("Public repos", str(prof["repos"])), ("Followers", str(prof["followers"])), ("Stars earned", str(prof["stars"]))]
    area_top, area_h = y2 + 22, h2 - 36
    rs = min(34, area_h / len(rows))
    for k, (label, val) in enumerate(rows):
        yy = area_top + rs * k + rs * .62
        A(f'<text x="{n(rx + 20)}" y="{n(yy)}" font-size="13.5" fill="#8fa3c7">{esc(label)}</text>')
        A(f'<text x="{n(rx + rw - 20)}" y="{n(yy)}" font-size="16" font-weight="700" fill="#e9efff" text-anchor="end">{esc(val)}</text>')
        if k < len(rows) - 1:
            A(f'<line x1="{n(rx + 20)}" x2="{n(rx + rw - 20)}" y1="{n(yy + rs * .36)}" y2="{n(yy + rs * .36)}" stroke="#9bb8ff" stroke-opacity=".12"/>')

    A(f'<rect x=".6" y=".6" width="{W - 1.2}" height="{H - 1.2}" rx="19.4" fill="none" stroke="url(#sln)" stroke-width="1.2"/>')
    A("</g></svg>")
    return "\n".join(out)


# ----------------------------------------------------------------- outputs
README = """<div align="center">

<img src="assets/city.svg?v={v}" width="100%" alt="3D city of {user}'s contributions with a fish eating the empty days">

<img src="assets/stats.svg?v={v}" width="100%" alt="Contribution stats for {user}">

<sub>Rebuilt daily by a GitHub Action from my public contribution graph.</sub>

</div>
"""


def data_uri(path):
    with open(path, "rb") as f:
        return "data:image/svg+xml;base64," + base64.b64encode(f.read()).decode()


def write_preview():
    city, stats = data_uri(os.path.join(ASSETS, "city.svg")), data_uri(os.path.join(ASSETS, "stats.svg"))
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Local preview: {esc(USER)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  :root {{ --bg:#0d1117; --fg:#e6edf3; --muted:#8b949e; --bd:#30363d; --card:#0d1117; }}
  body.light {{ --bg:#ffffff; --fg:#1f2328; --muted:#59636e; --bd:#d1d9e0; --card:#ffffff; }}
  body {{ margin:0; background:var(--bg); color:var(--fg); font:14px/1.5 -apple-system,'Segoe UI',Helvetica,Arial,sans-serif; }}
  .bar {{ display:flex; gap:12px; align-items:center; padding:12px 20px; border-bottom:1px solid var(--bd); }}
  .bar b {{ color:#f0883e; }} .bar span {{ color:var(--muted); }}
  button {{ margin-left:auto; background:transparent; color:var(--fg); border:1px solid var(--bd); border-radius:6px; padding:5px 12px; cursor:pointer; }}
  main {{ max-width:900px; margin:28px auto; padding:0 16px; }}
  .readme {{ border:1px solid var(--bd); border-radius:8px; }}
  .readme h6 {{ margin:0; padding:10px 16px; border-bottom:1px solid var(--bd); font-weight:600; font-size:13px; color:var(--muted); }}
  .body {{ padding:24px 16px; text-align:center; }}
  .body img {{ width:100%; display:block; margin:0 auto 16px; }}
  .body sub {{ color:var(--muted); }}
</style>
<body>
<div class="bar"><b>LOCAL PREVIEW</b><span>Nothing has been pushed. This is {esc(USER)}/README.md as it will look.</span>
<button onclick="document.body.classList.toggle('light')">Toggle light/dark page</button></div>
<main><div class="readme"><h6>{esc(USER)} / README.md</h6><div class="body">
<img src="{city}" alt="city"><img src="{stats}" alt="stats">
<sub>Rebuilt daily by a GitHub Action from my public contribution graph.</sub>
</div></div></main></body></html>"""
    with open(os.path.join(ROOT, "preview.html"), "w", encoding="utf-8") as f:
        f.write(page)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--html", help="read the contribution calendar from this saved file")
    args = ap.parse_args()

    if args.html:
        with open(args.html, encoding="utf-8") as f:
            page = f.read()
    else:
        page = http_get("https://github.com/users/%s/contributions" % USER)
    days = parse_calendar(page)
    st = compute(days)
    prof = fetch_profile(USER)
    updated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    os.makedirs(ASSETS, exist_ok=True)
    with open(os.path.join(ASSETS, "city.svg"), "w", encoding="utf-8") as f:
        f.write(build_city(days, st, updated))
    with open(os.path.join(ASSETS, "stats.svg"), "w", encoding="utf-8") as f:
        f.write(build_stats(days, st, prof, updated))

    readme_path = os.path.join(ROOT, "README.md")
    block = (
        "<!-- PROFILE-ALIVE:START -->\n"
        + README.format(v=updated, user=USER).strip()
        + "\n<!-- PROFILE-ALIVE:END -->"
    )
    if os.path.exists(readme_path):
        with open(readme_path, encoding="utf-8") as f:
            current = f.read()
        pattern = r"<!-- PROFILE-ALIVE:START -->.*?<!-- PROFILE-ALIVE:END -->"
        if re.search(pattern, current, flags=re.S):
            updated_readme = re.sub(pattern, lambda _: block, current, flags=re.S)
        else:
            updated_readme = current.rstrip() + "\n\n" + block + "\n"
    else:
        updated_readme = block + "\n"
    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(updated_readme)

    if args.preview:
        write_preview()
    print("ok: %d days, %d contributions, %d empty days, streak %d (best %d)" %
          (len(days), st["total"], st["empty"], st["current"], st["longest"]))


if __name__ == "__main__":
    main()