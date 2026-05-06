#!/usr/bin/env perl
use strict;
use warnings;
use utf8;
use open qw(:std :encoding(UTF-8));

sub slurp {
    my ($file) = @_;
    open my $fh, "<:encoding(UTF-8)", $file or die "Cannot open $file: $!\n";
    local $/;
    return <$fh>;
}

sub ok {
    my ($cond, $msg) = @_;
    print($cond ? "[PASS] $msg\n" : "[FAIL] $msg\n");
    $::fail++ unless $cond;
}

$::fail = 0;

system($^X, "process_latex.pl", "test_replace_commands.tex") == 0
    or die "process_latex.pl failed\n";

my $filtered = slurp("test_replace_commands.filtered.tex");
my $txt      = slurp("test_replace_commands.txt");
my $mat      = slurp("test_replace_commands.mat");

ok(index($filtered, "\\quad") < 0, "\\quad removed");
ok(index($filtered, "\\qquad") < 0, "\\qquad removed");
ok(index($filtered, "\\,") < 0, "\\, removed");
ok(index($filtered, "\\:") < 0, "\\: removed");
ok(index($filtered, "\\;") < 0, "\\; removed");
ok(index($filtered, "\\!") < 0, "\\! removed");

ok($filtered =~ /alpha\s+beta/, "\\quad became whitespace in text");
ok($filtered =~ /beta\s{2,}gamma/, "\\qquad became extra whitespace in text");
ok($mat =~ /a\s+b/, "\\quad became whitespace in math");
ok($mat =~ /b\s{2,}c/, "\\qquad became extra whitespace in math");
ok($mat =~ /x\s+y/, "\\quad became whitespace in display math");
ok($mat =~ /y\s{2,}z/, "\\qquad became extra whitespace in display math");

ok(index($txt, "important text inside math") >= 0, "\\textbf inside math routed to txt");
ok(index($mat, "important text inside math") < 0, "\\textbf content not kept in mat");
ok(index($mat, "A =") >= 0 && index($mat, "+ B") >= 0, "surrounding math preserved");

if ($::fail) {
    print "$::fail check(s) failed.\n";
    exit 1;
}

print "All replacement-command checks passed.\n";
exit 0;
