import unittest

from helpers import HarnessTestCase
from alps_harness import shellparse

CASES = [
    ("git status", [["git", "status"]], False),
    ("cd sub && git commit -m 'a b'", [["git", "commit", "-m", "a b"]], False),
    ("FOO=1 env -i BAR=2 git push origin main", [["git", "push", "origin", "main"]], False),
    ("bash -c \"git push origin main\"", [["git", "push", "origin", "main"]], False),
    ("bash -c \"bash -c 'git push'\"", [], True),
    ("eval \"$X\"", [], True),
    ("echo $(git rev-parse HEAD)", [], True),
    ("cat <<EOF\ngit push\nEOF", [], True),
    ("echo 'unterminated", [], True),
    ("ls\ngit push origin main", [["ls"], ["git", "push", "origin", "main"]], False),
    ("(git commit -m x)", [["git", "commit", "-m", "x"]], False),
    ("{ git commit -m x; }", [["git", "commit", "-m", "x"]], False),
    ("/usr/bin/git commit -m x", [["git", "commit", "-m", "x"]], False),
    ("bash -lc 'git push'", [["git", "push"]], False),
    ("G=git; $G commit -m x", [], True),
    ("echo commit | xargs git", [], True),
]


def argvs(result):
    return [list(s.argv) for s in result.segments if s.argv and s.argv[0] not in ("cd",)]


class ShellParseTableTest(HarnessTestCase):
    def test_cases(self):
        for cmd, expect_git_like, opaque in CASES:
            with self.subTest(cmd=cmd):
                r = shellparse.parse(cmd, self.tmp)
                self.assertEqual(r.opaque, opaque)
                if not opaque:
                    self.assertEqual(argvs(r), expect_git_like)

    def test_always_ask_flags(self):
        self.assertTrue(shellparse.parse('eval "g""it push"', self.tmp).always_ask)
        self.assertTrue(shellparse.parse("bash script.sh", self.tmp).always_ask)
        self.assertFalse(shellparse.parse("echo $(date)", self.tmp).always_ask)

    def test_cd_updates_cwd(self):
        r = shellparse.parse("cd sub && git status", self.tmp)
        self.assertEqual(r.segments[-1].cwd, (self.tmp / "sub").resolve())


