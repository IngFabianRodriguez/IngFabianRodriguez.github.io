#!/usr/bin/env python3
"""check_math.py - report math/format defects that would still break KaTeX auto-render in the blog articles.

Stdlib only, read-only. Run it in isolated mode:

    python -I blog/_pipeline/check_math.py [--quiet] <blog_dir>

For every ``<blog_dir>/dia-*/index.html`` it finds the math spans the way auto-render
pairs them (``$$..$$`` and ``$..$``, transparent to inline tags, never crossing a block
tag, never looking inside <script>, <style>, <pre>, <textarea>, <title>, comments or real
inline <code>) and reports, one line per finding (``dia-N: <kind>: <snippet>``):

  tag-in-math        a math span that still contains an HTML tag (``$a<em>b</em>$``)
  raw-lt             raw ``<`` followed by a non-space inside math (``x_{<t}``)
  text-underscore    ``_`` (or ``#``) inside ``\\text{}`` without a backslash
  unbalanced-braces  ``{`` / ``}`` that do not match inside a span
  odd-$$             an odd number of ``$$`` in the article text
  unpaired-$$        a ``$$`` that never closes (auto-render stops at it)
  dollar-shares-node a stray ``$`` that sits in the same text node as a formula and would pair with it
  percent            unescaped ``%`` in math (a TeX comment)
  left-right-brace   ``\\left{`` / ``\\right}``
  backslash-space-in-env  ``\\ `` between matrix/cases cells: the row break ``\\\\`` lost a backslash
  glued-row-break    ``\\\\frac`` or ``\\1``: a matrix row break glued to the next cell
  doubled-backslash  ``\\\\theta`` outside matrices
  tag-text           raw ``<name`` outside math that the browser would swallow as an unknown tag
  delimiters         renderMathInElement configured with ``'\\['`` (one backslash) or missing, while the page has math
  markdown           ``**bold**``, ``[text](url)`` or a ``- `` bullet paragraph left in prose

Exit status: 0 when nothing is reported, 1 otherwise.
"""
import glob
import os
import re
import sys

PH = '\ue000'
USD = '\ue001'
USD_HTML = '<span class="usd">$</span>'
KNOWN_TAGS = {
    'a', 'abbr', 'article', 'aside', 'b', 'blockquote', 'body', 'br', 'button', 'caption', 'code', 'dd', 'details', 'div',
    'dl', 'dt', 'em', 'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'head', 'header', 'hr',
    'html', 'i', 'img', 'input', 'kbd', 'li', 'link', 'main', 'mark', 'meta', 'nav', 'ol', 'p', 'path', 'pre', 'script',
    'section', 'small', 'span', 'strong', 'style', 'sub', 'summary', 'sup', 'svg', 'table', 'tbody', 'td', 'tfoot', 'th',
    'thead', 'time', 'title', 'tr', 'u', 'ul',
}
BLOCK = {
    'p', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
    'blockquote', 'div', 'hr', 'section', 'article', 'header', 'footer', 'nav', 'main', 'aside', 'body', 'html', 'head',
    'dl', 'dt', 'dd', 'figure', 'figcaption', 'details', 'summary', 'form', 'caption', 'meta', 'link', 'title', 'button',
}
TAG = re.compile(
    r'<(/?)([A-Za-z][A-Za-z0-9]*)((?:\s+[A-Za-z_:][-A-Za-z0-9_:.]*(?:\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s"\'=<>`]+))?)*)\s*(/?)>')
PROTECTED = re.compile(r'<!--.*?-->|<(script|style|pre|textarea|title)\b[^>]*>.*?</\1\s*>', re.S | re.I)
TEXT_CMD = re.compile(r'\\(?:text|textbf|textit|texttt|textrm|textsf|textnormal|mbox|hbox)\s*\{')
SHORT_CMDS = {
    'to', 'in', 'ni', 'pi', 'mu', 'nu', 'xi', 'Pi', 'Xi', 'Re', 'Im', 'wp', 'ne', 'le', 'ge', 'gg', 'll', 'lg', 'ln', 'mp',
    'pm', 'bf', 'it', 'rm', 'sf', 'tt', 'cr', 'if', 'Pr', 'gt', 'lt', 'aa', 'AA', 'ae', 'AE', 'oe', 'OE', 'ss', 'th', 'TH',
    'dj', 'DJ', 'ng', 'NG', 'dh', 'DH', 'i', 'j', 'l', 'L', 'o', 'O',
}


