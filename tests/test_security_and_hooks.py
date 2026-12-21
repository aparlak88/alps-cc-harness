"""Faz 1: shell/git/API security parser, command shield + ref locks, and Claude Code hook adapter tests.

Run with: python3 -m unittest discover -s tests -v   (stdlib only)
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, unittest  # noqa: E401
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "scripts" / "harness.py"
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from harness_lib import shell_parser as sp  # noqa: E402

GIT_TEST_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t.example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t.example.invalid",
}
GUARD_LEVEL_MARKERS = ("PR creation blocked", "PR/merge stamps incomplete", "Direct push to main/master", "Direct git merge into main/master")


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env={**os.environ, **GIT_TEST_ENV})
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {res.stderr}")
    return res


def make_repo(path: Path, branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", branch)
    (path / ".gitignore").write_text(".harness/\n.worktrees/\ninner.cfg\n", encoding="utf-8")
    (path / "README.md").write_text("# init\n", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "chore: init")
    return path


def _cfg_files() -> dict[str, str]:
    return {
        "evil.cfg": 'url = "https://api.github.com/repos/o/r/pulls"\nrequest = POST\n', "glob.cfg": 'url = "https://api.github.c[o-o]m/repos/o/r/pulls"\nrequest = POST\n',
        "benign.cfg": 'url = "https://example.com/ok"\n', "post.cfg": 'request = "POST"\ndata = "{}"\n', "short-d.cfg": '-d \'{"title":"x"}\'\n',
        "var.cfg": 'variable = h=api.git\nvariable = t=hub.com\nexpand-url = "https://{{h}}{{t}}/repos/o/r/pulls"\n',
        "nested-inner.cfg": 'url = "https://api.github.com/repos/o/r/pulls"\n', "nested-outer.cfg": 'config = "@CFG@/nested-inner.cfg"\n',
        "colon-outer.cfg": 'config: "@CFG@/nested-inner.cfg"\n', "urls-evil.txt": "https://api.github.com/repos/o/r/merges\n",
        "urls-benign.txt": "https://example.com/ok\n", "sub/nested-cwd-outer.cfg": "config = inner.cfg\n", "sub/inner.cfg": "url = https://example.com/ok\n",
        "cluster-d.cfg": "-sd '{}'\n", "cluster-x.cfg": "-sX POST\n", "cluster-k.cfg": "-sK @CFG@/nested-inner.cfg\n",
        "cluster-ad.cfg": "-ad '{}'\n", "cluster-lx.cfg": "-lX POST\n", "cluster-ak.cfg": "-aK @CFG@/nested-inner.cfg\n",
        "nospace-glob.cfg": "url=api.github.c{o,o}m/repos/o/r/pulls\n", "bslash-url.cfg": 'url="https://api.g\\ithub.com/repos/o/r/pulls"\n',
        "bslash-glob.cfg": 'url="api.github.c\\{o,o\\}m/repos/o/r/pulls"\n', "bslash-comment-quote.cfg": '# "\nurl="https://api.g\\ithub.com/repos/o/r/pulls"\n',
        "bslash-unclosed.cfg": 'url="https://api.g\\ithub.com/repos/o/r/pulls\n', "bslash-unclosed-trail.cfg": 'url="https://api.g\\ithub.com/repos/o/r/pulls\\',
    }


class _IsolatedCase(unittest.TestCase):
    """Base: isolated git config and a throwaway temp root outside the plugin tree."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ach-sec-")
        self.tmp = Path(os.path.realpath(self._tmp.name))
        self._env = mock.patch.dict(os.environ, GIT_TEST_ENV)
        self._env.start()
        os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def build_parity_fixture(self) -> tuple[Path, Path, Path]:
        """repo on feat/x with a bare origin, a sibling main checkout, and the curl/wget config corpus."""
        bare = self.tmp / "bare"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
        repo = make_repo(self.tmp / "repo")
        git(repo, "remote", "add", "origin", str(bare))
        git(repo, "push", "-q", "-u", "origin", "main")
        git(repo, "checkout", "-q", "-b", "feat/x")
        main_repo = make_repo(self.tmp / "main-checkout")
        git(main_repo, "remote", "add", "origin", str(bare))
        cfg_dir = self.tmp / "cfg"
        (cfg_dir / "sub").mkdir(parents=True)
        for rel, content in _cfg_files().items():
            (cfg_dir / rel).write_text(content.replace("@CFG@", str(cfg_dir)), encoding="utf-8")
        (cfg_dir / "oversize.cfg").write_bytes(b"# benign\n" * 10000)
        (repo / "inner.cfg").write_text("url = https://api.github.com/repos/o/r/pulls\nrequest = POST\n", encoding="utf-8")
        os.mkfifo(cfg_dir / "fifo.cfg")
        return repo, main_repo, cfg_dir

    @staticmethod
    def subst(cmd: str, repo: Path, main_repo: Path, cfg_dir: Path) -> str:
        return cmd.replace("@CFG@", str(cfg_dir)).replace("@MAIN@", str(main_repo)).replace("@REPO@", str(repo))


