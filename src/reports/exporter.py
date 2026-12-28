#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Report Exporter - Export reports to various formats
===================================================

Supports: Markdown, PDF, DOCX, HTML, TXT
"""

import base64
import html as html_lib
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from dataclasses import dataclass


# Ohne rohes LaTeX, Makros und Kopfdaten: Sie könnten Dateien dieses Rechners einlesen.
_PANDOC_FORMAT = ("markdown-raw_tex-raw_attribute-latex_macros"
                  "-yaml_metadata_block-pandoc_title_block-mmd_title_block")

# Befehle, die in Formeln stehen dürfen. Eine Formel mit anderen Befehlen erscheint als Text.
_MATH_COMMANDS = """
frac dfrac tfrac cfrac binom dbinom tbinom sqrt sum prod coprod int iint iiint oint lim limsup
liminf sup inf max min arg det dim ker gcd deg exp ln log lg sin cos tan cot sec csc
arcsin arccos arctan sinh cosh tanh coth Pr hom mod bmod pmod pod
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi
varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi
Pi Sigma Upsilon Phi Psi Omega aleph hbar ell Re Im wp partial nabla infty emptyset varnothing
forall exists nexists neg lnot land lor wedge vee cap cup bigcap bigcup bigwedge bigvee bigoplus
bigotimes setminus in notin ni subset supset subseteq supseteq subsetneq supsetneq
cdot cdots ldots dots vdots ddots dotsb dotsc times div pm mp ast star circ bullet oplus ominus
otimes odot dagger ddagger le leq ge geq ne neq ll gg equiv sim simeq approx cong propto
leqslant geqslant lesssim gtrsim doteq intercal prec succ preceq succeq perp parallel mid nmid
models vdash
to gets mapsto rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow
xrightarrow xleftarrow longrightarrow longleftarrow longmapsto Longrightarrow Longleftrightarrow
implies impliedby iff
uparrow downarrow updownarrow hookrightarrow hookleftarrow nearrow searrow rightharpoonup
left right middle big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr langle rangle
lfloor rfloor lceil rceil lbrace rbrace lbrack rbrack lvert rvert lVert rVert vert Vert
hat widehat tilde widetilde bar overline underline vec dot ddot acute grave breve check overbrace
underbrace overset underset stackrel overrightarrow overleftarrow boxed
mathbb mathbf mathcal mathfrak mathit mathrm mathsf mathtt boldsymbol operatorname
text textbf textit textrm mbox quad qquad displaystyle textstyle scriptstyle limits nolimits
prime angle triangle square therefore because top bot colon nonumber notag not substack
begin end hline
"""

_PANDOC_FILTER = r"""
local environments = {aligned = true, alignedat = true, gathered = true, split = true,
  cases = true, matrix = true, pmatrix = true, bmatrix = true, Bmatrix = true, vmatrix = true,
  Vmatrix = true, smallmatrix = true, array = true}

local function harmless(formula)
  if formula:find("^^", 1, true) then return false end
  local rest = formula:gsub("\\\\", " "):gsub("\\%%", " ")
  if rest:find("%", 1, true) then return false end  -- Kommentarzeichen verdeckt den Rest der Zeile
  for name in rest:gmatch("\\(%a+)") do
    if not commands[name] then return false end
  end
  for word, name in rest:gmatch("\\(%a+)%s*{%s*([^{}]-)%s*}") do
    if (word == "begin" or word == "end") and not environments[name] then return false end
  end
  local count = {}
  for _, word in ipairs({"begin", "end"}) do
    local _, used = rest:gsub("\\" .. word .. "%f[%A]", "")
    local _, named = rest:gsub("\\" .. word .. "%s*{%s*%a+%s*}", "")
    if used ~= named then return false end
    count[word] = used
  end
  return count["begin"] == count["end"]
end

-- Attribute wie latex-placement gelangen ungeprüft in die LaTeX-Datei.
local function plain(element)
  if element.attributes then element.attributes = {} end
  return element
end

local schemes = {http = true, https = true, mailto = true}

