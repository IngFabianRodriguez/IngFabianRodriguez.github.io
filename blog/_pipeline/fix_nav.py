#!/usr/bin/env python3
"""Normalize the Anterior/Siguiente navigation of every blog article.

Source of truth for day -> folder: the ``dia-<N>365-<slug>`` links in
``blog/index.html`` (exactly 365, one per day).

For day N the nav links to day N-1 (prev) and N+1 (next) by number; day 1 has
no prev and day 365 has no next. The markup is the most common one in the
blog (217 of the 289 articles that had a nav):

    <nav class="article-nav" aria-label="Navegación entre artículos">
      <a class="nav-prev" href="/blog/dia-107365-ssd/">Anterior</a>
      <a href="/blog/">Todos los artículos</a>
      <a class="nav-next" href="/blog/dia-109365-.../" data-date="2026-04-19">Siguiente</a>
    </nav>

``data-date`` is the publication date of the next day (2026-01-01 + N days);
the existing inline script hides ``.nav-next`` while that date is in the future.

Existing nav blocks are rewritten in place (extra duplicates are removed). If an
article has none, one is inserted right after ``</article>`` (or, when the
article is never closed, right before the first ``<script`` after the article
starts). Nothing else in the file changes; line endings (LF/CRLF) are kept.
The script is idempotent.

Usage (stdlib only):  python -I blog/_pipeline/fix_nav.py [--check]
  --check   change nothing; exit 1 if any file would change or any link is wrong
"""
import datetime
import re
import sys
from pathlib import Path

BLOG = Path(__file__).resolve().parent.parent
BASE_DATE = datetime.date(2026, 1, 1)
TOTAL = 365

NAV_RE = re.compile(
    r'<nav\b[^>]*\bclass="[^"]*\barticle-nav\b[^"]*"[^>]*>.*?</nav>', re.S
)
DAY_LINK_RE = re.compile(r'dia-(\d+)365-([^/"\'\s<>]+)')


def load_days():
    html = (BLOG / "index.html").read_text(encoding="utf-8")
    days = {}
    for num, slug in DAY_LINK_RE.findall(html):
        n = int(num)
        folder = f"dia-{n}365-{slug}"
        if n in days and days[n] != folder:
            raise SystemExit(f"index.html: day {n} maps to two folders")
        days[n] = folder
    if sorted(days) != list(range(1, TOTAL + 1)):
        raise SystemExit(f"index.html: expected days 1..{TOTAL}, got {len(days)}")
    missing = [f for f in days.values() if not (BLOG / f / "index.html").is_file()]
    if missing:
        raise SystemExit(f"folders listed in index.html but missing: {missing[:5]}")
    return days


def build_nav(n, days, indent, eol):
    inner = indent + "  "
    lines = [f'<nav class="article-nav" aria-label="Navegación entre artículos">']
    if n > 1:
        lines.append(f'{inner}<a class="nav-prev" href="/blog/{days[n - 1]}/">Anterior</a>')
    lines.append(f'{inner}<a href="/blog/">Todos los artículos</a>')
    if n < TOTAL:
        date = (BASE_DATE + datetime.timedelta(days=n)).isoformat()
        lines.append(
            f'{inner}<a class="nav-next" href="/blog/{days[n + 1]}/" data-date="{date}">Siguiente</a>'
        )
    lines.append(f"{indent}</nav>")
    return eol.join(lines)


def line_indent(text, pos):
    """Whitespace between the start of the line and ``pos``."""
    start = text.rfind("\n", 0, pos) + 1
    seg = text[start:pos]
    return seg if seg.strip() == "" else re.match(r"[ \t]*", seg).group(0)


def fix_text(text, n, days):
    """Return (new_text, change_count, actions)."""
    eol = "\r\n" if text.count("\r\n") * 2 > text.count("\n") else "\n"
    matches = list(NAV_RE.finditer(text))
    actions = []
    if matches:
        out, last = [], 0
        for i, m in enumerate(matches):
            out.append(text[last:m.start()])
            if i == 0:
                new = build_nav(n, days, line_indent(text, m.start()), eol)
                if new != m.group(0):
                    actions.append("replaced")
                out.append(new)
                last = m.end()
            else:  # duplicate: drop it with its own line
                ls = text.rfind("\n", 0, m.start()) + 1
                if text[ls:m.start()].strip() == "":
                    out[-1] = out[-1][: len(out[-1]) - (m.start() - ls)]
                last = m.end()
                if text.startswith("\r\n", last):
                    last += 2
                elif text.startswith("\n", last):
                    last += 1
                actions.append("removed-duplicate")
        out.append(text[last:])
        new_text = "".join(out)
    else:
        close = text.find("</article>")
        if close != -1:
            pos = close + len("</article>")
            indent = line_indent(text, close)
            nav = build_nav(n, days, indent, eol)
            new_text = text[:pos] + eol + indent + nav + text[pos:]
        else:
            art = text.find("<article")
            script = text.find("<script", art) if art != -1 else -1
            if script == -1:
                raise SystemExit(f"day {n}: no place to insert the nav")
            indent = line_indent(text, script)
            nav = build_nav(n, days, indent, eol)
            new_text = text[:script] + nav + eol + indent + text[script:]
        actions.append("inserted")
    return new_text, len(actions), actions


def check_links(days):
    """Every ../dia-* or /blog/dia-* href must resolve; nav must be N-1 / N+1."""
    problems = []
    for n, folder in days.items():
        text = (BLOG / folder / "index.html").read_text(encoding="utf-8")
        for h in re.findall(r'href="([^"]*dia-\d+365-[^"]*)"', text):
            target = re.search(r"(dia-\d+365-[^/\"]*)", h).group(1)
            if not (BLOG / target / "index.html").is_file():
                problems.append(f"{folder}: broken href {h}")
        navs = NAV_RE.findall(text)
        if len(navs) != 1:
            problems.append(f"{folder}: {len(navs)} nav blocks")
            continue
        prev = re.findall(r'class="nav-prev" href="/blog/([^/"]+)/"', navs[0])
        nxt = re.findall(r'class="nav-next" href="/blog/([^/"]+)/"', navs[0])
        if prev != ([days[n - 1]] if n > 1 else []):
            problems.append(f"{folder}: prev {prev} != day {n - 1}")
        if nxt != ([days[n + 1]] if n < TOTAL else []):
            problems.append(f"{folder}: next {nxt} != day {n + 1}")
    return problems


def main(argv):
    check_only = "--check" in argv
    days = load_days()
    changed = total = 0
    for n in sorted(days):
        path = BLOG / days[n] / "index.html"
        with path.open(encoding="utf-8", newline="") as fh:
            text = fh.read()
        new_text, count, actions = fix_text(text, n, days)
        if new_text != text:
            changed += 1
            total += count
            print(f"{days[n]}/index.html: {count} change(s) [{', '.join(actions)}]")
            if not check_only:
                with path.open("w", encoding="utf-8", newline="") as fh:
                    fh.write(new_text)
    print(f"files changed: {changed}, changes: {total}")
    problems = check_links(days)
    for p in problems[:20]:
        print("PROBLEM:", p)
    print(f"link problems: {len(problems)}")
    return 1 if (check_only and changed) or problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
