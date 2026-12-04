"""Bash gate: protected-branch git mutations, hook bypass, unsafe git config."""
from helpers import HarnessTestCase, git
from alps_harness import enforcement


class BashGateBriefTests(HarnessTestCase):
    def test_commit_on_main_denied(self):
        repo = self.active_repo("main")
        self.assertDenied(self.bash("git commit -m x", repo), "protected branch")

    def test_commit_on_feature_allowed(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash("git commit -m x", repo))

    def test_chained_push_main_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git commit -m x; git push origin main", repo), "push")

    def test_cd_into_main_worktree(self):
        repo = self.active_repo("feat/a")
        main_wt = self.add_worktree(repo, "main-wt", checkout="main")
        self.assertDenied(self.bash(f"cd {main_wt} && git commit -m x", repo), "protected branch")

    def test_git_dash_C(self):
        repo = self.active_repo("feat/a")
        main_wt = self.add_worktree(repo, "main-wt", checkout="main")
        self.assertDenied(self.bash(f"git -C {main_wt} commit -m x", repo), "protected branch")

    def test_no_verify_and_hookspath(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git commit --no-verify -m x", repo), "no-verify")
        self.assertDenied(self.bash("git config core.hooksPath /dev/null", repo), "hooksPath")
        self.assertDenied(self.bash("git -c core.hooksPath=x commit -m y", repo), "hooksPath")
        self.assertIsNone(self.bash("git config --get core.hooksPath", repo))

    def test_unsafe_git_config_write_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git config core.fsmonitor 'touch x'", repo), "outside the sandbox")
        self.assertDenied(self.bash("git config filter.lfs.smudge 'sh'", repo), "outside the sandbox")
        self.assertDenied(self.bash("git -c core.sshCommand=sh fetch", repo), "outside the sandbox")
        self.assertIsNone(self.bash("git config user.name x", repo))

    def test_force_push_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git push --force-with-lease origin feat/a", repo), "force")

    def test_opaque_git_asks(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash("eval \"git push origin main\"", repo))

    def test_opaque_non_git_allows(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash("echo $(date)", repo))

    def test_gh_pr_merge_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("gh pr merge 3 --squash", repo), "merge")

    def test_inactive_allows(self):
        repo = self.make_repo("main")
        self.assertIsNone(self.bash("git commit -m x", repo))

    def test_off_denies_bash(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks/pre-commit").write_text("x")
        self.assertDenied(self.bash("ls", repo), "harness init")

    def test_protected_branch_rewrites_denied(self):
        repo = self.active_repo("main")
        for cmd in ["git push", "git push origin HEAD", "git reset --hard HEAD~1",
                    "(git commit -m x)", "/usr/bin/git commit -m x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "")
        self.assertIsNone(self.bash("git reset -- src/a.py", repo))

    def test_feature_branch_rewrites_of_main_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git checkout -B main HEAD", "git switch -C main", "git fetch . feat/a:main",
                    "git push origin +feat/a", "git push --all", "git branch -f main HEAD",
                    "git branch -D main"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "")

    def test_detached_commit_denied(self):
        repo = self.active_repo("feat/a")
        git(repo, "checkout", "--detach")
        self.assertDenied(self.bash("git commit -m x", repo), "detached")

    def test_always_ask(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash('eval "g""it push"', repo))
        self.assertAsk(self.bash("echo commit | xargs git", repo))


class BashGateActivationTests(HarnessTestCase):
    def _harness(self):
        return enforcement.plugin_root() / "bin" / "harness"

    def test_no_repo_allows(self):
        d = self.tmp / "plain"
        d.mkdir()
        self.assertIsNone(self.bash("git push origin main", d))

    def test_off_message_names_problem_and_init_command(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks/pre-commit").write_text("x")
        out = self.bash("ls", repo)
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("enforcement off:", reason)
        self.assertIn(f"python3 {self._harness()} init", reason)

    def test_off_allows_doctor_and_status_only(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks/pre-commit").write_text("x")
        h = self._harness()
        for cmd in [f"python3 {h} doctor", f"python3 {h} status", f"python {h} doctor --json",
                    f"{h} status"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))
        for cmd in [f"python3 {h} init", f"python3 {h} doctor; ls", "python3 bin/harness doctor",
                    f"/tmp/x/python3 {h} doctor", f"FOO=1 python3 {h} doctor"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "harness init")

    def test_git_error_fails_closed(self):
        d = self.tmp / "broken"
        d.mkdir()
        (d / ".git").write_text("gitdir: /nonexistent/elsewhere\n")
        self.assertDenied(self.bash("ls", d), "internal error")

    def test_other_repo_rules_apply_even_when_inactive(self):
        repo = self.active_repo("feat/a")
        other = self.make_repo("main")
        self.assertDenied(self.bash(f"git -C {other} commit -m x", repo), "protected branch")
        self.assertDenied(self.bash(f"cd {other} && git commit -m x", repo), "protected branch")

    def test_sibling_worktree_judged_with_session_settings(self):
        # The linked worktree lacks the uncommitted settings; the session's "on" state governs.
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertFalse((wt / ".claude").exists())
        self.assertIsNone(self.bash(f"git -C {wt} commit -m x", repo))
        self.assertDenied(self.bash(f"git -C {wt} push origin main", repo), "protected branch")
        self.assertDenied(self.bash(f"cd {wt} && git commit --no-verify -m x", repo),
                          "no-verify")

    def test_sibling_session_without_settings_uses_target_settings(self):
        # Session cwd is a linked worktree without settings (inactive); a git command
        # aimed at the main worktree is judged with the main worktree's own settings.
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertFalse((wt / ".claude").exists())
        self.assertDenied(self.bash(f"git -C {repo} commit -m x", wt), "protected branch")
        self.assertDenied(self.bash(f"cd {repo} && git commit -m x", wt), "protected branch")
        self.assertDenied(self.bash(f"git -C {repo} commit --no-verify -m x", wt), "no-verify")
        self.assertIsNone(self.bash("git commit -m x", wt))  # its own worktree: inactive
        self.assertIsNone(self.bash(f"git -C {repo} status", wt))

    def test_inactive_cwd_judges_other_enforced_repo(self):
        plain = self.make_repo("main")  # inactive session cwd
        enf = self.active_repo("main")
        self.assertDenied(self.bash(f"git -C {enf} commit -m x", plain), "protected branch")
        self.assertDenied(self.bash(f"git -C {enf} commit --no-verify -m x", plain), "")
        self.assertDenied(self.bash(f"git -C {enf} push origin main", plain), "")
        self.assertDenied(self.bash(f"cd {enf} && git commit -m x", plain), "protected branch")
        self.assertDenied(self.bash(f"GIT_DIR={enf}/.git git commit -m x", plain),
                          "overriding git environment")
        self.assertAsk(self.bash(f"eval 'git -C {enf} commit -m x'", plain))

    def test_nested_scratch_repo_cannot_commit_to_parent(self):
        enf = self.active_repo("main")
        self.assertIsNone(self.bash("mkdir scratch && git init -q scratch", enf))
        git(enf, "init", "-q", "scratch")
        self.assertDenied(self.bash("git -C .. commit --no-verify -m x", enf / "scratch"), "")
        self.assertDenied(self.bash("git -C .. commit -m x", enf / "scratch"),
                          "protected branch")

    def test_git_dir_from_inactive_sibling_denied(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.assertDenied(self.bash(
            f"git --git-dir={repo}/.git --work-tree={repo} commit -m x", wt), "--git-dir")

    def test_inactive_repo_plain_commands_allowed(self):
        plain = self.make_repo("main")
        self.write(plain, "sub/f.txt")
        for cmd in ("git commit -m x", "git commit --no-verify -m x", "git push origin main",
                    "git -C . status", "cd sub && git commit -m x", "ls -la",
                    "gh pr merge 1", "git checkout -b feat/x && git commit -m x"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, plain))

    def test_dash_C_is_relative_to_segment_cwd(self):
        repo = self.active_repo("feat/a")
        main_wt = self.add_worktree(repo, "main-wt", checkout="main")
        self.assertDenied(self.bash(f"cd {main_wt.parent} && git -C {main_wt.name} commit -m x",
                                    repo), "protected branch")


class BashGateGitTests(HarnessTestCase):
    def test_commit_short_no_verify(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git commit -n -m x", repo), "no-verify")
        self.assertDenied(self.bash("git commit -nm x", repo), "no-verify")
        self.assertDenied(self.bash("git commit --no-veri -m x", repo), "no-verify")
        self.assertIsNone(self.bash("git commit -am x", repo))
        self.assertIsNone(self.bash("git commit -m -n", repo))

    def test_push_and_merge_no_verify(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git push --no-verify origin feat/a", repo), "no-verify")
        self.assertDenied(self.bash("git merge --no-verify other", repo), "no-verify")
        self.assertIsNone(self.bash("git push -n origin feat/a", repo))

    def test_merge_family_on_protected(self):
        repo = self.active_repo("main")
        for cmd in ["git merge feat/a", "git rebase feat/a", "git cherry-pick abc",
                    "git am x.patch", "git revert HEAD"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        self.assertIsNone(self.bash("git merge --abort", repo))

    def test_merge_family_on_feature_allowed(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git merge main", "git rebase main", "git reset --hard HEAD~1",
                    "git cherry-pick abc", "git status", "git log --oneline"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_push_refspecs(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git push origin HEAD:main", "git push origin :main", "git push origin main:main",
                    "git push origin feat/a:refs/heads/main", "git push origin feat/a:Main",
                    "git push origin feat/a:master", "git push --mirror", "git push -d origin x",
                    "git push --delete origin x", "git push origin :feat/old", "git push -f",
                    "git push -uf origin feat/a", "git push --force-with-lease=feat/a origin feat/a",
                    "git push origin 'refs/heads/*:refs/heads/*'"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "")
        for cmd in ["git push", "git push origin", "git push origin HEAD", "git push -u origin feat/a",
                    "git push origin feat/a:feat/b", "git push --tags origin"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_push_detached_without_refspec_denied(self):
        repo = self.active_repo("feat/a")
        git(repo, "checkout", "-q", "--detach")
        self.assertDenied(self.bash("git push origin", repo), "detached")
        self.assertDenied(self.bash("git push origin HEAD", repo), "detached")

    def test_push_with_variable_asks(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash("git push origin $BR", repo))

    def test_checkout_switch_create(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git checkout --force-create main", "git switch --force-create=main",
                    "git checkout -qB master"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        for cmd in ["git checkout -b trunk", "git switch -c trunk", "git checkout -B feat/b",
                    "git checkout main", "git switch main"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_fetch_refspecs(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git fetch origin +refs/heads/*:refs/remotes/origin/*",
                    "git fetch origin +x:refs/heads/main", "git fetch origin x:main"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "")
        for cmd in ["git fetch", "git fetch origin", "git fetch origin main",
                    "git fetch origin main:refs/remotes/origin/main", "git fetch --all"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_branch_rules(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git branch -m main", "git branch -M feat/a main", "git branch --delete main",
                    "git branch -c feat/a master", "git branch --force trunk HEAD"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        for cmd in ["git branch -m feat/b", "git branch -d feat/x", "git branch main2", "git branch",
                    "git branch -a"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_branch_rename_current_protected(self):
        repo = self.active_repo("main")
        self.assertDenied(self.bash("git branch -m develop", repo), "protected branch")

    def test_update_ref(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git update-ref refs/heads/main HEAD", repo), "protected branch")
        self.assertDenied(self.bash("git update-ref -d refs/heads/master", repo), "protected branch")
        self.assertIsNone(self.bash("git update-ref refs/heads/feat/b HEAD", repo))
        main = self.active_repo("main")
        self.assertDenied(self.bash("git update-ref HEAD HEAD~1", main), "protected branch")

    def test_unsafe_config_variants(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git config --global core.pager less", "git config -f .git/config core.editor vim",
                    "git config --file=.git/config include.path x", "git config extensions.worktreeConfig true",
                    "git config set core.fsmonitor x", "git config --add credential.helper x",
                    "git config --local --type bool core.fsmonitor true",
                    "git config --replace-all diff.foo.textconv cat",
                    "git --config-env core.sshCommand=VAR fetch",
                    "git -c Core.FSMonitor=x status",
                    "git config --rename-section evil filter.lfs", "git config -e"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "outside the sandbox")
        for cmd in ["git config --unset core.fsmonitor", "git config --get-regexp filter",
                    "git config --list", "git config -l", "git config core.fsmonitor",
                    "git config get core.fsmonitor", "git config --unset-all credential.helper",
                    "git -c user.name=x commit -m y"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_hookspath_variants(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git config --worktree core.hooksPath x", "git config --global core.hookspath x",
                    "git config set core.hooksPath x", "git -c core.hooksPath status"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "hooksPath")

    def test_remove_or_rename_protected_section_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git config --remove-section core", "git config --remove-section=core",
                    "git config remove-section core", "git config --local --remove-section CORE",
                    "git config --rename-section core x", "git config --rename-section=core x",
                    "git config rename-section core x", "git config rename-section Core x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "hooksPath")
        for cmd in ["git config --remove-section alias", "git config remove-section push",
                    "git config --rename-section remote.origin x",
                    "git config --remove-section=Remote.origin",
                    "git config rename-section filter.lfs x",
                    "git config --remove-section credential"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "section")
        for cmd in ["git config --remove-section user", "git config remove-section color",
                    "git config --rename-section user people",
                    "git config --remove-section=user"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_alias_via_dash_c_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git -c alias.ci=commit ci -m x", repo), "alias")

    def test_git_dir_and_work_tree_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git --git-dir=.git commit -m x", repo), "git-dir")
        self.assertDenied(self.bash("git --work-tree . status", repo), "git-dir")

    def test_git_env_override_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["GIT_DIR=x git commit -m y", "GIT_CONFIG_COUNT=1 git status",
                    "env GIT_SSH_COMMAND=sh git fetch", "export GIT_CONFIG_PARAMETERS=x",
                    "GIT_DIR=x echo $(date)"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "git environment")
        self.assertIsNone(self.bash("GIT_PAGER=cat git log", repo))

    def test_gh_rules(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("gh pr -R o/r merge 3", repo), "merge")
        self.assertIsNone(self.bash("gh pr view 3", repo))
        self.assertIsNone(self.bash("gh pr create --title merge", repo))

    def test_opaque_with_visible_violation_denies(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("echo $(date); git push origin main", repo), "push")


class BashGateSequenceTests(HarnessTestCase):
    """Fix round 1: segments are judged on the branch each earlier segment leaves checked out."""

    def test_checkout_then_mutate_protected_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git checkout main && git merge feat/a && git push",
                    "git switch main; git reset --hard feat/a; git push origin HEAD",
                    "git checkout main && git commit -m x",
                    "git symbolic-ref HEAD refs/heads/main && git commit -m x",
                    "git checkout -b main && git commit -m x",
                    "git switch -c trunk && git commit -m x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")

    def test_worktree_add_then_commit_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git worktree add ../w main && cd ../w && git commit -m x", repo),
                          "protected branch")
        self.assertDenied(self.bash("git worktree add ../main && cd ../main && git commit -m x", repo),
                          "protected branch")
        self.assertIsNone(self.bash("git worktree add -b feat/w ../w2 && cd ../w2 && git commit -m x",
                                    repo))

    def test_checkout_back_to_feature_allows(self):
        repo = self.active_repo("main")
        self.assertIsNone(self.bash("git checkout -b feat/z && git commit -m x && git push -u origin feat/z",
                                    repo))
        git(repo, "branch", "feat/y")
        self.assertIsNone(self.bash("git checkout feat/y && git commit -m x", repo))
        self.assertIsNone(self.bash("git checkout -- README.md && git status", repo))

    def test_unknown_head_asks(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git checkout - && git commit -m x", "git checkout v1.0 && git commit -m x",
                    "git checkout --detach && git merge x", "git checkout @{-1} && git reset --hard",
                    "git symbolic-ref HEAD $REF && git commit -m x", "gh pr checkout 3 && git commit -m x",
                    "git bisect start && git push", "git checkout README.md && git commit -m x",
                    "git switch - && git branch -m y"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, repo))

    def test_unknown_head_does_not_affect_non_branch_commands(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash("git checkout - && git status && git push origin feat/a", repo))

    def test_later_segment_in_missing_dir_asks(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash("git clone x ../new && cd ../new && git commit -m x", repo))
        self.assertAsk(self.bash(f"mkdir ../d && git -C {repo.parent / 'd'} commit -m x", repo))

    def test_rebase_target_branch(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git rebase feat/a main", repo), "protected branch")
        self.assertDenied(self.bash("git rebase --root main", repo), "protected branch")
        self.assertDenied(self.bash("git rebase origin/main main && git push", repo), "protected branch")
        self.assertIsNone(self.bash("git rebase main feat/a", repo))
        main = self.active_repo("main")
        git(main, "branch", "feat/b")
        self.assertIsNone(self.bash("git rebase main feat/b", main))

    def test_pull_rules(self):
        main = self.active_repo("main")
        self.assertDenied(self.bash("git pull origin feat/a", main), "protected branch")
        self.assertDenied(self.bash("git pull --rebase", main), "protected branch")
        self.assertDenied(self.bash("git pull --ff origin main", main), "protected branch")
        self.assertIsNone(self.bash("git pull --ff-only", main))
        self.assertIsNone(self.bash("git pull --ff-only origin main", main))
        feat = self.active_repo("feat/a")
        self.assertDenied(self.bash("git pull origin main:main", feat), "protected branch")
        self.assertDenied(self.bash("git pull origin +x:y", feat), "force")
        self.assertDenied(self.bash("git pull --no-verify origin main", feat), "no-verify")
        self.assertIsNone(self.bash("git pull origin main", feat))

    def test_worktree_add_force_create_protected_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git worktree add -B main ../w", repo), "protected branch")
        self.assertIsNone(self.bash("git worktree add -B feat/q ../w", repo))


class BashGatePushRedirectTests(HarnessTestCase):
    def test_push_redirect_keys_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git -c remote.origin.push=HEAD:refs/heads/main push origin",
                    "git config remote.origin.push HEAD:main", "git config push.default upstream",
                    "git config remote.origin.mirror true", "git config remote.origin.uploadpack x",
                    "git config remote.origin.receivepack x", "git config core.alternateRefsCommand x",
                    "git config core.worktree /tmp", "git -c push.default=upstream push"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "redirect pushes")

    def test_plain_push_with_redirect_config_denied(self):
        repo = self.active_repo("feat/a")
        git(repo, "config", "push.default", "upstream")
        self.assertDenied(self.bash("git push", repo), "push")
        self.assertDenied(self.bash("git push origin", repo), "push")
        self.assertIsNone(self.bash("git push origin feat/a", repo))
        other = self.active_repo("feat/b")
        git(other, "config", "remote.origin.push", "HEAD:refs/heads/main")
        self.assertDenied(self.bash("git push origin", other), "push")
        self.assertIsNone(self.bash("git push origin feat/b", other))
        self.assertIsNone(self.bash("git push upstream", other))

    def test_alias_writes_denied_everywhere(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git config alias.p 'push origin main'", repo), "alias")
        self.assertDenied(self.bash("git config --global alias.p '!sh'", repo), "alias")
        self.assertIsNone(self.bash("git config --get alias.p", repo))

    def test_unset_hookspath_denied(self):
        repo = self.active_repo("feat/a")
        self.assertDenied(self.bash("git config --unset core.hooksPath", repo), "hooksPath")
        self.assertDenied(self.bash("git config --unset-all core.hookspath", repo), "hooksPath")
        self.assertDenied(self.bash("git config unset core.hooksPath", repo), "hooksPath")

    def test_gh_root_options(self):
        repo = self.active_repo("feat/a")
        for cmd in ["gh -R o/r pr merge 3", "gh --repo o/r pr merge 3", "gh --repo=o/r pr merge"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "merge")


class BashGateFixRound2Tests(HarnessTestCase):
    def test_failed_branch_change_keeps_old_branch(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/e")
        for cmd in ["git switch feat/typo; git push origin HEAD",
                    "git switch feat/typo || git push origin HEAD",
                    "git checkout -b feat/e; git push origin HEAD",
                    "git switch -c feat/e; git reset --hard HEAD~1",
                    "git checkout feat/e\ngit commit -m x",
                    "git checkout feat/e & git commit -m x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")

    def test_switch_to_existing_feature_with_and_allowed(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/x")
        self.assertIsNone(self.bash("git switch feat/x && git commit -m y", repo))
        self.assertIsNone(self.bash("git checkout feat/x && git commit -m y", repo))
        self.assertAsk(self.bash("git switch feat/typo && git commit -m y", repo))

    def test_checkout_branch_with_trailing_dashdash(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git checkout main -- && git merge feat/a && git push",
                    "git checkout main -- && git commit -m x",
                    "git checkout main -- ; git reset --hard"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        self.assertIsNone(self.bash("git checkout main -- README.md && git commit -m x", repo))

    def test_existing_matching_or_mirror_config_denies_plain_push(self):
        repo = self.active_repo("feat/a")
        git(repo, "config", "push.default", "matching")
        self.assertDenied(self.bash("git push", repo), "push")
        other = self.active_repo("feat/b")
        git(other, "config", "remote.origin.mirror", "true")
        self.assertDenied(self.bash("git push origin", other), "push")
        self.assertIsNone(self.bash("git push origin feat/b", other))


class BashGateFixRound3Tests(HarnessTestCase):
    def test_and_chain_break_restores_old_branch(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/a")
        for cmd in ["git checkout -b feat/a && echo ok; git push origin HEAD",
                    "git checkout -b feat/a && true || git push origin HEAD",
                    "git switch -c feat/a && git add . ; git push -u origin HEAD"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        self.assertIsNone(self.bash("git checkout -b feat/n && git add . && git push -u origin HEAD", repo))

    def test_cd_extra_arguments_asks(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        # bash refuses the cd and stays on main, so the push is judged on main
        self.assertDenied(self.bash(f"cd {wt} extra ; git push origin HEAD", repo), "protected branch")
        self.assertAsk(self.bash(f"cd {wt} extra ; git status", repo))

    def test_failed_cd_into_file_does_not_move_cwd(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/repo")
        self.install_full_enforcement(wt)
        (wt / repo.name).mkdir()  # where a parser that "entered" README.md would land
        # bash: `cd README.md` fails and stays in wt, so `cd ../<main>` reaches the main
        # worktree, and the merge runs on main.
        cmd = f"cd README.md ; cd ../{repo.name} ; git merge feat/x"
        self.assertDenied(self.bash(cmd, wt), "protected branch")

    def test_perl_capital_e_asks(self):
        repo = self.active_repo("main")
        self.assertAsk(self.bash("perl -E 'system q(git push origin main)'", repo))

    def test_cd_chain_break_judges_old_cwd_too(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        for cmd in [f"cd {wt} ; git push origin HEAD", f"cd {wt} || git commit -m x",
                    f"cd {wt} && git add . ; git commit -m x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected branch")
        self.assertIsNone(self.bash(f"cd {wt} && git push origin HEAD", repo))
        self.assertIsNone(self.bash(f"cd {wt} && git add . && git commit -m x", repo))


class BashGateCommandGlobTests(HarnessTestCase):
    def test_glob_in_command_word_asks(self):
        repo = self.active_repo("feat/a")
        for cmd in ["g?t commit -m x", "/usr/bin/[g]it push origin main", "g* push origin main",
                    "gi[t] push origin main", "env g?t push origin main", "nohup [g]it push"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, repo))
        self.assertIsNone(self.bash("ls *.py", repo))


class BashGateOutsideRepoTests(HarnessTestCase):
    """Session cwd outside any repo: each git segment is judged in the repo it targets."""

    def _plain(self):
        d = self.tmp / "plain"
        d.mkdir(exist_ok=True)
        return d

    def test_dash_C_into_active_repo_judged(self):
        repo = self.active_repo("feat/a")
        cmd = (f"git -C {repo} checkout main && "
               f"git -C {repo} commit --allow-empty -m x")
        self.assertDenied(self.bash(cmd, self._plain()), "protected branch")

    def test_cd_into_active_repo_judged(self):
        repo = self.active_repo("feat/a")
        cmd = f"cd {repo} && git checkout main && git commit --allow-empty -m x"
        self.assertDenied(self.bash(cmd, self._plain()), "protected branch")

    def test_plain_command_allowed(self):
        self.assertIsNone(self.bash("ls", self._plain()))

    def test_inactive_target_has_no_rules(self):
        other = self.make_repo("main")
        self.assertIsNone(self.bash(f"git -C {other} commit -m x", self._plain()))
        self.assertIsNone(self.bash(f"cd {other} && git push origin main", self._plain()))

    def test_off_target_denied_with_off_message(self):
        repo = self.active_repo("feat/a")
        (repo / ".githooks/pre-commit").write_text("x")
        self.assertDenied(self.bash(f"git -C {repo} status", self._plain()), "harness init")
        self.assertIsNone(self.bash("ls", self._plain()))

    def test_on_target_feature_branch_allowed(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash(f"git -C {repo} commit -m x", self._plain()))
        self.assertDenied(self.bash(f"git -C {repo} push origin main", self._plain()),
                          "protected branch")

    def test_opacity_asks_near_enforced_repo_or_with_git_text(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash(f"cd {repo} && g?t commit -m x", self._plain()))
        self.assertAsk(self.bash('eval "git push origin main"', self._plain()))


class BashGateSendPackTests(HarnessTestCase):
    def test_send_pack_to_protected_denied(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git send-pack origin HEAD:main", "git send-pack origin refs/heads/main",
                    "git send-pack origin feat/a:refs/heads/main", "git send-pack --all origin",
                    "git send-pack --mirror origin", "git send-pack --force origin feat/a",
                    "git send-pack origin +feat/a:feat/a", "git send-pack origin :feat/old",
                    "git -C . send-pack origin HEAD:master"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "")

    def test_send_pack_to_feature_allowed(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash("git send-pack origin HEAD:feat/x", repo))
        self.assertIsNone(self.bash("git send-pack origin feat/a", repo))

    def test_send_pack_from_protected_head_denied(self):
        repo = self.active_repo("main")
        self.assertDenied(self.bash("git send-pack origin HEAD", repo), "protected branch")

    def test_send_pack_undetermined_refs_ask(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git send-pack origin", "git send-pack --stdin origin",
                    "git send-pack origin $REF"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, repo))


class BashGateRound2Tests(HarnessTestCase):
    def _plain(self):
        d = self.tmp / "plain"
        d.mkdir(exist_ok=True)
        return d

    def test_glob_after_runner_option_value_asks(self):
        repo = self.active_repo("feat/a")
        for cmd in ["timeout -s KILL 5 g?t push origin main", "stdbuf -o L g?t push origin main"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, repo))

    def test_repo_redirects_denied_outside_repo(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/x")
        for cmd in [f"git --git-dir={repo}/.git --work-tree={repo} merge feat/x",
                    f"git --git-dir {repo}/.git push origin main",
                    f"GIT_DIR={repo}/.git GIT_WORK_TREE={repo} git merge feat/x",
                    f"export GIT_DIR={repo}/.git; git merge feat/x"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, self._plain()), "")
        self.assertIsNone(self.bash("git status", self._plain()))

    def test_array_assignment_prefix_does_not_hide_git(self):
        repo = self.active_repo("main")
        wt = self.add_worktree(repo, "feat/w")
        self.install_full_enforcement(wt)
        git(repo, "branch", "feat/x")
        self.assertDenied(self.bash("a[0]=x git push origin main", wt), "protected branch")
        self.assertDenied(self.bash(f"a[0]=x git -C ../{repo.name} merge feat/x", wt),
                          "protected branch")
        self.assertDenied(self.bash(f"a[0]=x git -C {repo} merge feat/x", self._plain()),
                          "protected branch")

    def test_glob_in_git_arguments(self):
        repo = self.active_repo("feat/a")
        for cmd in ["git push origin ma?n", "git push origin [m]ain",
                    "git send-pack origin HEAD:ma?n", "git push origin HEAD:refs/heads/ma*",
                    "git push origin feat/a:refs/*/main", "git fetch origin feat/a:ma?n",
                    "git branch -f [m]aster HEAD", "git checkout -B ma?n",
                    "git tag -f ma?n", "git push origin HEAD:M?in"]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.bash(cmd, repo), "protected")
        for cmd in ["git p?sh origin main", "git push origin fe?t/b", "git checkout fe?t/b",
                    "git merge feat/*"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, repo))
        for cmd in ["git add *.py", "git rm src/*.py", "git diff *.py", "git checkout -- *.py",
                    "git push origin 'feat/a'", "git tag v1.?"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, repo))

    def test_opaque_git_text_asks_outside_repo(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/x")
        self.assertAsk(self.bash(f"eval 'git -C {repo} merge feat/x'", self._plain()))
        self.assertAsk(self.bash("echo commit | xargs git", self._plain()))
        self.assertIsNone(self.bash("echo $(date)", self._plain()))

    def test_always_ask_outside_repo_asks_whatever_the_text(self):
        repo = self.active_repo("main")
        self.assertAsk(self.bash(f"/usr/bin/[g]it -C {repo} push origin main", self._plain()))
        self.assertAsk(self.bash("g?t push origin main", self._plain()))
        self.assertAsk(self.bash("sudo apt-get install -y jq", self._plain()))
        self.assertIsNone(self.bash("ls *.txt", self._plain()))

    def test_privilege_wrapped_git_asks_outside_repo(self):
        repo = self.active_repo("main")
        git(repo, "branch", "feat/x")
        for cmd in [f"sudo g?t -C {repo} push origin main",
                    f"doas /usr/bin/[g]it -C {repo} push origin main",
                    f"sudo -- [g]it -C {repo} merge feat/x",
                    f"sudo env g?t -C {repo} merge feat/x",
                    f"su -c 'g?t -C {repo} merge feat/x'",
                    "sudo apt-get install -y jq"]:
            with self.subTest(cmd=cmd):
                self.assertAsk(self.bash(cmd, self._plain()))

    def test_fetch_glob_refspec_checks_destination_only(self):
        repo = self.active_repo("feat/a")
        self.assertIsNone(self.bash("git fetch origin refs/heads/*:refs/remotes/origin/*", repo))
        self.assertIsNone(self.bash("git pull --ff-only origin refs/heads/*:refs/remotes/origin/*",
                                    repo))
        self.assertDenied(self.bash("git fetch origin refs/heads/*:refs/heads/ma?n", repo),
                          "protected")
        self.assertDenied(self.bash("git pull origin refs/heads/*:refs/heads/ma?n", repo),
                          "protected")

    def test_fetch_glob_without_colon_asks(self):
        repo = self.active_repo("feat/a")
        self.assertAsk(self.bash("git fetch origin HEA*", repo))  # `*` can match `HEAD:master`
        self.assertAsk(self.bash("git pull origin x*", repo))
        self.assertAsk(self.bash("git fetch origin ma?n", repo))
        self.assertIsNone(self.bash("git fetch origin refs/heads/*:refs/remotes/origin/*", repo))
