"""Anonimiza coautores nos arquivos publicados: nome completo -> iniciais.

- Texto (Markdown, notebooks): troca direta antes da conversão.
- PDF: redação real com PyMuPDF (o texto é removido do arquivo, não só coberto),
  e as iniciais são escritas no lugar. Metadados (Author etc.) também são limpos.
Os arquivos originais nunca são alterados: só as cópias do site.
"""
import re
import unicodedata
from pathlib import Path


def initials(name: str) -> str:
    return " ".join(w[0].upper() + "." for w in name.split() if w[0].isalpha())


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def self_name() -> str | None:
    """Nome completo da autora (portfolio.json: autora_completa): sempre listado primeiro."""
    import json
    try:
        return json.loads((Path(__file__).parent / "portfolio.json").read_text(encoding="utf-8")).get("autora_completa")
    except (OSError, ValueError):
        return None


def _name_re(name):
    return r"\s+".join(re.escape(w) for w in name.split())


def self_first(text: str, names: list[str]) -> str:
    """'A, B and Eu' -> 'Eu, A and B' (antes de anonimizar, com os nomes completos)."""
    me = self_name()
    if not me or not names:
        return text
    item = "(?:" + "|".join(_name_re(n) for n in [me] + names) + ")"
    sep = r"(?:\s*,\s*and\s+|\s*,\s*|\s+and\s+)"
    run = re.compile(rf"(?<!\w){item}(?:{sep}{item})+(?!\w)")

    def fix(m):
        items = re.split(sep, m.group(0))
        norm = lambda x: re.sub(r"\s+", " ", x).strip()
        mine = [x for x in items if norm(x) == me]
        if not mine or norm(items[0]) == me:
            return m.group(0)
        others = [norm(x) for x in items if norm(x) != me]
        rest = others[0] if len(others) == 1 else ", ".join(others[:-1]) + " and " + others[-1]
        return me + ", " + rest if len(others) > 1 else me + " and " + rest

    return run.sub(fix, text)


def initials_in(name: str, names: list[str]) -> str:
    """Iniciais de `name`; se for só o primeiro nome de um coautor da lista, usa as iniciais completas dele."""
    if len(name.split()) == 1:
        full = [n for n in names if len(n.split()) > 1 and _fold(n.split()[0]) == _fold(name)]
        if len(full) == 1:
            return initials(full[0])
    return initials(name)


def anonymize_text(text: str, names: list[str]) -> str:
    text = self_first(text, names)
    for name in names:
        words = name.split()
        pat = r"(?<!\w)" + r"\s+".join(re.escape(w) for w in words) + r"(?!\w)"
        text = re.sub(pat, initials_in(name, names), text)
    return text


def _load_pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import glob
        import sys
        for sp in glob.glob(str(Path(__file__).parent / ".venv/lib/python*/site-packages")):
            sys.path.append(sp)
        import pymupdf  # noqa: F811
        return pymupdf


def _style_at(page, rect):
    """Fonte base-14 e cor parecidas com as do texto original naquele ponto."""
    best = None
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for sp in l["spans"]:
                r = sp["bbox"]
                if r[0] <= rect.x1 and r[2] >= rect.x0 and r[1] <= rect.y1 and r[3] >= rect.y0:
                    best = sp
                    break
            if best: break
        if best: break
    if not best:
        return "helv", (0, 0, 0)
    name, flags = best["font"].lower(), best["flags"]
    serif = (bool(flags & 4) and "biolinum" not in name) or any(k in name for k in ("times", "serif", "roman", "cmr", "cmti", "lmroman", "georgia", "garamond", "cambria"))
    italic = bool(flags & 2) or "italic" in name or "oblique" in name or "cmti" in name
    bold = bool(flags & 16) or "bold" in name
    font = {(True, False, False): "tiro", (True, True, False): "tiit", (True, False, True): "tibo", (True, True, True): "tibi",
            (False, False, False): "helv", (False, True, False): "heit", (False, False, True): "hebo", (False, True, True): "hebi"}[(serif, italic, bold)]
    c = best["color"]
    return font, ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255)


def _font_for(span):
    name, flags = span["font"].lower(), span["flags"]
    serif = (bool(flags & 4) and "biolinum" not in name) or any(k in name for k in ("times", "serif", "roman", "cmr", "cmti", "lmroman", "georgia", "garamond", "cambria"))
    italic = bool(flags & 2) or "italic" in name or "oblique" in name or "cmti" in name
    bold = bool(flags & 16) or "bold" in name
    return {(True, False, False): "tiro", (True, True, False): "tiit", (True, False, True): "tibo", (True, True, True): "tibi",
            (False, False, False): "helv", (False, True, False): "heit", (False, False, True): "hebo", (False, True, True): "hebi"}[(serif, italic, bold)]


def _color(span):
    c = span["color"]
    return ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255)


