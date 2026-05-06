# `texsoup_extract.py` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements and Installation](#2-requirements-and-installation)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Processing Pipeline](#6-processing-pipeline)
   - 6.1 [Pre-pass 0 — latexpand](#61-pre-pass-0--latexpand)
   - 6.2 [Pre-pass 1 — Math Delimiter Normalisation](#62-pre-pass-1--math-delimiter-normalisation)
   - 6.3 [Pre-pass 2 — Comment Stripping](#63-pre-pass-2--comment-stripping)
   - 6.4 [Pre-pass 3 — Todo Stripping](#64-pre-pass-3--todo-stripping)
   - 6.5 [Pre-pass 4 — decommand](#65-pre-pass-4--decommand)
   - 6.6 [Pass 0 — Macro Expander](#66-pass-0--macro-expander)
   - 6.7 [Pass 1 — Language Chunker](#67-pass-1--language-chunker)
   - 6.8 [Pass 2 — TexSoup Parse](#68-pass-2--texsoup-parse)
   - 6.9 [Pass 3 — Tree Walker](#69-pass-3--tree-walker)
   - 6.10 [Text Inside Math Mode](#610-text-inside-math-mode)
7. [Language Switching](#7-language-switching)
8. [Language Mapping Files](#8-language-mapping-files)
9. [Dispatch Tables](#9-dispatch-tables)
   - 9.1 [Action Reference](#91-action-reference)
   - 9.2 [Built-in Command Table](#92-built-in-command-table)
   - 9.3 [Built-in Environment Table](#93-built-in-environment-table)
10. [Extending the Tables](#10-extending-the-tables)
11. [The decommand Pre-pass](#11-the-decommand-pre-pass)
12. [Unknown Command and Environment Policies](#12-unknown-command-and-environment-policies)
13. [Whitespace and Spacing Command Cleanup](#13-whitespace-and-spacing-command-cleanup)
14. [Data Structures](#14-data-structures)
15. [Using the Tool as a Library](#15-using-the-tool-as-a-library)
16. [Comparison with tex_extract.py](#16-comparison-with-tex_extractpy)
17. [Known Limitations](#17-known-limitations)

---

## 1. Overview

`texsoup_extract.py` reads a LaTeX source file (or a multi-file document through `\input`/`\include`) and produces clean, structured extracts of its content, separated by type and by language:

- **Plain text** per language, with mathematics replaced by placeholders and all LaTeX commands stripped.
- **Mathematics** per language, numbered and labelled as inline or display. Text embedded inside math via `\text{...}`, `\mbox{...}` etc. is extracted out and placed in the text stream; nested math inside those text commands is itself correctly classified as math.
- **Annotated text** per language, where each math expression is replaced by a labelled marker that also carries the original LaTeX source.
- **Structured JSON** covering the complete document across all languages and fragment types.

The tool uses [TexSoup](https://texsoup.alvinwan.com/) as its parsing engine. TexSoup is a fault-tolerant Python parser that successfully parsed 50/50 arXiv papers in benchmarks where plasTeX managed 11/50 and LaTeXML 29/50 under the same timeout constraint. It requires no external programs beyond Python and TexSoup itself.

---

## 2. Requirements and Installation

### Runtime dependencies

| Dependency | Version | Notes |
|---|---|---|
| Python | ≥ 3.10 | Uses `str \| None` union syntax |
| TexSoup | ≥ 0.3 | `pip install TexSoup` |

### Optional dependency

| Dependency | Notes |
|---|---|
| `latexpand` | Distributed with TeX Live. Enables multi-file document support and more reliable comment stripping. If not available the tool falls back gracefully. |

### Installation

```bash
# Create and activate a virtual environment
python3 -m venv ~/venvs/latex
source ~/venvs/latex/bin/activate

# Install TexSoup
pip install TexSoup

# Verify latexpand is available (comes with TeX Live)
which latexpand
```

---

## 3. Quick Start

### Single-file document

```bash
python3 texsoup_extract.py paper.tex
```

### Multi-file document (thesis, book)

```bash
# latexpand is found automatically if on PATH
python3 texsoup_extract.py main.tex --output-dir ./extracted
```

### Multilingual document with BCP-47 mapping files

```bash
python3 texsoup_extract.py paper.tex \
    --babel-map       BCP-47_Babel_mapping \
    --polyglossia-map BCP-47_Polyglossia_mapping \
    --default-lang    en \
    --output-dir      ./out
```

### Discover unknown commands

```bash
python3 texsoup_extract.py paper.tex --show-unknown
```

### Add custom command handling

```bash
python3 texsoup_extract.py paper.tex \
    --cmd-table my_commands.json \
    --env-table my_environments.json
```

### Inspect the built-in dispatch tables

```bash
python3 texsoup_extract.py --dump-tables | less
```

---

## 4. Command-Line Reference

```
python3 texsoup_extract.py [INPUT] [OPTIONS]
```

### Positional argument

| Argument | Description |
|---|---|
| `INPUT` | Path to the `.tex` file to process. May be omitted with `--dump-tables`. |

### Options

| Option | Short | Default | Description |
|---|---|---|---|
| `--output-dir DIR` | `-o` | Same directory as `INPUT` | Directory for all output files. Created if it does not exist. |
| `--format MODE` | `-f` | `all` | Output format: `plain`, `annotated`, `json`, or `all`. |
| `--babel-map FILE` | | Built-in table | Babel language → BCP-47 mapping file. |
| `--polyglossia-map FILE` | | Built-in table | Polyglossia language → BCP-47 mapping file. |
| `--default-lang BCP47` | | `en` | BCP-47 tag for the document's base language. |
| `--unknown-cmd POLICY` | | `args` | Policy for unrecognised commands: `skip`, `marker`, or `args`. |
| `--unknown-env POLICY` | | `body` | Policy for unrecognised environments: `skip`, `marker`, or `body`. |
| `--cmd-table FILE` | | | JSON file to add or override `COMMAND_TABLE` entries. |
| `--env-table FILE` | | | JSON file to add or override `ENVIRONMENT_TABLE` entries. |
| `--dump-tables` | | | Print both dispatch tables as JSON and exit. |
| `--show-unknown` | | | At the end of processing, print all unrecognised commands and environments. Crashed nodes are always shown. |
| `--latexpand-bin PATH` | | Search `PATH` | Explicit path to the `latexpand` executable. |
| `--latexpand-opts OPTS` | | | Extra options passed verbatim to `latexpand` (e.g. `"--makeatletter"`). |
| `--no-latexpand` | | | Disable `latexpand` even if it is available on `PATH`. |

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the base name of the input file (without `.tex`) and `TAG` is the BCP-47 language tag. BCP-47 hyphens are preserved literally: `paper.pt-BR.txt`, `paper.en-GB.txt`. A file is only written if it would be non-empty.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Inline math replaced by ` [...] `. Display math replaced by `[... display math ...]` on its own line. Text extracted from `\text{...}`, `\footnote{...}` etc. is included in the prose. |
| `STEM.TAG.math.txt` | All math expressions for that language, numbered sequentially. Inline expressions appear as `[inline N]  $  source  $`. Display expressions appear as `[display N]` followed by `\[ source \]`. |

### `--format annotated`

| File | Contents |
|---|---|
| `STEM.TAG.annotated.txt` | Prose with each math expression replaced by `[INLINE_MATH_N: source]` or `[DISPLAY_MATH_N: source]`. The original LaTeX source is preserved verbatim inside the marker. |

### `--format json`

| File | Contents |
|---|---|
| `STEM.extracted.json` | Single file covering all languages. See JSON schema below. |

### `--format all` (default)

Produces all of the above.

### JSON schema

```jsonc
{
  "source":           "/absolute/path/to/paper.tex",
  "default_language": "en",
  "languages_found":  ["en", "fr", "pt"],
  "fragments": [
    {
      "kind":     "text",        // "text" | "inline_math" | "display_math"
      "language": "en",          // BCP-47 tag
      "content":  "Let ",        // plain prose, or verbatim LaTeX math source
      "context":  "paragraph"    // "body" | "paragraph" | "heading-N"
    }
    // ...
  ],
  "summary": {
    "en": { "text_fragments": 12, "inline_math": 8, "display_math": 3 },
    "fr": { "text_fragments": 6,  "inline_math": 4, "display_math": 1 }
  }
}
```

---

## 6. Processing Pipeline

The tool processes each document in a sequence of passes. The diagram below shows the flow from raw `.tex` source to output files.

```
 Raw .tex file (possibly multi-file with \input / \include)
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pre-pass 0 — latexpand  (if available)
        │  Expands \input / \include, strips % comments.
        │  Falls back to reading the file directly if unavailable.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pre-pass 1 — normalise_math_delimiters
        │  \(...\) → $...$   (before anything else sees the source)
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pre-pass 2 — strip_comments  (fallback only)
        │  Strips % ... end-of-line when latexpand was not used.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pre-pass 3 — strip_todo
        │  Removes \todo{...}, \fixme{...}, \missingfigure{...} etc.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pre-pass 4 — decommand
        │  Handles commands whose complex arguments cause TexSoup to
        │  crash: \footnote, \textcite, \nomenclaturesol, etc.
        │  Uses a balanced-brace scanner immune to commas/parens.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pass 0 — Macro expander
        │  Collects \newcommand definitions from the full source,
        │  strips the preamble, expands macros in the body only.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pass 1 — Language chunker
        │  Regex scan splits the source into (bcp47, snippet) pairs.
        │  All six language-switching constructs are consumed here
        │  so TexSoup never sees them.
        │ ─────────────────────────────────────────────────────────
        │
        │  For each (bcp47, snippet) pair:
        ▼ ─────────────────────────────────────────────────────────
        │  Pass 2 — TexSoup parse
        │  TexSoup(snippet, tolerance=1) produces a parse tree.
        │ ─────────────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────────────
        │  Pass 3 — Tree walker
        │  Visits every node; dispatches via COMMAND_TABLE /
        │  ENVIRONMENT_TABLE; emits TextFragment objects.
        │  _normalise_whitespace() cleans the assembled text.
        │ ─────────────────────────────────────────────────────────
        │
        ▼
  ExtractedDocument
  → STEM.TAG.txt          plain text per language
  → STEM.TAG.math.txt     math per language
  → STEM.TAG.annotated.txt
  → STEM.extracted.json
```

### 6.1 Pre-pass 0 — latexpand

`latexpand` is a Perl script distributed with TeX Live. When available it is run as the very first step:

```bash
latexpand [--options] input.tex
```

It recursively reads every file referenced by `\input`, `\include`, `\subfile` etc. and concatenates them into a single source string. It also strips all `%` comments — more reliably than the Python fallback because it correctly handles `%` inside `\url{...}` and other edge cases.

If `latexpand` is not installed or returns an error, the tool falls back to reading the input file directly and using the Python `strip_comments()` function. The summary line in the output shows which path was taken.

**Known limitation:** `latexpand` does not protect `\begin{verbatim}...\end{verbatim}` environments. Any `\input` inside a verbatim block would be incorrectly expanded, and comments inside verbatim are incorrectly stripped. Use `--latexpand-opts "--keep-comments"` if this is a concern.

### 6.2 Pre-pass 1 — Math Delimiter Normalisation

Before anything else, `\(...\)` is converted to `$...$` throughout the source:

```python
src = re.sub(r"\\\(", "$", src)
src = re.sub(r"\\\)", "$", src)
```

This runs before `strip_comments` so that any `\(` or `\)` inside a comment is consumed by the comment stripper and does not corrupt later processing. `\[...\]` is left unchanged because TexSoup already recognises it as `name='displaymath'`.

### 6.3 Pre-pass 2 — Comment Stripping

Used only when `latexpand` was not run. The Python `strip_comments()` function scans character-by-character: a `%` that is not preceded by a `\` starts a comment that extends to (but does not include) the next newline. Comment lines become empty lines rather than being removed entirely, so line structure is preserved.

### 6.4 Pre-pass 3 — Todo Stripping

`strip_todo()` removes annotation commands and their brace-delimited arguments using the balanced-brace scanner:

| Command removed |
|---|
| `\todo{...}` |
| `\TODO{...}` |
| `\fixme{...}` |
| `\FIXME{...}` |
| `\missingfigure{...}` |
| `\listoftodos` |

To add further annotation commands, edit the `_TODO_CMDS` frozenset in the source.

### 6.5 Pre-pass 4 — decommand

`decommand()` handles commands that TexSoup cannot parse because their arguments contain commas, parentheses, nested braces, or other characters that confuse TexSoup's argument tokeniser. It uses the balanced-brace scanner, which is immune to these issues.

Four policies are applied to the mandatory brace arguments:

| Policy | Effect | Example |
|---|---|---|
| `keep` | Strip command; emit first brace argument as text | `\footnote{text}` → `text` |
| `drop` | Strip command and all arguments; emit nothing | `\textcite{Smith2020}` → `` |
| `last` | Strip command; emit last brace argument as text | `\textcolor{red}{text}` → `text` |
| `skip_n` | Strip command and first N brace args; emit the rest | `\nomenclaturesol[opt]{sym}{text}` → `text` (skip_n=1) |

See [Section 11](#11-the-decommand-pre-pass) for the full lists and instructions for adding commands.

### 6.6 Pass 0 — Macro Expander

The macro expander collects all `\newcommand`, `\renewcommand`, and `\providecommand` definitions from the full source (including the preamble), then strips the preamble (`\begin{document}` and everything before it), then expands the macro definitions in the document body only.

Expanding in the body only — rather than the full source — prevents the macro names inside `\newcommand{\name}{body}` from being corrupted by self-expansion.

**Supported definition forms:**

```latex
\newcommand{\name}{replacement}
\newcommand{\name}[N]{replacement with #1 … #N}
\newcommand*{\name}{replacement}
\renewcommand{\name}[N]{replacement}
\providecommand{\name}{replacement}
```

Expansion proceeds for up to `MAX_EXPANSION_DEPTH = 10` rounds to handle macros that call other macros. Macros whose replacement body contains `\begin` or `\end` are skipped to avoid corrupting environment structure.

### 6.7 Pass 1 — Language Chunker

The language chunker scans the document body character-by-character and splits it into `(bcp47_tag, tex_snippet)` pairs. All six standard language-switching constructs are recognised. Crucially, this pass runs **before** TexSoup — so commands like `\foreignlanguage{latin}{quantitas in quam...}` (whose comma-containing content causes TexSoup to crash) are consumed here and never reach the parser.

Each snippet ends with a `\n` to prevent the last word of one snippet from being joined to the first word of the next when TexSoup tokenises them.

Snippets that contain only whitespace and brace characters (orphaned delimiters left when `\emph{\foreignlanguage{...}{text}}` is split) are filtered out and not passed to TexSoup.

### 6.8 Pass 2 — TexSoup Parse

Each `(bcp47, snippet)` pair is parsed independently:

```python
soup = TexSoup(snippet, tolerance=1)
```

The `tolerance=1` flag activates TexSoup's fault-tolerant mode, which allows it to continue parsing after encountering malformed input rather than raising an exception. This is the mode that achieved the 50/50 arXiv benchmark result.

If TexSoup raises an exception despite `tolerance=1`, the snippet is skipped and the error is logged to `crashed_nodes`.

### 6.9 Pass 3 — Tree Walker

The `TreeWalker` visits every node in the TexSoup parse tree. At each node it checks (in order):

1. `TexText` (plain text) — emit as a text fragment.
2. `TexNode` with `name='$'` or `'$$'` — enter math walking mode.
3. `TexNode` with `name='displaymath'` or a named math environment — enter display math walking mode.
4. Language-switching commands — update the language stack.
5. Heading commands (`\section` etc.) — update structural context.
6. Nodes in `ENVIRONMENT_TABLE` — apply the table action.
7. Nodes in `COMMAND_TABLE` — apply the table action.
8. Nodes in `_ALWAYS_SKIP` — discard.
9. Unknown nodes — apply the `--unknown-cmd` or `--unknown-env` policy.

The final `_normalise_whitespace()` function is applied to all assembled text strings in every output method. It strips residual LaTeX spacing commands that survive as literal text (see [Section 13](#13-whitespace-and-spacing-command-cleanup)).

### 6.10 Text Inside Math Mode

When the walker enters math mode it does not simply capture the content verbatim. Instead `_walk_math_contents()` iterates the node's `.contents` list. When it finds a node whose `name` is in `_MATH_TEXT_CMDS` (e.g. `\text`, `\mbox`, `\emph`), it:

1. Flushes the accumulated math source as a math fragment.
2. Calls `_walk_text_arg()` on the text-mode node.
3. Resumes accumulating math.

`_walk_text_arg()` is itself recursive: if it encounters a `$...$` node inside a `\text{...}` argument, it calls `_walk_math_contents()` on it. This handles arbitrarily deep nesting:

```latex
\begin{align*}
  f(c) \leq \frac{1}{b-a} \int f(y)\,dy
  \qquad \text{because $c$ is in the middle of $(a,b)$}
\end{align*}
```

produces: `display_math: f(c) \leq ...` · `text: because` · `inline_math: c` · `text: is in the middle of` · `inline_math: (a,b)`.

---

## 7. Language Switching

The language chunker recognises all six standard constructs. They are checked in the order listed, ensuring that Babel-specific multi-argument forms are detected before the generic environment pattern.

### Construct 1 — Declarative switch (both packages)

```latex
\selectlanguage{portuguese}
Este texto está em português.
\selectlanguage{english}
Now back to English.
```

Resets the entire language stack to a single entry.

### Construct 2 — Environment switch, Babel style

```latex
\begin{otherlanguage}{portuguese}
Este é um parágrafo longo em português.
\end{otherlanguage}
```

The starred form `\begin{otherlanguage*}{...}` is treated identically. Pushes at `\begin`, pops at `\end`. Nesting is supported.

### Construct 3 — Inline switch, Babel style

```latex
\foreignlanguage{portuguese}{algumas palavras em português}
```

The two brace arguments are read by the balanced-brace scanner, so commas and special characters inside the text argument do not cause problems.

### Construct 4 — Environment switch, Polyglossia style

```latex
\begin{french}
Ceci est un paragraphe en français.
\end{french}
```

### Construct 5 — Inline switch, Polyglossia style

```latex
\textgerman{ein kurzer Text auf Deutsch}
```

### Construct 6 — Nested: `\emph{\foreignlanguage{...}{text}}`

When a language switch is nested inside a formatting command, the chunker splits at the `\foreignlanguage`. The surrounding `\emph{` becomes a short English snippet and the closing `}` becomes a brace-only snippet that is filtered out. The formatting is lost but the text is correctly attributed.

### Summary table

| Construct | Package | Language location |
|---|---|---|
| `\selectlanguage{lang}` | Both | First argument |
| `\begin{otherlanguage}{lang}` | Babel | Second argument |
| `\begin{otherlanguage*}{lang}` | Babel | Second argument |
| `\foreignlanguage{lang}{text}` | Babel | First argument |
| `\begin{lang}` / `\end{lang}` | Polyglossia | Environment name |
| `\textlang{text}` | Polyglossia | Command name suffix |

---

## 8. Language Mapping Files

LaTeX language names (e.g. `portuguese`, `ngerman`) are resolved to BCP-47 tags (e.g. `pt`, `de`) via mapping files. Separate files are accepted for Babel and Polyglossia.

### File format

Plain text, two whitespace-separated columns, one entry per line. Lines starting with `#` and blank lines are ignored:

```
portuguese   pt
brazilian    pt-BR
ngerman      de
french       fr
# This is a comment
english      en
```

### Conflict resolution

When both `--babel-map` and `--polyglossia-map` are supplied:

```python
combined = {**polyglossia_map, **babel_map}   # Babel wins on conflict
```

### Built-in fallback table (27 languages)

| LaTeX name | BCP-47 | LaTeX name | BCP-47 |
|---|---|---|---|
| `english` | `en` | `american` | `en-US` |
| `british` | `en-GB` | `french` | `fr` |
| `german` | `de` | `spanish` | `es` |
| `portuguese` | `pt` | `brazilian` | `pt-BR` |
| `italian` | `it` | `dutch` | `nl` |
| `russian` | `ru` | `polish` | `pl` |
| `greek` | `el` | `latin` | `la` |
| `catalan` | `ca` | `swedish` | `sv` |
| `danish` | `da` | `finnish` | `fi` |
| `norwegian` | `no` | `czech` | `cs` |
| `slovak` | `sk` | `hungarian` | `hu` |
| `romanian` | `ro` | `turkish` | `tr` |
| `arabic` | `ar` | `hebrew` | `he` |
| `chinese` | `zh` | `japanese` | `ja` |
| `korean` | `ko` | | |

---

## 9. Dispatch Tables

Every LaTeX command and environment has an explicit entry in `COMMAND_TABLE` or `ENVIRONMENT_TABLE` mapping its name to an action string. Nodes not in the tables fall through to the unknown-node policy.

### 9.1 Action Reference

#### For commands

| Action | Effect |
|---|---|
| `skip` / `skip_args` | Remove command; consume no arguments |
| `recurse` | Remove command wrapper; walk all children |
| `arg:0` `arg:1` `arg:2` … | Walk only the Nth brace argument (0-indexed) |
| `last` | Walk only the last brace argument |
| `skip:1` `skip:2` … | Skip first N brace arguments; walk the rest |
| `text:LITERAL` | Emit the literal string; consume no argument |
| `marker:TEXT` | Emit `[TEXT]` as a plain-text placeholder |
| `space` | Emit a single space |
| `newline` | Emit `\n` |
| `para` | Emit `\n\n` |
| `inline_math` | Walk the argument as inline math |
| `display_math` | Walk the argument as display math |

#### For environments

| Action | Effect |
|---|---|
| `skip` | Consume the entire environment body; emit nothing |
| `body` | Walk the environment body as normal text |
| `body+para` | Walk body surrounded by paragraph breaks |
| `display_math` | Parse body as display math (with `\text{}` extraction) |
| `inline_math` | Parse body as inline math |
| `marker:TEXT` | Emit `[TEXT]`; discard body |

### 9.2 Built-in Command Table

#### Document structure

| Command | Action |
|---|---|
| `\part` `\chapter` `\section` `\subsection` `\subsubsection` `\paragraph` `\subparagraph` | `heading:0` … `heading:6` |
| `\par` | `para` |
| `\\` `\newline` `\newpage` `\clearpage` `\cleardoublepage` | `newline` |
| `\noindent` `\indent` | `space` |
| `\smallskip` `\medskip` `\bigskip` | `newline` |
| `\vspace` `\hspace` | `skip_args` |
| `\item` | `newline` |

#### Font and formatting

| Command | Action |
|---|---|
| `\textbf` `\textit` `\texttt` `\textrm` `\textsf` `\textsc` `\textsl` `\textup` `\textmd` | `arg:0` |
| `\emph` `\underline` `\overline` | `arg:0` |
| `\mbox` `\makebox` `\fbox` `\framebox` | `arg:0` |
| `\raisebox` | `arg:2` |
| `\rotatebox` `\scalebox` | `arg:1` |
| `\parbox` | `arg:1` |
| `\textcolor` `\colorbox` `\mathcolor` | `last` |
| `\fcolorbox` | `skip:2` |
| `\color` | `skip` |

#### References and labels

| Command | Action | Emits |
|---|---|---|
| `\label` `\index` `\glossary` `\footnotetext` | `skip` | |
| `\ref` `\cref` `\Cref` `\vref` `\autoref` | `marker:[REF]` | `[REF]` |
| `\eqref` | `marker:[EQ]` | `[EQ]` |
| `\pageref` | `marker:[PAGE]` | `[PAGE]` |
| `\cite` `\citet` `\citep` `\citealt` `\citealp` `\citeauthor` `\citeyear` `\citetitle` | `marker:[CITE]` | `[CITE]` |
| `\footnote` | `arg:0` | footnote text included |
| `\today` | `marker:[DATE]` | `[DATE]` |

#### Special characters (selection)

| Command | Emits |
|---|---|
| `\ldots` `\dots` `\cdots` `\textellipsis` | `...` |
| `\textendash` | `–` |
| `\textemdash` | `—` |
| `\lqq` `\rqq` | `"` `"` |
| `\guillemotleft` `\og` | `«` |
| `\guillemotright` `\fg` | `»` |
| `\copyright` `\textcopyright` | `©` |
| `\euro` `\texteuro` | `€` |

#### Graphics and floats

| Command | Action |
|---|---|
| `\includegraphics` | `skip` |
| `\caption` `\subcaption` | `arg:0` |
| `\captionof` | `arg:1` |
| `\href` `\hyperref` `\hyperlink` `\hypertarget` | `arg:1` |
| `\url` `\nolinkurl` | `skip` |

#### Preamble and layout (all `skip_args`)

`\documentclass`, `\usepackage`, `\geometry`, `\pagestyle`, `\setcounter`, `\newcommand`, `\renewcommand`, `\providecommand`, `\newenvironment`, `\renewenvironment`, `\newtheorem`, `\theoremstyle`, `\setlength`, `\bibliographystyle`, and others.

### 9.3 Built-in Environment Table

#### Text environments

| Environment | Action |
|---|---|
| `document` | `body` |
| `abstract` `center` `flushleft` `flushright` `quote` `quotation` `verse` | `body+para` |
| `verbatim` `verbatim*` `Verbatim` `lstlisting` `minted` | `skip` |
| `alltt` | `body` |

#### List environments

`itemize`, `enumerate`, `description`, `list`, `trivlist`, `compactitem`, `compactenum` — all `body`.

#### Theorem-like environments

All use `body+para`: `theorem`, `lemma`, `proposition`, `corollary`, `definition`, `remark`, `example`, `proof`, `conjecture`, `claim`, `observation`, `notation`, `assumption`, `hypothesis`, `exercise`, `problem`, `solution`, `note`, `fact`, `axiom`.

#### Math environments

All parsed with `\text{}` extraction: `displaymath`, `equation`, `equation*`, `align`, `align*`, `alignat`, `alignat*`, `flalign`, `flalign*`, `gather`, `gather*`, `multline`, `multline*`, `split`, `eqnarray`, `eqnarray*`, `subequations`, `cases`, `pmatrix`, `bmatrix`, `vmatrix`, `Vmatrix`, `Bmatrix`, `smallmatrix`, `array`.

#### Floats

| Environment | Action |
|---|---|
| `figure` `figure*` `table` `table*` | `body` — caption extracted via `\caption` |
| `tabular` `tabular*` `tabularx` `longtable` `supertabular` | `skip` |
| `sidewaystable` `sidewaysfigure` `wrapfigure` `subfigure` `minipage` | `body` |

#### Beamer

`frame` — `body`; `block` `alertblock` `exampleblock` — `body+para`; `columns` `column` — `body`.

#### Graphics and misc

`tikzpicture`, `pgfpicture`, `picture`, `scope` — all `skip`.

`sloppypar`, `spacing`, `singlespace`, `doublespace` — all `body`.

`titlepage`, `thebibliography`, `theindex`, `filecontents` — all `skip`.

---

## 10. Extending the Tables

### Override file format

A flat JSON object mapping LaTeX names (no backslash) to action strings:

```json
{
  "nomenclaturepr":  "last",
  "mytheorem":       "body+para",
  "mycode":          "skip",
  "highlight":       "arg:0",
  "sidenote":        "arg:0",
  "dual":            "arg:0"
}
```

### Applying overrides

```bash
python3 texsoup_extract.py paper.tex \
    --cmd-table my_commands.json \
    --env-table my_environments.json
```

### Important: two-tier override system

There are **two separate override mechanisms** and it is important to know which to use:

**Dispatch table overrides** (`--cmd-table`, `--env-table`) affect commands that TexSoup **can parse**. They control what the walker does with the node once TexSoup has handed it over.

**`decommand` pre-pass** handles commands that TexSoup **cannot parse** due to complex arguments. These must be added directly to the source code sets (`_DECOMMAND_KEEP`, `_DECOMMAND_DROP`, `_DECOMMAND_LAST`, `_DECOMMAND_SKIP_N`). A command's presence in the dispatch table does not protect it from TexSoup's parse failure.

If a command crashes TexSoup (appears in the "Nodes that caused exceptions" list), it belongs in `decommand`. If it parses correctly but produces wrong output, it belongs in the dispatch table override.

---

## 11. The decommand Pre-pass

`decommand()` runs before TexSoup and uses the balanced-brace scanner to correctly handle arguments containing commas, parentheses, nested braces, and LaTeX math.

### Built-in sets

**`_DECOMMAND_KEEP`** — strip command, keep first argument as text:

`footnote`, `footnotetext`, `endnote`, `marginpar`, `margintext`

**`_DECOMMAND_DROP`** — strip command and all arguments:

`textcite`, `parencite`, `autocite`, `footcite`, `fullcite`, `citet`, `citep`, `citeauthor`, `citeyear`, `citetitle`, `nocite`, `label`, `index`, `glossary`, `nomenclature`

**`_DECOMMAND_LAST`** — strip command, keep last argument as text:

`textcolor`, `colorbox`, `mathcolor`

**`_DECOMMAND_SKIP_N`** — skip first N mandatory arguments, keep the rest:

| Command | N | Example |
|---|---|---|
| `fcolorbox` | 2 | `\fcolorbox{fc}{bg}{text}` → `text` |
| `nomenclaturesol` | 1 | `\nomenclaturesol[opt]{symbol}{text}` → `text` |

### Adding commands to decommand

Edit the source directly. For example, to add `\sidenote[opt]{text}` (keep the text) and `\citefield{entry}{field}` (drop both arguments):

```python
_DECOMMAND_KEEP: frozenset[str] = frozenset({
    "footnote", "footnotetext", "endnote", "marginpar", "margintext",
    "sidenote",    # ← add here
})

_DECOMMAND_DROP: frozenset[str] = frozenset({
    ...
    "citefield",   # ← add here
})
```

For `skip_n`:

```python
_DECOMMAND_SKIP_N: dict[str, int] = {
    "fcolorbox":       2,
    "nomenclaturesol": 1,
    "mycommand":       2,   # ← add here: skip first 2 args, keep rest
}
```

---

## 12. Unknown Command and Environment Policies

When a node is not found in either the dispatch table or `_ALWAYS_SKIP`, the walker applies the policy set by `--unknown-cmd` or `--unknown-env`.

### `--unknown-cmd` (default: `args`)

| Policy | Effect |
|---|---|
| `skip` | Emit nothing; no arguments consumed |
| `marker` | Emit `[CMD: \name]` |
| `args` | Recurse into all brace arguments; emit their text content |

### `--unknown-env` (default: `body`)

| Policy | Effect |
|---|---|
| `skip` | Consume body; emit nothing |
| `marker` | Emit `[ENV: name]`, walk body, emit `[/ENV: name]` |
| `body` | Walk body as normal text |

### Discovering unknowns

```bash
python3 texsoup_extract.py paper.tex --show-unknown 2>&1 | grep -A 50 "Unknown commands"
```

**Nodes that caused exceptions** are always shown, regardless of `--show-unknown`. These are nodes where TexSoup parsed the command but the walker crashed on it — they need to be added to `decommand`.

**Unknown commands and environments** (shown only with `--show-unknown`) are nodes the walker saw but had no table entry for. They were handled by the default policy and may or may not need attention.

---

## 13. Whitespace and Spacing Command Cleanup

`_normalise_whitespace()` is applied to every assembled text string in `text_only()` and `annotated()`. It strips residual LaTeX spacing commands that survive as literal text when TexSoup passes them through as `TexText` nodes rather than as named nodes. The substitutions run in order:

| Pattern | Action | Examples |
|---|---|---|
| `\\` `\\*` `\\[len]` | → space | Line breaks in tabular, align, verse |
| `\!` `\/` `\-` | → removed | Neg spacing, italic correction, soft hyphen |
| `\,` `\;` `\:` | → space | Thin / thick / medium math spacing |
| `\negthinspace` `\negmedspace` `\negthickspace` | → removed | Named negative spacing |
| `\quad` `\qquad` `\enspace` `\hspace{...}` `\kern2pt` etc. | → space | All positive spacing |
| `\ ` (backslash-space) | → space | Forced space after abbreviations |
| `\>` `\<` `\=` | → space | Tabbing alignment commands |
| `\phantom{...}` `\hphantom` `\vphantom` `\strut` | → removed | Invisible box commands |
| `\noindent` `\indent` | → removed | Paragraph indent control |
| `\newline` `\par` | → `\n` / `\n\n` | Paragraph breaks |
| `\medskip` `\smallskip` `\bigskip` | → `\n` | Vertical spacing |
| `\clearpage` `\newpage` | → `\n\n` | Page breaks |
| `\X` (backslash + any non-letter) | → `X` | Catch-all for stray accents |

All patterns that could match partial words use `(?![a-zA-Z])` as a trailing guard to prevent false matches on command names that begin with these characters (e.g. `\quad` should not match inside `\quadratic`).

---

## 14. Data Structures

### `TextFragment`

The atomic unit of extracted content.

| Field | Type | Description |
|---|---|---|
| `kind` | `"text"` \| `"inline_math"` \| `"display_math"` | Content type |
| `content` | `str` | For `text`: plain prose (Unicode, no LaTeX). For math: verbatim LaTeX source without delimiters. |
| `language` | `str` | BCP-47 tag of the active language when this fragment was produced. |
| `context` | `str` | Structural location: `"body"`, `"paragraph"`, `"heading-0"` … `"heading-6"`. |

### `ExtractedDocument`

| Field / Method | Description |
|---|---|
| `source_file` | Absolute path of the input `.tex` file as a string. |
| `default_lang` | BCP-47 tag of the document's base language. |
| `fragments` | Ordered list of `TextFragment` objects in document order. |
| `fragments_for(lang)` | Sub-list for a given BCP-47 tag. |
| `all_languages()` | All BCP-47 tags found, in order of first appearance. |
| `text_only(lang=None)` | Plain text with math replaced by placeholders. |
| `math_only(lang=None)` | Numbered listing of all math expressions. |
| `annotated(lang=None)` | Text with math replaced by labelled markers. |
| `to_json()` | Full document as a JSON string. |

---

## 15. Using the Tool as a Library

All public functions and classes are importable:

```python
import sys
sys.path.insert(0, "/path/to/tool")
import texsoup_extract as te
from pathlib import Path

# Full pipeline
doc, unknown_cmds, unknown_envs, crashed_nodes = te.extract(
    tex_path        = Path("paper.tex"),
    babel_map       = te._default_babel_map(),
    polyglossia_map = te._default_polyglossia_map(),
    default_lang    = "en",
    cmd_table       = dict(te.COMMAND_TABLE),
    env_table       = dict(te.ENVIRONMENT_TABLE),
    unknown_cmd     = "args",
    unknown_env     = "body",
    show_unknown    = True,
    latexpand_bin   = None,    # auto-detect
    latexpand_opts  = [],
)

# Results
print(doc.all_languages())          # ['en', 'fr']
print(doc.text_only("en"))          # English prose
print(doc.math_only("fr"))          # French math
data = doc.to_json()                # full JSON string

# Write output files
written = te.write_outputs(doc, "paper", Path("./out"), "all")

# Individual pre-passes
src = Path("paper.tex").read_text(encoding="utf-8")
src = te.normalise_math_delimiters(src)
src = te.strip_comments(src)
src = te.strip_todo(src)
src = te.decommand(src)

# Language chunker
chunks = te.chunk_by_language(
    src,
    te._default_babel_map(),
    te._default_polyglossia_map(),
    "en",
)

# Load override tables
cmd_table = te.load_table_override(Path("my_cmds.json"), dict(te.COMMAND_TABLE))
```

---

## 16. Comparison with tex_extract.py

Both tools produce output files in the same format, making them drop-in alternatives.

| Aspect | `tex_extract.py` | `texsoup_extract.py` |
|---|---|---|
| Parser | Pure Python regex scanner | TexSoup tokeniser |
| Math boundary detection | Regex — occasional edge-case failures with `$` in text | TexSoup tokeniser — reliable |
| `\text{}` in math | `_parse_math` regex post-processor | TexSoup child nodes — native, recursive |
| Macro expansion | `\newcommand` only | `\newcommand` only (same) |
| Fault tolerance | Crashes on bad input | `tolerance=1` continues past errors |
| `\input` / `\include` | Not followed | Followed via `latexpand` |
| Language switching | Regex pre-pass (6 constructs) | Regex pre-pass (6 constructs, same) |
| Complex argument commands | Not handled — may crash | `decommand` pre-pass |
| Dependencies | Python ≥ 3.10 only | Python ≥ 3.10 + TexSoup |
| Speed | Fastest | Slightly slower (TexSoup parse) |
| Output format | Identical | Identical |

---

## 17. Known Limitations

### Pre-passes

**`latexpand` does not protect verbatim environments.** Any `\input` or `\include` inside `\begin{verbatim}...\end{verbatim}` is incorrectly expanded, and `%` comments inside verbatim are incorrectly stripped. Use `--latexpand-opts "--keep-comments"` as a workaround if your document has significant verbatim content with embedded directives.

**Comment stripping (Python fallback) is line-based.** The `strip_comments()` function correctly handles `\%` but does not recognise `\begin{verbatim}`. A `%` inside `\verb|x % y|` would be stripped, potentially corrupting the source before TexSoup sees it. Since verbatim content is discarded by the walker this rarely causes visible problems, but it could affect the character positions of subsequent content.

**`normalise_math_delimiters` is a global substitution.** Every `\(` becomes `$` and every `\)` becomes `$` regardless of context. A `\(` inside a verbatim environment (before verbatim is skipped) would be converted.

**`strip_todo` uses a fixed command list.** Custom annotation commands such as `\mynote{...}` or `\remark{...}` are not stripped. The list (`todo`, `fixme`, `missingfigure`, `listoftodos`) can only be extended by editing `_TODO_CMDS` in the source.

**`decommand` cannot be extended via the JSON override files.** Commands that crash TexSoup and need `last` or `skip:N` behaviour must be added to the source-code sets `_DECOMMAND_LAST` or `_DECOMMAND_SKIP_N`. The JSON override files only reach commands that TexSoup successfully parses.

### Pass 0 — Macro expander

**Only `\newcommand`, `\renewcommand`, and `\providecommand` are expanded.** The following common definition forms are silently ignored:

- `\def\name{body}`, `\edef`, `\gdef`, `\xdef`
- `\let\newname=\oldname`
- `\DeclareMathOperator{\op}{text}`
- `\newcommand{\cmd}[2][default]{...}` — optional default argument form

**Macros whose body contains `\begin` or `\end` are not expanded.** This protects the language chunker's environment detection but means macros like `\newcommand{\myproof}{\begin{proof}}` with a matching `\newcommand{\endmyproof}{\end{proof}}` will not be expanded.

**Expansion is capped at 10 rounds.** Mutually recursive macros deeper than 10 levels survive unexpanded.

### Pass 1 — Language chunker

**Language switches inside macro expansions are not detected.** If a document defines `\fr{\selectlanguage{french}}` and uses `\fr` to switch language, the chunker will not recognise it. Only the six literal surface forms listed in [Section 7](#7-language-switching) are handled.

**Splitting at `\foreignlanguage` loses surrounding formatting.** `\emph{\foreignlanguage{latin}{text}}` splits into three chunks: `\emph{` (English), `text` (Latin), `}` (English). The brace-only chunks are filtered out and the `\emph` italic formatting is lost. The text attribution is correct but the formatting is not.

**Language detection is case-sensitive on the command name.** `\SelectLanguage{french}` (with capital S) is not recognised. In practice LaTeX commands are lowercase, but some packages define variants.

### Pass 2 — TexSoup parse

**TexSoup does not implement LaTeX category codes.** Its fault-tolerant parser handles common constructs well but cannot correctly parse all valid LaTeX. Known weak points include:

- `\verb|...|` — the delimiter character is not treated as special; the content is parsed as normal LaTeX. Since verbatim is in `_ALWAYS_SKIP` the content is discarded, but TexSoup's misparse of the argument delimiter may affect adjacent content.
- Active characters — `~` is handled explicitly as a non-breaking space. Characters made active by packages (e.g. `:` in French Babel, `"` in German Babel) are not recognised.
- Commands with complex argument syntax defined by `xparse` (`\NewDocumentCommand` etc.) — TexSoup uses simple brace-counting, not `xparse`'s argument specification language.

**Silent misparsing is not detectable.** The `crashed_nodes` list reports nodes where an exception was raised. If TexSoup parses a command without crashing but gets the argument boundaries wrong (as happened with `\nomenclaturesol` before it was moved to `decommand`), there is no automatic warning. `--show-unknown` helps identify commands that are in the table but producing wrong output.

**`tolerance=1` may accept deeply malformed source.** A document with severely unbalanced braces or missing `\end` tags may produce a parse tree that does not faithfully represent the document structure. The output will be wrong in ways that are hard to detect.

### Pass 3 — Tree walker

**Math content is captured verbatim after macro expansion.** User-defined commands inside math (e.g. `\DeltaOp`, `\norm{x}`) appear unexpanded in the math output unless they were defined with `\newcommand` and expanded in Pass 0. Standard LaTeX math commands are preserved as-is, which is usually the desired behaviour.

**Footnote text appears inline.** After `decommand` replaces `\footnote{text}` with ` text `, the footnote content appears at the point of the footnote marker, not at the bottom of the page. The text order does not match the reading order of the rendered document.

**Context tracking is shallow.** The `context` field distinguishes `"body"`, `"paragraph"`, and `"heading-N"`, but not finer structure such as "inside a theorem statement" vs "inside its proof", or "inside a figure caption". Both get `"paragraph"` or `"body"`.

**Tabular content is excluded by default.** All `tabular`, `tabular*`, `tabularx`, `longtable`, and `supertabular` environments are set to `skip`. Table cell content is structurally fragmented and difficult to reassemble into coherent prose. Override with `{ "tabular": "body" }` in `--env-table` to include it.

**The catch-all accent stripper `\\([^a-zA-Z\s\\])` → `\1`** replaces a backslash followed by any non-letter with just the non-letter character. This correctly handles `\{` → `{`, `\}` → `}`, `\|` → `|`, and stray accent commands like `\'` → `'`. However it would corrupt any genuine LaTeX command that begins with a non-letter if such a command were to reach `_normalise_whitespace` as raw text.

### Output and general

**No handling of `\input` and `\include` without latexpand.** Multi-file documents are not expanded unless `latexpand` is available and runs successfully. The workaround is `latexpand main.tex > expanded.tex` before running the tool, or verifying that `latexpand` is on `PATH`.

**Language attribution of math is positional, not semantic.** An equation inside a French `otherlanguage` block is attributed to `fr`, even though the mathematical content is language-neutral. The per-language math files therefore represent "math that appeared in a passage written in this language", not "math whose surrounding discussion was in this language".

**No structural output.** The tool produces flat text per language. The `context` field in the JSON output carries limited structural information, but there is no output that preserves the full document hierarchy (chapter → section → theorem → proof).

**Math attributed to the wrong language after `\foreignlanguage` splits.** When the language chunker splits at `\foreignlanguage{la}{quantum}`, any math immediately before or after the command ends up in separate chunks with possibly different language tags, depending on where exactly the split falls relative to the surrounding sentence.
