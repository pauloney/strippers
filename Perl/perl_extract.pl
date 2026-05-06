#!/usr/bin/env perl
# perl_extract.pl
# ===============
# Extract and separate text, math, and per-language content from a LaTeX file.
#
# Pure Perl — no external parser dependencies.
#
# Processing pipeline
# -------------------
#   Pre-pass   Input expansion — either native (expand_inputs, default) or via
#              latexpand (--latexpand). latexpand also strips comments, so
#              Pass 0 is skipped when latexpand succeeds.
#   Pass 0     strip_comments  Remove % comments (escape-aware; skipped when
#              latexpand was used)
#   Pass 1     keep_document_body   Strip preamble and \end{document} trailer
#   Pass 2     tokenize        Lex into command / escaped / brace / math tokens
#   Pass 3     parse_tokens    Apply config-file rules; handle language switches
#   Pass 4     apply_conversion_table  Active-character and char substitutions
#   Pass 5     split_math_text Separate text channel from math channel
#   Output     write_outputs   Write per-language .txt / .math.txt /
#                              .annotated.txt and .extracted.json
#
# Language switching supported
# ----------------------------
#   \selectlanguage{lang}
#   \begin{otherlanguage}{lang} ... \end{otherlanguage}   (Babel)
#   \begin{otherlanguage*}{lang} ... \end{otherlanguage*} (Babel)
#   \foreignlanguage{lang}{text}                          (Babel)
#   \begin{lang} ... \end{lang}                           (Polyglossia)
#   \textlang{text}                                       (compact form)
#
# Built-in defaults (compiled into the tool, formerly Perl/config/*.txt):
#   active-characters, conversion-table, eliminate-commands-only,
#   eliminate-commands-with-content, eliminate-environments-{only,
#   plus-options,all}, remove-{no,with}-content, replace-commands,
#   text-to-be-preserved, math_delimiters.
#
# Per-project overrides (merged on top of built-ins at runtime):
#   stripper-cfg/<name>.txt  next to the input file
#   any --config DIR         passed on the command line
#
# BCP-47 reference data (fixed, not configurable):
#   <project-root>/Aux/BCP-47_Babel_mapping
#   <project-root>/Aux/BCP-47_Polyglossia_mapping
#
# Usage
# -----
#   perl perl_extract.pl [OPTIONS] input.tex
#
# Options
#   --output-dir DIR      Output directory (default: same as input file)
#   --format FORMAT       plain | annotated | json | all  (default: all)
#   --default-lang LANG   BCP-47 tag for the document base language (default: en)
#   --config DIR          Extra config directory (repeatable; appended last)
#   --latexpand           Use latexpand for input expansion and comment stripping
#                         instead of the native Perl expander. Falls back to
#                         native if latexpand is not found, with a warning.
#   --no-latexpand        Force native expansion even if latexpand is on PATH
#                         (default; included for explicitness)
#   --latexpand-bin PATH  Explicit path to the latexpand executable
#   --latexpand-opts OPTS Extra options passed verbatim to latexpand
#   --trace               Print verbose config-loading and processing messages
#
# Output files
#   stem.<lang>.txt              Plain text for each language
#   stem.<lang>.math.txt         Math expressions for each language
#   stem.<lang>.annotated.txt    Text with inline math markers
#   stem.extracted.json          All languages in one structured JSON file

use strict;
use warnings;
use utf8;
use open qw(:std :encoding(UTF-8));
use Cwd qw(abs_path);
use File::Basename qw(basename dirname);
use File::Spec;
use Getopt::Long qw(GetOptions);
use JSON::PP;

# ===========================================================================
# Global state (set during run())
# ===========================================================================

my $TRACE           = 0;
my @CONFIG_DIRS;

my $USE_BABEL       = 0;
my $USE_POLYGLOSSIA = 0;
my %LANGUAGE_BCP47_MAP;

# ===========================================================================
# Utility helpers
# ===========================================================================

sub slurp_utf8 {
    my ($file) = @_;
    open my $fh, "<:encoding(UTF-8)", $file
        or die "Cannot open $file: $!\n";
    local $/;
    return <$fh>;
}

sub write_file_utf8 {
    my ($path, $content) = @_;
    open my $fh, ">:encoding(UTF-8)", $path
        or die "Cannot write $path: $!\n";
    print $fh $content;
    close $fh;
}

sub trim {
    my ($s) = @_;
    $s //= "";
    $s =~ s/^\s+|\s+$//g;
    return $s;
}

sub normalise_whitespace {
    my ($s) = @_;
    $s =~ s/[ \t]+/ /g;
    $s =~ s/ +\n/\n/g;
    $s =~ s/\n{3,}/\n\n/g;
    $s =~ s/^\s+|\s+$//g;
    return $s;
}

# ===========================================================================
# Config-file readers
# ===========================================================================

sub existing_config_paths {
    my ($name) = @_;
    my (@paths, %seen);
    for my $dir (@CONFIG_DIRS) {
        next unless defined $dir && $dir ne "";
        my $path = File::Spec->catfile($dir, $name);
        next unless -e $path;
        next if $seen{$path}++;
        push @paths, $path;
    }
    return @paths;
}

sub read_list_file {
    my ($name) = @_;
    my @paths = existing_config_paths($name);
    return [] unless @paths;

    my (@items, %seen);
    for my $path (@paths) {
        print STDERR "reading config: $path\n" if $TRACE;
        open my $fh, "<:encoding(UTF-8)", $path
            or die "Cannot open $path: $!\n";
        while (my $line = <$fh>) {
            chomp $line;
            $line = trim($line);
            next if $line eq "" || $line =~ /^#/;
            next if $seen{$line}++;
            push @items, $line;
        }
    }
    return \@items;
}

sub unescape_replacement_text {
    my ($s) = @_;
    $s //= "";
    $s =~ s/\\t/\t/g;
    $s =~ s/\\n/\n/g;
    $s =~ s/\\s/ /g;
    return $s;
}

sub read_command_set {
    my ($name) = @_;
    my $items = read_list_file($name);
    my %set;
    for my $cmd (@$items) {
        $cmd = trim($cmd);
        next if $cmd eq "";
        $cmd = "\\" . $cmd unless $cmd =~ /^\\/;
        $set{$cmd} = 1;
    }
    return \%set;
}

