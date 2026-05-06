# `latexml_extract.py` — User and Developer Manual

## Table of Contents

1. [Overview](#1-overview)
2. [Requirements](#2-requirements)
3. [Quick Start](#3-quick-start)
4. [Command-Line Reference](#4-command-line-reference)
5. [Output Files](#5-output-files)
6. [Processing Pipeline](#6-processing-pipeline)
   - 6.1 [Step 1 — LaTeXML Conversion](#61-step-1--latexml-conversion)
   - 6.2 [Step 2 — XML Walk](#62-step-2--xml-walk)
   - 6.3 [Step 3 — Reassembly and Output](#63-step-3--reassembly-and-output)
7. [Language Handling](#7-language-handling)
   - 7.1 [How Language Tags Are Assigned](#71-how-language-tags-are-assigned)
   - 7.2 [Babel and Polyglossia — Limitations](#72-babel-and-polyglossia--limitations)
8. [The XML Element Sets](#8-the-xml-element-sets)
   - 8.1 [Walk Elements](#81-walk-elements)
   - 8.2 [Skip Elements](#82-skip-elements)
   - 8.3 [Heading Context Elements](#83-heading-context-elements)
   - 8.4 [Block-level Elements](#84-block-level-elements)
9. [Per-Project Configuration](#9-per-project-configuration)
   - 9.1 [Config File Formats](#91-config-file-formats)
   - 9.2 [Merge Semantics](#92-merge-semantics)
10. [The `--semantic` Flag and LaTeXML Math Attributes](#10-the---semantic-flag-and-latexml-math-attributes)
11. [Data Structures](#11-data-structures)
12. [Using the Tool as a Library](#12-using-the-tool-as-a-library)
13. [Known Limitations](#13-known-limitations)

---

## 1. Overview

`latexml_extract.py` reads a LaTeX source file and produces clean, structured
extracts of its content, separated by type and by language:

- **Plain text** per language, with mathematics replaced by short placeholders.
- **Mathematics** per language, numbered and labelled as inline or display.
- **Annotated text** per language, where each math expression is replaced by a
  labelled marker that also carries the original LaTeX source.
- **Structured JSON** covering the complete document across all languages and
  fragment types.

Unlike the other tools in the family, this tool delegates all LaTeX parsing to
**LaTeXML** — a TeX engine written in Perl that converts LaTeX to an XML
document in the DLMF LaTeXML schema. By the time this tool sees the content,
`\input` and `\include` have been followed, all macros have been expanded, math
has been separated from text into distinct XML elements, and language switches
have been resolved. The Python code's only job is to walk the resulting XML tree
and collect the fragments.

### Advantages over the pure-Python stripper

- Full macro expansion (`\newcommand`, `\def`, `\let`, complex chains) handled
  by a genuine TeX engine — not a regex approximation.
- `\input` and `\include` followed natively — no `latexpand` needed.
- Package-aware: LaTeXML ships bindings for amsmath, amsthm, hyperref, and
  approximately 100 other packages. Custom environments defined with
  `\newtheorem` are recognised automatically.
- Text and math are already separated in the XML. There are no regex heuristics
  needed on the Python side to detect math delimiters.
- Structural context (section, theorem, proof, caption, abstract) is preserved
  in the XML tree and reflected in the `context` field of each fragment.
- Math is available in both verbatim form (the `tex=` attribute, which contains
  the LaTeX source of the expression) and semantic form (the `text=` attribute,
  which carries a human-readable content-MathML-style description). The
  `--semantic` flag exposes the latter in the JSON output.

---

## 2. Requirements

| Dependency | Version | Notes |
|---|---|---|
| LaTeXML | ≥ 0.8 | The `latexml` executable must be on `PATH`, or supplied via `--latexml-bin`. Distributed as part of TeX Live (2019+) and available at https://math.nist.gov/LaTeXML/. |
| Python | ≥ 3.10 | Standard library only; no third-party packages needed. |

LaTeXML itself requires Perl ≥ 5.10 and several CPAN modules; the standard
TeX Live installation includes everything needed. On Debian/Ubuntu:

```bash
sudo apt install latexml
```

On macOS with Homebrew:

```bash
brew install latexml
```

---

## 3. Quick Start

### Basic extraction

```bash
python3 latexml_extract.py paper.tex
```

Writes all output formats into the same directory as `paper.tex`.

### Specify an output directory

```bash
python3 latexml_extract.py paper.tex --output-dir ./extracted
```

### Plain text only

```bash
python3 latexml_extract.py paper.tex --format plain
```

### Keep the intermediate XML for inspection

```bash
python3 latexml_extract.py paper.tex --keep-tmp
```

Prints the path to the temporary directory containing the `.xml` and `.log`
files. Useful for understanding what LaTeXML produced, and for debugging
unexpected output.

### Pass extra options to latexml

```bash
python3 latexml_extract.py paper.tex \
    --latexml-opts "--preload=mypackage.sty --path=/my/styles"
```

### Include semantic math in the JSON output

```bash
python3 latexml_extract.py paper.tex --format json --semantic
```

### Use an explicit latexml binary

```bash
python3 latexml_extract.py paper.tex \
    --latexml-bin /usr/local/texlive/2024/bin/latexml
```

### Per-project configuration

Place a `stripper-cfg/` directory next to the input file (see
[Section 9](#9-per-project-configuration)) to supply extra latexml options and
custom element rules automatically, without command-line flags on every run.

---

## 4. Command-Line Reference

```
python3 latexml_extract.py [OPTIONS] input.tex
```

### Positional argument

| Argument | Description |
|---|---|
| `input.tex` | Path to the `.tex` file to process. Required. |

### Options

| Option | Short | Default | Description |
|---|---|---|---|
| `--output-dir DIR` | `-o` | Same directory as `input.tex` | Directory for all output files. Created if it does not exist. |
| `--format MODE` | `-f` | `all` | Output format. One of `plain`, `annotated`, `json`, `all`. See [Section 5](#5-output-files). |
| `--default-lang BCP47` | | `en` | BCP-47 tag for the document's base language. Used when no `xml:lang` attribute is present in the XML. See [Section 7](#7-language-handling). |
| `--keep-tmp` | | | Keep the temporary XML and log files after processing. The path is printed on stdout. |
| `--latexml-bin PATH` | | Search `PATH` | Explicit path to the `latexml` executable. |
| `--latexml-opts OPTS` | | | Extra options passed verbatim to `latexml` (e.g. `"--preload=mypackage.sty"`). |
| `--semantic` | | | Include the LaTeXML semantic `text=` attribute in math fragments in the JSON output. See [Section 10](#10-the---semantic-flag-and-latexml-math-attributes). |

### Examples

```bash
# Produce only the annotated format
python3 latexml_extract.py paper.tex -f annotated

# Override the default language to French
python3 latexml_extract.py article.tex --default-lang fr

# Preload a custom LaTeXML binding and write to a specific output dir
python3 latexml_extract.py paper.tex \
    --latexml-opts "--preload=mypackage.sty" \
    --output-dir ./out

# Keep the XML for debugging, and show semantic math
python3 latexml_extract.py paper.tex --keep-tmp --semantic --format json
```

---

## 5. Output Files

All output filenames follow the pattern `STEM.TAG.SUFFIX`, where `STEM` is the
base name of the input file (without `.tex`) and `TAG` is the BCP-47 language
tag found in the XML. BCP-47 hyphens are preserved literally in filenames:
`thesis.pt-BR.txt`, `thesis.en-GB.txt`.

A file is only written if it would contain non-whitespace content.

### `--format plain`

| File | Contents |
|---|---|
| `STEM.TAG.txt` | Plain prose for that language. Inline math is replaced by ` [...] `. Display math is replaced by `[... display math ...]` on its own line. |
| `STEM.TAG.math.txt` | All math expressions for that language, numbered sequentially. Inline expressions appear as `[inline N]  $  source  $`. Display expressions appear as `[display N]` followed by `\[ source \]`. The `source` is the verbatim LaTeX from the `tex=` attribute — i.e., macros already expanded by LaTeXML. |

### `--format annotated`

| File | Contents |
|---|---|
| `STEM.TAG.annotated.txt` | Prose for that language with each math expression replaced by a labelled marker: `[INLINE_MATH_N: source]` or `[DISPLAY_MATH_N: source]`. The original (expanded) LaTeX source is preserved verbatim inside the marker. |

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
  "languages_found": ["en", "fr"],

  "fragments": [
    {
      "kind":     "text",         // "text" | "inline_math" | "display_math"
      "language": "en",           // BCP-47 tag from xml:lang
      "content":  "Let ",         // prose, or verbatim LaTeX (macros expanded)
      "context":  "paragraph"     // "body" | "paragraph" | "heading-N"
    },
    {
      "kind":     "inline_math",
      "language": "en",
      "content":  "f(x)",
      "context":  "paragraph",
      "semantic": "f of x"        // only present when --semantic is used
    }
  ],

  "summary": {
    "en": { "text_fragments": 12, "inline_math": 8, "display_math": 3 },
    "fr": { "text_fragments": 4,  "inline_math": 2, "display_math": 0 }
  }
}
```

The `semantic` field is only present in fragments where `--semantic` was
supplied and the LaTeXML `text=` attribute was non-empty.

---

## 6. Processing Pipeline

The tool has three steps. All LaTeX interpretation is handled by LaTeXML in
Step 1. Steps 2 and 3 are pure Python operating on well-structured XML.

```
 Input .tex file
        │
        ▼ ─────────────────────────────────────────────────
        │  Step 1 — LaTeXML conversion
        │
        │  latexml --dest=<tmp>.xml <input>.tex
        │
        │  LaTeXML:
        │    - Follows \input / \include natively
        │    - Expands all macros (\newcommand, \def, ...)
        │    - Separates text from math into distinct elements
        │    - Processes \begin/\end environments structurally
        │    - Reflects language switching in xml:lang attributes
        │    - Records math source in tex= and text= attributes
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Step 2 — XML walk
        │
        │  xml.etree.ElementTree parses the XML.
        │  XMLWalker walks every element:
        │
        │    <Math mode="inline"  tex="...">  → inline_math fragment
        │    <Math mode="display" tex="...">  → display_math fragment
        │    element.text / element.tail      → text fragment
        │    xml:lang="xx"                    → language switch
        │    skipped elements                 → their tail is kept
        │ ─────────────────────────────────────────────────
        │
        ▼ ─────────────────────────────────────────────────
        │  Step 3 — Reassembly and output
        │  Fragments collected into ExtractedDocument.
        │  write_outputs() produces the requested file format(s).
        │ ─────────────────────────────────────────────────
        │
        ▼
  → STEM.TAG.txt
  → STEM.TAG.math.txt
  → STEM.TAG.annotated.txt
  → STEM.extracted.json
```

### 6.1 Step 1 — LaTeXML Conversion

`latexml` is called once, directly on the original `.tex` file:

```
latexml --dest=<tmp>.xml --log=<tmp>.log --quiet [extra opts] input.tex
```

LaTeXML performs the following internally, without any pre-processing by
this tool:

- Follows every `\input` and `\include` reference recursively, exactly as a
  real TeX engine would. Multi-file documents need no prior expansion step.
- Expands all user-defined macros (`\newcommand`, `\renewcommand`, `\def`,
  `\let`, `\expandafter` chains). This includes macros defined in included
  files and macros whose definitions depend on other macros.
- Processes all known packages. LaTeXML has bindings for approximately 100
  common packages (amsmath, amsthm, theorem, hyperref, cleveref, babel,
  polyglossia, and many others). When a package is loaded with `\usepackage`,
  its LaTeXML binding is activated and the package's environments and commands
  are interpreted structurally.
- Converts the document to an XML tree in the DLMF LaTeXML namespace
  (`http://dlmf.nist.gov/LaTeXML`). In this tree, prose lives in `<p>`,
  `<para>`, and inline elements; mathematics lives in `<Math>` elements with
  their LaTeX source in the `tex=` attribute.

The temporary XML file is written to a system temporary directory and deleted
after processing unless `--keep-tmp` is given.

If `latexml` exits without producing an XML file (e.g. due to a fatal LaTeX
error), the tool prints an error and returns an empty `ExtractedDocument`.
The log file (available with `--keep-tmp`) will contain LaTeXML's diagnostic
messages.

### 6.2 Step 2 — XML Walk

The XML file is parsed with Python's standard `xml.etree.ElementTree`. The
`XMLWalker` class then walks every element in the tree recursively.

At each element the walker checks, in order:

1. **`xml:lang` attribute** — if present, the current language is updated.
   The change persists for all children of this element and is restored when
   the walker returns to the parent.

2. **`<Math>` element** — the `mode=` attribute (`"inline"` or `"display"`)
   determines the fragment kind. The `tex=` attribute provides the content.
   The element's tail text (any text that follows the `</Math>` tag inside its
   parent) is emitted as a text fragment. The Math element's children (which
   contain the internal LaTeXML math representation) are not walked —
   everything needed is already in the `tex=` attribute.

3. **Skipped elements** — elements in `_SKIP_ELEMENTS` (see
   [Section 8.2](#82-skip-elements)) have their entire subtree ignored. Only
   their tail text is emitted.

4. **Heading elements** — elements in `_HEADING_CONTEXT` (see
   [Section 8.3](#83-heading-context-elements)) update the structural context
   and emit paragraph breaks around their content.

5. **Block-level elements** — elements in the block-level set (see
   [Section 8.4](#84-block-level-elements)) emit paragraph breaks before and
   after their content.

6. **Paragraph elements** (`<p>`) — set context to `"paragraph"` for their
   content, then restore it.

7. **All other elements** — if the element tag is in `_WALK_ELEMENTS` or is
   not in `_SKIP_ELEMENTS`, the walker emits the element's `.text` and recurses
   into all children. This is the default "walk" behaviour.

Text is accumulated by `_push_text`, which merges consecutive text fragments
of the same language into a single fragment to avoid fragmentation noise.
Pure-whitespace pushes add a single space at the boundary rather than being
silently dropped, so that words adjacent to inline elements do not run together.

### 6.3 Step 3 — Reassembly and Output

The list of `TextFragment` objects produced by the walk is collected into an
`ExtractedDocument`. The `write_outputs` function then iterates over the
distinct languages in document order and writes the requested files.

---

## 7. Language Handling

### 7.1 How Language Tags Are Assigned

Language attribution in this tool is fully driven by the `xml:lang` attribute
that LaTeXML writes into its output. The walker maintains a current language
string that starts at `--default-lang` (default: `en`) and is updated whenever
an element with an `xml:lang` attribute is encountered. The update scopes
exactly to that element's subtree: when the walker returns to the parent, the
previous language is restored.

This means that any language switch LaTeXML chose to reflect in its XML output
will be picked up automatically. In practice, the LaTeXML namespace elements
that carry `xml:lang` are the same structural elements that a human reader
would associate with language boundaries: paragraphs, sections, and
block-level foreign-language environments.

If `xml:lang` is never present in the document (because no language package was
loaded, or because LaTeXML did not propagate the attribute for the specific
construct used), every fragment receives the `--default-lang` tag.

### 7.2 Babel and Polyglossia — Limitations

The most important limitation of this tool concerns multilingual documents.
While LaTeXML has bindings for both Babel and Polyglossia, its handling of
language switching is **uneven and version-dependent**. The following
limitations apply:

**`\selectlanguage` may not be reflected as `xml:lang`.**
LaTeXML processes `\selectlanguage` at the TeX level but does not always
propagate the language change to the XML output as an `xml:lang` attribute.
When it does not, the content following `\selectlanguage{french}` will be
tagged with whatever language was in scope before the switch — typically the
document default — rather than `fr`. The result is that multilingual documents
processed by this tool may appear monolingual in the output even when they are
not.

**`\begin{otherlanguage}{lang}` is more reliably handled.**
The block environment form tends to produce `xml:lang` on the containing
element because LaTeXML can attach the attribute at the `\begin` parse point.
This form is therefore more likely to result in correct per-language output
than `\selectlanguage`.

**`\foreignlanguage{lang}{text}` support is partial.**
LaTeXML processes this command but may or may not emit `xml:lang` on the
resulting inline element, depending on the LaTeXML version and the surrounding
context.

**Polyglossia named-language environments** (`\begin{french}`, `\begin{german}`,
etc.) are generally reflected correctly when LaTeXML has a binding for the
language, because they map cleanly to block-level XML elements.

**The practical consequence** is that this tool is most reliable for
**monolingual documents**, or for documents where language switching uses
`\begin{otherlanguage}` or Polyglossia named environments. For documents that
rely heavily on `\selectlanguage` or `\foreignlanguage`, the pure-Python
stripper (`python_extract.py`) or the Perl stripper (`perl_extract.pl`) will
produce more accurate language attribution, because they implement their own
language-chunking logic that operates directly on the LaTeX source.

**Workaround for `\selectlanguage`-heavy documents:**
Use `--keep-tmp` to inspect the XML file and look at which elements carry
`xml:lang`. If the document has large `\selectlanguage`-delimited sections,
consider using `python_extract.py` for those sections, or pre-processing the
source to replace `\selectlanguage` with `\begin{otherlanguage}` blocks.

**Summary table:**

| Construct | LaTeXML xml:lang reliability |
|---|---|
| `\selectlanguage{lang}` | Unreliable — may not propagate to XML |
| `\begin{otherlanguage}{lang}` | Generally reliable |
| `\begin{otherlanguage*}{lang}` | Generally reliable |
| `\foreignlanguage{lang}{text}` | Partial — version-dependent |
| `\begin{lang}` (Polyglossia) | Generally reliable |
| `\textlang{text}` (Polyglossia compact) | Unreliable |

---

## 8. The XML Element Sets

The walker's behaviour for each XML element is determined by which set the
element's tag appears in. Unknown tags not in any set fall through to the
normal-walk default.

### 8.1 Walk Elements

Elements in `_WALK_ELEMENTS` are walked normally: their `.text` is emitted,
and all children are recursed into.

| Elements |
|---|
| `document`, `article`, `book` |
| `part`, `chapter`, `section`, `subsection`, `subsubsection`, `paragraph`, `subparagraph` |
| `para`, `p` |
| `theorem`, `proof`, `lemma`, `proposition`, `corollary`, `definition` |
| `remark`, `example`, `note`, `conjecture`, `claim`, `observation`, `axiom`, `assumption` |
| `abstract`, `quote`, `quotation`, `block` |
| `itemize`, `enumerate`, `item`, `description` |
| `figure`, `table`, `caption` |
| `emph`, `text`, `title`, `tag` |
| `equation`, `equationgroup`, `inline-para` |

Custom elements can be added to this set via
`stripper-cfg/walk-elements.txt`. See [Section 9](#9-per-project-configuration).

### 8.2 Skip Elements

Elements in `_SKIP_ELEMENTS` have their entire subtree ignored. Their tail
text (the text immediately following the closing tag, inside the parent element)
is still emitted, because that tail belongs to the parent's prose flow.

| Category | Elements |
|---|---|
| Navigation / index | `resource`, `indexmark` |
| Bibliography | `bibliography`, `bibblock`, `bibitem`, `keywords` |
| LaTeXML internal math | `XMath`, `XMDual`, `XMTok`, `XMRef`, `XMApp`, `XMWrap`, `XMArg`, `XMHint`, `XMText` |
| Verbatim / code | `listing`, `verbatim`, `lstlisting` |
| Errors | `ERROR` |

The LaTeXML internal math elements (`XM*`) deserve a note. When `latexml` is
called without `--noparse`, it produces a rich semantic math representation
inside each `<Math>` element using these elements. This tool skips them
entirely because all the information needed is already in the `tex=` attribute
on the parent `<Math>` element. Skipping them prevents double-counting and
avoids including raw MathML token strings in the text output.

Custom elements can be added to the skip set via
`stripper-cfg/skip-elements.txt`.

### 8.3 Heading Context Elements

Elements in `_HEADING_CONTEXT` emit paragraph breaks and update the structural
context label, which is recorded in the `context` field of each subsequent
fragment until the next context change.

| Element | Context label |
|---|---|
| `part` | `heading-0` |
| `chapter` | `heading-1` |
| `section` | `heading-2` |
| `subsection` | `heading-3` |
| `subsubsection` | `heading-4` |
| `paragraph` | `heading-5` |
| `subparagraph` | `heading-6` |

### 8.4 Block-level Elements

The following elements emit `\n\n` before and after their content to produce
paragraph breaks in the plain-text output. They are not in a separate
named set in the code but are handled by an explicit check in `_walk_element`:

`para`, `theorem`, `proof`, `lemma`, `proposition`, `corollary`, `definition`,
`remark`, `example`, `note`, `conjecture`, `claim`, `observation`, `axiom`,
`assumption`, `abstract`, `equation`, `equationgroup`, `figure`, `table`.

---

## 9. Per-Project Configuration

Place a `stripper-cfg/` directory next to the input `.tex` file to supply
project-specific settings that are loaded automatically on every run.

### 9.1 Config File Formats

All three config files use the same plain-text format: one entry per line,
lines starting with `#` and blank lines are ignored.

**`stripper-cfg/latexml-opts.txt`** — extra options passed to `latexml`, one
per line. These are appended after any `--latexml-opts` given on the command
line, so CLI flags take precedence in ordering.

```
# Load a custom LaTeXML binding for our house style
--preload=housestyle.sty
# Tell LaTeXML where to find extra style files
--path=/path/to/my/styles
```

**`stripper-cfg/walk-elements.txt`** — XML element names added to
`_WALK_ELEMENTS`. Each name is one LaTeXML element tag (no namespace prefix,
no angle brackets). Use this when a custom LaTeXML binding produces elements
whose text content should be included in the output.

```
# Custom theorem environments defined in our binding
mytheorem
myproof
myremark
```

**`stripper-cfg/skip-elements.txt`** — XML element names added to
`_SKIP_ELEMENTS`. Use this to silence an element whose content should not
appear in the text output.

```
# Our sidebar environment is not part of the main narrative
sidebar
# Our marginalia binding produces 'marginalia' elements
marginalia
```

### 9.2 Merge Semantics

Entries in `walk-elements.txt` are **unioned** with the built-in
`_WALK_ELEMENTS` frozenset. Entries in `skip-elements.txt` are **unioned**
with `_SKIP_ELEMENTS`. Neither file can remove a built-in entry. Options in
`latexml-opts.txt` are **appended** to any `--latexml-opts` given on the CLI.

---

## 10. The `--semantic` Flag and LaTeXML Math Attributes

Every `<Math>` element in the LaTeXML XML carries two math representations:

**`tex=`** (always present) — the verbatim LaTeX source of the math expression,
as interpreted by LaTeXML after macro expansion. This is what goes into the
`content` field of every math fragment, and what appears in the `.math.txt`
and `.annotated.txt` files. For example, if the source has `$\R^n$` and
`\R` is defined as `\mathbb{R}`, the `tex=` attribute will contain
`\mathbb{R}^n`.

**`text=`** (present when LaTeXML was called without `--noparse`) — a
human-readable semantic description generated by LaTeXML's content-MathML
parser. For example, `x + y = z` might produce `text="x plus y equals z"`. For
more complex expressions the description can be quite long.

When `--semantic` is given, the `text=` value is stored in the `semantic` field
of each math fragment in the JSON output. It is only included when non-empty.
It does not appear in the `.txt` or `.annotated.txt` files.

This feature is primarily useful for accessibility workflows and for generating
training data for math recognition systems.

---

## 11. Data Structures

### `TextFragment`

The atomic unit of extracted content.

| Field | Type | Description |
|---|---|---|
| `kind` | `"text"` \| `"inline_math"` \| `"display_math"` | Content type |
| `content` | `str` | For `text`: plain prose (Unicode, no LaTeX markup). For math: the verbatim LaTeX source from the `tex=` attribute, with macros already expanded by LaTeXML. Surrounding delimiters (`$`, `\[`) are not included. |
| `language` | `str` | BCP-47 tag active when this fragment was produced, derived from the nearest enclosing `xml:lang` attribute, or from `--default-lang` if none. |
| `context` | `str` | Structural location: `"body"`, `"paragraph"`, or `"heading-N"` where N is 0–6. |
| `semantic` | `str` | LaTeXML `text=` attribute value. Empty string when `--semantic` was not used. |

### `ExtractedDocument`

Aggregates all fragments from one source file.

| Field / Method | Description |
|---|---|
| `source_file` | Absolute path of the input `.tex` file as a string. |
| `default_lang` | BCP-47 tag passed as `--default-lang`. |
| `fragments` | Ordered list of `TextFragment` objects in document order. |
| `fragments_for(lang)` | Returns the sub-list for a given BCP-47 tag. |
| `all_languages()` | Returns all BCP-47 tags found, in order of first appearance. |
| `text_only(lang=None)` | Renders plain text, replacing math with placeholders. If `lang` is `None`, covers all languages. |
| `math_only(lang=None)` | Renders a numbered listing of all math expressions. |
| `annotated(lang=None)` | Renders text with math expressions replaced by labelled markers carrying the original LaTeX source. |
| `to_json(include_semantic=False)` | Serialises the full document to a JSON string. |

---

## 12. Using the Tool as a Library

All public functions and classes are importable directly:

```python
import sys
sys.path.insert(0, "/path/to/tool")
import latexml_extract as le
from pathlib import Path

# Full pipeline from a file
doc = le.extract(
    tex_path         = Path("paper.tex"),
    default_lang     = "en",
    latexml_bin      = le.find_latexml(None),
    latexml_opts     = ["--preload=mypackage.sty"],
    keep_tmp         = False,
    include_semantic = False,
)

# Access results
print(doc.all_languages())       # e.g. ['en', 'fr']
print(doc.text_only("en"))       # English prose
print(doc.math_only("en"))       # English math expressions
data = doc.to_json()             # full JSON string

# Write output files
written = le.write_outputs(doc, "paper", Path("./out"), "all")

# Load per-project config manually
cfg = le.load_stripper_cfg(Path("paper.tex"))
print(cfg["extra_latexml_opts"])   # list of extra options
print(cfg["extra_walk_elements"])  # set of element names

# Walk an already-parsed XML tree directly
import xml.etree.ElementTree as ET
root = ET.parse("paper.xml").getroot()
walker = le.XMLWalker(
    default_lang     = "en",
    include_semantic = True,
    extra_walk       = {"mytheorem"},
    extra_skip       = {"sidebar"},
)
fragments = walker.walk(root)
for f in fragments:
    print(f.kind, f.language, repr(f.content[:60]))
```

---

## 13. Known Limitations

**Language attribution for `\selectlanguage` and `\foreignlanguage` is
unreliable.** This is the most significant limitation and is discussed in full
in [Section 7.2](#72-babel-and-polyglossia--limitations). The short version:
LaTeXML does not consistently propagate `\selectlanguage` to `xml:lang`
attributes, so content in sections introduced by `\selectlanguage` is often
tagged with the wrong language in the output. For documents that rely on these
constructs, `python_extract.py` or `perl_extract.pl` are more accurate, because
they implement their own language-switching logic directly on the LaTeX source.

**LaTeXML must succeed.** If the source contains errors that prevent LaTeXML
from producing any XML output, this tool produces no output either. Unlike the
pure-Python stripper, there is no graceful degradation to a lower-fidelity
parse — if LaTeXML fails, the tool stops. Use `--keep-tmp` to examine the log
file, and `latexml` directly on the command line to diagnose LaTeXML errors
before running this tool.

**Processing time.** LaTeXML is substantially slower than the pure-Python
tools. For large documents (hundreds of pages), the `latexml` call may take
tens of seconds or more. The Python side of this tool is very fast; the
bottleneck is always LaTeXML.

**Packages without LaTeXML bindings.** LaTeXML has bindings for approximately
100 common packages. Commands from packages that have no binding are either
passed through unexpanded or silently dropped. Check the LaTeXML documentation
and the `--keep-tmp` log for warnings about unknown packages. Custom bindings
can be loaded with `--latexml-opts "--preload=mypackage.sty"` or via
`stripper-cfg/latexml-opts.txt`.

**The `tex=` attribute contains expanded, not original, LaTeX.** The math
content in the output is what LaTeXML's TeX engine produced after macro
expansion, not what the author typed. For example, `\R^n` defined as
`\mathbb{R}^n` will appear as `\mathbb{R}^n` in the math output, not as `\R^n`.
This is generally desirable, but it means the math output cannot be trivially
round-tripped back to the original source.

**Verbatim environments are excluded.** `<listing>`, `<verbatim>`, and
`<lstlisting>` elements are in `_SKIP_ELEMENTS` and their content does not
appear in the text output. This is intentional — verbatim content is code, not
prose — but it means code listings are silently absent. Add `listing` to
`stripper-cfg/walk-elements.txt` if verbatim content is needed in the output.

**Bibliography and index content is excluded.** The `bibliography`, `bibitem`,
`bibblock`, `indexmark`, and `keywords` elements are in `_SKIP_ELEMENTS`. The
reference list and index are not part of the document prose and are excluded by
default. Add them to `stripper-cfg/walk-elements.txt` to include them.

**Structural context is not tracked below paragraph level.** The `context`
field distinguishes `"body"`, `"paragraph"`, and heading levels, but does not
distinguish theorem body from proof body, caption from main text, or abstract
from introduction. All of these map to either `"body"` or `"paragraph"` in the
current walker. Finer context granularity can be added by extending
`_walk_element` to maintain a context stack for specific element types.

**`xml:lang` tags are passed through exactly as LaTeXML writes them.** LaTeXML
may write language tags in forms that differ from the BCP-47 tags used by the
other tools in the family. For example, it may write `en-US` where
`python_extract.py` would write `en`, depending on which Babel option string
was used. If per-language output files are being compared across tools, check
that the language tags match.
