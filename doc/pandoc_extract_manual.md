# `python_extract.py` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements](#2-requirements)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Supported Language-Switching Constructs](#6-supported-language-switching-constructs)
7. [Language Mapping Files](#7-language-mapping-files)
8. [Architecture](#8-architecture)
9. [Data Structures](#9-data-structures)
10. [Known Limitations](#10-known-limitations)


---

## 1. Overview

`python_extract.py` is a command-line tool that reads a LaTeX source file and
produces clean, separated extracts of its content:

- **Plain text** per language, with mathematics replaced by placeholders.
- **Mathematics** per language, numbered and labelled by type (inline or display).
- **Annotated text** per language, where each math expression is replaced by a
  labelled marker carrying the original LaTeX source.
- **Structured JSON** covering the full document across all languages.

The tool understands both **Babel** and **Polyglossia** language-switching
conventions and resolves every language name to its
[BCP-47](https://www.rfc-editor.org/rfc/rfc5646) tag. Each language found in
the document receives its own set of output files, named after that tag.

---

## 2. Requirements

| Dependency | Version | Notes |
|---|---|---|
| Python | ≥ 3.10 | Uses `str \| None` union syntax |
| [Pandoc](https://pandoc.org/) | ≥ 2.0 | Must be on `PATH` |

No third-party Python packages are required beyond the standard library.

**Installing Pandoc:**

```bash
# macOS
brew install pandoc

# Debian / Ubuntu
apt install pandoc

# Windows (winget)
winget install JohnMacFarlane.Pandoc
```

---

## 3. Quick Start

### Monolingual document (text and math separation only)

```bash
python3 python_extract.py paper.tex
```

This produces, in the same directory as `paper.tex`:

```
paper.en.txt
paper.en.math.txt
paper.en.annotated.txt
paper.extracted.json
```

### Multilingual document with full mapping files

```bash
python3 python_extract.py paper.tex \
    --babel-map       BCP-47_Babel_mapping \
    --polyglossia-map BCP-47_Polyglossia_mapping \
    --default-lang    en \
    --output-dir      ./extracted
```

For a document containing English, French, and Portuguese, this produces:

```
extracted/paper.en.txt
extracted/paper.en.math.txt
extracted/paper.en.annotated.txt
extracted/paper.fr.txt
extracted/paper.fr.math.txt
extracted/paper.fr.annotated.txt
extracted/paper.pt.txt
extracted/paper.pt.math.txt
extracted/paper.pt.annotated.txt
extracted/paper.extracted.json
```

### Plain-text output only

```bash
python3 python_extract.py paper.tex --format plain
```

---

## 4. Command-Line Reference

```
python3 python_extract.py INPUT [OPTIONS]
```

### Positional argument

| Argument | Description |
|---|---|
| `INPUT` | Path to the `.tex` source file to process. |

### Options

| Option | Short | Default | Description |
|---|---|---|---|
| `--output-dir DIR` | `-o` | Same directory as `INPUT` | Directory where all output files are written. Created if it does not exist. |
| `--format MODE` | `-f` | `all` | Output format. See [Output Files](#5-output-files). One of: `plain`, `annotated`, `json`, `all`. |
| `--babel-map FILE` | | Built-in fallback | Path to the Babel language → BCP-47 mapping file. |
| `--polyglossia-map FILE` | | Built-in fallback | Path to the Polyglossia language → BCP-47 mapping file. |
| `--default-lang BCP47` | | `en` | BCP-47 tag for the document's base language (i.e. the language in effect before any switching command is encountered). |

### Examples

```bash
# Minimal invocation — use built-in language maps, write next to source file
python3 python_extract.py thesis.tex

# Write to a specific output directory
python3 python_extract.py thesis.tex -o ./out

# Produce only the annotated format
python3 python_extract.py thesis.tex -f annotated

# Full invocation with explicit maps and a French base language
python3 python_extract.py thesis.tex \
    --babel-map       BCP-47_Babel_mapping \
    --polyglossia-map BCP-47_Polyglossia_mapping \
    --default-lang    fr \
    --output-dir      ./extracted
```

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the
base name of the input file (without extension) and `TAG` is the BCP-47 language
tag. BCP-47 hyphens are preserved literally: `paper.pt-BR.txt`,
`paper.en-GB.txt`.

A file is only written if it would be non-empty.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Inline math is replaced by ` [...] ` and display math by a `[... display math ...]` placeholder on its own line. |
| `STEM.TAG.math.txt` | All math expressions for that language, one per block, numbered sequentially. Inline expressions are shown as `[inline N]  $  source  $`; display expressions as `[display N]` followed by `\[ source \]`. |

### `--format annotated`

| File | Contents |
|---|---|
| `STEM.TAG.annotated.txt` | Prose for that language with each math expression replaced by a labelled marker: `[INLINE_MATH_N: source]` or `[DISPLAY_MATH_N: source]`. The LaTeX source of each expression is preserved verbatim inside the marker. |

### `--format json`

| File | Contents |
|---|---|
| `STEM.extracted.json` | A single JSON file covering all languages. See [JSON format](#json-format) below. |

### `--format all` (default)

Produces all of the above.

### JSON format

```jsonc
{
  "source": "/absolute/path/to/paper.tex",
  "default_language": "en",
  "languages_found": ["en", "fr", "pt"],
  "fragments": [
    {
      "kind": "text",           // "text" | "inline_math" | "display_math"
      "language": "en",         // BCP-47 tag
      "content": "Let ",        // raw content (plain text or LaTeX math source)
      "context": "paragraph"    // "body" | "paragraph" | "heading-N" | "blockquote"
    },
    {
      "kind": "inline_math",
      "language": "en",
      "content": "f \\colon \\mathbb{R}^n \\to \\mathbb{R}^n",
      "context": "paragraph"
    }
    // ...
  ],
  "summary": {
    "en": { "text_fragments": 12, "inline_math": 8, "display_math": 2 },
    "fr": { "text_fragments": 6,  "inline_math": 4, "display_math": 1 }
  }
}
```

---

## 6. Supported Language-Switching Constructs

The tool recognises all standard language-switching constructs from both Babel
and Polyglossia. The six forms are matched in the order listed below, which
ensures that Babel-specific multi-argument forms are detected before the
generic single-name environment pattern.

### 6.1 Declarative switch — both packages

```latex
\selectlanguage{portuguese}
Este texto está em português.
\selectlanguage{english}
Now we are back in English.
```

`\selectlanguage{LANG}` resets the current language for all subsequent content
until the next declarative or environment switch. It replaces the entire
language stack with a single entry.

### 6.2 Environment switch — Babel (`otherlanguage`)

```latex
\begin{otherlanguage}{portuguese}
Este é um parágrafo longo em português.
Ele usará as regras de hifenização corretas.
\end{otherlanguage}
```

The starred variant is treated identically:

```latex
\begin{otherlanguage*}{portuguese}
Este é outro parágrafo em português.
\end{otherlanguage*}
```

Both forms push a new language onto the stack at `\begin` and pop it at
`\end`, restoring the previous language.

### 6.3 Inline switch — Babel (`\foreignlanguage`)

```latex
The main text is in English, but we can include
\foreignlanguage{portuguese}{algumas palavras em português}
right in the middle of the sentence.
```

`\foreignlanguage{LANG}{TEXT}` is an inline form: the two mandatory arguments
are parsed with a balanced-brace scanner, so arbitrarily nested braces inside
`TEXT` are handled correctly. The surrounding text remains in the current
language.

### 6.4 Environment switch — Polyglossia / simple-Babel

```latex
\begin{french}
Ceci est un paragraphe en français.
\end{french}
```

Here the environment name *is* the language name. This form is also used by
some Babel configurations and is supported for both packages.

### 6.5 Inline switch — Polyglossia (`\textLANG`)

```latex
The main text is English, but here is \textgerman{ein kurzer Text auf Deutsch},
and we continue in English.
```

The command name encodes the language (`\text` + language name). The argument
is extracted with the balanced-brace scanner.

### Summary table

| Construct | Package | Type | Language location |
|---|---|---|---|
| `\selectlanguage{lang}` | Both | Declarative | First argument |
| `\begin{otherlanguage}{lang}` | Babel | Environment | Second argument |
| `\begin{otherlanguage*}{lang}` | Babel | Environment | Second argument |
| `\foreignlanguage{lang}{text}` | Babel | Inline | First argument |
| `\begin{lang}` / `\end{lang}` | Polyglossia | Environment | Environment name |
| `\textlang{text}` | Polyglossia | Inline | Command name suffix |

---

## 7. Language Mapping Files

Language names used in LaTeX (e.g. `portuguese`, `ngerman`, `brazilian`) are
resolved to BCP-47 tags (e.g. `pt`, `de`, `pt-BR`) via mapping files. The tool
accepts separate files for Babel and Polyglossia, since the two packages use
different name conventions for some languages.

### File format

Plain text, two whitespace-separated columns, one entry per line:

```
portuguese   pt
brazilian    pt-BR
ngerman      de
french       fr
# Lines starting with # are ignored
```

Column 1 is the LaTeX language name (case-insensitive). Column 2 is the
BCP-47 tag (case-preserved as written). Duplicate names are resolved by
last-write-wins within a file; when both Babel and Polyglossia maps are
loaded, **Babel takes priority**.

### Conflict resolution

When both `--babel-map` and `--polyglossia-map` are supplied, the combined
table is formed as:

```python
combined = {**polyglossia_map, **babel_map}   # Babel overwrites Polyglossia
```

### Built-in fallback

If no mapping file is supplied, a small built-in table of ~25 common languages
is used. This covers most Western European languages but will fail silently for
less common languages, leaving their text attributed to the current language.
Supply the full mapping files for complete coverage.

### Unknown language names

If a language name is encountered that is not in any mapping table, the content
is attributed to the **currently active language** rather than being dropped.
A warning is not currently printed, but the JSON output will reflect the
attribution.

---

## 8. Architecture

The tool operates in two sequential passes over the document, which is
necessary because **Pandoc has no knowledge of language-switching commands**.
Passing a multilingual document directly to Pandoc would cause all
language-switching constructs to be silently discarded, and all content would
appear as a single undifferentiated stream.

### Pass 1 — Language-aware pre-processor (chunker)

The raw `.tex` source is read as a plain string. A single linear scan is
performed using Python's `re.match` anchored at the current position `i`.
At each position, the scanner checks for language-switching constructs in
priority order:

```
position i in source
    │
    ├─ \selectlanguage{L}      → flush buffer; reset lang stack to [bcp47(L)]; advance i
    │
    ├─ \begin{otherlanguage}{L}  → flush buffer; push bcp47(L); advance i
    ├─ \begin{otherlanguage*}{L} → flush buffer; push bcp47(L); advance i
    │
    ├─ \end{otherlanguage}     → flush buffer; pop lang stack; advance i
    ├─ \end{otherlanguage*}    → flush buffer; pop lang stack; advance i
    │
    ├─ \foreignlanguage{L}{T}  → flush buffer; emit chunk (bcp47(L), T); advance i past }
    │
    ├─ \begin{L} (L in map)    → flush buffer; push bcp47(L); advance i
    ├─ \end{L}   (L in map)    → flush buffer; pop lang stack; advance i
    │
    ├─ \textL{T} (L in map)    → flush buffer; emit chunk (bcp47(L), T); advance i past }
    │
    └─ anything else           → append src[i] to buffer; advance i
```

The **language stack** supports nested environments. For example:

```latex
\selectlanguage{french}        % stack: [fr]
\begin{otherlanguage}{german}  % stack: [fr, de]
  ...
\end{otherlanguage}            % stack: [fr]
...
\selectlanguage{english}       % stack: [en]
```

The output of Pass 1 is a list of `(bcp47_tag, tex_snippet)` pairs. Snippets
are bare TeX fragments, stripped of the switching commands themselves.

### Pass 2 — Pandoc parsing and AST walking

Each `(bcp47_tag, tex_snippet)` pair is processed independently:

1. The snippet is wrapped in a minimal `\documentclass{article}` shell if it
   does not already contain one, so that Pandoc receives a syntactically
   complete document.
2. Pandoc is invoked as a subprocess with `-f latex -t json`, receiving the
   wrapped snippet on `stdin` and returning a JSON Abstract Syntax Tree (AST)
   on `stdout`.
3. An `ASTWalker` instance (one per chunk, configured with the chunk's BCP-47
   tag) traverses the AST recursively, collecting `TextFragment` objects.
4. All fragment lists are concatenated in document order into the final
   `ExtractedDocument`.

### Component diagram

```
 ┌──────────────────────────────────────────────────────────────┐
 │  python_extract.py                                           │
 │                                                              │
 │  ┌────────────┐     ┌─────────────────┐                      │
 │  │  .tex file │────>│  chunk_by_      │  list of             │
 │  │  (raw src) │     │  language()     │  (bcp47, tex)        │
 │  └────────────┘     │                 │  pairs               │
 │                     │  - regex scan   │──────────────┐       │
 │  ┌─────────────┐    │  - lang stack   │              │       │
 │  │ Babel map   │───>│  - brace match  │              │       │
 │  │ Polygl. map │    └─────────────────┘              │       │
 │  └─────────────┘                                     │       │
 │                                          for each chunk      │
 │                                               │              │
 │                                    ┌──────────▼──────────┐  │
 │                                    │  run_pandoc_on_      │  │
 │                                    │  string()            │  │
 │                                    │                      │  │
 │                                    │  pandoc -f latex     │  │
 │                                    │       -t json        │  │
 │                                    └──────────┬──────────┘  │
 │                                               │ JSON AST     │
 │                                    ┌──────────▼──────────┐  │
 │                                    │  ASTWalker           │  │
 │                                    │  .walk_ast()         │  │
 │                                    │                      │  │
 │                                    │  TextFragment list   │  │
 │                                    └──────────┬──────────┘  │
 │                                               │              │
 │                                    ┌──────────▼──────────┐  │
 │                                    │  ExtractedDocument   │  │
 │                                    │                      │  │
 │                                    │  .text_only(lang)    │  │
 │                                    │  .math_only(lang)    │  │
 │                                    │  .annotated(lang)    │  │
 │                                    │  .to_json()          │  │
 │                                    └──────────┬──────────┘  │
 │                                               │              │
 │                                    ┌──────────▼──────────┐  │
 │                                    │  write_outputs()     │  │
 │                                    │                      │  │
 │                                    │  STEM.TAG.txt        │  │
 │                                    │  STEM.TAG.math.txt   │  │
 │                                    │  STEM.TAG.annotated  │  │
 │                                    │  STEM.extracted.json │  │
 │                                    └─────────────────────┘  │
 └──────────────────────────────────────────────────────────────┘
```

### AST node types handled

The `ASTWalker` handles the following Pandoc AST node types. Nodes not listed
here (e.g. `CodeBlock`, `RawBlock`, `RawInline`) are silently skipped.

**Block-level:**

| Node type | Handling |
|---|---|
| `Header` | Recurses into inline children; sets context to `heading-N` |
| `Para`, `Plain` | Recurses into inline children; sets context to `paragraph` |
| `BlockQuote` | Recurses into child blocks; sets context to `blockquote` |
| `BulletList`, `OrderedList` | Recurses into each item's blocks |
| `DefinitionList` | Recurses into term inlines and definition blocks |
| `Div` | Recurses into child blocks (generic container) |
| `Figure` | Recurses into child blocks |
| `Table` | Walks all head, body, and foot cell contents |
| `Math` (block) | Emits a `display_math` fragment |

**Inline-level:**

| Node type | Handling |
|---|---|
| `Str` | Emits a `text` fragment |
| `Space`, `SoftBreak`, `LineBreak` | Emits a single space character |
| `Math` | Emits `inline_math` or `display_math` fragment |
| `Emph`, `Strong`, `Strikeout`, `Superscript`, `Subscript`, `SmallCaps` | Recurses into children |
| `Quoted` | Recurses into children |
| `Span` | Recurses into children |
| `Link` | Recurses into link-text children (target URL discarded) |
| `Image` | Recurses into alt-text children (image source discarded) |
| `Note` | Recurses into footnote block children |
| `Cite` | Recurses into citation text children |

---

## 9. Data Structures

### `TextFragment`

The atomic unit of extracted content.

| Field | Type | Description |
|---|---|---|
| `kind` | `"text"` \| `"inline_math"` \| `"display_math"` | Content type |
| `content` | `str` | For `text`: plain prose. For math: the verbatim LaTeX source of the expression, without delimiters. |
| `language` | `str` | BCP-47 tag of the language active when this fragment was produced. |
| `context` | `str` | Structural location: `"body"`, `"paragraph"`, `"heading-1"` … `"heading-6"`, `"blockquote"`. |

### `ExtractedDocument`

Aggregates all fragments from one source file.

| Field / Method | Description |
|---|---|
| `source_file` | Absolute path of the input `.tex` file. |
| `default_lang` | BCP-47 tag of the document's base language. |
| `fragments` | Ordered list of `TextFragment` objects (document order). |
| `fragments_for(lang)` | Returns the sub-list for a given BCP-47 tag. |
| `all_languages()` | Returns all BCP-47 tags found, in order of first appearance. |
| `text_only(lang)` | Renders plain text for `lang` (or all languages if `None`). |
| `math_only(lang)` | Renders numbered math listing for `lang`. |
| `annotated(lang)` | Renders annotated text for `lang`. |
| `to_json()` | Serialises the full document to a JSON string. |

---

## 10. Known Limitations

**`\babelprovide` and `\setmainlanguage` are not language switches.** These
preamble declarations configure Babel/Polyglossia but do not switch the active
language in the body. They are correctly ignored by the chunker.

**Deeply nested macro expansions are not resolved.** If a user defines
`\newcommand{\myfrench}[1]{\foreignlanguage{french}{#1}}` and uses `\myfrench`,
the tool will not recognise it as a French passage. Only the seven standard
constructs listed in Section 6 are detected.

**Pandoc may silently drop unknown commands.** If the source uses non-standard
or package-specific LaTeX commands that Pandoc does not understand, the
corresponding content may be missing from the output. The tool does not attempt
to replicate a full TeX engine.

**Inline switches are emitted as separate chunks.** A `\foreignlanguage{fr}{mot}`
in the middle of an English sentence produces three chunks: the English text
before, the French word, and the English text after. The surrounding English
context is faithfully reconstructed, but the inline fragment appears in its own
`fr` output file rather than in line within the English text.

**`otherlanguage` nesting depth is tracked separately from the Polyglossia
stack.** In pathological cases involving interleaved Babel and Polyglossia
environments, the stack may desynchronise. In practice this situation does not
arise in well-formed documents.

**Math expressions are attributed to the language active at the point they
appear in the source.** A display equation inside a French `otherlanguage`
block will appear in the French math file, not the English one. This is usually
the desired behaviour.