sub env_set_from_file {
    my ($name) = @_;
    my $items = read_list_file($name);
    my %set;
    for my $env (@$items) {
        $env = trim($env);
        next if $env eq "";
        $env =~ s/^\\begin\s*\{//;
        $env =~ s/^\\end\s*\{//;
        $env =~ s/\}$//;
        $set{$env} = 1;
    }
    return \%set;
}

sub read_conversion_table {
    my @paths = existing_config_paths("conversion-table.txt");
    return [] unless @paths;
    my @pairs;
    for my $path (@paths) {
        print STDERR "reading config: $path\n" if $TRACE;
        open my $fh, "<:encoding(UTF-8)", $path
            or die "Cannot open $path: $!\n";
        while (my $line = <$fh>) {
            chomp $line;
            next if $line =~ /^\s*$/ || $line =~ /^\s*#/;
            my ($from, $to) = split /\t/, $line, 2;
            next unless defined $from;
            $to = "" unless defined $to;
            @pairs = grep { $_->[0] ne $from } @pairs;
            push @pairs, [$from, $to];
        }
    }
    return \@pairs;
}

sub read_replace_commands {
    my @paths = existing_config_paths("replace-commands.txt");
    return {} unless @paths;
    my %map;
    for my $path (@paths) {
        print STDERR "reading config: $path\n" if $TRACE;
        open my $fh, "<:encoding(UTF-8)", $path
            or die "Cannot open $path: $!\n";
        while (my $line = <$fh>) {
            chomp $line;
            next if $line =~ /^\s*$/ || $line =~ /^\s*#/;
            my ($cmd, $rep) = split /\t/, $line, 2;
            next unless defined $cmd;
            $cmd = trim($cmd);
            next if $cmd eq "";
            $cmd = "\\" . $cmd unless $cmd =~ /^\\/;
            $rep = "" unless defined $rep;
            $map{$cmd} = unescape_replacement_text($rep);
        }
    }
    return \%map;
}

sub read_active_characters {
    my @paths = existing_config_paths("active-characters.txt");
    return [] unless @paths;
    my @pairs;
    for my $path (@paths) {
        print STDERR "reading config: $path\n" if $TRACE;
        open my $fh, "<:encoding(UTF-8)", $path
            or die "Cannot open $path: $!\n";
        while (my $line = <$fh>) {
            chomp $line;
            next if $line =~ /^\s*$/ || $line =~ /^\s*#/;
            my ($from, $to) = split /\t/, $line, 2;
            next unless defined $from;
            $from = unescape_replacement_text($from);
            $to   = defined $to ? unescape_replacement_text($to) : "";
            @pairs = grep { $_->[0] ne $from } @pairs;
            push @pairs, [$from, $to];
        }
    }
    return \@pairs;
}

sub read_delimiter_pairs {
    my ($name, $default_mode) = @_;
    my $items = read_list_file($name);
    my (@pairs, %seen);

    for my $line (@$items) {
        next unless $line =~ /\t/;
        my ($open, $close) = split /\t/, $line, 2;
        $open = trim($open); $close = trim($close);
        next if $open eq "" || $close eq "";
        push @pairs, { open => $open, close => $close, mode => $default_mode };
        $seen{$open} = 1;
    }

    my %legacy = map { $_ => 1 } @$items;
    for my $p (['$','$'], ['$$','$$'], ['\(','\)'], ['\[','\]']) {
        my ($open, $close) = @$p;
        next if $seen{$open};
        if ($legacy{$open} || $legacy{$close}) {
            push @pairs, { open => $open, close => $close, mode => $default_mode };
            $seen{$open} = 1;
        }
    }
    for my $line (@$items) {
        if ($line =~ /^\\begin\{([^}]+)\}$/) {
            my $env   = $1;
            my $open  = "\\begin{$env}";
            my $close = "\\end{$env}";
            next if $seen{$open};
            push @pairs, { open => $open, close => $close, mode => $default_mode };
            $seen{$open} = 1;
        }
    }
    @pairs = sort { length($b->{open}) <=> length($a->{open}) } @pairs;
    return \@pairs;
}

# ===========================================================================
# Language mapping
# ===========================================================================

