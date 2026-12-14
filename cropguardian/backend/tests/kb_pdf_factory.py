"""Builds small fixture PDFs in memory for the ingestion tests (spec 10.2; CC-45).

Why hand-built: no third-party PDF or font is committed. A Unicode Bangla text layer is made with a
tiny Type 3 font whose ToUnicode map points each code at a Bengali code point (glyphs are empty;
only the text layer matters). The legacy-font page uses Helvetica with the Latin letters a
SutonnyMJ/Bijoy PDF extracts as. An image-only page has a drawing and no text at all.
"""

from __future__ import annotations

Page = list[str]  # lines of one page; [] = image-only page


def unicode_pdf(pages: list[Page]) -> bytes:
    return _build(pages, unicode_font=True)


def legacy_pdf(pages: list[Page]) -> bytes:
    return _build(pages, unicode_font=False)


def _build(pages: list[Page], *, unicode_font: bool) -> bytes:
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    chars = sorted({c for p in pages for line in p for c in line if c != " "})
    if unicode_font and len(chars) > 200:
        raise ValueError("fixture text uses too many distinct characters for one Type 3 font")
    code = {c: i + 1 for i, c in enumerate(chars)}
    if unicode_font:
        cmap = (
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def\n"
            "1 begincodespacerange <00> <FF> endcodespacerange\n"
            f"{len(chars) + 1} beginbfchar\n<20> <0020>\n"
            + "".join(f"<{code[c]:02X}> <{ord(c):04X}>\n" for c in chars)
            + "endbfchar endcmap CMapName currentdict /CMap defineresource pop end end"
        ).encode()
        to_unicode = add(b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream")
        glyph = add(b"<< /Length 9 >>\nstream\n500 0 d0\nendstream")
        procs = " ".join(f"/g{i} {glyph} 0 R" for i in code.values()) + f" /space {glyph} 0 R"
        names = " ".join(f"/g{i}" for i in code.values())
        widths = " ".join(["500"] * 255)
        font = add(
            (
                "<< /Type /Font /Subtype /Type3 /FontBBox [0 0 500 500] "
                "/FontMatrix [0.001 0 0 0.001 0 0] "
                f"/CharProcs << {procs} >> "
                f"/Encoding << /Type /Encoding /Differences [1 {names} 32 /space] >> "
                f"/FirstChar 1 /LastChar 255 /Widths [{widths}] "
                f"/ToUnicode {to_unicode} 0 R /Resources << >> >>"
            ).encode()
        )
    else:
        # legacy Bangla fonts map glyphs onto Windows-1252 code points (†, ‡, µ, š ...)
        font = add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        )

    contents: list[int] = []
    for lines in pages:
        if not lines:
            ops = ["0 0 0 RG 50 50 200 200 re S"]  # a drawing, no text layer
        else:
            ops = ["BT /F1 12 Tf 14 TL 50 750 Td"]
            for line in lines:
                if unicode_font:
                    hexed = "".join("20" if c == " " else f"{code[c]:02X}" for c in line)
                    ops.append(f"<{hexed}> Tj T*")
                else:
                    esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                    ops.append(f"({esc}) Tj T*")
            ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        contents.append(add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"))

    pages_id = len(objs) + len(contents) + 1
    page_ids = [
        add(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Contents {c} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>"
            ).encode()
        )
        for c in contents
    ]
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
