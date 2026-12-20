"""把 Markdown 报告转成 Word（标题、段落、列表、表格、粗体）。

用法：python scripts/md_to_docx.py report/xxx.md [report/xxx.docx]
只覆盖本项目报告用到的 Markdown 语法；表格用 Word 原生表格。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

BOLD = re.compile(r"\*\*(.+?)\*\*")
HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
NUMBERED = re.compile(r"^\s*\d+\.\s+(.*)$")


def _font(run, name: str = "微软雅黑", size: float | None = None, bold: bool | None = None, color=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)


def _add_rich(paragraph, text: str, size: float = 10.5):
    """写入一段带 **粗体** 的文字。"""
    pos = 0
    for m in BOLD.finditer(text):
        if m.start() > pos:
            _font(paragraph.add_run(text[pos:m.start()]), size=size)
        _font(paragraph.add_run(m.group(1)), size=size, bold=True)
        pos = m.end()
    if pos < len(text):
        _font(paragraph.add_run(text[pos:]), size=size)


def _add_table(doc: Document, rows: list[list[str]]):
    header, body = rows[0], rows[1:]
    table = doc.add_table(rows=1 + len(body), cols=len(header))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for j, cell in enumerate(header):
        p = table.rows[0].cells[j].paragraphs[0]
        _font(p.add_run(cell), size=9.5, bold=True, color=(0x16, 0x40, 0x7C))
    for i, row in enumerate(body, start=1):
        for j in range(len(header)):
            _add_rich(table.rows[i].cells[j].paragraphs[0], row[j] if j < len(row) else "", size=9.5)
    doc.add_paragraph()


def convert(md_path: Path, docx_path: Path) -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    style.paragraph_format.space_after = Pt(6)
    style.paragraph_format.line_spacing = 1.4
    for name, size in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 12), ("Heading 4", 11)):
        s = doc.styles[name]
        s.font.name = "微软雅黑"
        s.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        s.font.size = Pt(size)
        s.font.color.rgb = RGBColor(0x16, 0x40, 0x7C)
        s.font.bold = True

    lines = md_path.read_text(encoding="utf-8").splitlines()
    table_buf: list[list[str]] = []
    for line in lines:
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                table_buf.append(cells)
            continue
        if table_buf:
            _add_table(doc, table_buf)
            table_buf = []
        if not line.strip():
            continue
        m = HEADING.match(line)
        if m:
            h = doc.add_heading(level=len(m.group(1)))
            _font(h.add_run(m.group(2)), size={1: 16, 2: 14, 3: 12, 4: 11}[len(m.group(1))], bold=True,
                  color=(0x16, 0x40, 0x7C))
            if len(m.group(1)) == 1:
                h.alignment = WD_ALIGN_PARAGRAPH.CENTER
            continue
        m = BULLET.match(line)
        if m:
            p = doc.add_paragraph(style="List Bullet")
            _add_rich(p, m.group(1))
            continue
        m = NUMBERED.match(line)
        if m:
            p = doc.add_paragraph(style="List Number")
            _add_rich(p, m.group(1))
            continue
        _add_rich(doc.add_paragraph(), line.strip())
    if table_buf:
        _add_table(doc, table_buf)
    doc.save(docx_path)


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: md_to_docx.py <输入.md> [输出.docx]")
        return 2
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".docx")
    convert(src, dst)
    print(f"已生成 {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
