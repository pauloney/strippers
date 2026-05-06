#!/usr/bin/env python3
"""
python_extract.py
==============
Extract and separate text, math, and per-language content from a LaTeX file.

Pure Python — no external dependencies (no Pandoc, no plasTeX).

Processing pipeline
-------------------
  Pass 0  Macro expander
          Collects \\newcommand / \\renewcommand / \\providecommand definitions
          and expands them throughout the source before any other processing.

  Pass 0b Math delimiter normaliser
          Converts $...$ to \\(...\\) and $$...$$ to \\[...\\] so that all
          downstream passes deal only with unambiguous open/close delimiters.

  Pass 1  Language chunker
          Splits the source into (bcp47_tag, snippet) pairs by detecting all
          six standard language-switching constructs from Babel and Polyglossia.

  Pass 2  Token-stream walker
          Scans each snippet character-by-character, dispatching every LaTeX
          command and environment through the COMMAND_TABLE / ENVIRONMENT_TABLE
          to produce a flat list of TextFragment objects.

Language switching supported
----------------------------
  Standard Babel:
    \\selectlanguage{lang}
    \\begin{otherlanguage}{lang} ... \\end{otherlanguage}
    \\begin{otherlanguage*}{lang} ... \\end{otherlanguage*}
    \\foreignlanguage{lang}{text}

  Polyglossia / simple-Babel:
    \\begin{lang} ... \\end{lang}
    \\textlang{text}

Dispatch table actions
----------------------
  "recurse"        walk the argument or body
  "skip"           produce nothing
  "body"           walk environment body (same as recurse for envs)
  "body+para"      walk body, surrounded by paragraph breaks
  "arg:N"          walk the Nth brace-argument only (0-indexed)
  "heading:N"      walk children, set context to heading-N
  "text:LITERAL"   emit a literal string
  "marker:TEXT"    emit [TEXT] as a plain-text placeholder
  "space"          emit a single space
  "newline"        emit \\n
  "para"           emit \\n\\n
  "inline_math"    capture the current math expression as inline_math
  "display_math"   capture the current math expression as display_math

Extending the tables
--------------------
  Supply --cmd-table / --env-table pointing at a JSON file:
      { "todo": "skip", "mynote": "marker:[NOTE]", "myenv": "body+para" }
  These entries are merged on top of the built-in tables (your entries win).

Usage
-----
    python3 python_extract.py input.tex [options]

Options
-------
    --output-dir  -o  DIR    Output directory (default: same as input)
    --format      -f  MODE   plain | annotated | json | all  (default: all)
    --babel-map       FILE   Babel language -> BCP-47 mapping file
                             (overrides the Aux/ file; falls back to built-in)
    --polyglossia-map FILE   Polyglossia language -> BCP-47 mapping file
                             (overrides the Aux/ file; falls back to built-in)
    --default-lang    LANG   BCP-47 tag for base language (default: en)
    --unknown-cmd     POLICY skip | marker | args  (default: args)
    --unknown-env     POLICY skip | marker | body  (default: body)
    --cmd-table       FILE   JSON file to add/override COMMAND_TABLE entries
    --env-table       FILE   JSON file to add/override ENVIRONMENT_TABLE entries
    --dump-tables            Print built-in tables as JSON and exit
    --show-unknown           Report every unknown command/environment encountered
    --latexpand              Use latexpand for \\input/\\include expansion before
                             processing (falls back to native read if not found)
    --no-latexpand           Force native file read (default; explicit form)
    --latexpand-bin   PATH   Explicit path to the latexpand executable
    --latexpand-opts  OPTS   Extra options passed verbatim to latexpand

BCP-47 mapping files
---------------------
    The tool loads language mapping files automatically from the shared Aux/
    directory located one level above this script (i.e. Aux/ at the project
    root).  If the files are present there they are used as the default maps.
    --babel-map and --polyglossia-map override the Aux/ files when supplied.
    If neither the Aux/ files nor explicit flags are given, the small built-in
    fallback table is used.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


# ===========================================================================
# BCP-47 mapping
# ===========================================================================

def load_mapping(path: Path) -> dict[str, str]:
    """
    Load a two-column whitespace-separated mapping file.
    Returns {lowercase_latex_name: bcp47_tag}.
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
    return {
        "english":    "en",    "american":  "en-US", "british":   "en-GB",
        "french":     "fr",    "german":    "de",    "spanish":   "es",
        "portuguese": "pt",    "brazilian": "pt-BR", "italian":   "it",
        "dutch":      "nl",    "russian":   "ru",    "polish":    "pl",
        "greek":      "el",    "latin":     "la",    "catalan":   "ca",
        "swedish":    "sv",    "danish":    "da",    "finnish":   "fi",
        "norwegian":  "no",    "czech":     "cs",    "slovak":    "sk",
        "hungarian":  "hu",    "romanian":  "ro",    "turkish":   "tr",
        "arabic":     "ar",    "hebrew":    "he",    "chinese":   "zh",
        "japanese":   "ja",    "korean":    "ko",
    }


def _default_polyglossia_map() -> dict[str, str]:
    return _default_babel_map()


def _load_aux_map(filename: str) -> dict[str, str] | None:
    """
    Look for *filename* in the Aux/ directory one level above this script.
    Returns the parsed mapping, or None if the file is not found.
    This is the project-level shared location for the BCP-47 mapping files;
    it is not overridable by --config or per-project files.
    """
    aux_dir = Path(__file__).resolve().parent.parent / "Aux"
    path    = aux_dir / filename
    if path.exists():
        return load_mapping(path)
    return None


# ===========================================================================
# latexpand integration
# ===========================================================================

def find_latexpand(latexml_bin: str | None) -> str | None:
    """
    Locate the latexpand executable.
    Returns its path, or None if it cannot be found.
    """
    if latexml_bin:
        return latexml_bin if Path(latexml_bin).exists() else None
    return shutil.which("latexpand")


def run_latexpand(
    tex_path:    Path,
    lx_bin:      str,
    extra_opts:  list[str],
) -> str | None:
    """
    Run latexpand on *tex_path* and return the expanded source as a string,
    or None if latexpand fails or produces empty output.
    latexpand is run with the input file's directory as cwd so that relative
    \\input paths inside the document resolve correctly.
    """
    cmd = [lx_bin] + extra_opts + [tex_path.name]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(tex_path.parent),
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    except OSError:
        pass
    return None


# ===========================================================================
# Data structures
# ===========================================================================

@dataclass
class TextFragment:
    kind:     Literal["text", "inline_math", "display_math"]
    content:  str
    language: str = "en"    # BCP-47 tag
    context:  str = "body"  # paragraph | heading-N | blockquote | body


@dataclass
class ExtractedDocument:
    source_file:  str
    default_lang: str
    fragments:    list[TextFragment] = field(default_factory=list)

    # ------------------------------------------------------------------ views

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

    def to_json(self) -> str:
        langs = self.all_languages()
        return json.dumps(
            {
                "source":           self.source_file,
                "default_language": self.default_lang,
                "languages_found":  langs,
                "fragments": [
                    {
                        "kind":     f.kind,
                        "language": f.language,
                        "content":  f.content,
                        "context":  f.context,
                    }
                    for f in self.fragments
                ],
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
# Pass 0 — Macro expander
# ===========================================================================

MAX_EXPANSION_DEPTH = 10

_RE_DEFN = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand)\*?"
    r"\s*\{\\([a-zA-Z]+)\}"
    r"(?:\s*\[(\d+)\])?"
    r"\s*\{"
)