class ShellParseTest(HarnessTestCase):
    def parse(self, cmd):
        return shellparse.parse(cmd, self.tmp)

    def assertClear(self, cmd, expected):
        r = self.parse(cmd)
        self.assertFalse(r.opaque, (cmd, r.opaque_reason))
        self.assertFalse(r.always_ask, cmd)
        self.assertEqual(r.opaque_reason, "")
        self.assertEqual(argvs(r), expected)
        return r

    def assertOpaque(self, cmd, always_ask):
        r = self.parse(cmd)
        self.assertTrue(r.opaque, cmd)
        self.assertNotEqual(r.opaque_reason, "", cmd)
        self.assertEqual(r.always_ask, always_ask, (cmd, r.opaque_reason))
        return r

    # ---- result types ----------------------------------------------------------
    def test_result_types_are_frozen(self):
        r = self.parse("git status")
        self.assertIsInstance(r.segments, tuple)
        self.assertIsInstance(r.segments[0].argv, tuple)
        with self.assertRaises(Exception):
            r.opaque = True
        with self.assertRaises(Exception):
            r.segments[0].argv = ()

    def test_empty_command(self):
        r = self.assertClear("", [])
        self.assertEqual(r.segments, ())
        self.assertClear("   \n  ", [])

    # ---- separators --------------------------------------------------------------
    def test_separators(self):
        self.assertClear(
            "a && b || c ; d | e & f\ng",
            [["a"], ["b"], ["c"], ["d"], ["e"], ["f"], ["g"]])
        self.assertClear("a |& b", [["a"], ["b"]])

    def test_review_focus_chain(self):
        wt = self.tmp / "wt"
        r = self.assertClear("cd ../wt && git commit -m x; git push origin main".replace(
            "../wt", str(wt)), [["git", "commit", "-m", "x"], ["git", "push", "origin", "main"]])
        self.assertEqual(r.segments[-1].cwd, wt)

    def test_background_is_separator(self):
        self.assertClear("nohup git push origin main &", [["git", "push", "origin", "main"]])
        self.assertClear("git fetch & git push origin main",
                         [["git", "fetch"], ["git", "push", "origin", "main"]])

    def test_quoted_operators_are_words(self):
        self.assertClear("git commit -m 'a && b; c | d'", [["git", "commit", "-m", "a && b; c | d"]])
        self.assertClear("git commit -m '&&'", [["git", "commit", "-m", "&&"]])
        self.assertClear('git commit -m ";"', [["git", "commit", "-m", ";"]])
        self.assertClear("git commit -m \\;", [["git", "commit", "-m", ";"]])

    def test_line_continuation(self):
        self.assertClear("git push \\\n  origin main", [["git", "push", "origin", "main"]])

    def test_hash_is_not_a_comment_eater(self):
        self.assertClear("git commit -m fix#1 && git push origin main",
                         [["git", "commit", "-m", "fix#1"], ["git", "push", "origin", "main"]])

    def test_non_ascii_words(self):
        self.assertClear("git commit -m çalışma-ğüş", [["git", "commit", "-m", "çalışma-ğüş"]])

    # ---- redirections ------------------------------------------------------------
    def test_redirections_stripped(self):
        self.assertClear("git push origin main 2>&1 | tee log",
                         [["git", "push", "origin", "main"], ["tee", "log"]])
        self.assertClear("git status > out.txt", [["git", "status"]])
        self.assertClear("git commit -m x >> log 2>&1; git push origin main",
                         [["git", "commit", "-m", "x"], ["git", "push", "origin", "main"]])
        self.assertClear("git push &>/dev/null", [["git", "push"]])
        self.assertClear("git push origin main &> /dev/null", [["git", "push", "origin", "main"]])
        self.assertClear("2>/dev/null git push origin main", [["git", "push", "origin", "main"]])
        self.assertClear("git apply < patch.diff", [["git", "apply"]])
        self.assertClear("git log -n 2 > out", [["git", "log", "-n", "2"]])
        self.assertClear("git push origin main >| f", [["git", "push", "origin", "main"]])

    # ---- prefixes and wrappers ----------------------------------------------------
    def test_assignment_and_env_prefixes(self):
        r = self.assertClear("FOO=1 env -i BAR=2 git push origin main",
                             [["git", "push", "origin", "main"]])
        self.assertEqual(r.segments[0].env, {"FOO": "1", "BAR": "2"})
        r = self.assertClear("env -i PATH=/bin git push", [["git", "push"]])
        self.assertEqual(r.segments[0].env, {"PATH": "/bin"})
        self.assertClear("env -u FOO git push", [["git", "push"]])
        self.assertClear("/usr/bin/env git push", [["git", "push"]])

    def test_assignment_only_segment_has_empty_argv(self):
        r = self.parse("G=git")
        self.assertFalse(r.opaque)
        self.assertEqual(len(r.segments), 1)
        self.assertEqual(r.segments[0].argv, ())
        self.assertEqual(r.segments[0].env, {"G": "git"})

    def test_unknown_env_option_is_opaque(self):
        self.assertOpaque("env -S 'git push origin main'", always_ask=True)

    def test_wrappers(self):
        self.assertClear("time git commit -m x", [["git", "commit", "-m", "x"]])
        self.assertClear("time -p git commit -m x", [["git", "commit", "-m", "x"]])
        self.assertClear("command git push", [["git", "push"]])
        self.assertClear("exec git push", [["git", "push"]])
        self.assertClear("builtin cd sub && git status", [["git", "status"]])
        self.assertClear("nohup env FOO=1 command git push", [["git", "push"]])

    def test_command_lookup_is_not_execution(self):
        r = self.assertClear("command -v git", [["command", "-v", "git"]])
        self.assertNotIn(("git",), [s.argv[:1] for s in r.segments])

    def test_git_dash_c_is_one_segment(self):
        self.assertClear("git -C /x commit -m y", [["git", "-C", "/x", "commit", "-m", "y"]])

    def test_privilege_escalation_always_asks(self):
        self.assertOpaque("sudo git push", always_ask=True)
        self.assertOpaque("doas git push", always_ask=True)

    def test_unanalysed_wrappers_are_opaque(self):
        self.assertOpaque("timeout 5 git push origin main", always_ask=False)
        self.assertOpaque("nice -n 5 git push origin main", always_ask=False)
        self.assertOpaque("trap 'git push origin main' EXIT", always_ask=False)
        self.assertOpaque("coproc git push origin main", always_ask=False)

    # ---- shells -------------------------------------------------------------------
    def test_shell_dash_c_variants(self):
        for cmd in ("bash -c 'git push origin main'", "sh -ec 'git push origin main'",
                    "zsh -xc 'git push origin main'", "bash -o pipefail -c 'git push origin main'",
                    "/bin/bash --norc -c 'git push origin main'"):
            with self.subTest(cmd=cmd):
                self.assertClear(cmd, [["git", "push", "origin", "main"]])

    def test_shell_dash_c_inherits_env_and_cwd(self):
        r = self.assertClear("FOO=1 bash -c 'BAR=2 git push'", [["git", "push"]])
        self.assertEqual(r.segments[-1].env, {"FOO": "1", "BAR": "2"})
        r = self.assertClear("cd sub && bash -c 'git status'", [["git", "status"]])
        self.assertEqual(r.segments[-1].cwd, self.tmp / "sub")

    def test_shell_dash_c_cd_does_not_leak(self):
        r = self.assertClear("bash -c 'cd sub && git status'; git status",
                             [["git", "status"], ["git", "status"]])
        self.assertEqual(r.segments[-2].cwd, self.tmp / "sub")
        self.assertEqual(r.segments[-1].cwd, self.tmp)

    def test_nested_dash_c_always_asks(self):
        self.assertOpaque("bash -c \"bash -c 'git push'\"", always_ask=True)
        self.assertOpaque("sh -c 'bash -lc \"git status\"'", always_ask=True)

    def test_shell_without_dash_c_always_asks(self):
        self.assertOpaque("bash script.sh", always_ask=True)
        self.assertOpaque("curl x | sh", always_ask=True)
        self.assertOpaque("bash -s < script.sh", always_ask=True)
        self.assertOpaque("bash -c", always_ask=True)

    # ---- cd -----------------------------------------------------------------------
    def test_cd_targets(self):
        r = self.parse("cd && git status")
        self.assertEqual(r.segments[-1].cwd, self.home.resolve())
        r = self.parse("cd ~/proj && git status")
        self.assertEqual(r.segments[-1].cwd, (self.home / "proj").resolve())
        r = self.parse("cd /usr/../tmp && git status")
        self.assertEqual(r.segments[-1].cwd, __import__("pathlib").Path("/tmp").resolve())
        r = self.parse("cd -P sub && git status")
        self.assertEqual(r.segments[-1].cwd, self.tmp / "sub")
        r = self.parse("cd a; cd ../b; git status")
        self.assertEqual(r.segments[-1].cwd, self.tmp / "b")

    def test_cd_segment_reported_with_previous_cwd(self):
        r = self.parse("cd sub && git status")
        self.assertEqual(r.segments[0].argv, ("cd", "sub"))
        self.assertEqual(r.segments[0].cwd, self.tmp)

    def test_cd_dash_and_pushd_are_opaque(self):
        self.assertOpaque("cd - && git push origin main", always_ask=False)
        self.assertOpaque("pushd sub && git push origin main", always_ask=False)
        self.assertOpaque("popd", always_ask=False)

    def test_cd_with_variable_always_asks(self):
        self.assertOpaque("cd $REPO && git push origin main", always_ask=True)

    def test_subshell_cd_does_not_leak(self):
        r = self.assertClear("(cd sub && git commit -m x); git commit -m y",
                             [["git", "commit", "-m", "x"], ["git", "commit", "-m", "y"]])
        self.assertEqual(r.segments[-2].cwd, self.tmp / "sub")
        self.assertEqual(r.segments[-1].cwd, self.tmp)

    def test_group_cd_persists(self):
        r = self.assertClear("{ cd sub; }; git status", [["git", "status"]])
        self.assertEqual(r.segments[-1].cwd, self.tmp / "sub")

    # ---- compound commands ------------------------------------------------------
    def test_compound_keywords(self):
        self.assertClear("if true; then git push origin main; fi",
                         [["true"], ["git", "push", "origin", "main"]])
        self.assertClear("if ! git diff --quiet; then git commit -am x; else echo no; fi",
                         [["git", "diff", "--quiet"], ["git", "commit", "-am", "x"],
                          ["echo", "no"]])
        self.assertClear("for x in a b; do git commit -m $x; done",
                         [["git", "commit", "-m", "$x"]])
        self.assertClear("while git diff --quiet; do sleep 1; done",
                         [["git", "diff", "--quiet"], ["sleep", "1"]])
        self.assertClear("until git fetch; do sleep 1; done", [["git", "fetch"], ["sleep", "1"]])
        self.assertClear("f() { git push origin main; }", [["f"], ["git", "push", "origin", "main"]])
        self.assertClear("function f { git push origin main; }",
                         [["git", "push", "origin", "main"]])

    def test_case_always_asks(self):
        self.assertOpaque("case $x in a) git push;; esac", always_ask=True)

    # ---- opaque constructs ----------------------------------------------------------
    def test_always_ask_commands(self):
        for cmd in ('eval "$X"', "source env.sh", ". env.sh", "alias g=git",
                    "echo commit | xargs git", "find . -name x -exec git add {} \\;",
                    "find . -execdir git add {} +", "$G commit -m x",
                    "$HOME/bin/git push", "echo 'unterminated", 'echo "x',
                    "echo trailing\\"):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=True)

    def test_find_without_exec_is_clear(self):
        self.assertClear("find . -name '*.py'", [["find", ".", "-name", "*.py"]])

    def test_tokenize_error_has_no_segments(self):
        r = self.parse("git push 'origin")
        self.assertEqual(r.segments, ())
        self.assertTrue(r.always_ask)

    def test_content_dependent_opaque(self):
        for cmd in ("echo $(git rev-parse HEAD)", "echo `git rev-parse HEAD`",
                    'git commit -m "$(cat msg.txt)"', "cat <(git log)", "diff a >(tee b)",
                    "echo $((1 + 2))", "cat <<EOF\ngit push\nEOF",
                    "cat <<-'EOF'\n\tgit push\n\tEOF"):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=False)

    def test_single_quotes_hide_substitution_syntax(self):
        self.assertClear("git commit -m 'use $(x), `y` and <(z) <<EOF'",
                         [["git", "commit", "-m", "use $(x), `y` and <(z) <<EOF"]])

    def test_heredoc_body_is_not_parsed(self):
        r = self.assertOpaque("cat <<EOF > notes.txt\nit's done; eval x\nEOF\ngit push origin main",
                              always_ask=False)
        self.assertEqual(argvs(r), [["cat"], ["git", "push", "origin", "main"]])

    def test_opaque_keeps_best_effort_segments(self):
        r = self.assertOpaque("git push origin main; echo $(date)", always_ask=False)
        self.assertIn(["git", "push", "origin", "main"], argvs(r))

    def test_reasons_accumulate(self):
        r = self.assertOpaque("echo $(date); eval x", always_ask=True)
        self.assertIn("eval", r.opaque_reason)
        self.assertIn("substitution", r.opaque_reason)

    # ---- review fix round 1 ------------------------------------------------------
    def test_double_dash_after_wrappers(self):
        for w in ("nohup", "time", "time -p", "builtin", "exec", "command", "env"):
            with self.subTest(wrapper=w):
                self.assertClear(f"{w} -- git push origin main", [["git", "push", "origin", "main"]])

    def test_option_in_command_position_always_asks(self):
        self.assertOpaque("nohup -x git push origin main", always_ask=True)
        self.assertOpaque("time -- -- git push origin main", always_ask=True)

    def test_brace_expansion_always_asks(self):
        for cmd in ("{git,} push origin main", "{g,}it push origin main",
                    "git push origin {main,}", "git push origin HEAD:{main,}",
                    "git push origin {m..n}ain", 'echo "x"{a,b}'):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=True)

    def test_quoted_braces_and_parameter_expansion_are_not_brace_expansion(self):
        self.assertClear("git commit -m '{a,b}'", [["git", "commit", "-m", "{a,b}"]])
        self.assertClear('git commit -m "{a,b}"', [["git", "commit", "-m", "{a,b}"]])
        self.assertClear("git log --format=${FMT,,}", [["git", "log", "--format=${FMT,,}"]])
        self.assertClear("find . -exec_not {} x", [["find", ".", "-exec_not", "{}", "x"]])

    def test_heredoc_delimiter_is_whole_unquoted_word(self):
        r = self.parse("cat <<E\"X\"\nbody\nEX\ng''it push origin main")
        self.assertTrue(r.always_ask or ["git", "push", "origin", "main"] in argvs(r))
        self.assertIn(["git", "push", "origin", "main"], argvs(r))
        r = self.parse("cat <<'E'X\nE\nEX\ngit push origin main")
        self.assertIn(["git", "push", "origin", "main"], argvs(r))

    def test_unterminated_heredoc_always_asks(self):
        self.assertOpaque("cat <<EOF\nbody\ngit push origin main", always_ask=True)
        self.assertOpaque("cat <<", always_ask=True)

    def test_shift_in_arithmetic_is_not_heredoc(self):
        r = self.parse("((x<<2))\ng''it push origin main")
        self.assertTrue(r.always_ask or ["git", "push", "origin", "main"] in argvs(r))
        self.assertIn(["git", "push", "origin", "main"], argvs(r))
        r = self.parse("[[ a << b ]]\ngit push origin main")
        self.assertIn(["git", "push", "origin", "main"], argvs(r))
        self.assertNotIn("heredoc", r.opaque_reason)

    def test_interpreter_code_strings_are_opaque(self):
        for cmd in ("python -c 'import os'", "python3 -c 'x'", "python3.12 -c 'x'",
                    "perl -e 'x'", "ruby -e 'x'", "node -e 'x'", "node --eval 'x'",
                    "script -c 'git push origin main' /dev/null"):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=False)
        self.assertClear("python3 script.py", [["python3", "script.py"]])

    def test_cd_other_users_home_always_asks(self):
        self.assertOpaque("cd ~root && git push origin main", always_ask=True)

    # ---- review fix round 2 ------------------------------------------------------
    def test_ansi_c_and_locale_quoting_always_asks(self):
        for cmd in ("git push origin $''{main,HEAD}", 'git push origin $""{main,HEAD}',
                    "git push origin HEAD:$''{main,}", "$'git' push origin main",
                    'echo $"msg"'):
            with self.subTest(cmd=cmd):
                r = self.assertOpaque(cmd, always_ask=True)
                self.assertIn("ANSI-C/locale quoting", r.opaque_reason)
        self.assertClear("git commit -m '$x' -m \"a$\"", [["git", "commit", "-m", "$x", "-m", "a$"]])

    def test_quoted_dollar_does_not_exempt_brace_expansion(self):
        self.assertOpaque("git push origin '$'{main,HEAD}", always_ask=True)
        self.assertOpaque('git push origin "$"{main,HEAD}', always_ask=True)
        self.assertOpaque("git push origin \\${main,HEAD}", always_ask=True)

    def test_heredoc_body_line_continuation_always_asks(self):
        self.assertOpaque("cat <<EOF\nEO\\\nF\ng''it push origin main\nEOF", always_ask=True)
        # Quoted delimiter: no backslash processing in the body.
        self.assertOpaque("cat <<'EOF'\nline \\\nEOF\ngit status", always_ask=False)
        # Escaped backslash at line end is not a continuation.
        self.assertOpaque("cat <<EOF\nline \\\\\nEOF\ngit status", always_ask=False)

    def test_interpreter_code_flag_after_other_options(self):
        for cmd in ("node -r m -e 'x'", "python -W ignore -c 'x'", "perl -I lib -e 'x'"):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=False)

    def test_perl_capital_e_is_a_code_string(self):
        for cmd in ("perl -E 'system q(git push origin main)'", "perl -wE 'x'",
                    "perl -I lib -E 'x'"):
            with self.subTest(cmd=cmd):
                self.assertOpaque(cmd, always_ask=False)


