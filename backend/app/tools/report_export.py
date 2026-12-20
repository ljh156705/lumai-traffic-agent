"""治理建议报告导出（Markdown + Word）。

模型产出整篇报告的 Markdown，本工具落盘为 .md，并转成基础排版的 .docx
（标题/段落/项目符号/表格），供前端下载。
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

from .. import config

_FONT = "微软雅黑"


def reports_dir() -> Path:
    d = config.DATA_DIR / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(name: str) -> str:
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", name)[:40] or "report"


def _clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    return re.sub(r"^\s*(#+\s*|>\s*)", "", text).strip()


def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_sep(line: str) -> bool:
    return bool(re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", line)) and "-" in line


def _set_font(run, size: float | None = None, bold: bool | None = None) -> None:
    run.font.name = _FONT
    run._element.rPr.rFonts.set(qn("w:eastAsia"), _FONT)  # noqa: SLF001 — 中文字体须写 eastAsia
    if size:
        run.font.size = __import__("docx").shared.Pt(size)
    if bold is not None:
        run.bold = bold


def md_to_docx(markdown: str, title: str, out_path: Path) -> None:
    doc = Document()
    h = doc.add_heading(title, level=0)
    for r in h.runs:
        _set_font(r, 20)

    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            para = doc.add_heading(_clean(m.group(2)), level=min(level, 3))
            for r in para.runs:
                _set_font(r, {1: 16, 2: 14, 3: 12.5}.get(level, 12))
            i += 1
            continue
        if line.lstrip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                if not _is_sep(lines[i]):
                    block.append(_split_row(lines[i]))
                i += 1
            if block:
                cols = max(len(r) for r in block)
                table = doc.add_table(rows=len(block), cols=cols)
                table.style = "Light Grid Accent 1"
                for ri, row in enumerate(block):
                    for ci in range(cols):
                        cell = table.cell(ri, ci)
                        cell.text = ""
                        run = cell.paragraphs[0].add_run(_clean(row[ci]) if ci < len(row) else "")
                        _set_font(run, 9, bold=(ri == 0))
            continue
        m = re.match(r"^\s*([-*]|\d+[.、)])\s+(.*)$", line)
        if m:
            style = "List Number" if m.group(1)[0].isdigit() else "List Bullet"
            para = doc.add_paragraph(style=style)
            _set_font(para.add_run(_clean(m.group(2))), 10.5)
            i += 1
            continue
        para = doc.add_paragraph()
        _set_font(para.add_run(_clean(line)), 10.5)
        i += 1

    doc.save(out_path)


async def export_report(args: dict) -> dict:
    """args: {title, markdown, task_id?}"""
    markdown = args.get("markdown") or ""
    if len(markdown) < 100:
        raise ValueError("报告正文过短")
    title = args.get("title") or "拥堵治理建议报告"
    stamp = args.get("task_id") or datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{stamp}_{_safe(title)}"
    d = reports_dir()
    md_path, docx_path = d / f"{base}.md", d / f"{base}.docx"
    md_path.write_text(markdown, encoding="utf-8")
    md_to_docx(markdown, title, docx_path)
    files = [
        {"label": "Word 报告", "name": docx_path.name, "type": "docx"},
        {"label": "Markdown", "name": md_path.name, "type": "md"},
    ]
    return {"title": title, "chars": len(markdown), "files": files,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}


def register_all() -> None:
    from .registry import register

    register("export_report", {
        "name": "export_report",
        "description": "把完整的治理建议报告（Markdown 全文）导出为 Word 和 Markdown 文件",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "报告标题"},
            "markdown": {"type": "string", "description": "报告全文（Markdown）"},
            "task_id": {"type": "string", "description": "任务id，可选，用于文件命名"},
        }, "required": ["title", "markdown"]},
    }, export_report)
