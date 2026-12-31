#!/usr/bin/env python3
"""Build static HTML site from events.json.

Generates:
  site/index.html     — all shows grouped by date
  site/by-venue.html  — all shows grouped by venue
"""

import html
import json
import os
from collections import defaultdict
from datetime import datetime

ROOT = os.path.dirname(__file__)
EVENTS_FILE = os.path.join(ROOT, "events.json")
SITE_DIR = os.path.join(ROOT, "site")

CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
    font-family: "Courier New", Courier, monospace;
    font-size: 13px;
    line-height: 1.65;
    max-width: 920px;
    margin: 48px auto;
    padding: 0 24px;
    color: #000;
    background: #fff;
}
h1 { font-size: 15px; font-weight: bold; letter-spacing: .1em; }
.sub { color: #000; margin: 2px 0 18px; }
nav { margin-bottom: 20px; }
nav a { color: #000; text-decoration: underline; margin-right: 18px; }
nav a:hover { text-decoration: none; }
nav .active { font-weight: bold; color: #000; text-decoration: none; }
.filter-bar { margin-bottom: 24px; }
.filter-bar span { color: #000; margin-right: 8px; font-size: 11px; }
.filter-btn {
    background: none;
    border: 1px solid #000;
    font-family: "Courier New", Courier, monospace;
    font-size: 11px;
    padding: 1px 7px;
    margin-right: 5px;
    margin-bottom: 4px;
    cursor: pointer;
    color: #000;
}
.filter-btn:hover { background: #000; color: #fff; }
.filter-btn.active { background: #000; color: #fff; }
.section { margin-bottom: 20px; }
.section-head {
    font-weight: bold;
    text-transform: uppercase;
    letter-spacing: .04em;
    border-bottom: 1px solid #000;
    padding-bottom: 2px;
    margin-bottom: 5px;
}
.row { display: flex; align-items: flex-start; padding-left: 16px; }
.row.hidden { display: none; }
.section.hidden { display: none; }
.col1 { flex: 0 0 220px; padding-right: 12px; }
.row-content { flex: 1; }
.artist { }
.pick .artist::before { content: "* "; font-weight: bold; }
.support { font-size: 11px; }
.cat { font-size: 11px; font-style: italic; }
a { color: #00c; }
a:visited { color: #00c; }
.blocked { margin-top: 40px; border-top: 1px solid #000; padding-top: 14px; }
.blocked .section-head { font-style: italic; font-weight: normal; }
.blocked .row { font-style: italic; }
footer { margin-top: 48px; border-top: 1px solid #000; padding-top: 8px; font-size: 11px; }

@media (max-width: 700px) {
    .col1 { flex: 0 0 160px; }
}

@media (max-width: 520px) {
    body { margin: 20px auto; padding: 0 14px; font-size: 14px; }
    h1 { font-size: 14px; }
    nav { margin-bottom: 14px; }
    .filter-bar { margin-bottom: 16px; }
    .filter-btn { font-size: 12px; padding: 2px 8px; margin-bottom: 6px; }
    .row { flex-direction: column; padding-left: 6px; margin-bottom: 8px; }
    .col1 { flex: none; width: auto; padding-right: 0; font-size: 11px; color: #555; }
    .section { margin-bottom: 24px; }
    .section-head { font-size: 12px; }
}
"""

FILTER_JS = """
(function () {
  var current = 'all';
  document.querySelectorAll('.filter-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      current = this.dataset.cat;
      document.querySelectorAll('.filter-btn').forEach(function (b) {
        b.classList.toggle('active', b.dataset.cat === current);
      });
      document.querySelectorAll('.section').forEach(function (section) {
        var rows = section.querySelectorAll('.row');
        var visible = 0;
        rows.forEach(function (row) {
          var show = current === 'all' || row.dataset.category === current;
          row.classList.toggle('hidden', !show);
          if (show) visible++;
        });
        section.classList.toggle('hidden', visible === 0);
      });
    });
  });
}());
"""


def x(s):
    return html.escape(s or "")


def shell(active, body, generated, categories=None):
    try:
        gen_str = datetime.fromisoformat(generated).strftime(f"%B %-d, %Y")
    except Exception:
        gen_str = generated[:10]

    d_cls = "active" if active == "date" else ""
    v_cls = "active" if active == "venue" else ""

    if categories:
        priority = ["music", "movie", "event", "fitness"]
        ordered = [c for c in priority if c in categories] + sorted(c for c in categories if c not in priority)
        btns = "\n  ".join(
            f'<button class="filter-btn{" active" if cat == "all" else ""}" data-cat="{cat}">{cat}</button>'
            for cat in ["all"] + ordered
        )
        filter_bar = f'<div class="filter-bar"><span>filter:</span>\n  {btns}\n</div>'
        script = f"<script>{FILTER_JS}</script>"
    else:
        filter_bar = ""
        script = ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hudson Valley Underground</title>
<style>{CSS}</style>
</head>
<body>
<h1>HUDSON VALLEY UNDERGROUND</h1>
<p class="sub">concert listings</p>
<nav>
  <a href="index.html" class="{d_cls}">by date</a>
  <a href="by-venue.html" class="{v_cls}">by venue</a>
</nav>
<p class="sub">Don't see an event here you want on the list? Drop us a line at XXX</p>
{filter_bar}
{body}
<footer>updated {gen_str} &nbsp;&mdash;&nbsp; * = going or interested</footer>
{script}
</body>
</html>"""


def row_by_date(e):
    pick = e.get("highlight") in ("Going", "Interested")
    cat = (e.get("category") or "").lower()
    cls = "row pick" if pick else "row"
    col1 = f'<span class="col1">{x(e["venue"])}</span>'
    parts = [f'<span class="artist">{x(e["artist"])}</span>']
    if e.get("support"):
        parts.append(f'<span class="support">w/ {x(e["support"])}</span>')
    if cat:
        parts.append(f'<span class="cat">[{x(cat)}]</span>')
    if e.get("ticket_link"):
        parts.append(f'<a href="{x(e["ticket_link"])}" target="_blank" rel="noopener noreferrer">tickets</a>')
    content = f'<span class="row-content">{" &nbsp; ".join(parts)}</span>'
    return f'<div class="{cls}" data-category="{x(cat)}">{col1}{content}</div>'


def row_by_venue(e):
    pick = e.get("highlight") in ("Going", "Interested")
    cat = (e.get("category") or "").lower()
    cls = "row pick" if pick else "row"
    col1 = f'<span class="col1">{x(e["date"])}</span>'
    parts = [f'<span class="artist">{x(e["artist"])}</span>']
    if e.get("support"):
        parts.append(f'<span class="support">w/ {x(e["support"])}</span>')
    if cat:
        parts.append(f'<span class="cat">[{x(cat)}]</span>')
    if e.get("ticket_link"):
        parts.append(f'<a href="{x(e["ticket_link"])}" target="_blank" rel="noopener noreferrer">tickets</a>')
    content = f'<span class="row-content">{" &nbsp; ".join(parts)}</span>'
    return f'<div class="{cls}" data-category="{x(cat)}">{col1}{content}</div>'


def blocked_html(blocked):
    if not blocked:
        return ""
    items = "\n".join(
        f'  <div class="row">'
        f'<a href="{x(b["url"])}">{x(b["name"])}</a>'
        f' &mdash; {x(b["reason"])}</div>'
        for b in blocked
    )
    return f'\n<div class="blocked">\n  <div class="section-head">venues not listed</div>\n{items}\n</div>'


def build_by_date(data):
    by_date = defaultdict(list)
    for e in data["events"]:
        by_date[e["date"]].append(e)

    sections = []
    for date_str, evts in by_date.items():
        rows = "\n".join(f"  {row_by_date(e)}" for e in evts)
        sections.append(
            f'<div class="section">\n'
            f'  <div class="section-head">{x(date_str)}</div>\n'
            f'{rows}\n</div>'
        )

    categories = sorted({e.get("category", "") for e in data["events"] if e.get("category")})
    body = "\n".join(sections)
    return shell("date", body, data.get("generated", ""), categories)


def build_by_venue(data):
    by_venue = defaultdict(list)
    for e in data["events"]:
        by_venue[e["venue"]].append(e)

    sections = []
    for venue, evts in by_venue.items():
        rows = "\n".join(f"  {row_by_venue(e)}" for e in evts)
        sections.append(
            f'<div class="section">\n'
            f'  <div class="section-head">{x(venue)}</div>\n'
            f'{rows}\n</div>'
        )

    categories = sorted({e.get("category", "") for e in data["events"] if e.get("category")})
    body = "\n".join(sections)
    return shell("venue", body, data.get("generated", ""), categories)


if __name__ == "__main__":
    with open(EVENTS_FILE) as f:
        data = json.load(f)

    os.makedirs(SITE_DIR, exist_ok=True)

    with open(os.path.join(SITE_DIR, "index.html"), "w") as f:
        f.write(build_by_date(data))

    with open(os.path.join(SITE_DIR, "by-venue.html"), "w") as f:
        f.write(build_by_venue(data))

    n_events = len(data["events"])
    n_venues = len({e["venue"] for e in data["events"]})
    print(f"Built site/  ({n_events} events across {n_venues} venues)")
    print(f'Open: file://{SITE_DIR}/index.html')