if __name__ == "__main__":
    unittest.main()


class ShellParseConnectorTest(HarnessTestCase):
    def test_connector_follows_each_segment(self):
        r = shellparse.parse("a && b; c || d | e & f\ng", self.tmp)
        self.assertEqual([s.connector for s in r.segments], ["&&", ";", "||", "|", "&", "\n", ""])

    def test_connector_inside_shell_c_and_groups(self):
        r = shellparse.parse("bash -c 'a && b'; (c && d)", self.tmp)
        self.assertEqual([(s.argv[0], s.connector) for s in r.segments if s.argv],
                         [("a", "&&"), ("b", ";"), ("c", "&&"), ("d", ")")])

    def test_connector_does_not_affect_equality(self):
        a = shellparse.Segment(("x",), self.tmp, {}, "&&")
        b = shellparse.Segment(("x",), self.tmp, {}, ";")
        self.assertEqual(a, b)


class ShellParseCdArgsTest(HarnessTestCase):
    def test_cd_with_extra_arguments_always_asks(self):
        r = shellparse.parse("cd ../wt extra ; git push origin HEAD", self.tmp)
        self.assertTrue(r.always_ask)
        self.assertFalse(shellparse.parse("cd -- ../wt", self.tmp).always_ask)

    def test_cd_into_non_directory_always_asks_and_stays_put(self):
        (self.tmp / "README.md").write_text("x")
        (self.tmp / "sub").mkdir()
        r = shellparse.parse("cd README.md ; cd sub ; git status", self.tmp)
        self.assertTrue(r.always_ask)
        self.assertIn("non-directory", r.opaque_reason)
        # bash stays in tmp after the failed cd, so `cd sub` lands in tmp/sub
        self.assertEqual(r.segments[-1].cwd, (self.tmp / "sub").resolve())
        self.assertFalse(shellparse.parse("cd sub ; git status", self.tmp).always_ask)