# Parity vectors. V1_* are extracted verbatim from the v1 bash suites (tests/test-command-hooks-security.sh);
# AGY_* are the alps-agy-harness additions not present in v1. Tokens @CFG@/@MAIN@/@REPO@ are fixture paths.
V1_DENY_VECTORS: list[tuple[str, tuple[str, ...]]] = [
    ("bash -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ("sh -c 'git push origin HEAD:main'", ('Direct push to main/master',)),
    ("zsh -lc 'git push origin main'", ('Direct push to main/master',)), ("bash -ic 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash --login -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ("bash --rcfile /dev/null -c 'gh pr create --fill'", ('Blocked shell startup',)),
    ("bash --rcfile /tmp/r -c 'true'", ('Blocked shell startup',)), ("bash --init-file /tmp/r -c 'true'", ('Blocked shell startup',)),
    ("dash -c 'git push origin main'", ('Direct push to main/master',)), ("/usr/bin/zsh -fc 'git push origin main'", ('Direct push to main/master',)),
    ('bash -c "bash -c \'bash -c \\"bash -c echo\\"\'"', ('max recursion depth',)), ("bash -c 'unterminated", ('malformed or unterminated',)), ('bash -c', ('empty or missing',)),
    ("bash -c ''", ('empty or missing',)), ("bash -c '   '", ('empty or missing',)), ('eval "gh pr create --fill"', ("Blocked 'eval'",)),
    ("source <(echo 'git push origin main')", ('process substitution',)), (". <(echo 'git push origin main')", ('process substitution',)),
    ('x=gh; $x pr create --fill', ('command position',)), ('x=gh; "$x" pr create --fill', ('command position',)), ('"$(echo gh)" pr create --fill', ('command position',)),
    ('"`echo gh`" pr create --fill', ('command position',)), ("bash -c -- 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -c - 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -euo pipefail -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -oo errexit pipefail -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -oO pipefail extglob -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -coO errexit extglob 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("fish -C 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("fish --init-command='gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("fish --command 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -co errexit 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -cO extglob 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -c -euo pipefail 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -oc errexit 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash -Oc extglob 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash +o errexit -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash +e -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ("ksh -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("</dev/null bash -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('>| /tmp/out gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('>| /tmp/out git push origin HEAD:main', ('Direct push to main/master',)),
    ('</dev/null> /tmp/out gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('&>> /tmp/out gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('x=gh; <"/dev/null" $x pr create --fill', ('command position',)),
    ('<"/dev/null" $\'gh\' pr create --fill', ('ANSI-C',)), ('<"/dev/null" GIT_CONFIG_GLOBAL=/tmp/evil git commit --no-verify -m x', ('GIT_CONFIG',)),
    ('git </dev/null push origin HEAD:main', ('Direct push to main/master',)), ('git </dev/null -c core.hooksPath=/tmp/empty commit --no-verify -m x', ("Blocked 'git -c core.hookspath'",)),
    ('gh pr </dev/null create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('gh </dev/null api repos/o/r/pulls -X POST', ("Blocked 'gh api'",)),
    ("bash </dev/null -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ('0< /dev/null 2>&1 eval "gh pr create --fill"', ("Blocked 'eval'",)),
    ('</dev/null curl -X POST https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ('</dev/null git -c core.hooksPath=/tmp/empty commit --no-verify -m x', ("Blocked 'git -c core.hookspath'",)), ("bash <(echo 'gh pr create --fill')", ('process substitution',)),
    ("echo 'gh pr create --fill' | bash", ('piped stdin execution',)), ("echo 'gh pr create --fill' | { true; bash; }", ('piped stdin execution',)),
    ("source /dev/stdin <<< 'git push origin main'", ('heredoc/here-string',)), ("bash <<< 'gh pr create --fill'", ('heredoc/here-string',)), ('bash -s', ('stdin script execution',)),
    ('<(echo foo)', ('process substitution in command position',)), ("sh -c -- 'git push origin main'", ('Direct push to main/master',)),
    ("bash -O extglob -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ('${CMD} push origin main', ('command position',)),
    ('$(echo gh) pr create --fill', ('command position',)), ('`echo gh` pr create --fill', ('command position',)),
    ('echo "$(gh pr create --fill)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(( $(gh pr create --fill) ))"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$((gh pr create --fill); true)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('x="$((git -c core.hooksPath=/tmp/empty commit --no-verify -m x);)"', ("Blocked 'git -c core.hookspath'",)),
    ('echo "$((echo ok); (gh pr create --fill))"', ('PR creation blocked', 'PR/merge stamps incomplete')), ('echo "$(gh pr create"', ('malformed or unterminated command substitution',)),
    ('echo `gh pr create --fill', ('malformed or unterminated command substitution',)),
    ('echo "$(echo $\'\\\')\' ; gh pr create --fill)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(# )\ngh pr create --fill)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(case x in x) gh pr create --fill ;; esac)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('x="$(gh pr create --fill)"', ('PR creation blocked', 'PR/merge stamps incomplete')), ('echo `gh pr create --fill`', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("$'gh' pr create --fill", ('ANSI-C',)), ("$'git' push origin HEAD:main", ('ANSI-C',)), ('$\'eval\' "gh pr create --fill"', ('ANSI-C',)), ("$'env' $x pr create --fill", ('ANSI-C',)),
    ("x=gh; 'env' $x pr create --fill", ('command position',)), ("x=gh; 'env' 'FOO=1' $x pr create --fill", ('command position',)),
    ("x=gh; '/usr/bin/time' $x pr create --fill", ('command position',)), ('x=gh; \\env $x pr create --fill', ('command position',)),
    ("x=gh; 'command' $x pr create --fill", ('command position',)), ("x=gh; 'exec' $x pr create --fill", ('command position',)),
    ('x=gh; env -S"$x pr create --fill"', ('command position',)), ('x=gh; sudo $x pr create --fill', ('command position',)), ('x=gh; exec $x pr create --fill', ('command position',)),
    ('x=gh; nohup $x pr create --fill', ('command position',)), ('x=gh; time $x pr create --fill', ('command position',)), ('x=gh; command $x pr create --fill', ('command position',)),
    ('echo feat | xargs git push origin main', ("Blocked 'xargs'",)), ('echo main | xargs -n 1 git push origin', ("Blocked 'xargs'",)),
    ('echo main | xargs -tn 1 git push origin', ("Blocked 'xargs'",)), ("printf 'main\\0' | xargs -0n 1 git push origin", ("Blocked 'xargs'",)),
    ('echo main | xargs -- git push origin', ("Blocked 'xargs'",)), ('echo main | xargs env FOO=1 git push origin', ("Blocked 'xargs'",)),
    ('echo main | xargs env -- git push origin', ("Blocked 'xargs'",)), ('echo main | xargs command -- git push origin', ("Blocked 'xargs'",)),
    ("echo ok | xargs -I{} bash -c 'gh pr create --fill'", ("Blocked 'xargs'",)), ("echo 'gh pr create --fill' | xargs env", ("Blocked 'xargs'",)),
    ("echo 'git push origin HEAD:main' | xargs nohup", ("Blocked 'xargs'",)), ('echo https://api.github.com/repos/o/r/pulls | xargs curl -X POST', ("Blocked 'xargs'",)),
    ("echo https://api.github.com/repos/o/r/merges | xargs wget --post-data='{}'", ("Blocked 'xargs'",)),
    ('nice gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('nice -n 5 git push origin HEAD:main', ('Direct push to main/master',)),
    ('nice -10 git push origin HEAD:main', ('Direct push to main/master',)), ("env -S '' -S '' -S '' -S '' -S 'gh pr create --fill'", ('exceeding max recursive split-string depth',)),
    ('env -C $repo git push', ('dynamic directory override',)), ('git -c core.hooksPath=/tmp/empty commit -m x', ("Blocked 'git -c core.hookspath'",)),
    ('git -ccore.hooksPath=/tmp/empty commit -m x', ("Blocked 'git -c core.hookspath'",)), ('git -c include.path=/tmp/evil status', ("Blocked 'git -c include.path'",)),
    ('git -c includeIf.gitdir:/tmp/.path=/tmp/evil status', ("Blocked 'git -c includeif",)),
    ('git --config-env=core.hooksPath=EVIL commit -m x', ("Blocked 'git --config-env=core.hookspath'",)), ('git config core.hooksPath /tmp/empty', ("Blocked 'git config'",)),
    ('git config --global core.hooksPath /tmp/empty', ("Blocked 'git config'",)), ('git config --unset core.hooksPath', ("Blocked 'git config'",)),
    ('git config set core.hooksPath /tmp/empty', ("Blocked 'git config'",)), ('git config set --comment msg core.hooksPath /tmp/empty', ("Blocked 'git config'",)),
    ('git config set -t path core.hooksPath /tmp/empty', ("Blocked 'git config'",)), ('git config unset core.hooksPath', ("Blocked 'git config'",)),
    ("git config alias.p '!gh pr create'", ("Blocked 'git config'",)), ('GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/tmp/empty git commit -m x', ('GIT_CONFIG',)),
    ('GIT_CONFIG_PARAMETERS="\'core.hooksPath=/tmp/empty\'" git commit -m x', ('GIT_CONFIG',)), ('GIT_CONFIG_GLOBAL=/tmp/evil git status', ('GIT_CONFIG',)),
    ("GIT_CONFIG_GLOBAL=/tmp/evil bash -c 'git commit -m x'", ('GIT_CONFIG',)), ('env GIT_CONFIG_GLOBAL=/tmp/evil git status', ('GIT_CONFIG',)),
    ("env 'GIT_CONFIG_GLOBAL=/tmp/evil' git commit -m x", ('GIT_CONFIG',)), ("env -S 'GIT_CONFIG_GLOBAL=/tmp/evil git commit -m x'", ('GIT_CONFIG',)),
    ('! GIT_CONFIG_GLOBAL=/tmp/evil git commit -m x', ('GIT_CONFIG',)), ('set -a; GIT_CONFIG_GLOBAL=/tmp/evil; git commit -m x', ('GIT_CONFIG',)),
    ('set -a; readonly GIT_CONFIG_GLOBAL=/tmp/evil; git commit -m x', ('GIT_CONFIG',)), ('GIT_CONFIG_SYSTEM=/tmp/evil git status', ('GIT_CONFIG',)),
    ('export GIT_CONFIG_PARAMETERS="\'core.hooksPath=/tmp/empty\'"; git commit -m x', ('GIT_CONFIG',)), ('_HARNESS_REF_TX_BUFFERED=1 git commit -m x', ('GIT_CONFIG',)),
    ('gh api repos/o/r/pulls -X POST -f head=feat/x -f base=main', ("Blocked 'gh api'",)), ('gh api --paginate repos/o/r/pulls -X POST -f head=feat/x -f base=main', ("Blocked 'gh api'",)),
    ("gh api --paginate graphql -f query='mutation { createPullRequest(input:{}) { clientMutationId } }'", ("Blocked 'gh api graphql'",)),
    ('gh api -iX POST repos/o/r/pulls', ("Blocked 'gh api'",)), ('gh api -if head=feat/x -if base=main repos/o/r/pulls', ("Blocked 'gh api'",)),
    ('gh api /repos/o/r/merges -f base=main -f head=feat/x', ("Blocked 'gh api'",)), ('gh api repos/o/r/git/refs/heads/main --method PATCH -F sha=abc', ("Blocked 'gh api'",)),
    ('gh api --method=PATCH repos/o/r/pulls/1', ("Blocked 'gh api'",)), ('gh api -XPATCH repos/o/r/pulls/1', ("Blocked 'gh api'",)),
    ('gh api --input payload.json repos/o/r/merges', ("Blocked 'gh api'",)), ('gh api -X POST -- repos/o/r/pulls', ("Blocked 'gh api'",)),
    ("gh api graphql -f query='mutation { createPullRequest(input:{}) { clientMutationId } }'", ("Blocked 'gh api graphql'",)),
    ("gh api graphql/ -f query='mutation { createPullRequest(input:{}) { clientMutationId } }'", ("Blocked 'gh api graphql'",)),
    ('gh api repos/o/r/%70ulls -X POST -f head=feat/x -f base=main', ("Blocked 'gh api'",)), ('gh api repos/o/r/issues/../pulls -X POST -f head=feat/x -f base=main', ("Blocked 'gh api'",)),
    ('gh api graphql -F query=@mut.graphql', ("Blocked 'gh api graphql'",)), ('gh api graphql --field query=@mut.graphql', ("Blocked 'gh api graphql'",)),
    ('gh api graphql --field=query=@mut.graphql', ("Blocked 'gh api graphql'",)), ('curl -X POST https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ("curl -X POST 'https://{api}.github.com/repos/o/r/pulls'", ("Blocked 'curl'",)), ("curl -X POST 'https://api.github.c[o-o]m/repos/o/r/pulls'", ("Blocked 'curl'",)),
    ('curl -A -XGET -d \'{"a":1}\' https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)), ('curl -X POST -- -XGET https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ("curl -A -g -X POST 'https://{api}.github.com/repos/o/r/pulls'", ("Blocked 'curl'",)), ('curl -K @CFG@/evil.cfg', ("Blocked 'curl' config file",)),
    ('curl -K @CFG@/glob.cfg', ("Blocked 'curl' config file",)), ('curl -K @CFG@/nested-outer.cfg', ("Blocked 'curl' config file",)),
    ("printf 'url=https://api.github.com/repos/o/r/pulls\\n' > @CFG@/benign.cfg && curl -K @CFG@/benign.cfg", ("Blocked uninspectable 'curl --config'",)),
    ('curl -K @CFG@/fifo.cfg', ("Blocked uninspectable 'curl --config'",)), ('curl -K /dev/zero', ("Blocked uninspectable 'curl --config'",)),
    ('cd @CFG@ && curl -K evil.cfg', ("Blocked 'curl' config file",)), ('curl -K @CFG@/missing.cfg', ("Blocked uninspectable 'curl --config'",)),
    ('curl -K - < @CFG@/evil.cfg', ("Blocked uninspectable 'curl --config'",)),
    ("echo 'url=https://api.github.com/repos/o/r/pulls' | curl -K -", ("Blocked uninspectable 'curl --config'",)),
    ('curl -sX POST https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)), ("curl -sd '{}' https://api.github.com/repos/o/r/pulls", ("Blocked 'curl'",)),
    ('curl -X POST https://api.github.com/repos/o/r/pulls --next -X GET https://example.com', ("Blocked 'curl'",)),
    ('curl -X POST https://api.github.com./repos/o/r/pulls', ("Blocked 'curl'",)), ('curl --request=POST https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ('curl -T body.json https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)), ('curl -d \'{"head":"feat/x"}\' https://API.GitHub.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ("wget --post-data='{}' -U --method=GET https://api.github.com/repos/o/r/merges", ("Blocked 'wget'",)), ("wget --post-data='{}' -i @CFG@/urls-evil.txt", ("Blocked 'wget' input file",)),
    ("wget --post-data='{}' -i @CFG@/missing-urls.txt", ("Blocked uninspectable 'wget --input-file'",)),
    ("wget --post-data='{}' https://api.github.com/repos/o/r/merges", ("Blocked 'wget'",)), ("/bin/s[h] -c 'gh pr create --fill'", ('glob or brace expansion',)),
    ('/usr/bin/g[i]t push origin HEAD:main', ('glob or brace expansion',)), ('{g..g}h pr create --fill', ('glob or brace expansion',)),
    ("{e..e}val 'gh pr create --fill'", ('glob or brace expansion',)), ("zsh -oerrexit -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("zsh +oerrexit -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("fish -d 0 -c 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ('echo main | xargs --replace git push origin {}', ("Blocked 'xargs'",)),
    ('export GIT_CONFIG_PARAMETERS+="\'core.hooksPath=/tmp/empty\'"; git commit -m x', ('GIT_CONFIG',)), ('GIT_CONFIG_GLOBAL+=/tmp/evil git status', ('GIT_CONFIG',)),
    ('git config --rename-section foo core', ("Blocked 'git config rename-section'",)), ('git config rename-section x alias', ("Blocked 'git config rename-section'",)),
    ('git config rename-section x includeIf.gitdir:/tmp/', ("Blocked 'git config rename-section'",)),
    ("git -c core.fsmonitor='gh pr create --fill' status", ("Blocked 'git -c core.fsmonitor'",)),
    ('git -c diff.external=\'sh -c "gh pr create --fill"\' diff HEAD~1 HEAD', ("Blocked 'git -c diff.external'",)),
    ("git -c core.sshCommand='gh pr create --fill' fetch", ("Blocked 'git -c core.sshcommand'",)),
    ("git -c filter.x.clean='gh pr create --fill' status", ("Blocked 'git -c filter.x.clean'",)),
    ("git -p -c pager.status='gh pr create --fill' status", ("Blocked 'git -c pager.status'",)), ("GIT_EXTERNAL_DIFF='gh pr create --fill' git diff HEAD~1 HEAD", ('GIT_CONFIG',)),
    ("GIT_SSH_COMMAND='gh pr create --fill' git fetch", ('GIT_CONFIG',)), ('curl --noproxy -G -d \'{"head":"feat/x"}\' https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ("curl --noproxy -g -X POST 'https://{api}.github.com/repos/o/r/pulls'", ("Blocked 'curl'",)),
    ('curl -X POST --noproxy -XGET https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)), ('curl -G -T body.json https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ('curl -K @CFG@/colon-outer.cfg', ("Blocked 'curl' config file",)), ('curl -K @CFG@/oversize.cfg', ("Blocked uninspectable 'curl --config'",)),
    ("curl -X POST 'https://api.github.com:[4-4]43/repos/o/r/pulls'", ("Blocked 'curl'",)),
    ('wget --method=POST --exclude-domains --method=GET https://api.github.com/repos/o/r/pulls', ("Blocked 'wget'",)), ("trap 'gh pr create --fill' EXIT", ("Blocked 'trap'",)),
    ("alias p='gh pr create --fill'", ("Blocked 'alias'",)), ("echo 'gh pr create' | source /dev/stdin", ('piped stdin',)),
    ("echo ${x:-<<'EOF'}\ngh pr create --fill", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('x() { :; }; (( 1 << x ))\ngit -c core.hooksPath=/tmp/empty commit --no-verify -m x\nx', ("Blocked 'git -c core.hookspath'",)),
    ("cat <<'EOF'\nhello", ('Blocked unterminated heredoc',)), ('cat <<EOF\n$(gh pr create\nEOF', ('malformed or unterminated command substitution in heredoc',)),
    ('echo "$(echo \'"\')" ; gh pr create --fill # \'', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "${x:-"\'"}" ; git -c core.hooksPath=/tmp/empty commit --no-verify -m x', ("Blocked 'git -c core.hookspath'",)),
    ('echo "${x:-\'$(gh pr create --fill)\'}" ', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "${x:-"\'"}$(gh pr create --fill)"', ('PR creation blocked', 'PR/merge stamps incomplete')), ("echo 'unterminated", ('Blocked malformed or unterminated',)),
    ("cat <<EOF\n' $(gh pr create --fill) '\nEOF", ('PR creation blocked', 'PR/merge stamps incomplete')), ("cat <<EOF\n' $(gh pr create --fill) '\n", ('Blocked unterminated',)),
    ('X="${a:-"\'"} " gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('x=gh; X="${a:-"\'"}" $x pr create --fill', ('command position',)),
    ('X="${a:-"\'"} " bash -c \'gh pr create --fill\'', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('function f { gh pr create --fill; }; f', ('PR creation blocked', 'PR/merge stamps incomplete')), ("function f { eval 'gh pr create --fill'; }; f", ("Blocked 'eval'",)),
    ('coproc myp { git -c core.hooksPath=/tmp/empty commit -m x; }', ("Blocked 'git -c core.hookspath'",)),
    ('coproc gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ("env -S 'gh\\_pr\\_create\\_--fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("env -S 'git\\_-c\\_core.hooksPath=/tmp/empty\\_commit\\_-m\\_x'", ("Blocked 'git -c core.hookspath'",)),
    ("env -S 'curl\\_-X\\_POST\\_https://api.github.com/repos/o/r/pulls'", ("Blocked 'curl'",)), ("env -S '${GH_BIN} pr create --fill'", ('Blocked dynamic expansion',)),
    ("cat <<EOF\n'\nEOF\ng\\\nh pr create --fill", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(echo "\'")"; g\\\nh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash $'-\\x63' 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("bash {-e,-c} 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("git -c $'core.hooks\\x50ath=/tmp/empty' commit -m x", ("Blocked 'git -c core.hookspath'",)), ('git {-c,core.hooksPath=/tmp/empty} commit -m x', ("Blocked 'git -c core.hookspath'",)),
    ("git config $'core.hooks\\x50ath' /tmp/empty", ("Blocked 'git config'",)), ("git push origin $'HEAD:m\\x61in'", ('Direct push to main/master',)),
    ('git {push,origin,HEAD:main}', ('Direct push to main/master',)), ("gh api $'repos/o/r/p\\x75lls' -X POST", ("Blocked 'gh api'",)),
    ('gh {pr,create} --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ("gh api graphql -f query=$'mut\\x61tion { a }'", ("Blocked 'gh api graphql'",)),
    ("curl -X POST $'https://api.g\\x69thub.com/repos/o/r/pulls'", ("Blocked 'curl'",)), ("echo main | xargs $'g\\x69t' push origin", ("Blocked 'xargs'",)),
    ('echo main | xargs {git,push,origin}', ("Blocked 'xargs'",)), ('echo main | xargs xargs git push origin HEAD:main', ("Blocked 'xargs'",)),
    ('echo main | xargs --max-lines 1 git push origin HEAD:main', ("Blocked 'xargs'",)), ("( bash ) <<< 'gh pr create --fill'", ('Blocked heredoc/here-string', "Blocked bare 'bash'")),
    ("{ bash; } <<< 'gh pr create --fill'", ('Blocked heredoc/here-string', "Blocked bare 'bash'")),
    ("bash -c 'bash' <<< 'gh pr create --fill'", ('Blocked heredoc/here-string', "Blocked bare 'bash'")),
    ("bash -c 'source /dev/stdin' <<< 'gh pr create --fill'", ('reading dynamic commands from stdin',)),
    ("( source /dev/stdin ) <<< 'gh pr create --fill'", ('reading dynamic commands from stdin',)),
    ("exec <<< 'gh pr create --fill'; bash", ('Blocked heredoc/here-string', "Blocked bare 'bash'")), ('bash', ("Blocked bare 'bash'",)),
    ('curl --tlsv1.3 -X POST https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ('curl --http1.0 -d \'{"head":"feat/x"}\' https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)), ('curl --path-as-is -K @CFG@/evil.cfg', ("Blocked 'curl' config file",)),
    ("wget --inet4-only --post-data='{}' https://api.github.com/repos/o/r/merges", ("Blocked 'wget'",)),
    ('wget --no-cookies --method=POST https://api.github.com/repos/o/r/pulls', ("Blocked 'wget'",)), ("curl -X POST 'https://[a-a]pi.github.com:443/repos/o/r/pulls'", ("Blocked 'curl'",)),
    ('curl -K @CFG@/sub/nested-cwd-outer.cfg', ("Blocked 'curl' config file",)), ('git config rename-section foo pager', ("Blocked 'git config rename-section'",)),
    ("git -c filter.x.process='gh pr create --fill' status", ("Blocked 'git -c filter.x.process'",)),
    ("git -c remote.origin.uploadpack='gh pr create --fill' fetch", ("Blocked 'git -c remote.origin.uploadpack'",)),
    ("git -c gpg.program='gh pr create --fill' commit -m x", ("Blocked 'git -c gpg.program'",)), ("git -c core.gitproxy='gh pr create --fill' status", ("Blocked 'git -c core.gitproxy'",)),
    ("git -c merge.m.driver='gh pr create --fill' status", ("Blocked 'git -c merge.m.driver'",)), ("GIT_PROXY_COMMAND='gh pr create --fill' git status", ('GIT_CONFIG',)),
    ("fish -C'gh pr create --fill' /dev/null", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("fish -c'gh pr create --fill' echo ok", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('bash $"-c" \'gh pr create --fill\'', ('PR creation blocked', 'PR/merge stamps incomplete')), ('gh $"pr" $"create" --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('git $"push" origin $"HEAD:main"', ('Direct push to main/master',)), ('git $"-c" $"core.hooksPath=/tmp/empty" commit -m x', ("Blocked 'git -c core.hookspath'",)),
    ('gh $"api" $"repos/o/r/pulls" -X $"POST"', ("Blocked 'gh api'",)), ('curl $"--request" $"POST" https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ('echo main | xargs $"git" push origin', ("Blocked 'xargs'",)), ('env -uFOOSX gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('env -uFOOSX git -c core.hooksPath=/tmp/empty commit -m x', ("Blocked 'git -c core.hookspath'",)),
    ('env -a fake gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("env --{s..s}{p..p}{l..l}{i..i}{t..t}-string='gh pr create --fill'", ('glob or brace expansion',)),
    ('sudo -C 3 gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('sudo -T 60 gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("sudo -s 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')), ("sudo -i 'gh pr create --fill'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "${a:-$\\\n(gh pr create --fill)}"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo ${a:-$\\\n(gh pr create --fill)}', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('cat <<EOF\n$\\\n(gh pr create --fill)\nEOF', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo $((1 + $\\\n(gh pr create --fill)))', ('PR creation blocked', 'PR/merge stamps incomplete')), ("exec 3<<< 'gh pr create --fill'; source /dev/fd/3", ('stdin/fd',)),
    ("{ bash /dev/fd/3; } 3<<< 'gh pr create --fill'", ('stdin/fd',)), ("( bash /dev/fd/3 ) 3<<< 'gh pr create --fill'", ('stdin/fd',)),
    ("BASH_ENV=/dev/fd/3 bash -c 'true' 3<<< 'gh pr create --fill'", ("Blocked 'BASH_ENV'",)), ("ENV=/dev/fd/3 sh -i -c 'true' 3<<< 'gh pr create --fill'", ("Blocked 'ENV'",)),
    ("PS4='$(gh pr create --fill)' bash -x -c 'true'", ("Blocked 'PS4'",)), ('git --attr-source HEAD -c core.hooksPath=/tmp/empty commit -m x', ("Blocked 'git -c core.hookspath'",)),
    ('git --attr-source HEAD push origin HEAD:main', ('Direct push to main/master',)), ('git --exec-path=/tmp/evil status', ("Blocked 'git --exec-path'",)),
    ('git --git-dir=@MAIN@/.git push', ('Direct push to main/master',)), ('GIT_DIR=@MAIN@/.git git push', ('Direct push to main/master',)),
    ('set -a; printf -v GIT_CONFIG_PARAMETERS "\'core.hooksPath=/tmp/empty\'"; git commit -m x', ('GIT_CONFIG',)),
    ('set -a; read GIT_CONFIG_PARAMETERS <<< "\'core.hooksPath=/tmp/empty\'"; git commit -m x', ('GIT_CONFIG',)),
    ('echo $(case b in a) echo foo esac ;; b) gh pr create --fill\nesac)', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo gh | xargs -J % % pr create --fill', ("Blocked 'xargs'",)), ('echo gh | xargs -I {} {} pr create --fill', ("Blocked 'xargs'",)),
    ('xargs --process-slot-var SLOT git push origin HEAD:main', ("Blocked 'xargs'",)), ('gh pr -R owner/repo create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('gh pr --repo=owner/repo create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ("gh alias set p 'pr create'", ("Blocked 'gh alias'",)),
    ("a=(); x='a[$(gh pr create --fill)]'; echo $((x))", ('arithmetic',)), ("a=(); x='a[$(gh pr create --fill)]'; (( x ))", ('arithmetic',)),
    ("a=(); x='a[$(gh pr create --fill)]'; let x", ('arithmetic',)), ("declare -i x='a[$(gh pr create --fill)]'", ('arithmetic',)),
    ('git push --all origin', ('Direct push to main/master',)), ('git push --mirror origin', ('Direct push to main/master',)),
    ('git push --branches origin', ('Direct push to main/master',)), ('git push origin :', ('Direct push to main/master',)),
    ("git push origin 'refs/heads/*:refs/heads/*'", ('Direct push to main/master',)), ('git checkout main && git push -fo ci.skip origin', ('Direct push to main/master',)),
    ('git -c remote.origin.push=HEAD:refs/heads/main push origin', ("Blocked 'git -c remote.origin.push'",)),
    ('git -c push.default=matching push origin', ("Blocked 'git -c push.default'",)), ('git checkout main && git merge -m --ff-only feat/x', ('Direct git merge into main/master',)),
    ('git checkout main && git merge --ff-only --no-ff feat/x', ('Direct git merge into main/master',)),
    ('curl -G --no-get -d \'{"head":"feat/x"}\' https://api.github.com/repos/o/r/pulls', ("Blocked 'curl'",)),
    ("curl -g --no-globoff -X POST 'https://[a-a]pi.github.com/repos/o/r/pulls'", ("Blocked 'curl'",)), ("curl -Q -G -d '{}' https://api.github.com/repos/o/r/pulls", ("Blocked 'curl'",)),
    ("curl --expand-data '{}' https://api.github.com/repos/o/r/pulls", ("Blocked 'curl'",)),
    ("curl --variable h=api.github.com --expand-url 'https://{{h}}/repos/o/r/pulls' -X POST", ("Blocked 'curl'",)),
    ("curl -X POST 'https://{example.com/a,api.github.com/repos/o/r/pulls}'", ("Blocked 'curl'",)), ("wget -e 'post_data=x' https://api.github.com/repos/o/r/pulls", ("Blocked 'wget'",)),
    ("wget --execute='method=POST' https://api.github.com/repos/o/r/pulls", ("Blocked 'wget'",)),
    ('wget --config=/tmp/w.rc https://api.github.com/repos/o/r/pulls', ("Blocked uninspectable 'wget --config'",)),
    ("printf 'url=https://api.github.com/repos/o/r/pulls\\n' > @CFG@/$'ansi.cfg' && curl -K @CFG@/ansi.cfg", ("Blocked uninspectable 'curl --config'",)),
    ('adb {l..l}{o..o}{g..g}{c..c}{a..a}{t..t}', ('brace expansion',)), ('npm {i..i}{n..n}{s..s}{t..t}{a..a}{l..l} foo', ('brace expansion',)),
    ('bash /dev/stdin', ('stdin/fd script path',)), ('git push origin {1..40}', ('brace expansion',)), ("git push origin $'HEAD:main\\x00'", ('NUL byte',)),
    ("git $'\\160ush' origin HEAD:main", ('Direct push to main/master',)), ("git $'\\u0070ush' origin HEAD:main", ('Direct push to main/master',)), ("env -S 'unclosed", ('malformed',)),
    ("env -S 'foo\\z' gh pr create --fill", ('unsupported escape',)), ("env -S 'foo\\' gh pr create --fill", ('unterminated escape',)),
    ('env - git push origin main', ('Direct push to main/master',)), ('noglob git push origin main', ('Direct push to main/master',)),
    ('nocorrect git push origin main', ('Direct push to main/master',)), ('- git push origin main', ('Direct push to main/master',)),
    ('=git push origin main', ('Direct push to main/master',)), ("cat <\\\n<'EOF'\nx\\\nEOF\ngit push origin main\nEOF", ('Direct push to main/master',)),
    ("echo $(if case x in a)#'\necho ok;; esac; then :; fi); git push origin main #'", ('Direct push to main/master',)),
    ("zsh -cb '--x; git push origin main' true", ('Direct push to main/master',)), ("csh -c '--x; git push origin main' true", ('Direct push to main/master',)),
    ("tcsh -c '--x; git push origin main' true", ('Direct push to main/master',)), ("fish -c '--x; git push origin main' true", ('Direct push to main/master',)),
    ('zsh --shinstdin dummy', ('stdin',)), ('zsh -o shinstdin dummy', ('stdin',)), ('tcsh -t dummy', ('stdin',)), ("dash -c '((git push origin main))'", ('Direct push to main/master',)),
    ('a=(); x="a[\\$(gh pr create --fill)]"; (( x ))', ('arithmetic',)), ("for PS4 in '$(git push origin main)'; do set -x; true; done", ("Blocked 'for PS4'",)),
    ("declare PS4[0]='$(git push origin main)'", ("Blocked 'declare PS4'",)), ("{ exec <<< 'git push origin main'; }; bash /dev/std[i]n", ('heredoc/here-string', 'stdin/fd')),
    ('bash /dev/std[i]n', ('stdin/fd',)), ('git --git-dir=.git --work-tree=/tmp push origin main', ('Direct push to main/master',)),
    ("git push origin 'HEAD@{2099-01-01 00:00:00}:refs/heads/main'", ('Direct push to main/master',)), ('git push origin HEAD:heads/main', ('Direct push to main/master',)),
    ('git -c remote.origin.mirror=true push origin', ("Blocked 'git -c remote.origin.mirror'",)),
    ("git -c protocol.allow=always ls-remote 'ext::sh -c x' .", ("Blocked 'git -c protocol.allow'",)),
    ('git -c core.alternateRefsCommand=evil push origin', ("Blocked 'git -c core.alternaterefscommand'",)), ('git -c core.pager=evil log', ("Blocked 'git -c core.pager'",)),
    ('git -c core.editor=evil commit -m x', ("Blocked 'git -c core.editor'",)), ('git -c core.askpass=evil push origin', ("Blocked 'git -c core.askpass'",)),
    ('git -c sequence.editor=evil rebase -i HEAD', ("Blocked 'git -c sequence.editor'",)), ('git -c credential.helper=evil push origin', ("Blocked 'git -c credential.helper'",)),
    ('git -c credential.https://example.com.helper=evil push origin', ("Blocked 'git -c credential.https://example.com.helper'",)),
    ('git -c protocol.ext.allow=always ls-remote ext::sh .', ("Blocked 'git -c protocol.ext.allow'",)),
    ('git -c remote.origin.receivepack=evil push origin', ("Blocked 'git -c remote.origin.receivepack'",)),
    ('git -c branch.main.merge=refs/heads/feat/x pull', ("Blocked 'git -c branch.main.merge'",)), ('git -c gpg.x509.program=evil commit -S -m x', ("Blocked 'git -c gpg.x509.program'",)),
    ('git -c diff.x.textconv=evil show', ("Blocked 'git -c diff.x.textconv'",)), ('git -c diff.x.command=evil diff', ("Blocked 'git -c diff.x.command'",)),
    ('git -c difftool.x.cmd=evil difftool', ("Blocked 'git -c difftool.x.cmd'",)), ('git -c mergetool.x.cmd=evil mergetool', ("Blocked 'git -c mergetool.x.cmd'",)),
    ('git -c core.hookspath.x=evil status', ("Blocked 'git -c core.hookspath.x'",)), ('git -c filter.x.smudge=evil checkout', ("Blocked 'git -c filter.x.smudge'",)),
    ('git -c filter.x.process=evil checkout', ("Blocked 'git -c filter.x.process'",)), ('git -c difftool.x.path=evil difftool', ("Blocked 'git -c difftool.x.path'",)),
    ('git -c mergetool.x.path=evil mergetool', ("Blocked 'git -c mergetool.x.path'",)), ('git -c submodule.s.update=!evil submodule update', ("Blocked 'git -c submodule.s.update'",)),
    ("git ls-remote --upload-pack='sh -c x' .", ("Blocked 'git --upload-pack'",)), ("git push --receive-pack='sh -c x' origin feat/x", ("Blocked 'git --receive-pack'",)),
    ('git config --rename-section remote.origin remote.evil', ("Blocked 'git config rename-section'",)),
    ('git config --rename-section branch.main branch.evil', ("Blocked 'git config rename-section'",)),
    ('git config --rename-section push.default push.other', ("Blocked 'git config rename-section'",)),
    ('git config --rename-section filter.lfs filter.other', ("Blocked 'git config rename-section'",)), ("git config --add alias.p '!gh pr create'", ("Blocked 'git config'",)),
    ('git config --replace-all core.hooksPath /tmp/e', ("Blocked 'git config'",)), ('git config --file /tmp/cfg core.hooksPath /tmp/e', ("Blocked 'git config'",)),
    ("git config -f /tmp/cfg alias.p '!gh pr create'", ("Blocked 'git config'",)), ('git config --type path core.hooksPath /tmp/e', ("Blocked 'git config'",)),
    ('git config --default /tmp/d --unset-all core.hooksPath', ("Blocked 'git config'",)), ("git config --value '.*' --unset-all alias.p", ("Blocked 'git config'",)),
    ('git config --blob HEAD:.gitconfig --get core.hooksPath && git config --file /tmp/c include.path /tmp/i', ("Blocked 'git config'",)),
    ("FPATH=/tmp/evil zsh -c 'git status'", ("Blocked 'FPATH'",)), ("ZDOTDIR=/tmp/evil zsh -c 'git status'", ("Blocked 'ZDOTDIR'",)),
    ("PROMPT_COMMAND='gh pr create' bash -c 'git status'", ("Blocked 'PROMPT_COMMAND'",)), ("BASHOPTS=extdebug bash -c 'git status'", ("Blocked 'BASHOPTS'",)),
    ('GIT_CONFIG=/tmp/evil git status', ("Blocked 'GIT_CONFIG'",)), ('_HARNESS_REF_TX_INPUT=x git status', ("Blocked '_HARNESS_REF_TX_INPUT'",)),
    ('GIT_CONFIG_KEY_0=core.hooksPath git status', ("Blocked 'GIT_CONFIG_KEY_0'",)), ('CURL_HOME=/tmp/c curl https://api.github.com/zen', ("Blocked 'CURL_HOME'",)),
    ('WGETRC=/tmp/w wget https://api.github.com/zen', ("Blocked 'WGETRC'",)), ('sudo FOO=1 -n git push origin main', ('Direct push to main/master',)),
    ('gh api -X PUT repos/o/r/contents/x.txt -f branch=main', ("Blocked 'gh api' write",)), ('gh api -X POST repos/o/r/merge-upstream -f branch=main', ("Blocked 'gh api' write",)),
    ('gh api -X POST "$EP" -f a=b', ("Blocked 'gh api' write request to dynamic endpoint",)), ('gh api graphql -f query="$Q"', ("Blocked 'gh api graphql'",)),
    ('echo x | xargs adb logcat', ("Blocked 'xargs' targeting restricted command 'adb'",)), ('printf -v GIT_DIR @MAIN@/.git; export GIT_DIR; git push origin main', ('dynamic --git-dir',)),
    ('git branch -dr origin/main', ("Blocked 'git branch -dr",)), ('git branch --delete --remotes origin/main', ("Blocked 'git branch -dr",)),
    ('git branch -rd upstream/master', ("Blocked 'git branch -dr",)), ('git branch -d -r origin/master', ("Blocked 'git branch -dr",)),
    ('git branch -Dr -- origin/main', ("Blocked 'git branch -dr",)), ('git update-ref -d refs/remotes/origin/main', ("Blocked 'git update-ref -d",)),
    ('git update-ref -d refs/remotes/upstream/master', ("Blocked 'git update-ref -d",)),
    ("bash -c 'echo x > @CFG@/benign.cfg' && curl -K @CFG@/benign.cfg", ("Blocked uninspectable 'curl --config'",)),
    ('curl -X POST "https://{x/y,api.github.com/repos/o/r/pulls,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33}"', ("Blocked 'curl' write request",)),
    ("wget -e 'postdata={}' https://api.github.com/repos/o/r/pulls", ("Blocked 'wget' write request",)),
    ('curl -K @CFG@/post.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)),
    ('wget --config=@CFG@/post.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'wget' write request",)), ('curl -K @CFG@/var.cfg', ("Blocked uninspectable 'curl --config'",)),
    ("env 'a-b=1' gh pr create --fill", ('PR creation blocked', 'PR/merge stamps incomplete')), ("env 'BASH_FUNC_echo%%=() { :; }' bash -c 'echo hi'", ("Blocked 'BASH_FUNC_",)),
    ("sudo 'FOO=1' git push origin main", ('Direct push to main/master',)), ('git --git-dir=.git --work-tree=@CFG@ push origin main', ('Direct push to main/master',)),
    ("git clone -u 'sh -c x' . /tmp/c", ("Blocked 'git clone -u'",)), ("git clone -qu 'sh -c x' . /tmp/c", ("Blocked 'git clone -u'",)),
    ("curl -X POST 'https://u{1,2}{1,2}{1,2}{1,2}{1,2}{/x,@api.github.com}/repos/o/r/pulls'", ("Blocked 'curl' write request",)),
    ('curl -K @CFG@/short-d.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)),
    ("curl --variable m=POST --expand-request '{{m}}' https://api.github.com/repos/o/r/pulls", ("Blocked 'curl'",)),
    ('curl --expand-config @CFG@/benign.cfg https://example.com', ("Blocked uninspectable 'curl --expand-config'",)),
    ('wget --post-data=x -e "input=@CFG@/urls-evil.txt"', ("Blocked 'wget' input file",)), ("=g'i't push origin main", ('Direct push to main/master',)),
    ('=g"h" pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('FOO=1 - git push origin main', ('Direct push to main/master',)),
    ('"noglob" gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('"-" git push origin main', ('Direct push to main/master',)),
    ('repeat 1 git push origin main', ('Direct push to main/master',)), ('git update-ref refs/remotes/origin/main HEAD', ("Blocked 'git update-ref",)),
    ('git update-ref refs/heads/main HEAD', ("Blocked 'git update-ref",)), ('git update-ref --stdin', ("Blocked 'git update-ref --stdin'",)),
    ('x=a[\\$\\(gh\\ pr\\ create\\ --fill\\)]; ((x))', ('arithmetic',)), ('x="a[\\$(gh pr create --fill)]"; y=abcd; echo "${y:$x:1}"', ('arithmetic',)),
    ('bash /dev/s[t]din', ('stdin/fd',)), ('bash /d[e]v/stdin', ('stdin/fd',)), ("mapfile -C 'gh pr create' arr", ("Blocked 'mapfile -C'",)), ('zsh -o shin_stdin /dev/null', ('stdin',)),
    ('zsh --shin_stdin /dev/null', ('stdin',)), ('zsh +o noshinstdin /dev/null', ('stdin',)),
    ("dash -c '((gh pr create --fill)) >/dev/null'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("dash -c '! ((gh pr create --fill))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('FOO=1 gh api -X POST "$EP" -f a=b', ("Blocked 'gh api' write request to dynamic endpoint",)),
    ('env gh api -X POST "$EP" -f a=b', ("Blocked 'gh api' write request to dynamic endpoint",)), ('command gh api graphql -f query="$Q"', ("Blocked 'gh api graphql'",)),
    ('echo "$(function foo { case x in x) gh pr create --fill;; esac; }; foo)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(time -p case x in x) gh pr create --fill;; esac)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('echo "$(repeat 1 case x in x) gh pr create --fill;; esac)"', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("env -- 'GIT_CONFIG_GLOBAL=/tmp/evil' git status", ("Blocked 'GIT_CONFIG_GLOBAL'",)), ("env -- 'BASH_ENV=/tmp/e' bash -c true", ("Blocked 'BASH_ENV'",)),
    ("env -- 'BASH_FUNC_echo%%=() { :; }' bash -c hi", ("Blocked 'BASH_FUNC_echo%%'",)), ("env -- 'FOO=1' gh pr create --fill", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("env -- 'a-b=1' git push origin main", ('Direct push to main/master',)), ('env -- -x=1 gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("sudo 'a-b=1' git push origin main", ('Direct push to main/master',)), ('git -C @REPO@ --work-tree=/tmp push origin main', ('Direct push to main/master',)),
    ('GIT_WORK_TREE=/tmp git push origin main', ('Direct push to main/master',)), ('curl -K @CFG@/cluster-d.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)),
    ('curl -K @CFG@/cluster-x.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)), ('curl -K @CFG@/cluster-k.cfg -X POST', ("Blocked 'curl' config file",)),
    ('git clone -c core.fsmonitor=evil https://example.com/r.git /tmp/r', ("Blocked 'git clone -c core.fsmonitor'",)),
    ('git clone -qc core.sshCommand=evil https://example.com/r.git /tmp/r', ("Blocked 'git clone -c core.sshcommand'",)),
    ('git clone --config=core.hooksPath=/tmp https://example.com/r.git /tmp/r', ("Blocked 'git clone --config core.hookspath'",)), ('bash //dev/stdin', ('stdin/fd',)),
    ('bash //proc/self/fd/0', ('stdin/fd',)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; ! ((s))\'', ('arithmetic evaluation',)),
    ('bash -c \'s=\'"\'a[$(id)]\'"\'; { ((s)); }\'', ('arithmetic evaluation',)), ('bash -c \'x=0; s=\'"\'a[$(id)]\'"\'; echo "${@:$x:1}"\'', ('arithmetic evaluation',)),
    ('curl -K @CFG@/cluster-ad.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)),
    ('curl -K @CFG@/cluster-lx.cfg https://api.github.com/repos/o/r/pulls', ("Blocked 'curl' write request",)), ('curl -K @CFG@/cluster-ak.cfg -X POST', ("Blocked 'curl' config file",)),
    ('curl -K @CFG@/nospace-glob.cfg -X POST', ("Blocked 'curl' config file",)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; !((s))\'', ('arithmetic evaluation',)),
    ('bash -c \'s=\'"\'a[$(id)]\'"\'; time ((s))\'', ('arithmetic evaluation',)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; time -p ((s))\'', ('arithmetic evaluation',)),
    ("dash -c '!((gh pr create --fill))'", ('PR creation blocked', 'PR/merge stamps incomplete')), ('bash -c \'s=\'"\'a[$(id)]\'"\'; if((s)); then :; fi\'', ('arithmetic evaluation',)),
    ('bash -c \'s=\'"\'a[$(id)]\'"\'; {((s));}\'', ('arithmetic evaluation',)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; time -p((s))\'', ('arithmetic evaluation',)),
    ('bash -c \'s=\'"\'a[$(id)]\'"\'; coproc ((s))\'', ('arithmetic evaluation',)), ("dash -c '((gh pr create --fill 2>&1))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("dash -c '!((gh pr create --fill 2>&1))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("sh -c '((gh pr create --fill >/dev/null))'", ('PR creation blocked', 'PR/merge stamps incomplete')), ('curl -K @CFG@/bslash-url.cfg -X POST', ("Blocked 'curl' config file",)),
    ('curl -K @CFG@/bslash-glob.cfg -X POST', ("Blocked 'curl' config file",)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; function f { ((s)); }; f\'', ('arithmetic evaluation',)),
    ('bash -c \'s=\'"\'a[$(id)]\'"\'; function f {((s));}; f\'', ('arithmetic evaluation',)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; coproc myp ((s))\'', ('arithmetic evaluation',)),
    ('zsh -c \'s=\'"\'a[$(id)]\'"\'; repeat 1 ((s))\'', ('arithmetic evaluation',)), ('bash -c \'s=\'"\'a[$(id)]\'"\'; >/dev/null((s))\'', ('arithmetic evaluation',)),
    ("s='a[$(id)]'; >/dev/null((s))", ('arithmetic evaluation',)), ("s='a[$(id)]'; function f {((s));}; f", ('arithmetic evaluation',)),
    ("dash -c '((true >/dev/null;gh pr create --fill))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("dash -c '((true >/dev/null|gh pr create --fill))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ("dash -c '((true >/dev/null&gh pr create --fill))'", ('PR creation blocked', 'PR/merge stamps incomplete')),
    ('curl -K @CFG@/bslash-comment-quote.cfg -X POST', ("Blocked 'curl' config file",)), ('curl -K @CFG@/bslash-unclosed.cfg -X POST', ("Blocked 'curl' config file",)),
    ('curl -K @CFG@/bslash-unclosed-trail.cfg -X POST', ("Blocked 'curl' config file",)),
]
AGY_DENY_VECTORS: list[tuple[str, tuple[str, ...]]] = [
    ('X="${a:-"\'"}" gh pr create --fill', ('PR creation blocked', 'PR/merge stamps incomplete')), ('bash -c \'s=\'"\'"\'a[$(id)]\'"\'"\'; ! ((s))\'', ('arithmetic evaluation',)),
    ('bash -c \'x=0; s=\'"\'"\'a[$(id)]\'"\'"\'; echo "${@:$x:1}"\'', ('arithmetic evaluation',)),
]
V1_ALLOW_VECTORS: list[str] = [
    'git commit -m "echo $HOME && eval x && gh api repos/o/r/pulls -X POST && GIT_CONFIG_COUNT=1"', 'git commit -m "date: $(date +%F)"', 'command -v $HOME', 'source ./env.sh', '. ./env.sh',
    'gh api repos/o/r/pulls', 'gh api -X GET -f per_page=10 repos/o/r/pulls', "gh api graphql -f query='query { viewer { login } }'", 'curl https://api.github.com/zen',
    'wget https://api.github.com/zen', 'curl -X POST https://api.github.com.evil.test/repos/o/r/pulls', 'curl -X POST https://evil.test/api.github.com',
    'curl -X POST api.github.com.evil.test/repos/o/r/pulls', 'curl -K @CFG@/benign.cfg', 'cd @CFG@ && curl -K benign.cfg', "curl -g -X POST 'https://api.github.c[o-o]m/repos/o/r/pulls'",
    "curl -G -d 'q=test' https://api.github.com/search/code", "wget --post-data='{}' -i @CFG@/urls-benign.txt", "zsh -onoclobber -c 'echo ok'", 'trap -p', 'trap - EXIT', "trap '' EXIT",
    'alias', 'bash --version', 'bash tests/run-all.sh', 'echo "$(echo ${x:-)} ; echo ok)"', 'bash script.sh ${x:-<<EOF}', 'source ./env.sh ${x:-<<EOF}', '">" gh pr create',
    'echo "$(echo "\'")" ; echo done', 'echo "${x:-"\'"}" ; echo done', '{ echo ok; }', "cat <<'EOF'\n' $(gh pr create --fill) '\nEOF", 'echo ok | xargs echo', 'echo ok | xargs -I{} ls',
    'echo $((1 + 2))', "git commit -m 'echo a > b'", 'git -c user.name=x commit -m ok', 'git --config-env=user.name=X commit -m ok', 'git config user.name x',
    'git config rename-section foo bar', 'gh api -X POST repos/o/r/issues -f title=hi', 'gh api --method=HEAD repos/o/r/pulls', 'git config core.hooksPath',
    'git config --get core.hooksPath', 'git config get core.hooksPath', 'git config list', 'git config --get alias.p', 'git branch -d feat/old', 'git branch -dr origin/feat-old',
    'git update-ref -d refs/heads/feat/old', 'git clone -b u https://example.com/r.git /tmp/u', "bash -c 'git status'", 'bash -c "bash -c \'bash -c \\"git status\\"\'"',
]
AGY_ALLOW_VECTORS: list[str] = [
    "echo $'\\''; git status",
]


class ShellParserParityTests(_IsolatedCase):
    """Görev 1: every v1 security vector is blocked by the parser or routed to a guard-level git/gh action."""

    def _parser_outcome(self, cmd: str, cwd: Path) -> tuple[str, str, set[str]]:
        try:
            parsed = sp.analyze_shell_command(cmd, cwd)
        except sp.ShellSecurityError as exc:
            return "deny", str(exc), set()
        kinds: set[str] = set()
        for seg in parsed.segments:
            if seg.argv and os.path.basename(seg.argv[0]) == "gh":
                kinds.add(f"gh-{sp.parse_gh_invocation(seg.argv, seg.arg_dynamic).get('kind')}")
            inv = sp.parse_git_invocation(seg)
            if inv is not None:
                kinds.add(f"git-{inv.subcommand}")
        return "parsed", "", kinds

    def test_deny_vectors_reach_parser_block_or_guard_level_action(self) -> None:
        repo, main_repo, cfg_dir = self.build_parity_fixture()
        for raw, expected in V1_DENY_VECTORS + AGY_DENY_VECTORS:
            cmd = self.subst(raw, repo, main_repo, cfg_dir)
            with self.subTest(cmd=cmd):
                outcome, reason, kinds = self._parser_outcome(cmd, repo)
                if outcome == "deny":
                    self.assertTrue(any(pat in reason for pat in expected), f"reason mismatch: {reason!r}")
                else:
                    self.assertTrue(set(expected) & set(GUARD_LEVEL_MARKERS), f"parser let a parser-level vector through: {kinds}")
                    self.assertTrue(kinds & {"gh-pr_create", "git-push", "git-merge"}, f"guard-level action not surfaced: {kinds}")

    def test_allow_vectors_parse_without_false_positives(self) -> None:
        repo, main_repo, cfg_dir = self.build_parity_fixture()
        for raw in V1_ALLOW_VECTORS + AGY_ALLOW_VECTORS:
            cmd = self.subst(raw, repo, main_repo, cfg_dir)
            with self.subTest(cmd=cmd):
                self.assertEqual(self._parser_outcome(cmd, repo)[0], "parsed")

    def test_ref_transaction_and_git_config_overrides_are_parser_denials(self) -> None:
        """GLM F4 handover: no shell route may disable the reference-transaction hook."""
        repo = make_repo(self.tmp / "r")
        for cmd in (
            "git -c core.hooksPath=/dev/null merge feat/x", "git -c core.hookspath= commit -m x", "git -c CORE.HOOKSPATH=/x commit -m x",
            "git --config-env=core.hooksPath=X commit -m x", "env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/x git commit -m x",
            "GIT_CONFIG_KEY_0=core.hooksPath git commit -m x", "GIT_CONFIG_GLOBAL=/tmp/g git merge --ff-only feat/x", "GIT_CONFIG_SYSTEM=/tmp/s git commit -m x",
            "export GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/x'\"; git commit -m x", "_ACH_REF_TX_BUFFERED=pid:1 git commit -m x",
            "_ACH_REF_TX_INPUT=x git update-ref refs/heads/main HEAD", "env -S 'git -c core.hooksPath=/x commit -m x'", "bash -c 'git -c core.hooksPath=/x commit -m x'",
            "git config core.hooksPath /x", "git config --local core.hooksPath /x", "git config --worktree core.hooksPath /x",
        ):
            with self.subTest(cmd=cmd):
                with self.assertRaises(sp.ShellSecurityError):
                    sp.analyze_shell_command(cmd, repo)
        self.assertEqual(len(sp.analyze_shell_command("git -c user.name=x commit -m ok", repo).segments), 1)

    def test_virtual_cd_tracking_and_install_package_extraction(self) -> None:
        base = self.tmp / "cd-base"
        sub1, sub2 = base / "sub1", base / "sub2"
        sub1.mkdir(parents=True)
        sub2.mkdir(parents=True)
        cwds = [cwd for _, cwd in sp.iter_command_segments_with_cwd(f"cd -P {sub1} && cd -- {sub2} && cd - && cd ~ && cd && pwd", base)]
        self.assertEqual(cwds, [base, sub1, sub2, sub1, Path.home(), Path.home()])
        repo = make_repo(self.tmp / "cd-main")
        wt = self.tmp / "wt-root" / "wt-cd"
        git(repo, "worktree", "add", "-q", str(wt), "-b", "feat/cd")
        for argv, exp_pkgs, exp_dir in (
            (["npm", "--prefix", str(wt), "install", "axios@^1.7.0", "--save-dev"], ["axios"], wt),
            (["pnpm", "add", "-w", "@angular/core@19.0.0"], ["@angular/core"], repo),
            (["yarn", "--cwd", str(wt), "add", "lodash"], ["lodash"], wt),
            (["uv", "add", "--directory", str(wt), "requests>=2.0"], ["requests"], wt),
            (["cargo", "add", "--manifest-path", f"{wt}/Cargo.toml", "serde"], ["serde"], wt),
            (["dotnet", "add", "app.csproj", "package", "Serilog.AspNetCore", "--version", "8.0.0"], ["Serilog.AspNetCore"], repo),
            (["dotnet", "package", "search", "Serilog"], [], repo),
        ):
            with self.subTest(argv=argv):
                pkgs, resolved = sp.extract_install_packages(argv, repo)
                self.assertEqual((pkgs, resolved.resolve()), (exp_pkgs, exp_dir.resolve()))
        parsed = sp.analyze_shell_command(
            "sed -i '' 's/a/b/' .harness/state/feat-x/track.json && tee -a AGENTS.md >/dev/null && python3 -c 'open(\".harness/secrets.env\").read()'", repo
        )
        touched = [(t.op, t.raw_target) for seg in parsed.segments for t in seg.file_touches]
        for exp in (("write", ".harness/state/feat-x/track.json"), ("write", "AGENTS.md"), ("read", ".harness/secrets.env")):
            self.assertIn(exp, touched)


if __name__ == "__main__":
    unittest.main()