def _rewrite_cover_authors(page, names, pymupdf):
    """Na capa: 'Authors: A, B, C.' (em 1-2 linhas centralizadas) vira uma lista centralizada,
    um autor por linha, já com as iniciais. O que vem logo abaixo desce para abrir espaço."""
    if page.number != 0:
        return 0
    lines = [l for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
             if "".join(sp["text"] for sp in l["spans"]).strip()]
    lines.sort(key=lambda l: (l["bbox"][1], l["bbox"][0]))
    text = lambda l: "".join(sp["text"] for sp in l["spans"]).strip()
    folded = [_fold(n) for n in names]
    me = self_name()
    known = folded + ([_fold(me)] if me else [])
    for i, l in enumerate(lines):
        if re.fullmatch(r"(?i)authors?", text(l)):
            stack = []
            for nxt in lines[i + 1:]:
                prev = stack[-1] if stack else l
                gap_max = max(10, 1.8 * (prev["bbox"][3] - prev["bbox"][1]))
                if nxt["bbox"][1] - prev["bbox"][3] > gap_max or _fold(text(nxt)).rstrip(".,") not in known:
                    break
                stack.append(nxt)
            if not stack or not any(_fold(text(x)).rstrip(".,") in folded for x in stack):
                continue
            order = sorted((text(x).rstrip(".,") for x in stack),
                           key=lambda a: 0 if me and _fold(a) == _fold(me) else 1)
            for x in stack:
                page.add_redact_annot(pymupdf.Rect(x["bbox"]), fill=None)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            for x, a in zip(stack, order):
                sp = x["spans"][0]
                t = anonymize_text(a, names)
                font = _font_for(sp)
                w = pymupdf.get_text_length(t, fontname=font, fontsize=sp["size"])
                cx = (x["bbox"][0] + x["bbox"][2]) / 2
                page.insert_text((cx - w / 2, sp["origin"][1]), t, fontsize=sp["size"], fontname=font, color=_color(sp))
            return len(stack) - 1
        if not re.match(r"(?i)^authors?\s*:", text(l)):
            continue
        block = [l]
        while not text(block[-1]).endswith(".") and i + len(block) < len(lines):
            nxt = lines[i + len(block)]
            if nxt["bbox"][1] - block[-1]["bbox"][3] > 10 or re.match(r"^\w[\w ]{0,20}:", text(nxt)):
                break
            block.append(nxt)
        joined = " ".join(text(b) for b in block)
        if not any(n in _fold(joined) for n in folded):
            return 0
        label, rest = joined.split(":", 1)
        authors = [a.strip().rstrip(".").strip() for a in re.split(r",|\band\b|\by\b", rest)]
        authors = [a for a in authors if a]
        me = self_name()
        authors.sort(key=lambda a: 0 if me and _fold(a) == _fold(me) else 1)  # eu primeiro
        authors = [anonymize_text(a, names) for a in authors]
        first = block[0]
        span_label, span_name = first["spans"][0], first["spans"][-1]
        pitch = (block[1]["bbox"][1] - block[0]["bbox"][1]) if len(block) > 1 else (first["bbox"][3] - first["bbox"][1]) * 1.3
        cx = (first["bbox"][0] + first["bbox"][2]) / 2
        new_lines = [(label.strip() + ":", _font_for(span_label), _color(span_label))] + \
                    [(a, _font_for(span_name), _color(span_name)) for a in authors]
        shift = pitch * (len(new_lines) - len(block))
        # Linhas logo abaixo (ex.: Group, data) descem `shift`, mantendo posição e estilo de cada trecho.
        block_bottom = block[-1]["bbox"][3]
        below = [x for x in lines[i + len(block):] if x["bbox"][1] < block_bottom + 160 and x["bbox"][3] < page.rect.height - 80]
        moved = [(sp, sp["origin"]) for x in below for sp in x["spans"] if sp["text"].strip()]
        for x in block + below:
            page.add_redact_annot(pymupdf.Rect(x["bbox"]), fill=None)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        size = span_name["size"]
        base_y = first["spans"][0]["origin"][1]
        for k, (t, font, color) in enumerate(new_lines):
            w = pymupdf.get_text_length(t, fontname=font, fontsize=size)
            page.insert_text((cx - w / 2, base_y + k * pitch), t, fontsize=size, fontname=font, color=color)
        for sp, (ox, oy) in moved:
            page.insert_text((ox, oy + shift), sp["text"], fontsize=sp["size"], fontname=_font_for(sp), color=_color(sp))
        return len(authors)
    return 0


