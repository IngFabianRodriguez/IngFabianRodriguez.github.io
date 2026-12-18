#!/usr/bin/env python3
"""fix_math.py - repair FORMAT defects (math rendering) in the static blog articles.

Stdlib only. Run it in isolated mode:

    python -I blog/_pipeline/fix_math.py [--dry-run] [--quiet] <blog_dir>

It rewrites ``<blog_dir>/dia-*/index.html`` in place (UTF-8, line endings kept)
and prints one line per changed file with a per-class count. It is idempotent:
a second run over its own output changes nothing.

The articles are rendered in the browser by KaTeX auto-render (delimiters
``$$..$$``, ``$..$``, ``\\[..\\]``, ``\\(..\\)``). Auto-render works on DOM text
nodes, so an HTML element that a Markdown converter left *inside* a formula
splits it and the raw LaTeX stays on screen. The script only edits math spans
(paired like auto-render does, but transparent to inline tags and never
crossing a block tag) and never touches <script>, <style>, <pre>, <textarea>,
<title> or comments.

Classes (the key of the per-file report):

  code_unwrap     ``$<code>x</code>$``                  -> ``$x$``
  em_us / em_st   ``<em>`` left by ``_`` / ``*`` in math -> the character
  strong_us/_st   ``<strong>`` left by ``__`` / ``**``   -> the characters
  lt_escape       raw ``<`` + non-space in math (``x_{<t}``) -> ``&lt;``
  text_escape     ``\\text{a_b}``, ``\\text{# n}``   -> ``\\text{a\\_b}``, ``\\text{\\# n}``
  percent         ``%`` (a TeX comment)                 -> ``\\%``
  left_right      ``\\left{`` / ``\\right}``              -> ``\\left\\{`` / ``\\right\\}``
  row_break       row break ``\\\\`` glued to the next cell or half eaten, in
                  matrices / cases / align
  double_bs       ``\\\\theta`` (doubled backslash)       -> ``\\theta``
  delimiters      ``left: '\\['`` in renderMathInElement -> ``'\\\\['``
  money           a stray ``$`` (a price) that would pair with a formula
                  -> ``<span class="usd">$</span>``.  Auto-render has no escape
                  for an opening delimiter: ``\\$`` still opens math and shows
                  the backslash, so the dollar sign is isolated in its own node.
  ident_underscore ``$max_depth$``                    -> ``$\\text{max\\_depth}$``
  zwsp / br_removed  zero-width space / ``<br>`` pasted inside a formula -> removed
  lt_text         raw ``<`` + letters outside math that the browser reads as an
                  unknown tag and swallows (``<code><pad></code>``) -> ``&lt;``

What the rules cannot decide is printed as ``REVIEW`` lines.
"""
import glob
import os
import re
import sys
from collections import Counter

PH = '\ue000'     # one inline HTML tag inside a block
USD = '\ue001'    # the money wrapper span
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
ENV = re.compile(r'\\begin\{')
ROW_ENVS = ('matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|smallmatrix|cases|rcases|dcases|array|aligned|align|alignat|'
            'gathered|gather|split|eqnarray')
TEXT_CMD = re.compile(r'\\(?:text|textbf|textit|texttt|textrm|textsf|textnormal|mbox|hbox)\s*\{')
# control sequences of one or two letters that really exist in KaTeX
SHORT_CMDS = {
    'to', 'in', 'ni', 'pi', 'mu', 'nu', 'xi', 'Pi', 'Xi', 'Re', 'Im', 'wp', 'ne', 'le', 'ge', 'gg', 'll', 'lg', 'ln', 'mp',
    'pm', 'bf', 'it', 'rm', 'sf', 'tt', 'cr', 'if', 'Pr', 'gt', 'lt', 'aa', 'AA', 'ae', 'AE', 'oe', 'OE', 'ss', 'th', 'TH',
    'dj', 'DJ', 'ng', 'NG', 'dh', 'DH', 'i', 'j', 'l', 'L', 'o', 'O',
}


# ---------------------------------------------------------------------------------------------------------------------
# HTML tokenising. Strict: only well-formed, known HTML elements are tags, so ``x_{<t}`` is plain text.
# ---------------------------------------------------------------------------------------------------------------------
def tokenise(seg):
    seg = seg.replace(USD_HTML, USD)      # the money wrapper is plain text for the scanner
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


