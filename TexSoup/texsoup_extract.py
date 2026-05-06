#!/usr/bin/env python3
r"""
texsoup_extract.py
==================
Extract and separate text, math, and per-language content from a LaTeX
file using TexSoup as the parsing engine.

TexSoup is a fault-tolerant Python parser that handles real-world LaTeX
robustly — it successfully parsed 50/50 arXiv papers in benchmarks where
plasTeX managed 11/50 and LaTeXML 29/50 under the same timeout.

Key advantages over tex_extract.py
------------------------------------
  - Reliable math boundary detection via a proper tokeniser, not regex.
    Edge cases like $50 (currency), \$, and nested delimiters are handled
    correctly.
  - TexSoup recurses inside math expressions and exposes \\text{}, \\mbox{}
    etc. as proper child nodes — no regex post-processing needed.
  - Language-switching commands (\\selectlanguage, \\foreignlanguage,
    \\begin{otherlanguage}) are parsed natively as named nodes with
    accessible arguments.
  - Unknown commands and environments are tolerated and accessible, not
    silently dropped.
  - Pure Python, single pip dependency: pip install TexSoup

Architecture
------------
  Pass 0  Macro expander (pure Python, identical to tex_extract.py)
          Expands \\newcommand / \\renewcommand / \\providecommand.

  Pass 1  TexSoup parse
          The entire (macro-expanded, preamble-stripped) source is parsed
          in one call to TexSoup().

  Pass 2  Tree walker
          A recursive walker visits every node in the TexSoup tree:
            TexText nodes          →  text fragments
            Math nodes ($, $$,     →  inline_math / display_math fragments,
              displaymath, named      with \\text{} etc. extracted as text
              math environments)      by recursing into the node's contents
            \\selectlanguage etc.  →  language-stack operations
            \\section etc.         →  context updates
            Everything else        →  recurse into children (default)

  The walker maintains a language stack so that every fragment is tagged
  with the correct BCP-47 language, even across nested environments.

Dispatch tables
---------------
  COMMAND_TABLE and ENVIRONMENT_TABLE work identically to tex_extract.py:
  each entry maps a LaTeX name to an action string.  The same --cmd-table
  and --env-table override mechanism is supported.  See Section 9 of the
  tex_extract manual for the full action reference.

Usage
-----
    python3 texsoup_extract.py input.tex [options]

Options
-------
    --output-dir  -o  DIR    Output directory (default: same as input)
    --format      -f  MODE   plain | annotated | json | all  (default: all)
    --babel-map       FILE   Babel language -> BCP-47 mapping file
    --polyglossia-map FILE   Polyglossia language -> BCP-47 mapping file
    --default-lang    LANG   BCP-47 tag for base language (default: en)
    --unknown-cmd     POLICY skip | marker | args  (default: args)
    --unknown-env     POLICY skip | marker | body  (default: body)
    --cmd-table       FILE   JSON file to add/override COMMAND_TABLE
    --env-table       FILE   JSON file to add/override ENVIRONMENT_TABLE
    --dump-tables            Print built-in tables as JSON and exit
    --show-unknown           Report every unknown command/environment

Requires
--------
    Python >= 3.10
    TexSoup >= 0.3   (pip install TexSoup)
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

try:
    from TexSoup import TexSoup
    from TexSoup.data import TexNode, TexText
except ImportError:
    print(
        "ERROR: TexSoup is not installed.\n"
        "       Install it with:  pip install TexSoup",
        file=sys.stderr,
    )
    sys.exit(1)


# ===========================================================================
# BCP-47 mapping
# ===========================================================================

def load_mapping(path: Path) -> dict[str, str]:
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


def _clean_arg(raw: str) -> str:
    """
    Strip the extra punctuation TexSoup wraps around argument values.
    e.g.  "'{french}'"  ->  "french"
          "'{portuguese}'"  ->  "portuguese"
    """
    return raw.strip("{}' \t\n")


# ===========================================================================
# Data structures  (identical across all tools)
# ===========================================================================

@dataclass
class TextFragment:
    kind:     Literal["text", "inline_math", "display_math"]
    content:  str
    language: str = "en"
    context:  str = "body"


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
# Pre-pass 0 — latexpand  (optional but strongly recommended)
# ===========================================================================
# latexpand is a Perl script distributed with TeX Live that:
#   1. Recursively follows \input and \include, inlining all files into one.
#   2. Strips all % comments (more reliably than our Python scanner because
#      it correctly handles \url{...%...} and other edge cases).
#   3. Handles \includeonly, \subfile, and similar inclusion variants.
#
# If latexpand is not available, we fall back to reading the file directly
# and using our own strip_comments() Python implementation, which handles
# the common cases correctly but cannot follow \input / \include.
#
# Known limitations of latexpand itself (from its documentation):
#   - Does NOT protect verbatim environments: \include inside \begin{verbatim}
#     is incorrectly expanded, and comments inside verbatim are incorrectly
#     stripped.  Use --keep-comments as a workaround if this matters.
#   - Does not remove \begin{comment}...\end{comment} blocks.
#
# For our purposes these limitations are acceptable: verbatim content is
# discarded by the walker anyway, and comment environments are rare.

def find_latexpand(latexpand_bin: str | None = None) -> str | None:
    """
    Locate the latexpand executable.
    Returns the path if found, None if not available.
    """
    if latexpand_bin:
        if Path(latexpand_bin).exists():
            return latexpand_bin
        print(f"  WARNING: --latexpand-bin {latexpand_bin!r} not found.",
              file=sys.stderr)
        return None
    return shutil.which("latexpand")


def run_latexpand(
    tex_path:      Path,
    latexpand_bin: str,
    extra_opts:    list[str] | None = None,
) -> str | None:
    """
    Run latexpand on *tex_path* and return the expanded source as a string.
    Returns None if latexpand fails, so the caller can fall back gracefully.

    latexpand is run in the directory of *tex_path* so that relative
    \\input and \\include paths resolve correctly.
    """
    cmd = [latexpand_bin] + (extra_opts or []) + [str(tex_path.name)]
    try:
        result = subprocess.run(
            cmd,
            capture_output = True,
            text            = True,
            encoding        = "utf-8",
            cwd             = str(tex_path.parent),
        )
    except Exception as exc:
        print(f"  WARNING: latexpand failed to run: {exc}", file=sys.stderr)
        return None

    if result.returncode != 0:
        print(f"  WARNING: latexpand exited with code {result.returncode}.",
              file=sys.stderr)
        if result.stderr:
            for line in result.stderr.splitlines()[:5]:
                print(f"    {line}", file=sys.stderr)
        # Return stdout anyway — latexpand often writes partial output even
        # on non-zero exit (e.g. when a \input file is missing)
        if result.stdout.strip():
            print("  Using partial latexpand output.", file=sys.stderr)
            return result.stdout
        return None

    return result.stdout


# ===========================================================================
# Pre-pass — Comment stripper  (fallback when latexpand is unavailable)
# ===========================================================================
# This MUST run before everything else — before macro expansion, before
# TexSoup, before the preamble strip.  TexSoup passes % comment lines
# through as TexText nodes, which would leak into the output as plain text.
#
# Rules (standard LaTeX):
#   - A % that is NOT preceded by a backslash starts a comment.
#   - The comment runs to the end of the line INCLUDING the newline.
#   - The one exception: %% is a literal percent sign in some packages,
#     but stripping it is harmless for text extraction purposes.

def strip_comments(src: str) -> str:
    """
    Remove all LaTeX comments (% to end-of-line) from *src*.
    Respects escaped percent signs (\\%).
    Comment lines become empty (the newline is kept) so that line
    structure is preserved for any downstream error messages.
    """
    result: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        # A % is a comment start unless immediately preceded by backslash
        if ch == "%" and (i == 0 or src[i - 1] != "\\"):
            # Consume everything up to (but not including) the newline
            while i < n and src[i] != "\n":
                i += 1
            # The \n itself will be appended in the next iteration
        else:
            result.append(ch)
            i += 1
    return "".join(result)


def strip_todo(src: str) -> str:
    """
    Remove all \\todo{...} commands and their brace-delimited arguments
    from *src*.  Handles nested braces correctly.
    """
    _TODO_CMDS = frozenset({
        "todo", "TODO", "fixme", "FIXME",
        "missingfigure", "listoftodos",
    })
    result: list[str] = []
    i = 0
    n = len(src)
    _re_todo = re.compile(
        r"\\(" + "|".join(re.escape(c) for c in _TODO_CMDS) + r")\s*\{"
    )
    while i < n:
        m = _re_todo.match(src, i)
        if m:
            open_pos  = m.end() - 1
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                i = close_pos + 1
                continue
        result.append(src[i])
        i += 1
    return "".join(result)


def normalise_math_delimiters(src: str) -> str:
    r"""
    Convert \(...\) and \[...\] to $...$ and $$...$$ respectively,
    so that TexSoup reliably recognises them as math nodes.

    TexSoup 0.3.x does parse \(...\) as name='(' and \[...\] as
    name='displaymath', but the behaviour is version-dependent and
    the node names are non-obvious.  Converting to dollar-sign form
    before parsing guarantees consistent treatment across versions.

    The conversion is done on the raw source before any other pass
    so it is already in effect when the language chunker runs.
    """
    # \(...\)  →  $...$
    src = re.sub(r"\\\(", "$", src)
    src = re.sub(r"\\\)", "$", src)
    # \[...\]  →  \[...\]  — leave as-is; TexSoup names these 'displaymath'
    # which is already in _DISPLAY_MATH_NAMES.  No conversion needed.
    return src


    """
    Remove all \todo{...} commands and their brace-delimited arguments
    from *src*.  Handles nested braces correctly.  The command name
    is configurable via the _TODO_CMDS set below.
    """
    _TODO_CMDS = frozenset({
        "todo", "TODO", "fixme", "FIXME",
        "missingfigure", "listoftodos",
    })
    result: list[str] = []
    i = 0
    n = len(src)
    _re_todo = re.compile(
        r"\\(" + "|".join(re.escape(c) for c in _TODO_CMDS) + r")\s*\{"
    )
    while i < n:
        m = _re_todo.match(src, i)
        if m:
            # Find the matching closing brace and skip everything
            open_pos  = m.end() - 1
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                i = close_pos + 1
                continue
        result.append(src[i])
        i += 1
    return "".join(result)


def decommand(src: str,
              keep:    frozenset[str] | None = None,
              drop:    frozenset[str] | None = None,
              last:    frozenset[str] | None = None,
              skip_n:  dict[str, int]  | None = None) -> str:
    """
    Pre-pass for commands that TexSoup cannot parse due to complex brace
    arguments (nested braces, commas, parentheses, special characters).

    Uses our own balanced-brace scanner so it is immune to TexSoup's
    argument-parsing limitations.  Handles optional [opt] arguments too.

    Policies (applied to the mandatory brace arguments only):
      keep   — strip command and optional arg; emit the FIRST brace arg as text
      drop   — strip command AND all arguments; emit nothing
      last   — strip command and optional arg; emit the LAST brace arg as text
      skip_n — strip command, optional arg, and first N brace args;
               emit the remaining brace args as text
               e.g. skip_n={"nomenclaturesol": 1} skips the symbol, keeps the text
    """
    if keep   is None: keep   = _DECOMMAND_KEEP
    if drop   is None: drop   = _DECOMMAND_DROP
    if last   is None: last   = _DECOMMAND_LAST
    if skip_n is None: skip_n = _DECOMMAND_SKIP_N

    all_cmds = keep | drop | last | set(skip_n.keys())
    if not all_cmds:
        return src

    _re_cmd = re.compile(
        r"\\(" + "|".join(re.escape(c) for c in sorted(all_cmds, key=len, reverse=True))
        + r")(?:\s*\[[^\]]*\])?\s*(?=\{)"   # consume optional [opt], stop before first {
    )

    result: list[str] = []
    i = 0
    n = len(src)

    while i < n:
        m = _re_cmd.match(src, i)
        if m:
            cmd_name = m.group(1)
            pos = m.end()   # now pointing at the first {

            # Collect all consecutive brace arguments using balanced scanner
            brace_args: list[str] = []
            while pos < n and src[pos] == "{":
                close = _balanced_brace_end(src, pos)
                if close == -1:
                    break
                brace_args.append(src[pos + 1 : close])
                pos = close + 1
                # Skip whitespace between args
                while pos < n and src[pos] in " \t\n":
                    pos += 1

            if not brace_args:
                # Nothing parseable — treat as normal text
                result.append(src[i])
                i += 1
                continue

            # Apply policy
            if cmd_name in drop:
                pass   # emit nothing
            elif cmd_name in last:
                result.append(" ")
                result.append(brace_args[-1])
                result.append(" ")
            elif cmd_name in skip_n:
                n_skip = skip_n[cmd_name]
                for arg in brace_args[n_skip:]:
                    result.append(" ")
                    result.append(arg)
                    result.append(" ")
            else:  # keep — emit first arg
                result.append(" ")
                result.append(brace_args[0])
                result.append(" ")

            i = pos
            continue

        result.append(src[i])
        i += 1

    return "".join(result)


# Commands whose FIRST brace argument is kept, rest discarded
_DECOMMAND_KEEP: frozenset[str] = frozenset({
    "footnote",
    "footnotetext",
    "endnote",
    "marginpar",
    "margintext",
})

# Commands whose ALL arguments are dropped (command + all content removed)
_DECOMMAND_DROP: frozenset[str] = frozenset({
    "textcite",
    "parencite",
    "autocite",
    "footcite",
    "fullcite",
    "citet",
    "citep",
    "citeauthor",
    "citeyear",
    "citetitle",
    "nocite",
    "label",
    "index",
    "glossary",
    "nomenclature",
})

# Commands whose LAST brace argument is kept, all others discarded
# Equivalent to "last" action in the dispatch table but handled pre-TexSoup
_DECOMMAND_LAST: frozenset[str] = frozenset({
    "textcolor",
    "colorbox",
    "mathcolor",
})

# Commands where first N brace args are skipped, rest kept
# {cmd_name: N}  — skip N mandatory args, keep the remainder
_DECOMMAND_SKIP_N: dict[str, int] = {
    "fcolorbox":      2,   # \fcolorbox{fc}{bg}{text} → text
    "nomenclaturesol": 1,  # \nomenclaturesol[opt]{symbol}{text} → text
}


# ===========================================================================
# Pass 0 — Macro expander  (identical to tex_extract.py)
# ===========================================================================

MAX_EXPANSION_DEPTH = 10

_RE_DEFN = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand)\*?"
    r"\s*\{\\([a-zA-Z]+)\}"
    r"(?:\s*\[(\d+)\])?"
    r"\s*\{"
)


def _balanced_brace_end(src: str, open_pos: int) -> int:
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
        i = m.end()
        n = len(src)
        args: list[str] = []
        ok = True
        for _ in range(nargs):
            while i < n and src[i] in " \t\n":
                i += 1
            if i >= n or src[i] != "{":
                ok = False; break
            close = _balanced_brace_end(src, i)
            if close == -1:
                ok = False; break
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
    macros = _collect_macros(src)
    if not macros:
        return src, 0
    return _expand_macros(src, macros), len(macros)


# ===========================================================================
# Pass 1+2 — TexSoup parse + tree walker
# ===========================================================================

# Math node names that TexSoup produces
# Inline:  '$'  and  '(' (for \(...\) after normalisation)
# Display: 'displaymath' (\[...\])  '$$'
#          Named environments: equation, align, gather, etc.

_INLINE_MATH_NAMES: frozenset[str] = frozenset({"$", "("})

_DISPLAY_MATH_NAMES: frozenset[str] = frozenset({
    "$$", "displaymath", "[",
    "equation",  "equation*",
    "align",     "align*",
    "alignat",   "alignat*",
    "flalign",   "flalign*",
    "gather",    "gather*",
    "multline",  "multline*",
    "split",
    "eqnarray",  "eqnarray*",
    "subequations",
    "cases",
    "pmatrix",   "bmatrix",   "vmatrix",
    "Vmatrix",   "Bmatrix",   "smallmatrix",
    "array",
})

# Commands that introduce text mode inside math — TexSoup exposes these as
# child TexNode objects inside a math node's .contents, so we can detect
# and recurse into them directly without any regex post-processing.
_MATH_TEXT_CMDS: frozenset[str] = frozenset({
    "text", "textrm", "textbf", "textit", "textsf", "texttt",
    "textmd", "textup", "textsc", "textsl",
    "emph", "mbox", "mathrm", "mathsf", "mathtt",
    "intertext", "shortintertext",
})

# Heading context by command name
_HEADING_CONTEXT: dict[str, str] = {
    "part":          "heading-0",
    "chapter":       "heading-1",
    "section":       "heading-2",
    "subsection":    "heading-3",
    "subsubsection": "heading-4",
    "paragraph":     "heading-5",
    "subparagraph":  "heading-6",
}


class TreeWalker:
    """
    Recursively walk a TexSoup parse tree and emit TextFragment objects.

    Parameters
    ----------
    default_lang     : BCP-47 tag for the document base language
    lang_map         : combined Babel + Polyglossia name -> BCP-47 map
    cmd_table        : COMMAND_TABLE (possibly user-extended)
    env_table        : ENVIRONMENT_TABLE (possibly user-extended)
    unknown_cmd      : policy for commands not in cmd_table
    unknown_env      : policy for environments not in env_table
    show_unknown     : collect unknown names for reporting
    """

    def __init__(
        self,
        default_lang: str,
        lang_map:     dict[str, str],
        cmd_table:    dict[str, str],
        env_table:    dict[str, str],
        unknown_cmd:  str  = "args",
        unknown_env:  str  = "body",
        show_unknown: bool = False,
    ):
        self.fragments:    list[TextFragment] = []
        self._lang_stack:  list[str]          = [default_lang]
        self._lang_map     = lang_map
        self._cmd_table    = cmd_table
        self._env_table    = env_table
        self._unknown_cmd  = unknown_cmd
        self._unknown_env  = unknown_env
        self._show_unknown = show_unknown
        self._context:     str = "body"
        self.unknown_cmds: list[str] = []
        self.unknown_envs: list[str] = []
        self.crashed_nodes: list[str] = []   # nodes that raised exceptions

    # ------------------------------------------------------------------ public

    @property
    def language(self) -> str:
        return self._lang_stack[-1]

    def walk(self, node) -> list[TextFragment]:
        self._walk_node(node)
        return self.fragments

    # ------------------------------------------------------------------ core dispatcher

    def _walk_node(self, node) -> None:
        """Dispatch a single TexSoup node."""
        try:
            self._walk_node_inner(node)
        except Exception as exc:
            name = getattr(node, "name", None) or repr(node)[:40]
            self.crashed_nodes.append(f"{name}: {type(exc).__name__}: {exc}")

    def _walk_node_inner(self, node) -> None:
        """Inner dispatcher — called by _walk_node inside a try/except."""

        # ---- TexText: plain text -----------------------------------------
        if isinstance(node, TexText):
            text = str(node)
            if text:
                self._push_text(text)
            return

        # ---- bare str (appears as children of TexText in some contexts) --
        if isinstance(node, str):
            if node:
                self._push_text(node)
            return

        # ---- TexNode: dispatch by name -----------------------------------
        if not isinstance(node, TexNode):
            return

        name = node.name

        # ---- Skip \end{...} nodes ---------------------------------------
        # TexSoup produces a TexNode for unmatched \end{envname} whose
        # name is the environment name.  Without this guard the name leaks
        # into the output as plain text (e.g. "document" at end of file).
        if str(node).lstrip().startswith(r"\end{"):
            return

        # ---- Math nodes --------------------------------------------------
        if name in _INLINE_MATH_NAMES:
            self._walk_math_contents(node, "inline_math")
            return

        if name in _DISPLAY_MATH_NAMES:
            self._walk_math_contents(node, "display_math")
            return

        # ---- Language switching ------------------------------------------
        if name == "selectlanguage":
            self._do_selectlanguage(node)
            return

        if name == "foreignlanguage":
            self._do_foreignlanguage(node)
            return

        if name == "otherlanguage" or name == "otherlanguage*":
            self._do_otherlanguage(node)
            return

        # \textLANG{...} — Polyglossia inline switch
        if name.startswith("text") and len(name) > 4:
            suffix = name[4:].lower()
            if suffix in self._lang_map:
                self._do_textlang(node, suffix)
                return

        # ---- Heading commands -------------------------------------------
        if name in _HEADING_CONTEXT:
            old_ctx = self._context
            self._context = _HEADING_CONTEXT[name]
            self._push_text("\n\n")
            # The heading text is in the first brace argument
            args = list(node.args)
            if args:
                # Recurse into the argument's contents
                self._walk_contents(
                    TexSoup(str(args[0]).strip("{}"))
                )
            self._push_text("\n")
            self._context = old_ctx
            return

        # ---- Check environment table first (for \begin{...} nodes) ------
        if name in self._env_table:
            self._apply_env_action(node, self._env_table[name])
            return

        # ---- Check command table ----------------------------------------
        if name in self._cmd_table:
            self._apply_cmd_action(node, self._cmd_table[name])
            return

        # ---- Preamble / structural commands we always skip ---------------
        if name in _ALWAYS_SKIP:
            return

        # ---- Unknown node -----------------------------------------------
        # Decide if it looks like an environment (has \begin/\end) or a cmd
        src = str(node)
        is_env = src.startswith(r"\begin")

        if is_env:
            if self._show_unknown:
                self.unknown_envs.append(name)
            if self._unknown_env == "skip":
                return
            elif self._unknown_env == "marker":
                self._push_text(f"\n[ENV: {name}]\n")
                self._walk_contents(node)
                self._push_text(f"\n[/ENV: {name}]\n")
            else:  # body
                self._push_text("\n\n")
                self._walk_contents(node)
                self._push_text("\n\n")
        else:
            if self._show_unknown:
                self.unknown_cmds.append(name)
            if self._unknown_cmd == "skip":
                return
            elif self._unknown_cmd == "marker":
                self._push_text(f"[CMD: \\{name}]")
            else:  # args — recurse into all arguments
                self._walk_contents(node)

    # ------------------------------------------------------------------ math walker

    def _walk_math_contents(
        self,
        node: TexNode,
        kind: Literal["inline_math", "display_math"],
    ) -> None:
        """
        Walk the contents of a math node.

        TexSoup recurses inside math and exposes \\text{}, \\mbox{} etc. as
        TexNode children.  We iterate .contents:
          - TexText nodes     →  math source piece  (accumulate into math buf)
          - TexNode with name in _MATH_TEXT_CMDS  →  flush math, emit text
          - Other TexNode     →  math source piece  (append str() to math buf)

        This produces a sequence of interleaved math and text fragments,
        e.g.  $f(x) \\text{ for all } x$  →
              inline_math:"f(x) "  text:" for all "  inline_math:" x"
        """
        math_buf: list[str] = []

        def flush_math() -> None:
            piece = "".join(math_buf).strip()
            math_buf.clear()
            if piece:
                self._append(TextFragment(
                    kind=kind, content=piece,
                    language=self.language, context=self._context,
                ))

        for child in node.contents:
            if isinstance(child, TexNode) and child.name in _MATH_TEXT_CMDS:
                # Text-mode command inside math — walk it, emitting fragments
                # directly.  This handles nested math inside \text{} recursively.
                flush_math()
                self._walk_text_arg(child)
            else:
                # Math content — accumulate as raw string
                math_buf.append(str(child))

        flush_math()

    def _walk_text_arg(self, node: TexNode) -> None:
        """
        Walk the contents of a \\text{...} or \\mbox{...} node and emit
        fragments directly.  This is recursive:

          - TexText / str        →  text fragment
          - $...$ nodes          →  inline_math fragment
                                    (math inside text inside math)
          - nested \\text{} etc. →  recurse via _walk_text_arg
          - other TexNode        →  dispatch via cmd_table or recurse
        """
        for child in node.contents:
            if isinstance(child, (TexText, str)):
                self._push_text(str(child))
            elif isinstance(child, TexNode):
                inner_name = child.name

                # Math inside \text{} — recurse into it as inline math
                if inner_name in _INLINE_MATH_NAMES:
                    self._walk_math_contents(child, "inline_math")

                # Nested text-mode command — recurse
                elif inner_name in _MATH_TEXT_CMDS:
                    self._walk_text_arg(child)

                elif inner_name in _ALWAYS_SKIP:
                    pass

                elif inner_name in self._cmd_table:
                    action = self._cmd_table[inner_name]
                    if action.startswith("text:"):
                        self._push_text(action[5:])
                    elif action in ("skip", "skip_args"):
                        pass
                    elif action.startswith("arg:"):
                        self._walk_text_arg(child)
                    elif action.startswith("marker:"):
                        self._push_text(action[7:])
                    else:
                        self._walk_text_arg(child)

                else:
                    # Unknown nested command — recurse into its children
                    self._walk_text_arg(child)

    # ------------------------------------------------------------------ language switching

    def _resolve_lang(self, name: str) -> str:
        return self._lang_map.get(name.strip().lower(), self.language)

    def _do_selectlanguage(self, node: TexNode) -> None:
        args = list(node.args)
        if args:
            lang_name = _clean_arg(str(args[0]))
            self._lang_stack = [self._resolve_lang(lang_name)]

    def _do_foreignlanguage(self, node: TexNode) -> None:
        args = list(node.args)
        if len(args) >= 2:
            lang_name = _clean_arg(str(args[0]))
            bcp47 = self._resolve_lang(lang_name)
            old_lang = self.language
            self._lang_stack.append(bcp47)
            # The second argument is the text content — walk it
            text_src = _clean_arg(str(args[1]))
            self._walk_contents(TexSoup(text_src))
            self._lang_stack.pop()

    def _do_otherlanguage(self, node: TexNode) -> None:
        args = list(node.args)
        if args:
            lang_name = _clean_arg(str(args[0]))
            bcp47 = self._resolve_lang(lang_name)
            self._lang_stack.append(bcp47)
            self._push_text("\n\n")
            self._walk_contents(node)
            self._push_text("\n\n")
            self._lang_stack.pop()

    def _do_textlang(self, node: TexNode, lang_suffix: str) -> None:
        bcp47 = self._lang_map[lang_suffix]
        self._lang_stack.append(bcp47)
        self._walk_contents(node)
        self._lang_stack.pop()

    # ------------------------------------------------------------------ action interpreter

    def _apply_env_action(self, node: TexNode, action: str) -> None:
        if action == "skip":
            return
        if action in ("body", "recurse"):
            self._walk_contents(node)
        elif action == "body+para":
            self._push_text("\n\n")
            self._walk_contents(node)
            self._push_text("\n\n")
        elif action == "display_math":
            self._walk_math_contents(node, "display_math")
        elif action == "inline_math":
            self._walk_math_contents(node, "inline_math")
        elif action.startswith("marker:"):
            self._push_text(action[7:])
        else:
            self._walk_contents(node)

    def _apply_cmd_action(self, node: TexNode, action: str) -> None:
        if action in ("skip", "skip_args"):
            return
        if action == "recurse":
            self._walk_contents(node)
        elif action.startswith("arg:"):
            # arg:N — recurse into the Nth brace argument (0-indexed)
            idx = int(action[4:])
            args = list(node.args)
            if idx < len(args):
                self._walk_contents(TexSoup(str(args[idx]).strip("{}")))
        elif action == "last":
            # last — skip all arguments except the final brace argument.
            # Useful for commands like \textcolor{red}{text} (keep "text")
            # or \nomenclaturepr{a}{b}{the actual content} (keep last).
            args = [a for a in node.args if str(a).startswith("{")]
            if args:
                self._walk_contents(TexSoup(str(args[-1]).strip("{}")))
        elif action.startswith("skip:"):
            # skip:N — skip the first N brace arguments, recurse into the rest.
            # e.g. skip:1 on \cmd{skip-this}{keep-this} keeps "keep-this".
            n_skip = int(action[5:])
            args = [a for a in node.args if str(a).startswith("{")]
            for arg in args[n_skip:]:
                self._walk_contents(TexSoup(str(arg).strip("{}")))
        elif action == "space":
            self._push_text(" ")
        elif action == "newline":
            self._push_text("\n")
        elif action == "para":
            self._push_text("\n\n")
        elif action.startswith("text:"):
            self._push_text(action[5:])
        elif action.startswith("marker:"):
            self._push_text(action[7:])
        elif action == "inline_math":
            self._walk_math_contents(node, "inline_math")
        elif action == "display_math":
            self._walk_math_contents(node, "display_math")
        else:
            self._walk_contents(node)

    # ------------------------------------------------------------------ helpers

    def _walk_contents(self, node) -> None:
        """Walk all children of *node*."""
        try:
            children = list(node.contents)
        except Exception as exc:
            name = getattr(node, "name", None) or repr(node)[:40]
            self.crashed_nodes.append(
                f"{name}.contents: {type(exc).__name__}: {exc}"
            )
            return
        for child in children:
            self._walk_node(child)

    def _push_text(self, s: str) -> None:
        if not s:
            return
        if (self.fragments
                and self.fragments[-1].kind == "text"
                and self.fragments[-1].language == self.language):
            self.fragments[-1].content += s
        else:
            self._append(TextFragment(
                kind="text", content=s,
                language=self.language, context=self._context,
            ))

    def _append(self, frag: TextFragment) -> None:
        self.fragments.append(frag)


# ===========================================================================
# Commands and environments that are always skipped regardless of table
# ===========================================================================

_ALWAYS_SKIP: frozenset[str] = frozenset({
    # Preamble
    "documentclass", "usepackage", "RequirePackage",
    # Macro definitions (already expanded in Pass 0)
    "newcommand", "renewcommand", "providecommand",
    "newenvironment", "renewenvironment",
    "newtheorem", "theoremstyle",
    "def", "let", "edef", "gdef",
    # Math internals
    "XMath", "XMDual", "XMTok",
    # Babel/Polyglossia preamble (not switches)
    "babelprovide", "setmainlanguage", "setotherlanguage",
    "setotherlanguages",
    # Misc preamble
    "geometry", "pagestyle", "thispagestyle", "pagenumbering",
    "setcounter", "addtocounter", "newcounter",
    "setlength", "addtolength", "linespread", "fontsize",
    "bibliographystyle", "makeindex", "makeatletter", "makeatother",
})


# ===========================================================================
# Dispatch tables  (identical to tex_extract.py)
# ===========================================================================

COMMAND_TABLE: dict[str, str] = {

    # ---- document structure -----------------------------------------------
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
    "vspace":           "skip_args",
    "hspace":           "skip_args",
    "vfill":            "skip",
    "hfill":            "skip",
    "item":             "newline",

    # ---- font / formatting ------------------------------------------------
    "textbf":           "arg:0",
    "textit":           "arg:0",
    "texttt":           "arg:0",
    "textrm":           "arg:0",
    "textsf":           "arg:0",
    "textsc":           "arg:0",
    "textsl":           "arg:0",
    "textup":           "arg:0",
    "textmd":           "arg:0",
    "emph":             "arg:0",
    "underline":        "arg:0",
    "overline":         "arg:0",
    "mbox":             "arg:0",
    "makebox":          "arg:0",
    "raisebox":         "arg:2",
    "rotatebox":        "arg:1",
    "scalebox":         "arg:1",
    "textcolor":        "last",    # \textcolor{colour}{text} → text
    "colorbox":         "last",    # \colorbox{colour}{text}  → text
    "fcolorbox":        "skip:2",  # \fcolorbox{fc}{bc}{text} → text
    "mathcolor":        "last",
    "color":            "skip",    # \color{red} declaration — skip
    "fbox":             "arg:0",
    "framebox":         "arg:0",
    "parbox":           "arg:1",

    # ---- font size / family declarations (no argument) -------------------
    "tiny":             "skip",  "scriptsize":   "skip",
    "footnotesize":     "skip",  "small":        "skip",
    "normalsize":       "skip",  "large":        "skip",
    "Large":            "skip",  "LARGE":        "skip",
    "huge":             "skip",  "Huge":         "skip",
    "bfseries":         "skip",  "mdseries":     "skip",
    "rmfamily":         "skip",  "sffamily":     "skip",
    "ttfamily":         "skip",  "itshape":      "skip",
    "slshape":          "skip",  "upshape":      "skip",
    "scshape":          "skip",  "normalfont":   "skip",

    # ---- references and labels -------------------------------------------
    "label":            "skip",
    "ref":              "marker:[REF]",
    "eqref":            "marker:[EQ]",
    "pageref":          "marker:[PAGE]",
    "cite":             "marker:[CITE]",
    "citet":            "marker:[CITE]",
    "citep":            "marker:[CITE]",
    "textcite":         "marker:[CITE]",
    "parencite":        "marker:[CITE]",
    "autocite":         "marker:[CITE]",
    "footcite":         "marker:[CITE]",
    "fullcite":         "marker:[CITE]",
    "citeauthor":       "marker:[CITE]",
    "citeyear":         "marker:[CITE]",
    "citetitle":        "marker:[CITE]",
    "nocite":           "skip_args",
    "citealt":          "marker:[CITE]",
    "citealp":          "marker:[CITE]",
    "citeauthor":       "marker:[CITE]",
    "citeyear":         "marker:[CITE]",
    "cref":             "marker:[REF]",
    "Cref":             "marker:[REF]",
    "vref":             "marker:[REF]",
    "autoref":          "marker:[REF]",
    "footnotemark":     "marker:[FN]",
    "footnote":         "arg:0",
    "index":            "skip",
    "glossary":         "skip",

    # ---- cross-document --------------------------------------------------
    "input":            "skip",
    "include":          "skip",
    "includeonly":      "skip",
    "bibliography":     "skip",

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

    # ---- accented characters ---------------------------------------------
    "`":    "arg:0",  "'":  "arg:0",  "^":  "arg:0",
    '"':    "arg:0",  "=":  "arg:0",  ".":  "arg:0",
    "u":    "arg:0",  "v":  "arg:0",  "H":  "arg:0",
    "t":    "arg:0",  "c":  "arg:0",  "d":  "arg:0",
    "b":    "arg:0",  "r":  "arg:0",  "k":  "arg:0",
    "l":    "text:\u0142",  "L":  "text:\u0141",
    "o":    "text:\u00f8",  "O":  "text:\u00d8",
    "ae":   "text:\u00e6",  "AE": "text:\u00c6",
    "oe":   "text:\u0153",  "OE": "text:\u0152",
    "aa":   "text:\u00e5",  "AA": "text:\u00c5",
    "ss":   "text:\u00df",
    "i":    "text:\u0131",  "j":  "text:\u0237",

    # ---- theorem infrastructure ------------------------------------------
    "qed":              "skip",
    "qedsymbol":        "skip",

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

    # ---- math-mode font commands (skip — content in math mode already) ---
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
    "printbibliography":"skip",
    "today":            "marker:[DATE]",
    "date":             "skip",
    "author":           "skip",
    "title":            "skip",
    "thanks":           "skip",
    "and":              "text: and ",
    "protect":          "skip",
    "relax":            "skip",
    "ignorespaces":     "skip",
    "expandafter":      "skip",
    "phantom":          "skip",
}


ENVIRONMENT_TABLE: dict[str, str] = {

    # ---- document body ---------------------------------------------------
    "document":         "body",

    # ---- standard text environments -------------------------------------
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

    # ---- math environments (handled via _DISPLAY_MATH_NAMES) ------------
    # Listed here too so the table is complete for --dump-tables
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

    # ---- floats ----------------------------------------------------------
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

    # ---- Babel/Polyglossia language environments (handled in walker) ----
    "otherlanguage":    "body",
    "otherlanguage*":   "body",

    # ---- Beamer ----------------------------------------------------------
    "frame":            "body",
    "block":            "body+para",
    "alertblock":       "body+para",
    "exampleblock":     "body+para",
    "columns":          "body",
    "column":           "body",

    # ---- miscellaneous ---------------------------------------------------
    "titlepage":        "skip",
    "thebibliography":  "skip",
    "theindex":         "skip",
    "filecontents":     "skip",
    "filecontents*":    "skip",
    "tikzpicture":      "skip",
    "pgfpicture":       "skip",
    "picture":          "skip",
    "scope":            "skip",
    "sloppypar":        "body",
    "spacing":          "body",
    "singlespace":      "body",
    "doublespace":      "body",
}


# ===========================================================================
# Language chunker  (from tex_extract.py — runs BEFORE TexSoup)
# ===========================================================================
# All six language-switching constructs are detected by regex on the raw
# source and split into (bcp47, snippet) pairs.  Each snippet is then
# parsed independently by TexSoup so that multi-argument commands like
#   \foreignlanguage{latin}{quantitas in quam...}
# are never seen by TexSoup — they have already been consumed by the chunker.

_RE_SELECT        = re.compile(r"\\selectlanguage\s*\{([^}]+)\}",               re.I)
_RE_OTHERLANG_BGN = re.compile(r"\\begin\s*\{otherlanguage\*?\}\s*\{([^}]+)\}", re.I)
_RE_OTHERLANG_END = re.compile(r"\\end\s*\{otherlanguage\*?\}",                  re.I)
_RE_FOREIGN       = re.compile(r"\\foreignlanguage\s*\{([^}]+)\}\s*\{",         re.I)
_RE_ENV_BEGIN     = re.compile(r"\\begin\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",       re.I)
_RE_ENV_END       = re.compile(r"\\end\s*\{([a-zA-Z][a-zA-Z0-9\-]*)\}",         re.I)
_RE_INLINE_LANG   = re.compile(r"\\text([a-zA-Z]+)\s*\{",                        re.I)


def chunk_by_language(
    src:             str,
    babel_map:       dict[str, str],
    polyglossia_map: dict[str, str],
    default_lang:    str,
) -> list[tuple[str, str]]:
    """
    Split *src* into (bcp47_tag, tex_snippet) pairs by scanning for all
    six language-switching constructs.  The snippets contain no language
    commands — they have been consumed by this function.
    """
    combined: dict[str, str] = {**polyglossia_map, **babel_map}
    chunks:   list[tuple[str, str]] = []
    lang_stack:      list[str] = [default_lang]
    otherlang_depth: int       = 0
    buf = ""
    i   = 0
    n   = len(src)

    def flush() -> None:
        nonlocal buf
        if buf.strip():
            # Ensure each chunk ends with a newline so that when TexSoup
            # parses consecutive chunks the last word of one chunk and the
            # first word of the next are not joined into a single token.
            text = buf if buf.endswith("\n") else buf + "\n"
            chunks.append((lang_stack[-1], text))
        buf = ""

    def resolve(name: str) -> str:
        return combined.get(name.strip().lower(), lang_stack[-1])

    while i < n:
        m = _RE_SELECT.match(src, i)
        if m:
            flush(); lang_stack = [resolve(m.group(1))]; i = m.end(); continue

        m = _RE_OTHERLANG_BGN.match(src, i)
        if m:
            flush(); lang_stack.append(resolve(m.group(1)))
            otherlang_depth += 1; i = m.end(); continue

        m = _RE_OTHERLANG_END.match(src, i)
        if m:
            flush()
            if otherlang_depth > 0:
                otherlang_depth -= 1
                if len(lang_stack) > 1:
                    lang_stack.pop()
            i = m.end(); continue

        m = _RE_FOREIGN.match(src, i)
        if m:
            bcp47     = resolve(m.group(1))
            open_pos  = m.end() - 1
            close_pos = _balanced_brace_end(src, open_pos)
            if close_pos != -1:
                flush()
                inline_text = src[open_pos + 1 : close_pos]
                if not inline_text.endswith("\n"):
                    inline_text += "\n"
                chunks.append((bcp47, inline_text))
                i = close_pos + 1; continue
            buf += src[i]; i += 1; continue

        m = _RE_ENV_BEGIN.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush(); lang_stack.append(combined[env]); i = m.end(); continue
            buf += src[i]; i += 1; continue

        m = _RE_ENV_END.match(src, i)
        if m:
            env = m.group(1).strip().lower()
            if env in combined:
                flush()
                if len(lang_stack) > 1:
                    lang_stack.pop()
                i = m.end(); continue
            buf += src[i]; i += 1; continue

        m = _RE_INLINE_LANG.match(src, i)
        if m:
            lang_suffix = m.group(1).lower()
            if lang_suffix in combined:
                open_pos  = m.end() - 1
                close_pos = _balanced_brace_end(src, open_pos)
                if close_pos != -1:
                    flush()
                    inline_text = src[open_pos + 1 : close_pos]
                    if not inline_text.endswith("\n"):
                        inline_text += "\n"
                    chunks.append((combined[lang_suffix], inline_text))
                    i = close_pos + 1; continue
            buf += src[i]; i += 1; continue

        buf += src[i]
        i += 1

    flush()
    return chunks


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
    unknown_cmd:     str        = "args",
    unknown_env:     str        = "body",
    show_unknown:    bool       = False,
    latexpand_bin:   str | None = None,
    latexpand_opts:  list[str]  | None = None,
) -> tuple[ExtractedDocument, list[str], list[str], list[str]]:
    """
    Full pipeline:
      Pre-pass 0  latexpand (if available)
                  Expands all input/include files into one source and
                  strips comments more reliably than the Python fallback.
                  Falls back to reading the file directly + strip_comments()
                  if latexpand is not installed.
      Pre-pass 1  normalise_math_delimiters -- \\(...\\) -> $...$
      Pre-pass 2  strip_comments()  (fallback only; skipped if latexpand ran)
      Pre-pass 3  strip_todo()
      Pre-pass 4  decommand()  -- commands TexSoup cannot parse
      Pass 0      Collect newcommand definitions, strip preamble, expand macros
      Pass 1      Language chunker (regex pre-pass -- runs BEFORE TexSoup)
      Pass 2+3    TexSoup parse + TreeWalker, one per language chunk
    """
    # Pre-pass 0 — latexpand
    used_latexpand = False
    if latexpand_bin:
        lx = find_latexpand(latexpand_bin)
    else:
        lx = find_latexpand()

    if lx:
        print(f"  Running latexpand ({lx})...", flush=True)
        expanded = run_latexpand(tex_path, lx, latexpand_opts)
        if expanded is not None:
            src = expanded
            used_latexpand = True
            print(f"  latexpand OK: {len(src):,} chars, comments stripped, "
                  f"\\\\input/\\\\include expanded.", flush=True)
        else:
            print("  latexpand failed — reading file directly.", flush=True)
            src = tex_path.read_text(encoding="utf-8")
    else:
        print("  latexpand not found — reading file directly "
              "(\\\\input/\\\\include not followed).", flush=True)
        src = tex_path.read_text(encoding="utf-8")

    # Pre-pass 1 — normalise math delimiters (always)
    src = normalise_math_delimiters(src)

    # Pre-pass 2 — strip comments (only if latexpand did not already do it)
    if not used_latexpand:
        src = strip_comments(src)

    # Pre-pass 3+4 — strip \todo{} and decommand
    src = strip_todo(src)
    src = decommand(src)

    # Pass 0 — collect macros from full source, strip preamble, expand in body
    macros = _collect_macros(src)
    n_macros = len(macros)
    if n_macros:
        print(f"  Found {n_macros} \\newcommand definition(s).", flush=True)

    doc_begin = re.search(r"\\begin\s*\{document\}", src, re.I)
    if doc_begin:
        src = src[doc_begin.end():]

    if macros:
        src = _expand_macros(src, macros)
        print(f"  Expanded {n_macros} macro(s) in document body.", flush=True)

    # Pass 1 — language chunker
    lang_map = {**polyglossia_map, **babel_map}
    chunks = chunk_by_language(src, babel_map, polyglossia_map, default_lang)
    if not chunks:
        chunks = [(default_lang, src)]
    print(f"  {len(chunks)} language chunk(s).", flush=True)

    # Pass 2+3 — TexSoup parse + tree walk, one per chunk
    all_fragments:   list[TextFragment] = []
    all_unknown_cmd: list[str]          = []
    all_unknown_env: list[str]          = []
    all_crashed:     list[str]          = []

    for idx, (lang, snippet) in enumerate(chunks, 1):
        # Strip chunks that contain only whitespace and braces — these
        # are orphaned delimiters left by the language chunker splitting
        # inside commands like \emph{\foreignlanguage{latin}{text}}.
        if not re.sub(r"[{}\s]", "", snippet):
            continue
        print(f"  [{idx:3d}/{len(chunks)}]  lang={lang:<12s}  "
              f"{len(snippet):6d} chars", flush=True)
        try:
            soup = TexSoup(snippet, tolerance=1)
        except Exception as exc:
            all_crashed.append(f"TexSoup parse [{lang}]: {type(exc).__name__}: {exc}")
            continue

        walker = TreeWalker(
            default_lang = lang,
            lang_map     = lang_map,
            cmd_table    = cmd_table,
            env_table    = env_table,
            unknown_cmd  = unknown_cmd,
            unknown_env  = unknown_env,
            show_unknown = show_unknown,
        )
        walker.walk(soup)
        all_fragments.extend(walker.fragments)
        all_unknown_cmd.extend(walker.unknown_cmds)
        all_unknown_env.extend(walker.unknown_envs)
        all_crashed.extend(walker.crashed_nodes)

    doc = ExtractedDocument(
        source_file  = str(tex_path),
        default_lang = default_lang,
        fragments    = all_fragments,
    )
    return doc, all_unknown_cmd, all_unknown_env, all_crashed


# ===========================================================================
# Output writers  (identical to tex_extract.py)
# ===========================================================================

def write_outputs(
    doc:     ExtractedDocument,
    stem:    str,
    out_dir: Path,
    fmt:     str,
) -> list[Path]:
    written: list[Path] = []
    for lang in doc.all_languages():
        tag = lang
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
    # Strip residual LaTeX commands that survived as literal text.
    # These appear when TexSoup passes them through as TexText rather than
    # as named TexNodes, or when they appear in raw text outside math mode.

    # ---- Line break: \\ in all its forms -----------------------------------
    # \\[2mm]  \\*  \\*[1ex]  \\  — all become a space.
    # The dimension is optional and may contain digits, letters, and punctuation.
    s = re.sub(r"\\\\(\*)?(\[[^\]]*\])?", " ", s)

    # Bare leftover [dim] after \\ was already stripped — remove it
    s = re.sub(r"^\s*\[[0-9.]+\s*(?:pt|mm|cm|em|ex|in|bp|dd|cc|sp|mu)\]",
               "", s, flags=re.MULTILINE)

    # ---- Backslash at end of line (\ followed by \n or end of string) -----
    s = re.sub(r"\\\s*\n", "\n", s)
    s = re.sub(r"\\\s*$",  "",   s)

    # ---- Tabbing and column-alignment commands ------------------------------
    s = re.sub(r"\\>", " ", s)   # \>  move to next tab stop
    s = re.sub(r"\\<", " ", s)   # \<  (tabulary)
    s = re.sub(r"\\=", " ", s)   # \=  set tab stop / macron accent
    s = re.sub(r"\\`", "",  s)   # \`  grave accent (bare, no argument)
    s = re.sub(r"\\'", "",  s)   # \'  acute accent (bare)
    s = re.sub(r"\\^", "",  s)   # \^  circumflex (bare)
    s = re.sub(r'\\"', "",  s)   # \"  umlaut (bare)
    s = re.sub(r"\\~", " ", s)   # \~  tilde / non-breaking space (bare)

    # ---- Zero-width / negative spacing — remove completely -----------------
    s = re.sub(r"\\!", "",  s)
    s = re.sub(r"\\,", " ", s)
    s = re.sub(r"\\;", " ", s)
    s = re.sub(r"\\:", " ", s)
    s = re.sub(r"\\/", "",  s)
    s = re.sub(r"\\-", "",  s)
    s = re.sub(r"\\(?:negthinspace|negmedspace|negthickspace)(?![a-zA-Z])",
               "", s)

    # ---- Positive spacing — collapse to a single space ---------------------
    s = re.sub(
        r"\\(?:quad|qquad|enspace|enskip|thinspace|medspace|thickspace"
        r"|hspace\*?|vspace\*?|kern|hskip|vskip|mspace|mkern|mskip)"
        r"(?:\s*\{[^}]*\}|\s*[-0-9.]+\s*(?:pt|em|ex|mu|cm|mm|in|bp|dd|cc|sp))?",
        " ", s,
    )

    # ---- Backslash-space: "\ " ---------------------------------------------
    s = re.sub(r"\\ ", " ", s)

    # ---- Phantom / strut commands — remove entirely ------------------------
    s = re.sub(
        r"\\(?:phantom|hphantom|vphantom|mathstrut|strut)"
        r"(?:\s*\{[^}]*\})?",
        "", s,
    )

    # ---- Other common survivors --------------------------------------------
    s = re.sub(r"\\noindent(?![a-zA-Z])", "",    s)
    s = re.sub(r"\\indent(?![a-zA-Z])",   "",    s)
    s = re.sub(r"\\newline(?![a-zA-Z])",  "\n",  s)
    s = re.sub(r"\\par(?![a-zA-Z])",      "\n\n", s)
    s = re.sub(r"\\clearpage(?![a-zA-Z])", "\n\n", s)
    s = re.sub(r"\\newpage(?![a-zA-Z])",  "\n\n", s)
    s = re.sub(r"\\medskip(?![a-zA-Z])",  "\n",  s)
    s = re.sub(r"\\smallskip(?![a-zA-Z])", "\n", s)
    s = re.sub(r"\\bigskip(?![a-zA-Z])",  "\n",  s)

    # ---- Catch-all: lone backslash before any non-letter non-space ---------
    # Handles any remaining \X where X is punctuation or a digit.
    s = re.sub(r"\\([^a-zA-Z\s\\])", r"\1", s)

    # ---- Normalise whitespace ----------------------------------------------
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" +\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def load_table_override(path: Path, base: dict[str, str]) -> dict[str, str]:
    override = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(override, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return {**base, **override}


# ===========================================================================
# CLI
# ===========================================================================

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Extract text, math, and per-language content from a LaTeX file\n"
            "using TexSoup as the parsing engine."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input", nargs="?",
                   help="Input .tex file (omit with --dump-tables)")
    p.add_argument("--output-dir", "-o", default=None)
    p.add_argument("--format", "-f",
                   choices=["plain", "annotated", "json", "all"],
                   default="all")
    p.add_argument("--babel-map",        default=None, metavar="FILE")
    p.add_argument("--polyglossia-map",  default=None, metavar="FILE")
    p.add_argument("--default-lang",     default="en",  metavar="BCP47")
    p.add_argument("--unknown-cmd",
                   choices=["skip", "marker", "args"], default="args")
    p.add_argument("--unknown-env",
                   choices=["skip", "marker", "body"], default="body")
    p.add_argument("--cmd-table",   default=None, metavar="FILE")
    p.add_argument("--env-table",   default=None, metavar="FILE")
    p.add_argument("--dump-tables", action="store_true")
    p.add_argument("--show-unknown", action="store_true")
    p.add_argument(
        "--latexpand-bin", default=None, metavar="PATH",
        help="Path to the latexpand executable "
             "(default: search PATH; skip if not found)",
    )
    p.add_argument(
        "--latexpand-opts", default="", metavar="OPTS",
        help="Extra options passed verbatim to latexpand "
             "(e.g. \"--keep-comments --makeatletter\")",
    )
    p.add_argument(
        "--no-latexpand", action="store_true",
        help="Do not use latexpand even if it is available on PATH",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()

    babel_map = (load_mapping(Path(args.babel_map))
                 if args.babel_map else _default_babel_map())
    poly_map  = (load_mapping(Path(args.polyglossia_map))
                 if args.polyglossia_map else _default_polyglossia_map())

    cmd_table = dict(COMMAND_TABLE)
    env_table = dict(ENVIRONMENT_TABLE)
    if args.cmd_table:
        cmd_table = load_table_override(Path(args.cmd_table), cmd_table)
    if args.env_table:
        env_table = load_table_override(Path(args.env_table), env_table)

    if args.dump_tables:
        print("=== COMMAND_TABLE ===")
        print(json.dumps(cmd_table, indent=2, ensure_ascii=False))
        print("\n=== ENVIRONMENT_TABLE ===")
        print(json.dumps(env_table, indent=2, ensure_ascii=False))
        return

    if not args.input:
        print("ERROR: input file required.", file=sys.stderr)
        sys.exit(1)

    tex_path = Path(args.input).resolve()
    if not tex_path.exists():
        print(f"ERROR: file not found: {tex_path}", file=sys.stderr)
        sys.exit(1)

    out_dir = (Path(args.output_dir).resolve()
               if args.output_dir else tex_path.parent)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Processing {tex_path.name}...", flush=True)
    doc, unknown_cmds, unknown_envs, crashed_nodes = extract(
        tex_path        = tex_path,
        babel_map       = babel_map,
        polyglossia_map = poly_map,
        default_lang    = args.default_lang,
        cmd_table       = cmd_table,
        env_table       = env_table,
        unknown_cmd     = args.unknown_cmd,
        unknown_env     = args.unknown_env,
        show_unknown    = args.show_unknown,
        latexpand_bin   = None if args.no_latexpand else args.latexpand_bin,
        latexpand_opts  = args.latexpand_opts.split() if args.latexpand_opts else [],
    )

    written = write_outputs(doc, tex_path.stem, out_dir, args.format)

    lx_status = "disabled (--no-latexpand)" if args.no_latexpand else \
                (find_latexpand(args.latexpand_bin) or "not found — fallback used")

    langs = doc.all_languages()
    print()
    print("=" * 62)
    print("  Extraction summary")
    print("=" * 62)
    print(f"  Source file       : {tex_path.name}")
    print(f"  latexpand         : {lx_status}")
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
    if crashed_nodes:
        from collections import Counter
        print()
        print("  Nodes that caused exceptions (skipped gracefully):")
        for entry in crashed_nodes[:30]:
            print(f"    {entry}")
        if len(crashed_nodes) > 30:
            print(f"    ... and {len(crashed_nodes) - 30} more")

    if args.show_unknown and (unknown_cmds or unknown_envs):
        from collections import Counter
        print()
        if unknown_cmds:
            print("  Unknown commands (top 20):")
            for name, count in Counter(unknown_cmds).most_common(20):
                print(f"    \\{name:<30s} {count}\u00d7")
        if unknown_envs:
            print("  Unknown environments:")
            for name, count in Counter(unknown_envs).most_common(20):
                print(f"    {name:<32s} {count}\u00d7")
    print()
    print("  Files written:")
    for path in written:
        print(f"    -> {path.name}")
    print("=" * 62)


if __name__ == "__main__":
    main()