def _rewrite_author_lists(page, names, pymupdf):
    """Listas de autores sem rótulo: nomes empilhados na capa e a lista no cabeçalho corrido
    ('A, B, Eu, and C'). A autora vai primeiro e os demais ficam só com as iniciais."""
    me = self_name()
    if not me:
        return 0
    folded = [_fold(n) for n in names]
    known = folded + [_fold(me)]
    text = lambda l: "".join(sp["text"] for sp in l["spans"]).strip()
    lines = [l for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) if text(l)]
    lines.sort(key=lambda l: (l["bbox"][1], l["bbox"][0]))
    key = lambda a: 0 if _fold(a) == _fold(me) else 1
    show = lambda a: me if _fold(a) == _fold(me) else anonymize_text(a, names)
    jobs, count = [], 0  # (linha, texto novo, alinhamento)
    if page.number == 0:
        run = []
        for l in lines + [None]:
            if l is not None and _fold(text(l)) in known:
                run.append(l)
                continue
            found = [_fold(text(x)) for x in run]
            if len(run) > 1 and _fold(me) in found and any(f in folded for f in found):
                jobs += [(x, show(a), "center") for x, a in zip(run, sorted((text(x) for x in run), key=key))]
                count += len(run) - 1
            run = []
    for l in lines:
        items = [a.strip() for a in re.split(r",\s*and\s+|,\s*|\s+and\s+", text(l)) if a.strip()]
        if len(items) > 2 and all(_fold(a) in known for a in items) and _fold(me) in map(_fold, items):
            new = [show(a) for a in sorted(items, key=key)]
            right = page.rect.width - l["bbox"][2] < l["bbox"][0]
            jobs.append((l, ", ".join(new[:-1]) + ", and " + new[-1], "right" if right else "left"))
            count += len(items) - 1
    for l, _, _ in jobs:
        page.add_redact_annot(pymupdf.Rect(l["bbox"]), fill=None)
    if jobs:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    for l, t, align in jobs:
        sp = l["spans"][0]
        font, (x0, _, x1, _) = _font_for(sp), l["bbox"]
        w = pymupdf.get_text_length(t, fontname=font, fontsize=sp["size"])
        x = {"left": x0, "right": x1 - w, "center": (x0 + x1 - w) / 2}[align]
        page.insert_text((x, sp["origin"][1]), t, fontsize=sp["size"], fontname=font, color=_color(sp))
    return count


def redact_pdf(src: Path, dest: Path, names: list[str], title: str) -> int:
    """Copia `src` para `dest` com os nomes trocados por iniciais. Devolve quantas trocas fez."""
    pymupdf = _load_pymupdf()
    doc = pymupdf.open(src)
    targets = [([_fold(w) for w in n.split()], n) for n in names]
    total = 0
    for page in doc:
        total += _rewrite_cover_authors(page, names, pymupdf)
        total += _rewrite_author_lists(page, names, pymupdf)
        words = page.get_text("words")  # x0, y0, x1, y1, texto, bloco, linha, n
        clean = [_fold(w[4]).strip(".,;:()") for w in words]
        fills = []
        i = 0
        while i < len(words):
            hit = None
            for toks, name in targets:
                if clean[i:i + len(toks)] == toks:
                    hit = (toks, name)
                    break
            if not hit:
                i += 1
                continue
            toks, name = hit
            run = words[i:i + len(toks)]
            # Agrupa por linha (o nome pode quebrar de linha) e redige cada trecho.
            groups = []
            for w in run:
                if groups and (groups[-1][-1][5], groups[-1][-1][6]) == (w[5], w[6]):
                    groups[-1].append(w)
                else:
                    groups.append([w])
            for g in groups:
                rect = pymupdf.Rect(g[0][:4])
                for w in g[1:]:
                    rect |= pymupdf.Rect(w[:4])
                tail = re.sub(r"^.*?([.,;:)]*)$", r"\1", g[-1][4])  # pontuação final, ex. vírgula
                ini = initials_in(name, names) if len(toks) == 1 else " ".join(w[4][0].upper() + "." for w in g)
                txt = ini + tail.lstrip(".")
                line_words = [w for w in words if (w[5], w[6]) == (g[0][5], g[0][6])]
                # nome sozinho numa linha centralizada na página (ex.: capa) -> centraliza as iniciais
                whole_line = len(line_words) == len(g) and abs((rect.x0 + rect.x1) / 2 - page.rect.width / 2) < 20
                font, color = _style_at(page, rect)
                page.add_redact_annot(rect, fill=(1, 1, 1))
                last = g[-1][7] == max(w[7] for w in line_words)
                fills.append((rect, txt, font, color, whole_line, len(toks) == 1 and not last))
            total += 1
            i += len(toks)
        if fills:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            for rect, txt, font, color, whole_line, fit in fills:
                size = max(6, min(rect.height * 0.86, 14))
                if fit:  # há texto logo depois: não pode passar do espaço do nome original
                    size = min(size, size * rect.width / pymupdf.get_text_length(txt, fontname=font, fontsize=size))
                x = rect.x0
                if whole_line:
                    x = rect.x0 + (rect.width - pymupdf.get_text_length(txt, fontname=font, fontsize=size)) / 2
                page.insert_text((x, rect.y1 - rect.height * 0.22), txt, fontsize=size, fontname=font, color=color)
    meta = dict(doc.metadata or {})
    for k in ("author", "subject", "keywords", "creator"):
        if meta.get(k):
            meta[k] = anonymize_text(meta[k], names)
    meta["title"] = title
    doc.set_metadata(meta)
    try:
        doc.del_xml_metadata()  # XMP pode repetir autor/título antigos
    except Exception:
        pass
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest, garbage=4, deflate=True)  # salvamento completo: o texto removido não fica no arquivo
    doc.close()
    return total
