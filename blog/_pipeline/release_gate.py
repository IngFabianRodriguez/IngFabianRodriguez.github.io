"""Gate blog articles by release date (client-side only).

Usage: python -I blog/_pipeline/release_gate.py [blog_dir] [--check]

Day N of #365DaysOfAI is released on START + (N - 1) days, at 00:00 America/Bogota.
This script (idempotent):
  * inserts a gate snippet at the top of <head> of every article: before its release
    date the page shows only a "coming soon" notice, and the "next" link is hidden
    while the next article is not released yet;
  * rewrites the visible article date (<time class="article-date">) to the release date;
  * rewrites the index: card dates and the filter that shows only released cards.

It is a visual gate: the HTML is still public (direct fetch, view-source, the repo).
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

START = dt.date(2027, 1, 1)
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]
DIR_RE = re.compile(r"^dia-(\d+)365-")
GATE_RE = re.compile(r"\s*<!-- release-gate:start -->.*?<!-- release-gate:end -->", re.S)
TIME_RE = re.compile(r'(<time class="article-date">)[^<]*(</time>)')
CARD_RE = re.compile(r'(<a class="article-card" data-day="(\d+)"[^>]*>.*?<time>)[^<]*(</time>)', re.S)
FILTER_RE = re.compile(
    r"  // ── Auto-filter: show only articles up to today's project day ──.*?\}\)\(\);\n", re.S
)

TODAY_JS = (
    "function(){try{return new Intl.DateTimeFormat('en-CA',{timeZone:'America/Bogota',"
    "year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());}"
    "catch(e){return new Date(Date.now()-18000000).toISOString().slice(0,10);}}"
)


def release_date(day: int) -> dt.date:
    return START + dt.timedelta(days=day - 1)


def spanish(date: dt.date) -> str:
    return f"{date.day} de {MONTHS[date.month - 1]} de {date.year}"


def gate_snippet(day: int) -> str:
    date = release_date(day)
    return f"""
  <!-- release-gate:start -->
  <style>html.rg-locked body{{visibility:hidden}}</style>
  <script>
  (function(){{
    var RELEASE='{date.isoformat()}';
    var today=({TODAY_JS})();
    if(today<RELEASE){{
      document.documentElement.classList.add('rg-locked');
      document.title='Próximamente | #365DaysOfAI';
      document.addEventListener('DOMContentLoaded',function(){{
        document.body.innerHTML='<main style="max-width:640px;margin:20vh auto 0;padding:0 1.5rem;text-align:center;font-family:Inter,system-ui,sans-serif">'
          +'<p style="font-family:Fira Code,monospace;color:var(--accent,#64ffda)">#365DaysOfAI</p>'
          +'<h1 style="color:var(--text-heading,#ccd6f6);margin:1rem 0">Día {day} se publica el {spanish(date)}</h1>'
          +'<p style="color:var(--text,#a8b2d8)">Un tema por día. Vuelve ese día o lee los artículos ya publicados.</p>'
          +'<p style="margin-top:2rem"><a href="/blog/" style="color:var(--accent,#64ffda)">Ver los artículos publicados</a></p>'
          +'</main>';
        document.documentElement.classList.remove('rg-locked');
      }});
      return;
    }}
    document.addEventListener('DOMContentLoaded',function(){{
      var next=document.querySelector('.nav-next');
      if(next&&next.dataset.date&&next.dataset.date>today){{next.style.display='none';}}
    }});
  }})();
  </script>
  <!-- release-gate:end -->"""


INDEX_FILTER = f"""  // ── Release gate: show only articles released up to today (America/Bogota) ──
  // Day 1 = {START.isoformat()}; day N = day 1 + (N - 1) days. Visual gate only.
  (function() {{
    var today = ({TODAY_JS})();
    var start = Date.UTC({START.year}, {START.month - 1}, {START.day});
    var p = today.split('-');
    var projectDay = Math.floor((Date.UTC(+p[0], +p[1] - 1, +p[2]) - start) / 86400000) + 1;

    var cards = document.querySelectorAll('.article-card');
    var visible = 0;
    cards.forEach(function(card) {{
      var day = parseInt(card.getAttribute('data-day'), 10);
      if (day && day > projectDay) {{
        card.style.display = 'none';
      }} else {{
        visible++;
      }}
    }});

    var countEl = document.querySelector('.blog-count');
    if (countEl) {{
      countEl.textContent = visible > 0
        ? visible + (visible === 1 ? ' artículo publicado' : ' artículos publicados')
        : 'Vuelve el {spanish(START)}: un artículo por día';
    }}
  }})();
  // ── /Release gate ──
"""


def gate_article(html: str, day: int) -> str:
    html = GATE_RE.sub("", html)
    html = re.sub(r"(<head>)", lambda m: m.group(1) + gate_snippet(day), html, count=1)
    return TIME_RE.sub(lambda m: m.group(1) + spanish(release_date(day)) + m.group(2), html)


def gate_index(html: str) -> str:
    html = CARD_RE.sub(lambda m: m.group(1) + spanish(release_date(int(m.group(2)))) + m.group(3), html)
    if FILTER_RE.search(html):
        return FILTER_RE.sub(lambda m: INDEX_FILTER, html, count=1)
    gated = re.compile(r"  // ── Release gate: show only articles.*?  // ── /Release gate ──\n", re.S)
    if not gated.search(html):
        raise SystemExit("index.html: filter block not found")
    return gated.sub(lambda m: INDEX_FILTER, html, count=1)


def main(argv: list[str]) -> int:
    check = "--check" in argv
    args = [a for a in argv if a != "--check"]
    blog = Path(args[0] if args else "blog")
    changed = []
    for folder in sorted(blog.iterdir()):
        match = DIR_RE.match(folder.name)
        page = folder / "index.html"
        if not (match and page.is_file()):
            continue
        old = page.read_text(encoding="utf-8")
        new = gate_article(old, int(match.group(1)))
        if "<!-- release-gate:start -->" not in new:
            raise SystemExit(f"{page}: no <head> found")
        if new != old:
            changed.append(page)
            if not check:
                page.write_text(new, encoding="utf-8", newline="\n")
    index = blog / "index.html"
    old = index.read_text(encoding="utf-8")
    new = gate_index(old)
    if new != old:
        changed.append(index)
        if not check:
            index.write_text(new, encoding="utf-8", newline="\n")
    print(f"{'would change' if check else 'changed'}: {len(changed)} files")
    return 1 if (check and changed) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
