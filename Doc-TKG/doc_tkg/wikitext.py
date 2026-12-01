"""Wikitext -> structured document parts (sections, infobox, tables, sentence claims,
citations, wikilink entities, quantities). Regex-based and deterministic on purpose.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REF_RE = re.compile(r"<ref\b[^>]*?/>|<ref\b[^>]*>.*?</ref>", re.S | re.I)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
WIKILINK_RE = re.compile(r"\[\[([^\]\[|#]+)(?:#[^\]\[|]*)?(?:\|([^\]\[]*))?\]\]")
NS_PREFIX = re.compile(r"^(file|image|category|wikipedia|help|template|talk|user|portal|special|media|wp|wikt|commons|[a-z]{2,3}):", re.I)
ACADEMIC_RE = re.compile(r"\{\{\s*cite[ _]*(journal|arxiv|pmid|biorxiv|medrxiv)|\bdoi\s*[=:|]|\bpmid\s*[=:|]|\bpmc\s*[=:|]|\barxiv\s*[=:|]|\{\{\s*doi\s*\|", re.I)
ID_PATTERNS = [
    ("doi", re.compile(r"\bdoi\s*[=:|]\s*(10\.[^\s|}<]+)", re.I)),
    ("pmid", re.compile(r"\bpmid\s*[=:|]\s*(\d+)", re.I)),
    ("pmc", re.compile(r"\bpmc\s*[=:|]\s*(?:PMC)?(\d+)", re.I)),
    ("arxiv", re.compile(r"\barxiv\s*[=:|]\s*([^\s|}<]+)", re.I)),
]
TITLE_RE = re.compile(r"\btitle\s*=\s*([^|}]+)", re.I)
NAME_RE = re.compile(r"\bname\s*=\s*\"?([^\"\s/>]+)", re.I)
SENT_SPLIT = re.compile(
    r"(?<!\bal\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bDr\.)(?<!\bvs\.)(?<!\bFig\.)(?<!\bapprox\.)"
    r"(?<=[.!?»])\s+(?=[A-Z0-9\[«\"'(])"
)
UNITS = (r"%|percent|per cent|mg|µg|μg|ug|kg|g|ml|mL|l|L|nm|μm|µm|mm|cm|km|m|Hz|kHz|MHz|GHz|°C|°F|K|mol|mM|µM|μM|nM|kDa|Da|bp|kb|Mb|GB|MB|"
         r"years?|days?|hours?|minutes?|seconds?|min|ms|times|-fold|fold|[Mm]illion|[Bb]illion|mph|km/h|kcal|eV|J|W|V|A")
QTY_RE = re.compile(rf"(?<![\w.])(\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?({UNITS})?(?![\w])")
YEAR_RE = re.compile(r"(?<![\d.])(1[0-9]{3}|20[0-9]{2}|2100)(?![\d])")
MONTHS = "january february march april may june july august september october november december".split()
ETAL_RE = re.compile(r"\b[A-Z][a-zA-Z'\-]+(?:\s+(?:and|&)\s+[A-Z][a-zA-Z'\-]+)?\s+et\s+al\b")
HEAD_LINE = re.compile(r"^(={2,6})\s*(.*?)\s*\1\s*$")


YEAR_ANY = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
VOLPAGES = re.compile(r"\b\d{1,4}\s*(?:\(\d{1,3}\))?\s*[:;,]\s*[Ee]?\d{1,6}\s*[\u2013\u2014\-]\s*\d{1,6}\b")      # 74(12): 5463-5467 ; 40:80-101
JOURNAL = re.compile(r"\b(J\.|Proc\.?|Journal|Nature|Science|Cell|Lancet|PNAS|Neuron|Rev\.?|Reviews?|Annu\.?|Annals?|Biochem\w*|Neurosci\w*|"
                     r"Physiol\w*|Genet\w*|Biol\w*|Med\w*|Psychol\w*|Brain|Trends|Curr\.|Mol\.|Proceedings|Bulletin|Sleep|Circulation|Endocrin\w*|Dermatol\.?)\b")
AUTHORS = re.compile(r"\bet\s+al\b|\b[A-Z][a-zA-Z'\-]+,?\s+(?:[A-Z]\.?\s?){1,3}[,.]|\b[A-Z][a-z]+\s+[A-Z]{1,3}[,.]")
NON_ACADEMIC_TPL = re.compile(r"\{\{\s*cite[ _]*(web|news|book|press release|magazine|episode|av media|interview)", re.I)
BIBLIO_SEC = re.compile(r"^(references?|bibliography|literature|further reading|sources|notes|selected (?:publications|works)|publications)$", re.I)


def looks_academic(text: str) -> bool:
    """Free-text journal citation without cite-journal/DOI: year + (vol:pages with journal/authors, or journal + authors)."""
    if not YEAR_ANY.search(text):
        return False
    vp, jr, au = bool(VOLPAGES.search(text)), bool(JOURNAL.search(text)), bool(AUTHORS.search(text))
    return (vp and (jr or au)) or (jr and au)


def norm_entity(t: str) -> str:
    """Canonical surface form: NFKC, casefold, '_' and punctuation -> space (parentheses kept: they carry the qualifier)."""
    import unicodedata
    t = unicodedata.normalize("NFKC", t).replace("_", " ").casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s()]", " ", t)).strip()


@dataclass
class Citation:
    key: str
    academic: bool
    raw: str = ""


@dataclass
class Claim:
    idx: int
    text: str                 # cleaned plain text (evidence span shown to humans / LLMs)
    raw: str                  # raw wikitext of the sentence (provenance span)
    entities: list = field(default_factory=list)   # normalized wikilink targets
    links: list = field(default_factory=list)      # (target, label) pairs
    citations: list = field(default_factory=list)
    quantities: list = field(default_factory=list)
    kind: str = "sentence"    # sentence | infobox | table
    attribute: str | None = None
    value: str | None = None


def _strip_templates(s: str) -> str:
    prev = None
    while prev != s:
        prev, s = s, re.sub(r"\{\{[^{}]*\}\}", "", s)
    return s


def citation_from_ref(raw: str, named_defs: dict) -> Citation | None:
    academic = bool(ACADEMIC_RE.search(raw))
    if not academic and not NON_ACADEMIC_TPL.search(raw):
        academic = looks_academic(re.sub(r"'{2,}|<[^>]+>|\{\{|\}\}", " ", raw))
    for kind, pat in ID_PATTERNS:
        m = pat.search(raw)
        if m:
            return Citation(f"{kind}:{m.group(1).lower().rstrip('.,')}", True, raw)
    nm = NAME_RE.search(raw[: raw.find(">") + 1] if ">" in raw else raw)
    if raw.rstrip().endswith("/>"):  # re-use of a named ref: resolve to the definition, else no new source
        return named_defs.get(nm.group(1)) if nm and nm.group(1) in named_defs else None
    t = TITLE_RE.search(raw)
    body = re.sub(r"<[^>]+>", "", raw)
    base = norm_entity(t.group(1)) if t else norm_entity(re.sub(r"[^\w ]+", " ", body))[:120]
    return Citation(f"src:{base}", academic, raw)


def _resolve_refs(s: str):
    refs: list[str] = []

    def _stash(m):
        refs.append(m.group(0))
        return f"«R{len(refs) - 1}»"

    s = REF_RE.sub(_stash, s)
    named: dict[str, Citation] = {}
    for r in refs:
        c = citation_from_ref(r, named)
        nm = NAME_RE.search(r[: r.find(">") + 1] if ">" in r else r)
        if c is not None and nm and not r.rstrip().endswith("/>"):
            named[nm.group(1)] = c
    return s, [citation_from_ref(r, named) for r in refs]


def _inline(no_ref: str):
    links = []
    for m in WIKILINK_RE.finditer(no_ref):
        tgt = m.group(1).strip()
        if NS_PREFIX.match(tgt) and ":" in tgt:
            continue
        links.append((tgt, (m.group(2) or m.group(1)).strip()))
    plain = WIKILINK_RE.sub(lambda m: (m.group(2) or m.group(1)), no_ref)
    plain = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", plain)
    plain = re.sub(r"<[^>]+>", "", plain)
    plain = re.sub(r"'{2,}", "", plain)
    return re.sub(r"\s+", " ", plain).strip(), links


def extract_quantities(text: str) -> list[str]:
    out = []
    for m in QTY_RE.finditer(text):
        num, unit = m.group(1).replace(",", ""), (m.group(2) or "")
        val = float(num)
        tail = text[m.end(): m.end() + 12].lower().strip()
        head = text[max(0, m.start() - 10): m.start()].lower().strip()
        if not unit:
            is_year = "." not in num and 1000 <= val <= 2100
            near_month = any(tail.startswith(mo) for mo in MONTHS) or any(head.endswith(mo) for mo in MONTHS)
            if is_year or near_month or ("." not in num and val < 10):
                continue
        out.append(f"{num}{unit.lower()}")
    return out


def extract_years(text: str) -> list[int]:
    return sorted({int(y) for y in YEAR_RE.findall(text)})


def researcher_mentions(text: str) -> list[str]:
    return [m.group(0) for m in ETAL_RE.finditer(text)]


def parse_section(wikitext: str) -> list[Claim]:
    """Sentence claims of one section body (infobox/tables must already be removed)."""
    s = COMMENT_RE.sub("", wikitext or "")
    s, cits = _resolve_refs(s)
    s = _strip_templates(s)
    s = re.sub(r"^\s*(?:\{\||\|\}|\|-|[!|]).*$", "", s, flags=re.M)
    s = re.sub(r"^[\s*#:;]+", "", s, flags=re.M)
    claims: list[Claim] = []
    for p in [p for p in re.split(r"\n", s) if p.strip()]:
        for sent in SENT_SPLIT.split(p.strip()):
            sent = sent.strip()
            if not sent:
                continue
            rids = [int(x) for x in re.findall(r"«R(\d+)»", sent)]
            plain, links = _inline(re.sub(r"«R\d+»", "", sent))
            if len(plain) < 3 or not re.search(r"[A-Za-z]", plain):
                continue
            claims.append(Claim(
                idx=len(claims), text=plain, raw=sent, links=links,
                entities=[norm_entity(t) for t, _ in links],
                citations=[cits[i] for i in rids if i < len(cits) and cits[i] is not None],
                quantities=extract_quantities(plain)))
    return claims


def extract_infobox(text: str):
    """Pull top-level {{Infobox ...}} templates out; each |key = value becomes an `infobox` claim."""
    items, spans = [], []
    for m in re.finditer(r"\{\{\s*infobox", text, re.I):
        if spans and m.start() < spans[-1][1]:
            continue
        depth, j = 0, m.start()
        while j < len(text):
            if text.startswith("{{", j):
                depth += 1; j += 2
            elif text.startswith("}}", j):
                depth -= 1; j += 2
                if depth == 0:
                    break
            else:
                j += 1
        spans.append((m.start(), j))
        for line in text[m.start():j].splitlines():
            mm = re.match(r"^\s*\|\s*([^=|{}]+?)\s*=\s*(.*)$", line)
            if not mm or not mm.group(2).strip():
                continue
            key, val = mm.group(1).strip(), mm.group(2).strip()
            val, cits = _resolve_refs(val)
            plain, links = _inline(_strip_templates(re.sub(r"«R\d+»", "", val)))
            if not plain:
                continue
            attr = re.sub(r"\W+", "_", key.casefold()).strip("_")
            items.append(Claim(
                idx=-1, text=f"{key}: {plain}", raw=line.strip(), links=links,
                entities=[norm_entity(t) for t, _ in links],
                citations=[c for c in cits if c is not None],
                quantities=extract_quantities(plain), kind="infobox", attribute=attr, value=plain))
    for a, b in reversed(spans):
        text = text[:a] + text[b:]
    return items, text


def extract_tables(text: str):
    """Simple {| wikitable |} support: each data row becomes one `table` claim 'header: cell; ...'."""
    items = []

    def _tbl(m):
        headers, rows, cur = [], [], None
        for line in m.group(1).splitlines():
            line = line.strip()
            if line.startswith("!"):
                headers += [h.strip() for h in re.split(r"!!|\|\|", line.lstrip("!"))]
            elif line.startswith("|-"):
                if cur:
                    rows.append(cur)
                cur = []
            elif line.startswith("|") and not line.startswith("|}") and not line.startswith("|+"):
                cells = [c.split("|")[-1].strip() for c in line.lstrip("|").split("||")]
                if cur is None:
                    cur = []
                cur.extend(cells)
        if cur:
            rows.append(cur)
        for row in rows:
            cells = []
            for k, c in enumerate(row):
                c, cits = _resolve_refs(c)
                plain, links = _inline(re.sub(r"«R\d+»", "", c))
                cells.append((headers[k] if k < len(headers) else f"col{k+1}", plain, links, cits))
            text_row = "; ".join(f"{h}: {v}" for h, v, _, _ in cells if v)
            if not text_row:
                continue
            links = [l for _, _, ls, _ in cells for l in ls]
            items.append(Claim(idx=-1, text=text_row, raw=text_row, links=links,
                               entities=[norm_entity(t) for t, _ in links],
                               citations=[c for _, _, _, cs in cells for c in cs if c is not None],
                               quantities=extract_quantities(text_row), kind="table",
                               attribute=re.sub(r"\W+", "_", cells[0][1].casefold()).strip("_") if cells else None))
        return ""

    return items, re.sub(r"\{\|(.*?)\n\|\}", _tbl, text, flags=re.S)


def extract_bibliography(body: str):
    """Academic list items ('* Author. Title. Journal 2001;12:1-9' or '* {{cite journal ...}}') of reference-like sections
    become `reference` claims carrying one academic Citation (no wikilinks/quantities: they must not trigger labels 9/10)."""
    items, keep = [], []
    for line in body.splitlines():
        m = re.match(r"^\s*[*#]+\s*(.+)$", line)
        if m:
            raw = m.group(1).strip()
            flat = re.sub(r"'{2,}|<[^>]+>|\{\{|\}\}", " ", raw)
            if (ACADEMIC_RE.search(raw) or looks_academic(flat)) and not NON_ACADEMIC_TPL.search(raw):
                c = citation_from_ref(raw, {})
                if c is not None:
                    t = TITLE_RE.search(raw)
                    plain, _ = _inline(_strip_templates(raw))
                    text = plain or (t.group(1).strip() if t else raw[:120])
                    items.append(Claim(idx=-1, text=text, raw=raw, citations=[Citation(c.key, True, raw)], kind="reference"))
                    continue
        keep.append(line)
    return items, "\n".join(keep)


def split_sections(text: str, default: str = "(Top)"):
    """[(section path 'A > B', body)] with heading hierarchy."""
    out, stack, buf, cur = [], [], [], default
    for line in (text or "").splitlines():
        m = HEAD_LINE.match(line)
        if m:
            out.append((cur, "\n".join(buf)))
            level, title = len(m.group(1)), m.group(2)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            cur, buf = " > ".join(t for _, t in stack), []
        else:
            buf.append(line)
    out.append((cur, "\n".join(buf)))
    return [(p, b) for p, b in out if b.strip()]


def parse_revision_text(text: str, default_section: str = "(Top)"):
    """Whole revision -> [(section_path, [Claim...])]; infobox/table rows are appended as extra claims."""
    res = []
    for path, body in split_sections(COMMENT_RE.sub("", text or ""), default_section):
        info, body = extract_infobox(body)
        tabs, body = extract_tables(body)
        refs = []
        if BIBLIO_SEC.match(path.split(" > ")[-1].strip()):
            refs, body = extract_bibliography(body)
        claims = parse_section(body)
        for it in info + tabs + refs:
            it.idx = len(claims)
            claims.append(it)
        res.append((path, claims))
    return res