return {{
  Image = function(image)
    local path = images[image.src]
    if not path then return image.caption end
    image.src = path
    return plain(image)
  end,
  Math = function(math)
    if not harmless(math.text) then return pandoc.Code(math.text) end
  end,
  RawInline = function() return {} end,
  RawBlock = function() return {} end,
  Link = function(link)
    local scheme = link.target:match("^%s*(%a[%w+.-]*):")
    -- //server/datei wäre ein Zugriff auf eine Netzwerkfreigabe.
    if scheme and not schemes[scheme:lower()] or link.target:match("^%s*[/\\][/\\]") then
      return link.content
    end
    return plain(link)
  end,
  Div = plain, Span = plain, Header = plain, Code = plain, CodeBlock = plain,
  Figure = plain, Table = plain,
}}
"""


@dataclass
class ExportResult:
    """Result of an export operation."""
    success: bool
    filepath: Path = None
    format: str = ""
    error: str = ""


class ReportExporter:
    """
    Export reports to multiple formats.

    Supported formats:
    - md: Markdown (native)
    - txt: Plain text
    - html: HTML (simple conversion)
    - pdf: PDF (requires pandoc or weasyprint)
    - docx: Word (requires python-docx)
    """

    IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}

    def __init__(self, output_directory: Path, asset_dir: Optional[Path] = None):
        """
        Initialize the exporter.

        Args:
            output_directory: Base directory for exports
            asset_dir: Folder with images that the content may show as ``![text](file.png)``
        """
        self.asset_dir = Path(asset_dir) if asset_dir else None
        self.output_dir = Path(output_directory)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def export(
        self,
        content: str,
        base_name: str,
        formats: List[str],
        title: str = "",
        author: str = ""
    ) -> List[ExportResult]:
        """
        Export content to multiple formats.

        Args:
            content: Markdown content to export
            base_name: Base filename (without extension)
            formats: List of formats to export to
            title: Optional document title
            author: Optional author name

        Returns:
            List of ExportResult for each format
        """
        results = []
        safe_name = self._safe_filename(base_name)

        for fmt in formats:
            fmt = fmt.lower().strip(".")

            if fmt == "md":
                result = self._export_markdown(content, safe_name, title, author)
            elif fmt == "txt":
                result = self._export_text(content, safe_name)
            elif fmt == "html":
                result = self._export_html(content, safe_name, title)
            elif fmt == "pdf":
                result = self._export_pdf(content, safe_name, title, author)
            elif fmt == "docx":
                result = self._export_docx(content, safe_name, title, author)
            else:
                result = ExportResult(False, format=fmt, error=f"Unbekanntes Format: {fmt}")

            results.append(result)

        return results

    def _safe_filename(self, name: str) -> str:
        """Create a safe filename."""
        safe = "".join(c for c in name if c.isalnum() or c in " -_").strip()
        safe = safe.replace(" ", "_")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{safe}_{timestamp}" if safe else f"report_{timestamp}"

    def _export_markdown(self, content: str, name: str, title: str, author: str) -> ExportResult:
        """Export to Markdown."""
        try:
            filepath = self.output_dir / f"{name}.md"

            # Add metadata header
            header = ""
            if title or author:
                header = "---\n"
                if title:
                    header += f"title: {self._yaml_quote(title)}\n"
                if author:
                    header += f"author: {self._yaml_quote(author)}\n"
                header += f"date: {datetime.now().strftime('%Y-%m-%d')}\n"
                header += "---\n\n"

            filepath.write_text(header + content, encoding="utf-8")

            return ExportResult(True, filepath, "md")

        except Exception as e:
            return ExportResult(False, format="md", error=str(e))

    def _export_text(self, content: str, name: str) -> ExportResult:
        """Export to plain text."""
        try:
            filepath = self.output_dir / f"{name}.txt"

            filepath.write_text(self.markdown_to_plain_text(content), encoding="utf-8")

            return ExportResult(True, filepath, "txt")

        except Exception as e:
            return ExportResult(False, format="txt", error=str(e))

    @classmethod
    def asset_path(cls, asset_dir: Optional[Path], name: str) -> Optional[Path]:
        """Image inside ``asset_dir``. Paths, URLs and other file types are refused."""
        if asset_dir is None or Path(name).name != name or re.search(r'[\\/:]', name):
            return None
        path = Path(asset_dir) / name
        return path if path.suffix.lower() in cls.IMAGE_TYPES and path.is_file() else None

    @classmethod
    def pandoc_command(cls, markdown: Path, target: Path, work_dir: Path,
                       asset_dir: Optional[Path] = None, title: str = "",
                       author: str = "", day: str = "") -> List[str]:
        """Pandoc-Aufruf, der nur Bilder aus ``asset_dir`` und bekannte Formelbefehle übernimmt.

        Geprüft wird im gelesenen Dokument statt im Markdown-Text, weil sich ein Bildverweis
        auf viele Arten schreiben lässt.
        """
        def _quoted(text: str) -> str:
            return '"' + "".join(f"\\{byte:03d}" for byte in text.encode("utf-8")) + '"'

        images = [p for p in Path(asset_dir).iterdir()
                  if cls.asset_path(asset_dir, p.name)] if asset_dir else []
        allowed = ", ".join(f"[{_quoted(p.name)}] = {_quoted(p.resolve().as_posix())}"
                            for p in images)
        commands = ", ".join(f"[{_quoted(name)}] = true" for name in _MATH_COMMANDS.split())
        script = Path(work_dir) / "filter.lua"
        script.write_text(f"local images = {{{allowed}}}\nlocal commands = {{{commands}}}\n"
                          + _PANDOC_FILTER, encoding="utf-8")
        command = ["pandoc", str(markdown), "--standalone", f"--from={_PANDOC_FORMAT}",
                   f"--lua-filter={script}", "-o", str(target)]
        for key, value in (("title", title), ("author", author), ("date", day)):
            if value:
                command.append(f"--metadata={key}:{value}")
        if shutil.which("xelatex"):
            command.append("--pdf-engine=xelatex")
        return command

    @classmethod
    def write_pandoc_pdf(cls, content: str, filepath: Path, asset_dir: Optional[Path] = None,
                         title: str = "", author: str = "", day: str = "") -> None:
        """Write a PDF with pandoc.

        Raises:
            RuntimeError: mit verständlicher Fehlermeldung, wenn der Export scheitert
        """
        with tempfile.TemporaryDirectory() as folder:
            markdown = Path(folder) / "bericht.md"
            markdown.write_text(content, encoding="utf-8")
            command = cls.pandoc_command(markdown, Path(filepath).resolve(), Path(folder),
                                         asset_dir, title, author, day)
            try:
                result = subprocess.run(command, capture_output=True, timeout=120, cwd=folder)
            except FileNotFoundError:
                raise RuntimeError("pandoc nicht gefunden – bitte pandoc installieren") from None
            except subprocess.TimeoutExpired:
                raise RuntimeError("pandoc hat das Zeitlimit (120 s) überschritten") from None
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"pandoc-Fehler: {stderr[:500] or f'Exit-Code {result.returncode}'}")

    @classmethod
    def write_markdown_with_assets(cls, content: str, filepath: Path,
                                   asset_dir: Optional[Path]) -> None:
        """Write Markdown and copy the images it shows into a folder next to it."""
        folder = f"{filepath.stem}_dateien"

        def _copy(match):
            source = cls.asset_path(asset_dir, match.group(2))
            if source is None:
                return match.group(0)
            target = filepath.parent / folder
            target.mkdir(exist_ok=True)
            shutil.copyfile(source, target / source.name)
            return f"![{match.group(1)}](<{folder}/{source.name}>)"

        text = re.sub(r'!\[([^\]\n]*)\]\(([^)\n]+)\)', _copy, content)
        filepath.write_text(text, encoding="utf-8")

    @staticmethod
    def _yaml_quote(value: str) -> str:
        """Quote a scalar for YAML front matter (JSON strings are valid YAML)."""
        return json.dumps(str(value), ensure_ascii=False)

    @staticmethod
    def markdown_to_plain_text(content: str) -> str:
        """Strip Markdown syntax only -- literal characters like C#, #12 or file_name stay."""
        plain = content
        plain = re.sub(r'^[ \t]*(```|~~~)[^\n]*$\n?', '', plain, flags=re.MULTILINE)  # Fences
        plain = re.sub(r'^[ \t]{0,3}#{1,6}[ \t]+', '', plain, flags=re.MULTILINE)  # Headers
        plain = re.sub(r'^([ \t]*)[-*+][ \t]+', r'\1- ', plain, flags=re.MULTILINE)  # Lists
        plain = re.sub(r'\*\*(?=\S)(.+?)(?<=\S)\*\*', r'\1', plain)  # Bold
        plain = re.sub(r'(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])', r'\1', plain)  # Italic
        plain = re.sub(r'`([^`\n]+)`', r'\1', plain)  # Inline code
        plain = re.sub(r'!?\[([^\]\n]+)\]\([^)\n]+\)', r'\1', plain)  # Links/Bilder
        return plain

    @classmethod
    def render_html_document(cls, content: str, title: str = "",
                             asset_dir: Optional[Path] = None) -> str:
        """Render Markdown content as a complete, escaped HTML document."""
        html_content = cls.markdown_to_html(content, asset_dir)
        safe_title = html_lib.escape(title or 'Bericht')

        return f"""<!DOCTYPE html>
<html lang="de">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{safe_title}</title>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            line-height: 1.6;
            max-width: 800px;
            margin: 0 auto;
            padding: 20px;
            color: #333;
        }}
        h1 {{ border-bottom: 2px solid #3498db; padding-bottom: 10px; }}
        h2 {{ color: #2c3e50; margin-top: 30px; }}
        h3 {{ color: #34495e; }}
        code {{
            background: #f5f5f5;
            padding: 2px 6px;
            border-radius: 3px;
            font-family: 'Consolas', monospace;
        }}
        pre {{
            background: #f5f5f5;
            padding: 15px;
            border-radius: 5px;
            overflow-x: auto;
        }}
        blockquote {{
            border-left: 4px solid #3498db;
            margin: 0;
            padding-left: 20px;
            color: #666;
        }}
        table {{
            border-collapse: collapse;
            width: 100%;
            margin: 20px 0;
        }}
        th, td {{
            border: 1px solid #ddd;
            padding: 10px;
            text-align: left;
        }}
        th {{ background: #f5f5f5; }}
    </style>
</head>
<body>
{html_content}
<hr>
<p><small>Generiert am {datetime.now().strftime('%d.%m.%Y %H:%M')} mit NoteSpaceLLM</small></p>
</body>
</html>"""

    def _export_html(self, content: str, name: str, title: str) -> ExportResult:
        """Export to HTML."""
        try:
            filepath = self.output_dir / f"{name}.html"
            html = self.render_html_document(content, title, self.asset_dir)
            filepath.write_text(html, encoding="utf-8")

            return ExportResult(True, filepath, "html")

        except Exception as e:
            return ExportResult(False, format="html", error=str(e))

    # Erlaubte Link-Schemata; Links ohne Schema (relativ, #anker) sind ebenfalls erlaubt.
    SAFE_LINK_SCHEMES = ("http", "https", "mailto")

    @classmethod
    def _safe_href(cls, escaped_url: str) -> Optional[str]:
        """Return the (already escaped) URL if its scheme is safe, else None."""
        raw = html_lib.unescape(escaped_url)
        # Browser ignorieren Steuerzeichen/Whitespace im Schema ("java\tscript:")
        normalized = re.sub(r'[\x00-\x20\x7f]', '', raw)
        scheme_match = re.match(r'^([a-zA-Z][a-zA-Z0-9+.\-]*):', normalized)
        if scheme_match and scheme_match.group(1).lower() not in cls.SAFE_LINK_SCHEMES:
            return None
        return escaped_url

    def _markdown_to_html(self, markdown: str) -> str:
        """Convert Markdown to HTML (kompatibler Instanz-Aufruf)."""
        return self.markdown_to_html(markdown, self.asset_dir)

    @classmethod
    def markdown_to_html(cls, markdown: str, asset_dir: Optional[Path] = None) -> str:
        """Convert Markdown to HTML. Der gesamte Text wird HTML-escaped.

        Bilder werden nur aus ``asset_dir`` eingebettet, nie aus dem Netz geladen.
        """
        code_blocks = []
        inline_codes = []
        # NUL dient intern als Platzhalter-Begrenzer
        markdown = markdown.replace("\x00", "")

        # 1. Extract fenced code blocks first with HTML escaping
        def _store_code_block(match):
            code_text = match.group(2)
            escaped_code = html_lib.escape(code_text)
            idx = len(code_blocks)
            code_blocks.append(f'<pre><code>{escaped_code}</code></pre>')
            return f"\x00CODEBLOCK{idx}\x00"

        text = re.sub(r'```(\w*)\n?(.*?)```', _store_code_block, markdown, flags=re.DOTALL)

        # 2. Extract inline code with HTML escaping
        def _store_inline_code(match):
            code_text = match.group(1)
            escaped_code = html_lib.escape(code_text)
            idx = len(inline_codes)
            inline_codes.append(f'<code>{escaped_code}</code>')
            return f"\x00INLINECODE{idx}\x00"

        text = re.sub(r'`([^`]+)`', _store_inline_code, text)

        # 2b. Restlichen Text escapen -- verhindert HTML-/Script-Injection aus LLM-Ausgaben
        text = html_lib.escape(text)

        # 3. Headers (h1 to h6)
        text = re.sub(r'^###### (.+)$', r'<h6>\1</h6>', text, flags=re.MULTILINE)
        text = re.sub(r'^##### (.+)$', r'<h5>\1</h5>', text, flags=re.MULTILINE)
        text = re.sub(r'^#### (.+)$', r'<h4>\1</h4>', text, flags=re.MULTILINE)
        text = re.sub(r'^### (.+)$', r'<h3>\1</h3>', text, flags=re.MULTILINE)
        text = re.sub(r'^## (.+)$', r'<h2>\1</h2>', text, flags=re.MULTILINE)
        text = re.sub(r'^# (.+)$', r'<h1>\1</h1>', text, flags=re.MULTILINE)

        # 4. Bold and Italic
        text = re.sub(r'\*\*\*(.+?)\*\*\*', r'<strong><em>\1</em></strong>', text)
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
        text = re.sub(r'\*(.+?)\*', r'<em>\1</em>', text)

        # 5a. Bilder: eingebettet, wenn sie im erlaubten Ordner liegen, sonst nur ihr Text
        def _render_image(match):
            path = cls.asset_path(asset_dir, html_lib.unescape(match.group(2)))
            if path is None:
                return match.group(1)
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            images.append(f'<img src="data:{cls.IMAGE_TYPES[path.suffix.lower()]};base64,{data}" '
                          f'alt="{match.group(1)}" style="max-width:100%">')
            return f"\x00IMAGE{len(images) - 1}\x00"

        images = []
        text = re.sub(r'!\[([^\]\n]*)\]\(([^)\n]+)\)', _render_image, text)

        # 5. Links (nur sichere Schemata)
        def _render_link(match):
            label, url = match.group(1), match.group(2)
            href = cls._safe_href(url)
            if href is None:
                return label
            return f'<a href="{href}">{label}</a>'

        text = re.sub(r'\[(.+?)\]\((.+?)\)', _render_link, text)

        # 6. Lists
        lines = text.split('\n')
        in_list = False
        result = []
        for line in lines:
            if re.match(r'^\s*[-*]\s+', line):
                if not in_list:
                    result.append('<ul>')
                    in_list = True
                line = re.sub(r'^\s*[-*]\s+', '', line)
                result.append(f'<li>{line}</li>')
            else:
                if in_list:
                    result.append('</ul>')
                    in_list = False
                result.append(line)

        if in_list:
            result.append('</ul>')

        text = '\n'.join(result)

        # 7. Paragraphs
        text = re.sub(r'\n\n+', r'</p>\n<p>', text)
        text = f'<p>{text}</p>'

        # Clean up tags inside paragraphs
        text = re.sub(r'<p>\s*(<h[1-6]>)', r'\1', text)
        text = re.sub(r'(</h[1-6]>)\s*</p>', r'\1', text)
        text = re.sub(r'<p>\s*(<ul>)', r'\1', text)
        text = re.sub(r'(</ul>)\s*</p>', r'\1', text)
        text = re.sub(r'<p>\s*(<pre><code>)', r'\1', text)
        text = re.sub(r'(</code></pre>)\s*</p>', r'\1', text)
        text = re.sub(r'<p>\s*</p>', '', text)

        # 8. Restore code blocks and inline code
        for idx, cb_html in enumerate(code_blocks):
            text = text.replace(f"\x00CODEBLOCK{idx}\x00", cb_html)

        for idx, ic_html in enumerate(inline_codes):
            text = text.replace(f"\x00INLINECODE{idx}\x00", ic_html)

        for idx, image_html in enumerate(images):
            text = text.replace(f"\x00IMAGE{idx}\x00", image_html)

        return text

    def _export_pdf(self, content: str, name: str, title: str, author: str) -> ExportResult:
        """Export to PDF using pandoc or weasyprint."""
        try:
            filepath = self.output_dir / f"{name}.pdf"

            # Try pandoc first
            if self._try_pandoc_pdf(content, filepath, title, author):
                return ExportResult(True, filepath, "pdf")

            # Try weasyprint
            if self._try_weasyprint_pdf(content, filepath, title):
                return ExportResult(True, filepath, "pdf")

            return ExportResult(
                False, format="pdf",
                error="PDF-Export benoetigt pandoc oder weasyprint"
            )

        except Exception as e:
            return ExportResult(False, format="pdf", error=str(e))

    def _try_pandoc_pdf(self, content: str, filepath: Path, title: str, author: str) -> bool:
        """Try to export PDF with pandoc."""
        try:
            if not shutil.which("pandoc"):
                return False
            self.write_pandoc_pdf(content, filepath, self.asset_dir, title, author,
                                  datetime.now().strftime("%d.%m.%Y"))
            return filepath.exists()

        except Exception:
            return False

    def _try_weasyprint_pdf(self, content: str, filepath: Path, title: str) -> bool:
        """Try to export PDF with weasyprint."""
        try:
            from weasyprint import HTML

            html_content = self._markdown_to_html(content)
            html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{html_lib.escape(title or 'Bericht')}</title>
    <style>
        @page {{ margin: 2cm; }}
        body {{ font-family: sans-serif; line-height: 1.6; }}
        h1 {{ color: #2c3e50; }}
    </style>
</head>
<body>{html_content}</body>
</html>"""

            HTML(string=html).write_pdf(str(filepath))
            return True

        except ImportError:
            return False
        except Exception:
            return False

    def _export_docx(self, content: str, name: str, title: str, author: str) -> ExportResult:
        """Export to Word document."""
        try:
            from docx import Document
            from docx.shared import Inches, Pt
            from docx.enum.text import WD_PARAGRAPH_ALIGNMENT

            filepath = self.output_dir / f"{name}.docx"

            doc = Document()

            # Title
            if title:
                title_para = doc.add_heading(title, level=0)
                title_para.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER

            # Process content
            for line in content.split('\n'):
                line = line.strip()

                if not line:
                    continue

                image = re.fullmatch(r'!\[([^\]]*)\]\(([^)]+)\)', line)
                image_path = self.asset_path(self.asset_dir, image.group(2)) if image else None
                if image_path and image_path.suffix.lower() != ".webp":
                    doc.add_picture(str(image_path), width=Inches(6))
                    continue

                # Headers
                if line.startswith('### '):
                    doc.add_heading(line[4:], level=3)
                elif line.startswith('## '):
                    doc.add_heading(line[3:], level=2)
                elif line.startswith('# '):
                    doc.add_heading(line[2:], level=1)
                # List items
                elif line.startswith('- ') or line.startswith('* '):
                    doc.add_paragraph(line[2:], style='List Bullet')
                # Regular paragraphs
                else:
                    # Clean up markdown
                    clean_line = re.sub(r'\*\*(.+?)\*\*', r'\1', line)
                    clean_line = re.sub(r'\*(.+?)\*', r'\1', clean_line)
                    clean_line = re.sub(r'`(.+?)`', r'\1', clean_line)
                    doc.add_paragraph(clean_line)

            # Footer
            doc.add_paragraph()
            footer = doc.add_paragraph()
            footer.add_run(f"Generiert am {datetime.now().strftime('%d.%m.%Y %H:%M')} mit NoteSpaceLLM")
            footer.runs[0].font.size = Pt(8)
            footer.runs[0].font.italic = True

            doc.save(str(filepath))

            return ExportResult(True, filepath, "docx")

        except ImportError:
            return ExportResult(
                False, format="docx",
                error="python-docx nicht installiert. Installieren mit: pip install python-docx"
            )
        except Exception as e:
            return ExportResult(False, format="docx", error=str(e))