sub normalize_language_mapping_key {
    my ($lang) = @_;
    $lang = lc trim($lang // "");
    $lang =~ s/\\[A-Za-z@]+//g;
    $lang =~ s/^\s+|\s+$//g;
    return $lang;
}

sub read_language_mapping_file {
    my ($name_or_path) = @_;
    # Accept both a bare filename (resolved via cascade) and a full path.
    my @paths = (-e $name_or_path)
        ? ($name_or_path)
        : existing_config_paths($name_or_path);
    my %map;
    for my $path (@paths) {
        print STDERR "reading language mapping: $path\n" if $TRACE;
        open my $fh, "<:encoding(UTF-8)", $path
            or die "Cannot open $path: $!\n";
        while (my $line = <$fh>) {
            chomp $line;
            $line = trim($line);
            next if $line eq "" || $line =~ /^#/;
            my ($key, $value) = split /\s+/, $line, 2;
            next unless defined $key && defined $value;
            $key   = normalize_language_mapping_key($key);
            $value = trim($value);
            next if $key eq "" || $value eq "";
            $map{$key} = $value;
        }
        close $fh;
    }
    return \%map;
}

sub load_language_bcp47_mapping {
    my ($system, $script_dir) = @_;
    %LANGUAGE_BCP47_MAP = ();
    my $file;
    if    ($system eq "babel")       { $file = "BCP-47_Babel_mapping" }
    elsif ($system eq "polyglossia") { $file = "BCP-47_Polyglossia_mapping" }
    else                             { return }
    # The BCP-47 tables are tool-level reference data, not project config.
    # They live in a fixed location (Aux/ at the project root, one level above
    # this script) and are never overridden by --config or per-project files.
    my $project_dir = dirname($script_dir);
    my $path = File::Spec->catfile($project_dir, "Aux", $file);
    die "BCP-47 mapping file not found: $path\n" unless -e $path;
    my $map = read_language_mapping_file($path);
    %LANGUAGE_BCP47_MAP = %$map;
    printf STDERR "Loaded %d BCP-47 mappings for %s from %s\n",
        scalar keys %LANGUAGE_BCP47_MAP, $system, $path  if $TRACE;
}

sub foreign_language_filename_part {
    my ($lang) = @_;
    $lang = lc trim($lang // "unknown");
    $lang =~ s/\\[A-Za-z@]+//g;
    $lang =~ s/[^A-Za-z0-9_-]+/_/g;
    $lang =~ s/^_+|_+$//g;
    return $lang ne "" ? $lang : "unknown";
}

sub language_to_bcp47 {
    my ($lang) = @_;
    my $key = normalize_language_mapping_key($lang);
    my $bcp = $LANGUAGE_BCP47_MAP{$key};
    $bcp = $lang unless defined $bcp && $bcp ne "";
    return foreign_language_filename_part($bcp);
}

sub is_main_language {
    my ($lang, $default_lang) = @_;
    $lang = lc trim($lang // "");
    $lang =~ s/[_-].*$// if $lang =~ /^(en)[_-]/;
    return 1 if $lang eq "";
    my $def = foreign_language_filename_part($default_lang // "en");
    return 1 if $lang eq $def;
    return 1 if $lang eq "english" || $lang eq "american"
             || $lang eq "usenglish" || $lang eq "british"
             || $lang eq "en";
    return 0;
}

sub command_language_from_text_command {
    my ($cmd) = @_;
    return undef unless $cmd =~ /^\\text([A-Za-z][A-Za-z0-9_-]*)$/;
    my $lang = $1;
    return undef if $lang =~ /^(bf|it|sl|sc|sf|tt|rm|md|up|normal|color|cite)$/;
    return $lang;
}

sub is_polyglossia_language_env {
    my ($env, $default_lang) = @_;
    return 0 unless defined $env;
    return 0 if is_main_language($env, $default_lang);
    return 0 if $env =~ /^(abstract|array|center|description|document|enumerate|figure|flushleft|flushright|itemize|list|longtable|minipage|picture|proof|quote|quotation|tabular|table|thebibliography|theorem|titlepage|verbatim)$/;
    return 0 if $env =~ /^(align|align\*|alignat|alignat\*|aligned|array|bmatrix|Bmatrix|cases|displaymath|eqnarray|eqnarray\*|equation|equation\*|gather|gather\*|matrix|multline|multline\*|pmatrix|smallmatrix|split|Vmatrix|vmatrix)$/;
    return $env =~ /^[a-z][a-z0-9_-]*$/i;
}

# ===========================================================================
# Language detection
# ===========================================================================

sub strip_tex_comments_for_detection {
    my ($text) = @_;
    my @out;
    for my $line (split /\n/, $text, -1) {
        my @chars  = split //, $line;
        my $result = "";
        for (my $i = 0; $i < @chars; $i++) {
            my $c = $chars[$i];
            if ($c eq '%') {
                my ($slashes, $j) = (0, $i - 1);
                while ($j >= 0 && $chars[$j] eq '\\') { $slashes++; $j-- }
                last if $slashes % 2 == 0;
            }
            $result .= $c;
        }
        push @out, $result;
    }
    return join("\n", @out);
}

sub detect_language_system {
    my ($raw) = @_;
    my $preamble = $raw;
    if ($raw =~ /(.*?)\\begin\s*\{document\}/s) { $preamble = $1 }
    $preamble = strip_tex_comments_for_detection($preamble);
    return "polyglossia" if $preamble =~ /\\usepackage(?:\s*\[[^\]]*\])?\s*\{polyglossia\}/i;
    return "babel"       if $preamble =~ /\\usepackage(?:\s*\[[^\]]*\])?\s*\{babel\}/i;
    return "unknown";
}

# ===========================================================================
# \input / \include expansion
# ===========================================================================

sub resolve_tex_filename {
    my ($name, $base_dir) = @_;
    $name = trim($name);
    $name =~ s/^["']|["']$//g;
    my $path = File::Spec->file_name_is_absolute($name)
        ? $name
        : File::Spec->catfile($base_dir, $name);
    return $path       if -e $path;
    return "$path.tex" if -e "$path.tex";
    return $path;
}

sub expand_inputs {
    my ($file, $seen) = @_;
    $seen //= {};
    my $abs = abs_path($file) // $file;
    die "Recursive \\input/\\include at $file\n" if $seen->{$abs}++;
    die "Cannot find input file: $file\n"        unless -e $file;
    my $dir  = dirname($abs);
    my $text = slurp_utf8($file);
    $text =~ s{
        \\(?:input|include)
        (?:
            \s*\{([^{}]+)\}
          |
            \s+([^\s%{}]+)
        )
    }{
        my $child      = defined $1 ? $1 : $2;
        my $child_path = resolve_tex_filename($child, $dir);
        expand_inputs($child_path, { %$seen });
    }gex;
    return $text;
}

# ===========================================================================
# Pre-processing
# ===========================================================================

sub strip_comments {
    my ($text) = @_;
    my (@out, $line_no);
    $line_no = 0;
    for my $line (split /\n/, $text, -1) {
        $line_no++;
        print STDERR "comment pass: line $line_no\n" if $TRACE;
        my @chars  = split //, $line;
        my $result = "";
        for (my $i = 0; $i < @chars; $i++) {
            my $c = $chars[$i];
            if ($c eq '%') {
                my ($slashes, $j) = (0, $i - 1);
                while ($j >= 0 && $chars[$j] eq '\\') { $slashes++; $j-- }
                last if $slashes % 2 == 0;
            }
            $result .= $c;
        }
        push @out, $result;
    }
    return join("\n", @out);
}

sub keep_document_body {
    my ($text) = @_;
    if ($text =~ /\\begin\s*\{document\}/) { $text = $' }
    if ($text =~ /\\end\s*\{document\}/)   { $text = $` }
    return $text;
}

# ===========================================================================
# Tokeniser
# ===========================================================================

sub tokenize {
    my ($text) = @_;
    my @tokens;
    my $i = 0;
    my $n = length($text);
    while ($i < $n) {
        my $c = substr($text, $i, 1);

        if ($c eq "\\") {
            my $next = substr($text, $i + 1, 1);
            if ($next =~ /[A-Za-z@]/) {
                my $j = $i + 1;
                $j++ while $j < $n && substr($text, $j, 1) =~ /[A-Za-z@]/;
                push @tokens, { type => "command", value => substr($text, $i, $j-$i), pos => $i };
                $i = $j; next;
            }
            if ($i + 1 < $n) {
                push @tokens, { type => "escaped", value => substr($text, $i, 2), pos => $i };
                $i += 2; next;
            }
        }

        if ($c eq "{") { push @tokens, { type => "lbrace",   value => "{", pos => $i }; $i++; next }
        if ($c eq "}") { push @tokens, { type => "rbrace",   value => "}", pos => $i }; $i++; next }
        if ($c eq "[") { push @tokens, { type => "lbracket", value => "[", pos => $i }; $i++; next }
        if ($c eq "]") { push @tokens, { type => "rbracket", value => "]", pos => $i }; $i++; next }

        my $j = $i;
        while ($j < $n) {
            my $d = substr($text, $j, 1);
            last if $d =~ /[\\{}\[\]\$]/;
            $j++;
        }

        if ($j == $i && substr($text, $i, 1) eq '$') {
            if (substr($text, $i, 2) eq '$$') {
                push @tokens, { type => "math_toggle", value => '$$', pos => $i }; $i += 2;
            } else {
                push @tokens, { type => "math_toggle", value => '$',  pos => $i }; $i++;
            }
            next;
        }

        push @tokens, { type => "text", value => substr($text, $i, $j-$i), pos => $i };
        $i = $j;
    }
    return \@tokens;
}

sub untokenize { join("", map { $_->{value} } @{$_[0]}) }

# ===========================================================================
# Token-stream helpers
# ===========================================================================

sub read_brace_group {
    my ($tokens, $i) = @_;
    die "Expected '{' at token $i\n"
        unless $tokens->[$i] && $tokens->[$i]{type} eq "lbrace";
    my (@group, $depth);
    $depth = 0;
    for (; $i < @$tokens; $i++) {
        my $tok = $tokens->[$i];
        if ($tok->{type} eq "lbrace") {
            $depth++;
            push @group, $tok unless $depth == 1;
            next;
        }
        if ($tok->{type} eq "rbrace") {
            $depth--;
            return (\@group, $i + 1) if $depth == 0;
            die "Unmatched '}' at position $tok->{pos}\n" if $depth < 0;
            push @group, $tok; next;
        }
        push @group, $tok;
    }
    die "Unclosed brace group\n";
}

sub read_optional_bracket_group {
    my ($tokens, $i) = @_;
    return (undef, $i)
        unless $tokens->[$i] && $tokens->[$i]{type} eq "lbracket";
    my (@group, $depth);
    $depth = 0;
    for (; $i < @$tokens; $i++) {
        my $tok = $tokens->[$i];
        if ($tok->{type} eq "lbracket") {
            $depth++;
            push @group, $tok unless $depth == 1;
            next;
        }
        if ($tok->{type} eq "rbracket") {
            $depth--;
            return (\@group, $i + 1) if $depth == 0;
            die "Unmatched ']' at position $tok->{pos}\n" if $depth < 0;
            push @group, $tok; next;
        }
        push @group, $tok;
    }
    die "Unclosed optional bracket group\n";
}

sub skip_spaces {
    my ($tokens, $i) = @_;
    while ($i < @$tokens
           && $tokens->[$i]{type} eq "text"
           && $tokens->[$i]{value} =~ /\A\s+\z/) { $i++ }
    return $i;
}

sub skip_all_attached_arguments {
    my ($tokens, $i) = @_;
    while ($i < @$tokens) {
        $i = skip_spaces($tokens, $i);
        if ($tokens->[$i] && $tokens->[$i]{type} eq "lbrace") {
            (undef, $i) = read_brace_group($tokens, $i); next;
        }
        if ($tokens->[$i] && $tokens->[$i]{type} eq "lbracket") {
            (undef, $i) = read_optional_bracket_group($tokens, $i); next;
        }
        last;
    }
    return $i;
}

sub read_all_attached_arguments {
    my ($tokens, $i) = @_;
    my @args;
    while ($i < @$tokens) {
        $i = skip_spaces($tokens, $i);
        if ($tokens->[$i] && $tokens->[$i]{type} eq "lbrace") {
            my ($arg, $next) = read_brace_group($tokens, $i);
            push @args, { kind => "brace", tokens => $arg };
            $i = $next; next;
        }
        if ($tokens->[$i] && $tokens->[$i]{type} eq "lbracket") {
            my ($arg, $next) = read_optional_bracket_group($tokens, $i);
            push @args, { kind => "bracket", tokens => $arg };
            $i = $next; next;
        }
        last;
    }
    return (\@args, $i);
}

sub read_environment_name_after_begin_or_end {
    my ($tokens, $i) = @_;
    $i = skip_spaces($tokens, $i);
    return (undef, $i)
        unless $tokens->[$i] && $tokens->[$i]{type} eq "lbrace";
    my ($name_tokens, $next) = read_brace_group($tokens, $i);
    return (trim(untokenize($name_tokens)), $next);
}

sub find_matching_end_environment {
    my ($tokens, $i, $env) = @_;
    my $depth = 1;
    while ($i < @$tokens) {
        my $tok = $tokens->[$i];
        if ($tok->{type} eq "command" && $tok->{value} eq "\\begin") {
            my ($name, $after) = read_environment_name_after_begin_or_end($tokens, $i+1);
            if (defined $name && $name eq $env) { $depth++; $i = $after; next }
        }
        if ($tok->{type} eq "command" && $tok->{value} eq "\\end") {
            my ($name, $after) = read_environment_name_after_begin_or_end($tokens, $i+1);
            if (defined $name && $name eq $env) {
                $depth--;
                return ($i, $after) if $depth == 0;
                $i = $after; next;
            }
        }
        $i++;
    }
    die "Unclosed environment '$env'\n";
}

# ===========================================================================
# Token-stream walker (Pass 3)
# ===========================================================================

sub _record_foreign_fragment {
    my ($ctx, $lang, $tokens) = @_;
    my $parsed = parse_tokens($ctx, $tokens, "text");
    my $s      = untokenize($parsed);
    $s = apply_conversion_table($ctx, $s);
    my $toks = tokenize($s);
    my ($text_only) = split_math_text($ctx, $toks);
    $text_only =~ s/\s+/ /g;
    $text_only =~ s/^\s+|\s+$//g;
    return if $text_only eq "";
    my $tag = language_to_bcp47($lang);
    push @{ $ctx->{foreign_text}{$tag} }, {
        kind     => 'text',
        language => $tag,
        content  => $text_only,
        context  => 'body',
    };
}

sub parse_tokens {
    my ($ctx, $tokens, $mode) = @_;
    $mode //= "text";
    my @out;
    my $i = 0;

    my $active_foreign_lang;
    my @active_foreign_tokens;

    my $flush_active_foreign = sub {
        if (defined $active_foreign_lang && @active_foreign_tokens) {
            _record_foreign_fragment($ctx, $active_foreign_lang, \@active_foreign_tokens);
        }
        @active_foreign_tokens = ();
    };

    while ($i < @$tokens) {
        my $tok = $tokens->[$i];

        # ── \selectlanguage ───────────────────────────────────────────────
        if (($USE_BABEL || $USE_POLYGLOSSIA)
            && $tok->{type} eq "command"
            && $tok->{value} eq "\\selectlanguage") {
            my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
            my @ba = grep { $_->{kind} eq "brace" } @$args;
            $flush_active_foreign->();
            if (@ba >= 1) {
                my $lang = trim(untokenize($ba[0]{tokens}));
                $active_foreign_lang = is_main_language($lang, $ctx->{default_lang})
                    ? undef : $lang;
                $i = $next; next;
            }
            $active_foreign_lang = undef;
            $i++; next;
        }

        if (defined $active_foreign_lang) {
            push @active_foreign_tokens, $tok;
            $i++; next;
        }

        # ── math toggles ──────────────────────────────────────────────────
        if ($tok->{type} eq "math_toggle") {
            push @out, $tok;
            $mode = ($mode eq "math") ? "text" : "math";
            $i++; next;
        }

        if ($tok->{type} eq "escaped") {
            if ($tok->{value} eq "\\(" || $tok->{value} eq "\\[") {
                push @out, $tok; $mode = "math"; $i++; next;
            }
            if ($tok->{value} eq "\\)" || $tok->{value} eq "\\]") {
                push @out, $tok; $mode = "text"; $i++; next;
            }
            if (exists $ctx->{replace_commands}{ $tok->{value} }) {
                push @out, { type  => "text",
                             value => $ctx->{replace_commands}{ $tok->{value} },
                             pos   => $tok->{pos} };
                $i++; next;
            }
            if ($tok->{value} eq "\\~") {
                push @out, { type => "escaped_tilde", value => "\x{E000}", pos => $tok->{pos} };
                $i++; next;
            }
        }

        # ── \begin{env} ───────────────────────────────────────────────────
        if ($tok->{type} eq "command" && $tok->{value} eq "\\begin") {
            my ($env, $after_name) = read_environment_name_after_begin_or_end($tokens, $i+1);

            if (defined $env) {
                # Babel otherlanguage
                if ($USE_BABEL && ($env eq "otherlanguage" || $env eq "otherlanguage*")) {
                    my ($args, $cs) = read_all_attached_arguments($tokens, $after_name);
                    my @ba = grep { $_->{kind} eq "brace" } @$args;
                    my ($end_i, $after_end) = find_matching_end_environment($tokens, $cs, $env);
                    if (@ba >= 1) {
                        my $lang = trim(untokenize($ba[0]{tokens}));
                        my @interior = @$tokens[$cs .. $end_i-1];
                        if (is_main_language($lang, $ctx->{default_lang})) {
                            push @out, @{ parse_tokens($ctx, \@interior, $mode) };
                        } else {
                            _record_foreign_fragment($ctx, $lang, \@interior);
                        }
                    } else {
                        push @out, @{ parse_tokens($ctx, [@$tokens[$cs .. $end_i-1]], $mode) };
                    }
                    $i = $after_end; next;
                }

                # Polyglossia \begin{lang}
                if ($USE_POLYGLOSSIA
                    && is_polyglossia_language_env($env, $ctx->{default_lang})) {
                    my ($end_i, $after_end) = find_matching_end_environment($tokens, $after_name, $env);
                    my @interior = @$tokens[$after_name .. $end_i-1];
                    if (is_main_language($env, $ctx->{default_lang})) {
                        push @out, @{ parse_tokens($ctx, \@interior, $mode) };
                    } else {
                        _record_foreign_fragment($ctx, $env, \@interior);
                    }
                    $i = $after_end; next;
                }

                if ($ctx->{eliminate_env_only}{$env}) {
                    my ($end_i, $after_end) = find_matching_end_environment($tokens, $after_name, $env);
                    push @out, @{ parse_tokens($ctx, [@$tokens[$after_name .. $end_i-1]], $mode) };
                    $i = $after_end; next;
                }
                if ($ctx->{eliminate_env_plus_options}{$env}) {
                    my $cs = skip_all_attached_arguments($tokens, $after_name);
                    my ($end_i, $after_end) = find_matching_end_environment($tokens, $cs, $env);
                    push @out, @{ parse_tokens($ctx, [@$tokens[$cs .. $end_i-1]], $mode) };
                    $i = $after_end; next;
                }
                if ($ctx->{eliminate_env_all}{$env}) {
                    my (undef, $after_end) = find_matching_end_environment($tokens, $after_name, $env);
                    $i = $after_end; next;
                }
                # Named display-math environments
                if ($env =~ /^(equation|equation\*|align|align\*|gather|gather\*|multline|multline\*)$/) {
                    my ($end_i, $after_end) = find_matching_end_environment($tokens, $after_name, $env);
                    push @out, @$tokens[$i .. $after_name-1];
                    push @out, @{ parse_tokens($ctx, [@$tokens[$after_name .. $end_i-1]], "math") };
                    push @out, @$tokens[$end_i .. $after_end-1];
                    $i = $after_end; next;
                }
            }
        }

        # ── commands ──────────────────────────────────────────────────────
        if ($tok->{type} eq "command") {
            my $cmd = $tok->{value};

            if ($USE_BABEL && $cmd eq "\\foreignlanguage") {
                my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
                my @ba = grep { $_->{kind} eq "brace" } @$args;
                if (@ba >= 2) {
                    my $lang = trim(untokenize($ba[0]{tokens}));
                    if (is_main_language($lang, $ctx->{default_lang})) {
                        push @out, @{ parse_tokens($ctx, $ba[1]{tokens}, $mode) };
                    } else {
                        _record_foreign_fragment($ctx, $lang, $ba[1]{tokens});
                    }
                    $i = $next; next;
                }
                $i++; next;
            }

            if (($USE_BABEL || $USE_POLYGLOSSIA)
                && defined(my $cl = command_language_from_text_command($cmd))) {
                my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
                my @ba = grep { $_->{kind} eq "brace" } @$args;
                if (@ba >= 1) {
                    if (is_main_language($cl, $ctx->{default_lang})) {
                        push @out, @{ parse_tokens($ctx, $ba[0]{tokens}, $mode) };
                    } else {
                        _record_foreign_fragment($ctx, $cl, $ba[0]{tokens});
                    }
                    $i = $next; next;
                }
                $i++; next;
            }

            if ($mode eq "math" && $ctx->{preserve_text_commands}{$cmd}) {
                my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
                push @out, $tok;
                for my $arg (@$args) {
                    if ($arg->{kind} eq "bracket") {
                        push @out, { type => "lbracket", value => "[", pos => $tok->{pos} };
                        push @out, @{ parse_tokens($ctx, $arg->{tokens}, "text") };
                        push @out, { type => "rbracket", value => "]", pos => $tok->{pos} };
                    } else {
                        push @out, { type => "lbrace", value => "{", pos => $tok->{pos} };
                        push @out, @{ parse_tokens($ctx, $arg->{tokens}, "text") };
                        push @out, { type => "rbrace", value => "}", pos => $tok->{pos} };
                    }
                }
                $i = $next; next;
            }

            if (exists $ctx->{replace_commands}{$cmd}) {
                push @out, { type => "text", value => $ctx->{replace_commands}{$cmd},
                             pos => $tok->{pos} };
                $i++; next;
            }
            if ($ctx->{remove_no_content}{$cmd})  { $i++; next }
            if ($ctx->{remove_with_content}{$cmd}
                || $ctx->{eliminate_commands_with_content}{$cmd}) {
                $i++;
                $i = skip_all_attached_arguments($tokens, $i);
                next;
            }
            if ($ctx->{eliminate_commands_only}{$cmd}) {
                my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
                my $last_brace;
                for my $arg (@$args) {
                    $last_brace = $arg->{tokens} if $arg->{kind} eq "brace";
                }
                push @out, @{ parse_tokens($ctx, $last_brace, $mode) }
                    if defined $last_brace;
                $i = $next; next;
            }
        }

        push @out, $tok;
        $i++;
    }

    $flush_active_foreign->();
    return \@out;
}

# ===========================================================================
# Conversion table
# ===========================================================================

sub apply_conversion_table {
    my ($ctx, $text) = @_;
    for my $pair (@{ $ctx->{active_characters} }) {
        my ($from, $to) = @$pair;
        $text =~ s/\Q$from\E/$to/g;
    }
    for my $pair (@{ $ctx->{conversion_table} }) {
        my ($from, $to) = @$pair;
        $text =~ s/\Q$from\E/$to/g;
    }
    $text =~ s/\x{E000}/\\~/g;
    return $text;
}

# ===========================================================================
# Math/text splitter
# ===========================================================================

sub tokens_match_string_at {
    my ($tokens, $i, $string) = @_;
    return 0 unless $i < @$tokens;
    if ($string =~ /^\\(begin|end)\{([^}]+)\}$/) {
        my ($kind, $env) = ($1, $2);
        return 0 unless $tokens->[$i]{type} eq "command"
                     && $tokens->[$i]{value} eq "\\$kind";
        my ($name, $after) = read_environment_name_after_begin_or_end($tokens, $i+1);
        return 0 unless defined $name && $name eq $env;
        return $after - $i;
    }
    if ($string eq '$' || $string eq '$$') {
        return ($tokens->[$i]{type} eq "math_toggle"
                && $tokens->[$i]{value} eq $string) ? 1 : 0;
    }
    if ($string eq '\(' || $string eq '\)' || $string eq '\[' || $string eq '\]') {
        return ($tokens->[$i]{type} eq "escaped"
                && $tokens->[$i]{value} eq $string) ? 1 : 0;
    }
    if ($string =~ /^\\[A-Za-z@]+$/) {
        return ($tokens->[$i]{type} eq "command"
                && $tokens->[$i]{value} eq $string) ? 1 : 0;
    }
    return 0;
}

sub _split_segment {
    my ($ctx, $tokens, $start, $end, $mode, $bucket, $closing) = @_;
    my $i = $start;
    while ($i < $end) {
        my $tok = $tokens->[$i];

        if (defined $closing) {
            my $len = tokens_match_string_at($tokens, $i, $closing);
            if ($len) { return $i + $len }
        }

        if ($mode eq "text") {
            my $matched = 0;
            for my $p (@{ $ctx->{math_delims} }) {
                my $len = tokens_match_string_at($tokens, $i, $p->{open});
                if ($len) {
                    $i = _split_segment($ctx, $tokens, $i+$len, $end,
                                        "math", $bucket, $p->{close});
                    $matched = 1; last;
                }
            }
            next if $matched;
        } else {
            if ($tok->{type} eq "command" && $ctx->{preserve_text_commands}{ $tok->{value} }) {
                my ($args, $next) = read_all_attached_arguments($tokens, $i+1);
                my $had = 0;
                for my $arg (@$args) {
                    next unless $arg->{kind} eq "brace";
                    $had = 1;
                    push @{ $bucket->{text} }, " ";
                    _split_segment($ctx, $arg->{tokens}, 0, scalar(@{$arg->{tokens}}),
                                   "text", $bucket, undef);
                    push @{ $bucket->{text} }, " ";
                }
                $i = $next; next if $had;
            }
        }

        push @{ $bucket->{$mode} }, $tok->{value};
        $i++;
    }
    return $i;
}

sub split_math_text {
    my ($ctx, $tokens) = @_;
    my $bucket = { text => [], math => [] };
    _split_segment($ctx, $tokens, 0, scalar(@$tokens), "text", $bucket, undef);
    return (join("", @{ $bucket->{text} }), join("", @{ $bucket->{math} }));
}

# ===========================================================================
# Fragment accessors
# ===========================================================================

sub _all_languages {
    my ($frags) = @_;
    my (%seen, @langs);
    for my $f (@$frags) {
        push @langs, $f->{language} unless $seen{ $f->{language} }++;
    }
    return @langs;
}

sub _text_only {
    my ($frags, $lang) = @_;
    my @parts;
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        next if $f->{kind} ne 'text';
        push @parts, $f->{content};
    }
    return normalise_whitespace(join("", @parts));
}

sub _math_only {
    my ($frags, $lang) = @_;
    my (@lines, $ni, $nd);
    $ni = $nd = 0;
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        if ($f->{kind} eq 'inline_math') {
            $ni++;
            push @lines, "[inline $ni]  \$  $f->{content}  \$";
        } elsif ($f->{kind} eq 'display_math') {
            $nd++;
            push @lines, "[display $nd]\n\\[\n  $f->{content}\n\\]";
        }
    }
    return join("\n\n", @lines);
}

sub _annotated {
    my ($frags, $lang) = @_;
    my (@parts, $ni, $nd);
    $ni = $nd = 0;
    for my $f (@$frags) {
        next if defined $lang && $f->{language} ne $lang;
        if ($f->{kind} eq 'text') {
            push @parts, $f->{content};
        } elsif ($f->{kind} eq 'inline_math') {
            $ni++;
            push @parts, "[INLINE_MATH_$ni: $f->{content}]";
        } elsif ($f->{kind} eq 'display_math') {
            $nd++;
            push @parts, "\n[DISPLAY_MATH_$nd:\n  $f->{content}\n]";
        }
    }
    return normalise_whitespace(join("", @parts));
}

# ===========================================================================
# JSON output
# ===========================================================================

sub _to_json {
    my ($frags, $source, $default_lang) = @_;
    my @langs = _all_languages($frags);
    my %summary;
    for my $l (@langs) {
        $summary{$l} = { text_fragments => 0, inline_math => 0, display_math => 0 };
    }
    for my $f (@$frags) {
        my $l = $f->{language};
        if    ($f->{kind} eq 'text')         { $summary{$l}{text_fragments}++ }
        elsif ($f->{kind} eq 'inline_math')  { $summary{$l}{inline_math}++ }
        elsif ($f->{kind} eq 'display_math') { $summary{$l}{display_math}++ }
    }
    return JSON::PP->new->utf8->pretty->canonical->encode({
        source           => $source,
        default_language => $default_lang,
        languages_found  => \@langs,
        fragments        => $frags,
        summary          => \%summary,
    });
}

# ===========================================================================
# Output writers
# ===========================================================================

sub write_outputs {
    my ($frags, $stem, $out_dir, $format, $source, $default_lang) = @_;
    my @langs   = _all_languages($frags);
    my @written;

    for my $lang (@langs) {
        if ($format eq 'plain' || $format eq 'all') {
            my $text = _text_only($frags, $lang);
            my $math = _math_only($frags, $lang);
            if ($text =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$lang.txt");
                write_file_utf8($path, $text);
                push @written, $path;
            }
            if ($math =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$lang.math.txt");
                write_file_utf8($path, $math);
                push @written, $path;
            }
        }
        if ($format eq 'annotated' || $format eq 'all') {
            my $ann = _annotated($frags, $lang);
            if ($ann =~ /\S/) {
                my $path = File::Spec->catfile($out_dir, "$stem.$lang.annotated.txt");
                write_file_utf8($path, $ann);
                push @written, $path;
            }
        }
    }
    if ($format eq 'json' || $format eq 'all') {
        my $path = File::Spec->catfile($out_dir, "$stem.extracted.json");
        write_file_utf8($path, _to_json($frags, $source, $default_lang));
        push @written, $path;
    }
    return @written;
}

# ===========================================================================
# latexpand integration
# ===========================================================================

sub find_latexpand {
    my ($bin) = @_;
    # If an explicit path was given, honour it (whether executable or not —
    # we let the caller report a sensible error).
    return $bin if defined $bin && $bin ne '';
    # Otherwise search PATH.
    for my $dir (split /:/, $ENV{PATH} // '') {
        my $p = "$dir/latexpand";
        return $p if -x $p;
    }
    return undef;
}

sub run_latexpand {
    my ($tex_abs, $lx_bin, $extra_opts) = @_;
    my $dir  = dirname($tex_abs);
    my $file = basename($tex_abs);

    # Build the command as a list to avoid shell quoting issues with the
    # extra opts, but use the shell (via backticks) because we need to
    # capture stdout and the chdir trick keeps \input paths correct.
    my $cmd = join(' ', $lx_bin, @$extra_opts, quotemeta($file));

    my $orig_dir = File::Spec->rel2abs('.');
    chdir $dir or die "Cannot chdir to $dir: $!\n";
    my $output = `$cmd 2>/dev/null`;
    my $status = $?;
    chdir $orig_dir;

    return ($status == 0 && length($output)) ? $output : undef;
}

# ===========================================================================
# Main
# ===========================================================================

sub run {
    my %opts = (
        'output-dir'      => undef,
        'format'          => 'all',
        'default-lang'    => 'en',
        'config'          => [],
        'trace'           => 0,
        'latexpand'       => 0,
        'no-latexpand'    => 0,
        'latexpand-bin'   => undef,
        'latexpand-opts'  => '',
    );

    GetOptions(
        'output-dir=s'      => \$opts{'output-dir'},
        'format=s'          => \$opts{'format'},
        'default-lang=s'    => \$opts{'default-lang'},
        'config=s'          => $opts{'config'},
        'trace'             => \$opts{'trace'},
        'latexpand'         => \$opts{'latexpand'},
        'no-latexpand'      => \$opts{'no-latexpand'},
        'latexpand-bin=s'   => \$opts{'latexpand-bin'},
        'latexpand-opts=s'  => \$opts{'latexpand-opts'},
    ) or die "Usage: $0 [options] input.tex\n";

    $TRACE = $opts{trace};

    my $fmt = $opts{'format'};
    $fmt =~ /^(plain|annotated|json|all)$/
        or die "Unknown --format '$fmt'. Must be plain, annotated, json, or all.\n";

    my $tex_path = shift @ARGV
        or die "Usage: $0 [options] input.tex\n";
    -f $tex_path or die "File not found: $tex_path\n";

    my $tex_abs  = abs_path($tex_path) // $tex_path;
    my $tex_dir  = dirname($tex_abs);
    my $stem     = basename($tex_path, '.tex');
    my $out_dir  = $opts{'output-dir'} // $tex_dir;
    my $def_lang = $opts{'default-lang'};

    mkdir $out_dir unless -d $out_dir;

    # Config-directory search order (per-project overrides only):
    #   1. stripper-cfg/ next to the input file  (per-document overrides)
    #   2. any --config DIR arguments            (explicit overrides, in order)
    # Built-in defaults are compiled into the tool (see %BUILTIN_* below).
    # BCP-47 mapping files are loaded separately from Aux/ and are not part
    # of this cascade.
    my $script_dir  = dirname(abs_path($0));
    my $project_dir = dirname($script_dir);
    @CONFIG_DIRS = (
        File::Spec->catdir($tex_dir, "stripper-cfg"),
        @{ $opts{'config'} },
    );

    printf "Processing %s...\n", basename($tex_path);

    # -----------------------------------------------------------------------
    # Pre-pass: input expansion
    #
    # Two modes, selected on the command line:
    #   native (default / --no-latexpand)
    #       expand_inputs() follows \input / \include in pure Perl.
    #       Comment stripping runs as Pass 0 afterwards.
    #   latexpand (--latexpand)
    #       The external latexpand tool expands \input / \include AND strips
    #       % comments in one step.  Pass 0 is skipped when it succeeds.
    #       Falls back to native if latexpand is not found or fails.
    # -----------------------------------------------------------------------

    my $raw;
    my $used_latexpand = 0;

    my $want_latexpand = $opts{'latexpand'} && !$opts{'no-latexpand'};

    if ($want_latexpand) {
        my $lx = find_latexpand($opts{'latexpand-bin'});
        if ($lx) {
            printf "  [pre0] latexpand (%s)...\n", $lx;
            my $t = time();
            my @lx_opts = split /\s+/, $opts{'latexpand-opts'};
            $raw = run_latexpand($tex_abs, $lx, \@lx_opts);
            if ($raw) {
                $used_latexpand = 1;
                printf "  [pre0] latexpand OK: %d chars in %ds.\n",
                    length($raw), time()-$t;
            } else {
                warn "  [pre0] latexpand failed — falling back to native expansion.\n";
            }
        } else {
            warn "  [pre0] latexpand not found — falling back to native expansion.\n";
        }
    }

    unless (defined $raw) {
        # Native expansion: follow \input / \include in pure Perl.
        my $t = time();
        $raw = expand_inputs($tex_abs);
        printf "  [pre0] Native \\input expansion: %d chars in %ds.\n",
            length($raw), time()-$t;
    }

    # Detect babel / polyglossia
    my $lang_system = detect_language_system($raw);
    $USE_BABEL       = ($lang_system eq "babel")       ? 1 : 0;
    $USE_POLYGLOSSIA = ($lang_system eq "polyglossia") ? 1 : 0;
    printf "  Detected language system: %s\n", $lang_system;

    # Load BCP-47 maps from the fixed Aux/ location (not overridable)
    load_language_bcp47_mapping($lang_system, $script_dir);

    # Pass 0: strip % comments (skipped when latexpand already did it)
    my $src;
    my $t = time();
    if ($used_latexpand) {
        print "  [pass0] Comment stripping skipped (latexpand did it).\n";
        $src = $raw;
    } else {
        $src = strip_comments($raw);
        printf "  [pass0] Comment stripping in %ds.\n", time()-$t;
    }

    # Pass 1: strip preamble / trailer
    $t = time();
    $src = keep_document_body($src);
    printf "  [pass1] Preamble stripped — body: %d chars in %ds.\n", length($src), time()-$t;

    # -----------------------------------------------------------------------
    # Built-in defaults (formerly Perl/config/*.txt).
    # Per-project files (stripper-cfg/, --config) are merged on top.
    # -----------------------------------------------------------------------

    # Commands removed entirely (no arguments consumed).
    my %builtin_remove_no_content = map { $_ => 1 } qw(
        \smallskip \medskip \bigskip \noindent \par \item
        \small \footnotesize \scriptsize \tiny \normalsize
        \large \Large \LARGE \huge \Huge
        \newpage \pagebreak \nopagebreak \clearpage \filbreak
        \raggedbottom \flushbottom \hfill
    );

    # Commands removed together with ALL their arguments.
    my %builtin_remove_with_content = map { $_ => 1 } qw(
        \def \label \ref \eqref \cite \citep \citet \cref \Cref
        \url \href \index \includegraphics \textcite \citetitle
        \renewcommand \rule \setcounter \setlength \boldmath
        \newcounter \newdimen \textwidth
        \tikzset \usetikzlibrary \tdplotsetmaincoords \pgfkeys \pgfplotset
        \pageref
    );

    # Commands whose wrapper is removed but whose last brace-argument is kept.
    my %builtin_eliminate_commands_only = map { $_ => 1 } qw(
        \textcolor \emph \textbf \textit \textrm \textsf \texttt
        \underline \chapter \section \subsection \subsubsection \paragraph
    );

    # Commands removed together with ALL their arguments (alias category).
    my %builtin_eliminate_commands_with_content = map { $_ => 1 } qw(
        \footnote \marginpar \todo
    );

    # Environments whose \begin / \end wrapper is stripped; body is kept.
    my %builtin_eliminate_env_only = map { $_ => 1 } qw(
        center flushleft flushright tabbing
    );

    # Environments whose \begin + options are stripped; body is kept.
    my %builtin_eliminate_env_plus_options = map { $_ => 1 } qw(
        enumerate itemize description
        multicols multicols* minipage parbox columns column
    );

    # Environments removed in their entirety (body discarded).
    my %builtin_eliminate_env_all = map { $_ => 1 } qw(
        figure tabular table tikzpicture picture comment tikzcd wrapfigure
    );

    # Commands inside math whose brace-argument is treated as text.
    my %builtin_preserve_text_commands = map { $_ => 1 } qw(
        \text \textrm \textbf \textit \textsf \texttt \emph \mathrm \mbox
    );

    # active-characters.txt:  character => replacement
    # ~ is the canonical LaTeX non-breaking space; normalise to plain space.
    my @builtin_active_characters = ( ["~", " "] );

    # conversion-table.txt:  Unicode typographic chars -> ASCII equivalents.
    my @builtin_conversion_table = (
        ["\x{2013}", "-"],   # en dash
        ["\x{2014}", "-"],   # em dash
        ["\x{201C}", '"'],   # left double quote
        ["\x{201D}", '"'],   # right double quote
        ["\x{2018}", "'"],   # left single quote
        ["\x{2019}", "'"],   # right single quote
        ["\x{00A0}", " "],   # non-breaking space (U+00A0)
    );

    # replace-commands.txt:  command => literal replacement text.
    my %builtin_replace_commands = (
        "\\quad"   => " ",
        "\\qquad"  => "  ",
        "\\ "      => " ",
        "\\,"      => " ",
        "\\:"      => " ",
        "\\;"      => " ",
        "\\!"      => " ",
        "\\dots"   => " ",
        "\\ldots"  => " ",
        "\\="      => " ",
        "\\\\"     => " ",
        "\\>"      => " ",
        "\\hspace" => " ",
        "\\vspace" => "\n",
    );

    # math_delimiters.txt:  [open, close] pairs.
    my @builtin_math_delim_pairs = (
        ['$',                   '$'                   ],
        ['$$',                  '$$'                  ],
        ['\(',                  '\)'                  ],
        ['\[',                  '\]'                  ],
        ['\begin{equation}',    '\end{equation}'      ],
        ['\begin{equation*}',   '\end{equation*}'     ],
        ['\begin{align}',       '\end{align}'         ],
        ['\begin{align*}',      '\end{align*}'        ],
        ['\begin{gather}',      '\end{gather}'        ],
        ['\begin{gather*}',     '\end{gather*}'       ],
        ['\begin{multline}',    '\end{multline}'      ],
        ['\begin{multline*}',   '\end{multline*}'     ],
        ['\begin{displaymath}', '\end{displaymath}'   ],
        ['\begin{displaymath*}','\end{displaymath*}'  ],
        ['\begin{alignat}',     '\end{alignat}'       ],
        ['\begin{alignat*}',    '\end{alignat*}'      ],
    );

    # -----------------------------------------------------------------------
    # Merge built-ins with per-project overrides from the cascade.
    # For set-type tables: cascade entries are added (union).
    # For replacement maps: cascade entries override built-ins (last wins).
    # For ordered lists (active_characters, conversion_table, math_delims):
    #   built-ins come first; cascade appends / overrides by key.
    # -----------------------------------------------------------------------

    # Helper: merge a cascade command-set file on top of a built-in hash.
    my $merge_cmd_set = sub {
        my ($builtin_href, $filename) = @_;
        my %merged = %$builtin_href;
        my $extra = read_command_set($filename);
        $merged{$_} = 1 for keys %$extra;
        return \%merged;
    };

    # Helper: merge a cascade env-set file on top of a built-in hash.
    my $merge_env_set = sub {
        my ($builtin_href, $filename) = @_;
        my %merged = %$builtin_href;
        my $extra = env_set_from_file($filename);
        $merged{$_} = 1 for keys %$extra;
        return \%merged;
    };

    # Helper: merge a cascade replace-commands file on top of a built-in hash.
    my $merge_replace = sub {
        my ($builtin_href, $filename) = @_;
        my %merged = %$builtin_href;
        my $extra = read_replace_commands($filename);
        $merged{$_} = $extra->{$_} for keys %$extra;
        return \%merged;
    };

    # Build the processing context.
    my $ctx = {
        default_lang                    => $def_lang,
        remove_no_content               => $merge_cmd_set->(\%builtin_remove_no_content,
                                               "remove-no-content.txt"),
        remove_with_content             => $merge_cmd_set->(\%builtin_remove_with_content,
                                               "remove-with-content.txt"),
        eliminate_commands_only         => $merge_cmd_set->(\%builtin_eliminate_commands_only,
                                               "eliminate-commands-only.txt"),
        eliminate_commands_with_content => $merge_cmd_set->(\%builtin_eliminate_commands_with_content,
                                               "eliminate-commands-with-content.txt"),
        eliminate_env_only              => $merge_env_set->(\%builtin_eliminate_env_only,
                                               "eliminate-environments-only.txt"),
        eliminate_env_plus_options      => $merge_env_set->(\%builtin_eliminate_env_plus_options,
                                               "eliminate-environments-plus-options.txt"),
        eliminate_env_all               => $merge_env_set->(\%builtin_eliminate_env_all,
                                               "eliminate-environments-all.txt"),
        preserve_text_commands          => $merge_cmd_set->(\%builtin_preserve_text_commands,
                                               "text-to-be-preserved.txt"),
        replace_commands                => $merge_replace->(\%builtin_replace_commands,
                                               "replace-commands.txt"),
        active_characters               => do {
            # Per-project entries override built-ins by key (last wins).
            my @merged = @builtin_active_characters;
            my $extra  = read_active_characters();
            for my $pair (@$extra) {
                @merged = grep { $_->[0] ne $pair->[0] } @merged;
                push @merged, $pair;
            }
            \@merged;
        },
        conversion_table                => do {
            my @merged = @builtin_conversion_table;
            my $extra  = read_conversion_table();
            for my $pair (@$extra) {
                @merged = grep { $_->[0] ne $pair->[0] } @merged;
                push @merged, $pair;
            }
            \@merged;
        },
        math_delims                     => do {
            # Build delimiter pairs from built-ins, then add any cascade extras.
            my %seen;
            my @pairs;
            for my $p (@builtin_math_delim_pairs) {
                push @pairs, { open => $p->[0], close => $p->[1], mode => "math" };
                $seen{ $p->[0] } = 1;
            }
            # read_delimiter_pairs returns sorted pairs from the cascade file.
            my $extra = read_delimiter_pairs("math_delimiters.txt", "math");
            for my $p (@$extra) {
                next if $seen{ $p->{open} };
                push @pairs, $p;
                $seen{ $p->{open} } = 1;
            }
            # Longest-open-delimiter first (required by the matcher).
            [ sort { length($b->{open}) <=> length($a->{open}) } @pairs ];
        },
        foreign_text                    => {},
    };

    # Pass 2: tokenise
    $t = time();
    my $tokens = tokenize($src);
    printf "  [pass2] Tokenised %d tokens in %ds.\n", scalar(@$tokens), time()-$t;

    # Pass 3: walk / filter token stream
    $t = time();
    my $processed = parse_tokens($ctx, $tokens);
    printf "  [pass3] Token walk in %ds.\n", time()-$t;

    # Pass 4: active characters + conversion table
    $t = time();
    my $filtered = untokenize($processed);
    $filtered = apply_conversion_table($ctx, $filtered);
    printf "  [pass4] Conversion table in %ds.\n", time()-$t;

    # Pass 5: split into text and math channels
    $t = time();
    my $filtered_tokens = tokenize($filtered);
    my ($text_out, $math_out) = split_math_text($ctx, $filtered_tokens);
    printf "  [pass5] Math/text split in %ds.\n", time()-$t;

    # Assemble fragments for the default (main) language
    my @frags;
    if ($text_out =~ /\S/) {
        push @frags, {
            kind     => 'text',
            language => $def_lang,
            content  => normalise_whitespace($text_out),
            context  => 'body',
        };
    }
    if ($math_out =~ /\S/) {
        push @frags, {
            kind     => 'display_math',
            language => $def_lang,
            content  => $math_out,
            context  => 'body',
        };
    }

    # Add foreign-language text fragments collected during parse_tokens
    for my $lang (sort keys %{ $ctx->{foreign_text} }) {
        push @frags, @{ $ctx->{foreign_text}{$lang} };
    }

    # Write outputs
    $t = time();
    print "  [output] Writing files...\n";
    my @written = write_outputs(\@frags, $stem, $out_dir, $fmt, $tex_abs, $def_lang);
    printf "  [output] %d file(s) written in %ds.\n", scalar(@written), time()-$t;

    # Summary (same format as the other five strippers)
    my @langs = _all_languages(\@frags);
    print "\n", "=" x 62, "\n";
    print "  Extraction summary\n";
    print "=" x 62, "\n";
    printf "  Source file       : %s\n", basename($tex_path);
    printf "  Input expansion   : %s\n", $used_latexpand ? 'latexpand' : 'native';
    printf "  Default language  : %s\n", $def_lang;
    printf "  Language system   : %s\n", $lang_system;
    printf "  Languages found   : %s\n", @langs ? join(', ', @langs) : '(none)';
    printf "  Format            : %s\n", $fmt;
    print  "\n";
    for my $lang (@langs) {
        my ($nt, $ni, $nd) = (0, 0, 0);
        for my $f (@frags) {
            next unless $f->{language} eq $lang;
            $nt++ if $f->{kind} eq 'text';
            $ni++ if $f->{kind} eq 'inline_math';
            $nd++ if $f->{kind} eq 'display_math';
        }
        printf "  [%-14s]  text=%4d  inline_math=%3d  display_math=%3d\n",
            $lang, $nt, $ni, $nd;
    }
    print "\n  Files written:\n";
    printf "    -> %s\n", basename($_) for @written;
    print "=" x 62, "\n";
}

run();
