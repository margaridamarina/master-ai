"""Converte arquivos que não são PDF para PDF.

- Office / OpenDocument / RTF / CSV  -> LibreOffice (soffice --headless)
- Imagens                            -> Pillow
- Notebooks (.ipynb), Markdown, HTML -> pandoc -> HTML -> Chrome headless
- Código-fonte e texto               -> Pygments -> HTML -> Chrome headless
"""
import shutil
import subprocess
import tempfile
from pathlib import Path

OFFICE = {".doc", ".docx", ".odt", ".rtf", ".ppt", ".pptx", ".odp", ".xls", ".xlsx", ".ods", ".csv"}
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
PANDOC = {".ipynb": "ipynb", ".md": "gfm+tex_math_dollars", ".markdown": "gfm+tex_math_dollars", ".html": "html", ".htm": "html", ".tex": "latex", ".rst": "rst"}

PRINT_CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font: 11pt/1.5 'Archivo', system-ui, sans-serif; color: #000; max-width: none; margin: 0; padding: 0; }
h1, h2, h3, h4 { line-height: 1.2; page-break-after: avoid; }
h1 { border-bottom: 3px solid #000; padding-bottom: 6px; }
pre, code { font-family: 'JetBrains Mono', 'DejaVu Sans Mono', monospace; font-size: 9pt; }
pre { white-space: pre-wrap; word-break: break-word; background: #f5f5f2; border-left: 3px solid #0029ff;
      padding: 8px 10px; }
.cell.code > .sourceCode, .cell.code > pre { border-left-color: #0029ff; }
.output pre, .cell-output pre { background: #fff; border-left-color: #ffc700; }
img, svg { max-width: 100%; height: auto; }
table { border-collapse: collapse; font-size: 9pt; margin: 8px 0; max-width: 100%; }
th, td { border: 1px solid #bbb; padding: 3px 6px; text-align: left; }
th { background: #f0f0f0; }
blockquote { border-left: 3px solid #ffc700; margin: 0; padding-left: 12px; }
.diagram-wrap { margin: 12px 0 16px; text-align: center; page-break-inside: avoid; }
.diagram-wrap svg { max-width: 100%; height: auto; }
"""


# Links para arquivos locais (../slides.pdf#page=7) não funcionam no PDF publicado:
# viram texto simples. Links web, e-mail e âncoras internas são mantidos.
LOCAL_LINKS_FILTER = r"""
function Link(el)
  local t = el.target
  if t:match("^https?://") or t:match("^mailto:") or t:match("^#") then return el end
  return el.content
end
"""


# Remove imagens (markdown e <img> em HTML bruto), p.ex. slides de terceiros.
NO_IMAGES_FILTER = r"""
function Image(el) return {} end
local function strip(el)
  if el.format:match("html") and el.text:match("<img") then
    local t = el.text:gsub("<img[^>]*>", "")
    if t:match("^%s*$") then return {} end
    el.text = t
    return el
  end
end
RawInline = strip
RawBlock = strip
"""


class ConversionError(RuntimeError):
    pass


def chrome_bin():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return name
    raise ConversionError("Chrome/Chromium não encontrado para gerar o PDF.")


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, **kw)
    if r.returncode != 0:
        raise ConversionError(f"Falhou: {' '.join(map(str, cmd[:2]))}\n{r.stderr.strip()[-1500:]}")
    return r


def html_to_pdf(html_file: Path, out: Path):
    with tempfile.TemporaryDirectory() as profile:
        run([chrome_bin(), "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={profile}",
             "--no-pdf-header-footer", "--virtual-time-budget=10000",
             f"--print-to-pdf={out}", html_file.as_uri()])
    if not out.is_file():
        raise ConversionError("O Chrome não gerou o PDF.")


def clean_notebook(src: Path, tmp: Path, names=()) -> Path:
    """Copia o notebook sem as saídas de stderr (avisos de TensorFlow/CUDA etc.)."""
    import json
    nb = json.loads(src.read_text(encoding="utf-8"))
    for cell in nb.get("cells", []):
        if "outputs" in cell:
            cell["outputs"] = [o for o in cell["outputs"]
                               if not (o.get("output_type") == "stream" and o.get("name") == "stderr")]
    if names:
        from anonymize import anonymize_text

        def fix(v):
            return anonymize_text("".join(v) if isinstance(v, list) else v, names)

        for cell in nb.get("cells", []):
            cell["source"] = fix(cell.get("source", ""))
            for o in cell.get("outputs", []):
                if "text" in o:
                    o["text"] = fix(o["text"])
                for k, v in o.get("data", {}).items():
                    if k.startswith("text/"):
                        o["data"][k] = fix(v)
    out = tmp / "clean.ipynb"
    out.write_text(json.dumps(nb), encoding="utf-8")
    return out


def strip_image_anchors(src: Path, tmp: Path) -> Path:
    """Remove <img>, as âncoras delas e os links que apontam para essas âncoras."""
    import re
    text = src.read_text(encoding="utf-8")
    ids = re.findall(r'<a id="([^"]+)"></a>\s*<img', text)
    for i in ids:
        text = re.sub(r'<a href="#' + re.escape(i) + r'">[^<]*</a>(<br\s*/?>)?\n?', "", text)
        text = text.replace(f'<a id="{i}"></a>', "")
    text = re.sub(r"<img[^>]*>\n?", "", text)
    out = tmp / ("clean" + src.suffix)
    out.write_text(text, encoding="utf-8")
    return out


def pandoc_html(srcs: list[Path], fmt: str, tmp: Path, title: str, no_images: bool = False, names=()) -> Path:
    css = tmp / "print.css"
    # Vários arquivos num PDF: cada documento (h1) começa numa página nova.
    css.write_text(PRINT_CSS + ("h1 ~ h1 { break-before: page; }\n" if len(srcs) > 1 else ""), encoding="utf-8")
    html = tmp / "doc.html"
    cwd = srcs[0].parent  # caminhos relativos (imagens) resolvidos a partir do original
    prepared = []
    for k, src in enumerate(srcs):
        sub = tmp / f"src{k}"
        sub.mkdir()
        if fmt == "ipynb":
            src = clean_notebook(src, sub, names)
        else:
            if no_images and fmt.split("+")[0] in ("gfm", "html"):
                src = strip_image_anchors(src, sub)
            if fmt.split("+")[0] in ("gfm", "markdown", "html", "latex", "rst"):
                from anonymize import anonymize_text
                from diagrams import replace_mermaid_blocks
                text = src.read_text(encoding="utf-8")
                new = anonymize_text(text, names)
                if fmt.split("+")[0] in ("gfm", "markdown"):
                    new = replace_mermaid_blocks(new)
                if new != text:
                    src = sub / ("diagrams" + src.suffix)
                    src.write_text(new, encoding="utf-8")
        prepared.append(str(src))
    filters = []
    if no_images:
        f = tmp / "no-images.lua"
        f.write_text(NO_IMAGES_FILTER, encoding="utf-8")
        filters = ["--lua-filter", str(f)]
    lua = tmp / "local-links.lua"
    lua.write_text(LOCAL_LINKS_FILTER, encoding="utf-8")
    run(["pandoc", *prepared, "-f", fmt, "-t", "html5", "-s", "--embed-resources", "--mathml",
         "--lua-filter", str(lua), *filters,
         "--metadata", f"pagetitle={title}", "-c", str(css), "-o", str(html)],
        cwd=cwd)
    return html


def code_html(src: Path, tmp: Path, names=()) -> Path:
    from pygments import highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import TextLexer, guess_lexer_for_filename

    text = src.read_text(encoding="utf-8", errors="replace")
    if names:
        from anonymize import anonymize_text
        text = anonymize_text(text, names)
    try:
        lexer = guess_lexer_for_filename(src.name, text)
    except Exception:
        lexer = TextLexer()
    fmt = HtmlFormatter(style="default", linenos=False)
    body = highlight(text, lexer, fmt)
    html = tmp / "doc.html"
    html.write_text(
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{src.name}</title>"
        f"<style>{PRINT_CSS}{fmt.get_style_defs('.highlight')}"
        ".highlight pre{page-break-inside:auto}</style></head>"
        f"<body><h1>{src.name}</h1>{body}</body></html>",
        encoding="utf-8",
    )
    return html


def to_pdf(src, out: Path, title: str | None = None, no_images: bool = False, names=()) -> Path:
    """Converte `src` (um caminho ou uma lista) em `out` (PDF). Devolve `out`.

    Uma lista de arquivos do mesmo tipo de texto (.md, .ipynb...) vira um PDF só, na ordem dada.
    """
    srcs = [Path(x).resolve() for x in (src if isinstance(src, (list, tuple)) else [src])]
    src = srcs[0]
    out = Path(out).resolve()
    if len(srcs) > 1:
        fmts = {PANDOC.get(x.suffix.lower()) for x in srcs}
        if None in fmts or len(fmts) > 1:
            raise ConversionError("Para juntar vários arquivos, todos precisam ser do mesmo tipo de texto (.md, .ipynb, .html...).")
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower()

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        if ext in OFFICE:
            run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp), str(src)])
            produced = tmp / (src.stem + ".pdf")
            if not produced.is_file():
                raise ConversionError("O LibreOffice não gerou o PDF.")
            shutil.move(produced, out)
        elif ext in IMAGES:
            from PIL import Image
            Image.open(src).convert("RGB").save(out, "PDF", resolution=150)
        elif ext in PANDOC:
            html_to_pdf(pandoc_html(srcs, PANDOC[ext], tmp, title or src.stem, no_images, names), out)
        else:
            html_to_pdf(code_html(src, tmp, names), out)
    return out


def _pdf_text_string(s: str) -> bytes:
    return b"<FEFF" + s.encode("utf-16-be").hex().upper().encode() + b">"


def set_pdf_title(path: Path, title: str) -> bool:
    """Define o título (metadado /Title) por atualização incremental, sem reescrever o PDF.

    Só funciona com tabela xref clássica; com xref stream ou estrutura inesperada,
    não altera nada e devolve False.
    """
    import re
    data = path.read_bytes()
    m_sx = list(re.finditer(rb"startxref\s+(\d+)\s+%%EOF", data))
    m_tr = list(re.finditer(rb"trailer\s*<<", data))
    if not m_sx or not m_tr or m_tr[-1].start() > m_sx[-1].start():
        return False
    prev = int(m_sx[-1].group(1))
    if not data[prev:prev + 4] == b"xref":
        return False  # xref stream
    trailer = data[m_tr[-1].start():m_sx[-1].start()]
    size = re.search(rb"/Size\s+(\d+)", trailer)
    root = re.search(rb"/Root\s+(\d+\s+\d+\s+R)", trailer)
    if not size or not root:
        return False
    ident = re.search(rb"/ID\s*\[[^\]]*\]", trailer)

    # Reaproveita os outros campos do Info antigo (Author, CreationDate...), trocando só o Title.
    body = b""
    info = re.search(rb"/Info\s+(\d+)\s+(\d+)\s+R", trailer)
    if info:
        objs = list(re.finditer(rb"(?<!\d)" + info.group(1) + rb"\s+" + info.group(2) + rb"\s+obj\s*<<(.*?)>>\s*endobj", data, re.S))
        if objs:
            body = objs[-1].group(1)
            body = re.sub(rb"/Title\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)", b"", body, flags=re.S)
    # Arquivos com várias atualizações podem ter /Size menor no último trailer:
    # usa o maior número de objeto já visto para não colidir.
    sizes = [int(x) for x in re.findall(rb"/Size\s+(\d+)", data)]
    objnums = [int(x) for x in re.findall(rb"(?<![\d.])(\d+)\s+\d+\s+obj\b", data)]
    n = max(sizes + [o + 1 for o in objnums])
    sep = b"" if data.endswith(b"\n") else b"\n"
    obj_off = len(data) + len(sep)
    obj = b"%d 0 obj\n<< /Title " % n + _pdf_text_string(title) + b" " + body.strip() + b" >>\nendobj\n"
    xref_off = obj_off + len(obj)
    xref = b"xref\n%d 1\n%010d 00000 n \n" % (n, obj_off)
    tr = (b"trailer\n<< /Size %d /Root " % (n + 1) + root.group(1) + b" /Info %d 0 R /Prev %d " % (n, prev)
          + (ident.group(0) if ident else b"") + b" >>\nstartxref\n%d\n%%%%EOF\n" % xref_off)
    path.write_bytes(data + sep + obj + xref + tr)
    return True
