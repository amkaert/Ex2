"""Minimal Excel (.xlsx) writer using only the standard library.

An .xlsx file is a ZIP archive of XML files. This module writes exactly the parts Excel needs for
one formatted sheet: styles, column widths, merged cells, a frozen header row and a filter.
"""
import io
import re
import zipfile
from xml.sax.saxutils import escape

# Style ids used by callers (index into <cellXfs> below).
PLAIN, TITLE, LABEL, VALUE, HEADER, CELL, CENTER, GOOD, BAD = range(9)

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _font(options=""):
    return f'<font>{options}<sz val="11"/><name val="Calibri"/></font>'


def _fill(rgb):
    return f'<fill><patternFill patternType="solid"><fgColor rgb="FF{rgb}"/></patternFill></fill>'


def _side(name):
    return f'<{name} style="thin"><color rgb="FFD5DAE6"/></{name}>'


def _xf(font, fill, border, align=""):
    base = (
        f'<xf numFmtId="0" fontId="{font}" fillId="{fill}" borderId="{border}" xfId="0" '
        'applyFont="1" applyFill="1" applyBorder="1"'
    )
    return base + (f' applyAlignment="1"><alignment {align}/></xf>' if align else "/>")


_STYLES = (
    f'{_HEAD}<styleSheet xmlns="{_MAIN}">'
    '<fonts count="7">'
    + _font()  # 0 normal
    + _font('<b/><color rgb="FFFFFFFF"/>')  # 1 header
    + '<font><b/><color rgb="FF2B3FD6"/><sz val="16"/><name val="Calibri"/></font>'  # 2 title
    + _font("<b/>")  # 3 bold
    + _font('<color rgb="FF6B7490"/>')  # 4 grey
    + _font('<b/><color rgb="FF0B7A55"/>')  # 5 green
    + _font('<b/><color rgb="FFB3264A"/>')  # 6 red
    + "</fonts>"
    '<fills count="5"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    + _fill("2B3FD6")
    + _fill("E6F8F1")
    + _fill("FDECF0")
    + "</fills>"
    '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
    f'<border>{_side("left")}{_side("right")}{_side("top")}{_side("bottom")}<diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="9">'
    + _xf(0, 0, 0)  # PLAIN
    + _xf(2, 0, 0, 'vertical="center"')  # TITLE
    + _xf(4, 0, 0, 'vertical="center"')  # LABEL
    + _xf(3, 0, 0, 'horizontal="left" vertical="center"')  # VALUE
    + _xf(1, 2, 1, 'horizontal="center" vertical="center"')  # HEADER
    + _xf(0, 0, 1, 'vertical="center" indent="1"')  # CELL
    + _xf(0, 0, 1, 'horizontal="center" vertical="center"')  # CENTER
    + _xf(5, 3, 1, 'horizontal="center" vertical="center"')  # GOOD
    + _xf(6, 4, 1, 'horizontal="center" vertical="center"')  # BAD
    + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
)


def _text(value):
    """Escapes text for XML and drops the control characters XML does not allow."""
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value)), {'"': "&quot;"})


def column_name(index):
    """0 -> A, 25 -> Z, 26 -> AA."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def build_xlsx(name, widths, rows, merges=(), header_row=None, heights=()):
    """Returns the bytes of an .xlsx file with one sheet.

    name        tab name
    widths      column widths in characters
    rows        list of rows; a row is a list of None or (value, style) pairs; value is str or int
    merges      e.g. ["A1:E1"]
    header_row  1-based number of the row that is frozen and gets the filter
    heights     optional row heights (same order as rows)
    """
    rows_xml = []
    for r, cells in enumerate(rows):
        height = f' ht="{heights[r]}" customHeight="1"' if r < len(heights) and heights[r] else ""
        cells_xml = []
        for c, cell in enumerate(cells):
            if cell is None:
                continue
            value, style = cell
            ref = f"{column_name(c)}{r + 1}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells_xml.append(f'<c r="{ref}" s="{style}"><v>{value}</v></c>')
            else:
                cells_xml.append(f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{_text(value)}</t></is></c>')
        rows_xml.append(f'<row r="{r + 1}"{height}>{"".join(cells_xml)}</row>')

    last_column = column_name(len(widths) - 1)
    pane = (
        f'<pane ySplit="{header_row}" topLeftCell="A{header_row + 1}" activePane="bottomLeft" state="frozen"/>'
        if header_row
        else ""
    )
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    auto_filter = f'<autoFilter ref="A{header_row}:{last_column}{len(rows)}"/>' if header_row else ""
    merge_xml = (
        f'<mergeCells count="{len(merges)}">{"".join(f"""<mergeCell ref="{m}"/>""" for m in merges)}</mergeCells>'
        if merges
        else ""
    )
    sheet = (
        f'{_HEAD}<worksheet xmlns="{_MAIN}">'
        '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
        f'<sheetViews><sheetView workbookViewId="0" showGridLines="0" rightToLeft="1">{pane}</sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/>'
        f"<cols>{cols}</cols><sheetData>{''.join(rows_xml)}</sheetData>{auto_filter}{merge_xml}"
        '<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>'
        '<pageSetup orientation="portrait" fitToWidth="1" fitToHeight="0"/>'
        "</worksheet>"
    )
    parts = {
        "[Content_Types].xml": (
            f'{_HEAD}<Types xmlns="{_PKG}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            f'{_HEAD}<Relationships xmlns="{_PKG}/relationships">'
            f'<Relationship Id="rId1" Type="{_DOC}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_DOC}">'
            f'<sheets><sheet name="{_text(name)[:31]}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{_HEAD}<Relationships xmlns="{_PKG}/relationships">'
            f'<Relationship Id="rId1" Type="{_DOC}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{_DOC}/styles" Target="styles.xml"/></Relationships>'
        ),
        "xl/styles.xml": _STYLES,
        "xl/worksheets/sheet1.xml": sheet,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, xml in parts.items():
            # a fixed date keeps the file identical for identical data
            archive.writestr(zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0)), xml, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
