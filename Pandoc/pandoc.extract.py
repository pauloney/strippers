#!/usr/bin/env python3
"""
pandoc_extract.py
================
Extract and separate text, math, and per-language content from a LaTeX file.

Language detection supports both Babel and Polyglossia conventions.

  Standard Babel:
    \\selectlanguage{lang}
    \\begin{otherlanguage}{lang} ... \\end{otherlanguage}
    \\begin{otherlanguage*}{lang} ... \\end{otherlanguage*}
    \\foreignlanguage{lang}{text}

  Polyglossia / simple-Babel:
    \\begin{lang} ... \\end{lang}
    \\textlang{text}

Language names are resolved to BCP-47 tags via the supplied mapping files.
Each non-default language produces a separate output file named by its BCP-47
tag, e.g.  stem.fr.txt,  stem.pt.txt,  stem.de.txt.

Usage:
    python3 pandoc_extract.py input.tex [options]

Options:
    --output-dir  -o  DIR    Output directory (default: same as input)
    --format      -f  MODE   plain | annotated | json | all  (default: all)
    --babel-map       FILE   Babel language->BCP-47 mapping file
                             (overrides the shared Aux/ file; falls back to
                             built-in if neither is present)
    --polyglossia-map FILE   Polyglossia language->BCP-47 mapping file
                             (same priority scheme)
    --default-lang    LANG   BCP-47 tag for the document's base language
                             (default: en)

BCP-47 mapping files are loaded automatically from the shared Aux/ directory
one level above this script.  --babel-map / --polyglossia-map override them.

Requires: pandoc >= 2.0 on PATH.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


# ---------------------------------------------------------------------------
# BCP-47 mapping tables
# ---------------------------------------------------------------------------

def load_mapping(path: Path) -> dict[str, str]:
    """
    Load a two-column whitespace-separated mapping file.
    Returns {lowercase_language_name: bcp47_tag}.
    Lines that are empty or start with # are ignored.
    """
    mapping: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            mapping[parts[0].lower()] = parts[1]
    return mapping


def _default_babel_map() -> dict[str, str]:
    """Minimal built-in fallback if no mapping file is supplied."""
    return {
        "english": "en", "american": "en-US", "british": "en-GB",
        "french": "fr", "german": "de", "spanish": "es",
        "portuguese": "pt", "brazilian": "pt-BR", "italian": "it",
        "dutch": "nl", "russian": "ru", "polish": "pl",
        "greek": "el", "latin": "la", "catalan": "ca",
        "swedish": "sv", "danish": "da", "finnish": "fi",
        "norwegian": "no", "czech": "cs", "slovak": "sk",
        "hungarian": "hu", "romanian": "ro", "turkish": "tr",
        "arabic": "ar", "hebrew": "he", "chinese": "zh",
        "japanese": "ja", "korean": "ko",
    }


def _default_polyglossia_map() -> dict[str, str]:
    """Minimal built-in fallback if no mapping file is supplied."""
    return _default_babel_map()


def _load_aux_map(filename: str) -> dict[str, str] | None:
    """
    Look for *filename* in the Aux/ directory one level above this script
    (i.e. the project root).  Returns the parsed mapping, or None if the
    file is not found.  This is the shared location for BCP-47 mapping files
    used by all strippers in the family.
    """
    aux_dir = Path(__file__).resolve().parent.parent / "Aux"
    path    = aux_dir / filename
    if path.exists():
        return load_mapping(path)
    return None


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class TextFragment:
    kind: Literal["text", "inline_math", "display_math"]
    content: str
    language: str = "en"       # BCP-47 tag
    context: str = "body"      # structural context (paragraph, heading-N, ...)


@dataclass
class ExtractedDocument:
    source_file: str
    default_lang: str
    fragments: list[TextFragment] = field(default_factory=list)

    # ------------------------------------------------------------------ views

    def fragments_for(self, lang: str) -> list[TextFragment]:
        return [f for f in self.fragments if f.language == lang]

    def all_languages(self) -> list[str]:
        """Return languages in order of first appearance."""
        seen: list[str] = []
        for f in self.fragments:
            if f.language not in seen:
                seen.append(f.language)
        return seen

    def text_only(self, lang: str | None = None) -> str:
        frags = self.fragments_for(lang) if lang else self.fragments
        parts = []
        for f in frags:
            if f.kind == "text":
                parts.append(f.content)
            elif f.kind == "inline_math":
                parts.append(" [...] ")
            elif f.kind == "display_math":
                parts.append("\n[... display math ...]\n")
        return _normalise_whitespace("".join(parts))

    def math_only(self, lang: str | None = None) -> str:
        frags = self.fragments_for(lang) if lang else self.fragments
        lines = []
        inline_n = display_n = 0
        for f in frags:
            if f.kind == "inline_math":
                inline_n += 1
                lines.append(f"[inline {inline_n}]  $  {f.content}  $")
            elif f.kind == "display_math":
                display_n += 1
                lines.append(
                    f"[display {display_n}]\n"
                    f"\\[\n  {f.content}\n\\]"
                )
        return "\n\n".join(lines)

    def annotated(self, lang: str | None = None) -> str:
        frags = self.fragments_for(lang) if lang else self.fragments
        parts = []
        inline_n = display_n = 0
        for f in frags:
            if f.kind == "text":
                parts.append(f.content)
            elif f.kind == "inline_math":
                inline_n += 1
                parts.append(f"[INLINE_MATH_{inline_n}: {f.content}]")
            elif f.kind == "display_math":
                display_n += 1
                parts.append(f"\n[DISPLAY_MATH_{display_n}:\n  {f.content}\n]")
        return _normalise_whitespace("".join(parts))

    def to_json(self) -> str:
        langs = self.all_languages()
        return json.dumps(
            {
                "source": self.source_file,
                "default_language": self.default_lang,
                "languages_found": langs,
                "fragments": [
                    {
                        "kind": f.kind,
                        "language": f.language,
                        "content": f.content,
                        "context": f.context,
                    }
                    for f in self.fragments
                ],
                "summary": {
                    lang: {
                        "text_fragments": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "text"
                        ),
                        "inline_math": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "inline_math"
                        ),
                        "display_math": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "display_math"
                        ),
                    }
                    for lang in langs
                },
            },
            indent=2,
            ensure_ascii=False,
        )


# ---------------------------------------------------------------------------
# Pre-processing pass: language-aware chunker
# ---------------------------------------------------------------------------
# Pandoc does not understand \selectlanguage, \begin{french}, or \textfrench{}.
# We therefore split the raw .tex source into (bcp47_tag, tex_snippet) pairs
# BEFORE invoking Pandoc, then parse each snippet independently.

# ---------------------------------------------------------------------------
# Language-switching patterns
#
# Two families of constructs exist:
#
#   POLYGLOSSIA / simple-Babel style  (language encoded in the command name):
#     \selectlanguage{lang}
#     \begin{lang} ... \end{lang}
#     \textlang{text}
#
#   STANDARD BABEL style  (language passed as a separate mandatory argument):
#     \begin{otherlanguage}{lang}  ...  \end{otherlanguage}
#     \begin{otherlanguage*}{lang} ...  \end{otherlanguage*}
#     \foreignlanguage{lang}{text}
#
# All six forms are handled below.
# ---------------------------------------------------------------------------

# Declarative switch — same for both packages
_RE_SELECT = re.compile(
    r"\\selectlanguage\s*\{([^}]+)\}",
    re.IGNORECASE,
)

# Babel otherlanguage / otherlanguage* begin:
#   \begin{otherlanguage}{portuguese}
#   \begin{otherlanguage*}{portuguese}
_RE_OTHERLANG_BEGIN = re.compile(
    r"\\begin\s*\{otherlanguage\*?\}\s*\{([^}]+)\}",
    re.IGNORECASE,
)

# Babel otherlanguage / otherlanguage* end
_RE_OTHERLANG_END = re.compile(
    r"\\end\s*\{otherlanguage\*?\}",
    re.IGNORECASE,
)

# Babel inline: \foreignlanguage{lang}{text}
_RE_FOREIGN = re.compile(
    r"\\foreignlanguage\s*\{([^}]+)\}\s*\{",
    re.IGNORECASE,
)

# Polyglossia-style generic \begin{lang} / \end{lang}
_RE_ENV_BEGIN = re.compile(
    r"\\begin\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",
    re.IGNORECASE,
)
_RE_ENV_END = re.compile(
    r"\\end\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",
    re.IGNORECASE,
)

# Polyglossia-style \textlang{text}
_RE_INLINE_CMD = re.compile(
    r"\\text([a-zA-Z]+)\s*\{",
    re.IGNORECASE,
)


def _balanced_brace_end(src: str, open_pos: int) -> int:
    """
    Given *src* and the index of an opening '{' at *open_pos*,
    return the index of the matching closing '}'.  Returns -1 if not found.
    """
    depth = 0
    i = open_pos
    while i < len(src):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def chunk_by_language(
    src: str,
    babel_map: dict[str, str],
    polyglossia_map: dict[str, str],
    default_lang: str,
) -> list[tuple[str, str]]:
    """
    Split *src* into a list of (bcp47_tag, tex_snippet) pairs.

    The combined lookup table is  babel_map U polyglossia_map  (Babel wins on
    any conflict).  All six language-switching constructs are handled:

    Standard Babel:
      \\selectlanguage{lang}                   — declarative switch
      \\begin{otherlanguage}{lang} ... \\end{otherlanguage}
      \\begin{otherlanguage*}{lang} ... \\end{otherlanguage*}
      \\foreignlanguage{lang}{text}            — inline switch

    Polyglossia / simple-Babel:
      \\begin{lang} ... \\end{lang}            — environment switch
      \\textlang{text}                         — inline switch
    """
    combined: dict[str, str] = {**polyglossia_map, **babel_map}

    chunks: list[tuple[str, str]] = []
    lang_stack: list[str] = [default_lang]
    # Track depth of otherlanguage nesting separately so \end{otherlanguage}
    # can be matched independently of whether the env name is a known language.
    otherlang_depth: int = 0
    buf = ""
    i = 0
    n = len(src)

    def flush() -> None:
        nonlocal buf
        if buf.strip():
            chunks.append((lang_stack[-1], buf))
        buf = ""

    def resolve(name: str) -> str:
        """Resolve a language name to a BCP-47 tag, or keep current tag."""
        return combined.get(name.strip().lower(), lang_stack[-1])

    while i < n:

        # ------------------------------------------------------------------ #
        # 1.  \selectlanguage{lang}   — declarative switch (both packages)   #
        # ------------------------------------------------------------------ #
        m = _RE_SELECT.match(src, i)
        if m:
            flush()
            lang_stack = [resolve(m.group(1))]   # reset stack to single entry
            i = m.end()
            continue

        # ------------------------------------------------------------------ #
        # 2a. \begin{otherlanguage}{lang}  /  \begin{otherlanguage*}{lang}   #
        # ------------------------------------------------------------------ #
        m = _RE_OTHERLANG_BEGIN.match(src, i)
        if m:
            flush()
            lang_stack.append(resolve(m.group(1)))
            otherlang_depth += 1
            i = m.end()
            continue

        # ------------------------------------------------------------------ #
        # 2b. \end{otherlanguage}  /  \end{otherlanguage*}                   #
        # ------------------------------------------------------------------ #
        m = _RE_OTHERLANG_END.match(src, i)
        if m:
            flush()
            if otherlang_depth > 0:
                otherlang_depth -= 1
                if len(lang_stack) > 1:
                    lang_stack.pop()
            i = m.end()
            continue

        # ------------------------------------------------------------------ #
        # 3.  \foreignlanguage{lang}{text}   — Babel inline switch           #
        # ------------------------------------------------------------------ #
        m = _RE_FOREIGN.match(src, i)
        if m:
            bcp47 = resolve(m.group(1))
            open_pos = m.end() - 1          # points at the second '{'
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                inline_content = src[open_pos + 1 : close_pos]
                flush()
                chunks.append((bcp47, inline_content))
                i = close_pos + 1
                continue
            # Malformed — treat as normal text
            buf += src[i]
            i += 1
            continue

        # ------------------------------------------------------------------ #
        # 4.  \begin{lang}   — Polyglossia / simple-Babel environment        #
        # ------------------------------------------------------------------ #
        m = _RE_ENV_BEGIN.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush()
                lang_stack.append(combined[env])
                i = m.end()
                continue
            # Not a language environment — normal text
            buf += src[i]
            i += 1
            continue

        # ------------------------------------------------------------------ #
        # 5.  \end{lang}   — Polyglossia / simple-Babel environment          #
        # ------------------------------------------------------------------ #
        m = _RE_ENV_END.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush()
                if len(lang_stack) > 1:
                    lang_stack.pop()
                i = m.end()
                continue
            buf += src[i]
            i += 1
            continue

        # ------------------------------------------------------------------ #
        # 6.  \textlang{text}   — Polyglossia inline switch                  #
        # ------------------------------------------------------------------ #
        m = _RE_INLINE_CMD.match(src, i)
        if m:
            lang_name = m.group(1).lower()
            if lang_name in combined:
                open_pos = m.end() - 1
                close_pos = _balanced_brace_end(src, open_pos)
                if close_pos != -1:
                    inline_content = src[open_pos + 1 : close_pos]
                    flush()
                    chunks.append((combined[lang_name], inline_content))
                    i = close_pos + 1
                    continue
            # Unknown \textXXX — normal text
            buf += src[i]
            i += 1
            continue

        # ------------------------------------------------------------------ #
        # 7.  Everything else                                                 #
        # ------------------------------------------------------------------ #
        buf += src[i]
        i += 1

    flush()
    return chunks


# ---------------------------------------------------------------------------
# Pandoc invocation
# ---------------------------------------------------------------------------

_LATEX_WRAPPER = (
    "\\documentclass{{article}}\n"
    "\\usepackage{{amsmath,amssymb,fontenc}}\n"
    "\\begin{{document}}\n"
    "{body}\n"
    "\\end{{document}}\n"
)


def run_pandoc_on_string(tex_src: str) -> dict:
    """
    Run pandoc on a raw TeX snippet (passed via stdin) and return the JSON AST.
    Wraps bare snippets in a minimal document shell so Pandoc parses cleanly.
    """
    if r"\documentclass" not in tex_src:
        tex_src = _LATEX_WRAPPER.format(body=tex_src)

    result = subprocess.run(
        ["pandoc", "-f", "latex", "-t", "json", "--wrap=none"],
        input=tex_src,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        return {"blocks": []}   # non-fatal: skip unparseable chunk
    return json.loads(result.stdout)


def run_pandoc_on_file(tex_path: Path) -> dict:
    """Run pandoc on *tex_path* and return the parsed JSON AST."""
    result = subprocess.run(
        ["pandoc", "-f", "latex", "-t", "json", "--wrap=none", str(tex_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        print("ERROR: pandoc failed:", file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        sys.exit(1)
    return json.loads(result.stdout)


# ---------------------------------------------------------------------------
# AST walker
# ---------------------------------------------------------------------------

class ASTWalker:
    """
    Walk a Pandoc JSON AST and collect TextFragment objects,
    tagging every fragment with the supplied *language* BCP-47 tag.
    """

    def __init__(self, language: str = "en"):
        self.fragments: list[TextFragment] = []
        self._language = language
        self._context: str = "body"

    def walk_ast(self, ast: dict) -> list[TextFragment]:
        for block in ast.get("blocks", []):
            self._walk_block(block)
        return self.fragments

    # -- block-level nodes --------------------------------------------------

    def _walk_block(self, node: dict):
        t = node.get("t")
        c = node.get("c")

        if t == "Header":
            level, _attr, inlines = c
            old = self._context
            self._context = f"heading-{level}"
            self._push_text("\n\n")
            self._walk_inlines(inlines)
            self._push_text("\n")
            self._context = old

        elif t in ("Para", "Plain"):
            old = self._context
            self._context = "paragraph"
            self._push_text("\n\n")
            self._walk_inlines(c)
            self._context = old

        elif t == "BlockQuote":
            old = self._context
            self._context = "blockquote"
            for block in c:
                self._walk_block(block)
            self._context = old

        elif t in ("BulletList", "OrderedList"):
            items = c if t == "BulletList" else c[1]
            for item_blocks in items:
                self._push_text("\n")
                for block in item_blocks:
                    self._walk_block(block)

        elif t == "DefinitionList":
            for term_inlines, definitions in c:
                self._push_text("\n")
                self._walk_inlines(term_inlines)
                for defn_blocks in definitions:
                    for block in defn_blocks:
                        self._walk_block(block)

        elif t == "Div":
            _attr, blocks = c
            for block in blocks:
                self._walk_block(block)

        elif t == "Figure":
            _attr, _caption, blocks = c
            for block in blocks:
                self._walk_block(block)

        elif t == "Table":
            self._walk_table(c)

        elif t == "Math":
            _math_type, source = c
            self._append(TextFragment(
                kind="display_math",
                content=source.strip(),
                language=self._language,
                context=self._context,
            ))

        # HorizontalRule, CodeBlock, RawBlock intentionally skipped

    # -- inline-level nodes -------------------------------------------------

    def _walk_inlines(self, inlines: list):
        for node in inlines:
            self._walk_inline(node)

    def _walk_inline(self, node: dict):
        t = node.get("t")
        c = node.get("c")

        if t == "Str":
            self._push_text(c)
        elif t == "Space":
            self._push_text(" ")
        elif t in ("SoftBreak", "LineBreak"):
            self._push_text(" ")
        elif t == "Math":
            math_type_node, source = c
            kind = (
                "inline_math"
                if math_type_node.get("t") == "InlineMath"
                else "display_math"
            )
            self._append(TextFragment(
                kind=kind,
                content=source.strip(),
                language=self._language,
                context=self._context,
            ))
        elif t in ("Emph", "Strong", "Strikeout", "Superscript",
                   "Subscript", "SmallCaps"):
            self._walk_inlines(c)
        elif t == "Quoted":
            _quote_type, inlines = c
            self._walk_inlines(inlines)
        elif t == "Span":
            _attr, inlines = c
            self._walk_inlines(inlines)
        elif t == "Link":
            _attr, inlines, _target = c
            self._walk_inlines(inlines)
        elif t == "Image":
            _attr, inlines, _target = c
            self._walk_inlines(inlines)
        elif t == "Note":
            for block in c:
                self._walk_block(block)
        elif t == "Cite":
            _citations, inlines = c
            self._walk_inlines(inlines)

        # Code, RawInline intentionally skipped

    # -- table helper -------------------------------------------------------

    def _walk_table(self, c):
        try:
            _attr, _caption, _col_specs, head, body_list, foot = c
            for row in head[1]:
                for cell in row[1]:
                    for block in cell[4]:
                        self._walk_block(block)
            for body in body_list:
                for row in body[3]:
                    for cell in row[1]:
                        for block in cell[4]:
                            self._walk_block(block)
            for row in foot[1]:
                for cell in row[1]:
                    for block in cell[4]:
                        self._walk_block(block)
        except Exception:
            pass

    # -- fragment accumulation ----------------------------------------------

    def _push_text(self, s: str):
        """Accumulate text, merging into the previous fragment when possible."""
        if (
            self.fragments
            and self.fragments[-1].kind == "text"
            and self.fragments[-1].language == self._language
        ):
            self.fragments[-1].content += s
        else:
            self._append(TextFragment(
                kind="text",
                content=s,
                language=self._language,
                context=self._context,
            ))

    def _append(self, frag: TextFragment):
        self.fragments.append(frag)


# ---------------------------------------------------------------------------
# Top-level extraction pipeline
# ---------------------------------------------------------------------------

def extract(
    tex_path: Path,
    babel_map: dict[str, str],
    polyglossia_map: dict[str, str],
    default_lang: str,
) -> ExtractedDocument:
    """
    Full pipeline:
      1. Read raw .tex source.
      2. Chunk by language (pre-processing pass).
      3. Parse each chunk independently with Pandoc.
      4. Walk each AST, tagging every fragment with its BCP-47 language.
      5. Return the combined ExtractedDocument.
    """
    src = tex_path.read_text(encoding="utf-8")

    print("Chunking source by language...", flush=True)
    chunks = chunk_by_language(src, babel_map, polyglossia_map, default_lang)

    if not chunks:
        chunks = [(default_lang, src)]

    print(f"Found {len(chunks)} language chunk(s).  Parsing with pandoc...",
          flush=True)

    all_fragments: list[TextFragment] = []
    for idx, (lang, snippet) in enumerate(chunks, 1):
        print(f"  [{idx:3d}/{len(chunks)}]  lang={lang:<12s}  "
              f"{len(snippet):6d} chars", flush=True)
        ast = run_pandoc_on_string(snippet)
        walker = ASTWalker(language=lang)
        all_fragments.extend(walker.walk_ast(ast))

    return ExtractedDocument(
        source_file=str(tex_path),
        default_lang=default_lang,
        fragments=all_fragments,
    )


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def write_outputs(
    doc: ExtractedDocument,
    stem: str,
    out_dir: Path,
    fmt: str,
) -> list[Path]:
    """
    Write output files and return the list of paths created.

    File naming convention:
        stem.<bcp47_tag>.txt            plain text for that language
        stem.<bcp47_tag>.math.txt       math expressions for that language
        stem.<bcp47_tag>.annotated.txt  text with inline math markers
        stem.extracted.json             full structured document (all languages)

    BCP-47 tags containing hyphens are written with hyphens preserved,
    e.g.  stem.pt-BR.txt  for Brazilian Portuguese.
    """
    written: list[Path] = []

    for lang in doc.all_languages():
        tag = lang      # preserve hyphens: pt-BR, en-GB, etc.

        if fmt in ("plain", "all"):
            text_content = doc.text_only(lang)
            math_content = doc.math_only(lang)
            if text_content:
                p = out_dir / f"{stem}.{tag}.txt"
                p.write_text(text_content, encoding="utf-8")
                written.append(p)
            if math_content:
                p = out_dir / f"{stem}.{tag}.math.txt"
                p.write_text(math_content, encoding="utf-8")
                written.append(p)

        if fmt in ("annotated", "all"):
            content = doc.annotated(lang)
            if content:
                p = out_dir / f"{stem}.{tag}.annotated.txt"
                p.write_text(content, encoding="utf-8")
                written.append(p)

    if fmt in ("json", "all"):
        p = out_dir / f"{stem}.extracted.json"
        p.write_text(doc.to_json(), encoding="utf-8")
        written.append(p)

    return written


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def _normalise_whitespace(s: str) -> str:
    """Collapse runs of blank lines; strip trailing spaces on each line."""
    s = re.sub(r" +\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _check_pandoc():
    try:
        subprocess.run(["pandoc", "--version"], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("ERROR: pandoc not found.  Please install pandoc >= 2.0.",
              file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Extract text, math, and per-language content from a LaTeX file.\n"
            "Supports Babel and Polyglossia language-switching conventions."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input",
                   help="Input .tex file")
    p.add_argument("--output-dir", "-o", default=None,
                   help="Output directory (default: same directory as input)")
    p.add_argument(
        "--format", "-f",
        choices=["plain", "annotated", "json", "all"],
        default="all",
        help=(
            "plain      -> per-language .txt + .math.txt files\n"
            "annotated  -> per-language .annotated.txt files\n"
            "json       -> single .extracted.json (all languages)\n"
            "all        -> all of the above (default)"
        ),
    )
    p.add_argument("--babel-map", default=None, metavar="FILE",
                   help="Babel language->BCP-47 mapping file "
                        "(two whitespace-separated columns)")
    p.add_argument("--polyglossia-map", default=None, metavar="FILE",
                   help="Polyglossia language->BCP-47 mapping file "
                        "(two whitespace-separated columns)")
    p.add_argument("--default-lang", default="en", metavar="BCP47",
                   help="BCP-47 tag for the document's base language "
                        "(default: en)")
    return p.parse_args()


def main():
    args = parse_args()
    _check_pandoc()

    tex_path = Path(args.input).resolve()
    if not tex_path.exists():
        print(f"ERROR: file not found: {tex_path}", file=sys.stderr)
        sys.exit(1)

    # Load mapping tables ---------------------------------------------------
    # Priority: explicit flag > shared Aux/ file > built-in fallback
    if args.babel_map:
        babel_map = load_mapping(Path(args.babel_map))
        print(f"Babel map             : {args.babel_map}")
    else:
        babel_map = _load_aux_map("BCP-47_Babel_mapping")
        if babel_map is not None:
            print("Babel map             : Aux/BCP-47_Babel_mapping")
        else:
            babel_map = _default_babel_map()
            print("Babel map             : built-in fallback "
                  "(use --babel-map or add Aux/BCP-47_Babel_mapping "
                  "for full coverage)")

    if args.polyglossia_map:
        polyglossia_map = load_mapping(Path(args.polyglossia_map))
        print(f"Polyglossia map       : {args.polyglossia_map}")
    else:
        polyglossia_map = _load_aux_map("BCP-47_Polyglossia_mapping")
        if polyglossia_map is not None:
            print("Polyglossia map       : Aux/BCP-47_Polyglossia_mapping")
        else:
            polyglossia_map = _default_polyglossia_map()
            print("Polyglossia map       : built-in fallback "
                  "(use --polyglossia-map or add Aux/BCP-47_Polyglossia_mapping "
                  "for full coverage)")

    out_dir = (
        Path(args.output_dir).resolve() if args.output_dir else tex_path.parent
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    # Run pipeline ----------------------------------------------------------
    doc = extract(tex_path, babel_map, polyglossia_map, args.default_lang)
    written = write_outputs(doc, tex_path.stem, out_dir, args.format)

    # Summary ---------------------------------------------------------------
    langs = doc.all_languages()
    print()
    print("=" * 62)
    print("  Extraction summary")
    print("=" * 62)
    print(f"  Source file       : {tex_path.name}")
    print(f"  Default language  : {args.default_lang}")
    print(f"  Languages found   : {', '.join(langs)}")
    print()
    for lang in langs:
        frags = doc.fragments_for(lang)
        n_txt = sum(1 for f in frags if f.kind == "text")
        n_im  = sum(1 for f in frags if f.kind == "inline_math")
        n_dm  = sum(1 for f in frags if f.kind == "display_math")
        print(f"  [{lang:<14s}]  "
              f"text={n_txt:4d}  inline_math={n_im:3d}  display_math={n_dm:3d}")
    print()
    print("  Files written:")
    for path in written:
        print(f"    -> {path.name}")
    print("=" * 62)


if __name__ == "__main__":
    main()