def tokenise(seg):
    seg = seg.replace(USD_HTML, USD)
    toks, pos = [], 0
    for m in TAG.finditer(seg):
        name = m.group(2).lower()
        if name not in KNOWN_TAGS:
            continue
        if m.start() > pos:
            toks.append(('t', seg[pos:m.start()]))
        toks.append(('g', m.group(0), m.group(1) == '/', name))
        pos = m.end()
    if pos < len(seg):
        toks.append(('t', seg[pos:]))
    return toks


def blocks(toks):
    cur = []
    for t in toks:
        if t[0] == 'g' and t[3] in BLOCK:
            if cur:
                yield cur
            cur = []
        else:
            cur.append(t)
    if cur:
        yield cur


def flat(toks):
    parts, tags, idx, n = [], [], {}, 0
    for t in toks:
        if t[0] == 't':
            parts.append(t[1])
            n += len(t[1])
        else:
            idx[n] = len(tags)
            tags.append(t)
            parts.append(PH)
            n += 1
    return ''.join(parts), tags, idx


def find_end(F, i, delim, money):
    n, brace = len(F), 0
    while i < n:
        c = F[i]
        if brace <= 0 and F.startswith(delim, i):
            if money and ((i > 0 and F[i - 1].isspace()) or (i + 1 < n and F[i + 1].isdigit())):
                return -1
            return i
        if c == '\\':
            i += 1
        elif c == '{':
            brace += 1
        elif c == '}':
            brace -= 1
        i += 1
    return -1


def scan(F, tags, idx):
    spans, unpaired = [], []
    pos, n = 0, len(F)
    while pos < n:
        c = F[pos]
        if c == PH:
            tg = tags[idx[pos]]
            if tg[3] == 'code' and not tg[2]:
                q = pos + 1
                while q < n and not (F[q] == PH and tags[idx[q]][3] == 'code' and tags[idx[q]][2]):
                    q += 1
                pos = q + 1
            else:
                pos += 1
        elif c == '\\':
            pos += 2
        elif c == '$':
            d = '$$' if F.startswith('$$', pos) else '$'
            money = d == '$' and pos + 1 < n and F[pos + 1].isdigit()
            e = find_end(F, pos + len(d), d, money)
            if e < 0:
                unpaired.append((pos, d))
                pos += len(d)
            else:
                spans.append((pos, e, d))
                pos = e + len(d)
        else:
            pos += 1
    return spans, unpaired


def balanced_end(s, i):
    depth = 1
    while i < len(s):
        c = s[i]
        if c == '\\':
            i += 1
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def brace_balance(s):
    depth, i = 0, 0
    while i < len(s):
        c = s[i]
        if c == '\\':
            i += 1
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def clip(s, n=90):
    s = s.replace(PH, '~').replace(USD, '$').replace('\r', ' ').replace('\n', ' ')
    return s if len(s) <= n else s[:n] + '...'


def check_span(inner, has_tag):
    """Yield (kind, detail) for one math span (inner text, PH = an inline tag)."""
    if has_tag:
        yield 'tag-in-math', inner
    if re.search(r'<(?=\S)', inner):
        yield 'raw-lt', inner
    for m in TEXT_CMD.finditer(inner):
        end = balanced_end(inner, m.end())
        if end < 0:
            continue
        body = inner[m.end():end]
        if re.search(r'(?<!\\)_|(?<![\\&])#', body):
            yield 'text-underscore', inner
            break
    if not brace_balance(inner):
        yield 'unbalanced-braces', inner
    if re.search(r'(?<!\\)%', inner):
        yield 'percent', inner
    if re.search(r'\\left\{|\\right\}', inner):
        yield 'left-right-brace', inner
    for em in re.finditer(r'\\begin\{(matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|smallmatrix|cases|rcases|dcases|array|aligned|align|alignat|gathered|gather|split|eqnarray)\}(.*?)\\end\{\1\}', inner, re.S):
        if re.search(r'(?<!\\)\\ ', em.group(2)):
            yield 'backslash-space-in-env', inner
            break
    if '\\begin{' in inner:
        if re.search(r'(?<!\\)\\\\(?![\\\s])[A-Za-z]', inner) or re.search(r'(?<!\\)\\(?!\\)[0-9]', inner):
            yield 'glued-row-break', inner
        for m in re.finditer(r'(?<!\\)\\(?!\\)([A-Za-z]{1,2})(?![A-Za-z])', inner):
            if m.group(1) not in SHORT_CMDS:
                yield 'glued-row-break', inner
                break
    elif re.search(r'(?<!\\)\\\\(?=[A-Za-z])', inner):
        yield 'doubled-backslash', inner


def stray_lt_text(text):
    for m in re.finditer(r'<([A-Za-z]+)', text):
        if m.group(1).lower() not in KNOWN_TAGS:
            yield m.group(0)