class ShellParseCommandGlobTest(HarnessTestCase):
    def test_glob_in_command_word_always_asks(self):
        for cmd in ("g?t commit -m x", "/usr/bin/[g]it push origin main", "g* push",
                    "gi[t] push origin main", "FOO=1 g?t push"):
            with self.subTest(cmd=cmd):
                r = shellparse.parse(cmd, self.tmp)
                self.assertTrue(r.always_ask, cmd)
                self.assertIn("glob", r.opaque_reason)

    def test_glob_after_wrapper_always_asks(self):
        for cmd in ("env g?t push", "env FOO=1 g?t push", "sudo g?t push", "nohup g*t push",
                    "time g?t push", "time -p g?t push", "command g?t push", "exec g?t push",
                    "builtin g?t push", "nice -n 5 g?t push", "timeout 5 g?t push",
                    "nohup env FOO=1 command [g]it push"):
            with self.subTest(cmd=cmd):
                r = shellparse.parse(cmd, self.tmp)
                self.assertTrue(r.always_ask, cmd)

    def test_quoted_or_escaped_glob_is_not_a_glob(self):
        for cmd in ("'g?t' commit -m x", '"g*" push', "g\\?t push", "'[g]it' push"):
            with self.subTest(cmd=cmd):
                r = shellparse.parse(cmd, self.tmp)
                self.assertFalse(r.always_ask, (cmd, r.opaque_reason))

    def test_test_bracket_and_glob_arguments_are_not_command_globs(self):
        for cmd in ("[ -f x ]", "[[ -f x ]]", "ls *.py", "git add 'src/*'", "rm -f a?b",
                    "arr[0]=x"):
            with self.subTest(cmd=cmd):
                self.assertNotIn("glob", shellparse.parse(cmd, self.tmp).opaque_reason)
                self.assertFalse(shellparse.parse(cmd, self.tmp).always_ask, cmd)


