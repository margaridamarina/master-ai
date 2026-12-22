#!/usr/bin/env python3
"""Portfólio do mestrado: servidor local + CLI para adicionar trabalhos.

Uso:
  python3 server.py                      # abre em http://localhost:8780
  python3 server.py add ML1 "Final Project" /caminho/relatorio.pdf --descricao "..."
      (arquivos que não são PDF — .ipynb, .docx, .pptx, .md, imagens, código —
       são convertidos para PDF em ./pdfs/<materia>/)
  python3 server.py list
  python3 server.py build                # gera ./docs para o GitHub Pages
  python3 server.py rebuild [NLU]        # reconverte notebooks/docs após alterações
"""
import argparse
import json
import re
import sys
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "portfolio.json"
PDF_DIR = ROOT / "pdfs"  # PDFs gerados a partir de arquivos convertidos


def load():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def load_names():
    """Coautores a anonimizar, de anonimizar.txt (fora do git)."""
    f = ROOT / "anonimizar.txt"
    if not f.is_file():
        return []
    return [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def save(data):
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "materia"


def natural_key(text):
    """Ordena 'P2' antes de 'P10'; 'Final Project' vai para o fim e 'Exam Theory' é sempre o último."""
    t = text.strip().lower()
    last = 2 if t.startswith("exam theory") else 1 if t.startswith("final project") else 0
    return [last] + [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def find_materia(data, key):
    k = key.lower()
    for m in data["materias"]:
        if k in (m["id"].lower(), m.get("sigla", "").lower(), m["nome"].lower()):
            return m
    return None


def cmd_add(args):
    data = load()
    srcs = [Path(a).expanduser().resolve() for a in args.arquivos]
    for src in srcs:
        if not src.is_file():
            sys.exit(f"Arquivo não encontrado: {src}")
    src = srcs[0]
    m = find_materia(data, args.materia)
    if m is None:
        m = {"id": slug(args.materia), "nome": args.materia, "sigla": args.materia, "trabalhos": []}
        data["materias"].append(m)
        print(f"Nova matéria criada: {args.materia}")

    trabalho = {"titulo": args.titulo, "descricao": args.descricao or ""}
    if len(srcs) == 1 and src.suffix.lower() == ".pdf":
        pdf = src
    else:
        from converter import ConversionError, to_pdf
        pdf = PDF_DIR / m["id"] / f"{slug(args.titulo)}.pdf"
        print(f"Convertendo {', '.join(x.name for x in srcs)} para PDF…")
        try:
            to_pdf(srcs, pdf, args.titulo, args.sem_imagens, load_names())
        except ConversionError as e:
            sys.exit(f"Erro na conversão: {e}")
        trabalho["origem"] = str(src) if len(srcs) == 1 else [str(x) for x in srcs]
        if args.sem_imagens:
            trabalho["sem_imagens"] = True
    trabalho["arquivo"] = str(pdf)
    m["trabalhos"].append(trabalho)
    m["trabalhos"].sort(key=lambda t: natural_key(t["titulo"]))
    save(data)
    print(f"Adicionado a {m['nome']}: {args.titulo} -> {pdf}")
    cmd_build(argparse.Namespace(out=str(ROOT / "docs")))


def cmd_rebuild(args):
    """Regenera os PDFs convertidos a partir dos arquivos de origem."""
    from converter import ConversionError, to_pdf
    data = load()
    for m in data["materias"]:
        if args.materia and m is not find_materia(data, args.materia):
            continue
        for t in m["trabalhos"]:
            if "origem" not in t:
                continue
            print(f"[{m.get('sigla', m['id'])}] {t['titulo']}…")
            try:
                to_pdf(t["origem"], Path(t["arquivo"]), t["titulo"], t.get("sem_imagens", False),
                       load_names())
            except (ConversionError, FileNotFoundError) as e:
                print(f"   erro: {e}")
    cmd_build(argparse.Namespace(out=str(ROOT / "docs")))


def cmd_list(_args):
    for m in load()["materias"]:
        print(f"[{m.get('sigla', m['id'])}] {m['nome']}")
        for i, t in enumerate(m["trabalhos"]):
            ok = "✓" if Path(t["arquivo"]).is_file() else "✗ (não encontrado)"
            print(f"   {i}. {t['titulo']}  {ok}\n      {t['arquivo']}")


def pdf_url(m, t):
    return f"pdfs/{m['id']}/{slug(t['titulo'])}.pdf"


def public_data(data):
    """Versão para o navegador: sem caminhos locais, com a URL de cada PDF."""
    return {
        "titulo": data["titulo"],
        "autora": data.get("autora", ""),
        "materias": [
            {
                "id": m["id"], "nome": m["nome"], "sigla": m.get("sigla", ""),
                "trabalhos": [
                    {"titulo": t["titulo"], "descricao": t.get("descricao", ""),
                     "pdf": pdf_url(m, t), "existe": Path(t["arquivo"]).is_file()}
                    for t in m["trabalhos"]
                ],
            }
            for m in data["materias"]
        ],
    }


def cmd_build(args):
    """Gera o site estático (index.html + data.json + PDFs) para o GitHub Pages."""
    import shutil
    try:
        from anonymize import redact_pdf
        nomes = load_names()
        __import__("anonymize")._load_pymupdf()
    except ImportError:
        sys.exit("PyMuPDF não encontrado. Rode: python3 -m venv .venv && .venv/bin/pip install pymupdf")
    out = Path(args.out).resolve()
    if out == ROOT or ROOT not in out.parents:
        sys.exit(f"Pasta de saída precisa estar dentro de {ROOT}")
    data = load()
    problemas = []
    for m in data["materias"]:
        vistos = set()
        for t in m["trabalhos"]:
            s_ = slug(t["titulo"])
            if s_ in vistos:
                problemas.append(f"título repetido em {m['nome']}: {t['titulo']}")
            vistos.add(s_)
            if not Path(t["arquivo"]).is_file():
                problemas.append(f"arquivo não encontrado: {t['arquivo']}")
    if problemas:
        sys.exit("Build cancelado:\n  " + "\n  ".join(problemas))

    if out.exists():
        shutil.rmtree(out)
    (out / "pdfs").mkdir(parents=True)
    shutil.copy2(ROOT / "index.html", out / "index.html")
    (out / ".nojekyll").write_text("")
    (out / "data.json").write_text(json.dumps(public_data(data), ensure_ascii=False, indent=2), encoding="utf-8")
    total = 0
    for m in data["materias"]:
        for t in m["trabalhos"]:
            dest = out / pdf_url(m, t)
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Cópia para o site: coautores viram iniciais (redação real) e o título interno é ajustado.
            n_trocas = redact_pdf(Path(t["arquivo"]), dest, nomes, t["titulo"])
            if n_trocas:
                print(f"   {dest.name}: {n_trocas} nome(s) anonimizado(s)")
            total += dest.stat().st_size
    n = sum(len(m["trabalhos"]) for m in data["materias"])
    print(f"Site gerado em {out}: {n} PDFs, {total / 1e6:.1f} MB")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path in ("/", "/index.html"):
            return self.send_file(ROOT / "index.html", "text/html; charset=utf-8")
        if path == "/data.json":
            body = json.dumps(public_data(load()), ensure_ascii=False).encode()
            return self.send_bytes(body, "application/json; charset=utf-8")
        # /pdfs/<materia_id>/<slug>.pdf — só serve arquivos listados no portfolio.json
        mt = re.fullmatch(r"/pdfs/([^/]+)/([^/]+)\.pdf", path)
        if mt:
            m = next((x for x in load()["materias"] if x["id"] == mt.group(1)), None)
            t = next((t for t in (m or {}).get("trabalhos", []) if slug(t["titulo"]) == mt.group(2)), None)
            site_copy = ROOT / "docs" / path.lstrip("/")  # cópia anonimizada, igual à publicada
            if t and site_copy.is_file():
                return self.send_file(site_copy, "application/pdf")
            if t:
                return self.send_error(404, "Rode: python3 server.py build")
        self.send_error(404)

    def send_file(self, f, ctype):
        self.send_bytes(f.read_bytes(), ctype)

    def send_bytes(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def cmd_serve(args):
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://localhost:{args.port}"
    print(f"Portfólio em {url}  (Ctrl+C para sair)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    p = argparse.ArgumentParser(description="Portfólio do mestrado")
    p.add_argument("--port", type=int, default=8780)
    p.add_argument("--no-browser", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("add", help="adiciona um trabalho (PDF) a uma matéria")
    a.add_argument("materia", help="sigla, id ou nome (ex.: ML1). Se não existir, é criada")
    a.add_argument("titulo")
    a.add_argument("arquivos", nargs="+",
                   help="caminho do arquivo; vários arquivos de texto (.md, .ipynb) viram um PDF só, nesta ordem")
    a.add_argument("--descricao", "-d")
    a.add_argument("--sem-imagens", action="store_true",
                   help="remove imagens na conversão (ex.: slides de professores)")
    sub.add_parser("list", help="lista matérias e trabalhos")
    b = sub.add_parser("build", help="gera o site estático para o GitHub Pages")
    b.add_argument("--out", default=str(ROOT / "docs"))
    r = sub.add_parser("rebuild", help="reconverte os arquivos que não eram PDF")
    r.add_argument("materia", nargs="?", help="só esta matéria (opcional)")
    args = p.parse_args()
    {"add": cmd_add, "list": cmd_list, "rebuild": cmd_rebuild, "build": cmd_build}.get(args.cmd, cmd_serve)(args)


if __name__ == "__main__":
    main()