def check_document(doc):
    """Return a list of (kind, snippet)."""
    out = []
    b0 = doc.find('<body')
    body = doc[b0:] if b0 >= 0 else doc
    segs, pos = [], 0
    for m in PROTECTED.finditer(body):
        segs.append(body[pos:m.start()])
        pos = m.end()
    segs.append(body[pos:])
    has_math = False
    dd = 0
    for seg in segs:
        plain = re.sub(r'<code[^>]*>.*?</code>', '', seg, flags=re.S)
        dd += plain.replace(USD_HTML, '').count('$$')
        # leftover markdown in prose (outside code and math)
        prose = re.sub(r'\$\$.*?\$\$|\$[^$\n]+\$', '', plain, flags=re.S)
        for m in re.finditer(r'\*\*[^*\n]{1,120}\*\*|\[[^\]\n]{1,80}\]\(https?://[^)\n]*\)|<p>\s*- \S', prose):
            out.append(('markdown', clip(prose[max(0, m.start() - 20):m.end() + 20])))
        for blk in blocks(tokenise(seg)):
            F, tags, idx = flat(blk)
            for t in stray_lt_text(''.join(ch for ch in F if ch != PH)):
                pass
            if '$' not in F:
                for m in re.finditer(r'<(?=[A-Za-z])', F):
                    name = re.match(r'[A-Za-z]+', F[m.end():]).group(0)
                    if name.lower() not in KNOWN_TAGS:
                        out.append(('tag-text', clip(F[m.start():m.start() + 40])))
                continue
            spans, unpaired = scan(F, tags, idx)
            in_span = set()
            for a, e, d in spans:
                has_math = True
                in_span.update(range(a, e + len(d)))
                inner = F[a + len(d):e]
                for kind, detail in check_span(inner, PH in inner):
                    out.append((kind, clip(d + detail + d)))
            # text nodes: a PH outside a span cuts the node; inside a span only a kept (non code/em/strong) tag
            chunk, cid = {}, 0
            for p, ch in enumerate(F):
                if ch == PH:
                    cid += 1
                chunk[p] = cid
            ndollar = {}
            for p, ch in enumerate(F):
                if ch == '$':
                    ndollar[chunk[p]] = ndollar.get(chunk[p], 0) + 1
            for p, d in unpaired:
                if d == '$$':
                    out.append(('unpaired-$$', clip(F[max(0, p - 25):p + 50])))
                elif ndollar.get(chunk[p], 0) > 1:
                    out.append(('dollar-shares-node', clip(F[max(0, p - 25):p + 50])))
            # raw "<" + letters outside math that is not a known tag
            text_only = []
            last = 0
            for a, e, d in spans:
                text_only.append(F[last:a])
                last = e + len(d)
            text_only.append(F[last:])
            for piece in text_only:
                for m in re.finditer(r'<([A-Za-z]+)', piece):
                    if m.group(1).lower() not in KNOWN_TAGS:
                        out.append(('tag-text', clip(piece[m.start():m.start() + 40])))
    if dd % 2:
        out.append(('odd-$$', '%d occurrences of $$ in the article text' % dd))
    if has_math:
        m = re.search(r'renderMathInElement\s*\(\s*document\.body\s*,\s*\{\s*delimiters\s*:\s*(\[.*?\])\s*,', doc, re.S)
        if not m:
            out.append(('delimiters', 'page has math but no renderMathInElement(document.body, {delimiters: ...})'))
        else:
            for dm in re.finditer(r"(?:left|right)\s*:\s*'(\\{1,2})([\[\]()])'", m.group(1)):
                if len(dm.group(1)) == 1:
                    out.append(('delimiters', "single-backslash delimiter '\\%s'" % dm.group(2)))
    return out


def main(argv):
    quiet = '--quiet' in argv
    args = [a for a in argv if not a.startswith('--')]
    if len(args) != 1:
        print('usage: python -I check_math.py [--quiet] <blog_dir>')
        return 2
    files = sorted(glob.glob(os.path.join(args[0], 'dia-*', 'index.html')),
                   key=lambda p: int(os.path.basename(os.path.dirname(p)).split('-')[1]))
    total, bad = {}, 0
    for f in files:
        with open(f, encoding='utf-8', newline='') as fh:
            doc = fh.read()
        found = check_document(doc)
        name = os.path.basename(os.path.dirname(f))
        if found:
            bad += 1
        for kind, snippet in found:
            total[kind] = total.get(kind, 0) + 1
            if not quiet:
                print('%s: %s: %s' % (name, kind, snippet.encode('ascii', 'replace').decode()))
    print('articles checked: %d, articles with findings: %d, findings: %d' % (len(files), bad, sum(total.values())))
    for k in sorted(total):
        print('  %-18s %d' % (k, total[k]))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
