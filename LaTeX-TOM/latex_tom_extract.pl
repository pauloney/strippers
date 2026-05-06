#!/usr/bin/env perl
# latex_tom_extract.pl
# ====================
# Extract and separate text, math, and per-language content from a LaTeX
# file using LaTeX::TOM as the parsing engine.
#
# LaTeX::TOM advantages over the Python tools:
#   - Native \input / \include following (no latexpand needed)
#   - \def / \newcommand / \newenvironment application built in
#   - math=1 / plain=1 flags on every node — principled text/math tagging
#   - Reliable handling of complex argument structures
#
# Processing pipeline:
#   Pre-pass 0   latexpand (optional, for comment stripping + multi-file)
#   Pre-pass 1   normalise \(...\) -> $...$
#   Pre-pass 2   strip \todo{}, \fixme{} etc.
#   Pre-pass 3   decommand (commands with complex args: \footnote, \textcite…)
#   Pass 0       \newcommand macro expander (pure Perl)
#   Pass 1       Language chunker (regex, before TOM)
#   Pass 2       LaTeX::TOM parse of each monolingual snippet
#   Pass 3       Tree walker -> TextFragment objects
#   Post-pass    \text{} inside math extraction (regex on math TEXT nodes)
#   Output       per-language .txt / .math.txt / .annotated.txt / .json
#
# Usage:
#   perl latex_tom_extract.pl [OPTIONS] input.tex
#
# Options:
#   --output-dir DIR      Output directory (default: same as input)
#   --format FORMAT       plain|annotated|json|all (default: all)
#   --default-lang LANG   BCP-47 base language (default: en)
#   --babel-map FILE      Babel language->BCP-47 mapping file
#   --polyglossia-map FILE
#   --unknown-cmd POLICY  skip|marker|recurse (default: recurse)
#   --unknown-env POLICY  skip|marker|body (default: body)
#   --cmd-table FILE      JSON file to add/override COMMAND_TABLE
#   --env-table FILE      JSON file to add/override ENVIRONMENT_TABLE
#   --show-unknown        Report unrecognised commands/environments
#   --dump-tables         Print built-in tables as JSON and exit
#   --no-latexpand        Skip latexpand even if available
#   --latexpand-bin PATH  Path to latexpand executable
#   --latexpand-opts OPTS Extra options for latexpand
#
# Requires:
#   Perl >= 5.14
#   LaTeX::TOM  (cpanm LaTeX::TOM)
#   JSON::PP    (core since Perl 5.14)

use strict;
use warnings;
use utf8;
use open qw(:std :utf8);

use File::Basename qw(basename dirname);
use File::Spec;
use Getopt::Long qw(GetOptions);
use JSON::PP;
use List::Util qw(any);

use LaTeX::TOM;

# ===========================================================================
# BCP-47 mapping
# ===========================================================================

sub default_babel_map {
    return {
        english    => 'en',    american   => 'en-US', british  => 'en-GB',
        french     => 'fr',    german     => 'de',    spanish  => 'es',
        portuguese => 'pt',    brazilian  => 'pt-BR', italian  => 'it',
        dutch      => 'nl',    russian    => 'ru',    polish   => 'pl',
        greek      => 'el',    latin      => 'la',    catalan  => 'ca',
        swedish    => 'sv',    danish     => 'da',    finnish  => 'fi',
        norwegian  => 'no',    czech      => 'cs',    slovak   => 'sk',
        hungarian  => 'hu',    romanian   => 'ro',    turkish  => 'tr',
        arabic     => 'ar',    hebrew     => 'he',    chinese  => 'zh',
        japanese   => 'ja',    korean     => 'ko',
    };
}

sub load_mapping {
    my ($path) = @_;
    my %map;
    open my $fh, '<:utf8', $path or die "Cannot open mapping file $path: $!";
    while (<$fh>) {
        chomp;
        s/#.*//;
        next unless /\S/;
        my ($name, $tag) = split /\s+/, $_, 2;
        $map{lc $name} = $tag if $name && $tag;
    }
    close $fh;
    return \%map;
}

# ===========================================================================
# Data structures
# ===========================================================================

# A TextFragment is a hashref:
#   { kind     => 'text'|'inline_math'|'display_math',
#     content  => '...',
#     language => 'en',
#     context  => 'body'|'paragraph'|'heading-N' }

sub make_frag {
    my (%args) = @_;
    return {
        kind     => $args{kind}     // 'text',
        content  => $args{content}  // '',
        language => $args{language} // 'en',
        context  => $args{context}  // 'body',
    };
}

# ===========================================================================
# Pre-pass helpers
# ===========================================================================

sub normalise_math_delimiters {
    my ($src) = @_;
    # \(...\) -> $...$
    $src =~ s/\\\(/\$/g;
    $src =~ s/\\\)/\$/g;
    # \[...\] -> $$...$$  (TOM is fragile with \[ when preceded by non-whitespace)
    $src =~ s/\\\[/\$\$/g;
    $src =~ s/\\\]/\$\$/g;
    return $src;
}

sub strip_comments {
    # Fallback when latexpand is not used
    my ($src) = @_;
    my @lines;
    for my $line (split /\n/, $src, -1) {
        # Remove % comment not preceded by backslash
        $line =~ s/(?<!\\)%.*//;
        push @lines, $line;
    }
    return join("\n", @lines);
}

{
    my @TODO_CMDS = qw(todo TODO fixme FIXME missingfigure listoftodos);
    my $TODO_RE   = do {
        my $pat = join '|', map { quotemeta $_ } @TODO_CMDS;
        qr/\\(?:$pat)\s*\{/;
    };

    sub strip_todo {
        my ($src) = @_;
        my $result = '';
        while (length $src) {
            if ($src =~ /\G(.*?)($TODO_RE)/gcs) {
                $result .= $1;
                my $rest = substr($src, pos($src));
                my $close = find_close_brace($rest, 0);
                if ($close >= 0) {
                    $src = substr($rest, $close + 1);
                    pos($src) = 0;
                } else {
                    last;
                }
            } else {
                $result .= $src;
                last;
            }
        }
        return $result;
    }
}

sub find_close_brace {
    # Find matching } starting at position $start (which should be at a {)
    # Returns position of closing }, or -1
    my ($src, $start) = @_;
    my $depth = 0;
    my $n = length $src;
    for my $i ($start .. $n - 1) {
        my $ch = substr($src, $i, 1);
        if    ($ch eq '{') { $depth++ }
        elsif ($ch eq '}') {
            $depth--;
            return $i if $depth == 0;
        }
    }
    return -1;
}


# strip_declarations: remove bare font/style declaration commands that take
# no argument (e.g. {\semibold text}) and strip \item's optional [label].
{
    # Bare declarations: just remove the command name; surrounding text is kept.
    my @DECL_CMDS = qw(
        semibold bfseries mdseries itshape upshape slshape scshape
        rmfamily sffamily ttfamily normalfont
        tiny scriptsize footnotesize small normalsize
        large Large LARGE huge Huge
        displaystyle textstyle scriptstyle scriptscriptstyle
        centering raggedright raggedleft
        noindent indent
        sloppy fussy
    );
    my $DECL_RE = do {
        my $pat = join '|', map { quotemeta $_ } @DECL_CMDS;
        qr/\\(?:$pat)(?![a-zA-Z*])/;
    };

    sub strip_declarations {
        my ($src) = @_;
        # Remove bare declaration commands
        $src =~ s/$DECL_RE//g;
        # Strip \item's optional argument \item[...] -> \item
        $src =~ s/\\item\s*\[[^\]]*\]//g;
        $src =~ s/\\item(?![a-zA-Z*])//g;
        # Strip \begin{center}/\end{center} wrappers, keep content
        $src =~ s/\\(?:begin|end)\s*\{center\}//g;
        # Strip \begin{tikzpicture}...\end{tikzpicture} including content
        $src =~ s/\\begin\s*\{tikzpicture\}[\s\S]*?\\end\s*\{tikzpicture\}//g;
        # Replace ellipsis commands with literal ...
        $src =~ s/\\(?:ldots|dots|cdots|dotsc|dotsb|dotsm|dotsi)(?![a-zA-Z])/\.\.\./g;
        # Strip \linebreakpr first, then \linebreak (with optional [n] arg)
        $src =~ s/\\linebreakpr(?![a-zA-Z])//g;
        $src =~ s/\\linebreak\s*(?:\[[^\]]*\])?//g;
        return $src;
    }
}

