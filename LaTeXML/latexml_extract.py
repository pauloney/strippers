#!/usr/bin/env python3
"""
latexml_extract.py
==================
Extract and separate text, math, and per-language content from a LaTeX file
using LaTeXML as the parsing engine.

LaTeXML converts the .tex source to a well-structured XML document in which
text and math are already in separate elements, \\input / \\include have been
expanded, all macros have been expanded, and language information is carried
in xml:lang attributes.  This tool walks that XML tree and produces the same
output format as the other strippers in the family.

Advantages over the pure-Python stripper
-----------------------------------------
  - Full macro expansion (\\newcommand, \\def, \\let) by a genuine TeX engine.
  - \\input / \\include followed natively — no latexpand needed.
  - Package-aware: LaTeXML knows amsmath, amsthm, hyperref, and ~100 others.
  - Text and math are already separated in the XML; no regex heuristics needed.
  - Language switching (Babel, Polyglossia) is handled by LaTeXML and
    reflected in xml:lang attributes on elements.
  - Math is also available in semantic form (the text= attribute on <Math>).

Architecture
------------
  Step 1  LaTeXML conversion
          Run  latexml --dest=<tmp>.xml <input>.tex
          LaTeXML expands \\input/\\include, macros, and language switching.

  Step 2  XML walk
          Parse the XML with Python's standard xml.etree.ElementTree.
          Walk every element:
            <Math mode="inline"  tex="...">  ->  inline_math  fragment
            <Math mode="display" tex="...">  ->  display_math fragment
            text nodes and tail text         ->  text         fragment
          Language is read from the xml:lang attribute on each element
          and propagated down the tree.

  Step 3  Reassemble
          Combine all fragments into a single ExtractedDocument and write
          the output files.

Usage
-----
    python3 latexml_extract.py input.tex [options]

Options
-------
    --output-dir  -o  DIR    Output directory (default: same as input)
    --format      -f  MODE   plain | annotated | json | all  (default: all)
    --default-lang    LANG   BCP-47 tag for base language (default: en)
    --keep-tmp               Keep the temporary XML file after processing
    --latexml-bin PATH       Path to the latexml executable
                             (default: searches PATH)
    --latexml-opts OPTS      Extra options passed verbatim to latexml
                             (e.g. "--preload=mypackage.sty")
    --semantic               Also record the text= semantic attribute from
                             LaTeXML in the JSON output

Per-project configuration (stripper-cfg/)
------------------------------------------
    stripper-cfg/latexml-opts.txt   one latexml option per line
    stripper-cfg/walk-elements.txt  element names to add to the walk set
    stripper-cfg/skip-elements.txt  element names to add to the skip set

Requires
--------
    LaTeXML >= 0.8  (latexml executable on PATH, or --latexml-bin)
    Python >= 3.10  (standard library only; no third-party packages)
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


# ===========================================================================
# Data structures
# ===========================================================================

@dataclass
class TextFragment:
    kind:     Literal["text", "inline_math", "display_math"]
    content:  str
    language: str = "en"
    context:  str = "body"
    semantic: str = ""


@dataclass
class ExtractedDocument:
    source_file:  str
    default_lang: str
    fragments:    list[TextFragment] = field(default_factory=list)

    def fragments_for(self, lang: str) -> list[TextFragment]:
        return [f for f in self.fragments if f.language == lang]

    def all_languages(self) -> list[str]:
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

    def to_json(self, include_semantic: bool = False) -> str:
        langs = self.all_languages()
        def frag_dict(f: TextFragment) -> dict:
            d = {
                "kind":     f.kind,
                "language": f.language,
                "content":  f.content,
                "context":  f.context,
            }
            if include_semantic and f.semantic:
                d["semantic"] = f.semantic
            return d
        return json.dumps(
            {
                "source":           self.source_file,
                "default_language": self.default_lang,
                "languages_found":  langs,
                "fragments":        [frag_dict(f) for f in self.fragments],
                "summary": {
                    lang: {
                        "text_fragments": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "text"),
                        "inline_math": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "inline_math"),
                        "display_math": sum(
                            1 for f in self.fragments
                            if f.language == lang and f.kind == "display_math"),
                    }
                    for lang in langs
                },
            },
            indent=2,
            ensure_ascii=False,
        )


# ===========================================================================
# Per-project configuration  (stripper-cfg/)
# ===========================================================================

def load_stripper_cfg(tex_path: Path) -> dict:
    cfg_dir = tex_path.parent / "stripper-cfg"
    result: dict = {
        "extra_latexml_opts":  [],
        "extra_walk_elements": set(),
        "extra_skip_elements": set(),
    }
    if not cfg_dir.is_dir():
        return result

    def _read_lines(filename: str) -> list[str]:
        p = cfg_dir / filename
        if not p.exists():
            return []
        return [
            line.strip()
            for line in p.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

    result["extra_latexml_opts"]  = _read_lines("latexml-opts.txt")
    result["extra_walk_elements"] = set(_read_lines("walk-elements.txt"))
    result["extra_skip_elements"] = set(_read_lines("skip-elements.txt"))
    return result


# ===========================================================================
# XML walker
# ===========================================================================

_WALK_ELEMENTS: frozenset[str] = frozenset({
    "document", "article", "book", "part", "chapter",
    "section", "subsection", "subsubsection",
    "paragraph", "subparagraph",
    "para", "p",
    "theorem", "proof", "lemma", "proposition", "corollary",
    "definition", "remark", "example", "note", "conjecture",
    "claim", "observation", "axiom", "assumption",
    "abstract", "quote", "quotation", "block",
    "itemize", "enumerate", "item", "description",
    "figure", "table", "caption",
    "emph", "text", "title", "tag",
    "equation", "equationgroup",
    "inline-para",
})

_SKIP_ELEMENTS: frozenset[str] = frozenset({
    "resource", "indexmark", "bibliography", "bibblock",
    "bibitem", "keywords",
    "XMath", "XMDual", "XMTok", "XMRef", "XMApp",
    "XMWrap", "XMArg", "XMHint", "XMText",
    "listing", "verbatim", "lstlisting",
    "ERROR",
})

_HEADING_CONTEXT: dict[str, str] = {
    "part":           "heading-0",
    "chapter":        "heading-1",
    "section":        "heading-2",
    "subsection":     "heading-3",
    "subsubsection":  "heading-4",
    "paragraph":      "heading-5",
    "subparagraph":   "heading-6",
}

_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def _bare_tag(tag: str) -> str:
    """Strip XML namespace prefix from a tag string."""
    return tag.split("}", 1)[1] if tag.startswith("{") else tag


class XMLWalker:
    """
    Walk a LaTeXML XML tree and produce TextFragment objects.

    Language is tracked via xml:lang attributes and propagated down the tree,
    so multilingual documents are handled without any pre-processing.
    """

    def __init__(
        self,
        default_lang:     str      = "en",
        include_semantic: bool     = False,
        extra_walk:       set[str] = frozenset(),
        extra_skip:       set[str] = frozenset(),
    ):
        self.fragments:     list[TextFragment] = []
        self._lang          = default_lang
        self._include_sem   = include_semantic
        self._context       = "body"
        self._walk_elements = _WALK_ELEMENTS | extra_walk
        self._skip_elements = _SKIP_ELEMENTS | extra_skip

    def walk(self, root: ET.Element) -> list[TextFragment]:
        self._walk_element(root)
        return self.fragments

    def _walk_element(self, el: ET.Element) -> None:
        tag = _bare_tag(el.tag)

        # Inherit language from xml:lang if present
        old_lang = self._lang
        lang_attr = el.get(_XML_LANG)
        if lang_attr:
            self._lang = lang_attr

        # ---- Math node ---------------------------------------------------
        if tag == "Math":
            self._handle_math(el)
            self._push_text(el.tail or "")
            self._lang = old_lang
            return

        # ---- Skipped subtree --------------------------------------------
        if tag in self._skip_elements:
            self._push_text(el.tail or "")
            self._lang = old_lang
            return

        # ---- Section headings -------------------------------------------
        if tag in _HEADING_CONTEXT:
            old_ctx = self._context
            self._context = _HEADING_CONTEXT[tag]
            self._push_text("\n\n")
            self._push_text(el.text or "")
            for child in el:
                self._walk_element(child)
            self._push_text("\n")
            self._context = old_ctx
            self._push_text(el.tail or "")
            self._lang = old_lang
            return

        # ---- Block-level (paragraph breaks) -----------------------------
        if tag in ("para", "theorem", "proof", "lemma", "proposition",
                   "corollary", "definition", "remark", "example",
                   "note", "conjecture", "claim", "observation",
                   "axiom", "assumption", "abstract", "equation",
                   "equationgroup", "figure", "table"):
            self._push_text("\n\n")
            self._push_text(el.text or "")
            for child in el:
                self._walk_element(child)
            self._push_text("\n\n")
            self._push_text(el.tail or "")
            self._lang = old_lang
            return

        # ---- Paragraph --------------------------------------------------
        if tag == "p":
            old_ctx = self._context
            self._context = "paragraph"
            self._push_text(el.text or "")
            for child in el:
                self._walk_element(child)
            self._context = old_ctx
            self._push_text(el.tail or "")
            self._lang = old_lang
            return

        # ---- Normal walk ------------------------------------------------
        if tag in self._walk_elements or tag not in self._skip_elements:
            old_ctx = self._context
            if tag in ("section", "subsection", "subsubsection",
                       "chapter", "part", "document", "article"):
                self._context = "body"
            self._push_text(el.text or "")
            for child in el:
                self._walk_element(child)
            self._context = old_ctx
            self._push_text(el.tail or "")

        self._lang = old_lang

    def _handle_math(self, el: ET.Element) -> None:
        mode     = el.get("mode", "inline")
        tex      = el.get("tex", "").strip()
        semantic = el.get("text", "") if self._include_sem else ""
        kind: Literal["inline_math", "display_math"] = (
            "display_math" if mode == "display" else "inline_math"
        )
        if not tex:
            return
        self.fragments.append(TextFragment(
            kind=kind, content=tex,
            language=self._lang, context=self._context,
            semantic=semantic,
        ))

    def _push_text(self, s: str) -> None:
        if not s:
            return
        s = re.sub(r"[ \t]+", " ", s)
        if not s.strip():
            if (self.fragments
                    and self.fragments[-1].kind == "text"
                    and self.fragments[-1].language == self._lang):
                if not self.fragments[-1].content.endswith(" "):
                    self.fragments[-1].content += " "
            return
        if (self.fragments
                and self.fragments[-1].kind == "text"
                and self.fragments[-1].language == self._lang):
            self.fragments[-1].content += s
        else:
            self.fragments.append(TextFragment(
                kind="text", content=s,
                language=self._lang, context=self._context,
            ))


# ===========================================================================
# LaTeXML runner
# ===========================================================================

def find_latexml(latexml_bin: str | None) -> str:
    if latexml_bin:
        if not Path(latexml_bin).exists():
            raise FileNotFoundError(f"latexml not found at: {latexml_bin}")
        return latexml_bin
    found = shutil.which("latexml")
    if not found:
        raise FileNotFoundError(
            "latexml not found on PATH.\n"
            "Install LaTeXML or supply --latexml-bin."
        )
    return found


def run_latexml(
    tex_path:     Path,
    latexml_bin:  str,
    latexml_opts: list[str],
    tmp_dir:      Path,
) -> Path | None:
    """
    Run latexml directly on the original .tex file.
    LaTeXML handles \\input/\\include expansion and macro expansion itself.
    Returns the path to the XML output, or None on failure.
    """
    xml_path = tmp_dir / f"{tex_path.stem}.xml"
    log_path = tmp_dir / f"{tex_path.stem}.log"

    cmd = [
        latexml_bin,
        f"--dest={xml_path}",
        f"--log={log_path}",
        "--quiet",
    ] + latexml_opts + [str(tex_path)]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    if not xml_path.exists():
        print("  ERROR: latexml produced no XML.", file=sys.stderr)
        if result.stderr:
            for line in result.stderr.splitlines()[:10]:
                print(f"    {line}", file=sys.stderr)
        return None

    return xml_path


def parse_xml(xml_path: Path) -> ET.Element | None:
    try:
        return ET.parse(str(xml_path)).getroot()
    except ET.ParseError as e:
        print(f"  ERROR: XML parse error in {xml_path.name}: {e}",
              file=sys.stderr)
        return None


# ===========================================================================
# Full extraction pipeline
# ===========================================================================

def extract(
    tex_path:         Path,
    default_lang:     str,
    latexml_bin:      str,
    latexml_opts:     list[str],
    keep_tmp:         bool      = False,
    include_semantic: bool      = False,
    extra_walk:       set[str]  = frozenset(),
    extra_skip:       set[str]  = frozenset(),
) -> ExtractedDocument:
    """
    Run latexml once on the original .tex file, then walk the XML.
    No pre-processing of the LaTeX source is performed by this tool.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="latexml_extract_"))

    try:
        print("  Running latexml...", flush=True)
        xml_path = run_latexml(tex_path, latexml_bin, latexml_opts, tmp_dir)

        if xml_path is None:
            return ExtractedDocument(str(tex_path), default_lang, [])

        print("  Parsing XML...", flush=True)
        root = parse_xml(xml_path)

        if root is None:
            return ExtractedDocument(str(tex_path), default_lang, [])

        print("  Walking XML tree...", flush=True)
        walker = XMLWalker(
            default_lang     = default_lang,
            include_semantic = include_semantic,
            extra_walk       = extra_walk,
            extra_skip       = extra_skip,
        )
        fragments = walker.walk(root)

    finally:
        if not keep_tmp:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        else:
            print(f"  Temporary files kept in: {tmp_dir}", flush=True)

    return ExtractedDocument(str(tex_path), default_lang, fragments)


