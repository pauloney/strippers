# `latex_tom_extract.pl` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements](#2-requirements)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Processing Pipeline](#6-processing-pipeline)
   - 6.1 [Pre-pass 0 — latexpand (optional)](#61-pre-pass-0--latexpand-optional)
   - 6.2 [Pre-pass 1 — Math Delimiter Normalisation](#62-pre-pass-1--math-delimiter-normalisation)
   - 6.3 [Pre-pass 2 — Comment Stripping](#63-pre-pass-2--comment-stripping)
   - 6.4 [Pre-pass 3 — Todo Stripping](#64-pre-pass-3--todo-stripping)
   - 6.5 [Pre-pass 3b — Declaration Stripping](#65-pre-pass-3b--declaration-stripping)
   - 6.6 [Pre-pass 4 — Decommand](#66-pre-pass-4--decommand)
   - 6.7 [Pass 0 — Macro Expander](#67-pass-0--macro-expander)
   - 6.8 [Pass 1 — Language Chunker](#68-pass-1--language-chunker)
   - 6.9 [Pass 2 — LaTeX::TOM Parse](#69-pass-2--latextom-parse)
   - 6.10 [Pass 3 — Tree Walker](#610-pass-3--tree-walker)
7. [Language Switching](#7-language-switching)
8. [Language Mapping Files](#8-language-mapping-files)
9. [Dispatch Tables](#9-dispatch-tables)
   - 9.1 [Action Reference](#91-action-reference)
   - 9.2 [Built-in Command Table](#92-built-in-command-table)
   - 9.3 [Built-in Environment Table](#93-built-in-environment-table)
10. [Extending the Tables](#10-extending-the-tables)
11. [Unknown Command and Environment Policies](#11-unknown-command-and-environment-policies)
12. [Data Structures](#12-data-structures)
13. [Known Limitations](#13-known-limitations)

---

## 1. Overview

`latex_tom_extract.pl` reads a LaTeX source file and produces clean, structured
extracts of its content, separated by type and by language:

- **Plain text** per language, with mathematics replaced by short placeholders.
- **Mathematics** per language, numbered and labelled as inline or display, with
  any embedded `\text{...}` content already extracted out.
- **Annotated text** per language, where each math expression is replaced by a
  labelled marker carrying the original LaTeX source.
- **Structured JSON** covering the complete document across all languages and
  fragment types.

Unlike the pure-Perl stripper (`perl_extract.pl`), this tool delegates the
actual LaTeX parsing to **LaTeX::TOM** — a Perl module that builds a proper
node tree from the source. Every node in the tree carries `math=1` or
`plain=1` flags, which gives principled text/math separation without any
heuristic scanning.

### Advantages over the pure-Perl stripper

- LaTeX::TOM handles complex argument structures (nested braces, optional
  arguments, starred forms) more robustly than a hand-written tokeniser.
- The `math=1` flag on every node means math regions are identified
  structurally, not by delimiter parity. A stray `$` in a comment cannot
  corrupt a math region.
- `\def` and `\newcommand` definitions can be applied by the parser itself
  (via the `apply_mappings` flag) in addition to the pre-pass macro expander.

### Relationship to `perl_extract.pl`

The two tools share the same language chunker logic, the same output file
naming convention, the same JSON schema, and the same dispatch table action
strings. The primary differences are the parsing engine (LaTeX::TOM vs a
hand-written tokeniser), the dependency on a CPAN module, and the set of
pre-processing passes that are needed to make LaTeX::TOM produce clean output.

---

## 2. Requirements

| Dependency | Version | Notes |
|---|---|---|
| Perl | ≥ 5.14 | Uses `//` defined-or operator and `use open` |
| `LaTeX::TOM` | Any recent | Install with `cpanm LaTeX::TOM` or `apt install liblatex-tom-perl` |
| `JSON::PP` | Core since Perl 5.14 | For JSON output; no installation needed |
| `List::Util` | Core | For `any()` |

`latexpand` is optional but recommended for multi-file documents (see
[Section 6.1](#61-pre-pass-0--latexpand-optional)).

---

## 3. Quick Start

### Basic extraction

```bash
perl latex_tom_extract.pl paper.tex
```

Writes all output formats into the same directory as `paper.tex`.

### Specify an output directory

```bash
perl latex_tom_extract.pl paper.tex --output-dir ./extracted
```

### Multilingual document

```bash
perl latex_tom_extract.pl thesis.tex \
    --default-lang en \
    --output-dir   ./out
```

The BCP-47 mapping files are found automatically from the shared `Aux/`
directory. For a document containing English and French, this produces:

```
out/thesis.en.txt
out/thesis.en.math.txt
out/thesis.en.annotated.txt
out/thesis.fr.txt
out/thesis.fr.math.txt
out/thesis.fr.annotated.txt
out/thesis.extracted.json
```

### Plain text only

```bash
perl latex_tom_extract.pl paper.tex --format plain
```

### Discover unknown commands

```bash
perl latex_tom_extract.pl paper.tex --show-unknown
```

### Inspect the built-in tables

```bash
perl latex_tom_extract.pl --dump-tables
```

### Disable latexpand (force native file read)

```bash
perl latex_tom_extract.pl paper.tex --no-latexpand
```

### Add custom command and environment rules

```bash
perl latex_tom_extract.pl paper.tex \
    --cmd-table my_cmds.json \
    --env-table my_envs.json
```

---

## 4. Command-Line Reference

```
perl latex_tom_extract.pl [OPTIONS] input.tex
```

### Positional argument

| Argument | Description |
|---|---|
| `input.tex` | Path to the `.tex` file to process. Required (unless `--dump-tables` is used). |

### Options

| Option | Default | Description |
|---|---|---|
| `--output-dir DIR` | Same directory as `input.tex` | Directory for all output files. Created if it does not exist. |
| `--format FORMAT` | `all` | Output format. One of `plain`, `annotated`, `json`, `all`. See [Section 5](#5-output-files). |
| `--default-lang LANG` | `en` | BCP-47 tag for the document's base language. |
| `--babel-map FILE` | `Aux/BCP-47_Babel_mapping` | Babel language → BCP-47 mapping file. Overrides the shared `Aux/` file. |
| `--polyglossia-map FILE` | `Aux/BCP-47_Polyglossia_mapping` | Polyglossia language → BCP-47 mapping file. |
| `--unknown-cmd POLICY` | `recurse` | Policy for commands not in the table. One of `skip`, `marker`, `recurse`. |
| `--unknown-env POLICY` | `body` | Policy for environments not in the table. One of `skip`, `marker`, `body`. |
| `--cmd-table FILE` | | JSON file with entries to add or override in `COMMAND_TABLE`. |
| `--env-table FILE` | | JSON file with entries to add or override in `ENVIRONMENT_TABLE`. |
| `--show-unknown` | | Print a ranked list of unrecognised commands and environments at the end. |
| `--dump-tables` | | Print the built-in tables as JSON and exit. |
| `--no-latexpand` | | Skip `latexpand` even if it is available on `PATH`. Read the file directly. |
| `--latexpand-bin PATH` | Search `PATH` | Explicit path to the `latexpand` executable. |
| `--latexpand-opts OPTS` | | Extra options passed verbatim to `latexpand`. |

### Examples

```bash
# Produce only the annotated format
perl latex_tom_extract.pl paper.tex --format annotated

# Override the default language to Portuguese
perl latex_tom_extract.pl thesis.tex --default-lang pt

# Skip unknown commands; mark unknown environments
perl latex_tom_extract.pl paper.tex --unknown-cmd skip --unknown-env marker

# Add custom rules
perl latex_tom_extract.pl paper.tex --cmd-table my_cmds.json

# Force native file read (no latexpand)
perl latex_tom_extract.pl paper.tex --no-latexpand

# Use a specific latexpand binary
perl latex_tom_extract.pl paper.tex \
    --latexpand-bin /usr/local/texlive/2024/bin/latexpand \
    --latexpand-opts "--makeatletter"
```

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the
base name of the input file (without `.tex`) and `TAG` is the BCP-47 language
tag. BCP-47 hyphens are preserved literally: `thesis.pt-BR.txt`.

A file is only written if it would contain non-whitespace content.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Inline math is replaced by ` [...] `. Display math is replaced by `[... display math ...]`. Text extracted from `\text{...}` and `\mbox{...}` inside math is included in the prose. |
| `STEM.TAG.math.txt` | All math expressions for that language, numbered sequentially. Inline expressions appear as `[inline N]  $  source  $`. Display expressions appear as `[display N]` followed by `\[ source \]`. |

### `--format annotated`

| File | Contents |
|---|---|
| `STEM.TAG.annotated.txt` | Prose for that language with each math expression replaced by a labelled marker: `[INLINE_MATH_N: source]` or `[DISPLAY_MATH_N: source]`. |

### `--format json`

| File | Contents |
|---|---|
| `STEM.extracted.json` | A single file covering all languages and all fragment types. See the JSON schema in the `python_extract.py` manual — the schema is identical across all tools in the family. |

### `--format all` (default)

Produces all of the above.

---

## 6. Processing Pipeline

The tool applies several pre-processing passes to the raw source before handing
it to LaTeX::TOM. This is necessary because LaTeX::TOM is fragile in the
presence of certain constructs — comments, complex annotation commands, bare
font declarations — that appear routinely in real documents but confuse the
parser. The pre-passes clean the source so that LaTeX::TOM can concentrate on
the structure.

```
 Input .tex file
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 0 — latexpand (optional)
        │  Expands \input / \include and strips comments.
        │  Falls back to native file read if not found.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 1 — Math delimiter normalisation
        │  \(...\) -> $...$   \[...\] -> $$...$$
        │  (NOTE: direction is reversed vs. other tools —
        │   LaTeX::TOM expects $ delimiters)
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 2 — Comment stripping
        │  Removes % comments (skipped if latexpand did it).
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 3 — Todo stripping
        │  Removes \todo{}, \fixme{}, etc.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 3b — Declaration stripping
        │  Removes bare font/style declarations.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass 4 — Decommand
        │  Resolves commands with complex argument
        │  structures that TOM cannot parse cleanly.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 0 — Macro expander
        │  Collects \newcommand definitions and expands
        │  them throughout the source.
        │ ─────────────────────────────────────────────────
        │
        │  Preamble strip
        │  Everything before \begin{document} is discarded.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 1 — Language chunker
        │  Splits the source into (bcp47, snippet) pairs.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 2+3 — LaTeX::TOM parse + tree walk
        │  Each monolingual snippet is parsed by TOM.
        │  The resulting node tree is walked to produce
        │  TextFragment objects.
        │ ─────────────────────────────────────────────────
        │
        ▼
  → STEM.TAG.txt
  → STEM.TAG.math.txt
  → STEM.TAG.annotated.txt
  → STEM.extracted.json
```

### 6.1 Pre-pass 0 — latexpand (optional)

By default, the tool tries to find `latexpand` on `PATH` and uses it to expand
`\input` / `\include` references and strip `%` comments in one step. This is
the recommended mode for multi-file documents.

If `latexpand` is not found, or fails, the tool falls back to reading the file
directly. Supply `--no-latexpand` to skip this search entirely and always read
the file directly.

`latexpand` is a Perl script distributed with TeX Live. Use `--latexpand-bin`
to give an explicit path, and `--latexpand-opts` to pass extra arguments (e.g.
`"--makeatletter"` for documents that use `@` in command names).

The summary block reports whether latexpand was used:

```
latexpand         : yes
```

or:

```
latexpand         : no (fallback)
```

**Why latexpand is the default here, unlike in `perl_extract.pl`.** The
pure-Perl stripper has its own reliable `\input` expander and uses latexpand
only when explicitly requested. This tool uses it by default because
LaTeX::TOM's `read_inputs=0` flag is set — TOM does not follow `\input`
references. Without latexpand, multi-file documents would produce incomplete
output silently.

### 6.2 Pre-pass 1 — Math Delimiter Normalisation

**Note: the direction of this normalisation is the reverse of `perl_extract.pl`
and `python_extract.py`.**

Those tools convert `$...$` → `\(...\)` because they prefer unambiguous
open/close delimiters. This tool converts in the opposite direction:

| Input form | Normalised to |
|---|---|
| `\(...\)` | `$...$` |
| `\[...\]` | `$$...$$` |
| `$...$` | unchanged |
| `$$...$$` | unchanged |

The reason is specific to LaTeX::TOM: the parser is fragile when it encounters
`\[` directly adjacent to non-whitespace characters (e.g. `text\[x=1\]more`),
which is a pattern that sometimes appears in real documents. Converting to `$$`
first makes TOM parse those cases reliably.

This means that in this tool, `$...$` remains the internal representation
throughout the pipeline — unlike the other tools, where `\(...\)` is the
normalised form. The implications are:

- The language chunker and tree walker both work with `$` delimiters.
- The tokeniser in TOM handles the parity tracking that the other tools
  avoid by using unambiguous delimiters.
- LaTeX::TOM's `math=1` node flag is the primary mechanism for identifying
  math content, not delimiter scanning — so the parity ambiguity of `$` is
  handled by the parser, not the pre-pass.

### 6.3 Pre-pass 2 — Comment Stripping

`%` comments are removed line by line, unless `latexpand` already did this in
Pre-pass 0. A `%` not preceded by an odd number of backslashes starts a comment
that extends to the end of the line. The newline itself is preserved.

### 6.4 Pre-pass 3 — Todo Stripping

Annotation commands commonly used during document preparation are removed along
with their brace arguments:

```
\todo{...}    \TODO{...}    \fixme{...}    \FIXME{...}
\missingfigure{...}         \listoftodos
```

These commands are removed before the TOM parse because they sometimes contain
content (URLs, special characters, markdown-style formatting) that confuses the
LaTeX::TOM parser. Removing them early produces cleaner output with no loss of
extractable prose.

### 6.5 Pre-pass 3b — Declaration Stripping

Bare font and style declaration commands that take no argument are removed:

```
\bfseries  \mdseries  \itshape  \upshape  \slshape  \scshape
\rmfamily  \sffamily  \ttfamily  \normalfont
\tiny  \scriptsize  \footnotesize  \small  \normalsize
\large  \Large  \LARGE  \huge  \Huge
\displaystyle  \textstyle  \centering  \raggedright  \raggedleft
\noindent  \indent  \sloppy  \fussy
```

These are typically used inside brace groups (`{\bfseries text}`) and cause
TOM to misidentify the surrounding text as a command argument. Removing the
declarations before parsing prevents this misidentification.

Additionally, `\item`'s optional label argument (`\item[label]`) is stripped,
`\begin{center}` / `\end{center}` wrappers are removed (their content is
kept), `\begin{tikzpicture}...\end{tikzpicture}` environments are removed
entirely, and ellipsis commands (`\ldots`, `\dots`, `\cdots`) are replaced
with literal `...`.

### 6.6 Pre-pass 4 — Decommand

Some commands with complex argument structures cannot be parsed reliably by
LaTeX::TOM because of the way TOM's argument scanner works. This pre-pass
resolves those commands with simple string replacement before TOM sees them.

Four policies are applied:

| Policy | Effect | Commands |
|---|---|---|
| `keep` | Emit the first brace argument; discard the rest | `\footnote`, `\footnotetext`, `\endnote`, `\marginpar`, `\margintext` |
| `drop` | Emit nothing (discard command and all arguments) | `\cite`, `\textcite`, `\parencite`, `\label`, `\index`, `\input`, `\include`, and others |
| `last` | Emit the last brace argument | `\textcolor`, `\colorbox`, `\mathcolor`, `\nomenclaturepr`, `\nomenclaturesol` |
| `skip:N` | Skip the first N arguments; emit the rest | `\fcolorbox` (skip 2) |

This pre-pass runs on the raw string before TOM parsing and uses a simple
balanced-brace scanner rather than a full parser.

### 6.7 Pass 0 — Macro Expander

`\newcommand`, `\renewcommand`, and `\providecommand` definitions are collected
and expanded throughout the source, up to 10 rounds to handle macros that
call other macros. This is the same expander as in `perl_extract.pl` and
`python_extract.py`.

After expansion, everything before `\begin{document}` is discarded.

### 6.8 Pass 1 — Language Chunker

The source is split into `(bcp47_tag, tex_snippet)` pairs using the same six
language-switching constructs as all other tools in the family. See
[Section 7](#7-language-switching) for the full list.

Large chunks (over 20,000 characters) are further split at paragraph boundaries
so that LaTeX::TOM never has to parse an excessively large snippet. Each
sub-chunk receives the same language tag as its parent.

### 6.9 Pass 2 — LaTeX::TOM Parse

Each `(bcp47_tag, snippet)` pair is parsed by `LaTeX::TOM->new(2, 0, 1)`:

- `warn_level=2` — print errors to stderr but do not die on parse errors.
- `read_inputs=0` — do not follow `\input` / `\include`; latexpand has already
  done this.
- `apply_mappings=1` — apply LaTeX::TOM's own mapping rules (in practice this
  has little effect on `\newcommand` expansion, which is handled by Pass 0).

If TOM fails to parse a chunk, a warning is printed and that chunk is skipped.
The remaining chunks are still processed.

### 6.10 Pass 3 — Tree Walker

The `Walker` package walks the LaTeX::TOM node tree and produces `TextFragment`
objects. At each node the walker checks:

1. **Node type `TEXT` with `math=0`** — emit as a text fragment. Collapse
   runs of whitespace.
2. **Node type `TEXT` with `math=1`** — capture as a math fragment. Scan for
   `\text{...}` and similar commands (see the `MATH_TEXT_CMDS` set) and
   extract their arguments as text. The surrounding math is emitted as
   inline or display depending on the enclosing environment.
3. **Node type `ENVIRONMENT`** — look up the environment name in
   `ENVIRONMENT_TABLE` and apply the action (`body`, `body+para`, `skip`,
   `lang`, etc.).
4. **Node type `COMMAND`** — look up in `COMMAND_TABLE` and apply the action
   (`arg:0`, `heading:N`, `skip`, `marker:TEXT`, etc.).
5. **Node type `COMMENT`** — skip (already stripped in Pre-pass 2, but any
   residual comment nodes are silently discarded here too).

The walker propagates structural context (`body`, `paragraph`, `heading-N`)
through a context variable that is updated by heading commands and restored
after each heading.

---

## 7. Language Switching

The language chunker recognises all six standard language-switching constructs
from both Babel and Polyglossia. These are the same constructs handled by all
other tools in the family:

| Construct | Package | Language location |
|---|---|---|
| `\selectlanguage{lang}` | Both | First argument |
| `\begin{otherlanguage}{lang}` | Babel | Second argument |
| `\begin{otherlanguage*}{lang}` | Babel | Second argument |
| `\foreignlanguage{lang}{text}` | Babel | First argument |
| `\begin{lang}` / `\end{lang}` | Polyglossia | Environment name |
| `\textlang{text}` | Polyglossia | Command name suffix |

The chunker uses a single compiled regex that matches all six forms in one
pass, using named capture groups to distinguish which form fired. This is
more efficient for large documents than the character-by-character approach
used in the Python tools.

---

## 8. Language Mapping Files

LaTeX language names are resolved to BCP-47 tags via mapping files in the
shared `Aux/` directory one level above the script. The loading priority is:

1. **Explicit flag** — `--babel-map FILE` or `--polyglossia-map FILE`.
2. **Shared `Aux/` files** — `Aux/BCP-47_Babel_mapping` and
   `Aux/BCP-47_Polyglossia_mapping` (loaded automatically).
3. **Built-in fallback table** — 27 common languages compiled into the tool.

The file format is two whitespace-separated columns (LaTeX name, BCP-47 tag),
one per line, with `#` comments. See the `python_extract.py` manual Section 8
for the full format description and the built-in fallback table listing —
both are identical across all tools in the family.

---

## 9. Dispatch Tables

Every LaTeX command and environment has an entry in `COMMAND_TABLE` or
`ENVIRONMENT_TABLE` mapping it to an action string. The action strings are
a superset of those in `perl_extract.pl`, with a few additions specific to
LaTeX::TOM's tree-walk context.

### 9.1 Action Reference

#### For commands

| Action | Effect |
|---|---|
| `skip` | Produce nothing. The command and its arguments are discarded. |
| `arg:N` | Emit the Nth brace argument (0-indexed). |
| `last` | Emit the last brace argument. |
| `skip:N` | Skip the first N arguments; emit the rest. |
| `heading:N` | Set context to `heading-N`, emit `\n\n`, recurse into first argument, emit `\n`, restore context. |
| `text:LITERAL` | Emit the literal string after the colon. No argument consumed. |
| `marker:TEXT` | Emit `[TEXT]` as a plain-text placeholder. |
| `space` | Emit a single space. |
| `newline` | Emit `\n`. |
| `para` | Emit `\n\n`. |
| `item` | Emit `\n`. |

#### For environments

| Action | Effect |
|---|---|
| `skip` | Consume the entire environment body and produce nothing. |
| `body` | Recursively walk the environment body. |
| `body+para` | Walk the body, surrounded by paragraph breaks. |
| `body:skip1` | Skip the first argument after `\begin{env}`, then walk the body. Used for `minipage` and `subfigure` which take a mandatory width argument. |
| `lang` | Language switch environment; resolved dynamically by the language chunker. |

### 9.2 Built-in Command Table

The command table covers the same categories as `python_extract.py` and
`perl_extract.pl`: document structure, font formatting, references, special
characters, hyperref commands, graphics, and preamble commands. See the
`python_extract.py` manual Section 9.2 for the full listings — the entries
are nearly identical.

Differences specific to this tool:

- `\footnote` uses `arg:0` (emit the footnote text) rather than `skip`,
  because `decommand` (Pre-pass 4) already removes footnotes when they
  contain problematic content. In practice this means footnote text appears
  in the output by default.
- `\textcolor`, `\colorbox`, `\mathcolor` use `last` (emit the last
  argument, which is the coloured text).
- `\fcolorbox` uses `skip:2` (skip the two colour arguments, emit the text).
- `\semibold` uses `skip` (bare declaration, no argument).

### 9.3 Built-in Environment Table

The environment table covers the same set as `python_extract.py`. Differences:

- `minipage` and `subfigure` use `body:skip1` to skip the width/position
  argument before walking the body.
- `otherlanguage` and `otherlanguage*` use `lang` — they are resolved at
  chunking time, not walk time.
- All named math environments (`equation`, `align`, `gather`, etc.) are
  handled by TOM's `math=1` flag rather than by an explicit environment
  table entry, so they do not appear in `ENVIRONMENT_TABLE`.

---

## 10. Extending the Tables

Supply a JSON override file via `--cmd-table` or `--env-table`. The file is
merged on top of the built-in table — your entries win on any conflict.

```json
{
  "mytheorem": "body+para",
  "mynote":    "skip",
  "highlight": "arg:0",
  "autocite":  "skip"
}
```

```bash
perl latex_tom_extract.pl paper.tex --cmd-table my_cmds.json
```

To inspect the full built-in tables:

```bash
perl latex_tom_extract.pl --dump-tables
```

---

## 11. Unknown Command and Environment Policies

### `--unknown-cmd` (default: `recurse`)

| Policy | Effect |
|---|---|
| `skip` | Produce nothing. The command is discarded with no arguments consumed. |
| `marker` | Emit `[CMD: \name]` as a placeholder. |
| `recurse` | Recurse into the first brace argument as text. This is the safest default: text inside unknown commands is preserved. |

### `--unknown-env` (default: `body`)

| Policy | Effect |
|---|---|
| `skip` | Consume the entire environment body and produce nothing. |
| `marker` | Emit `[ENV: name]`, walk the body, then emit `[/ENV: name]`. |
| `body` | Walk the environment body as normal text. |

Use `--show-unknown` to see a ranked report of everything the tool did not
recognise, in the same format as `python_extract.py`.

---

## 12. Data Structures

Fragment fields and the `ExtractedDocument` structure are identical to those
of all other tools in the family. See the `python_extract.py` manual
Section 12 for the full field-by-field description.

The one implementation difference is that fragments are Perl hashrefs rather
than Python dataclasses:

```perl
{
    kind     => 'text',          # 'text' | 'inline_math' | 'display_math'
    content  => 'some prose',    # plain text, or verbatim LaTeX math source
    language => 'en',            # BCP-47 tag
    context  => 'paragraph',     # 'body' | 'paragraph' | 'heading-N'
}
```

---

## 13. Known Limitations

**LaTeX::TOM must succeed for any output to be produced.** If TOM's parser
fails on a chunk (e.g. because of a deeply malformed environment nesting), that
chunk is silently skipped and a warning is printed. Unlike the pure-Perl
stripper, there is no character-level fallback for a failed TOM parse.

**Math delimiter normalisation goes in the opposite direction from the other
tools.** `perl_extract.pl` and `python_extract.py` normalise `$...$` →
`\(...\)`. This tool normalises `\(...\)` → `$...$`. This is required by
LaTeX::TOM's expectations and means that the intermediate source representation
in this tool always uses `$` delimiters internally. Documents that authors have
already written using `\(...\)` will work correctly — they are converted before
parsing — but this difference is worth noting when comparing intermediate
debug output between tools.

**Large documents may be slow.** LaTeX::TOM parses each chunk independently
with a Perl-level parser. Large documents are split into 20,000-character
sub-chunks at paragraph boundaries to keep individual parse times reasonable,
but very large documents will still take longer than the pure-Perl or Python
strippers.

**The decommand pre-pass uses string matching, not a full parser.** Pre-pass 4
resolves a fixed list of problematic commands with a balanced-brace scanner.
If a listed command appears inside a verbatim environment or in a context where
it should be treated differently, the pre-pass may remove it incorrectly.

**`\input` and `\include` are not followed in native mode.** When `--no-latexpand`
is given and `latexpand` is not available, included files are not read. Unlike
`perl_extract.pl`, this tool has no built-in `\input` expander. Use `latexpand`
(the default when available) for multi-file documents.

**Custom `\newtheorem` environments are not automatically recognised.** They
must be added to a `--env-table` JSON file with `body+para` action. This is
the same limitation as in the pure-Python stripper.

**Footnote text appears in the output by default.** The `\footnote` command
uses `arg:0` in the command table, which includes footnote content in the main
text stream. In `python_extract.py` and `perl_extract.pl`, footnotes are
excluded by default. Override with `--cmd-table '{"footnote":"skip"}'` if
footnote exclusion is needed.