# decommand: pre-pass for commands TOM misparsed due to complex args
# Policies: keep (emit first arg), drop (emit nothing),
#           last (emit last arg), skip_n (skip N args, emit rest)

my %DECOMMAND_KEEP   = map { $_ => 1 } qw(
    footnote footnotetext endnote marginpar margintext
);
my %DECOMMAND_DROP   = map { $_ => 1 } qw(
    cite textcite parencite autocite footcite fullcite pageref eqref
    citet citep citeauthor citeyear citetitle nocite
    label index glossary nomenclature
    input include includeonly
    tikzset pgfkeys
    item
);
my %DECOMMAND_LAST   = map { $_ => 1 } qw(
    textcolor colorbox mathcolor
    nomenclaturepr nomenclaturesol
);

my %DECOMMAND_SKIP_N = (
    fcolorbox       => 2,
);

sub decommand {
    my ($src) = @_;
    my %all = (%DECOMMAND_KEEP, %DECOMMAND_DROP, %DECOMMAND_LAST,
               map { $_ => 1 } keys %DECOMMAND_SKIP_N);
    return $src unless %all;

    my $pat = join '|', map { quotemeta $_ } sort { length($b) <=> length($a) } keys %all;
    my $re  = qr/\\(?:$pat)(?![a-zA-Z*])(?:\s*\[[^\]]*\])?\s*(?=\{)/;

    my $result = '';
    my $pos    = 0;
    my $n      = length $src;

    while ($pos < $n) {
        if (substr($src, $pos) =~ /\G(.*?)($re)/s) {
            my $before   = $1;
            my $matched  = $2;
            $result .= $before;
            $pos += length($before) + length($matched);

            # Extract command name
            (my $cmd_name = $matched) =~ s/^\\//;
            $cmd_name =~ s/(?:\s*\[[^\]]*\])?\s*$//;

            # Collect all brace args
            my @args;
            my $p = $pos;
            while ($p < $n && substr($src, $p, 1) eq '{') {
                my $close = find_close_brace($src, $p);
                last if $close < 0;
                push @args, substr($src, $p + 1, $close - $p - 1);
                $p = $close + 1;
                # skip whitespace between args
                $p++ while $p < $n && substr($src, $p, 1) =~ /[ \t\n]/;
            }
            $pos = $p;

            if (!@args) {
                # No args found — pass through
                $result .= $matched;
                next;
            }

            if ($DECOMMAND_DROP{$cmd_name}) {
                # emit nothing
            } elsif ($DECOMMAND_LAST{$cmd_name}) {
                $result .= ' ' . $args[-1] . ' ';
            } elsif (exists $DECOMMAND_SKIP_N{$cmd_name}) {
                my $skip = $DECOMMAND_SKIP_N{$cmd_name};
                $result .= ' ' . join(' ', @args[$skip..$#args]) . ' ';
            } else {
                # keep: emit first arg
                $result .= ' ' . $args[0] . ' ';
            }
        } else {
            $result .= substr($src, $pos);
            last;
        }
    }
    return $result;
}

# ===========================================================================
# Pass 0 — Macro expander
# ===========================================================================

my $MAX_EXPANSION = 10;

sub collect_macros {
    my ($src) = @_;
    my %macros;
    while ($src =~ /\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\([a-zA-Z]+)\}(?:\s*\[(\d+)\])?\s*\{/g) {
        my $name   = $1;
        my $nargs  = $2 // 0;
        my $start  = pos($src) - 1;  # at the opening {
        my $close  = find_close_brace($src, $start);
        next if $close < 0;
        my $body = substr($src, $start + 1, $close - $start - 1);
        $macros{$name} = { nargs => $nargs, body => $body };
    }
    return \%macros;
}

sub expand_macros {
    my ($src, $macros) = @_;
    for my $round (1 .. $MAX_EXPANSION) {
        my $changed = 0;
        for my $name (keys %$macros) {
            my $m = $macros->{$name};
            my $re = qr/\\$name(?![a-zA-Z])/;
            next unless $src =~ $re;
            if ($m->{nargs} == 0) {
                my $body  = $m->{body};
                my $count = ($src =~ s/$re/$body/gr ne $src) ? 1 : 0;
                if ($src =~ s/$re/$body/g) { $changed = 1 }
            } else {
                ($src, my $did) = expand_with_args($src, $re, $m->{nargs}, $m->{body});
                $changed = 1 if $did;
            }
        }
        last unless $changed;
    }
    return $src;
}

sub expand_with_args {
    my ($src, $re, $nargs, $body) = @_;
    my $result  = '';
    my $changed = 0;
    while ($src =~ /\G(.*?)($re)/gcs) {
        $result .= $1;
        my $rest = substr($src, pos($src));
        my @args;
        my $ok = 1;
        my $p  = 0;
        for (1 .. $nargs) {
            $p++ while $p < length($rest) && substr($rest, $p, 1) =~ /[ \t\n]/;
            if ($p >= length($rest) || substr($rest, $p, 1) ne '{') {
                $ok = 0; last;
            }
            my $close = find_close_brace($rest, $p);
            if ($close < 0) { $ok = 0; last; }
            push @args, substr($rest, $p + 1, $close - $p - 1);
            $p = $close + 1;
        }
        if ($ok && @args == $nargs) {
            my $expansion = $body;
            for my $i (1 .. $nargs) {
                $expansion =~ s/#$i/$args[$i-1]/g;
            }
            $result .= $expansion;
            pos($src) = pos($src) + $p;
            $changed  = 1;
        } else {
            $result .= $2;
        }
    }
    $result .= substr($src, pos($src) // 0);
    return ($result, $changed);
}

sub expand_user_macros {
    my ($src) = @_;
    my $macros = collect_macros($src);
    return ($src, 0) unless %$macros;
    return (expand_macros($src, $macros), scalar keys %$macros);
}

# ===========================================================================
# Pass 1 — Language chunker (identical logic to texsoup_extract.py)
# ===========================================================================

sub chunk_by_language {
    my ($src, $babel_map, $polyglossia_map, $default_lang) = @_;
    my %combined = (%$polyglossia_map, %$babel_map);  # babel wins

    my @chunks;
    my @lang_stack      = ($default_lang);
    my $otherlang_depth = 0;
    my $buf             = '';

    my $flush = sub {
        if ($buf =~ /\S/) {
            $buf .= "\n" unless $buf =~ /\n$/;
            push @chunks, [$lang_stack[-1], $buf];
        }
        $buf = '';
    };

    my $resolve = sub {
        my ($name) = @_;
        return $combined{lc $name} // $lang_stack[-1];
    };

    # Build a pattern that matches any language-switch command name.
    # We scan with /\G.../gc to advance pos() efficiently.
    # Between switches everything is accumulated in $buf via the (.*?) prefix.

    my @combined_keys = keys %combined;
    my $lang_env_pat = @combined_keys
        ? '(?:' . (join '|', map { quotemeta $_ } sort { length $b <=> length $a } @combined_keys) . ')'
        : '(?!x)x';  # never-matching fallback when map is empty

    # One big alternation: each branch is a language-switch form.
    # We use named groups so we know which branch fired.
    # qr() delimiters avoid conflict with {} in the pattern body.
    my $switch_re = qr(
        (.*?)          # text before the switch (non-greedy, dotall via /s)
        (?:
            (?<sel>  [\\]selectlanguage \s* \{ (?<sel_lang>  [^}]+ ) \} )
          | (?<obl>  [\\]begin \s* \{ otherlanguage[*]? \} \s* \{ (?<obl_lang> [^}]+ ) \} )
          | (?<obe>  [\\]end   \s* \{ otherlanguage[*]? \} )
          | (?<fgn>  [\\]foreignlanguage \s* \{ (?<fgn_lang> [^}]+ ) \} \s* \{ )
          | (?<bel>  [\\]begin \s* \{ (?<bel_env> $lang_env_pat ) \} )
          | (?<eel>  [\\]end   \s* \{ (?<eel_env> $lang_env_pat ) \} )
          | (?<tln>  [\\]text  (?<tln_lang> $lang_env_pat ) \s* \{ )
        )
    )sx;

    while ($src =~ /$switch_re/gc) {
        $buf .= $1;  # text before the switch

        if (defined $+{sel}) {
            $flush->();
            @lang_stack = ($resolve->($+{sel_lang}));

        } elsif (defined $+{obl}) {
            $flush->();
            push @lang_stack, $resolve->($+{obl_lang});
            $otherlang_depth++;

        } elsif (defined $+{obe}) {
            $flush->();
            if ($otherlang_depth > 0) {
                $otherlang_depth--;
                pop @lang_stack if @lang_stack > 1;
            }

        } elsif (defined $+{fgn}) {
            # pos() is now just after the opening { of the text argument
            my $start = pos($src);
            my $close = find_close_brace($src, $start - 1);
            if ($close >= 0) {
                $flush->();
                my $inner = substr($src, $start, $close - $start);
                $inner .= "\n" unless $inner =~ /\n$/;
                push @chunks, [$resolve->($+{fgn_lang}), $inner];
                pos($src) = $close + 1;
            }
            # if no close brace, just move on (pos stays where it is)

        } elsif (defined $+{bel}) {
            $flush->();
            push @lang_stack, $combined{lc $+{bel_env}};

        } elsif (defined $+{eel}) {
            $flush->();
            pop @lang_stack if @lang_stack > 1;

        } elsif (defined $+{tln}) {
            # pos() is now just after the opening { of the text argument
            my $lang  = $combined{lc $+{tln_lang}};
            my $start = pos($src);
            my $close = find_close_brace($src, $start - 1);
            if ($close >= 0) {
                $flush->();
                my $inner = substr($src, $start, $close - $start);
                $inner .= "\n" unless $inner =~ /\n$/;
                push @chunks, [$lang, $inner];
                pos($src) = $close + 1;
            }
        }
    }

    # Append whatever remains after the last switch
    $buf .= substr($src, pos($src) // 0);
    $flush->();
    return @chunks;
}

# ===========================================================================
# Pass 3 — Tree walker
# ===========================================================================

# Math environments that TOM does not set math=1 on — we must detect them
my $MAX_CHUNK_CHARS = 20_000;   # split chunks larger than this at paragraph breaks

sub split_chunk {
    # Split a large snippet into sub-chunks at paragraph boundaries
    # so TOM never has to parse more than MAX_CHUNK_CHARS at once.
    # Each sub-chunk gets the same language tag.
    my ($lang, $snippet) = @_;
    return ([$lang, $snippet]) if length $snippet <= $MAX_CHUNK_CHARS;

    my @parts;
    my $buf = '';
    for my $para (split /(\n\n+)/, $snippet) {
        $buf .= $para;
        if (length $buf >= $MAX_CHUNK_CHARS && $buf =~ /\n\n/) {
            push @parts, [$lang, $buf];
            $buf = '';
        }
    }
    push @parts, [$lang, $buf] if $buf =~ /\S/;
    return @parts;
}

my %MATH_ENVS = map { $_ => 1 } qw(
    align align* alignat alignat* flalign flalign*
    gather gather* multline multline* split
    eqnarray eqnarray* subequations
    cases pmatrix bmatrix vmatrix Vmatrix Bmatrix smallmatrix array
    dmath dmath* dseries dseries* dgroup dgroup*
);

# Commands whose text-content should appear in the text output
my %COMMAND_TABLE = (
    # arg:N means emit the Nth brace argument (0-indexed)
    textbf        => 'arg:0',
    semibold      => 'skip',
    textit        => 'arg:0',
    texttt        => 'arg:0',
    textrm        => 'arg:0',
    textsf        => 'arg:0',
    textsc        => 'arg:0',
    textsl        => 'arg:0',
    textup        => 'arg:0',
    textmd        => 'arg:0',
    emph          => 'arg:0',
    underline     => 'arg:0',
    overline      => 'arg:0',
    mbox          => 'arg:0',
    makebox       => 'arg:0',
    fbox          => 'arg:0',
    framebox      => 'arg:0',
    parbox        => 'arg:1',
    raisebox      => 'arg:2',
    rotatebox     => 'arg:1',
    scalebox      => 'arg:1',
    textcolor     => 'last',
    colorbox      => 'last',
    fcolorbox     => 'skip:2',
    href          => 'arg:1',
    hyperref      => 'arg:1',
    hyperlink     => 'arg:1',
    hypertarget   => 'arg:1',
    caption       => 'arg:0',
    captionof     => 'arg:1',
    subcaption    => 'arg:0',
    footnote      => 'arg:0',
    section       => 'heading:2',
    subsection    => 'heading:3',
    subsubsection => 'heading:4',
    chapter       => 'heading:1',
    part          => 'heading:0',
    paragraph     => 'heading:5',
    subparagraph  => 'heading:6',
    # markers
    ref           => 'marker:[REF]',
    cref          => 'marker:[REF]',
    Cref          => 'marker:[REF]',
    eqref         => 'marker:[EQ]',
    pageref       => 'skip',
    cite          => 'skip',
    citet         => 'skip',
    citep         => 'skip',
    today         => 'marker:[DATE]',
    # special characters
    ldots         => 'text:...',
    dots          => 'text:...',
    cdots         => 'text:...',
    textendash    => 'text:\x{2013}',
    textemdash    => 'text:\x{2014}',
    textellipsis  => 'text:...',
    copyright     => 'text:\x{00a9}',
    textcopyright => 'text:\x{00a9}',
    euro          => 'text:\x{20ac}',
    texteuro      => 'text:\x{20ac}',
    pounds        => 'text:\x{00a3}',
    ss            => 'text:\x{00df}',
    ae            => 'text:\x{00e6}',
    oe            => 'text:\x{0153}',
    o             => 'text:\x{00f8}',
    l             => 'text:\x{0142}',
    guillemotleft => 'text:\x{00ab}',
    guillemotright => 'text:\x{00bb}',
    og            => 'text:\x{00ab}',
    fg            => 'text:\x{00bb}',
    # skip (no output)
    label         => 'skip',
    index         => 'skip',
    glossary      => 'skip',
    vspace        => 'skip',
    hspace        => 'skip',
    url           => 'skip',
    includegraphics => 'skip',
    tikzset        => 'skip',
    pgfkeys        => 'skip',
    input           => 'skip',
    include         => 'skip',
    includeonly     => 'skip',
    bibliographystyle => 'skip',
    newcommand    => 'skip',
    renewcommand  => 'skip',
    providecommand => 'skip',
    newtheorem    => 'skip',
    theoremstyle  => 'skip',
    usepackage    => 'skip',
    documentclass => 'skip',
    maketitle     => 'skip',
    tableofcontents => 'skip',
    printbibliography => 'skip',
    newline       => 'newline',
    par           => 'para',
    quad          => 'space',
    qquad         => 'space',
    item          => 'item',
    noindent      => 'skip',
    indent        => 'skip',
    and           => 'text: and ',
    protect       => 'skip',
    relax         => 'skip',
);

my %ENVIRONMENT_TABLE = (
    document      => 'body',
    abstract      => 'body+para',
    center        => 'body+para',
    flushleft     => 'body+para',
    flushright    => 'body+para',
    quote         => 'body+para',
    quotation     => 'body+para',
    verse         => 'body+para',
    verbatim      => 'skip',
    'verbatim*'   => 'skip',
    lstlisting    => 'skip',
    minted        => 'skip',
    Verbatim      => 'skip',
    alltt         => 'body',
    itemize       => 'body',
    enumerate     => 'body',
    description   => 'body',
    list          => 'body',
    trivlist      => 'body',
    theorem       => 'body+para',
    lemma         => 'body+para',
    proposition   => 'body+para',
    corollary     => 'body+para',
    definition    => 'body+para',
    remark        => 'body+para',
    example       => 'body+para',
    proof         => 'body+para',
    conjecture    => 'body+para',
    claim         => 'body+para',
    observation   => 'body+para',
    notation      => 'body+para',
    assumption    => 'body+para',
    hypothesis    => 'body+para',
    exercise      => 'body+para',
    problem       => 'body+para',
    solution      => 'body+para',
    note          => 'body+para',
    fact          => 'body+para',
    axiom         => 'body+para',
    figure        => 'body',
    'figure*'     => 'body',
    table         => 'body',
    'table*'      => 'body',
    tabular       => 'skip',
    'tabular*'    => 'skip',
    tabularx      => 'skip',
    longtable     => 'skip',
    minipage      => 'body:skip1',
    subfigure     => 'body:skip1',
    tikzpicture   => 'skip',
    pgfpicture    => 'skip',
    picture       => 'skip',
    # Babel language environments handled dynamically
    otherlanguage  => 'lang',
    'otherlanguage*' => 'lang',
    # Beamer
    frame         => 'body',
    block         => 'body+para',
    alertblock    => 'body+para',
    exampleblock  => 'body+para',
    # Misc
    thebibliography => 'skip',
    theindex      => 'skip',
    titlepage     => 'skip',
    filecontents  => 'skip',
    'filecontents*' => 'skip',
);

# Math text commands — their argument is text-mode inside math
my %MATH_TEXT_CMDS = map { $_ => 1 } qw(
    text textrm textbf textit textsf texttt
    textmd textup textsc textsl
    emph mbox mathrm mathsf mathtt
    intertext shortintertext
);

# ===========================================================================
# Walker state and fragment accumulator
# ===========================================================================

package Walker;

sub new {
    my ($class, %args) = @_;
    return bless {
        language     => $args{language}     // 'en',
        lang_map     => $args{lang_map}     // {},
        cmd_table    => $args{cmd_table}    // {},
        env_table    => $args{env_table}    // {},
        unknown_cmd  => $args{unknown_cmd}  // 'recurse',
        unknown_env  => $args{unknown_env}  // 'body',
        show_unknown => $args{show_unknown} // 0,
        context      => 'body',
        fragments    => [],
        unknown_cmds => [],
        unknown_envs => [],
        lang_stack   => [$args{language} // 'en'],
    }, $class;
}

sub lang { $_[0]->{lang_stack}[-1] }

sub push_lang {
    my ($self, $lang) = @_;
    push @{$self->{lang_stack}}, $lang;
}

sub pop_lang {
    my ($self) = @_;
    pop @{$self->{lang_stack}} if @{$self->{lang_stack}} > 1;
}

sub push_text {
    my ($self, $text) = @_;
    return unless defined $text && length $text;
    my $frags = $self->{fragments};
    if (@$frags && $frags->[-1]{kind} eq 'text'
                && $frags->[-1]{language} eq $self->lang()) {
        $frags->[-1]{content} .= $text;
    } else {
        push @$frags, main::make_frag(
            kind     => 'text',
            content  => $text,
            language => $self->lang(),
            context  => $self->{context},
        );
    }
}

sub push_math {
    my ($self, $kind, $content) = @_;
    return unless defined $content && $content =~ /\S/;
    push @{$self->{fragments}}, main::make_frag(
        kind     => $kind,
        content  => $content,
        language => $self->lang(),
        context  => $self->{context},
    );
}

# Walk an entire LaTeX::TOM::Tree
sub walk_tree {
    my ($self, $tree) = @_;
    return unless $tree;
    my @nodes = $tree->getTopLevelNodes();
    for my $node (@nodes) {
        $self->walk_node($node);
    }
}

# Walk a single LaTeX::TOM::Node
sub walk_node {
    my ($self, $node) = @_;
    my $type = $node->getNodeType();

    # --- COMMENT: always skip ---
    return if $type eq 'COMMENT';

    # --- TEXT node ---
    if ($type eq 'TEXT') {
        my $text  = $node->getNodeText() // '';
        my $math  = $node->getNodeMathFlag()     // 0;
        my $plain = $node->getNodePlainTextFlag() // 0;

        if ($math) {
            # Math content — may contain \text{...} that needs extraction
            $self->emit_math_text($text, $node);
        } elsif ($plain || $text =~ /\S/) {
            # Visible text content
            $self->push_text($text);
        }
        return;
    }

    # --- GROUP node: recurse into child tree ---
    if ($type eq 'GROUP') {
        $self->walk_tree($node->getChildTree());
        return;
    }

    # --- COMMAND node ---
    if ($type eq 'COMMAND') {
        $self->handle_command($node);
        return;
    }

    # --- ENVIRONMENT node ---
    if ($type eq 'ENVIRONMENT') {
        $self->handle_environment($node);
        return;
    }
}

# Emit a math TEXT node, extracting any \text{...} fragments
sub emit_math_text {
    my ($self, $raw, $node) = @_;
    return unless $raw =~ /\S/;

    # Check if this math TEXT contains \text{} or similar commands
    # If not, emit the whole thing as a math fragment
    # Determine the math kind from the parent environment
    my $kind = $self->_math_kind_for_node($node);

    unless ($raw =~ /\\(?:text|textrm|textbf|textit|textsf|texttt|
                          textmd|textup|textsc|textsl|emph|mbox|
                          intertext|shortintertext)
                    \s*\{/x) {
        $self->push_math($kind, $raw);
        return;
    }

    # Contains \text{} — split it
    my @pieces = _split_math_on_text($raw, $kind);
    for my $piece (@pieces) {
        if ($piece->[0] eq 'math') {
            $self->push_math($kind, $piece->[1]) if $piece->[1] =~ /\S/;
        } else {
            # Recursively parse the text (it may contain nested $...$)
            # For now emit as plain text; nested math is rare here
            $self->push_text($piece->[1]);
        }
    }
}

sub _math_kind_for_node {
    my ($self, $node) = @_;
    # Walk up to find the enclosing ENV node
    my $parent = $node->getParent();
    while (defined $parent) {
        if ($parent->getNodeType() eq 'ENVIRONMENT') {
            my $class = $parent->getEnvironmentClass() // '';
            return 'display_math'
                if $class =~ /^\\\[/ || exists $MATH_ENVS{$class}
                || $class eq 'equation' || $class eq 'equation*'
                || $class eq 'displaymath';
            return 'inline_math' if $class eq '$';
        }
        $parent = $parent->getParent();
    }
    return 'inline_math';  # default
}

# Split a raw math string on \text{...} commands
# Returns list of ['math', content] and ['text', content] pairs
sub _split_math_on_text {
    my ($raw, $kind) = @_;
    my @result;
    my $math_buf = '';

    my $text_cmd_re = qr/\\(?:text|textrm|textbf|textit|textsf|texttt|
                               textmd|textup|textsc|textsl|emph|mbox|
                               intertext|shortintertext)\s*\{/x;

    my $pos = 0;
    my $n   = length $raw;

    while ($pos < $n) {
        my $rest = substr($raw, $pos);
        if ($rest =~ /\A(.*?)($text_cmd_re)/s) {
            my $before      = $1;
            my $cmd_open    = $2;
            $math_buf      .= $before;
            push @result, ['math', $math_buf] if $math_buf =~ /\S/;
            $math_buf = '';

            my $after_cmd = length($before) + length($cmd_open);
            # $pos + $after_cmd - 1 is the position of the {
            my $brace_pos = $pos + $after_cmd - 1;
            my $close = main::find_close_brace($raw, $brace_pos);
            if ($close >= 0) {
                my $text_content = substr($raw, $brace_pos + 1, $close - $brace_pos - 1);
                push @result, ['text', $text_content];
                $pos = $close + 1;
            } else {
                $math_buf .= $cmd_open;
                $pos += $after_cmd;
            }
        } else {
            $math_buf .= $rest;
            last;
        }
    }
    push @result, ['math', $math_buf] if $math_buf =~ /\S/;
    return @result;
}

# Handle a COMMAND node
sub handle_command {
    my ($self, $node) = @_;
    my $name = $node->getCommandName() // '';

    # Language switching
    if ($name eq 'selectlanguage') {
        my $lang_name = $self->_first_text($node->getChildTree());
        my $bcp47 = $self->{lang_map}{lc $lang_name} // $self->lang();
        $self->{lang_stack} = [$bcp47];
        return;
    }

    if ($name eq 'foreignlanguage') {
        # First arg (child tree): language name
        # Second arg: next sibling GROUP (confirmed by Test 16)
        my $lang_name = $self->_first_text($node->getChildTree());
        my $bcp47 = $self->{lang_map}{lc $lang_name} // $self->lang();
        my $sibling = $node->getNextGroupNode();
        if (defined $sibling) {
            $self->push_lang($bcp47);
            $self->walk_tree($sibling->getChildTree()) if $sibling->getChildTree();
            $self->pop_lang();
        }
        return;
    }

    # \textLANG{text} Polyglossia inline
    if ($name =~ /^text(.+)$/i) {
        my $suffix = lc $1;
        if (exists $self->{lang_map}{$suffix}) {
            my $bcp47 = $self->{lang_map}{$suffix};
            $self->push_lang($bcp47);
            $self->walk_tree($node->getChildTree());
            $self->pop_lang();
            return;
        }
    }

    # Look up in command table
    my $action = $self->{cmd_table}{$name};

    if (!defined $action) {
        push @{$self->{unknown_cmds}}, $name if $self->{show_unknown};
        my $policy = $self->{unknown_cmd};
        if ($policy eq 'skip') { return }
        elsif ($policy eq 'marker') { $self->push_text("[CMD: \\$name]"); return }
        else { $self->walk_tree($node->getChildTree()); return }
    }

    $self->apply_cmd_action($node, $name, $action);
}

sub apply_cmd_action {
    my ($self, $node, $name, $action) = @_;

    if ($action eq 'skip' || $action eq 'skip_args') { return }

    if ($action eq 'recurse') {
        $self->walk_tree($node->getChildTree());
        return;
    }

    if ($action eq 'item') {
        $self->push_text("\n");
        my $child_tree = $node->getChildTree() or return;
        my $skipped_opt = 0;
        for my $ch ($child_tree->getTopLevelNodes()) {
            # Skip the first GROUP — it is the optional [label] argument
            if (!$skipped_opt && $ch->getNodeType() eq 'GROUP') { $skipped_opt = 1; next }
            $self->walk_node($ch);
        }
        return;
    }
    if ($action eq 'space') { $self->push_text(' '); return }
    if ($action eq 'newline') { $self->push_text("\n"); return }
    if ($action eq 'para') { $self->push_text("\n\n"); return }

    if ($action =~ /^text:(.*)$/) {
        $self->push_text($1);
        return;
    }

    if ($action =~ /^marker:(.*)$/) {
        $self->push_text($1);
        return;
    }

    if ($action =~ /^heading:(\d+)$/) {
        my $level = $1;
        my $old_ctx = $self->{context};
        $self->{context} = "heading-$level";
        $self->push_text("\n\n");
        $self->walk_tree($node->getChildTree());
        $self->push_text("\n");
        $self->{context} = $old_ctx;
        return;
    }

    if ($action eq 'arg:0') {
        $self->walk_tree($node->getChildTree());
        return;
    }

    if ($action =~ /^arg:(\d+)$/) {
        my $idx = $1;
        # Collect all GROUP siblings
        my @groups = $self->_collect_group_siblings($node);
        if ($idx <= $#groups) {
            $self->walk_tree($groups[$idx]->getChildTree());
        } elsif ($idx == 0) {
            $self->walk_tree($node->getChildTree());
        }
        return;
    }

    if ($action eq 'last') {
        my @groups = $self->_collect_group_siblings($node);
        if (@groups) {
            $self->walk_tree($groups[-1]->getChildTree());
        } else {
            $self->walk_tree($node->getChildTree());
        }
        return;
    }

    if ($action =~ /^skip:(\d+)$/) {
        my $skip = $1;
        # arg:0 is the child tree; args 1..N are sibling GROUPs
        my @groups = $self->_collect_group_siblings($node);
        # groups[0] = first sibling GROUP (i.e. arg:1)
        for my $i ($skip .. $#groups) {
            $self->walk_tree($groups[$i]->getChildTree());
        }
        return;
    }

    # Fallback: recurse into child
    $self->walk_tree($node->getChildTree());
}

# Collect all sibling GROUP nodes following a COMMAND node
sub _collect_group_siblings {
    my ($self, $node) = @_;
    my @groups;
    my $sib = $node->getNextSibling();
    while (defined $sib) {
        my $t = $sib->getNodeType();
        if ($t eq 'GROUP') {
            push @groups, $sib;
        } elsif ($t eq 'TEXT') {
            my $txt = $sib->getNodeText() // '';
            last unless $txt =~ /^\s*$/;
        } else {
            last;
        }
        $sib = $sib->getNextSibling();
    }
    return @groups;
}

# Get first TEXT content from a tree (used for language-command args)
sub _first_text {
    my ($self, $tree) = @_;
    return '' unless $tree;
    my @nodes = $tree->getTopLevelNodes();
    for my $n (@nodes) {
        return $n->getNodeText() // '' if $n->getNodeType() eq 'TEXT';
    }
    return '';
}

# Handle an ENVIRONMENT node
sub handle_environment {
    my ($self, $node) = @_;
    my $class = $node->getEnvironmentClass() // '';

    # Math environments — check class name first to correctly distinguish
    # inline ($...$) from display (\[...\], equation, align*, etc.).
    # We cannot rely on math_flag alone because TOM sets math=1 on both.
    my $math_flag = $node->getNodeMathFlag() // 0;

    # Inline math: only $...$ (class eq '$')
    my $is_inline_math = ($class eq '$');

    # Display math: \[...\], $$...$$, named display environments,
    # and our extended list (align*, gather*, etc.) which TOM marks math=0
    my $is_display_math = !$is_inline_math && (
           $math_flag
        || $class =~ /^\\\[/
        || $class eq '$$'
        || exists $MATH_ENVS{$class}
        || $class =~ /^(?:equation|displaymath)(\*?)$/
    );

    if ($is_display_math || $is_inline_math) {
        my $kind = $is_display_math ? 'display_math' : 'inline_math';
        # Collect all text from math nodes inside this environment
        my $math_content = $self->_collect_math_source($node);
        if ($math_content =~ /\S/) {
            # Check for \text{} commands inside
            if ($math_content =~ /\\(?:text|mbox|emph)\s*\{/) {
                my @pieces = _split_math_on_text($math_content, $kind);
                for my $piece (@pieces) {
                    if ($piece->[0] eq 'math') {
                        $self->push_math($kind, $piece->[1]) if $piece->[1] =~ /\S/;
                    } else {
                        $self->push_text($piece->[1]) if $piece->[1] =~ /\S/;
                    }
                }
            } else {
                $self->push_math($kind, $math_content);
            }
        }
        return;
    }

    # Babel/Polyglossia otherlanguage
    if ($class eq 'otherlanguage' || $class eq 'otherlanguage*') {
        # First child GROUP contains the language name; remaining nodes are body.
        # From TOM exploration: [GROUP]{portuguese} [TEXT]body...
        my $lang_name  = '';
        my $child_tree = $node->getChildTree();
        my $found_lang = 0;
        if ($child_tree) {
            my @children = $child_tree->getTopLevelNodes();
            for my $ch (@children) {
                if (!$found_lang && $ch->getNodeType() eq 'GROUP') {
                    $lang_name = $self->_first_text($ch->getChildTree());
                    $found_lang = 1;
                    next;  # skip this node when walking body
                }
            }
        }
        my $bcp47 = $self->{lang_map}{lc $lang_name} // $self->lang();
        $self->push_lang($bcp47);
        $self->push_text("\n\n");
        # Walk body nodes — everything after the first GROUP
        if ($child_tree) {
            my @children = $child_tree->getTopLevelNodes();
            my $skip_first_group = 1;
            for my $ch (@children) {
                if ($skip_first_group && $ch->getNodeType() eq 'GROUP') {
                    $skip_first_group = 0;
                    next;
                }
                $self->walk_node($ch);
            }
        }
        $self->push_text("\n\n");
        $self->pop_lang();
        return;
    }

    # Check environment table
    my $action = $self->{env_table}{$class};

    if (!defined $action) {
        push @{$self->{unknown_envs}}, $class if $self->{show_unknown};
        my $policy = $self->{unknown_env};
        if    ($policy eq 'skip')   { return }
        elsif ($policy eq 'marker') {
            $self->push_text("\n[ENV: $class]\n");
            $self->walk_tree($node->getChildTree());
            $self->push_text("\n[/ENV: $class]\n");
        }
        else { $self->walk_tree($node->getChildTree()) }
        return;
    }

    if ($action eq 'skip')       { return }
    if ($action eq 'body')       { $self->walk_tree($node->getChildTree()); return }
    if ($action =~ /^body:skip(\d+)/) {
        my $skip = $1;
        my $child_tree = $node->getChildTree() or return;
        my @children = $child_tree->getTopLevelNodes();
        my $skipped = 0;
        for my $ch (@children) {
            if ($skipped < $skip && $ch->getNodeType() eq 'GROUP') { $skipped++; next }
            $self->walk_node($ch);
        }
        return;
    }
    if ($action eq 'body+para')  {
        $self->push_text("\n\n");
        $self->walk_tree($node->getChildTree());
        $self->push_text("\n\n");
        return;
    }
    if ($action =~ /^marker:(.*)$/) { $self->push_text($1); return }
    # Fallback
    $self->walk_tree($node->getChildTree());
}

# Collect the full LaTeX source of a math environment by gathering
# all TEXT node content recursively.  We cannot use getAllNodes() on
# child trees (it may not exist there), so we walk manually.
sub _collect_math_source {
    my ($self, $node) = @_;
    my $child_tree = $node->getChildTree() or return '';
    return $self->_collect_text_recursive($child_tree);
}

sub _collect_text_recursive {
    my ($self, $tree) = @_;
    return '' unless $tree;
    my $buf = '';
    my @nodes = $tree->getTopLevelNodes();
    for my $n (@nodes) {
        my $t = $n->getNodeType();
        if ($t eq 'TEXT') {
            $buf .= $n->getNodeText() // '';
        } elsif ($t eq 'GROUP' || $t eq 'ENVIRONMENT' || $t eq 'COMMAND') {
            $buf .= $self->_collect_text_recursive($n->getChildTree());
        }
    }
    return $buf;
}

package main;

# ===========================================================================
# ExtractedDocument
# ===========================================================================

sub text_only {
    my ($frags, $lang) = @_;
    my @parts;
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        if    ($f->{kind} eq 'text')         { push @parts, $f->{content} }
        elsif ($f->{kind} eq 'inline_math')  { push @parts, ' [...] ' }
        elsif ($f->{kind} eq 'display_math') { push @parts, "\n[... display math ...]\n" }
    }
    return normalise_whitespace(join('', @parts));
}

sub math_only {
    my ($frags, $lang) = @_;
    my @lines;
    my ($in, $dn) = (0, 0);
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        if ($f->{kind} eq 'inline_math') {
            $in++;
            push @lines, "[inline $in]  \$  $f->{content}  \$";
        } elsif ($f->{kind} eq 'display_math') {
            $dn++;
            push @lines, "[display $dn]\n\\[\n  $f->{content}\n\\]";
        }
    }
    return join("\n\n", @lines);
}

sub annotated {
    my ($frags, $lang) = @_;
    my @parts;
    my ($in, $dn) = (0, 0);
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        if    ($f->{kind} eq 'text')         { push @parts, $f->{content} }
        elsif ($f->{kind} eq 'inline_math')  { $in++; push @parts, "[INLINE_MATH_$in: $f->{content}]" }
        elsif ($f->{kind} eq 'display_math') { $dn++; push @parts, "\n[DISPLAY_MATH_$dn:\n  $f->{content}\n]" }
    }
    return normalise_whitespace(join('', @parts));
}

sub to_json_str {
    my ($frags, $source, $default_lang) = @_;
    my %langs_seen;
    my @langs_order;
    for my $f (@$frags) {
        unless ($langs_seen{$f->{language}}++) {
            push @langs_order, $f->{language};
        }
    }
    my %summary;
    for my $l (@langs_order) {
        $summary{$l} = { text_fragments => 0, inline_math => 0, display_math => 0 };
    }
    for my $f (@$frags) {
        my $l = $f->{language};
        if    ($f->{kind} eq 'text')         { $summary{$l}{text_fragments}++ }
        elsif ($f->{kind} eq 'inline_math')  { $summary{$l}{inline_math}++ }
        elsif ($f->{kind} eq 'display_math') { $summary{$l}{display_math}++ }
    }
    my $coder = JSON::PP->new->utf8->pretty->canonical;
    return $coder->encode({
        source           => $source,
        default_language => $default_lang,
        languages_found  => \@langs_order,
        fragments        => $frags,
        summary          => \%summary,
    });
}

sub all_languages {
    my ($frags) = @_;
    my %seen;
    my @langs;
    for my $f (@$frags) {
        push @langs, $f->{language} unless $seen{$f->{language}}++;
    }
    return @langs;
}

sub normalise_whitespace {
    my ($s) = @_;
    # Strip residual spacing commands
    $s =~ s/\\\\(\*|\[[^\]]*\])?/ /g;     # \\ line breaks
    $s =~ s/\\[,;:!]/ /g;                  # math spacing
    $s =~ s/\\ / /g;                       # backslash-space
    $s =~ s/\\[>\<=]/ /g;                  # tabbing commands
    $s =~ s/\\(?:quad|qquad|enspace|enskip|thinspace|medspace|thickspace)/ /g;
    $s =~ s/\\(?:hspace|vspace)\*?\{[^}]*\}/ /g;
    $s =~ s/\\(?:kern|hskip|vskip|mspace)\s*[-0-9.]+\s*\w*/ /g;
    $s =~ s/\\(?:phantom|hphantom|vphantom|strut|mathstrut)(?:\{[^}]*\})?//g;
    $s =~ s/\\(?:noindent|indent|relax|protect)//g;
    $s =~ s/\\(?:par|newline)(?![a-zA-Z])/\n\n/g;
    $s =~ s/\\(?:medskip|smallskip|bigskip)(?![a-zA-Z])/\n/g;
    $s =~ s/\\([^a-zA-Z\s\\])/$1/g;       # catch-all: \X -> X
    # Normalise whitespace
    $s =~ s/[ \t]+/ /g;
    $s =~ s/ +\n/\n/g;
    $s =~ s/\n{3,}/\n\n/g;
    $s =~ s/^\s+|\s+$//g;
    return $s;
}

# ===========================================================================
# Output writers
# ===========================================================================

sub write_outputs {
    my ($frags, $stem, $out_dir, $format, $source, $default_lang) = @_;

    my %langs_seen;
    my @langs;
    for my $f (@$frags) {
        push @langs, $f->{language} unless $langs_seen{$f->{language}}++;
    }

    my @written;

    for my $lang (@langs) {
        my $tag = $lang;

        if ($format eq 'plain' || $format eq 'all') {
            my $text = text_only($frags, $lang);
            my $math = math_only($frags, $lang);
            if ($text =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$tag.txt");
                open my $fh, '>:utf8', $path or die "Cannot write $path: $!";
                print $fh $text;
                close $fh;
                push @written, $path;
            }
            if ($math =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$tag.math.txt");
                open my $fh, '>:utf8', $path or die "Cannot write $path: $!";
                print $fh $math;
                close $fh;
                push @written, $path;
            }
        }

        if ($format eq 'annotated' || $format eq 'all') {
            my $ann = annotated($frags, $lang);
            if ($ann =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$tag.annotated.txt");
                open my $fh, '>:utf8', $path or die "Cannot write $path: $!";
                print $fh $ann;
                close $fh;
                push @written, $path;
            }
        }
    }

    if ($format eq 'json' || $format eq 'all') {
        my $json = to_json_str($frags, $source, $default_lang);
        my $path = File::Spec->catfile($out_dir, "$stem.extracted.json");
        open my $fh, '>:utf8', $path or die "Cannot write $path: $!";
        print $fh $json;
        close $fh;
        push @written, $path;
    }

    return @written;
}

# ===========================================================================
# latexpand integration
# ===========================================================================

sub find_latexpand {
    my ($bin) = @_;
    return $bin if $bin && -x $bin;
    for my $dir (split /:/, $ENV{PATH} // '') {
        my $p = "$dir/latexpand";
        return $p if -x $p;
    }
    return undef;
}

sub run_latexpand {
    my ($tex_path, $lx_bin, $extra_opts) = @_;
    my $dir  = dirname($tex_path);
    my $file = basename($tex_path);
    my $cmd  = join(' ', $lx_bin, @$extra_opts, quotemeta($file));
    my $orig_dir = File::Spec->rel2abs('.');
    chdir $dir or die "Cannot chdir to $dir: $!";
    my $output = `$cmd 2>/dev/null`;
    chdir $orig_dir;
    return $? == 0 && length($output) ? $output : undef;
}

# ===========================================================================
# Load JSON override table
# ===========================================================================

sub load_table_override {
    my ($path, $base) = @_;
    open my $fh, '<:utf8', $path or die "Cannot open $path: $!";
    my $content = do { local $/; <$fh> };
    close $fh;
    my $override = JSON::PP->new->utf8->decode($content);
    return { %$base, %$override };
}

# ===========================================================================
# Main pipeline
# ===========================================================================

sub run {
    my %opts = (
        'output-dir'       => undef,
        'format'           => 'all',
        'default-lang'     => 'en',
        'babel-map'        => undef,
        'polyglossia-map'  => undef,
        'unknown-cmd'      => 'recurse',
        'unknown-env'      => 'body',
        'cmd-table'        => undef,
        'env-table'        => undef,
        'show-unknown'     => 0,
        'dump-tables'      => 0,
        'no-latexpand'     => 0,
        'latexpand-bin'    => undef,
        'latexpand-opts'   => '',
    );

    GetOptions(
        'output-dir=s'      => \$opts{'output-dir'},
        'format=s'          => \$opts{'format'},
        'default-lang=s'    => \$opts{'default-lang'},
        'babel-map=s'       => \$opts{'babel-map'},
        'polyglossia-map=s' => \$opts{'polyglossia-map'},
        'unknown-cmd=s'     => \$opts{'unknown-cmd'},
        'unknown-env=s'     => \$opts{'unknown-env'},
        'cmd-table=s'       => \$opts{'cmd-table'},
        'env-table=s'       => \$opts{'env-table'},
        'show-unknown'      => \$opts{'show-unknown'},
        'dump-tables'       => \$opts{'dump-tables'},
        'no-latexpand'      => \$opts{'no-latexpand'},
        'latexpand-bin=s'   => \$opts{'latexpand-bin'},
        'latexpand-opts=s'  => \$opts{'latexpand-opts'},
    ) or die "Usage: $0 [options] input.tex\n";

    if ($opts{'dump-tables'}) {
        my $coder = JSON::PP->new->utf8->pretty->canonical;
        print "=== COMMAND_TABLE ===\n";
        print $coder->encode(\%COMMAND_TABLE);
        print "\n=== ENVIRONMENT_TABLE ===\n";
        print $coder->encode(\%ENVIRONMENT_TABLE);
        return;
    }

    my $tex_path = shift @ARGV or die "Usage: $0 [options] input.tex\n";
    -f $tex_path or die "File not found: $tex_path\n";

    # Load mapping tables
    my $babel_map = $opts{'babel-map'}
        ? load_mapping($opts{'babel-map'})
        : default_babel_map();
    my $poly_map = $opts{'polyglossia-map'}
        ? load_mapping($opts{'polyglossia-map'})
        : default_babel_map();
    my %lang_map = (%$poly_map, %$babel_map);  # babel wins

    # Load dispatch table overrides
    my $cmd_table = $opts{'cmd-table'}
        ? load_table_override($opts{'cmd-table'}, \%COMMAND_TABLE)
        : { %COMMAND_TABLE };
    my $env_table = $opts{'env-table'}
        ? load_table_override($opts{'env-table'}, \%ENVIRONMENT_TABLE)
        : { %ENVIRONMENT_TABLE };

    my $default_lang = $opts{'default-lang'};
    my $tex_abs      = File::Spec->rel2abs($tex_path);
    my $stem         = basename($tex_path, '.tex');
    my $out_dir      = $opts{'output-dir'} // dirname($tex_abs);
    mkdir $out_dir unless -d $out_dir;

    my $T0 = time();
    printf "Processing %s...\n", basename($tex_path);

    # Pre-pass 0: latexpand
    my $src;
    my $used_latexpand = 0;
    unless ($opts{'no-latexpand'}) {
        my $lx = find_latexpand($opts{'latexpand-bin'});
        if ($lx) {
            my $t = time();
            printf "  [pre0] latexpand (%s)...\n", $lx;
            my @lx_opts = split /\s+/, $opts{'latexpand-opts'};
            $src = run_latexpand($tex_abs, $lx, \@lx_opts);
            if ($src) {
                $used_latexpand = 1;
                printf "  [pre0] OK: %d chars in %ds.\n", length $src, time()-$t;
            } else {
                warn "  [pre0] latexpand failed — reading file directly.\n";
            }
        } else {
            print "  [pre0] latexpand not found — reading file directly.\n";
        }
    }
    unless (defined $src) {
        my $t = time();
        open my $fh, '<:utf8', $tex_abs or die "Cannot read $tex_abs: $!";
        $src = do { local $/; <$fh> };
        close $fh;
        printf "  [pre0] File read: %d chars in %ds.\n", length $src, time()-$t;
    }

    # Pre-pass 1: normalise math delimiters
    { my $t = time();
      $src = normalise_math_delimiters($src);
      printf "  [pre1] Math delimiter normalisation in %ds.\n", time()-$t; }

    # Pre-pass 2: strip comments (only if latexpand did not do it)
    if ($used_latexpand) {
        print "  [pre2] Comment stripping skipped (latexpand did it).\n";
    } else {
        my $t = time();
        $src = strip_comments($src);
        printf "  [pre2] Comment stripping in %ds.\n", time()-$t;
    }

    # Pre-pass 3: strip \todo{} etc.
    { my $t = time(); my $before = length $src;
      $src = strip_todo($src);
      printf "  [pre3] strip_todo: removed %d chars in %ds.\n",
          $before - length $src, time()-$t; }

    # Pre-pass 3b: strip bare declarations and \item optional args
    { my $t = time(); my $before = length $src;
      $src = strip_declarations($src);
      printf "  [pre3b] strip_declarations: %+d chars in %ds.\n",
          length($src) - $before, time()-$t; }

    # Pre-pass 4: decommand
    { my $t = time(); my $before = length $src;
      $src = decommand($src);
      printf "  [pre4] decommand: %+d chars in %ds.\n",
          length($src) - $before, time()-$t; }

    # Pass 0: macro expansion
    { my $t = time();
      my ($expanded, $n_macros) = expand_user_macros($src);
      $src = $expanded;
      printf "  [pass0] Macro expansion: %d macro(s) in %ds.\n", $n_macros, time()-$t; }

    # Strip preamble
    { my $t = time();
      if ($src =~ /\\begin\s*\{document\}/i) {
          $src =~ s/.*?\\begin\s*\{document\}//si;
          printf "  [pre] Preamble stripped — body: %d chars in %ds.\n",
              length $src, time()-$t;
      } else {
          print "  [pre] No \\begin{document} found — using full source.\n";
      } }

    # Pass 1: language chunker
    my @chunks;
    { my $t = time();
      print "  [pass1] Language chunker...\n";
      @chunks = chunk_by_language($src, $babel_map, $poly_map, $default_lang);
      @chunks = ([$default_lang, $src]) unless @chunks;
      printf "  [pass1] %d chunk(s) in %ds.\n", scalar @chunks, time()-$t; }

    # Split large chunks at paragraph boundaries so TOM parse stays fast
    my @tom_chunks;
    for my $chunk (@chunks) {
        push @tom_chunks, split_chunk(@$chunk);
    }
    printf "  [pass1] %d chunk(s) after paragraph-splitting (max %dk each).\n",
        scalar @tom_chunks, $MAX_CHUNK_CHARS / 1000;

    # Pass 2+3: TOM parse + tree walk
    # LaTeX::TOM->new(warn_level, read_inputs, apply_mappings)
    # warn_level=2: print errors to STDERR but do not die
    # read_inputs=0: we use latexpand for input/include following
    # apply_mappings=1: in practice does not expand \newcommand (Test 7).
    my $parser = LaTeX::TOM->new(2, 0, 1);
    my @all_frags;
    my @all_unknown_cmds;
    my @all_unknown_envs;
    my ($t_parse_total, $t_walk_total) = (0, 0);

    for my $i (0 .. $#tom_chunks) {
        my ($lang, $snippet) = @{$tom_chunks[$i]};
        next unless $snippet =~ /\S/;
        printf "  [pass2] chunk %d/%d  lang=%-12s  %d chars\n",
            $i+1, scalar @tom_chunks, $lang, length $snippet;

        my $t_p = time();
        print "          Parsing with TOM...\n";
        my $tree = eval { $parser->parse($snippet) };
        $t_parse_total += time() - $t_p;
        if ($@) {
            warn "  WARNING: TOM parse failed for chunk $i ($lang): $@\n";
            next;
        }
        printf "          TOM parse done in %ds.\n", time()-$t_p;

        my $t_w = time();
        print "          Walking tree...\n";
        my $walker = Walker->new(
            language     => $lang,
            lang_map     => \%lang_map,
            cmd_table    => $cmd_table,
            env_table    => $env_table,
            unknown_cmd  => $opts{'unknown-cmd'},
            unknown_env  => $opts{'unknown-env'},
            show_unknown => $opts{'show-unknown'},
        );
        $walker->walk_tree($tree);
        $t_walk_total += time() - $t_w;
        printf "          Walk done in %ds, %d fragments.\n",
            time()-$t_w, scalar @{$walker->{fragments}};

        push @all_frags,        @{$walker->{fragments}};
        push @all_unknown_cmds, @{$walker->{unknown_cmds}};
        push @all_unknown_envs, @{$walker->{unknown_envs}};
    }
    printf "  [pass2] Total TOM parse: %ds  walk: %ds\n",
        $t_parse_total, $t_walk_total;

    # Write outputs
    { my $t = time();
      print "  [output] Writing files...\n";
      my @written_tmp = write_outputs(
          \@all_frags, $stem, $out_dir,
          $opts{'format'}, $tex_abs, $default_lang,
      );
      printf "  [output] %d file(s) written in %ds.\n",
          scalar @written_tmp, time()-$t;
      # store for summary below
      our @written = @written_tmp; }

    printf "  Total elapsed: %ds.\n", time()-$T0;

    # Summary
    my %langs_seen;
    my @langs;
    for my $f (@all_frags) {
        push @langs, $f->{language} unless $langs_seen{$f->{language}}++;
    }

    print "\n", '=' x 62, "\n";
    print "  Extraction summary\n";
    print '=' x 62, "\n";
    printf "  Source file       : %s\n", basename($tex_path);
    printf "  latexpand         : %s\n", $used_latexpand ? 'yes' : 'no (fallback)';
    printf "  Default language  : %s\n", $default_lang;
    printf "  Languages found   : %s\n", @langs ? join(', ', @langs) : '(none)';
    print "\n";
    for my $lang (@langs) {
        my ($nt, $ni, $nd) = (0, 0, 0);
        for my $f (@all_frags) {
            next unless $f->{language} eq $lang;
            $nt++ if $f->{kind} eq 'text';
            $ni++ if $f->{kind} eq 'inline_math';
            $nd++ if $f->{kind} eq 'display_math';
        }
        printf "  [%-14s]  text=%4d  inline_math=%3d  display_math=%3d\n",
            $lang, $nt, $ni, $nd;
    }

    if ($opts{'show-unknown'} && (@all_unknown_cmds || @all_unknown_envs)) {
        print "\n";
        if (@all_unknown_cmds) {
            my %cnt;
            $cnt{$_}++ for @all_unknown_cmds;
            print "  Unknown commands (top 20):\n";
            for my $name (sort { $cnt{$b} <=> $cnt{$a} } keys %cnt) {
                printf "    \\%-30s %d\x{d7}\n", $name, $cnt{$name};
                last if --my $limit20 <= 0;
            }
        }
        if (@all_unknown_envs) {
            my %cnt;
            $cnt{$_}++ for @all_unknown_envs;
            print "  Unknown environments:\n";
            for my $name (sort { $cnt{$b} <=> $cnt{$a} } keys %cnt) {
                printf "    %-32s %d\x{d7}\n", $name, $cnt{$name};
            }
        }
    }

    print "\n  Files written:\n";
    printf "    -> %s\n", basename($_) for our @written;
    print '=' x 62, "\n";
}

run();