# ===========================================================================
# Output writers
# ===========================================================================

def write_outputs(
    doc:     ExtractedDocument,
    stem:    str,
    out_dir: Path,
    fmt:     str,
    include_semantic: bool = False,
) -> list[Path]:
    written: list[Path] = []
    for lang in doc.all_languages():
        if fmt in ("plain", "all"):
            text_c = doc.text_only(lang)
            math_c = doc.math_only(lang)
            if text_c:
                p = out_dir / f"{stem}.{lang}.txt"
                p.write_text(text_c, encoding="utf-8")
                written.append(p)
            if math_c:
                p = out_dir / f"{stem}.{lang}.math.txt"
                p.write_text(math_c, encoding="utf-8")
                written.append(p)
        if fmt in ("annotated", "all"):
            content = doc.annotated(lang)
            if content:
                p = out_dir / f"{stem}.{lang}.annotated.txt"
                p.write_text(content, encoding="utf-8")
                written.append(p)
    if fmt in ("json", "all"):
        p = out_dir / f"{stem}.extracted.json"
        p.write_text(doc.to_json(include_semantic=include_semantic),
                     encoding="utf-8")
        written.append(p)
    return written


# ===========================================================================
# Utilities
# ===========================================================================

def _normalise_whitespace(s: str) -> str:
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" +\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ===========================================================================
# CLI
# ===========================================================================

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Extract text, math, and per-language content from a LaTeX file\n"
            "using LaTeXML as the parsing engine."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input",
                   help="Input .tex file")
    p.add_argument("--output-dir", "-o", default=None,
                   help="Output directory (default: same as input)")
    p.add_argument(
        "--format", "-f",
        choices=["plain", "annotated", "json", "all"],
        default="all",
    )
    p.add_argument("--default-lang", default="en", metavar="BCP47",
                   help="BCP-47 tag for the document base language (default: en)")
    p.add_argument("--keep-tmp",     action="store_true",
                   help="Keep the temporary XML file after processing")
    p.add_argument("--latexml-bin",  default=None, metavar="PATH",
                   help="Path to latexml executable")
    p.add_argument("--latexml-opts", default="", metavar="OPTS",
                   help="Extra options passed to latexml "
                        "(e.g. \"--preload=mypackage.sty\")")
    p.add_argument("--semantic",     action="store_true",
                   help="Include LaTeXML semantic math (text= attribute) "
                        "in JSON output")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    try:
        latexml_bin = find_latexml(args.latexml_bin)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    latexml_opts = args.latexml_opts.split() if args.latexml_opts else []

    tex_path = Path(args.input).resolve()
    if not tex_path.exists():
        print(f"ERROR: file not found: {tex_path}", file=sys.stderr)
        sys.exit(1)

    out_dir = (Path(args.output_dir).resolve()
               if args.output_dir else tex_path.parent)
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = load_stripper_cfg(tex_path)
    if cfg["extra_latexml_opts"]:
        print(f"  stripper-cfg: {len(cfg['extra_latexml_opts'])} extra "
              f"latexml option(s) loaded.", flush=True)
    if cfg["extra_walk_elements"]:
        print(f"  stripper-cfg: walk-elements: "
              f"{', '.join(sorted(cfg['extra_walk_elements']))}", flush=True)
    if cfg["extra_skip_elements"]:
        print(f"  stripper-cfg: skip-elements: "
              f"{', '.join(sorted(cfg['extra_skip_elements']))}", flush=True)

    all_latexml_opts = latexml_opts + cfg["extra_latexml_opts"]

    print(f"Processing {tex_path.name}...", flush=True)

    doc = extract(
        tex_path         = tex_path,
        default_lang     = args.default_lang,
        latexml_bin      = latexml_bin,
        latexml_opts     = all_latexml_opts,
        keep_tmp         = args.keep_tmp,
        include_semantic = args.semantic,
        extra_walk       = cfg["extra_walk_elements"],
        extra_skip       = cfg["extra_skip_elements"],
    )

    written = write_outputs(
        doc, tex_path.stem, out_dir, args.format,
        include_semantic=args.semantic,
    )

    langs = doc.all_languages()
    print()
    print("=" * 62)
    print("  Extraction summary")
    print("=" * 62)
    print(f"  Source file       : {tex_path.name}")
    print(f"  LaTeXML           : {latexml_bin}")
    print(f"  Default language  : {args.default_lang}")
    print(f"  Languages found   : {', '.join(langs) or '(none)'}")
    print(f"  Semantic math     : {'yes' if args.semantic else 'no'}")
    cfg_dir = tex_path.parent / "stripper-cfg"
    print(f"  stripper-cfg      : {'found' if cfg_dir.is_dir() else 'none'}")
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