def _balanced_brace_end(src: str, open_pos: int) -> int:
    """
    Given the index of an opening '{' in *src*, return the index of its
    matching '}'.  Returns -1 if the brace is never closed.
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


def _collect_macros(src: str) -> dict[str, tuple[int, str]]:
    """
    Scan *src* for \\newcommand / \\renewcommand / \\providecommand definitions.
    Returns {name: (nargs, replacement_body)}.
    Later definitions overwrite earlier ones (\\renewcommand semantics).
    """
    macros: dict[str, tuple[int, str]] = {}
    i = 0
    n = len(src)
    while i < n:
        m = _RE_DEFN.match(src, i)
        if m:
            name      = m.group(1)
            nargs     = int(m.group(2)) if m.group(2) else 0
            open_pos  = m.end() - 1
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                macros[name] = (nargs, src[open_pos + 1 : close_pos])
                i = close_pos + 1
                continue
        i += 1
    return macros


def _expand_with_args(src: str, pattern: re.Pattern,
                      nargs: int, body: str) -> str:
    result = []
    pos = 0
    for m in pattern.finditer(src):
        result.append(src[pos : m.start()])
        i   = m.end()
        n   = len(src)
        args: list[str] = []
        ok  = True
        for _ in range(nargs):
            while i < n and src[i] in " \t\n":
                i += 1
            if i >= n or src[i] != "{":
                ok = False
                break
            close = _balanced_brace_end(src, i)
            if close == -1:
                ok = False
                break
            args.append(src[i + 1 : close])
            i = close + 1
        if ok and len(args) == nargs:
            expansion = body
            for idx, arg in enumerate(args, 1):
                expansion = expansion.replace(f"#{idx}", arg)
            result.append(expansion)
            pos = i
        else:
            result.append(m.group(0))
            pos = m.end()
    result.append(src[pos:])
    return "".join(result)


def _expand_macros(src: str, macros: dict[str, tuple[int, str]]) -> str:
    for _round in range(MAX_EXPANSION_DEPTH):
        changed = False
        for name, (nargs, body) in macros.items():
            if r"\begin" in body or r"\end" in body:
                continue  # skip — would corrupt environment detection
            pattern = re.compile(r"\\" + re.escape(name) + r"(?![a-zA-Z])")
            if not pattern.search(src):
                continue
            new_src = (
                pattern.sub(lambda _: body, src)
                if nargs == 0
                else _expand_with_args(src, pattern, nargs, body)
            )
            if new_src != src:
                src = new_src
                changed = True
        if not changed:
            break
    return src


def expand_user_macros(src: str) -> tuple[str, int]:
    """
    Collect all \\newcommand definitions in *src* and expand them.
    Returns (expanded_source, number_of_macros_found).
    """
    macros = _collect_macros(src)
    if not macros:
        return src, 0
    return _expand_macros(src, macros), len(macros)


# ===========================================================================
# Pass 0b — Math delimiter normaliser
# ===========================================================================
# Convert $...$ -> \(...\) and $$...$$ -> \[...\] so that all downstream
# passes deal only with unambiguous open/close delimiter pairs.
#
# Rules
# -----
#   \$          — escaped literal dollar, never a delimiter
#   $$...$$     — matched before $...$ (longest match first) -> \[...\]
#   $...$       — inline math -> \(...\)
#   \(...\)     — already correct, passed through verbatim
#   \[...\]     — already correct, passed through verbatim
#   unclosed $  — emitted literally (best-effort, no exception raised)
#
# Parity rule for inline math
# ---------------------------
# A single $ always closes the current inline region, even when immediately
# followed by another $.  The sequence "$ $$ $" is therefore two adjacent
# empty inline regions: \( \)\( \).  This matches the LaTeX2e parity rule.

def _find_math_close(src: str, start: int, display: bool) -> int:
    """
    Scan from *start* for the closing delimiter of a math region.
    display=True  looks for $$ (two consecutive unescaped dollars).
    display=False looks for a single unescaped $.
    Returns the index of the first $ of the closing delimiter, or -1.
    """
    i = start
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\" and i + 1 < n:
            if src[i + 1] == "$":
                i += 2; continue   # escaped dollar — skip
            i += 2; continue       # any other 2-char escape — skip
        if c == "$":
            if display:
                if i + 1 < n and src[i + 1] == "$":
                    return i       # found $$
                i += 1; continue  # single $ inside $$ body — skip
            else:
                return i           # single $ always closes inline math
        i += 1
    return -1


def _find_seq_close(src: str, start: int, close_seq: str) -> int:
    """
    Find *close_seq* in *src* starting at *start*, skipping \\$ pairs.
    Returns the index of the first char of *close_seq*, or -1.
    """
    i   = start
    n   = len(src)
    cln = len(close_seq)
    while i < n:
        if src[i] == "\\" and i + 1 < n and src[i + 1] == "$":
            i += 2; continue
        if src[i : i + cln] == close_seq:
            return i
        i += 1
    return -1


def normalise_math_delimiters(src: str) -> str:
    r"""
    Convert $...$ to \(...\) and $$...$$ to \[...\].
    \$ (escaped dollar) is never treated as a delimiter.
    Already-normalised \(...\) and \[...\] are passed through unchanged.
    Unclosed delimiters are emitted literally without raising an exception.
    """
    out: list[str] = []
    i   = 0
    n   = len(src)

    while i < n:
        c = src[i]

        if c == "\\":
            if i + 1 >= n:
                out.append(c); i += 1; continue
            nxt = src[i + 1]

            if nxt == "$":                      # \$ — literal dollar
                out.append("\\$"); i += 2; continue

            if nxt == "(":                      # \(...\) — pass through
                close = _find_seq_close(src, i + 2, "\\)")
                if close == -1:
                    out.append(src[i:]); i = n
                else:
                    out.append(src[i : close + 2]); i = close + 2
                continue

            if nxt == "[":                      # \[...\] — pass through
                close = _find_seq_close(src, i + 2, "\\]")
                if close == -1:
                    out.append(src[i:]); i = n
                else:
                    out.append(src[i : close + 2]); i = close + 2
                continue

            out.append("\\"); i += 1; continue  # other backslash sequence

        if c == "$" and i + 1 < n and src[i + 1] == "$":   # $$ display
            body_start = i + 2
            close      = _find_math_close(src, body_start, display=True)
            if close == -1:
                out.append("$$"); i += 2
            else:
                out.append("\\[\n" + src[body_start : close] + "\n\\]")
                i = close + 2
            continue

        if c == "$":                                         # $ inline
            body_start = i + 1
            close      = _find_math_close(src, body_start, display=False)
            if close == -1:
                out.append("$"); i += 1
            else:
                out.append("\\(" + src[body_start : close] + "\\)")
                i = close + 1
            continue

        out.append(c); i += 1

    return "".join(out)


# ===========================================================================
# Pass 1 — Language chunker
# ===========================================================================

_RE_SELECT        = re.compile(r"\\selectlanguage\s*\{([^}]+)\}",           re.I)
_RE_OTHERLANG_BGN = re.compile(r"\\begin\s*\{otherlanguage\*?\}\s*\{([^}]+)\}", re.I)
_RE_OTHERLANG_END = re.compile(r"\\end\s*\{otherlanguage\*?\}",              re.I)
_RE_FOREIGN       = re.compile(r"\\foreignlanguage\s*\{([^}]+)\}\s*\{",     re.I)
_RE_ENV_BEGIN     = re.compile(r"\\begin\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",   re.I)
_RE_ENV_END       = re.compile(r"\\end\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",     re.I)
_RE_INLINE_LANG   = re.compile(r"\\text([a-zA-Z]+)\s*\{",                   re.I)


def chunk_by_language(
    src:          str,
    babel_map:    dict[str, str],
    polyglossia_map: dict[str, str],
    default_lang: str,
) -> list[tuple[str, str]]:
    """
    Split *src* into (bcp47_tag, tex_snippet) pairs.
    All six language-switching constructs are handled; see module docstring.
    """
    combined: dict[str, str] = {**polyglossia_map, **babel_map}
    chunks:   list[tuple[str, str]] = []
    lang_stack:    list[str] = [default_lang]
    otherlang_depth: int     = 0
    buf = ""
    i   = 0
    n   = len(src)

    def flush() -> None:
        nonlocal buf
        if buf.strip():
            chunks.append((lang_stack[-1], buf))
        buf = ""

    def resolve(name: str) -> str:
        return combined.get(name.strip().lower(), lang_stack[-1])

    while i < n:

        # 1. \selectlanguage{lang}
        m = _RE_SELECT.match(src, i)
        if m:
            flush()
            lang_stack = [resolve(m.group(1))]
            i = m.end()
            continue

        # 2a. \begin{otherlanguage}{lang}  /  \begin{otherlanguage*}{lang}
        m = _RE_OTHERLANG_BGN.match(src, i)
        if m:
            flush()
            lang_stack.append(resolve(m.group(1)))
            otherlang_depth += 1
            i = m.end()
            continue

        # 2b. \end{otherlanguage}  /  \end{otherlanguage*}
        m = _RE_OTHERLANG_END.match(src, i)
        if m:
            flush()
            if otherlang_depth > 0:
                otherlang_depth -= 1
                if len(lang_stack) > 1:
                    lang_stack.pop()
            i = m.end()
            continue

        # 3. \foreignlanguage{lang}{text}
        m = _RE_FOREIGN.match(src, i)
        if m:
            bcp47     = resolve(m.group(1))
            open_pos  = m.end() - 1
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                flush()
                chunks.append((bcp47, src[open_pos + 1 : close_pos]))
                i = close_pos + 1
                continue
            buf += src[i]; i += 1
            continue

        # 4. \begin{lang}  — Polyglossia / simple-Babel
        m = _RE_ENV_BEGIN.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush()
                lang_stack.append(combined[env])
                i = m.end()
                continue
            buf += src[i]; i += 1
            continue

        # 5. \end{lang}  — Polyglossia / simple-Babel
        m = _RE_ENV_END.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush()
                if len(lang_stack) > 1:
                    lang_stack.pop()
                i = m.end()
                continue
            buf += src[i]; i += 1
            continue

        # 6. \textlang{text}  — Polyglossia inline
        m = _RE_INLINE_LANG.match(src, i)
        if m:
            lang_suffix = m.group(1).lower()
            if lang_suffix in combined:
                open_pos  = m.end() - 1
                close_pos = _balanced_brace_end(src, open_pos)
                if close_pos != -1:
                    flush()
                    chunks.append((combined[lang_suffix],
                                   src[open_pos + 1 : close_pos]))
                    i = close_pos + 1
                    continue
            buf += src[i]; i += 1
            continue

        buf += src[i]
        i += 1

    flush()
    return chunks


# ===========================================================================
# Pass 2 — Token-stream walker
# ===========================================================================
# The walker scans a TeX snippet character-by-character.  At each position
# it checks (in order):
#
#   a. Math mode delimiters  ($, $$, \(, \[)
#   b. \begin{env}           — environment dispatch
#   c. \commandname          — command dispatch
#   d. Whitespace            — collapse to single space or paragraph break
#   e. Comment (%)           — skip to end of line
#   f. Literal character     — emit as text
#
# Every command and environment is handled by an entry in COMMAND_TABLE /
# ENVIRONMENT_TABLE, or falls through to the unknown-* policy.

# Commands that introduce text mode inside math.
# Their brace argument is extracted as text (recursively scanned);
# everything else in the math expression remains as math.
_MATH_TEXT_CMDS: frozenset[str] = frozenset({
    "text", "textrm", "textbf", "textit", "textsf", "texttt",
    "textmd", "textup", "textsc", "textsl",
    "emph", "mbox", "mathrm", "mathsf", "mathtt",
    "intertext", "shortintertext",
})

# Math-mode closing delimiters paired with their opening forms
_MATH_CLOSE = {
    "$":     "$",
    "$$":    "$$",
    r"\(":   r"\)",
    r"\[":   r"\]",
}

# Regex that matches the start of any math mode
_RE_MATH_OPEN = re.compile(
    r"\$\$"           # display $$
    r"|\$"            # inline $
    r"|\\[\(\[]"      # \( or \[
)

# Regex that matches a \commandname (letters only) or \SYMBOL (one non-letter)
_RE_CMD = re.compile(r"\\([a-zA-Z]+|[^a-zA-Z\s])")

# Regex that matches \begin{envname}
_RE_BEGIN = re.compile(r"\\begin\s*\{([^}]*)\}")

# Regex that matches \end{envname}
_RE_END   = re.compile(r"\\end\s*\{([^}]*)\}")

# Display math environment names (the body is captured verbatim)
_DISPLAY_MATH_ENVS = frozenset({
    "displaymath", "equation", "equation*",
    "align", "align*", "alignat", "alignat*",
    "flalign", "flalign*", "gather", "gather*",
    "multline", "multline*", "split",
    "eqnarray", "eqnarray*", "subequations",
    "cases", "pmatrix", "bmatrix", "vmatrix",
    "Vmatrix", "Bmatrix", "smallmatrix", "array",
})

_INLINE_MATH_ENVS = frozenset({"math"})


class TokenWalker:
    """
    Scan a TeX snippet and produce a list of TextFragment objects.

    Parameters
    ----------
    language    : BCP-47 tag for this snippet (set by the language chunker)
    lang_map    : combined Babel + Polyglossia name -> BCP-47 map
    cmd_table   : COMMAND_TABLE (possibly user-extended)
    env_table   : ENVIRONMENT_TABLE (possibly user-extended)
    unknown_cmd : policy for commands not in cmd_table
    unknown_env : policy for environments not in env_table
    show_unknown: if True, collect unknown names for reporting
    """

    def __init__(
        self,
        language:    str,
        lang_map:    dict[str, str],
        cmd_table:   dict[str, str],
        env_table:   dict[str, str],
        unknown_cmd: str = "args",
        unknown_env: str = "body",
        show_unknown: bool = False,
    ):
        self.fragments:    list[TextFragment] = []
        self._lang        = language
        self._lang_map    = lang_map
        self._cmd_table   = cmd_table
        self._env_table   = env_table
        self._unknown_cmd = unknown_cmd
        self._unknown_env = unknown_env
        self._show_unknown = show_unknown
        self._context     = "body"
        self.unknown_cmds: list[str] = []
        self.unknown_envs: list[str] = []

    # ------------------------------------------------------------------ public

    def walk(self, src: str) -> list[TextFragment]:
        self._scan(src, 0, len(src))
        return self.fragments

    # ------------------------------------------------------------------ core scanner

    def _scan(self, src: str, start: int, end: int) -> None:
        """
        Main scanning loop over src[start:end].
        Emits TextFragment objects into self.fragments.
        """
        i = start
        while i < end:

            # ---- comment -------------------------------------------------
            if src[i] == "%":
                j = src.find("\n", i)
                i = j + 1 if j != -1 else end
                continue

            # ---- math mode -----------------------------------------------
            m = _RE_MATH_OPEN.match(src, i)
            if m:
                opener = m.group(0)
                kind   = "display_math" if opener in ("$$", r"\[") else "inline_math"
                closer = _MATH_CLOSE[opener]
                i = self._parse_math(src, i + len(opener), closer, kind)
                continue

            # ---- \begin{env} ---------------------------------------------
            m = _RE_BEGIN.match(src, i)
            if m:
                env_name = m.group(1).strip()
                i = m.end()
                i = self._handle_env(src, i, end, env_name)
                continue

            # ---- \end{env} (unmatched — skip gracefully) -----------------
            m = _RE_END.match(src, i)
            if m:
                i = m.end()
                continue

            # ---- \command ------------------------------------------------
            m = _RE_CMD.match(src, i)
            if m:
                cmd_name = m.group(1)
                i = m.end()
                i = self._handle_cmd(src, i, end, cmd_name)
                continue

            # ---- paragraph break (blank line) ----------------------------
            if src[i] == "\n":
                # Two or more newlines = paragraph break
                j = i
                while j < end and src[j] in " \t\n":
                    j += 1
                if src[i:j].count("\n") >= 2:
                    self._push_text("\n\n")
                else:
                    self._push_text(" ")
                i = j
                continue

            # ---- tilde (non-breaking space) ------------------------------
            if src[i] == "~":
                self._push_text(" ")
                i += 1
                continue

            # ---- literal character ---------------------------------------
            self._push_text(src[i])
            i += 1

    # ------------------------------------------------------------------ math reader

    def _parse_math(self, src: str, start: int,
                    closer: str, kind: str) -> int:
        """
        Parse a math expression from *start* (just after its opening delimiter)
        up to *closer*.  Returns the position after the closing delimiter.

        The math content is scanned for \\text{}, \\mbox{} and similar
        commands (see _MATH_TEXT_CMDS).  Their arguments are extracted as text
        fragments (recursively scanned so nested math inside \\text{} is also
        handled).  The surrounding math pieces are emitted as math fragments of
        type *kind* ("inline_math" or "display_math").

        Example — $f(x)\\text{ for all }x$ produces:
            inline_math : "f(x)"
            text        : " for all "
            inline_math : "x"
        """
        j   = start
        n   = len(src)
        buf: list[str] = []   # accumulates current math piece

        def flush_math() -> None:
            piece = "".join(buf).strip()
            buf.clear()
            if piece:
                self._append(TextFragment(
                    kind=kind, content=piece,
                    language=self._lang, context=self._context))

        while j < n:

            # ---- closing delimiter ---------------------------------------
            if src[j : j + len(closer)] == closer:
                flush_math()
                return j + len(closer)

            # ---- comment -------------------------------------------------
            if src[j] == "%":
                end_line = src.find("\n", j)
                j = end_line + 1 if end_line != -1 else n
                continue

            # ---- text-in-math command ------------------------------------
            m = _RE_CMD.match(src, j)
            if m and m.group(1) in _MATH_TEXT_CMDS:
                cmd = m.group(1)
                j   = m.end()
                # Read the brace argument
                arg, j = self._read_brace_arg(src, j)
                flush_math()
                # Recursively scan the argument as normal text
                # (it may itself contain $...$ nested math)
                self._scan(arg, 0, len(arg))
                continue

            # ---- other command — pass through verbatim -------------------
            if m:
                buf.append(src[j : m.end()])
                j = m.end()
                continue

            # ---- brace group — pass through verbatim ---------------------
            if src[j] == "{":
                close = _balanced_brace_end(src, j)
                if close != -1:
                    buf.append(src[j : close + 1])
                    j = close + 1
                    continue

            buf.append(src[j])
            j += 1

        # Unclosed — flush whatever we have
        flush_math()
        return n

    # ------------------------------------------------------------------ environment handler

    def _handle_env(self, src: str, pos: int, end: int, env_name: str) -> int:
        """
        Dispatch \\begin{env_name} at *pos* (just after the \\begin{...} token).
        Returns the position after \\end{env_name}.
        """
        env_lower = env_name.lower().rstrip("*") + ("*" if env_name.endswith("*") else "")
        env_key   = env_name  # preserve case for lookup

        # ---- math environments: parse body (extracting \text{} etc.) ------
        if env_name in _DISPLAY_MATH_ENVS or env_lower in _DISPLAY_MATH_ENVS:
            body, pos = self._read_env_body(src, pos, env_name)
            self._parse_math(body, 0, "\x00", "display_math")
            return pos

        if env_name in _INLINE_MATH_ENVS or env_lower in _INLINE_MATH_ENVS:
            body, pos = self._read_env_body(src, pos, env_name)
            self._parse_math(body, 0, "\x00", "inline_math")
            return pos

        # ---- look up in environment table --------------------------------
        action = (self._env_table.get(env_name)
                  or self._env_table.get(env_lower)
                  or self._env_table.get(env_name.lower()))

        if action is None:
            if self._show_unknown:
                self.unknown_envs.append(env_name)
            body, pos = self._read_env_body(src, pos, env_name)
            if self._unknown_env == "skip":
                return pos
            elif self._unknown_env == "marker":
                self._push_text(f"\n[ENV: {env_name}]\n")
                self._scan(body, 0, len(body))
                self._push_text(f"\n[/ENV: {env_name}]\n")
                return pos
            else:  # body
                self._scan(body, 0, len(body))
                return pos

        return self._apply_env_action(src, pos, end, env_name, action)

    def _apply_env_action(self, src: str, pos: int, end: int,
                          env_name: str, action: str) -> int:
        if action == "skip":
            _body, pos = self._read_env_body(src, pos, env_name)
            return pos

        if action in ("body", "recurse"):
            body, pos = self._read_env_body(src, pos, env_name)
            self._scan(body, 0, len(body))
            return pos

        if action == "body+para":
            body, pos = self._read_env_body(src, pos, env_name)
            self._push_text("\n\n")
            self._scan(body, 0, len(body))
            self._push_text("\n\n")
            return pos

        if action == "display_math":
            body, pos = self._read_env_body(src, pos, env_name)
            self._parse_math(body, 0, "\x00", "display_math")
            return pos

        if action == "inline_math":
            body, pos = self._read_env_body(src, pos, env_name)
            self._parse_math(body, 0, "\x00", "inline_math")
            return pos

        if action.startswith("marker:"):
            _body, pos = self._read_env_body(src, pos, env_name)
            self._push_text(action[7:])
            return pos

        # Fallback
        body, pos = self._read_env_body(src, pos, env_name)
        self._scan(body, 0, len(body))
        return pos

    def _read_env_body(self, src: str, pos: int, env_name: str) -> tuple[str, int]:
        """
        Collect src[pos:] up to and including the matching \\end{env_name}.
        Returns (body_text, position_after_end_tag).
        Handles nested environments of the same name.
        """
        depth  = 1
        i      = pos
        n      = len(src)
        buf    = []
        re_b   = re.compile(
            r"\\begin\s*\{" + re.escape(env_name) + r"\}", re.I)
        re_e   = re.compile(
            r"\\end\s*\{"   + re.escape(env_name) + r"\}", re.I)

        while i < n and depth > 0:
            mb = re_b.match(src, i)
            me = re_e.match(src, i)
            if mb and me:
                # Both match at the same position — take the longer one
                if len(mb.group(0)) >= len(me.group(0)):
                    buf.append(mb.group(0)); i = mb.end(); depth += 1
                else:
                    depth -= 1
                    if depth > 0:
                        buf.append(me.group(0))
                    i = me.end()
            elif mb:
                buf.append(mb.group(0)); i = mb.end(); depth += 1
            elif me:
                depth -= 1
                if depth > 0:
                    buf.append(me.group(0))
                i = me.end()
            else:
                buf.append(src[i]); i += 1

        return "".join(buf), i

    # ------------------------------------------------------------------ command handler

    def _handle_cmd(self, src: str, pos: int, end: int,
                    cmd_name: str) -> int:
        """
        Dispatch \\cmd_name at *pos* (just after the command token itself).
        Returns the new position after consuming arguments if any.
        """
        # ---- language switching commands handled first -------------------

        # \selectlanguage{lang} — declarative switch
        if cmd_name == "selectlanguage":
            arg, pos = self._read_brace_arg(src, pos)
            bcp47 = self._lang_map.get(arg.strip().lower(), self._lang)
            self._lang = bcp47
            return pos

        # \foreignlanguage{lang}{text}
        if cmd_name == "foreignlanguage":
            lang_arg, pos = self._read_brace_arg(src, pos)
            text_arg, pos = self._read_brace_arg(src, pos)
            bcp47 = self._lang_map.get(lang_arg.strip().lower(), self._lang)
            old_lang = self._lang
            self._lang = bcp47
            self._scan(text_arg, 0, len(text_arg))
            self._lang = old_lang
            return pos

        # \textLANG{text} — Polyglossia inline
        if cmd_name.startswith("text"):
            suffix = cmd_name[4:].lower()
            if suffix in self._lang_map:
                text_arg, pos = self._read_brace_arg(src, pos)
                old_lang = self._lang
                self._lang = self._lang_map[suffix]
                self._scan(text_arg, 0, len(text_arg))
                self._lang = old_lang
                return pos

        # ---- dispatch table look-up ------------------------------------
        action = self._cmd_table.get(cmd_name)

        if action is None:
            if self._show_unknown:
                self.unknown_cmds.append(cmd_name)
            if self._unknown_cmd == "skip":
                return pos
            elif self._unknown_cmd == "marker":
                self._push_text(f"[CMD: \\{cmd_name}]")
                return pos
            else:  # "args" — consume and recurse into all brace arguments
                pos = self._consume_args(src, pos)
                return pos

        return self._apply_cmd_action(src, pos, end, cmd_name, action)

    def _apply_cmd_action(self, src: str, pos: int, end: int,
                          cmd_name: str, action: str) -> int:
        if action == "skip":
            return pos   # no argument consumed (use skip_args to also eat braces)

        if action == "skip_args":
            # Consume and discard all following brace-delimited arguments
            p = pos
            n = len(src)
            while p < n:
                q = p
                while q < n and src[q] in " \t\n":
                    q += 1
                if q < n and src[q] in ("{", "["):
                    # skip optional args [...] too
                    close_char = "}" if src[q] == "{" else "]"
                    depth = 0
                    j = q
                    while j < n:
                        if src[j] in ("{", "["):
                            depth += 1
                        elif src[j] in ("}", "]"):
                            depth -= 1
                            if depth == 0:
                                p = j + 1
                                break
                        j += 1
                    else:
                        break
                else:
                    break
            return p

        if action == "recurse":
            arg, pos = self._read_brace_arg(src, pos)
            self._scan(arg, 0, len(arg))
            return pos

        if action == "space":
            self._push_text(" ")
            return pos

        if action == "newline":
            self._push_text("\n")
            return pos

        if action == "para":
            self._push_text("\n\n")
            return pos

        if action.startswith("text:"):
            self._push_text(action[5:])
            return pos

        if action.startswith("marker:"):
            self._push_text(action[7:])
            # Consume one brace argument (the key, label, etc.) and discard
            if pos < len(src) and src[pos:pos+1] == "{":  # optional — only if present
                _arg, pos = self._read_brace_arg(src, pos)
            return pos

        if action.startswith("arg:"):
            idx = int(action[4:])
            # Consume up to idx+1 arguments; recurse into the idx-th one
            args = []
            p = pos
            for k in range(idx + 1):
                if p < len(src) and src[p:p+1] in ("{", " ", "\t", "\n"):
                    arg, p = self._read_brace_arg(src, p)
                    args.append(arg)
                else:
                    break
            if idx < len(args):
                self._scan(args[idx], 0, len(args[idx]))
            return p

        if action.startswith("heading:"):
            level = action[8:]
            old_ctx = self._context
            self._context = f"heading-{level}"
            self._push_text("\n\n")
            arg, pos = self._read_brace_arg(src, pos)
            self._scan(arg, 0, len(arg))
            self._push_text("\n")
            self._context = old_ctx
            return pos

        if action in ("inline_math", "display_math"):
            # Used for commands like \ensuremath — parse the argument as math
            # (extracting any \text{} fragments inside it)
            arg, pos = self._read_brace_arg(src, pos)
            self._parse_math(arg, 0, "\x00", action)
            return pos

        # Unrecognised action — treat as recurse into next argument
        arg, pos = self._read_brace_arg(src, pos)
        self._scan(arg, 0, len(arg))
        return pos

    # ------------------------------------------------------------------ argument readers

    def _read_brace_arg(self, src: str, pos: int) -> tuple[str, int]:
        """
        Read a single brace-delimited argument starting at *pos*
        (skipping leading whitespace).  Returns (content, new_pos).
        If no opening brace is found, returns ("", pos).
        """
        n = len(src)
        # Skip whitespace
        while pos < n and src[pos] in " \t\n":
            pos += 1
        if pos >= n or src[pos] != "{":
            return "", pos
        close = _balanced_brace_end(src, pos)
        if close == -1:
            return src[pos + 1:], n
        return src[pos + 1 : close], close + 1

    def _consume_args(self, src: str, pos: int) -> int:
        """
        Greedily consume and recurse into consecutive brace arguments
        (used for the 'args' unknown-command policy).
        """
        n = len(src)
        while pos < n:
            p = pos
            while p < n and src[p] in " \t\n":
                p += 1
            if p < n and src[p] == "{":
                arg, pos = self._read_brace_arg(src, p)
                self._scan(arg, 0, len(arg))
            else:
                break
        return pos

    # ------------------------------------------------------------------ fragment accumulation

    def _push_text(self, s: str) -> None:
        if (self.fragments
                and self.fragments[-1].kind == "text"
                and self.fragments[-1].language == self._lang):
            self.fragments[-1].content += s
        else:
            self._append(TextFragment(
                kind="text", content=s,
                language=self._lang, context=self._context))

    def _append(self, frag: TextFragment) -> None:
        self.fragments.append(frag)


# ===========================================================================
# Full extraction pipeline
# ===========================================================================

def extract(
    tex_path:        Path,
    babel_map:       dict[str, str],
    polyglossia_map: dict[str, str],
    default_lang:    str,
    cmd_table:       dict[str, str],
    env_table:       dict[str, str],
    unknown_cmd:     str  = "args",
    unknown_env:     str  = "body",
    show_unknown:    bool = False,
    src:             str  | None = None,
) -> tuple["ExtractedDocument", list[str], list[str]]:
    """
    Full pipeline.  Returns (ExtractedDocument, unknown_cmds, unknown_envs).

    If *src* is supplied (e.g. the output of run_latexpand) it is used
    directly and tex_path is not read from disk.  Otherwise the file is read
    normally.
    """
    if src is None:
        src = tex_path.read_text(encoding="utf-8")

    # Pass 0 — macro expansion
    src, n_macros = expand_user_macros(src)
    if n_macros:
        print(f"  Expanded {n_macros} \\newcommand definition(s).", flush=True)

    # Strip preamble: discard everything before \begin{document}.
    # This cleanly eliminates \documentclass, \usepackage, and all
    # \newcommand definitions from the text output without needing to
    # parse each preamble command individually.
    doc_begin = re.search(r"\\begin\s*\{document\}", src, re.I)
    if doc_begin:
        src = src[doc_begin.end():]

    # Pass 0b — normalise math delimiters
    # Convert $...$ -> \(...\) and $$...$$ -> \[...\] so every downstream
    # pass sees only unambiguous open/close delimiter pairs.
    src = normalise_math_delimiters(src)

    # Pass 1 — language chunking
    chunks = chunk_by_language(src, babel_map, polyglossia_map, default_lang)
    if not chunks:
        chunks = [(default_lang, src)]

    lang_map  = {**polyglossia_map, **babel_map}
    all_frags: list[TextFragment] = []
    all_ucmds: list[str]          = []
    all_uenvs: list[str]          = []

    # Pass 2 — token-stream walking
    for lang, snippet in chunks:
        walker = TokenWalker(
            language     = lang,
            lang_map     = lang_map,
            cmd_table    = cmd_table,
            env_table    = env_table,
            unknown_cmd  = unknown_cmd,
            unknown_env  = unknown_env,
            show_unknown = show_unknown,
        )
        walker.walk(snippet)
        all_frags.extend(walker.fragments)
        all_ucmds.extend(walker.unknown_cmds)
        all_uenvs.extend(walker.unknown_envs)

    doc = ExtractedDocument(
        source_file  = str(tex_path),
        default_lang = default_lang,
        fragments    = all_frags,
    )
    return doc, all_ucmds, all_uenvs


# ===========================================================================
# Output writers
# ===========================================================================

def write_outputs(
    doc:     "ExtractedDocument",
    stem:    str,
    out_dir: Path,
    fmt:     str,
) -> list[Path]:
    written: list[Path] = []
    for lang in doc.all_languages():
        tag = lang  # preserve BCP-47 hyphens: pt-BR, en-GB, …

        if fmt in ("plain", "all"):
            text_c = doc.text_only(lang)
            math_c = doc.math_only(lang)
            if text_c:
                p = out_dir / f"{stem}.{tag}.txt"
                p.write_text(text_c, encoding="utf-8")
                written.append(p)
            if math_c:
                p = out_dir / f"{stem}.{tag}.math.txt"
                p.write_text(math_c, encoding="utf-8")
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


# ===========================================================================
# Utilities
# ===========================================================================

def _normalise_whitespace(s: str) -> str:
    s = re.sub(r" +\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def load_table_override(path: Path, base: dict[str, str]) -> dict[str, str]:
    """Load a JSON override file and merge it on top of *base*."""
    override = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(override, dict):
        raise ValueError(f"{path}: expected a JSON object, got {type(override)}")
    for k, v in override.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(f"{path}: all keys and values must be strings")
    return {**base, **override}


# ===========================================================================
# Dispatch tables
# ===========================================================================
# Entries map a LaTeX name (no backslash, case-sensitive for exact match,
# then case-insensitive fallback) to an action string.
#
# Extend without editing this file:
#   echo '{"todo":"skip","mynote":"marker:[NOTE]"}' > my_cmds.json
#   python3 python_extract.py paper.tex --cmd-table my_cmds.json
#
# Inspect the full built-in tables:
#   python3 python_extract.py --dump-tables

COMMAND_TABLE: dict[str, str] = {

    # ---- document structure -----------------------------------------------
    "part":             "heading:0",
    "chapter":          "heading:1",
    "section":          "heading:2",
    "subsection":       "heading:3",
    "subsubsection":    "heading:4",
    "paragraph":        "heading:5",
    "subparagraph":     "heading:6",
    "par":              "para",
    "newline":          "newline",
    "\\":               "newline",
    "newpage":          "newline",
    "clearpage":        "newline",
    "cleardoublepage":  "newline",
    "noindent":         "space",
    "indent":           "space",
    "smallskip":        "newline",
    "medskip":          "newline",
    "bigskip":          "newline",
    "vspace":           "skip",
    "hspace":           "skip",
    "vfill":            "skip",
    "hfill":            "skip",
    "item":             "newline",

    # ---- font / formatting — recurse into first argument ------------------
    "textbf":           "arg:0",
    "textit":           "arg:0",
    "texttt":           "arg:0",
    "textrm":           "arg:0",
    "textsf":           "arg:0",
    "textsc":           "arg:0",
    "textsl":           "arg:0",
    "textup":           "arg:0",
    "emph":             "arg:0",
    "underline":        "arg:0",
    "overline":         "arg:0",
    "mbox":             "arg:0",
    "makebox":          "arg:0",
    "raisebox":         "arg:2",
    "rotatebox":        "arg:1",
    "scalebox":         "arg:1",
    "fbox":             "arg:0",
    "framebox":         "arg:0",
    "parbox":           "arg:1",
    "text":             "arg:0",   # \text{} inside math

    # ---- font size declarations (no argument — skip) ----------------------
    "tiny":             "skip",
    "scriptsize":       "skip",
    "footnotesize":     "skip",
    "small":            "skip",
    "normalsize":       "skip",
    "large":            "skip",
    "Large":            "skip",
    "LARGE":            "skip",
    "huge":             "skip",
    "Huge":             "skip",

    # ---- font family / series / shape declarations ------------------------
    "bfseries":         "skip",
    "mdseries":         "skip",
    "rmfamily":         "skip",
    "sffamily":         "skip",
    "ttfamily":         "skip",
    "itshape":          "skip",
    "slshape":          "skip",
    "upshape":          "skip",
    "scshape":          "skip",
    "normalfont":       "skip",

    # ---- references and labels -------------------------------------------
    "label":            "skip",
    "ref":              "marker:[REF]",
    "eqref":            "marker:[EQ]",
    "pageref":          "marker:[PAGE]",
    "cite":             "marker:[CITE]",
    "citet":            "marker:[CITE]",
    "citep":            "marker:[CITE]",
    "citealt":          "marker:[CITE]",
    "citealp":          "marker:[CITE]",
    "citeauthor":       "marker:[CITE]",
    "citeyear":         "marker:[CITE]",
    "cref":             "marker:[REF]",
    "Cref":             "marker:[REF]",
    "vref":             "marker:[REF]",
    "autoref":          "marker:[REF]",
    "footnotemark":     "marker:[FN]",
    "footnote":         "skip",
    "index":            "skip",
    "glossary":         "skip",

    # ---- cross-document / input ------------------------------------------
    "input":            "skip",
    "include":          "skip",
    "includeonly":      "skip",
    "bibliography":     "skip",
    "bibliographystyle":"skip",

    # ---- spacing and punctuation -----------------------------------------
    ",":                "space",
    ";":                "space",
    ":":                "space",
    "!":                "skip",
    "/":                "skip",
    " ":                "space",
    "-":                "skip",
    "quad":             "space",
    "qquad":            "space",
    "thinspace":        "space",
    "negthinspace":     "skip",
    "enspace":          "space",
    "enskip":           "space",

    # ---- special characters ----------------------------------------------
    "ldots":            "text:...",
    "dots":             "text:...",
    "cdots":            "text:...",
    "vdots":            "skip",
    "ddots":            "skip",
    "textellipsis":     "text:...",
    "dag":              "text:\u2020",
    "ddag":             "text:\u2021",
    "S":                "text:\u00a7",
    "P":                "text:\u00b6",
    "copyright":        "text:\u00a9",
    "textcopyright":    "text:\u00a9",
    "trademark":        "text:\u2122",
    "texttrademark":    "text:\u2122",
    "registered":       "text:\u00ae",
    "textregistered":   "text:\u00ae",
    "pounds":           "text:\u00a3",
    "textpounds":       "text:\u00a3",
    "euro":             "text:\u20ac",
    "texteuro":         "text:\u20ac",
    "textbackslash":    "text:\\",
    "textasciitilde":   "text:~",
    "textasciicircum":  "text:^",
    "textbar":          "text:|",
    "textless":         "text:<",
    "textgreater":      "text:>",
    "textunderscore":   "text:_",
    "textbullet":       "text:\u2022",
    "textendash":       "text:\u2013",
    "textemdash":       "text:\u2014",
    "lq":               "text:\u2018",
    "rq":               "text:\u2019",
    "lqq":              "text:\u201c",
    "rqq":              "text:\u201d",
    "guillemotleft":    "text:\u00ab",
    "guillemotright":   "text:\u00bb",
    "og":               "text:\u00ab",
    "fg":               "text:\u00bb",

    # ---- accented characters (accent commands — pass through base letter) -
    "`":                "arg:0",
    "'":                "arg:0",
    "^":                "arg:0",
    '"':                "arg:0",
    "=":                "arg:0",
    ".":                "arg:0",
    "u":                "arg:0",
    "v":                "arg:0",
    "H":                "arg:0",
    "t":                "arg:0",
    "c":                "arg:0",
    "d":                "arg:0",
    "b":                "arg:0",
    "r":                "arg:0",
    "k":                "arg:0",
    "l":                "text:\u0142",
    "L":                "text:\u0141",
    "o":                "text:\u00f8",
    "O":                "text:\u00d8",
    "ae":               "text:\u00e6",
    "AE":               "text:\u00c6",
    "oe":               "text:\u0153",
    "OE":               "text:\u0152",
    "aa":               "text:\u00e5",
    "AA":               "text:\u00c5",
    "ss":               "text:\u00df",
    "i":                "text:\u0131",
    "j":                "text:\u0237",

    # ---- theorem infrastructure ------------------------------------------
    "qed":              "skip",
    "qedsymbol":        "skip",
    "proofname":        "skip",

    # ---- graphics and floats ---------------------------------------------
    "includegraphics":  "skip",
    "caption":          "arg:0",
    "captionof":        "arg:1",
    "subcaption":       "arg:0",
    "listoffigures":    "skip",
    "listoftables":     "skip",
    "tableofcontents":  "skip",

    # ---- hyperref --------------------------------------------------------
    "href":             "arg:1",
    "url":              "skip",
    "hyperref":         "arg:1",
    "hyperlink":        "arg:1",
    "hypertarget":      "arg:1",
    "nolinkurl":        "skip",
    "urlstyle":         "skip",

    # ---- preamble / layout / counters — all skip -------------------------
    "geometry":         "skip_args",
    "usepackage":       "skip",
    "documentclass":    "skip",
    "pagestyle":        "skip_args",
    "thispagestyle":    "skip",
    "pagenumbering":    "skip",
    "setcounter":       "skip",
    "addtocounter":     "skip",
    "stepcounter":      "skip",
    "refstepcounter":   "skip",
    "newcounter":       "skip",
    "newcommand":       "skip",   # already expanded in Pass 0
    "renewcommand":     "skip",
    "providecommand":   "skip",
    "newenvironment":   "skip",
    "renewenvironment": "skip_args",
    "newtheorem":       "skip",
    "theoremstyle":     "skip",
    "setlength":        "skip_args",
    "addtolength":      "skip",
    "settowidth":       "skip",
    "settoheight":      "skip",
    "settodepth":       "skip",
    "linespread":       "skip",
    "fontsize":         "skip_args",
    "selectfont":       "skip",
    "usefont":          "skip",

    # ---- Babel / Polyglossia preamble commands ---------------------------
    "babelprovide":     "skip",
    "setmainlanguage":  "skip",
    "setotherlanguage": "skip_args",
    "setotherlanguages":"skip",
    # selectlanguage / foreignlanguage handled directly in _handle_cmd

    # ---- math-mode font commands (skip — content captured in math mode) --
    "mathbb":           "skip",
    "mathbf":           "skip",
    "mathcal":          "skip",
    "mathfrak":         "skip",
    "mathit":           "skip",
    "mathrm":           "skip",
    "mathsf":           "skip",
    "mathtt":           "skip",
    "boldsymbol":       "skip",
    "ensuremath":       "inline_math",

    # ---- miscellaneous ---------------------------------------------------
    "maketitle":        "skip",
    "makeindex":        "skip",
    "printindex":       "skip",
    "printbibliography":"skip",
    "today":            "marker:[DATE]",
    "date":             "skip",
    "author":           "skip",
    "title":            "skip",
    "thanks":           "skip",
    "address":          "skip",
    "and":              "text: and ",
    "protect":          "skip",
    "minipage":         "skip",
    "ignorespaces":     "skip",
    "unskip":           "skip",
    "relax":            "skip",
    "expandafter":      "skip",
    "phantom":          "skip",
    "hphantom":         "skip",
    "vphantom":         "skip",
}


ENVIRONMENT_TABLE: dict[str, str] = {

    # ---- document body ---------------------------------------------------
    "document":         "body",

    # ---- standard text environments --------------------------------------
    "abstract":         "body+para",
    "center":           "body+para",
    "flushleft":        "body+para",
    "flushright":       "body+para",
    "quote":            "body+para",
    "quotation":        "body+para",
    "verse":            "body+para",
    "verbatim":         "skip",
    "verbatim*":        "skip",
    "Verbatim":         "skip",
    "lstlisting":       "skip",
    "minted":           "skip",
    "alltt":            "body",

    # ---- lists -----------------------------------------------------------
    "itemize":          "body",
    "enumerate":        "body",
    "description":      "body",
    "list":             "body",
    "trivlist":         "body",
    "compactitem":      "body",
    "compactenum":      "body",
    "inparaenum":       "body",

    # ---- theorem-like ----------------------------------------------------
    "theorem":          "body+para",
    "lemma":            "body+para",
    "proposition":      "body+para",
    "corollary":        "body+para",
    "definition":       "body+para",
    "remark":           "body+para",
    "example":          "body+para",
    "proof":            "body+para",
    "conjecture":       "body+para",
    "claim":            "body+para",
    "observation":      "body+para",
    "notation":         "body+para",
    "assumption":       "body+para",
    "hypothesis":       "body+para",
    "exercise":         "body+para",
    "problem":          "body+para",
    "solution":         "body+para",
    "note":             "body+para",
    "fact":             "body+para",
    "axiom":            "body+para",

    # ---- math environments (body captured verbatim by walker) ------------
    "math":             "inline_math",
    "displaymath":      "display_math",
    "equation":         "display_math",
    "equation*":        "display_math",
    "align":            "display_math",
    "align*":           "display_math",
    "alignat":          "display_math",
    "alignat*":         "display_math",
    "flalign":          "display_math",
    "flalign*":         "display_math",
    "gather":           "display_math",
    "gather*":          "display_math",
    "multline":         "display_math",
    "multline*":        "display_math",
    "split":            "display_math",
    "eqnarray":         "display_math",
    "eqnarray*":        "display_math",
    "subequations":     "display_math",
    "cases":            "display_math",
    "pmatrix":          "display_math",
    "bmatrix":          "display_math",
    "vmatrix":          "display_math",
    "Vmatrix":          "display_math",
    "Bmatrix":          "display_math",
    "smallmatrix":      "display_math",
    "array":            "display_math",

    # ---- floats / figures / tables ---------------------------------------
    "figure":           "body",
    "figure*":          "body",
    "table":            "body",
    "table*":           "body",
    "tabular":          "skip",
    "tabular*":         "skip",
    "tabularx":         "skip",
    "longtable":        "skip",
    "supertabular":     "skip",
    "sidewaystable":    "body",
    "sidewaysfigure":   "body",
    "wrapfigure":       "body",
    "subfigure":        "body",
    "minipage":         "body",

    # ---- Babel language environments -------------------------------------
    "otherlanguage":    "body",    # language resolved from arg at runtime
    "otherlanguage*":   "body",

    # ---- Beamer ----------------------------------------------------------
    "frame":            "body",
    "block":            "body+para",
    "alertblock":       "body+para",
    "exampleblock":     "body+para",
    "columns":          "body",
    "column":           "body",
    "overlayarea":      "body",
    "onlyenv":          "body",
    "visibleenv":       "body",

    # ---- miscellaneous ---------------------------------------------------
    "titlepage":        "skip",
    "thebibliography":  "skip",
    "theindex":         "skip",
    "filecontents":     "skip",
    "filecontents*":    "skip",
    "tikzpicture":      "skip",
    "pgfpicture":       "skip",
    "pspicture":        "skip",
    "picture":          "skip",
    "scope":            "skip",
    "lrbox":            "skip",
    "sloppypar":        "body",
    "samepage":         "body",
    "spacing":          "body",
    "singlespace":      "body",
    "doublespace":      "body",
    "onehalfspace":     "body",
}


# ===========================================================================
# CLI
# ===========================================================================

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Extract text, math, and per-language content from a LaTeX file.\n"
            "Pure Python — no Pandoc, no plasTeX required."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input", nargs="?",
                   help="Input .tex file (omit with --dump-tables)")
    p.add_argument("--output-dir", "-o", default=None,
                   help="Output directory (default: same as input)")
    p.add_argument(
        "--format", "-f",
        choices=["plain", "annotated", "json", "all"],
        default="all",
        help="Output format (default: all)",
    )
    p.add_argument("--babel-map",        default=None, metavar="FILE",
                   help="Babel language -> BCP-47 mapping file "
                        "(overrides Aux/ default)")
    p.add_argument("--polyglossia-map",  default=None, metavar="FILE",
                   help="Polyglossia language -> BCP-47 mapping file "
                        "(overrides Aux/ default)")
    p.add_argument("--default-lang",     default="en",  metavar="BCP47")
    p.add_argument(
        "--unknown-cmd",
        choices=["skip", "marker", "args"],
        default="args",
        help="Policy for commands not in the table (default: args)",
    )
    p.add_argument(
        "--unknown-env",
        choices=["skip", "marker", "body"],
        default="body",
        help="Policy for environments not in the table (default: body)",
    )
    p.add_argument("--cmd-table",   default=None, metavar="FILE",
                   help="JSON file with entries to add/override COMMAND_TABLE")
    p.add_argument("--env-table",   default=None, metavar="FILE",
                   help="JSON file with entries to add/override ENVIRONMENT_TABLE")
    p.add_argument("--dump-tables", action="store_true",
                   help="Print built-in tables as JSON and exit")
    p.add_argument("--show-unknown", action="store_true",
                   help="Report every unknown command/environment encountered")
    p.add_argument("--latexpand",    action="store_true",
                   help="Use latexpand for \\input/\\include expansion "
                        "(falls back to native read if not found or fails)")
    p.add_argument("--no-latexpand", action="store_true",
                   help="Force native file read, even if latexpand is on PATH "
                        "(default; included for explicitness in scripts)")
    p.add_argument("--latexpand-bin", default=None, metavar="PATH",
                   help="Explicit path to the latexpand executable")
    p.add_argument("--latexpand-opts", default="", metavar="OPTS",
                   help="Extra options passed verbatim to latexpand")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    # ---- BCP-47 mapping tables -------------------------------------------
    # Priority: explicit --babel-map / --polyglossia-map flag
    #           > shared Aux/ files next to the project root
    #           > built-in fallback table
    if args.babel_map:
        babel_map = load_mapping(Path(args.babel_map))
        print(f"Babel map             : {args.babel_map}")
    else:
        babel_map = _load_aux_map("BCP-47_Babel_mapping") or _default_babel_map()
        if _load_aux_map("BCP-47_Babel_mapping") is not None:
            print("Babel map             : Aux/BCP-47_Babel_mapping")
        else:
            print("Babel map             : built-in fallback "
                  "(use --babel-map or add Aux/BCP-47_Babel_mapping for full coverage)")

    if args.polyglossia_map:
        poly_map = load_mapping(Path(args.polyglossia_map))
        print(f"Polyglossia map       : {args.polyglossia_map}")
    else:
        poly_map = _load_aux_map("BCP-47_Polyglossia_mapping") or _default_polyglossia_map()
        if _load_aux_map("BCP-47_Polyglossia_mapping") is not None:
            print("Polyglossia map       : Aux/BCP-47_Polyglossia_mapping")
        else:
            print("Polyglossia map       : built-in fallback "
                  "(use --polyglossia-map or add Aux/BCP-47_Polyglossia_mapping "
                  "for full coverage)")

    # Load dispatch table overrides
    cmd_table = dict(COMMAND_TABLE)
    env_table = dict(ENVIRONMENT_TABLE)
    if args.cmd_table:
        cmd_table = load_table_override(Path(args.cmd_table), cmd_table)
        print(f"Loaded command table override   : {args.cmd_table}")
    if args.env_table:
        env_table = load_table_override(Path(args.env_table), env_table)
        print(f"Loaded environment table override: {args.env_table}")

    # --dump-tables
    if args.dump_tables:
        print("=== COMMAND_TABLE ===")
        print(json.dumps(cmd_table, indent=2, ensure_ascii=False))
        print("\n=== ENVIRONMENT_TABLE ===")
        print(json.dumps(env_table, indent=2, ensure_ascii=False))
        return

    if not args.input:
        print("ERROR: input file required (or use --dump-tables)", file=sys.stderr)
        sys.exit(1)

    tex_path = Path(args.input).resolve()
    if not tex_path.exists():
        print(f"ERROR: file not found: {tex_path}", file=sys.stderr)
        sys.exit(1)

    out_dir = (Path(args.output_dir).resolve()
               if args.output_dir else tex_path.parent)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Processing {tex_path.name}...", flush=True)

    # ---- latexpand -------------------------------------------------------
    # --latexpand requests expansion; --no-latexpand forces native read.
    # If latexpand is not found or fails, we fall back to native silently.
    expanded_src: str | None = None
    used_latexpand = False
    want_latexpand = args.latexpand and not args.no_latexpand

    if want_latexpand:
        lx = find_latexpand(args.latexpand_bin)
        if lx:
            print(f"  [pre] latexpand ({lx})...", flush=True)
            lx_opts = args.latexpand_opts.split() if args.latexpand_opts else []
            expanded_src = run_latexpand(tex_path, lx, lx_opts)
            if expanded_src:
                used_latexpand = True
                print(f"  [pre] latexpand OK: {len(expanded_src)} chars.", flush=True)
            else:
                print("  [pre] latexpand failed — falling back to native read.",
                      file=sys.stderr, flush=True)
        else:
            print("  [pre] latexpand not found — falling back to native read.",
                  file=sys.stderr, flush=True)

    doc, unknown_cmds, unknown_envs = extract(
        tex_path        = tex_path,
        babel_map       = babel_map,
        polyglossia_map = poly_map,
        default_lang    = args.default_lang,
        cmd_table       = cmd_table,
        env_table       = env_table,
        unknown_cmd     = args.unknown_cmd,
        unknown_env     = args.unknown_env,
        show_unknown    = args.show_unknown,
        src             = expanded_src,
    )

    written = write_outputs(doc, tex_path.stem, out_dir, args.format)

    # Summary
    langs = doc.all_languages()
    print()
    print("=" * 62)
    print("  Extraction summary")
    print("=" * 62)
    print(f"  Source file       : {tex_path.name}")
    print(f"  Input expansion   : {'latexpand' if used_latexpand else 'native'}")
    print(f"  Default language  : {args.default_lang}")
    print(f"  Languages found   : {', '.join(langs) or '(none)'}")
    print(f"  Unknown cmd policy: {args.unknown_cmd}")
    print(f"  Unknown env policy: {args.unknown_env}")
    print()
    for lang in langs:
        frags = doc.fragments_for(lang)
        n_txt = sum(1 for f in frags if f.kind == "text")
        n_im  = sum(1 for f in frags if f.kind == "inline_math")
        n_dm  = sum(1 for f in frags if f.kind == "display_math")
        print(f"  [{lang:<14s}]  "
              f"text={n_txt:4d}  inline_math={n_im:3d}  display_math={n_dm:3d}")
    if args.show_unknown and (unknown_cmds or unknown_envs):
        from collections import Counter
        print()
        if unknown_cmds:
            print("  Unknown commands (top 20):")
            for name, count in Counter(unknown_cmds).most_common(20):
                print(f"    \\{name:<30s} {count}×")
        if unknown_envs:
            print("  Unknown environments:")
            for name, count in Counter(unknown_envs).most_common(20):
                print(f"    {name:<32s} {count}×")
    print()
    print("  Files written:")
    for path in written:
        print(f"    -> {path.name}")
    print("=" * 62)


if __name__ == "__main__":
    main()
