"""Desenha fluxogramas Mermaid simples (nós + setas) como SVG, sem dependências externas.

Suporta o subconjunto usado nas notas: `flowchart TB|TD|LR`, nós `ID["rótulo"]`
(com <br/> para quebrar linha) e arestas `A --> B`. Qualquer outra coisa:
devolve None e o bloco fica como código.
"""
import html
import re

NODE = r'([A-Za-z_][\w]*)(?:\s*\[\s*"([^"]*)"\s*\]|\s*\[\s*([^\]"]*)\s*\])?'
EDGE_RE = re.compile(r"^\s*" + NODE + r"\s*-->\s*" + NODE + r"\s*;?\s*$")
NODE_RE = re.compile(r"^\s*" + NODE + r"\s*;?\s*$")

PAGE_W = 680          # largura útil (px) numa página A4 com as margens do PDF
CHAR_W = 7.0          # largura média de um caractere a 12.5px
LINE_H = 17
PAD_X, PAD_Y, HEAD_H = 10, 8, 26
GAP_X, GAP_Y = 16, 56

INDIGO, INDIGO_SOFT, INK, MUTED = "#4f46e5", "#eef0ff", "#0f172a", "#475569"


def _parse(code):
    lines = [l for l in code.strip().splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines:
        return None
    m = re.match(r"^\s*(?:flowchart|graph)\s+(TB|TD|LR|BT|RL)?\s*$", lines[0])
    if not m:
        return None
    labels, order, edges = {}, [], []

    def node(i, q, b):
        if i not in labels:
            order.append(i)
            labels[i] = i
        lab = q if q is not None else b
        if lab:
            labels[i] = lab

    for l in lines[1:]:
        e = EDGE_RE.match(l)
        if e:
            a, aq, ab, b, bq, bb = e.groups()
            node(a, aq, ab)
            node(b, bq, bb)
            edges.append((a, b))
            continue
        n = NODE_RE.match(l)
        if n:
            node(*n.groups())
            continue
        return None  # sintaxe não suportada
    return order, labels, edges


def _wrap(label, max_chars):
    parts = re.split(r"<br\s*/?>", label)
    title, rest = parts[0].strip(), parts[1:]
    out = []
    for line in rest:
        line = line.strip()
        if len(line) <= max_chars:
            out.append(line)
            continue
        sep = " · " if " · " in line else ", "
        cur = ""
        for tok in line.split(sep):
            cand = tok if not cur else cur + sep.strip() + " " + tok if sep == ", " else cur + sep + tok
            if cur and len(cand) > max_chars:
                out.append(cur + ("," if sep == ", " else ""))
                cur = tok
            else:
                cur = cand
        if cur:
            out.append(cur)
    return title, out


def mermaid_to_svg(code):
    parsed = _parse(code)
    if not parsed:
        return None
    order, labels, edges = parsed

    # Camadas: comprimento do maior caminho a partir das origens.
    layer = {n: 0 for n in order}
    for _ in range(len(order)):
        changed = False
        for a, b in edges:
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                changed = True
        if not changed:
            break
    layers = [[n for n in order if layer[n] == k] for k in range(max(layer.values()) + 1)]

    boxes = {}
    for nodes in layers:
        avail = (PAGE_W - GAP_X * (len(nodes) - 1)) / len(nodes)
        max_chars = max(14, int((avail - 2 * PAD_X) / CHAR_W))
        for n in nodes:
            title, body = _wrap(labels[n], max_chars)
            longest = max([len(title) * 1.22] + [len(x) for x in body])
            w = min(avail, longest * CHAR_W + 2 * PAD_X) if len(nodes) > 1 else min(PAGE_W, longest * CHAR_W + 2 * PAD_X)
            h = HEAD_H + (PAD_Y + len(body) * LINE_H + PAD_Y - 4 if body else 0)
            title_w = len(title) * 1.22 * CHAR_W + 2 * PAD_X  # o título nunca passa da caixa
            boxes[n] = {"title": title, "body": body, "w": max(w, title_w, 90), "h": h}

    y = 2
    width = 0
    for nodes in layers:
        row_w = sum(boxes[n]["w"] for n in nodes) + GAP_X * (len(nodes) - 1)
        width = max(width, row_w)
    for nodes in layers:
        row_w = sum(boxes[n]["w"] for n in nodes) + GAP_X * (len(nodes) - 1)
        row_h = max(boxes[n]["h"] for n in nodes)
        x = (width - row_w) / 2
        for n in nodes:
            boxes[n].update(x=x, y=y)
            x += boxes[n]["w"] + GAP_X
        y += row_h + GAP_Y
    height = y - GAP_Y + 4

    out = []
    # Setas em cotovelo: desce, anda na horizontal, desce até o alvo (entradas distribuídas).
    incoming = {}
    for a, b in edges:
        incoming.setdefault(b, []).append(a)
    for b, srcs in incoming.items():
        srcs.sort(key=lambda s: boxes[s]["x"])
        tb = boxes[b]
        for k, a in enumerate(srcs):
            sa = boxes[a]
            sx, sy = sa["x"] + sa["w"] / 2, sa["y"] + sa["h"]
            tx = tb["x"] + tb["w"] * (k + 1) / (len(srcs) + 1)
            ty = tb["y"] - 2
            my = sy + (ty - sy) / 2
            out.append(f'<path d="M{sx:.1f},{sy:.1f} V{my:.1f} H{tx:.1f} V{ty:.1f}" fill="none" '
                       f'stroke="#94a3b8" stroke-width="1.3" marker-end="url(#arr)"/>')
    for n in order:
        bx = boxes[n]
        x, y0, w, h = bx["x"], bx["y"], bx["w"], bx["h"]
        out.append(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" fill="#fff" stroke="{INDIGO}" stroke-width="1.2"/>')
        out.append(f'<path d="M{x:.1f},{y0 + HEAD_H:.1f} V{y0 + 6:.1f} q0,-6 6,-6 H{x + w - 6:.1f} q6,0 6,6 V{y0 + HEAD_H:.1f} Z" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.2"/>')
        out.append(f'<text x="{x + w / 2:.1f}" y="{y0 + 17.5:.1f}" text-anchor="middle" font-weight="700" font-size="13" fill="{INK}">{html.escape(bx["title"])}</text>')
        for i, line in enumerate(bx["body"]):
            out.append(f'<text x="{x + PAD_X:.1f}" y="{y0 + HEAD_H + PAD_Y + 9 + i * LINE_H:.1f}" font-size="12.5" fill="{MUTED}">{html.escape(line)}</text>')

    return (f'<svg class="diagram" xmlns="http://www.w3.org/2000/svg" viewBox="-3 -1 {width + 6:.0f} {height + 2:.0f}" '
            f'width="{width + 6:.0f}" font-family="system-ui, \'Noto Sans\', sans-serif">'
            '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            '<path d="M0,0 L10,5 L0,10 z" fill="#94a3b8"/></marker></defs>'
            + "".join(out) + "</svg>")


def replace_mermaid_blocks(text):
    """Troca blocos ```mermaid por SVG embutido; os que não dá para desenhar ficam como estão."""
    def sub(m):
        svg = mermaid_to_svg(m.group(1))
        return f'\n<div class="diagram-wrap">{svg}</div>\n' if svg else m.group(0)
    return re.sub(r"^```mermaid[ \t]*\n(.*?)^```[ \t]*$", sub, text, flags=re.S | re.M)
