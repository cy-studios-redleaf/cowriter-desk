"""Book files made from the approved story: a Word manuscript and an EPUB e-book.
This only reads chapters that are already in the story; nothing here can change them."""
import datetime as dt, html, io, re, uuid, zipfile

BREAKS = {"* * *", "***", "---", "___", "#", "~", "* * * *"}


def runs(text):
    """Words with **bold** and *italic* marks, as (text, bold, italic) pieces. Any other mark stays as written."""
    out = []
    for bit in re.split(r"(\*\*[^*\n]+\*\*|(?<![\w*])\*[^*\s][^*\n]*\*(?![\w*])|(?<!\w)_[^_\s][^_\n]*_(?!\w))", text):
        if not bit: continue
        if bit.startswith("**") and bit.endswith("**") and len(bit) > 4: out.append((bit[2:-2], True, False))
        elif len(bit) > 2 and bit[0] == bit[-1] and bit[0] in "*_": out.append((bit[1:-1], False, True))
        else: out.append((bit, False, False))
    return out


def blocks(text):
    """A chapter as headings, scene breaks and paragraphs. Each line of text is its own paragraph, as it is on the writing desk."""
    out = []
    for raw in re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S).split("\n"):
        line = " ".join(raw.split())
        if not line: continue
        if line in BREAKS or re.fullmatch(r"(\* ?){3,}|-{3,}|_{3,}", line): out.append(("break", "")); continue
        head = re.fullmatch(r"(#{1,6}) (.+)", line)
        out.append(("head", head[2].strip(" #"), len(head[1])) if head else ("p", line))
    while out and out[-1][0] == "break": out.pop()
    return out


def chapter(name, text):
    """The chapter's heading (its first heading, or its file name) and the rest of it."""
    parts = blocks(text)
    if parts and parts[0][0] == "head": return parts[0][1], parts[1:]
    return name.replace("-", " ").strip().capitalize() or "Chapter", parts


def clean(text): return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)     # characters a book file can't hold


def docx(title, author, chapters):
    """A Word manuscript: a title page, then each chapter on a new page."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt, Inches
    d = Document(); d.core_properties.title = clean(title); d.core_properties.author = clean(author)
    normal = d.styles["Normal"]; normal.font.name = "Georgia"; normal.font.size = Pt(12); normal.paragraph_format.space_after = Pt(0); normal.paragraph_format.line_spacing = 1.5
    for _ in range(8): d.add_paragraph()
    p = d.add_paragraph(style="Title"); p.add_run(clean(title)); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if author: p = d.add_paragraph(); p.add_run(clean(author)).font.size = Pt(14); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for name, text in chapters:
        head, parts = chapter(name, clean(text)); h = d.add_heading(head, level=1); h.paragraph_format.page_break_before = True; h.paragraph_format.space_after = Pt(18); first = True
        for kind, words, *level in parts:
            if kind == "break": p = d.add_paragraph("* * *"); p.alignment = WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(12); first = True; continue
            if kind == "head": d.add_heading(words, level=min(level[0], 3)); first = True; continue
            p = d.add_paragraph(); p.paragraph_format.first_line_indent = None if first else Inches(.3); first = False
            for bit, bold, italic in runs(words): r = p.add_run(bit); r.bold = bold or None; r.italic = italic or None
    out = io.BytesIO(); d.save(out); return out.getvalue()


def xhtml(title, body, lang):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{lang}" xml:lang="{lang}">\n'
            f'<head><meta charset="utf-8"/><title>{html.escape(title)}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>\n<body>\n{body}\n</body>\n</html>\n')


def inline(words): return "".join(f"<strong>{html.escape(b)}</strong>" if bold else f"<em>{html.escape(b)}</em>" if italic else html.escape(b) for b, bold, italic in runs(words))


CSS = """body{font-family:Georgia,serif;line-height:1.5;margin:0 5%}
h1{text-align:center;margin:3em 0 1.5em;font-weight:normal;font-size:1.6em}
h2,h3{text-align:center;font-size:1.15em}
p{margin:0;text-indent:1.5em}
p.first,p.break+p{text-indent:0}
p.break{text-align:center;text-indent:0;margin:1em 0}
.title{text-align:center;margin-top:30%}
.title h1{font-size:2em;margin:0 0 1em}
.title p{text-indent:0;font-size:1.2em}
nav ol{list-style:none;padding:0}
"""


def epub(title, author, chapters, lang="en"):
    """An EPUB 3 e-book: a title page, a table of contents, and one file for each chapter."""
    title, author = clean(title), clean(author); ident = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'cowriter-desk:' + title + ':' + author)}"; e = html.escape
    pages, toc = [], []
    for n, (name, text) in enumerate(chapters, 1):
        head, parts = chapter(name, clean(text)); body = [f'<section epub:type="chapter" aria-labelledby="h{n}">', f'<h1 id="h{n}">{e(head)}</h1>']; first = True
        for kind, words, *level in parts:
            if kind == "break": body.append('<p class="break">* * *</p>'); first = True
            elif kind == "head": body.append(f"<h{min(level[0] + 1, 3)}>{inline(words)}</h{min(level[0] + 1, 3)}>"); first = True
            else: body.append(('<p class="first">' if first else "<p>") + inline(words) + "</p>"); first = False
        body.append("</section>"); pages.append((f"c{n:03d}.xhtml", xhtml(head, "\n".join(body), lang))); toc.append(f'<li><a href="c{n:03d}.xhtml">{e(head)}</a></li>')
    title_page = xhtml(title, f'<section epub:type="titlepage" class="title"><h1>{e(title)}</h1>{f"<p>{e(author)}</p>" if author else ""}</section>', lang)
    nav = xhtml(title, f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>{"".join(toc)}</ol></nav>', lang)
    modified = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    opf = (f'<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}">\n'
           f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="bookid">{ident}</dc:identifier><dc:title>{e(title)}</dc:title>'
           f'{f"<dc:creator>{e(author)}</dc:creator>" if author else ""}<dc:language>{lang}</dc:language><meta property="dcterms:modified">{modified}</meta></metadata>\n<manifest>'
           '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="css" href="style.css" media-type="text/css"/><item id="title" href="title.xhtml" media-type="application/xhtml+xml"/>'
           + "".join(f'<item id="c{n:03d}" href="{f}" media-type="application/xhtml+xml"/>' for n, (f, _) in enumerate(pages, 1))
           + '</manifest>\n<spine><itemref idref="title"/><itemref idref="nav"/>' + "".join(f'<itemref idref="c{n:03d}"/>' for n in range(1, len(pages) + 1)) + "</spine>\n</package>\n")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)          # first and not compressed, as EPUB requires
        z.writestr("META-INF/container.xml", '<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>\n', compress_type=zipfile.ZIP_DEFLATED)
        for name, data in (("content.opf", opf), ("nav.xhtml", nav), ("title.xhtml", title_page), ("style.css", CSS), *pages): z.writestr(f"OEBPS/{name}", data, compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()
