# `perl_extract.pl` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements](#2-requirements)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Processing Pipeline](#6-processing-pipeline)
   - 6.1 [Pre-pass — Input Expansion](#61-pre-pass--input-expansion)
     - 6.1.1 [Native expansion (default)](#611-native-expansion-default)
     - 6.1.2 [latexpand expansion](#612-latexpand-expansion)
     - 6.1.3 [Choosing between the two](#613-choosing-between-the-two)
   - 6.2 [Pass 0 — Comment Stripping](#62-pass-0--comment-stripping)
   - 6.3 [Pass 1 — Preamble Stripping](#63-pass-1--preamble-stripping)
   - 6.4 [Pass 1b — Math Delimiter Normaliser](#64-pass-1b--math-delimiter-normaliser)
   - 6.5 [Pass 2 — Tokeniser](#65-pass-2--tokeniser)
   - 6.6 [Pass 3 — Token-Stream Walker](#66-pass-3--token-stream-walker)
   - 6.7 [Pass 4 — Conversion Table](#67-pass-4--conversion-table)
   - 6.8 [Pass 5 — Math/Text Split](#68-pass-5--mathtext-split)
7. [Language Switching](#7-language-switching)
8. [Language Mapping Files](#8-language-mapping-files)
9. [Built-in Configuration Tables](#9-built-in-configuration-tables)
   - 9.1 [remove-no-content](#91-remove-no-content)
   - 9.2 [remove-with-content](#92-remove-with-content)
   - 9.3 [eliminate-commands-only](#93-eliminate-commands-only)
   - 9.4 [eliminate-commands-with-content](#94-eliminate-commands-with-content)
   - 9.5 [eliminate-environments-only](#95-eliminate-environments-only)
   - 9.6 [eliminate-environments-plus-options](#96-eliminate-environments-plus-options)
   - 9.7 [eliminate-environments-all](#97-eliminate-environments-all)
   - 9.8 [text-to-be-preserved](#98-text-to-be-preserved)
   - 9.9 [replace-commands](#99-replace-commands)
   - 9.10 [active-characters](#910-active-characters)
   - 9.11 [conversion-table](#911-conversion-table)
   - 9.12 [math-delimiters](#912-math-delimiters)
10. [Per-Project Configuration](#10-per-project-configuration)
    - 10.1 [Config File Formats](#101-config-file-formats)
    - 10.2 [Config Directory Cascade](#102-config-directory-cascade)
    - 10.3 [Merge Semantics](#103-merge-semantics)
    - 10.4 [Active Characters — What to Put There and What Not To](#104-active-characters--what-to-put-there-and-what-not-to)
11. [Data Structures](#11-data-structures)
12. [Known Limitations](#12-known-limitations)

---

## 1. Overview

`perl_extract.pl` reads a LaTeX source file and produces clean, structured
extracts of its content, separated by type and by language:

- **Plain text** per language, with mathematics replaced by short placeholders.
- **Mathematics** per language, numbered and labelled as inline or display, with
  any embedded text commands (`\text{...}`, `\mbox{...}`, etc.) already
  extracted out.
- **Annotated text** per language, where each math expression is replaced by a
  labelled marker that also carries the original LaTeX source.
- **Structured JSON** covering the complete document across all languages and
  fragment types.

The tool is **pure Perl** — it requires no external programs and no CPAN
modules beyond those already in the standard distribution. `\input` and
`\include` are followed natively without calling any external tool.

Internally the tool works by lexing the source into a flat token list and then
running a single recursive walker over it. The walker applies all configuration
rules in one pass and handles language switches inline, before splitting the
result into text and math channels.

---

## 2. Requirements

| Dependency | Version | Notes |
|---|---|---|
| Perl | ≥ 5.14 | Uses `//=` defined-or assignment and `use open` |
| `JSON::PP` | Core since Perl 5.14 | Used for JSON output; no installation needed |
| `Getopt::Long` | Core | Used for option parsing; no installation needed |

No CPAN modules need to be installed. The tool runs anywhere Perl 5.14 or
later is available, including all standard Linux, macOS, and Windows (with
Strawberry Perl) environments.

---

## 3. Quick Start

### Basic extraction

```bash
perl perl_extract.pl paper.tex
```

Writes all output formats into the same directory as `paper.tex`.

### Specify an output directory

```bash
perl perl_extract.pl paper.tex --output-dir ./extracted
```

### Multilingual document

```bash
perl perl_extract.pl thesis.tex \
    --default-lang en \
    --output-dir   ./out
```

The BCP-47 mapping files are found automatically from the shared `Aux/`
directory. For a document containing English and Portuguese, this produces:

```
out/thesis.en.txt
out/thesis.en.math.txt
out/thesis.en.annotated.txt
out/thesis.pt.txt
out/thesis.pt.math.txt
out/thesis.pt.annotated.txt
out/thesis.extracted.json
```

### Plain text only

```bash
perl perl_extract.pl paper.tex --format plain
```

### Add a per-project config directory

```bash
perl perl_extract.pl paper.tex --config ./my-project-cfg
```

### Trace config loading for debugging

```bash
perl perl_extract.pl paper.tex --trace
```

### Use latexpand for input expansion

```bash
perl perl_extract.pl paper.tex --latexpand
```

If `latexpand` is on `PATH` it is used for `\input` / `\include` expansion and
comment stripping. Falls back to native expansion with a warning if not found.

### Use latexpand with an explicit path and extra options

```bash
perl perl_extract.pl paper.tex \
    --latexpand \
    --latexpand-bin /usr/local/texlive/2024/bin/latexpand \
    --latexpand-opts "--makeatletter"
```

---

## 4. Command-Line Reference

```
perl perl_extract.pl [OPTIONS] input.tex
```

### Positional argument

| Argument | Description |
|---|---|
| `input.tex` | Path to the `.tex` file to process. Required. |

### Options

| Option | Default | Description |
|---|---|---|
| `--output-dir DIR` | Same directory as `input.tex` | Directory for all output files. Created if it does not exist. |
| `--format FORMAT` | `all` | Output format. One of `plain`, `annotated`, `json`, `all`. See [Section 5](#5-output-files). |
| `--default-lang LANG` | `en` | BCP-47 tag for the document's base language — the language in effect before any switching command. |
| `--config DIR` | | Extra config directory appended to the search cascade. May be repeated to add multiple directories. |
| `--latexpand` | | Use `latexpand` for `\input` / `\include` expansion instead of the native Perl expander. Also strips comments, so Pass 0 is skipped. Falls back to native if `latexpand` is not found or fails. |
| `--no-latexpand` | | Force native expansion even when `latexpand` is on `PATH`. The default; included for explicitness in scripts. |
| `--latexpand-bin PATH` | Search `PATH` | Explicit path to the `latexpand` executable. |
| `--latexpand-opts OPTS` | | Extra options passed verbatim to `latexpand` (e.g. `"--makeatletter"`). |
| `--trace` | | Print verbose messages about which config files are read and which language system was detected. |

### Examples

```bash
# Produce only the annotated format
perl perl_extract.pl paper.tex --format annotated

# Override the default language to French
perl perl_extract.pl article.tex --default-lang fr

# Trace which config files are loaded
perl perl_extract.pl paper.tex --trace --format json

# Add a project-level config dir and write to a specific output dir
perl perl_extract.pl paper.tex --config ./cfg --output-dir ./out

# Add multiple extra config directories
perl perl_extract.pl paper.tex --config ./shared-cfg --config ./project-cfg

# Use latexpand (auto-detected on PATH)
perl perl_extract.pl paper.tex --latexpand

# Use latexpand with an explicit binary path
perl perl_extract.pl paper.tex --latexpand --latexpand-bin /usr/local/bin/latexpand

# Use latexpand with extra options
perl perl_extract.pl paper.tex --latexpand --latexpand-opts "--makeatletter"

# Force native expansion explicitly (the default; useful in scripts for clarity)
perl perl_extract.pl paper.tex --no-latexpand
```

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the
base name of the input file (without `.tex`) and `TAG` is the BCP-47 language
tag. BCP-47 hyphens are preserved literally in filenames: `thesis.pt-BR.txt`,
`thesis.en-GB.txt`.

A file is only written if it would contain non-whitespace content.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Mathematics is replaced by placeholders. Text extracted from inside math commands (`\text{}`, `\mbox{}`, etc.) is included in the prose. |
| `STEM.TAG.math.txt` | All math expressions for that language, numbered sequentially. Inline expressions appear as `[inline N]  $  source  $`. Display expressions appear as `[display N]` followed by `\[ source \]`. |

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
      "context":  "body"         // always "body" in this tool
    },
    {
      "kind":     "display_math",
      "language": "en",
      "content":  "f(x) = x^2",
      "context":  "body"
    }
    // ...
  ],

  "summary": {
    "en": { "text_fragments": 1, "inline_math": 0, "display_math": 1 },
    "fr": { "text_fragments": 1, "inline_math": 0, "display_math": 0 }
  }
}
```

---

## 6. Processing Pipeline

The tool processes each document in a sequence of passes. No external programs
are invoked at any point.

```
 Input .tex file
        │
        ▼ ─────────────────────────────────────────────────
        │  Pre-pass — Input expansion (two modes)
        │
        │  Native (default / --no-latexpand)
        │    expand_inputs() follows \input / \include
        │    in pure Perl. Cycle detection included.
        │
        │  latexpand (--latexpand)
        │    External tool expands \input / \include
        │    AND strips comments in one step.
        │    Falls back to native if not found.
        │ ─────────────────────────────────────────────────
        │
        │  Language system detection
        │  Scans preamble for \usepackage{babel} or
        │  \usepackage{polyglossia}. Loads BCP-47 map.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 0 — Comment stripping
        │  Removes % … end-of-line (escape-aware).
        │  SKIPPED when latexpand succeeded.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 1 — Preamble stripping
        │  Discards everything before \begin{document}
        │  and after \end{document}.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 1b — Math delimiter normaliser
        │  $...$ -> \(...\)   $$...$$ -> \[...\]
        │  All downstream passes see only unambiguous
        │  open/close delimiter pairs.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 2 — Tokeniser
        │  Lexes the body into a flat token list:
        │    command  escaped  { }  [ ]  math_toggle  text
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 3 — Token-stream walker
        │  Applies all configuration-table rules in one
        │  pass. Handles language switches inline.
        │  Extracts \text{} etc. from math mode.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 4 — Conversion table
        │  Active-character substitutions, then Unicode
        │  typographic character normalisation.
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Pass 5 — Math/text split
        │  Re-tokenises the filtered source and routes
        │  each token to the text or math channel.
        │ ─────────────────────────────────────────────────
        │
        ▼
  Fragments assembled per language
  → STEM.TAG.txt
  → STEM.TAG.math.txt
  → STEM.TAG.annotated.txt
  → STEM.extracted.json
```

### 6.1 Pre-pass — Input Expansion

The pre-pass assembles a single source string from the top-level `.tex` file
and all files it references via `\input` or `\include`. Two modes are available,
selected on the command line.

#### 6.1.1 Native expansion (default)

Used when neither `--latexpand` nor `--no-latexpand` is specified, or when
`--no-latexpand` is given explicitly.

The tool's own `expand_inputs()` function recursively follows every `\input`
and `\include` reference. Both brace-delimited and space-delimited argument
forms are accepted:

```latex
\input{chapter1}
\input chapter1
\include{chapters/appendix}
```

If a filename has no extension and a `.tex`-bearing version exists on disk,
`.tex` is appended automatically. Each included file is resolved relative to
the directory of the file that contains the `\input`, so relative paths in
sub-documents work correctly.

Circular references — a file that directly or indirectly includes itself — are
detected and cause a fatal error rather than an infinite loop.

After native expansion, Pass 0 (comment stripping) runs normally.

#### 6.1.2 latexpand expansion

Activated by `--latexpand`. `latexpand` is a Perl script distributed with
TeX Live that recursively reads every file referenced by `\input`, `\include`,
`\subfile`, etc. and concatenates them into a single source string. It also
strips all `%` comments — more reliably than the Python fallback in some edge
cases such as `%` inside `\url{...}`.

Because latexpand handles both tasks at once, **Pass 0 is skipped** when
latexpand succeeds.

The tool searches for `latexpand` on `PATH` automatically. An explicit path
can be given with `--latexpand-bin`:

```bash
perl perl_extract.pl paper.tex \
    --latexpand \
    --latexpand-bin /usr/local/texlive/2024/bin/latexpand
```

Additional options are forwarded verbatim via `--latexpand-opts`:

```bash
perl perl_extract.pl paper.tex \
    --latexpand \
    --latexpand-opts "--makeatletter --keep-comments"
```

**Fallback behaviour.** If `--latexpand` is requested but the executable is
not found, or if it runs but exits with an error or produces empty output, a
warning is printed to stderr and the tool falls back to native expansion
silently. The document is still processed; no fatal error occurs:

```
[pre0] latexpand not found — falling back to native expansion.
```

or:

```
[pre0] latexpand failed — falling back to native expansion.
```

The summary block always records which method was actually used:

```
Input expansion   : latexpand
```

or:

```
Input expansion   : native
```

#### 6.1.3 Choosing between the two

| Situation | Recommendation |
|---|---|
| Single-file documents | Either; native is simpler and needs no external tool |
| Multi-file documents (`\input` / `\include`) | Either; both expand correctly |
| Source with `%` in `\url{...}` or similar edge cases | `--latexpand` is more robust |
| Source with `\input` inside `verbatim` environments | Native (latexpand would incorrectly expand those) |
| Reproducible CI pipelines where latexpand may not be installed | `--no-latexpand` to force native |
| You want comment stripping handled by the same tool as expansion | `--latexpand` |

The language-system detection scan (which determines whether to load the Babel
or Polyglossia BCP-47 map) always runs on the raw expanded source **before**
comment stripping, regardless of which expansion mode was used.

### 6.2 Pass 0 — Comment Stripping

**This pass is skipped when latexpand was used successfully**, because
latexpand already strips `%` comments as part of its expansion step.

When running in native mode, the source is scanned line by line. A `%`
character that is **not** preceded by an odd number of backslashes starts a
comment that extends to (but does not include) the trailing newline. The
newline itself is preserved, so paragraph structure is not affected.

Examples:

```latex
This is text.     % this comment is removed
This \% is a literal percent sign — it is kept.
This \\% ends the line: \\ is an escaped backslash, % starts the comment.
```

### 6.3 Pass 1 — Preamble Stripping

Everything before `\begin{document}` and everything after `\end{document}` is
discarded. This cleanly removes `\documentclass`, `\usepackage`, and all macro
definition commands from the processing stream without needing individual rules
for each one. The document body — everything between those two markers — is what
all subsequent passes operate on.

### 6.4 Pass 1b — Math Delimiter Normaliser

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

**Escaped dollars.** `\$` is an escaped literal dollar sign and is never
treated as a math delimiter. It is passed through unchanged, including when it
appears inside a math body (e.g. `$x + \$5$` becomes `\(x + \$5\)`).

**Unclosed delimiters.** If a `$` or `$$` has no matching closing delimiter,
it is emitted literally and scanning continues. No exception is raised.

**Interaction with Pass 2 (tokeniser).** After Pass 1b, the tokeniser's
`math_toggle` token type and `$` / `$$` handling code paths are never reached,
because no bare dollar signs remain in the document body. Those code paths are
retained for safety but are effectively dead after this pass.

**Interaction with the active-character table.** The `~` → space substitution
in Pass 4 is unaffected. The `\~` accent command is handled separately by the
Pass 3 sentinel mechanism (`U+E000`) and is not affected by this pass.

### 6.5 Pass 2 — Tokeniser

The document body is lexed into a flat list of typed tokens. Six token types
are produced:

| Token type | Example | Description |
|---|---|---|
| `command` | `\section` | A backslash followed by one or more letters or `@` characters |
| `escaped` | `\%`, `\,`, `\\` | A backslash followed by exactly one non-letter character |
| `lbrace` / `rbrace` | `{` / `}` | Grouping delimiters |
| `lbracket` / `rbracket` | `[` / `]` | Optional-argument delimiters |
| `math_toggle` | `$` or `$$` | Math-mode delimiters |
| `text` | `Hello world` | Any other run of characters not interrupted by the above |

`$$` is always recognised before `$` so that double-dollar display math is never
misread as two consecutive inline-math delimiters.

The tokeniser does **not** strip comments — that has already been done in
Pass 0. It also does **not** expand macros — the walker in Pass 3 handles
everything from this flat list directly.

### 6.6 Pass 3 — Token-Stream Walker

The walker is the heart of the tool. It consumes the token list produced by the
tokeniser and applies all configuration-table rules in a single recursive pass,
maintaining a current mode (`text` or `math`) and, when Babel or Polyglossia is
detected, a current active foreign language.

At each position the walker checks, in order:

1. **`\selectlanguage{lang}`** — flush any accumulated foreign-language tokens;
   set the active foreign language or restore the main language.
2. **Active foreign language** — if a declarative language switch is in effect,
   every token is accumulated into the foreign-language buffer rather than the
   main output. The buffer is flushed (cleaned and recorded) at the next
   `\selectlanguage` or at the end of the document.
3. **`$` or `$$` (math\_toggle)** — toggle between text and math mode.
4. **`\(` or `\[` (escaped)** — enter math mode; `\)` or `\]` — return to text
   mode.
5. **`\~` (escaped tilde)** — write a private-use sentinel character
   (`U+E000`) so that the active-character pass in Pass 4 does not convert this
   accent command to a space.
6. **Other escaped token** — check the `replace-commands` table; if found,
   emit the replacement literal.
7. **`\begin{env}`** — look up the environment name and dispatch:
   - Babel `otherlanguage` / `otherlanguage*` → read the language argument and
     either include the body in the main stream (if main language) or record it
     as a foreign-language fragment.
   - Polyglossia named-language environment → same treatment.
   - `eliminate-environments-only` → strip `\begin` / `\end` wrapper; recurse
     into body.
   - `eliminate-environments-plus-options` → strip wrapper and any immediately
     following `[...]` and `{...}` arguments; recurse into body.
   - `eliminate-environments-all` → discard the entire environment including
     body.
   - Named display-math environments (`equation`, `align`, etc.) → recurse into
     body with mode forced to `math`.
   - Anything else → pass through unchanged.
8. **Commands** — dispatch in order:
   - `\foreignlanguage{lang}{text}` → record `text` as a foreign-language
     fragment (Babel inline form).
   - `\textlang{text}` — compact inline form used by both Babel and
     Polyglossia — record `text` as foreign.
   - `text-to-be-preserved` while in math mode → keep the command token and
     recurse into its argument as text, so that `\text{prose}` inside an
     equation contributes its content to the text channel.
   - `replace-commands` → emit the replacement literal.
   - `remove-no-content` → discard the command token only; consume no
     arguments.
   - `remove-with-content` / `eliminate-commands-with-content` → discard the
     command token and skip all following `[...]` and `{...}` arguments.
   - `eliminate-commands-only` → discard the command token but keep the content
     of the **last** brace argument, recursing into it.
   - Anything else → pass through unchanged.

Foreign-language fragments accumulated during the walk are themselves run
through the same pipeline (parse → conversion table → math/text split) before
being stored by BCP-47 tag for inclusion in the output.

### 6.7 Pass 4 — Conversion Table

Two ordered substitution tables are applied to the untokenised string that
results from Pass 3:

1. **Active characters** (the `active-characters` table) — LaTeX active
   characters that are not command sequences. The only built-in entry converts
   `~` (LaTeX non-breaking space) to an ordinary space. Additional entries can
   be added per-project. See [Section 9.10](#910-active-characters) for the
   full list of LaTeX special characters and which ones belong here.

2. **Conversion table** (the `conversion-table` table) — Unicode typographic
   characters that should be normalised to their ASCII equivalents, such as
   curly quotes and dashes that a text editor may have inserted in the source.

The tilde-protection sentinel `U+E000` inserted by Pass 3 for `\~` is restored
to `\~` after all substitutions have completed, so that accent commands like
`\~{n}` are never accidentally converted to a plain space.

### 6.8 Pass 5 — Math/Text Split

The filtered string from Pass 4 is re-tokenised, then a recursive segment
splitter walks the token list and routes each token into either the `text`
bucket or the `math` bucket based on the currently open math delimiters.

When the splitter is in math mode and encounters a command from the
`text-to-be-preserved` table (such as `\text` or `\mbox`), it extracts the
brace argument and recursively processes it as text, inserting surrounding
spaces so that adjacent `\text{...}` calls do not run their words together.
This gives the same result as if the `\text{...}` content had appeared directly
in prose.

The result of this pass is two strings: `text_out` (all text-channel content
concatenated) and `math_out` (all math-channel content concatenated). These,
together with any foreign-language text fragments collected during Pass 3, are
assembled into the final fragment list and written to the output files.

---

## 7. Language Switching

When Babel or Polyglossia is detected in the preamble, the walker handles all
six standard language-switching constructs. The appropriate BCP-47 mapping file
is loaded automatically from `Aux/` before processing begins.

### Construct 1 — Declarative switch (both packages)

```latex
\selectlanguage{portuguese}
Este texto está em português.
\selectlanguage{english}
Now the document has switched back to English.
```

`\selectlanguage{lang}` resets the active language for all following content
until the next switch command. Content in a non-main language is collected into
a separate buffer and written to a per-language output file. Content in the main
language (set by `--default-lang`) flows through the main processing pipeline.

### Construct 2 — Environment switch, Babel style

```latex
\begin{otherlanguage}{portuguese}
Este é um parágrafo em português.
\end{otherlanguage}
```

The starred form is treated identically:

```latex
\begin{otherlanguage*}{portuguese}
Este é outro parágrafo.
\end{otherlanguage*}
```

The environment body is extracted as a unit. If the language is the main
language it is recursed into normally; otherwise it is recorded as a
foreign-language fragment.

### Construct 3 — Inline switch, Babel style

```latex
The main text is English, but here is
\foreignlanguage{portuguese}{algumas palavras em português}
right in the middle of the sentence.
```

The two brace arguments are read by the brace-group reader, which correctly
handles arbitrarily nested braces inside the text argument.

### Construct 4 — Environment switch, Polyglossia style

```latex
\begin{french}
Ceci est un paragraphe en français.
\end{french}
```

The environment name is the language name itself. The tool distinguishes
Polyglossia language environments from ordinary LaTeX environments by checking
that the name is not in a fixed list of known non-language environments (such as
`abstract`, `equation`, `tabular`, etc.) and matches the pattern of a
lower-case alphabetic name.

### Construct 5 — Inline switch, compact form (Babel and Polyglossia)

```latex
The main text is English, but here is
\textportuguese{Isso é português.}
and we continue in English.
```

The command name encodes the language as `\text` + language name. The tool
recognises this form by matching the pattern `\text([A-Za-z][A-Za-z0-9_-]*)` and
excluding names that are ordinary text-formatting commands (`bf`, `it`, `sc`,
`sf`, `tt`, `rm`, `md`, `up`, `normal`, `color`, `cite`).

### Construct 6 — Declarative scoped switch (both packages)

```latex
\begin{document}
...
\selectlanguage{french}
Ce paragraphe est en français.

Et celui-ci aussi.
\selectlanguage{english}
Back to English here.
```

The `\selectlanguage` form affects all content between it and the next
`\selectlanguage`, regardless of whether that content spans multiple paragraphs
or environments.

### Summary table

| Construct | Package | Language location |
|---|---|---|
| `\selectlanguage{lang}` | Both | First argument |
| `\begin{otherlanguage}{lang}` | Babel | Second argument |
| `\begin{otherlanguage*}{lang}` | Babel | Second argument |
| `\foreignlanguage{lang}{text}` | Babel | First argument |
| `\begin{lang}` / `\end{lang}` | Polyglossia | Environment name |
| `\textlang{text}` | Both | Command name suffix |

### Unknown language names

If a language name is not found in the BCP-47 mapping table, it is used as the
tag directly (lowercased and with non-alphanumeric characters replaced by
underscores) rather than being dropped. The `--trace` flag will show the loaded
mapping count and, by showing which map file was read, helps diagnose missing
entries.

---

## 8. Language Mapping Files

LaTeX language names (e.g. `portuguese`, `ngerman`, `brazilian`) are resolved
to BCP-47 tags (e.g. `pt`, `de`, `pt-BR`) by the mapping files in the shared
`Aux/` directory. The tool selects the appropriate file automatically based on
which package it detected in the preamble:

| Detected package | File loaded |
|---|---|
| `babel` | `Aux/BCP-47_Babel_mapping` |
| `polyglossia` | `Aux/BCP-47_Polyglossia_mapping` |
| neither | No map loaded; language names are passed through as-is |

### File format

Plain text, two whitespace-separated columns, one entry per line. Lines
starting with `#` and blank lines are ignored:

```
portuguese   pt
brazilian    pt-BR
ngerman      de
french       fr
# This is a comment
english      en
american     en-US
british      en-GB
```

Column 1 is the LaTeX language name (matched case-insensitively after stripping
any embedded TeX commands). Column 2 is the BCP-47 tag (case-preserved as
written).

### Fixed location

The mapping files are **tool-level reference data**, not project configuration.
They live in the fixed path `<project-root>/Aux/` and are never overridden by
`--config` directories or per-project config files. To correct a mapping, edit
the file in `Aux/` directly.

---

## 9. Built-in Configuration Tables

All default processing rules are compiled into the tool. They do not depend on
any files being present on disk. The tables below document every built-in entry
exactly as it appears in the source. Per-project files can add entries on top of
these defaults; see [Section 10](#10-per-project-configuration).

### 9.1 remove-no-content

Commands that are removed entirely. No arguments are consumed — the command
token is simply discarded.

| Commands |
|---|
| `\smallskip` `\medskip` `\bigskip` |
| `\noindent` `\par` `\item` |
| `\small` `\footnotesize` `\scriptsize` `\tiny` `\normalsize` |
| `\large` `\Large` `\LARGE` `\huge` `\Huge` |
| `\newpage` `\pagebreak` `\nopagebreak` `\clearpage` `\filbreak` |
| `\raggedbottom` `\flushbottom` `\hfill` |

These are standalone declarations — font-size switches, spacing commands, and
page-layout directives — that carry no text content and produce no meaningful
output in a plain-text extract.

### 9.2 remove-with-content

Commands that are removed together with **all** their following arguments (both
`[...]` optional and `{...}` mandatory).

| Commands |
|---|
| `\def` `\renewcommand` |
| `\label` `\ref` `\eqref` `\cite` `\citep` `\citet` `\cref` `\Cref` `\pageref` |
| `\url` `\href` `\index` `\includegraphics` |
| `\textcite` `\citetitle` |
| `\rule` `\setcounter` `\setlength` `\boldmath` |
| `\newcounter` `\newdimen` `\textwidth` |
| `\tikzset` `\usetikzlibrary` `\tdplotsetmaincoords` `\pgfkeys` `\pgfplotset` |

Cross-reference and citation commands (`\ref`, `\cite`, etc.) are discarded
entirely in this tool, rather than replaced with a placeholder marker as in
some of the other strippers. If marker-style output is needed for these
commands, move them to a per-project `replace-commands.txt` with an appropriate
replacement string.

### 9.3 eliminate-commands-only

Commands whose **wrapper is removed but whose last brace argument is kept**.
The command token itself is consumed; optional bracket arguments and all but the
last mandatory brace argument are discarded; the content of the last mandatory
brace argument is recursed into normally.

| Commands |
|---|
| `\textcolor` `\emph` `\textbf` `\textit` `\textrm` `\textsf` `\texttt` `\underline` |
| `\chapter` `\section` `\subsection` `\subsubsection` `\paragraph` |

These are formatting commands whose argument is the text to be preserved. For
example, `\textbf{important}` becomes `important`, and `\section{Introduction}`
becomes `Introduction`.

### 9.4 eliminate-commands-with-content

Commands that are removed together with **all** their arguments (a second
category, semantically distinct from 9.2 even though the mechanical effect is
the same).

| Commands |
|---|
| `\footnote` `\marginpar` `\todo` |

Footnote and margin-note text is excluded from the main text stream. If footnote
content is important for your use case, add `\footnote` to a per-project
`eliminate-commands-only.txt` instead, which will preserve the note text.

### 9.5 eliminate-environments-only

Environments whose **`\begin` / `\end` wrapper is stripped but whose body is
kept**. The content between the tags is recursed into normally.

| Environments |
|---|
| `center` `flushleft` `flushright` `tabbing` |

These are purely presentational layout environments. Their content is meaningful
prose and should appear in the output.

### 9.6 eliminate-environments-plus-options

Environments whose **`\begin`, any immediately following options, and `\end` are
stripped, but whose body is kept**. This handles environments that take
mandatory or optional arguments directly after `\begin{env}`.

| Environments |
|---|
| `enumerate` `itemize` `description` |
| `multicols` `multicols*` |
| `minipage` `parbox` `columns` `column` |

For example, `\begin{minipage}[t]{0.5\textwidth} ... \end{minipage}` — the
`[t]` and `{0.5\textwidth}` arguments are consumed and discarded, and the body
is kept.

### 9.7 eliminate-environments-all

Environments that are **removed in their entirety**, including all body content.

| Environments |
|---|
| `figure` `table` `tabular` |
| `tikzpicture` `tikzcd` |
| `picture` `wrapfigure` |
| `comment` |

Float environments (`figure`, `table`) and their body are discarded. If caption
text is needed, it can be extracted by moving `figure` and `table` to
`eliminate-environments-only.txt` per-project and adding `\caption` to
`eliminate-commands-only.txt`.

The `comment` environment (from the `comment` package) is also discarded here.

### 9.8 text-to-be-preserved

Commands that appear **inside math mode** whose brace argument should be treated
as text rather than math. When the walker encounters one of these commands while
in math mode, it keeps the command token and recurses into the argument as text,
so the prose content appears in the text channel rather than the math channel.

| Commands |
|---|
| `\text` `\textrm` `\textbf` `\textit` `\textsf` `\texttt` |
| `\emph` `\mathrm` `\mbox` |

Example: `$ X = \text{some words} + Y $` produces the text fragment `some words`
in the text channel, and `X =  + Y` in the math channel.

### 9.9 replace-commands

Commands that are replaced by a **literal text string**. The command token is
consumed and the replacement is emitted directly. Arguments are **not**
consumed.

| Command | Replacement | Notes |
|---|---|---|
| `\quad` | space | TeX inter-word quad space |
| `\qquad` | two spaces | TeX double-quad space |
| `\ ` | space | Forced interword space after abbreviations |
| `\,` | space | Thin space |
| `\:` | space | Medium space (math) |
| `\;` | space | Thick space (math) |
| `\!` | space | Negative thin space (normalised to space) |
| `\dots` | space | Ellipsis — replaced by a space to avoid `...` in prose |
| `\ldots` | space | Same |
| `\=` | space | Tabbing alignment command |
| `\\` | space | Line break — rendered as a space in flowing text |
| `\>` | space | Tabbing advance command |
| `\hspace` | space | Horizontal space — argument is separately consumed |
| `\vspace` | newline | Vertical space — argument is separately consumed |

Note that `\hspace` and `\vspace` appear in `replace-commands` (which emits
the replacement but does not consume arguments) and would normally leave the
`{...}` argument in the token stream. In the current implementation the
argument is consumed naturally by the tokeniser because no rule explicitly reads
it; the `{...}` tokens are emitted as text and cleaned up by whitespace
normalisation. If precise argument removal is needed, move these to
`remove-with-content.txt` per-project.

### 9.10 active-characters

LaTeX has a concept of **active characters** — single characters that act as
macros. The `active-characters` table maps each such character to a replacement
string that is applied during Pass 4.

**Built-in entry:**

| Character | Replacement | Notes |
|---|---|---|
| `~` | space | LaTeX non-breaking space, normalised to ordinary space |

#### Which characters belong in active-characters and which do not

This is an important distinction. The following LaTeX special characters are
**handled elsewhere in the pipeline** and must **not** be added to the
`active-characters` table:

| Character | Meaning | Handled by |
|---|---|---|
| `%` | Comment delimiter | Pass 0 (`strip_comments`) |
| `$` | Math delimiter | Tokeniser and `math-delimiters` table |
| `{` `}` | Grouping | Tokeniser (brace stack) |
| `_` `^` | Subscript / superscript in math | Kept in math channel output |
| `&` | Alignment tab in `array`/`align` | Kept in math channel output |
| `#` | Macro parameter in definitions | Appears only in preamble, which is stripped |

The following characters look like they might be active but are **control
symbols** tokenised as `escaped` tokens (backslash + one character). They must
be handled via `replace-commands` or `remove-no-content`, not via
`active-characters`:

`\,`  `\;`  `\!`  `\\`  `\>`  `\=`  `\~`  and so on.

The `\~` case deserves special attention: `\~{a}` is the accent command for
ã. The walker in Pass 3 detects `\~` as an `escaped` token and replaces it
with the sentinel `U+E000` **before** the active-character pass runs. This
prevents the `~` substitution from accidentally converting the tilde in an
accent command to a space.

### 9.11 conversion-table

The conversion table is applied after active characters. It normalises Unicode
typographic characters that text editors may insert in LaTeX source to their
ASCII equivalents.

**Built-in entries:**

| Input (Unicode) | Output | Character name |
|---|---|---|
| `–` (U+2013) | `-` | En dash |
| `—` (U+2014) | `-` | Em dash |
| `"` (U+201C) | `"` | Left double quotation mark |
| `"` (U+201D) | `"` | Right double quotation mark |
| `'` (U+2018) | `'` | Left single quotation mark |
| `'` (U+2019) | `'` | Right single quotation mark |
| ` ` (U+00A0) | ` ` | Non-breaking space |

These entries handle the common case where an author has typed curly quotes or
em-dashes directly rather than using LaTeX commands (`---`, `''`, etc.).

### 9.12 math-delimiters

The math-delimiters table defines the open/close pairs that the Pass 5 splitter
uses to identify math regions. All entries use tab-separated open/close strings.

**Built-in entries:**

| Open | Close |
|---|---|
| `$` | `$` |
| `$$` | `$$` |
| `\(` | `\)` |
| `\[` | `\]` |
| `\begin{equation}` | `\end{equation}` |
| `\begin{equation*}` | `\end{equation*}` |
| `\begin{align}` | `\end{align}` |
| `\begin{align*}` | `\end{align*}` |
| `\begin{gather}` | `\end{gather}` |
| `\begin{gather*}` | `\end{gather*}` |
| `\begin{multline}` | `\end{multline}` |
| `\begin{multline*}` | `\end{multline*}` |
| `\begin{displaymath}` | `\end{displaymath}` |
| `\begin{displaymath*}` | `\end{displaymath*}` |
| `\begin{alignat}` | `\end{alignat}` |
| `\begin{alignat*}` | `\end{alignat*}` |

The splitter tries delimiters in longest-first order so that `$$` is always
matched before `$`.

Named display-math environments (`equation`, `align`, etc.) are handled
**twice**: once in Pass 3 by the walker (which forces the mode to `math` and
recurses, extracting `\text{...}` fragments) and once in Pass 5 by the
splitter (which routes any remaining tokens to the math channel). The double
handling is intentional: Pass 3 removes the `\text{...}` calls, and Pass 5
captures everything else as math.

Note that after Pass 1b, bare `$` and `$$` delimiters never reach the
Pass 5 splitter. The `$` / `$$` entries in the math-delimiters table are
therefore only active if Pass 1b is somehow bypassed, and serve as a safety
net rather than a normal code path.

---

## 10. Per-Project Configuration

Every built-in table can be extended — and for replacement maps, overridden —
by placing plain-text config files in a directory next to the document being
processed. No built-in entries can be removed by per-project files; they can
only be supplemented.

### 10.1 Config File Formats

**Set files** (one entry per line): `remove-no-content.txt`,
`remove-with-content.txt`, `eliminate-commands-only.txt`,
`eliminate-commands-with-content.txt`, `eliminate-environments-only.txt`,
`eliminate-environments-plus-options.txt`, `eliminate-environments-all.txt`,
`text-to-be-preserved.txt`.

Each line is a single command name (with or without the leading `\`) or
environment name:

```
# Lines starting with # are comments and are ignored.
# Blank lines are also ignored.

\strong
\bi
\ei
aside
```

**Replacement files** (tab-separated key and value): `replace-commands.txt`,
`active-characters.txt`, `conversion-table.txt`.

Each non-comment, non-blank line contains the key, a single tab character, and
the replacement. Escape sequences in the replacement field: `\s` = space,
`\t` = tab, `\n` = newline.

```
# replace-commands.txt
# \command<TAB>replacement
\myspace	\s
\linebreak	\s
\linebreakpr	\s
```

The math-delimiters file uses the same tab-separated format, with the opening
delimiter in column 1 and the closing delimiter in column 2.

### 10.2 Config Directory Cascade

Config files are searched in the following order. Later directories in the list
**do not replace** earlier ones — their entries are merged on top.

1. `stripper-cfg/` in the same directory as the input `.tex` file (per-document
   overrides).
2. Any `--config DIR` directories, in the order they appear on the command line
   (explicit overrides).

The `--trace` flag prints the full path of every config file that is actually
read, which is useful for verifying that the right files are being picked up.

**Example:** given a document at `~/projects/thesis/main.tex`, the tool
automatically looks for config files in `~/projects/thesis/stripper-cfg/`. No
config directory is needed if the document has no project-specific commands.

### 10.3 Merge Semantics

The merge behaviour differs by table type:

**Set-type tables** (`remove-no-content`, `eliminate-environments-all`, etc.):
entries from the cascade are **added** to the built-in set. The resulting set
is the union of all entries across all sources. Built-in entries cannot be
removed.

**Replacement maps** (`replace-commands`, `active-characters`): cascade entries
**override** built-in entries when the key matches, and new keys are added. If
the same key appears in multiple cascade directories, the last one wins.

**Ordered lists** (`conversion-table`, `math_delims`): built-in entries come
first; cascade entries are appended or, if the open-delimiter key already
exists, replace the built-in entry for that key.

### 10.4 Active Characters — What to Put There and What Not To

For reference, here is a complete account of every LaTeX special character and
where it is handled in this tool:

| Character | LaTeX meaning | How this tool handles it |
|---|---|---|
| `~` | Non-breaking space | `active-characters.txt` → space |
| `%` | Comment | `strip_comments()` in Pass 0 |
| `$` | Math delimiter | Tokeniser + `math-delimiters` table |
| `{` `}` | Grouping | Tokeniser (brace stack) |
| `[` `]` | Optional argument | Tokeniser |
| `_` | Subscript (in math) | Kept in math output; do not normalise |
| `^` | Superscript (in math) | Kept in math output; do not normalise |
| `&` | Alignment tab (in math) | Kept in math output; do not normalise globally |
| `#` | Macro parameter | Only in preamble definitions, which are stripped |
| `\,` `\;` `\!` `\\` etc. | Control symbols | `replace-commands.txt` |
| `\~` | Tilde accent command | Protected by Pass 3 sentinel; never reaches active-char pass |

#### Practical example: adding a project-specific active character

Some packages make `:` an active character in French typesetting, producing a
thin space before colons. To normalise this in extracted text, add a line to
`stripper-cfg/active-characters.txt`:

```
:	\s
```

Be cautious: making `:` a global substitution would corrupt math output that
contains `:` (e.g. set-builder notation `\{x : x > 0\}`). Consider whether the
character appears in math before adding it.

#### Practical example: a full per-project config set

The following `stripper-cfg/` directory handles a project that uses several
custom commands:

**`stripper-cfg/eliminate-commands-only.txt`**
```
\strong
\bi
\ei
\be
\ee
```

**`stripper-cfg/eliminate-environments-only.txt`**
```
aside
```

**`stripper-cfg/remove-with-content.txt`**
```
\nomenclaturepr
\nomenclaturesol
```

**`stripper-cfg/replace-commands.txt`**
```
\myspace	\s
\linebreak	\s
\linebreakpr	\s
\linebreaksol	\s
```

**`stripper-cfg/text-to-be-preserved.txt`**
```
\strong
```

Given the document:

```latex
\documentclass{article}
\begin{document}
Project replacement: A\myspace B.
Project command: \strong{local strong text}.
Math: $ X = \strong{text inside local command} + Y $
\begin{aside}
Local environment text.
\end{aside}
\end{document}
```

The tool produces:

`main.en.txt`:
```
Project replacement: A B.
Project command: local strong text.
Math: text inside local command

Local environment text.
```

`main.en.math.txt`:
```
[display 1]
\[
   X =  + Y 
\]
```

---

## 11. Data Structures

### Fragments

The atomic unit of extracted content. Each fragment is a hash with four fields:

| Field | Values | Description |
|---|---|---|
| `kind` | `text` / `inline_math` / `display_math` | Content type |
| `content` | string | For `text`: plain prose (Unicode, no LaTeX markup). For math: the verbatim LaTeX source of the expression, without its surrounding delimiters. |
| `language` | BCP-47 tag | The language active when this fragment was produced. |
| `context` | `body` | Structural location. Always `body` in this tool; finer-grained context (paragraph, heading level) is not tracked. |

In the current implementation the main-language text and math channels are each
assembled into a **single fragment** rather than one fragment per sentence or
paragraph. Foreign-language text fragments are one fragment per
`\foreignlanguage` call or per `\selectlanguage` block. This means the JSON
`fragments` array typically has a small number of entries per language. Tools
that need sentence-level granularity should post-process the text fragments.

### JSON output

The JSON output follows the same schema as all other tools in the family:

```
source           — absolute path to the input file
default_language — BCP-47 tag of the main language
languages_found  — BCP-47 tags in order of first appearance
fragments        — array of fragment objects (see above)
summary          — per-language counts of text_fragments, inline_math, display_math
```

---

## 12. Known Limitations

**Macro expansion is not performed.** `\newcommand`, `\renewcommand`, and
similar definition commands are discarded when the preamble is stripped. Any
macros used in the document body survive unexpanded. This means a document that
uses `\newcommand{\myemph}[1]{\emph{#1}}` will leave `\myemph{word}` in the
token stream, and `\myemph` will not be in any built-in or per-project table
unless the author adds it manually.

Compare with `python_extract.py` and `texsoup_extract.py`, which both run a
macro-expansion pass before the main walk. If macro expansion is important for
your documents, those tools are better suited.

**Native `\input` / `\include` expansion does not strip comments before
following references.** The native expander follows `\input` on the raw file
content. If an included file uses `\input` inside a `verbatim` environment,
the reference will be followed even though `latexpand` would not expand it.
In practice this is rare, and it is the one case where native expansion is
actually preferable to `--latexpand`. For all other multi-file documents,
both modes produce the same result.

**No dispatch table for unknown commands.** Unlike the Python strippers, this
tool has no `--unknown-cmd` policy option. Commands not covered by any built-in
table or per-project file are passed through unchanged into the output. This is
the safest default — text is preserved — but it means unknown formatting
commands may leave their names visible in the plain-text output (e.g.
`\mybold{word}` becomes `\mybold word}` in the text after the `{` is consumed
by the brace stack). Add the command to the appropriate per-project config file
to handle it cleanly.

**Math is captured as a single fragment per document.** The math channel from
Pass 5 is a single concatenated string of all math content in document order.
It is emitted as one `display_math` fragment rather than as individual
`inline_math` and `display_math` fragments. The `.math.txt` output file
annotates this with `[display 1]`, but the JSON will show a single large
fragment. Tools that need math numbered per-expression, or inline/display
distinctions in JSON, should use `python_extract.py` or `texsoup_extract.py`.

**Foreign-language math is not separated into its own channel.** Math
expressions that appear inside a foreign-language block are cleaned and stored
as text fragments for that language, not as math fragments. The text/math split
inside foreign-language fragments runs the same pipeline but stores only the
text result.

**No `--show-unknown` or `--dump-tables` options.** The tool does not report
which commands it did not recognise, nor can it print its built-in tables for
inspection. The `--trace` flag shows which *config files* were read but does not
report on individual command encounters. Use it in combination with examining
the `.filtered.tex` intermediate — if you need one, run the tool on a small
test document with `--trace` and inspect the output.

**The `context` field in JSON is always `"body"`.** Finer structural context
(paragraph, heading level, theorem body, figure caption) is not tracked. If
structural tagging is needed, use `latexml_extract.py` or `latex_tom_extract.pl`,
which maintain a context stack during the tree walk.

**Tabular content is excluded silently.** The `tabular` environment is in
`eliminate-environments-all`, so table cell content is discarded without any
marker or warning. Add `tabular` to a per-project `eliminate-environments-only.txt`
to include the (unstructured) cell content in the text output.

**Accent commands yield the base character, not the composed Unicode character.**
`\'e` in the source produces `e` in the output, not `é`, because the
`eliminate-commands-only` rule for accent-like structures is not built in. The
accent command is passed through unchanged, and only the argument content
survives. If fully composed Unicode output is required, use input files that
contain the Unicode characters directly (which pass through unchanged) or
pre-process the source with a tool such as `iconv` or a custom conversion table.
