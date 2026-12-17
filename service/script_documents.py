"""Read script documents into editable text; extraction never changes the workspace."""
import csv
from datetime import date, datetime
import io
from pathlib import Path
import zipfile
from storyboard_rows import storyboard_table

MAX_UPLOAD = 16 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_TEXT = 1_000_000
MAX_CELLS = 100_000
EXTENSIONS = {'.docx', '.xlsx', '.xls', '.pdf', '.txt', '.md', '.csv', '.tsv', '.json'}


class DocumentError(ValueError):
    pass


def cell_text(value):
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).replace('\r\n', '\n').replace('\r', '\n')


def table_section(name, rows):
    # Keep internal empty cells/rows; remove outer empty rows and trailing columns.
    while rows and not any(rows[-1]):
        rows.pop()
    while rows and not any(rows[0]):
        rows.pop(0)
    width = max((i + 1 for row in rows for i, value in enumerate(row) if value), default=0)
    rows = [(row + [''] * width)[:width] for row in rows]
    output = io.StringIO(newline='')
    csv.writer(output, lineterminator='\n').writerows(row for row in rows if any(row))
    section = dict(name=name, text='\n'.join('\t'.join(row) for row in rows), _metadataRows=rows,
                   storyboardText=output.getvalue(), storyboardFormat='csv')
    try:
        _, section['storyboardTable'] = storyboard_table(rows)
    except ValueError:
        pass  # Plain-text worksheets remain available for script import.
    return section