def flat(toks):
    """Tokens of one block -> (string with PH per inline tag, tag list, PH position -> tag index)."""
    parts, tags, idx = [], [], {}
    n = 0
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


# ---------------------------------------------------------------------------------------------------------------------
# math span detection: auto-render pairing, transparent to inline tags
# ---------------------------------------------------------------------------------------------------------------------
def find_end(F, i, delim, money):
    n = len(F)
    brace = 0
    while i < n:
        c = F[i]
        if brace <= 0 and F.startswith(delim, i):
            if money and ((i > 0 and F[i - 1].isspace()) or (i + 1 < n and F[i + 1].isdigit())):
                return -1          # "$5 y $10": the second $ is not a closing delimiter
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
    """Return (spans, unpaired): spans are (start, end, delim) with positions of the delimiters."""
    spans, unpaired = [], []
    pos, n = 0, len(F)
    while pos < n:
        c = F[pos]
        if c == PH:
            tg = tags[idx[pos]]
            if tg[3] == 'code' and not tg[2]:          # real inline code is opaque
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


# ---------------------------------------------------------------------------------------------------------------------
# LaTeX level repairs (plain LaTeX text)
# ---------------------------------------------------------------------------------------------------------------------
def balanced_end(s, i):
    """s[i] follows an opening brace: index of its closing brace, or -1."""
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


def fix_text_underscores(s, st):
    out, pos = [], 0
    for m in TEXT_CMD.finditer(s):
        if m.start() < pos:
            continue
        end = balanced_end(s, m.end())
        if end < 0:
            continue
        body = s[m.end():end]
        new, n = re.subn(r'(?<!\\)_|(?<![\\&])#', lambda m: '\\' + m.group(0), body)
        if n:
            st['text_escape'] += n
            out.append(s[pos:m.end()])
            out.append(new)
            pos = end
    out.append(s[pos:])
    return ''.join(out)


IDENT = re.compile(r'(?<![\\A-Za-z0-9_{])([A-Za-z]{3,}(?:_[A-Za-z]{2,})+)(?![A-Za-z{_])')


def fix_identifiers(s, st):
    """``$max_depth$`` is read as max with the subscript d followed by "epth": typeset the identifier as text."""
    out, pos = [], 0
    for m in TEXT_CMD.finditer(s):
        end = balanced_end(s, m.end())
        if m.start() < pos or end < 0:
            continue
        out.append(IDENT.sub(ident_text(st), s[pos:m.end()]))
        out.append(s[m.end():end])
        pos = end
    out.append(IDENT.sub(ident_text(st), s[pos:]))
    return ''.join(out)


def ident_text(st):
    def repl(m):
        st['ident_underscore'] += 1
        return '\\text{' + m.group(1).replace('_', '\\_') + '}'
    return repl


def fix_latex(s, st):
    s, n1 = re.subn(r'\\left\{', r'\\left\\{', s)          # the converter ate the backslash of \{ and \}
    s, n2 = re.subn(r'\\right\}', r'\\right\\}', s)
    st['left_right'] += n1 + n2
    s, n = re.subn(r'(?<!\\)%', r'\\%', s)                  # % starts a TeX comment
    st['percent'] += n
    s = fix_text_underscores(s, st)
    s = fix_identifiers(s, st)
    if ENV.search(s):
        def glued(m):                                        # "\\frac" -> "\\ \frac"
            st['row_break'] += 1
            word = m.group(1)
            return '\\\\ ' + word if (len(word) <= 2 and word not in SHORT_CMDS) else '\\\\ \\' + word
        s = re.sub(r'(?<!\\)\\\\(?![\\\s])([A-Za-z]+)', glued, s)

        def lost(m):                                         # "\1", "\0", "\-": the row break lost one backslash
            st['row_break'] += 1
            return '\\\\ ' + m.group(1)
        s = re.sub(r'(?<!\\)\\(?!\\)([0-9]+|-)', lost, s)

        def lost_word(m):                                    # "\a_1", "\T", "\FN": same, before a short word
            word = m.group(1)
            if word in SHORT_CMDS:
                return m.group(0)
            st['row_break'] += 1
            return '\\\\ ' + word
        s = re.sub(r'(?<!\\)\\(?!\\)([A-Za-z]{1,2})(?![A-Za-z])', lost_word, s)

        def spaced(m):                                       # "a \ b" in a matrix/cases: "\\" lost a backslash
            body, n = re.subn(r'(?<!\\)\\ ', lambda _: '\\\\ ', m.group(2))
            st['row_break'] += n
            return '\\begin{' + m.group(1) + '}' + body + '\\end{' + m.group(1) + '}'
        s = re.sub(r'\\begin\{(' + ROW_ENVS + r')\}(.*?)\\end\{\1\}', spaced, s, flags=re.S)
    else:
        s, n = re.subn(r'(?<!\\)\\\\(?=[A-Za-z])', r'\\', s)   # \\theta -> \theta
        st['double_bs'] += n
    s, n = re.subn(r'<(?=\S)', '&lt;', s)                    # "<" + non-space opens a tag for the HTML parser
    st['lt_escape'] += n
    return s


