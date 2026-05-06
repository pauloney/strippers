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

system($^X, "process_latex.pl", "test_active_characters.tex") == 0
    or die "process_latex.pl failed\n";

my $filtered = slurp("test_active_characters.filtered.tex");
my $mat      = slurp("test_active_characters.mat");

ok(index($filtered, "Mr. Smith") >= 0, "~ normalized to space in text");
ok(index($filtered, "Fig. 2") >= 0, "~ normalized to space before number");
ok(index($mat, "A B") >= 0, "~ normalized to space in math output");
ok(index($filtered, "\\~{a}") >= 0, "escaped accent command \\~{a} not confused with active ~");

if ($::fail) {
    print "$::fail check(s) failed.\n";
    exit 1;
}

print "Active-character validation passed.\n";
exit 0;