def check_archive(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 10_000 or sum(i.file_size for i in entries) > MAX_EXPANDED:
            raise DocumentError('文档解压后过大，请拆成较小的文件再导入。')
        if any(i.flag_bits & 1 for i in entries):
            raise DocumentError('暂不支持加密文档，请另存为未加密文件。')


def read_word(raw, warnings):
    from docx import Document
    from docx.table import Table
    check_archive(raw)
    document = Document(io.BytesIO(raw))
    blocks, metadata_sources, paragraphs = [], [], []
    tables = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            if paragraphs:
                metadata_sources.append(('正文', '\n'.join(paragraphs)))
                paragraphs = []
            seen = set()
            rows = []
            for row in item.rows:
                values = []
                for cell in row.cells:
                    # Merged cells can appear repeatedly in python-docx's grid.
                    values.append('' if cell._tc in seen else cell.text)
                    seen.add(cell._tc)
                rows.append(values)
            section = table_section(f'表格 {len(tables) + 1}', rows)
            blocks.append(section['text'])
            tables.append(section)
            metadata_sources.append((section['name'], section['_metadataRows']))
        else:
            blocks.append(item.text)
            paragraphs.append(item.text)
    if paragraphs:
        metadata_sources.append(('正文', '\n'.join(paragraphs)))
    warnings.append('Word 按正文顺序读取段落和表格；图片、批注、页眉页脚不导入。')
    if document.element.xpath('.//w:ins | .//w:del'):
        raise DocumentError('Word 含未接受的修订，请先在 Word 中接受或拒绝修订后再导入，避免遗漏正文。')
    if document.element.xpath('.//w:txbxContent'):
        warnings.append('文档含文本框，文本框中的文字未提取，请核对并补入。')
    section = dict(name='正文', text='\n'.join(blocks), _metadataSources=metadata_sources)
    # Titles/introductory paragraphs must not prevent a Word table being read.
    if len(tables) == 1:
        section.update(storyboardText=tables[0]['storyboardText'], storyboardFormat='csv')
        if 'storyboardTable' in tables[0]:
            section['storyboardTable'] = tables[0]['storyboardTable']
        warnings.append('导入分镜时读取表格；表格外的段落可通过“导入剧本文件”保留。')
    elif len(tables) > 1:
        # Settings tables and shot tables often coexist in a Word document.
        # Keep the complete script, but let storyboard imports choose a table
        # instead of silently treating the entire document as one prose shot.
        section.update(name='完整正文', scriptOnly=True)
        warnings.append('Word 含多张表格：导入剧本默认保留完整正文；导入分镜时请选择一张分镜表，其他表格不会一起导入。')
        return [section, *tables]
    return [section]


def read_excel(raw, suffix, warnings):
    sections, cells, formulas = [], 0, 0
    if suffix == '.xlsx':
        from openpyxl import load_workbook
        check_archive(raw)
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        cached = None
        try:
            cached = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            for sheet in workbook.worksheets:
                if (sheet.max_row or 0) * (sheet.max_column or 0) + cells > MAX_CELLS:
                    raise DocumentError('Excel 单元格过多，请删除多余空行列或按分集拆分后导入。')
                rows = []
                for row, values in zip(sheet.iter_rows(), cached[sheet.title].iter_rows(values_only=True)):
                    cells += len(row)
                    if cells > MAX_CELLS:
                        raise DocumentError('Excel 单元格过多，请按分集拆分后导入。')
                    out = []
                    for cell, value in zip(row, values):
                        if cell.data_type == 'f':
                            formulas += 1
                            value = value if value is not None else cell.value
                        else:
                            value = cell.value
                        out.append(cell_text(value))
                    rows.append(out)
                part = table_section(sheet.title, rows)
                if part['text'].strip():
                    if sheet.sheet_state != 'visible':
                        part['name'] += '（隐藏表）'
                    sections.append(part)
        finally:
            workbook.close()
            if cached is not None:
                cached.close()
    else:
        import xlrd
        workbook = xlrd.open_workbook(file_contents=raw, on_demand=True)
        try:
            for sheet in workbook.sheets():
                cells += sheet.nrows * sheet.ncols
                if cells > MAX_CELLS:
                    raise DocumentError('Excel 单元格过多，请按分集拆分后导入。')
                rows = []
                for row in sheet.get_rows():
                    rows.append([cell_text(xlrd.xldate_as_datetime(c.value, workbook.datemode)
                                           if c.ctype == xlrd.XL_CELL_DATE else c.value) for c in row])
                part = table_section(sheet.name, rows)
                if part['text'].strip():
                    if sheet.visibility:
                        part['name'] += '（隐藏表）'
                    sections.append(part)
        finally:
            workbook.release_resources()
        warnings.append('XLS 读取已保存的单元格值，公式不会重新计算。')
    if formulas:
        warnings.append('公式读取上次保存的结果；没有缓存结果时保留公式原文，不执行计算。')
    warnings.append('每次导入一张工作表。自动查找分镜表头，保留单元格换行；图片不导入。')
    return sections


PDF_STREAM_LIMIT = 16 * 1024 * 1024


def read_pdf(raw, warnings):
    """Read a PDF with pypdf's decoders capped well below its 75 MB defaults."""
    from pypdf import apply_configuration
    limits = {name: PDF_STREAM_LIMIT for name in (
        'zlib_maximum_output_length', 'lzw_maximum_output_length', 'run_length_maximum_output_length',
        'brotli_maximum_output_length', 'array_based_stream_maximum_output_length')}
    with apply_configuration(**limits):
        return _read_pdf(raw, warnings)


def _read_pdf(raw, warnings):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted:
        raise DocumentError('暂不支持加密 PDF，请另存为未加密文件。')
    if len(reader.pages) > 200:
        raise DocumentError('PDF 超过 200 页，请按分集拆分后导入。')
    from pypdf.errors import LimitReachedError
    pages, empty, size = [], [], 0
    for index, page in enumerate(reader.pages):
        # pypdf caps every decoded stream while decompressing; an oversized stream
        # raises LimitReachedError instead of being materialized in memory.
        try:
            text = page.extract_text() or ''
        except LimitReachedError:
            raise DocumentError('PDF 页面内容过大，请拆分或另存为 Word/TXT。') from None
        size += len(text)
        if size > MAX_TEXT:
            raise DocumentError('正文超过 100 万字，请按分集拆分后导入。')
        pages.append(text)
        if not text.strip():
            empty.append(str(index + 1))
    if not any(p.strip() for p in pages):
        raise DocumentError('PDF 没有可提取的文字，可能是扫描件。请先 OCR 识别或另存为 Word/TXT。')
    if empty:
        warnings.append('以下页没有可提取的文字，可能为扫描页或空白页：' + '、'.join(empty) + '。')
    warnings.append('PDF 按页提取文字；多栏排版和表格请在预览中核对阅读顺序，图片不做 OCR。')
    return [dict(name='正文', text='\n\n'.join(pages))]


def read_text(raw):
    encodings = ['utf-8-sig', 'gb18030']
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        encodings.insert(0, 'utf-16')
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
        except UnicodeError:
            continue
        if any(ord(c) < 32 and c not in '\n\r\t' for c in text):
            raise DocumentError('文件包含非文本内容，请检查文件格式。')
        return text.replace('\r\n', '\n').replace('\r', '\n')
    raise DocumentError('无法识别文本编码，请另存为 UTF-8 后导入。')


def extract(raw, filename):
    filename = Path(str(filename).replace('\\', '/')).name
    suffix = Path(filename).suffix.lower()
    if suffix == '.doc':
        raise DocumentError('旧版 Word .doc 请先用 Word/WPS 另存为 .docx 后导入。')
    if suffix not in EXTENSIONS:
        raise DocumentError('请选择 DOCX、XLSX、XLS、PDF、TXT、Markdown、CSV、TSV 或 JSON 文件。')
    if not raw:
        raise DocumentError('文件为空，请选择有正文的文件。')
    if len(raw) > MAX_UPLOAD:
        raise DocumentError('剧本文件请控制在 16MB 内。')
    warnings = []
    try:
        if suffix == '.docx':
            sections = read_word(raw, warnings)
        elif suffix in {'.xlsx', '.xls'}:
            sections = read_excel(raw, suffix, warnings)
        elif suffix == '.pdf':
            sections = read_pdf(raw, warnings)
        else:
            text = read_text(raw)
            sections = [dict(name='正文', text=text)]
            if suffix == '.tsv':
                rows = list(csv.reader(io.StringIO(text), delimiter='\t', strict=True))
                output = io.StringIO(newline='')
                csv.writer(output, lineterminator='\n').writerows(rows)
                sections[0].update(storyboardText=output.getvalue(), storyboardFormat='csv')
            elif suffix == '.csv':
                sections[0].update(storyboardText=text, storyboardFormat='csv')
    except DocumentError:
        raise
    except ImportError:
        raise DocumentError('此主机缺少文档解析依赖，请安装 service/requirements.txt 后重启。') from None
    except Exception:
        raise DocumentError('文件无法读取，可能已损坏、加密或扩展名与内容不符。请用原软件另存后重试。') from None
    if not sections or not any(s['text'].strip() for s in sections):
        raise DocumentError('文件中没有可导入的正文。')
    if sum(len(s['text']) + len(s.get('storyboardText', '')) for s in sections) > MAX_TEXT:
        raise DocumentError('提取内容超过 100 万字，请按分集拆分后导入。')
    from project_metadata import detect_sources, suggest
    sources, document_sources = [], None
    for section in sections:
        embedded = section.pop('_metadataSources', None)
        rows = section.pop('_metadataRows', None)
        if embedded is not None:
            document_sources = embedded
        sources.append((section['name'], rows if rows is not None else section['text']))
    metadata = detect_sources(document_sources if document_sources is not None else sources, filename,
                              shared_heading_limit=document_sources is not None)
    return dict(filename=filename, sections=sections, warnings=warnings, metadata=metadata,
                suggestedMetadata=suggest("\n".join(section["text"] for section in sections), filename, metadata))