def em_char(left, right):
    """The character an <em>/<strong> replaced: '*' after ^, in {*} or between spaces; '_' otherwise."""
    if left == '^' or (left == '{' and right == '}') or (left.isspace() and right.isspace() and left and right):
        return '*'
    return '_'


def neighbour(F, p, step, lo, hi):
    q = p + step
    while lo <= q < hi and F[q] == PH:
        q += step
    return F[q] if lo <= q < hi else ''


# ---------------------------------------------------------------------------------------------------------------------
# blocks
# ---------------------------------------------------------------------------------------------------------------------
def fix_span(F, tags, idx, a, e, d, st, path, issues):
    """New text for the math span F[a:e+len(d)] (delimiters included)."""
    lo, hi = a + len(d), e
    parts, kept = [], []
    for p in range(lo, hi):
        ch = F[p]
        if ch != PH:
            if ch == '\u200b':                      # zero-width space pasted inside a formula: KaTeX has no glyph for it
                st['zwsp'] += 1
                continue
            parts.append(USD_HTML if ch == USD else ch)
            continue
        tg = tags[idx[p]]
        name = tg[3]
        if name == 'code':
            st['code_unwrap'] += 1
        elif name == 'br':                          # a line break inside a formula is meaningless
            st['br_removed'] += 1
        elif name in ('em', 'strong'):
            c = em_char(neighbour(F, p, -1, lo, hi), neighbour(F, p, 1, lo, hi))
            c = c * 2 if name == 'strong' else c
            st[name[:2 if name == 'em' else 6] + ('_st' if c[0] == '*' else '_us')] += 1
            parts.append(c)
        else:
            kept.append(tg[1])
            parts.append(PH)
            issues.append((path, 'tag %s inside math' % tg[1], F[a:e + len(d)].replace(PH, '~')))
    inner = fix_latex(''.join(parts), st)
    for raw in kept:
        inner = inner.replace(PH, raw, 1)
    return d + inner + d


def stray_lt(text, st):
    """Plain text outside math: "<" + letters that is not a known tag is swallowed by the browser."""
    def repl(m):
        if m.group(1).lower() in KNOWN_TAGS:
            return m.group(0)
        st['lt_text'] += 1
        return '&lt;' + m.group(1)
    return re.sub(r'<([A-Za-z]+)', repl, text)


