# `python_extract.py` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements](#2-requirements)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Processing Pipeline](#6-processing-pipeline)
   - 6.0 [Pre-pass — Input Expansion](#60-pre-pass--input-expansion)
   - 6.1 [Pass 0 — Macro Expander](#61-pass-0--macro-expander)
   - 6.2 [Pass 0b — Math Delimiter Normaliser](#62-pass-0b--math-delimiter-normaliser)
   - 6.3 [Pass 1 — Language Chunker](#63-pass-1--language-chunker)
   - 6.4 [Pass 2 — Token-Stream Walker](#64-pass-2--token-stream-walker)
   - 6.5 [Text Inside Math Mode](#65-text-inside-math-mode)
7. [Language Switching](#7-language-switching)
8. [Language Mapping Files](#8-language-mapping-files)
   - 8.1 [Loading Priority](#81-loading-priority)
   - 8.2 [File Format](#82-file-format)
   - 8.3 [Conflict Resolution](#83-conflict-resolution)
   - 8.4 [Built-in Fallback Table](#84-built-in-fallback-table)
9. [Dispatch Tables](#9-dispatch-tables)
   - 9.1 [Action Reference](#91-action-reference)
   - 9.2 [Built-in Command Table](#92-built-in-command-table)
   - 9.3 [Built-in Environment Table](#93-built-in-environment-table)
10. [Extending the Tables](#10-extending-the-tables)
11. [Unknown Command and Environment Policies](#11-unknown-command-and-environment-policies)
12. [Data Structures](#12-data-structures)
13. [Using the Tool as a Library](#13-using-the-tool-as-a-library)
14. [Known Limitations](#14-known-limitations)

---

## 1. Overview

`python_extract.py` reads a LaTeX source file and produces clean, structured extracts of its content, separated by type and by language:

- **Plain text** per language, with mathematics replaced by short placeholders.
- **Mathematics** per language, numbered and labelled as inline or display, with any embedded text commands (`\text{...}`, `\mbox{...}`, etc.) already extracted out.
- **Annotated text** per language, where each math expression is replaced by a labelled marker that also carries the original LaTeX source.
- **Structured JSON** covering the complete document across all languages and fragment types.

The tool is **pure Python** — it requires no external programs such as Pandoc or plasTeX, and no third-party Python packages beyond the standard library.

---

## 2. Requirements

| Dependency | Version | Notes |
|---|---|---|
| Python | ≥ 3.10 | Uses `str \| None` union syntax and structural pattern features |

No other dependencies. The tool runs anywhere Python 3.10 or later is installed.

---

## 3. Quick Start

### Basic extraction

```bash
python3 python_extract.py paper.tex
```

Writes all output formats into the same directory as `paper.tex`.

### Specify an output directory

```bash
python3 python_extract.py paper.tex --output-dir ./extracted
```

### Multilingual document with full mapping files

```bash
python3 python_extract.py thesis.tex \
    --babel-map       BCP-47_Babel_mapping \
    --polyglossia-map BCP-47_Polyglossia_mapping \
    --default-lang    en \
    --output-dir      ./out
```

For a document containing English, French, and Portuguese, this produces:

```
out/thesis.en.txt
out/thesis.en.math.txt
out/thesis.en.annotated.txt
out/thesis.fr.txt
out/thesis.fr.math.txt
out/thesis.fr.annotated.txt
out/thesis.pt.txt
out/thesis.pt.math.txt
out/thesis.pt.annotated.txt
out/thesis.extracted.json
```

### Plain text only

```bash
python3 python_extract.py paper.tex --format plain
```

### Discover unknown commands in a document

```bash
python3 python_extract.py paper.tex --show-unknown --format json
```

Prints a ranked list of every command and environment not found in the built-in tables.

### Inspect the full built-in tables

```bash
python3 python_extract.py --dump-tables | less
```

### Use latexpand for multi-file documents

```bash
python3 python_extract.py main.tex --latexpand
```

`latexpand` is found automatically on `PATH`. If it is not found or fails,
the tool falls back to reading the file directly with a warning. The summary
block reports which method was actually used.

### Use latexpand with an explicit path or extra options

```bash
python3 python_extract.py main.tex \
    --latexpand \
    --latexpand-bin /usr/local/texlive/2024/bin/latexpand \
    --latexpand-opts "--makeatletter"
```

---

## 4. Command-Line Reference

```
python3 python_extract.py [INPUT] [OPTIONS]
```

### Positional argument

| Argument | Description |
|---|---|
| `INPUT` | Path to the `.tex` file to process. May be omitted when `--dump-tables` is used. |

### Options

| Option | Short | Default | Description |
|---|---|---|---|
| `--output-dir DIR` | `-o` | Same directory as `INPUT` | Directory for all output files. Created if it does not exist. |
| `--format MODE` | `-f` | `all` | Output format. One of `plain`, `annotated`, `json`, `all`. See [Section 5](#5-output-files). |
| `--babel-map FILE` | | `Aux/BCP-47_Babel_mapping` | Babel language → BCP-47 mapping file. Overrides the shared `Aux/` file. Falls back to built-in table if neither is present. |
| `--polyglossia-map FILE` | | `Aux/BCP-47_Polyglossia_mapping` | Polyglossia language → BCP-47 mapping file. Same priority scheme. |
| `--default-lang BCP47` | | `en` | BCP-47 tag for the document's base language (the language in effect before any switching command). |
| `--unknown-cmd POLICY` | | `args` | What to do with commands not in the table. One of `skip`, `marker`, `args`. See [Section 11](#11-unknown-command-and-environment-policies). |
| `--unknown-env POLICY` | | `body` | What to do with environments not in the table. One of `skip`, `marker`, `body`. |
| `--cmd-table FILE` | | | JSON file with entries to add or override in `COMMAND_TABLE`. |
| `--env-table FILE` | | | JSON file with entries to add or override in `ENVIRONMENT_TABLE`. |
| `--dump-tables` | | | Print the full command and environment tables as JSON, then exit. |
| `--show-unknown` | | | At the end of processing, print a ranked list of every unrecognised command and environment. |
| `--latexpand` | | | Use `latexpand` for `\input` / `\include` expansion before processing. Falls back to native file read if `latexpand` is not found or fails. |
| `--no-latexpand` | | | Force native file read, even if `latexpand` is on `PATH`. Default; useful for explicit scripting. |
| `--latexpand-bin PATH` | | Search `PATH` | Explicit path to the `latexpand` executable. |
| `--latexpand-opts OPTS` | | | Extra options passed verbatim to `latexpand` (e.g. `"--makeatletter"`). |

### Examples

```bash
# Produce only the annotated format
python3 python_extract.py paper.tex -f annotated

# Override the default language to French
python3 python_extract.py article.tex --default-lang fr

# Skip all unknown commands; mark unknown environments visibly
python3 python_extract.py paper.tex --unknown-cmd skip --unknown-env marker

# Add custom commands without editing the source
python3 python_extract.py paper.tex --cmd-table my_cmds.json

# Dump the tables and pipe into a file for editing
python3 python_extract.py --dump-tables > full_tables.json

# Expand \input / \include with latexpand before processing
python3 python_extract.py main.tex --latexpand

# Use an explicit latexpand binary and pass extra options
python3 python_extract.py main.tex \
    --latexpand \
    --latexpand-bin /usr/local/texlive/2024/bin/latexpand \
    --latexpand-opts "--makeatletter"

# Force native read even though latexpand is available (e.g. in scripts)
python3 python_extract.py main.tex --no-latexpand

# Override the Aux/ babel map with a project-specific file
python3 python_extract.py paper.tex --babel-map ./my_project_babel.txt
```

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the base name of the input file (without `.tex`) and `TAG` is the BCP-47 language tag. BCP-47 hyphens are preserved literally in filenames: `thesis.pt-BR.txt`, `thesis.en-GB.txt`.

A file is only written if it would contain non-whitespace content.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Inline math is replaced by ` [...] `. Display math is replaced by `[... display math ...]` on its own line. Text extracted from inside math commands (`\text{}`, `\mbox{}`, etc.) is included in the prose. |
| `STEM.TAG.math.txt` | All math expressions for that language, one per block, numbered sequentially. Inline expressions appear as `[inline N]  $  source  $`. Display expressions appear as `[display N]` followed by `\[ source \]`. |

### `--format annotated`

| File | Contents |
|---|---|
| `STEM.TAG.annotated.txt` | Prose for that language with each math expression replaced by a labelled marker: `[INLINE_MATH_N: source]` or `[DISPLAY_MATH_N: source]`. The original LaTeX source of each expression is preserved verbatim inside the marker. |

### `--format json`

| File | Contents |
|---|---|
| `STEM.extracted.json` | A single file covering all languages and all fragment types. See the JSON schema below. |

### `--format all` (default)

Produces all of the above.

### JSON schema

```jsonc
{
  "source": "/absolute/path/to/paper.tex",
  "default_language": "en",
  "languages_found": ["en", "fr", "pt"],

  "fragments": [
    {
      "kind":     "text",        // "text" | "inline_math" | "display_math"
      "language": "en",          // BCP-47 tag
      "content":  "Let ",        // plain prose, or verbatim LaTeX math source
      "context":  "paragraph"    // "body" | "paragraph" | "heading-N" | "blockquote"
    },
    {
      "kind":     "inline_math",
      "language": "en",
      "content":  "f \\colon \\mathbb{R}^n \\to \\mathbb{R}^n",
      "context":  "paragraph"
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

The tool processes each document in three sequential passes. An optional
pre-pass using `latexpand` can precede them all.

```
 Input .tex file
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass — Input expansion  (optional)
        │
        │  Native (default / --no-latexpand)
        │    Read the .tex file directly.  \input and
        │    \include are NOT followed.
        │
        │  latexpand (--latexpand)
        │    latexpand expands \input / \include and strips
        │    % comments in one step.  Falls back to native
        │    if not found or fails.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 0 — Macro Expander
        │  Collects \newcommand definitions and expands
        │  them throughout the source.
        │ ─────────────────────────────────────────────────
        │
        │  Preamble strip
        │  Everything before \begin{document} is discarded.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 0b — Math delimiter normaliser
        │  $...$ -> \(...\)   $$...$$ -> \[...\]
        │  All downstream passes see only unambiguous
        │  open/close delimiter pairs.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 1 — Language Chunker
        │  Splits the source into (bcp47, snippet) pairs
        │  using all six language-switching constructs.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 2 — Token-Stream Walker  (one per chunk)
        │  Scans character-by-character:
        │    $…$   \(…\)       → inline math
        │    $$…$$ \[…\]       → display math
        │    \begin{env}       → environment dispatch
        │    \command          → command dispatch
        │    \text{…} etc.     → text extracted from math
        │    literal char      → text fragment
        │ ─────────────────────────────────────────────────
        │
        ▼
  ExtractedDocument
  → STEM.TAG.txt
  → STEM.TAG.math.txt
  → STEM.TAG.annotated.txt
  → STEM.extracted.json
```

### 6.0 Pre-pass — Input Expansion

By default the tool reads exactly the `.tex` file given on the command line.
`\input` and `\include` references are not followed — the pass 2 walker simply
skips the `\input` command (it is in `COMMAND_TABLE` with action `skip`).

When `--latexpand` is given, the external `latexpand` tool is called first.
`latexpand` is a Perl script distributed with TeX Live that recursively reads
every file referenced by `\input`, `\include`, `\subfile`, etc. and
concatenates them into a single source string. It also strips all `%` comments.
The resulting string is then fed to Pass 0 in place of the raw file.

`latexpand` is found automatically by searching `PATH`. An explicit path can
be given with `--latexpand-bin`. Additional options (e.g. `--makeatletter` for
documents that use `@` in command names) can be passed with `--latexpand-opts`.

**Fallback behaviour.** If `--latexpand` is requested but the executable is
not found, or if it exits with an error or produces empty output, a warning is
printed to stderr and the tool falls back to reading the file directly. The
document is still processed; no fatal error occurs:

```
[pre] latexpand not found — falling back to native read.
```

The summary block always reports which method was used:

```
Input expansion   : latexpand
```

or:

```
Input expansion   : native
```

**When to use `--latexpand`:**

| Situation | Recommendation |
|---|---|
| Single-file documents | Either; native is simpler |
| Multi-file documents (`\input` / `\include`) | `--latexpand` |
| Documents using `@` in user-defined command names | `--latexpand --latexpand-opts "--makeatletter"` |
| Reproducible CI where `latexpand` may be absent | `--no-latexpand` |

### 6.1 Pass 0 — Macro Expander

The raw source is scanned for `\newcommand`, `\renewcommand`, and `\providecommand` definitions. The starred form (`\newcommand*`) is also recognised. Each definition is stored as a `(nargs, body)` pair, and then expanded throughout the source up to `MAX_EXPANSION_DEPTH = 10` rounds to handle macros that call other macros.

**Supported forms:**

```latex
\newcommand{\name}{replacement}
\newcommand{\name}[N]{replacement with #1 … #N}
\newcommand*{\name}{replacement}
\renewcommand{\name}[N]{replacement}
\providecommand{\name}{replacement}
```

**Limitations:**

- Optional default arguments (`\newcommand{\name}[N][default]{…}`) are not supported.
- Macros whose replacement body contains `\begin` or `\end` are deliberately skipped to protect the language chunker's environment detection.
- Definitions inside `\if…\fi` blocks are always collected regardless of the condition.

After expansion, everything before `\begin{document}` is discarded. This cleanly eliminates `\documentclass`, `\usepackage`, and all definition commands from the output without requiring each one to be individually handled.

### 6.2 Pass 0b — Math Delimiter Normaliser

Immediately after preamble stripping, all `$...$` and `$$...$$` math delimiters
are converted to their unambiguous `\(...\)` and `\[...\]` equivalents:

| Input form | Normalised to | Kind |
|---|---|---|
| `$...$` | `\(...\)` | Inline math |
| `$$...$$` | `\[...\]` | Display math |
| `\(...\)` | unchanged | Already correct |
| `\[...\]` | unchanged | Already correct |
| `\$` | unchanged | Escaped literal dollar sign |

**Why this matters.** The `$` character is inherently ambiguous: a single token
both opens and closes inline math, so a parser must track parity to know which
role any given `$` plays. A stray `$` in a comment or a missed `\$` escape can
corrupt the parity of everything that follows. The `\(...\)` and `\[...\]`
forms have distinct open and close tokens, making them unambiguous and far
easier to parse reliably.

**Parity rule.** A single `$` always closes the current inline math region,
even when immediately followed by another `$`. The sequence `$ $$ $` is
therefore two adjacent empty inline regions — `\( \)\( \)` — matching the
LaTeX2e parity rule.

**Escaped dollars.** `\$` (a backslash followed by a dollar sign) is an escaped
literal dollar sign and is never treated as a math delimiter. It is passed
through unchanged. A `\$` that appears inside a math body is also preserved
verbatim.

**Unclosed delimiters.** If a `$` or `$$` has no matching closing delimiter,
it is emitted literally and scanning continues. No exception is raised.

### 6.3 Pass 1 — Language Chunker

The source (after macro expansion, preamble stripping, and delimiter
normalisation) is split into a list of `(bcp47_tag, tex_snippet)` pairs. A
language stack is maintained; language-switching constructs push and pop entries
on it. The text between switches is buffered and flushed into a chunk whenever
the active language changes.

All six standard constructs from Babel and Polyglossia are handled. See
[Section 7](#7-language-switching) for the full list.

### 6.4 Pass 2 — Token-Stream Walker

Each `(bcp47_tag, snippet)` pair is processed by a `TokenWalker` instance. The
walker scans the snippet character by character. At each position it checks (in
order):

1. A `%` comment — skip to end of line.
2. A math-mode opener (`\(`, `\[`) — enter math parsing mode. Note that after
   Pass 0b there are no bare `$` or `$$` delimiters left in the source.
3. `\begin{env}` — look up the environment name in `ENVIRONMENT_TABLE` and
   apply the action.
4. `\end{env}` — if unmatched, skip gracefully.
5. `\commandname` — look up in `COMMAND_TABLE` and apply the action.
6. A blank line (two or more newlines) — emit a paragraph break.
7. `~` — emit a space (non-breaking space).
8. Any other character — emit as a text fragment.

### 6.5 Text Inside Math Mode

When the walker enters math mode, it does not simply capture the content verbatim. Instead it runs a secondary scan — `_parse_math` — that looks for text-mode commands inside the math expression. When any of the following commands is found, its brace argument is extracted and recursively scanned as normal text (so nested math inside `\text{…}` is itself correctly handled):

```
\text        \textrm      \textbf      \textit      \textsf
\texttt      \textmd      \textup      \textsc      \textsl
\emph        \mbox        \mathrm      \mathsf      \mathtt
\intertext   \shortintertext
```

The math expression is split into pieces at each such command, and each piece is emitted as a separate math fragment. For example:

```latex
$f(x) \text{ is continuous for all } x \in \mathbb{R}^n$
```

produces three fragments:

| Kind | Content |
|---|---|
| `inline_math` | `f(x)` |
| `text` | ` is continuous for all ` |
| `inline_math` | `x \in \mathbb{R}^n` |

This applies to all math contexts: `\(...\)`, `\[...\]`, and all display math environments (`equation`, `align`, `align*`, `gather`, etc.).

---

## 7. Language Switching

The language chunker recognises all six standard language-switching constructs from both Babel and Polyglossia. They are checked in the order listed below, which ensures that Babel-specific multi-argument forms are detected before the generic environment pattern.

### Construct 1 — Declarative switch (both packages)

```latex
\selectlanguage{portuguese}
Este texto está em português.
\selectlanguage{english}
Now the document has switched back to English.
```

Resets the entire language stack to a single entry.

### Construct 2 — Environment switch, Babel style

```latex
\begin{otherlanguage}{portuguese}
Este é um parágrafo longo em português.
\end{otherlanguage}
```

The starred form is treated identically:

```latex
\begin{otherlanguage*}{portuguese}
Este é outro parágrafo.
\end{otherlanguage*}
```

Pushes the new language at `\begin` and pops it at `\end`, restoring the previous language. Nesting is supported.

### Construct 3 — Inline switch, Babel style

```latex
The main text is English, but here is
\foreignlanguage{portuguese}{algumas palavras em português}
right in the middle of the sentence.
```

The two brace arguments are parsed with a balanced-brace scanner, so arbitrarily nested braces inside the text argument are handled correctly.

### Construct 4 — Environment switch, Polyglossia style

```latex
\begin{french}
Ceci est un paragraphe en français.
\end{french}
```

The environment name is the language name itself. Also accepted by some Babel configurations.

### Construct 5 — Inline switch, Polyglossia style

```latex
The main text is English, but here is
\textgerman{ein kurzer Text auf Deutsch}
and we continue in English.
```

The command name encodes the language as `\text` + language name.

### Summary table

| Construct | Package | Language location |
|---|---|---|
| `\selectlanguage{lang}` | Both | First argument |
| `\begin{otherlanguage}{lang}` | Babel | Second argument |
| `\begin{otherlanguage*}{lang}` | Babel | Second argument |
| `\foreignlanguage{lang}{text}` | Babel | First argument |
| `\begin{lang}` / `\end{lang}` | Polyglossia | Environment name |
| `\textlang{text}` | Polyglossia | Command name suffix |

### Unknown language names

If a language name is not found in either mapping table, the content is attributed to the currently active language rather than being dropped. No warning is printed to the console, but the `--show-unknown` flag will cause unexpected language names to be visible in the summary.

---

## 8. Language Mapping Files

LaTeX language names (e.g. `portuguese`, `ngerman`, `brazilian`) are resolved
to BCP-47 tags (e.g. `pt`, `de`, `pt-BR`) via mapping files. The tool accepts
separate files for Babel and Polyglossia, since the two packages use different
name conventions for some languages.

### 8.1 Loading Priority

The tool selects the mapping to use according to the following priority, from
highest to lowest:

1. **Explicit flag** — `--babel-map FILE` or `--polyglossia-map FILE` supplied
   on the command line. This always takes precedence and overrides everything
   below.

2. **Shared `Aux/` files** — `BCP-47_Babel_mapping` and
   `BCP-47_Polyglossia_mapping` in the `Aux/` directory one level above this
   script (i.e. the project root). These are tool-level reference data, shared
   across all strippers in the family, and are loaded automatically when
   present. They are not overridable by per-project config; to override them,
   use the explicit flag.

3. **Built-in fallback table** — a small table of 27 common languages compiled
   into the tool. Used only when neither an explicit flag nor an `Aux/` file
   is available.

The startup summary always reports which source is in use for each map:

```
Babel map             : Aux/BCP-47_Babel_mapping
Polyglossia map       : Aux/BCP-47_Polyglossia_mapping
```

or, when falling back:

```
Babel map             : built-in fallback (use --babel-map or add
                        Aux/BCP-47_Babel_mapping for full coverage)
```

### 8.2 File Format

Plain text, two whitespace-separated columns, one entry per line:

```
portuguese   pt
brazilian    pt-BR
ngerman      de
french       fr
# Lines starting with # are ignored
# Blank lines are ignored
english      en
american     en-US
british      en-GB
```

Column 1 is the LaTeX language name (matched case-insensitively). Column 2 is
the BCP-47 tag (case-preserved as written).

### 8.3 Conflict Resolution

When both `--babel-map` and `--polyglossia-map` are supplied, the combined
lookup table is formed as:

```python
combined = {**polyglossia_map, **babel_map}   # Babel wins on any conflict
```

Within a single file, a name that appears more than once is resolved by
last-write-wins.

### 8.4 Built-in Fallback Table

If neither an `Aux/` file nor an explicit flag is present, a built-in table of
27 common languages is used:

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

The shared `Aux/` files cover all languages supported by Babel (511 entries)
and Polyglossia (84 entries). The `Aux/` files should normally be present; the
built-in table is only a last resort.

---

## 9. Dispatch Tables

The dispatch tables are the central configuration of the tool. Every LaTeX command and environment has an explicit named entry mapping it to an **action string**. Commands and environments not found in the tables fall through to a configurable default policy.

### 9.1 Action Reference

The following action strings are recognised by the walker's action interpreter.

#### For commands

| Action | Effect |
|---|---|
| `skip` | Produce nothing. The command token itself is consumed but no arguments are read. |
| `skip_args` | Produce nothing. Greedily consume and discard all following brace-delimited and bracket-delimited arguments. Used for preamble commands such as `\usepackage`. |
| `recurse` | Read one brace argument and recursively scan it as text. |
| `arg:N` | Read N+1 brace arguments, recurse into the Nth one (0-indexed), discard the others. Used for commands like `\raisebox{shift}{text}` where the text is in the second argument. |
| `heading:N` | Read one brace argument, set the structural context to `heading-N`, emit a paragraph break, recurse, then restore the context. Used for `\section`, `\chapter`, etc. |
| `text:LITERAL` | Emit the string after the colon as a text fragment. No argument is consumed. Used for special characters: `"text:..."` for `\ldots`, `"text:©"` for `\copyright`, etc. |
| `marker:TEXT` | Emit `[TEXT]` as a plain-text placeholder, then consume one optional brace argument and discard it. Used for `\cite`, `\ref`, `\label`, etc. |
| `space` | Emit a single space character. |
| `newline` | Emit `\n`. |
| `para` | Emit `\n\n` (paragraph break). |
| `inline_math` | Read one brace argument and parse it as inline math (extracting any `\text{}` fragments inside). Used for `\ensuremath`. |
| `display_math` | Read one brace argument and parse it as display math. |

#### For environments

| Action | Effect |
|---|---|
| `skip` | Consume the entire environment body and produce nothing. |
| `body` | Recursively scan the environment body as normal text. |
| `body+para` | Recursively scan the body, surrounded by paragraph breaks before and after. Used for theorem-like environments. |
| `display_math` | Parse the environment body as display math, extracting any `\text{}` fragments. |
| `inline_math` | Parse the environment body as inline math. |
| `marker:TEXT` | Emit `[TEXT]` and discard the body. |

### 9.2 Built-in Command Table

The table below lists every command in the built-in `COMMAND_TABLE`, grouped by category.

#### Document structure

| Command | Action | Notes |
|---|---|---|
| `\part` | `heading:0` | |
| `\chapter` | `heading:1` | |
| `\section` | `heading:2` | |
| `\subsection` | `heading:3` | |
| `\subsubsection` | `heading:4` | |
| `\paragraph` | `heading:5` | |
| `\subparagraph` | `heading:6` | |
| `\par` | `para` | |
| `\\` | `newline` | |
| `\newline` | `newline` | |
| `\newpage`, `\clearpage`, `\cleardoublepage` | `newline` | |
| `\noindent`, `\indent` | `space` | |
| `\smallskip`, `\medskip`, `\bigskip` | `newline` | |
| `\vspace`, `\hspace`, `\vfill`, `\hfill` | `skip_args` | |
| `\item` | `newline` | |

#### Font and formatting (recurse into argument)

| Command | Action |
|---|---|
| `\textbf`, `\textit`, `\texttt`, `\textrm`, `\textsf` | `arg:0` |
| `\textsc`, `\textsl`, `\textup`, `\textmd` | `arg:0` |
| `\emph`, `\underline`, `\overline` | `arg:0` |
| `\mbox`, `\makebox`, `\fbox`, `\framebox` | `arg:0` |
| `\raisebox` | `arg:2` (third argument is the text) |
| `\rotatebox`, `\scalebox` | `arg:1` (second argument is the text) |
| `\parbox` | `arg:1` |
| `\text` | `arg:0` (text inside math — also handled by `_parse_math`) |

#### Font size and family declarations (skip — no argument)

`\tiny`, `\scriptsize`, `\footnotesize`, `\small`, `\normalsize`, `\large`, `\Large`, `\LARGE`, `\huge`, `\Huge`, `\bfseries`, `\mdseries`, `\rmfamily`, `\sffamily`, `\ttfamily`, `\itshape`, `\slshape`, `\upshape`, `\scshape`, `\normalfont`

#### References and labels

| Command | Action | Emits |
|---|---|---|
| `\label` | `skip` | |
| `\ref`, `\cref`, `\Cref`, `\vref`, `\autoref` | `marker:[REF]` | `[REF]` |
| `\eqref` | `marker:[EQ]` | `[EQ]` |
| `\pageref` | `marker:[PAGE]` | `[PAGE]` |
| `\cite`, `\citet`, `\citep`, `\citealt`, `\citealp`, `\citeauthor`, `\citeyear`, `\citealp` | `marker:[CITE]` | `[CITE]` |
| `\footnotemark` | `marker:[FN]` | `[FN]` |
| `\footnote` | `skip` | footnote text excluded from main body |
| `\index`, `\glossary` | `skip` | |

#### Special characters

| Command | Emits |
|---|---|
| `\ldots`, `\dots`, `\cdots`, `\textellipsis` | `...` |
| `\dag` | `†` |
| `\ddag` | `‡` |
| `\S` | `§` |
| `\P` | `¶` |
| `\copyright`, `\textcopyright` | `©` |
| `\trademark`, `\texttrademark` | `™` |
| `\registered`, `\textregistered` | `®` |
| `\pounds`, `\textpounds` | `£` |
| `\euro`, `\texteuro` | `€` |
| `\textbackslash` | `\` |
| `\textendash` | `–` |
| `\textemdash` | `—` |
| `\lq`, `\rq` | `'`, `'` |
| `\lqq`, `\rqq` | `"`, `"` |
| `\guillemotleft`, `\og` | `«` |
| `\guillemotright`, `\fg` | `»` |

#### Accented characters

Accent commands (`\``, `\'`, `\^`, `\"`, `\=`, `\.`, `\u`, `\v`, `\H`, `\t`, `\c`, `\d`, `\b`, `\r`, `\k`) all use `arg:0` — they pass through the base letter and discard the accent itself.

Precomposed letter commands emit the correct Unicode character directly:

| Command | Character | Command | Character |
|---|---|---|---|
| `\l` | ł | `\L` | Ł |
| `\o` | ø | `\O` | Ø |
| `\ae` | æ | `\AE` | Æ |
| `\oe` | œ | `\OE` | Œ |
| `\aa` | å | `\AA` | Å |
| `\ss` | ß | | |

#### Hyperref

| Command | Action |
|---|---|
| `\href{url}{text}` | `arg:1` — emits the link text, discards the URL |
| `\url` | `skip` |
| `\hyperref`, `\hyperlink`, `\hypertarget` | `arg:1` |
| `\nolinkurl`, `\urlstyle` | `skip` |

#### Graphics and floats

| Command | Action |
|---|---|
| `\includegraphics` | `skip` |
| `\caption` | `arg:0` — caption text is included |
| `\captionof` | `arg:1` |
| `\subcaption` | `arg:0` |
| `\listoffigures`, `\listoftables`, `\tableofcontents` | `skip` |

#### Preamble and layout (all `skip_args`)

`\documentclass`, `\usepackage`, `\geometry`, `\pagestyle`, `\thispagestyle`, `\pagenumbering`, `\setcounter`, `\addtocounter`, `\stepcounter`, `\newcounter`, `\newcommand`, `\renewcommand`, `\providecommand`, `\newenvironment`, `\renewenvironment`, `\newtheorem`, `\theoremstyle`, `\setlength`, `\addtolength`, `\settowidth`, `\linespread`, `\fontsize`, `\bibliographystyle`, and others.

Note: `\newcommand` and friends are listed here as a safety net. Their actual expansion happens in Pass 0, before the walker ever sees them.

#### Miscellaneous

| Command | Action | Notes |
|---|---|---|
| `\today` | `marker:[DATE]` | |
| `\maketitle`, `\makeindex`, `\printindex`, `\printbibliography` | `skip` | |
| `\and` | `text: and ` | used in author lists |
| `\protect`, `\relax`, `\ignorespaces`, `\expandafter` | `skip` | |
| `\ensuremath` | `inline_math` | argument parsed as inline math |

### 9.3 Built-in Environment Table

#### Standard text environments

| Environment | Action |
|---|---|
| `document` | `body` |
| `abstract` | `body+para` |
| `center`, `flushleft`, `flushright` | `body+para` |
| `quote`, `quotation`, `verse` | `body+para` |
| `verbatim`, `verbatim*`, `Verbatim`, `lstlisting`, `minted` | `skip` |
| `alltt` | `body` |

#### List environments

`itemize`, `enumerate`, `description`, `list`, `trivlist`, `compactitem`, `compactenum`, `inparaenum` — all `body`.

#### Theorem-like environments

All use `body+para`: `theorem`, `lemma`, `proposition`, `corollary`, `definition`, `remark`, `example`, `proof`, `conjecture`, `claim`, `observation`, `notation`, `assumption`, `hypothesis`, `exercise`, `problem`, `solution`, `note`, `fact`, `axiom`.

To add a custom theorem environment defined with `\newtheorem`, supply it via `--env-table`.

#### Math environments

All of the following have the body parsed by `_parse_math` (extracting `\text{}` etc.) rather than captured verbatim:

**Display:** `displaymath`, `equation`, `equation*`, `align`, `align*`, `alignat`, `alignat*`, `flalign`, `flalign*`, `gather`, `gather*`, `multline`, `multline*`, `split`, `eqnarray`, `eqnarray*`, `subequations`, `cases`, `pmatrix`, `bmatrix`, `vmatrix`, `Vmatrix`, `Bmatrix`, `smallmatrix`, `array`

**Inline:** `math`

#### Floats and figures

| Environment | Action |
|---|---|
| `figure`, `figure*`, `table`, `table*` | `body` — caption text extracted via `\caption` |
| `tabular`, `tabular*`, `tabularx`, `longtable`, `supertabular` | `skip` — table cell content excluded |
| `sidewaystable`, `sidewaysfigure`, `wrapfigure`, `subfigure`, `minipage` | `body` |

#### Beamer presentation environments

`frame` — `body`; `block`, `alertblock`, `exampleblock` — `body+para`; `columns`, `column`, `overlayarea`, `onlyenv`, `visibleenv` — `body`.

#### Graphics and miscellaneous

`tikzpicture`, `pgfpicture`, `pspicture`, `picture`, `scope`, `lrbox` — all `skip`.

`sloppypar`, `samepage`, `spacing`, `singlespace`, `doublespace`, `onehalfspace` — all `body`.

`titlepage`, `thebibliography`, `theindex`, `filecontents`, `filecontents*` — all `skip`.

---

## 10. Extending the Tables

Every entry in both tables can be added or overridden at runtime by supplying a JSON file via `--cmd-table` or `--env-table`. The override file is merged on top of the built-in table — your entries win on any conflict.

### Override file format

A flat JSON object mapping LaTeX names (no backslash) to action strings:

```json
{
  "todo":       "skip",
  "mynote":     "marker:[NOTE]",
  "highlight":  "arg:0",
  "mytheorem":  "body+para",
  "mycode":     "skip"
}
```

### Typical use cases

**Skip a custom annotation command:**
```json
{ "todo": "skip_args", "fixme": "skip_args", "note": "skip_args" }
```

**Extract text from a custom emphasis command:**
```json
{ "highlight": "arg:0", "important": "arg:0" }
```

**Add a marker for a custom citation command:**
```json
{ "autocite": "marker:[CITE]", "textcite": "marker:[CITE]" }
```

**Register custom theorem environments:**
```json
{ "mytheorem": "body+para", "mylemma": "body+para", "myremark": "body+para" }
```

**Make a custom code environment skip its body:**
```json
{ "mycode": "skip", "pseudocode": "skip", "algorithm": "skip" }
```

### Applying overrides

```bash
python3 python_extract.py paper.tex --cmd-table my_cmds.json --env-table my_envs.json
```

Multiple override files can be applied by merging them into one JSON file before passing them in:

```bash
python3 -c "
import json, sys
merged = {}
for f in sys.argv[1:]:
    merged.update(json.load(open(f)))
print(json.dumps(merged, indent=2))
" cmds_a.json cmds_b.json > merged_cmds.json
python3 python_extract.py paper.tex --cmd-table merged_cmds.json
```

### Dumping the full tables for inspection

```bash
# Pretty-print both tables
python3 python_extract.py --dump-tables

# Save to file for editing
python3 python_extract.py --dump-tables > tables.json
```

---

## 11. Unknown Command and Environment Policies

When the walker encounters a command or environment not found in the dispatch tables, it applies the policy set by `--unknown-cmd` or `--unknown-env`.

### `--unknown-cmd` (default: `args`)

| Policy | Effect |
|---|---|
| `skip` | Produce nothing. The command token is consumed but no arguments are read. |
| `marker` | Emit `[CMD: \name]` as a plain-text placeholder. No arguments are consumed. |
| `args` | Greedily consume all following brace-delimited arguments and recursively scan them as text. This is the safest default: text inside unknown commands is preserved. |

### `--unknown-env` (default: `body`)

| Policy | Effect |
|---|---|
| `skip` | Consume the entire environment body and produce nothing. |
| `marker` | Emit `[ENV: name]`, recursively scan the body, then emit `[/ENV: name]`. |
| `body` | Recursively scan the environment body as normal text. This is the safest default. |

### Discovering what is unknown

Use `--show-unknown` to get a ranked report of everything the tool did not recognise:

```bash
python3 python_extract.py paper.tex --show-unknown
```

The summary section of the output will include, for example:

```
Unknown commands (top 20):
  \cref                          14×
  \nomenclature                   8×
  \todo                           5×

Unknown environments:
  algorithm                       3×
  lstlisting                      1×
```

Use this report to decide which entries to add to your `--cmd-table` or `--env-table` override file.

---

## 12. Data Structures

### `TextFragment`

The atomic unit of extracted content. Every `TextFragment` has four fields:

| Field | Type | Description |
|---|---|---|
| `kind` | `"text"` \| `"inline_math"` \| `"display_math"` | Content type |
| `content` | `str` | For `text`: plain prose (Unicode, no LaTeX markup). For math: the verbatim LaTeX source of the expression, without its surrounding delimiters. |
| `language` | `str` | BCP-47 tag of the language active when this fragment was produced. |
| `context` | `str` | Structural location: `"body"`, `"paragraph"`, `"heading-1"` … `"heading-6"`, `"blockquote"`. |

### `ExtractedDocument`

Aggregates all fragments from one source file.

| Field / Method | Description |
|---|---|
| `source_file` | Absolute path of the input `.tex` file as a string. |
| `default_lang` | BCP-47 tag of the document's base language. |
| `fragments` | Ordered list of `TextFragment` objects in document order. |
| `fragments_for(lang)` | Returns the sub-list for a given BCP-47 tag. |
| `all_languages()` | Returns all BCP-47 tags found, in order of first appearance. |
| `text_only(lang=None)` | Renders plain text, replacing math with placeholders. If `lang` is `None`, covers all languages. |
| `math_only(lang=None)` | Renders a numbered listing of all math expressions. |
| `annotated(lang=None)` | Renders text with math expressions replaced by labelled markers carrying the original LaTeX source. |
| `to_json()` | Serialises the full document to a JSON string. |

---

## 13. Using the Tool as a Library

All public functions and classes are importable directly:

```python
import sys
sys.path.insert(0, "/path/to/tool")
import python_extract as te
from pathlib import Path

# Full pipeline from a file
doc, unknown_cmds, unknown_envs = te.extract(
    tex_path        = Path("paper.tex"),
    babel_map       = te._load_aux_map("BCP-47_Babel_mapping") or te._default_babel_map(),
    polyglossia_map = te._load_aux_map("BCP-47_Polyglossia_mapping") or te._default_polyglossia_map(),
    default_lang    = "en",
    cmd_table       = dict(te.COMMAND_TABLE),
    env_table       = dict(te.ENVIRONMENT_TABLE),
    unknown_cmd     = "args",
    unknown_env     = "body",
    show_unknown    = True,
)

# Supply pre-expanded source (e.g. from latexpand) directly
lx = te.find_latexpand(None)
if lx:
    expanded = te.run_latexpand(Path("main.tex"), lx, [])
    doc, _, _ = te.extract(
        tex_path = Path("main.tex"),
        babel_map = te._default_babel_map(),
        polyglossia_map = te._default_polyglossia_map(),
        default_lang = "en",
        cmd_table = dict(te.COMMAND_TABLE),
        env_table = dict(te.ENVIRONMENT_TABLE),
        src = expanded,   # skip the file read; use this string instead
    )

# Access results
print(doc.all_languages())           # ['en', 'fr']
print(doc.text_only("en"))           # English prose
print(doc.math_only("fr"))           # French math
data = doc.to_json()                 # full JSON string

# Run individual passes
src = Path("paper.tex").read_text(encoding="utf-8")
expanded, n_macros = te.expand_user_macros(src)
chunks = te.chunk_by_language(
    expanded,
    te._default_babel_map(),
    te._default_polyglossia_map(),
    "en",
)

# Walk a single snippet
walker = te.TokenWalker(
    language     = "en",
    lang_map     = {**te._default_polyglossia_map(), **te._default_babel_map()},
    cmd_table    = dict(te.COMMAND_TABLE),
    env_table    = dict(te.ENVIRONMENT_TABLE),
    unknown_cmd  = "args",
    unknown_env  = "body",
    show_unknown = False,
)
fragments = walker.walk(r"Let $f \colon \mathbb{R}^n \to \mathbb{R}^n$ \text{ be continuous}.")
for f in fragments:
    print(f.kind, repr(f.content))

# Load a custom mapping file
custom_babel = te.load_mapping(Path("my_babel_map.txt"))

# Load a table override
cmd_table = te.load_table_override(Path("my_cmds.json"), dict(te.COMMAND_TABLE))

# Write output files
written = te.write_outputs(doc, "paper", Path("./out"), "all")
```

---

## 14. Known Limitations

**`\input` and `\include` are not followed in native mode.** If a document
splits its content across multiple files using `\input{chapter1}`, the
included file is not read when running without `--latexpand`. Use
`--latexpand` to expand multi-file documents automatically:

```bash
python3 python_extract.py main.tex --latexpand
```

If `latexpand` is not available, pre-expand manually and process the result:

```bash
latexpand main.tex > expanded.tex
python3 python_extract.py expanded.tex
```

**Macro expansion is limited to simple forms.** `\newcommand` with optional default arguments (`\newcommand{\cmd}[2][default]{…}`) is not expanded. Macros that expand to `\begin{...}` or `\end{...}` are deliberately skipped to protect environment detection.

**Accent commands yield the base letter only.** `\'e` becomes `e`, not `é`. The accent itself is discarded because the tool has no Unicode composition table built in. If correct accented characters are needed in the output, either use direct Unicode input in the `.tex` source (which passes through unchanged) or post-process the output with a Unicode normaliser.

**Tabular content is excluded by default.** All `tabular`, `tabular*`, `tabularx`, `longtable`, and `supertabular` environments are set to `skip`. Table cell content is typically too structurally fragmented to reassemble into coherent prose. To include it, override the action:

```json
{ "tabular": "body", "tabularx": "body" }
```

**Footnote text is excluded.** `\footnote{...}` is set to `skip`. To include footnote text, add `"footnote": "arg:0"` to your command override file.

**`\babelprovide` and `\setmainlanguage` are preamble declarations, not switches.** They configure the language system but do not switch the active language in the document body. They are correctly ignored by the language chunker.

**User-defined macros that call other user-defined macros expand only up to 10 rounds.** This limit (`MAX_EXPANSION_DEPTH = 10`) prevents infinite loops in pathological inputs. It can be raised by editing the constant in the source.

**Deeply nested `\textLANG{...}` commands with a language name not in the mapping table** are treated as unknown commands and fall through to the `--unknown-cmd` policy rather than triggering a language switch.