class ShellParseRound2Test(HarnessTestCase):
    def parse(self, cmd):
        return shellparse.parse(cmd, self.tmp)

    def test_any_glob_after_opaque_runner_always_asks(self):
        for cmd in ("timeout -s KILL 5 g?t push origin main", "stdbuf -o L g?t push origin main",
                    "nice -n 5 ls *.txt", "timeout 5 ls *.txt"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.parse(cmd).always_ask, cmd)
        self.assertFalse(self.parse("timeout 5 ls '*.txt'").always_ask)

    def test_array_assignment_prefix_always_asks_and_rest_is_parsed(self):
        r = self.parse("a[0]=x git push origin main")
        self.assertTrue(r.always_ask)
        self.assertEqual(argvs(r), [["git", "push", "origin", "main"]])
        self.assertTrue(self.parse("FOO=1 a[0]=x git push").always_ask)
        self.assertFalse(self.parse("a[0]=x").always_ask)

    def test_glob_in_git_or_gh_subcommand_always_asks(self):
        for cmd in ("git p?sh origin main", "git -C . [p]ush", "/usr/bin/git pu* origin",
                    "gh p? merge 3", "gh pr m*rge 3", "git -C ../re?o merge feat/x"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.parse(cmd).always_ask, cmd)
        for cmd in ("git add *.py", "git 'p?sh' origin", "git push origin ma?n",
                    "gh pr view 3 --json 'a*'"):
            with self.subTest(cmd=cmd):
                self.assertFalse(self.parse(cmd).always_ask, cmd)

    def test_is_glob_reports_unquoted_globs_only(self):
        r = self.parse("git push origin ma?n 'fe?t' [m]ain")
        self.assertEqual([shellparse.is_glob(w) for w in r.segments[0].argv],
                         [False, False, False, True, False, True])