def process_block(toks, st, path, issues):
    F, tags, idx = flat(toks)
    if '$' not in F and '<' not in F:
        return ''.join(t[1] for t in toks).replace(USD, USD_HTML)
    spans, unpaired = scan(F, tags, idx) if '$' in F else ([], [])

    # stray "$" (prices) that share a text node with another "$" would pair with it: isolate them
    in_span = set()
    for a, e, d in spans:
        in_span.update(range(a, e + len(d)))
    chunk, cid = {}, 0
    for p, ch in enumerate(F):
        if ch == PH and (p not in in_span or tags[idx[p]][3] not in ('code', 'em', 'strong')):
            cid += 1
        chunk[p] = cid
    count = Counter(chunk[p] for p, ch in enumerate(F) if ch == '$')
    money = set()
    for p, d in unpaired:
        ctx = F[max(0, p - 30):p + 50].replace(PH, '~')
        if d == '$' and count[chunk[p]] > 1:
            money.add(p)
            if not (p + 1 < len(F) and F[p + 1].isdigit()):
                issues.append((path, 'stray $ isolated (check)', ctx))
        elif d == '$$':
            issues.append((path, 'unpaired $$', ctx))
        # a lone "$" (a price, a shell variable such as $PATH) in its own text node is rendered as plain text: leave it

    def plain(lo, hi):
        res, run = [], []
        for p in range(lo, hi):
            ch = F[p]
            if ch == PH or ch == USD:
                res.append(stray_lt(''.join(run), st))
                run = []
                res.append(tags[idx[p]][1] if ch == PH else USD_HTML)
            else:
                run.append(ch)
        res.append(stray_lt(''.join(run), st))
        return ''.join(res)

    events = sorted([(a, e, d) for a, e, d in spans] + [(p, p, '') for p in money])
    out, last = [], 0
    for a, e, d in events:
        out.append(plain(last, a))
        if d:
            out.append(fix_span(F, tags, idx, a, e, d, st, path, issues))
            last = e + len(d)
        else:
            out.append(USD_HTML)
            st['money'] += 1
            last = a + 1
    out.append(plain(last, len(F)))
    return ''.join(out)


def process_segment(seg, st, path, issues):
    out, cur = [], []
    for t in tokenise(seg):
        if t[0] == 'g' and t[3] in BLOCK:
            if cur:
                out.append(process_block(cur, st, path, issues))
                cur = []
            out.append(t[1])
        else:
            cur.append(t)
    if cur:
        out.append(process_block(cur, st, path, issues))
    return ''.join(out)


# ---------------------------------------------------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------------------------------------------------
def fix_delimiters(doc, st):
    """renderMathInElement delimiters written with one backslash: JS reads '\\[' as '[' (any bracket is math)."""
    def repl(m):
        if len(m.group(2)) == 2:
            return m.group(0)
        st['delimiters'] += 1
        return m.group(1) + "'\\\\" + m.group(3) + "'"
    return re.sub(r"((?:left|right)\s*:\s*)'(\\{1,2})([\[\]()])'", repl, doc)


def fix_document(doc, path, issues):
    st = Counter()
    doc = fix_delimiters(doc, st)
    b0 = doc.find('<body')
    if b0 < 0:
        return doc, st
    head, body = doc[:b0], doc[b0:]
    local = []
    for _ in range(5):                      # isolating a price can change how the other "$" pair: iterate to a fixpoint
        local = []
        out, pos = [], 0
        for m in PROTECTED.finditer(body):
            out.append(process_segment(body[pos:m.start()], st, path, local))
            out.append(m.group(0))
            pos = m.end()
        out.append(process_segment(body[pos:], st, path, local))
        new_body = ''.join(out)
        if new_body == body:
            break
        body = new_body
    issues.extend(local)                    # findings of the last (stable) pass only
    return head + body, st


def main(argv):
    dry = '--dry-run' in argv
    quiet = '--quiet' in argv
    args = [a for a in argv if not a.startswith('--')]
    if len(args) != 1:
        print('usage: python -I fix_math.py [--dry-run] [--quiet] <blog_dir>')
        return 2
    files = sorted(glob.glob(os.path.join(args[0], 'dia-*', 'index.html')))
    total, changed, issues = Counter(), 0, []
    for f in files:
        with open(f, encoding='utf-8', newline='') as fh:
            doc = fh.read()
        new, st = fix_document(doc, f, issues)
        if new != doc:
            changed += 1
            if not dry:
                with open(f, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(new)
            if not quiet:
                print('%s: %s' % (os.path.basename(os.path.dirname(f)),
                                  ', '.join('%s=%d' % kv for kv in sorted(st.items()) if kv[1])))
        total.update({k: v for k, v in st.items() if v})
    for path, what, snippet in issues:
        print('REVIEW %s: %s: %s' % (os.path.basename(os.path.dirname(path)), what,
                                     snippet.replace('\r', ' ').replace('\n', ' ').encode('ascii', 'replace').decode()))
    print('files scanned: %d, files changed: %d%s' % (len(files), changed, ' (dry run)' if dry else ''))
    for k, v in sorted(total.items()):
        print('  %-16s %d' % (k, v))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
