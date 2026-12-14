#!/usr/bin/env bash
# Alps CC Harness - PreToolUse & PostToolUse Command Hook Tests (test-command-hooks-security.sh)
set -euo pipefail

# shellcheck source=/dev/null
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-helpers.sh"

PRE_COMMAND_GUARD="$REPO_ROOT/scripts/hooks/pre-command-guard.sh"

test_shell_wrapper_and_api_bypass_vectors_denied() {
  export HARNESS_WALKTHROUGH=on # walkthrough is opt-in (default OFF)
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing or not executable: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local bare_remote repo main_repo project_dir
  bare_remote=$(mktemp -d "${TMPDIR:-/tmp}/harness-bare-bypass.XXXXXX")
  echo "$bare_remote" >> "$_HARNESS_TEMP_TRACKER"
  git init --bare --quiet -b main "$bare_remote"

  # Every fixture repo lives under one project root so the plugin governs each of them
  project_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-bypass-proj.XXXXXX")
  echo "$project_dir" >> "$_HARNESS_TEMP_TRACKER"
  enable_harness_plugin "$project_dir"
  export CLAUDE_PROJECT_DIR="$project_dir" TMPDIR="$project_dir"

  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" remote add origin "$bare_remote"
  git -C "$repo" push -u origin main --quiet 2>/dev/null || git -C "$repo" push origin HEAD:main --quiet
  git -C "$repo" checkout -b "feat/x" --quiet
  echo "feature" > "$repo/feat.txt"
  git -C "$repo" add feat.txt
  git -C "$repo" commit -m "feat: x" --quiet

  main_repo=$(make_temp_repo)
  git -C "$main_repo" remote add origin "$bare_remote"
  git -C "$main_repo" fetch origin --quiet
  git -C "$main_repo" checkout -B main origin/main --quiet
  git -C "$main_repo" branch feat/x HEAD --quiet

  local cfg_dir
  cfg_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-curl-cfg.XXXXXX")
  echo "$cfg_dir" >> "$_HARNESS_TEMP_TRACKER"
  printf 'url = "https://api.github.com/repos/o/r/pulls"\nrequest = POST\n' > "$cfg_dir/evil.cfg"
  printf 'url = "https://api.github.c[o-o]m/repos/o/r/pulls"\nrequest = POST\n' > "$cfg_dir/glob.cfg"
  printf 'url = "https://example.com/ok"\n' > "$cfg_dir/benign.cfg"
  printf 'request = "POST"\ndata = "{}"\n' > "$cfg_dir/post.cfg"
  printf -- '-d '\''{"title":"x"}'\''\n' > "$cfg_dir/short-d.cfg"
  printf 'variable = h=api.git\nvariable = t=hub.com\nexpand-url = "https://{{h}}{{t}}/repos/o/r/pulls"\n' > "$cfg_dir/var.cfg"
  printf 'url = "https://api.github.com/repos/o/r/pulls"\n' > "$cfg_dir/nested-inner.cfg"
  printf 'config = "%s/nested-inner.cfg"\n' "$cfg_dir" > "$cfg_dir/nested-outer.cfg"
  printf 'config: "%s/nested-inner.cfg"\n' "$cfg_dir" > "$cfg_dir/colon-outer.cfg"
  python3 -c 'import sys; open(sys.argv[1], "wb").write(b"# benign\n" * 40000)' "$cfg_dir/oversize.cfg"
  printf 'https://api.github.com/repos/o/r/merges\n' > "$cfg_dir/urls-evil.txt"
  printf 'https://example.com/ok\n' > "$cfg_dir/urls-benign.txt"
  mkdir -p "$cfg_dir/sub"
  printf 'config = inner.cfg\n' > "$cfg_dir/sub/nested-cwd-outer.cfg"
  printf 'url = https://example.com/ok\n' > "$cfg_dir/sub/inner.cfg"
  printf 'url = https://api.github.com/repos/o/r/pulls\nrequest = POST\n' > "$repo/inner.cfg"
  printf -- '-sd '\''{}'\''\n' > "$cfg_dir/cluster-d.cfg"
  printf -- '-sX POST\n' > "$cfg_dir/cluster-x.cfg"
  printf -- '-sK %s/nested-inner.cfg\n' "$cfg_dir" > "$cfg_dir/cluster-k.cfg"
  printf -- '-ad '\''{}'\''\n' > "$cfg_dir/cluster-ad.cfg"
  printf -- '-lX POST\n' > "$cfg_dir/cluster-lx.cfg"
  printf -- '-aK %s/nested-inner.cfg\n' "$cfg_dir" > "$cfg_dir/cluster-ak.cfg"
  printf 'url=api.github.c{o,o}m/repos/o/r/pulls\n' > "$cfg_dir/nospace-glob.cfg"
  printf 'url="https://api.g\\ithub.com/repos/o/r/pulls"\n' > "$cfg_dir/bslash-url.cfg"
  printf 'url="api.github.c\\{o,o\\}m/repos/o/r/pulls"\n' > "$cfg_dir/bslash-glob.cfg"
  printf '# "\nurl="https://api.g\\ithub.com/repos/o/r/pulls"\n' > "$cfg_dir/bslash-comment-quote.cfg"
  printf 'url="https://api.g\\ithub.com/repos/o/r/pulls\n' > "$cfg_dir/bslash-unclosed.cfg"
  printf 'url="https://api.g\\ithub.com/repos/o/r/pulls\\' > "$cfg_dir/bslash-unclosed-trail.cfg"
  mkfifo "$cfg_dir/fifo.cfg"

  local out
  # 1. Shell -c wrapper, recursion boundary, flags, & bypass vectors with explicit reason checks
  local entry deny_cmd expected_reason
  for entry in \
    "bash -c 'gh pr create --fill':::Pull requests are required|||PR creation blocked" \
    "sh -c 'git push origin HEAD:main':::Direct push to main/master" \
    "zsh -lc 'git push origin main':::Direct push to main/master" \
    "bash -ic 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash --login -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash --rcfile /dev/null -c 'gh pr create --fill':::Blocked shell startup" \
    "bash --rcfile /tmp/r -c 'true':::Blocked shell startup" \
    "bash --init-file /tmp/r -c 'true':::Blocked shell startup" \
    "dash -c 'git push origin main':::Direct push to main/master" \
    "/usr/bin/zsh -fc 'git push origin main':::Direct push to main/master" \
    'bash -c "bash -c '\''bash -c \"bash -c echo\"'\''":::max recursion depth' \
    "bash -c 'unterminated:::malformed or unterminated" \
    "bash -c:::empty or missing" \
    "bash -c '':::empty or missing" \
    "bash -c '   ':::empty or missing" \
    'eval "gh pr create --fill":::Blocked '\''eval'\''' \
    "source <(echo 'git push origin main'):::process substitution" \
    ". <(echo 'git push origin main'):::process substitution" \
    'x=gh; $x pr create --fill:::command position' \
    'x=gh; "$x" pr create --fill:::command position' \
    '"$(echo gh)" pr create --fill:::command position' \
    '"`echo gh`" pr create --fill:::command position' \
    "bash -c -- 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -c - 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -euo pipefail -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -oo errexit pipefail -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -oO pipefail extglob -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -coO errexit extglob 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "fish -C 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "fish --init-command='gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "fish --command 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -co errexit 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -cO extglob 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -c -euo pipefail 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -oc errexit 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash -Oc extglob 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash +o errexit -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "bash +e -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "ksh -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "</dev/null bash -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    ">| /tmp/out gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    ">| /tmp/out git push origin HEAD:main:::Direct push to main/master" \
    "</dev/null> /tmp/out gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    "&>> /tmp/out gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    'x=gh; <"/dev/null" $x pr create --fill:::command position' \
    '<"/dev/null" $'\''gh'\'' pr create --fill:::ANSI-C' \
    '<"/dev/null" GIT_CONFIG_GLOBAL=/tmp/evil git commit --no-verify -m x:::GIT_CONFIG' \
    "git </dev/null push origin HEAD:main:::Direct push to main/master" \
    "git </dev/null -c core.hooksPath=/tmp/empty commit --no-verify -m x:::Blocked 'git -c core.hookspath'" \
    "gh pr </dev/null create --fill:::PR creation blocked|||Pull requests are required" \
    "gh </dev/null api repos/o/r/pulls -X POST:::Blocked 'gh api'" \
    "bash </dev/null -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "0< /dev/null 2>&1 eval \"gh pr create --fill\":::Blocked 'eval'" \
    "</dev/null curl -X POST https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "</dev/null git -c core.hooksPath=/tmp/empty commit --no-verify -m x:::Blocked 'git -c core.hookspath'" \
    "bash <(echo 'gh pr create --fill'):::process substitution" \
    "echo 'gh pr create --fill' | bash:::piped stdin execution" \
    "echo 'gh pr create --fill' | { true; bash; }:::piped stdin execution" \
    "source /dev/stdin <<< 'git push origin main':::heredoc/here-string" \
    "bash <<< 'gh pr create --fill':::heredoc/here-string" \
    "bash -s:::stdin script execution" \
    "<(echo foo):::process substitution in command position" \
    "sh -c -- 'git push origin main':::Direct push to main/master" \
    "bash -O extglob -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    '${CMD} push origin main:::command position' \
    '$(echo gh) pr create --fill:::command position' \
    '`echo gh` pr create --fill:::command position' \
    'echo "$(gh pr create --fill)":::PR creation blocked|||Pull requests are required' \
    'echo "$(( $(gh pr create --fill) ))":::PR creation blocked|||Pull requests are required' \
    'echo "$((gh pr create --fill); true)":::PR creation blocked|||Pull requests are required' \
    'x="$((git -c core.hooksPath=/tmp/empty commit --no-verify -m x);)":::Blocked '\''git -c core.hookspath'\''' \
    'echo "$((echo ok); (gh pr create --fill))":::PR creation blocked|||Pull requests are required' \
    'echo "$(gh pr create":::malformed or unterminated command substitution' \
    'echo `gh pr create --fill:::malformed or unterminated command substitution' \
    $'echo "$(echo $\'\\\')\' ; gh pr create --fill)":::PR creation blocked|||Pull requests are required' \
    $'echo "$(# )\ngh pr create --fill)":::PR creation blocked|||Pull requests are required' \
    'echo "$(case x in x) gh pr create --fill ;; esac)":::PR creation blocked|||Pull requests are required' \
    'x="$(gh pr create --fill)":::PR creation blocked|||Pull requests are required' \
    'echo `gh pr create --fill`:::PR creation blocked|||Pull requests are required' \
    "\$'gh' pr create --fill:::ANSI-C" \
    "\$'git' push origin HEAD:main:::ANSI-C" \
    "\$'eval' \"gh pr create --fill\":::ANSI-C" \
    "\$'env' \$x pr create --fill:::ANSI-C" \
    "x=gh; 'env' \$x pr create --fill:::command position" \
    "x=gh; 'env' 'FOO=1' \$x pr create --fill:::command position" \
    "x=gh; '/usr/bin/time' \$x pr create --fill:::command position" \
    "x=gh; \\env \$x pr create --fill:::command position" \
    "x=gh; 'command' \$x pr create --fill:::command position" \
    "x=gh; 'exec' \$x pr create --fill:::command position" \
    'x=gh; env -S"$x pr create --fill":::command position' \
    "x=gh; sudo \$x pr create --fill:::command position" \
    "x=gh; exec \$x pr create --fill:::command position" \
    "x=gh; nohup \$x pr create --fill:::command position" \
    "x=gh; time \$x pr create --fill:::command position" \
    "x=gh; command \$x pr create --fill:::command position" \
    "echo feat | xargs git push origin main:::Blocked 'xargs'" \
    "echo main | xargs -n 1 git push origin:::Blocked 'xargs'" \
    "echo main | xargs -tn 1 git push origin:::Blocked 'xargs'" \
    "printf 'main\0' | xargs -0n 1 git push origin:::Blocked 'xargs'" \
    "echo main | xargs -- git push origin:::Blocked 'xargs'" \
    "echo main | xargs env FOO=1 git push origin:::Blocked 'xargs'" \
    "echo main | xargs env -- git push origin:::Blocked 'xargs'" \
    "echo main | xargs command -- git push origin:::Blocked 'xargs'" \
    "echo ok | xargs -I{} bash -c 'gh pr create --fill':::Blocked 'xargs'" \
    "echo 'gh pr create --fill' | xargs env:::Blocked 'xargs'" \
    "echo 'git push origin HEAD:main' | xargs nohup:::Blocked 'xargs'" \
    "echo https://api.github.com/repos/o/r/pulls | xargs curl -X POST:::Blocked 'xargs'" \
    "echo https://api.github.com/repos/o/r/merges | xargs wget --post-data='{}':::Blocked 'xargs'" \
    "nice gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    "nice -n 5 git push origin HEAD:main:::Direct push to main/master" \
    "nice -10 git push origin HEAD:main:::Direct push to main/master" \
    "env -S '' -S '' -S '' -S '' -S 'gh pr create --fill':::exceeding max recursive split-string depth" \
    "env -C \$repo git push:::dynamic directory override" \
    "git -c core.hooksPath=/tmp/empty commit -m x:::Blocked 'git -c core.hookspath'" \
    "git -ccore.hooksPath=/tmp/empty commit -m x:::Blocked 'git -c core.hookspath'" \
    "git -c include.path=/tmp/evil status:::Blocked 'git -c include.path'" \
    "git -c includeIf.gitdir:/tmp/.path=/tmp/evil status:::Blocked 'git -c includeif" \
    "git --config-env=core.hooksPath=EVIL commit -m x:::Blocked 'git --config-env=core.hookspath'" \
    "git config core.hooksPath /tmp/empty:::Blocked 'git config'" \
    "git config --global core.hooksPath /tmp/empty:::Blocked 'git config'" \
    "git config --unset core.hooksPath:::Blocked 'git config'" \
    "git config set core.hooksPath /tmp/empty:::Blocked 'git config'" \
    "git config set --comment msg core.hooksPath /tmp/empty:::Blocked 'git config'" \
    "git config set -t path core.hooksPath /tmp/empty:::Blocked 'git config'" \
    "git config unset core.hooksPath:::Blocked 'git config'" \
    "git config alias.p '!gh pr create':::Blocked 'git config'" \
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/tmp/empty git commit -m x:::GIT_CONFIG" \
    "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/tmp/empty'\" git commit -m x:::GIT_CONFIG" \
    "GIT_CONFIG_GLOBAL=/tmp/evil git status:::GIT_CONFIG" \
    "GIT_CONFIG_GLOBAL=/tmp/evil bash -c 'git commit -m x':::GIT_CONFIG" \
    "env GIT_CONFIG_GLOBAL=/tmp/evil git status:::GIT_CONFIG" \
    "env 'GIT_CONFIG_GLOBAL=/tmp/evil' git commit -m x:::GIT_CONFIG" \
    "env -S 'GIT_CONFIG_GLOBAL=/tmp/evil git commit -m x':::GIT_CONFIG" \
    "! GIT_CONFIG_GLOBAL=/tmp/evil git commit -m x:::GIT_CONFIG" \
    "set -a; GIT_CONFIG_GLOBAL=/tmp/evil; git commit -m x:::GIT_CONFIG" \
    "set -a; readonly GIT_CONFIG_GLOBAL=/tmp/evil; git commit -m x:::GIT_CONFIG" \
    "GIT_CONFIG_SYSTEM=/tmp/evil git status:::GIT_CONFIG" \
    "export GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/tmp/empty'\"; git commit -m x:::GIT_CONFIG" \
    "_HARNESS_REF_TX_BUFFERED=1 git commit -m x:::GIT_CONFIG" \
    "gh api repos/o/r/pulls -X POST -f head=feat/x -f base=main:::Blocked 'gh api'" \
    "gh api --paginate repos/o/r/pulls -X POST -f head=feat/x -f base=main:::Blocked 'gh api'" \
    "gh api --paginate graphql -f query='mutation { createPullRequest(input:{}) { clientMutationId } }':::Blocked 'gh api graphql'" \
    "gh api -iX POST repos/o/r/pulls:::Blocked 'gh api'" \
    "gh api -if head=feat/x -if base=main repos/o/r/pulls:::Blocked 'gh api'" \
    "gh api /repos/o/r/merges -f base=main -f head=feat/x:::Blocked 'gh api'" \
    "gh api repos/o/r/git/refs/heads/main --method PATCH -F sha=abc:::Blocked 'gh api'" \
    "gh api --method=PATCH repos/o/r/pulls/1:::Blocked 'gh api'" \
    "gh api -XPATCH repos/o/r/pulls/1:::Blocked 'gh api'" \
    "gh api --input payload.json repos/o/r/merges:::Blocked 'gh api'" \
    "gh api -X POST -- repos/o/r/pulls:::Blocked 'gh api'" \
    "gh api graphql -f query='mutation { createPullRequest(input:{}) { clientMutationId } }':::Blocked 'gh api graphql'" \
    "gh api graphql/ -f query='mutation { createPullRequest(input:{}) { clientMutationId } }':::Blocked 'gh api graphql'" \
    "gh api repos/o/r/%70ulls -X POST -f head=feat/x -f base=main:::Blocked 'gh api'" \
    "gh api repos/o/r/issues/../pulls -X POST -f head=feat/x -f base=main:::Blocked 'gh api'" \
    "gh api graphql -F query=@mut.graphql:::Blocked 'gh api graphql'" \
    "gh api graphql --field query=@mut.graphql:::Blocked 'gh api graphql'" \
    "gh api graphql --field=query=@mut.graphql:::Blocked 'gh api graphql'" \
    "curl -X POST https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -X POST 'https://{api}.github.com/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -X POST 'https://api.github.c[o-o]m/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -A -XGET -d '{\"a\":1}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -X POST -- -XGET https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -A -g -X POST 'https://{api}.github.com/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -K $cfg_dir/evil.cfg:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/glob.cfg:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/nested-outer.cfg:::Blocked 'curl' config file" \
    "printf 'url=https://api.github.com/repos/o/r/pulls\n' > $cfg_dir/benign.cfg && curl -K $cfg_dir/benign.cfg:::Blocked uninspectable 'curl --config'" \
    "curl -K $cfg_dir/fifo.cfg:::Blocked uninspectable 'curl --config'" \
    "curl -K /dev/zero:::Blocked uninspectable 'curl --config'" \
    "cd $cfg_dir && curl -K evil.cfg:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/missing.cfg:::Blocked uninspectable 'curl --config'" \
    "curl -K - < $cfg_dir/evil.cfg:::Blocked uninspectable 'curl --config'" \
    "echo 'url=https://api.github.com/repos/o/r/pulls' | curl -K -:::Blocked uninspectable 'curl --config'" \
    "curl -sX POST https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -sd '{}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -X POST https://api.github.com/repos/o/r/pulls --next -X GET https://example.com:::Blocked 'curl'" \
    "curl -X POST https://api.github.com./repos/o/r/pulls:::Blocked 'curl'" \
    "curl --request=POST https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -T body.json https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    'curl -d '\''{"head":"feat/x"}'\'' https://API.GitHub.com/repos/o/r/pulls:::Blocked '\''curl'\''' \
    "wget --post-data='{}' -U --method=GET https://api.github.com/repos/o/r/merges:::Blocked 'wget'" \
    "wget --post-data='{}' -i $cfg_dir/urls-evil.txt:::Blocked 'wget' input file" \
    "wget --post-data='{}' -i $cfg_dir/missing-urls.txt:::Blocked uninspectable 'wget --input-file'" \
    "wget --post-data='{}' https://api.github.com/repos/o/r/merges:::Blocked 'wget'" \
    $'/bin/s[h] -c \'gh pr create --fill\':::glob or brace expansion' \
    "/usr/bin/g[i]t push origin HEAD:main:::glob or brace expansion" \
    "{g..g}h pr create --fill:::glob or brace expansion" \
    "{e..e}val 'gh pr create --fill':::glob or brace expansion" \
    "zsh -oerrexit -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "zsh +oerrexit -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "fish -d 0 -c 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    "echo main | xargs --replace git push origin {}:::Blocked 'xargs'" \
    $'export GIT_CONFIG_PARAMETERS+="\'core.hooksPath=/tmp/empty\'"; git commit -m x:::GIT_CONFIG' \
    "GIT_CONFIG_GLOBAL+=/tmp/evil git status:::GIT_CONFIG" \
    "git config --rename-section foo core:::Blocked 'git config rename-section'" \
    "git config rename-section x alias:::Blocked 'git config rename-section'" \
    "git config rename-section x includeIf.gitdir:/tmp/:::Blocked 'git config rename-section'" \
    "git -c core.fsmonitor='gh pr create --fill' status:::Blocked 'git -c core.fsmonitor'" \
    "git -c diff.external='sh -c \"gh pr create --fill\"' diff HEAD~1 HEAD:::Blocked 'git -c diff.external'" \
    "git -c core.sshCommand='gh pr create --fill' fetch:::Blocked 'git -c core.sshcommand'" \
    "git -c filter.x.clean='gh pr create --fill' status:::Blocked 'git -c filter.x.clean'" \
    "git -p -c pager.status='gh pr create --fill' status:::Blocked 'git -c pager.status'" \
    "GIT_EXTERNAL_DIFF='gh pr create --fill' git diff HEAD~1 HEAD:::GIT_CONFIG" \
    "GIT_SSH_COMMAND='gh pr create --fill' git fetch:::GIT_CONFIG" \
    "curl --noproxy -G -d '{\"head\":\"feat/x\"}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --noproxy -g -X POST 'https://{api}.github.com/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -X POST --noproxy -XGET https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -G -T body.json https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -K $cfg_dir/colon-outer.cfg:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/oversize.cfg:::Blocked uninspectable 'curl --config'" \
    "curl -X POST 'https://api.github.com:[4-4]43/repos/o/r/pulls':::Blocked 'curl'" \
    "wget --method=POST --exclude-domains --method=GET https://api.github.com/repos/o/r/pulls:::Blocked 'wget'" \
    "trap 'gh pr create --fill' EXIT:::Blocked 'trap'" \
    "alias p='gh pr create --fill':::Blocked 'alias'" \
    "echo 'gh pr create' | source /dev/stdin:::piped stdin" \
    "echo \${x:-<<'EOF'}"$'\n'"gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    $'x() { :; }; (( 1 << x ))\ngit -c core.hooksPath=/tmp/empty commit --no-verify -m x\nx:::Blocked '\''git -c core.hookspath'\''' \
    $'cat <<\'EOF\'\nhello:::Blocked unterminated heredoc' \
    $'cat <<EOF\n$(gh pr create\nEOF:::malformed or unterminated command substitution in heredoc' \
    $'echo "$(echo \'"\')" ; gh pr create --fill # \':::PR creation blocked|||Pull requests are required' \
    $'echo "${x:-"\'"}" ; git -c core.hooksPath=/tmp/empty commit --no-verify -m x:::Blocked '\''git -c core.hookspath'\''' \
    $'echo "${x:-\'$(gh pr create --fill)\'}" :::PR creation blocked|||Pull requests are required' \
    $'echo "${x:-"\'"}$(gh pr create --fill)":::PR creation blocked|||Pull requests are required' \
    "echo 'unterminated:::Blocked malformed or unterminated" \
    $'cat <<EOF\n\' $(gh pr create --fill) \'\nEOF:::PR creation blocked|||Pull requests are required' \
    $'cat <<EOF\n\' $(gh pr create --fill) \'\n:::Blocked unterminated' \
    $'X="${a:-\"\'\"} " gh pr create --fill:::PR creation blocked|||Pull requests are required' \
    $'x=gh; X="${a:-\"\'\"}" $x pr create --fill:::command position' \
    $'X="${a:-\"\'\"} " bash -c \'gh pr create --fill\':::PR creation blocked|||Pull requests are required' \
    "function f { gh pr create --fill; }; f:::PR creation blocked|||Pull requests are required" \
    "function f { eval 'gh pr create --fill'; }; f:::Blocked 'eval'" \
    "coproc myp { git -c core.hooksPath=/tmp/empty commit -m x; }:::Blocked 'git -c core.hookspath'" \
    "coproc gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    "env -S 'gh\_pr\_create\_--fill':::PR creation blocked|||Pull requests are required" \
    "env -S 'git\_-c\_core.hooksPath=/tmp/empty\_commit\_-m\_x':::Blocked 'git -c core.hookspath'" \
    "env -S 'curl\_-X\_POST\_https://api.github.com/repos/o/r/pulls':::Blocked 'curl'" \
    "env -S '\${GH_BIN} pr create --fill':::Blocked dynamic expansion" \
    $'cat <<EOF\n\'\nEOF\ng\\\nh pr create --fill:::PR creation blocked|||Pull requests are required' \
    $'echo "$(echo "\'")"; g\\\nh pr create --fill:::PR creation blocked|||Pull requests are required' \
    $'bash $\'-\\x63\' \'gh pr create --fill\':::PR creation blocked|||Pull requests are required' \
    "bash {-e,-c} 'gh pr create --fill':::PR creation blocked|||Pull requests are required" \
    $'git -c $\'core.hooks\\x50ath=/tmp/empty\' commit -m x:::Blocked \'git -c core.hookspath\'' \
    "git {-c,core.hooksPath=/tmp/empty} commit -m x:::Blocked 'git -c core.hookspath'" \
    $'git config $\'core.hooks\\x50ath\' /tmp/empty:::Blocked \'git config\'' \
    $'git push origin $\'HEAD:m\\x61in\':::Direct push to main/master' \
    "git {push,origin,HEAD:main}:::Direct push to main/master" \
    $'gh api $\'repos/o/r/p\\x75lls\' -X POST:::Blocked \'gh api\'' \
    "gh {pr,create} --fill:::PR creation blocked|||Pull requests are required" \
    $'gh api graphql -f query=$\'mut\\x61tion { a }\':::Blocked \'gh api graphql\'' \
    $'curl -X POST $\'https://api.g\\x69thub.com/repos/o/r/pulls\':::Blocked \'curl\'' \
    $'echo main | xargs $\'g\\x69t\' push origin:::Blocked \'xargs\'' \
    "echo main | xargs {git,push,origin}:::Blocked 'xargs'" \
    "echo main | xargs xargs git push origin HEAD:main:::Blocked 'xargs'" \
    "echo main | xargs --max-lines 1 git push origin HEAD:main:::Blocked 'xargs'" \
    "( bash ) <<< 'gh pr create --fill':::Blocked heredoc/here-string|||Blocked bare 'bash'" \
    "{ bash; } <<< 'gh pr create --fill':::Blocked heredoc/here-string|||Blocked bare 'bash'" \
    "bash -c 'bash' <<< 'gh pr create --fill':::Blocked heredoc/here-string|||Blocked bare 'bash'" \
    "bash -c 'source /dev/stdin' <<< 'gh pr create --fill':::reading dynamic commands from stdin" \
    "( source /dev/stdin ) <<< 'gh pr create --fill':::reading dynamic commands from stdin" \
    "exec <<< 'gh pr create --fill'; bash:::Blocked heredoc/here-string|||Blocked bare 'bash'" \
    "bash:::Blocked bare 'bash'" \
    "curl --tlsv1.3 -X POST https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --http1.0 -d '{\"head\":\"feat/x\"}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --path-as-is -K $cfg_dir/evil.cfg:::Blocked 'curl' config file" \
    "wget --inet4-only --post-data='{}' https://api.github.com/repos/o/r/merges:::Blocked 'wget'" \
    "wget --no-cookies --method=POST https://api.github.com/repos/o/r/pulls:::Blocked 'wget'" \
    "curl -X POST 'https://[a-a]pi.github.com:443/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -K $cfg_dir/sub/nested-cwd-outer.cfg:::Blocked 'curl' config file" \
    "git config rename-section foo pager:::Blocked 'git config rename-section'" \
    "git -c filter.x.process='gh pr create --fill' status:::Blocked 'git -c filter.x.process'" \
    "git -c remote.origin.uploadpack='gh pr create --fill' fetch:::Blocked 'git -c remote.origin.uploadpack'" \
    "git -c gpg.program='gh pr create --fill' commit -m x:::Blocked 'git -c gpg.program'" \
    "git -c core.gitproxy='gh pr create --fill' status:::Blocked 'git -c core.gitproxy'" \
    "git -c merge.m.driver='gh pr create --fill' status:::Blocked 'git -c merge.m.driver'" \
    "GIT_PROXY_COMMAND='gh pr create --fill' git status:::GIT_CONFIG" \
    "fish -C'gh pr create --fill' /dev/null:::PR creation blocked|||Pull requests are required" \
    "fish -c'gh pr create --fill' echo ok:::PR creation blocked|||Pull requests are required" \
    $'bash $"-c" \'gh pr create --fill\':::PR creation blocked|||Pull requests are required' \
    $'gh $"pr" $"create" --fill:::PR creation blocked|||Pull requests are required' \
    $'git $"push" origin $"HEAD:main":::Direct push to main/master' \
    $'git $"-c" $"core.hooksPath=/tmp/empty" commit -m x:::Blocked \'git -c core.hookspath\'' \
    $'gh $"api" $"repos/o/r/pulls" -X $"POST":::Blocked \'gh api\'' \
    $'curl $"--request" $"POST" https://api.github.com/repos/o/r/pulls:::Blocked \'curl\'' \
    $'echo main | xargs $"git" push origin:::Blocked \'xargs\'' \
    "env -uFOOSX gh pr create --fill:::PR creation blocked" \
    "env -uFOOSX git -c core.hooksPath=/tmp/empty commit -m x:::Blocked 'git -c core.hookspath'" \
    "env -a fake gh pr create --fill:::PR creation blocked" \
    "env --{s..s}{p..p}{l..l}{i..i}{t..t}-string='gh pr create --fill':::glob or brace expansion" \
    "sudo -C 3 gh pr create --fill:::PR creation blocked" \
    "sudo -T 60 gh pr create --fill:::PR creation blocked" \
    "sudo -s 'gh pr create --fill':::PR creation blocked" \
    "sudo -i 'gh pr create --fill':::PR creation blocked" \
    $'echo "${a:-$\\\n(gh pr create --fill)}":::PR creation blocked' \
    $'echo ${a:-$\\\n(gh pr create --fill)}:::PR creation blocked' \
    $'cat <<EOF\n$\\\n(gh pr create --fill)\nEOF:::PR creation blocked' \
    $'echo $((1 + $\\\n(gh pr create --fill))):::PR creation blocked' \
    "exec 3<<< 'gh pr create --fill'; source /dev/fd/3:::stdin/fd" \
    "{ bash /dev/fd/3; } 3<<< 'gh pr create --fill':::stdin/fd" \
    "( bash /dev/fd/3 ) 3<<< 'gh pr create --fill':::stdin/fd" \
    "BASH_ENV=/dev/fd/3 bash -c 'true' 3<<< 'gh pr create --fill':::Blocked 'BASH_ENV'" \
    "ENV=/dev/fd/3 sh -i -c 'true' 3<<< 'gh pr create --fill':::Blocked 'ENV'" \
    "PS4='\$(gh pr create --fill)' bash -x -c 'true':::Blocked 'PS4'" \
    "git --attr-source HEAD -c core.hooksPath=/tmp/empty commit -m x:::Blocked 'git -c core.hookspath'" \
    "git --attr-source HEAD push origin HEAD:main:::Direct push to main/master" \
    "git --exec-path=/tmp/evil status:::Blocked 'git --exec-path'" \
    "git --git-dir=$main_repo/.git push:::Direct push to main/master" \
    "GIT_DIR=$main_repo/.git git push:::Direct push to main/master" \
    "set -a; printf -v GIT_CONFIG_PARAMETERS \"'core.hooksPath=/tmp/empty'\"; git commit -m x:::GIT_CONFIG" \
    "set -a; read GIT_CONFIG_PARAMETERS <<< \"'core.hooksPath=/tmp/empty'\"; git commit -m x:::GIT_CONFIG" \
    $'echo $(case b in a) echo foo esac ;; b) gh pr create --fill\nesac):::PR creation blocked' \
    "echo gh | xargs -J % % pr create --fill:::Blocked 'xargs'" \
    "echo gh | xargs -I {} {} pr create --fill:::Blocked 'xargs'" \
    "xargs --process-slot-var SLOT git push origin HEAD:main:::Blocked 'xargs'" \
    "gh pr -R owner/repo create --fill:::PR creation blocked" \
    "gh pr --repo=owner/repo create --fill:::PR creation blocked" \
    "gh alias set p 'pr create':::Blocked 'gh alias'" \
    "a=(); x='a[\$(gh pr create --fill)]'; echo \$((x)):::arithmetic" \
    "a=(); x='a[\$(gh pr create --fill)]'; (( x )):::arithmetic" \
    "a=(); x='a[\$(gh pr create --fill)]'; let x:::arithmetic" \
    "declare -i x='a[\$(gh pr create --fill)]':::arithmetic" \
    "git push --all origin:::Direct push to main/master" \
    "git push --mirror origin:::Direct push to main/master" \
    "git push --branches origin:::Direct push to main/master" \
    "git push origin ::::Direct push to main/master" \
    "git push origin 'refs/heads/*:refs/heads/*':::Direct push to main/master" \
    "git checkout main && git push -fo ci.skip origin:::Direct push to main/master" \
    "git -c remote.origin.push=HEAD:refs/heads/main push origin:::Blocked 'git -c remote.origin.push'" \
    "git -c push.default=matching push origin:::Blocked 'git -c push.default'" \
    "git checkout main && git merge -m --ff-only feat/x:::Direct git merge into main/master" \
    "git checkout main && git merge --ff-only --no-ff feat/x:::Direct git merge into main/master" \
    "curl -G --no-get -d '{\"head\":\"feat/x\"}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl -g --no-globoff -X POST 'https://[a-a]pi.github.com/repos/o/r/pulls':::Blocked 'curl'" \
    "curl -Q -G -d '{}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --expand-data '{}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --variable h=api.github.com --expand-url 'https://{{h}}/repos/o/r/pulls' -X POST:::Blocked 'curl'" \
    "curl -X POST 'https://{example.com/a,api.github.com/repos/o/r/pulls}':::Blocked 'curl'" \
    "wget -e 'post_data=x' https://api.github.com/repos/o/r/pulls:::Blocked 'wget'" \
    "wget --execute='method=POST' https://api.github.com/repos/o/r/pulls:::Blocked 'wget'" \
    "wget --config=/tmp/w.rc https://api.github.com/repos/o/r/pulls:::Blocked uninspectable 'wget --config'" \
    "printf 'url=https://api.github.com/repos/o/r/pulls\n' > $cfg_dir/\$'ansi.cfg' && curl -K $cfg_dir/ansi.cfg:::Blocked uninspectable 'curl --config'" \
    "adb {l..l}{o..o}{g..g}{c..c}{a..a}{t..t}:::brace expansion" \
    "npm {i..i}{n..n}{s..s}{t..t}{a..a}{l..l} foo:::brace expansion" \
    "bash /dev/stdin:::stdin/fd script path" \
    "git push origin {1..40}:::brace expansion" \
    $'git push origin $\'HEAD:main\\x00\':::NUL byte' \
    $'git $\'\\160ush\' origin HEAD:main:::Direct push to main/master' \
    $'git $\'\\u0070ush\' origin HEAD:main:::Direct push to main/master' \
    "env -S 'unclosed:::malformed" \
    "env -S 'foo\\z' gh pr create --fill:::unsupported escape" \
    "env -S 'foo\\' gh pr create --fill:::unterminated escape" \
    "env - git push origin main:::Direct push to main/master" \
    "noglob git push origin main:::Direct push to main/master" \
    "nocorrect git push origin main:::Direct push to main/master" \
    "- git push origin main:::Direct push to main/master" \
    "=git push origin main:::Direct push to main/master" \
    $'cat <\\\n<\'EOF\'\nx\\\nEOF\ngit push origin main\nEOF:::Direct push to main/master' \
    $'echo $(if case x in a)#\'\necho ok;; esac; then :; fi); git push origin main #\':::Direct push to main/master' \
    "zsh -cb '--x; git push origin main' true:::Direct push to main/master" \
    "csh -c '--x; git push origin main' true:::Direct push to main/master" \
    "tcsh -c '--x; git push origin main' true:::Direct push to main/master" \
    "fish -c '--x; git push origin main' true:::Direct push to main/master" \
    "zsh --shinstdin dummy:::stdin" \
    "zsh -o shinstdin dummy:::stdin" \
    "tcsh -t dummy:::stdin" \
    "dash -c '((git push origin main))':::Direct push to main/master" \
    $'a=(); x="a[\\$(gh pr create --fill)]"; (( x )):::arithmetic' \
    "for PS4 in '\$(git push origin main)'; do set -x; true; done:::Blocked 'for PS4'" \
    "declare PS4[0]='\$(git push origin main)':::Blocked 'declare PS4'" \
    "{ exec <<< 'git push origin main'; }; bash /dev/std[i]n:::heredoc/here-string" \
    "bash /dev/std[i]n:::stdin/fd" \
    "git --git-dir=.git --work-tree=/tmp push origin main:::Direct push to main/master" \
    "git push origin 'HEAD@{2099-01-01 00:00:00}:refs/heads/main':::Direct push to main/master" \
    "git push origin HEAD:heads/main:::Direct push to main/master" \
    "git -c remote.origin.mirror=true push origin:::Blocked 'git -c remote.origin.mirror'" \
    "git -c protocol.allow=always ls-remote 'ext::sh -c x' .:::Blocked 'git -c protocol.allow'" \
    "git -c core.alternateRefsCommand=evil push origin:::Blocked 'git -c core.alternaterefscommand'" \
    "git -c core.pager=evil log:::Blocked 'git -c core.pager'" \
    "git -c core.editor=evil commit -m x:::Blocked 'git -c core.editor'" \
    "git -c core.askpass=evil push origin:::Blocked 'git -c core.askpass'" \
    "git -c sequence.editor=evil rebase -i HEAD:::Blocked 'git -c sequence.editor'" \
    "git -c credential.helper=evil push origin:::Blocked 'git -c credential.helper'" \
    "git -c credential.https://example.com.helper=evil push origin:::Blocked 'git -c credential.https://example.com.helper'" \
    "git -c protocol.ext.allow=always ls-remote ext::sh .:::Blocked 'git -c protocol.ext.allow'" \
    "git -c remote.origin.receivepack=evil push origin:::Blocked 'git -c remote.origin.receivepack'" \
    "git -c branch.main.merge=refs/heads/feat/x pull:::Blocked 'git -c branch.main.merge'" \
    "git -c gpg.x509.program=evil commit -S -m x:::Blocked 'git -c gpg.x509.program'" \
    "git -c diff.x.textconv=evil show:::Blocked 'git -c diff.x.textconv'" \
    "git -c diff.x.command=evil diff:::Blocked 'git -c diff.x.command'" \
    "git -c difftool.x.cmd=evil difftool:::Blocked 'git -c difftool.x.cmd'" \
    "git -c mergetool.x.cmd=evil mergetool:::Blocked 'git -c mergetool.x.cmd'" \
    "git -c core.hookspath.x=evil status:::Blocked 'git -c core.hookspath.x'" \
    "git -c filter.x.smudge=evil checkout:::Blocked 'git -c filter.x.smudge'" \
    "git -c filter.x.process=evil checkout:::Blocked 'git -c filter.x.process'" \
    "git -c difftool.x.path=evil difftool:::Blocked 'git -c difftool.x.path'" \
    "git -c mergetool.x.path=evil mergetool:::Blocked 'git -c mergetool.x.path'" \
    "git -c submodule.s.update=!evil submodule update:::Blocked 'git -c submodule.s.update'" \
    "git ls-remote --upload-pack='sh -c x' .:::Blocked 'git --upload-pack'" \
    "git push --receive-pack='sh -c x' origin feat/x:::Blocked 'git --receive-pack'" \
    "git config --rename-section remote.origin remote.evil:::Blocked 'git config rename-section'" \
    "git config --rename-section branch.main branch.evil:::Blocked 'git config rename-section'" \
    "git config --rename-section push.default push.other:::Blocked 'git config rename-section'" \
    "git config --rename-section filter.lfs filter.other:::Blocked 'git config rename-section'" \
    "git config --add alias.p '!gh pr create':::Blocked 'git config'" \
    "git config --replace-all core.hooksPath /tmp/e:::Blocked 'git config'" \
    "git config --file /tmp/cfg core.hooksPath /tmp/e:::Blocked 'git config'" \
    "git config -f /tmp/cfg alias.p '!gh pr create':::Blocked 'git config'" \
    "git config --type path core.hooksPath /tmp/e:::Blocked 'git config'" \
    "git config --default /tmp/d --unset-all core.hooksPath:::Blocked 'git config'" \
    "git config --value '.*' --unset-all alias.p:::Blocked 'git config'" \
    "git config --blob HEAD:.gitconfig --get core.hooksPath && git config --file /tmp/c include.path /tmp/i:::Blocked 'git config'" \
    "FPATH=/tmp/evil zsh -c 'git status':::Blocked 'FPATH'" \
    "ZDOTDIR=/tmp/evil zsh -c 'git status':::Blocked 'ZDOTDIR'" \
    "PROMPT_COMMAND='gh pr create' bash -c 'git status':::Blocked 'PROMPT_COMMAND'" \
    "BASHOPTS=extdebug bash -c 'git status':::Blocked 'BASHOPTS'" \
    "GIT_CONFIG=/tmp/evil git status:::Blocked 'GIT_CONFIG'" \
    "_HARNESS_REF_TX_INPUT=x git status:::Blocked '_HARNESS_REF_TX_INPUT'" \
    "GIT_CONFIG_KEY_0=core.hooksPath git status:::Blocked 'GIT_CONFIG_KEY_0'" \
    "CURL_HOME=/tmp/c curl https://api.github.com/zen:::Blocked 'CURL_HOME'" \
    "WGETRC=/tmp/w wget https://api.github.com/zen:::Blocked 'WGETRC'" \
    "sudo FOO=1 -n git push origin main:::Direct push to main/master" \
    "gh api -X PUT repos/o/r/contents/x.txt -f branch=main:::Blocked 'gh api' write" \
    "gh api -X POST repos/o/r/merge-upstream -f branch=main:::Blocked 'gh api' write" \
    "gh api -X POST \"\$EP\" -f a=b:::Blocked 'gh api' write request to dynamic endpoint" \
    "gh api graphql -f query=\"\$Q\":::Blocked 'gh api graphql'" \
    "echo x | xargs adb logcat:::Blocked 'xargs' targeting restricted command 'adb'" \
    "printf -v GIT_DIR $main_repo/.git; export GIT_DIR; git push origin main:::dynamic --git-dir" \
    "git branch -dr origin/main:::Blocked 'git branch -dr" \
    "git branch --delete --remotes origin/main:::Blocked 'git branch -dr" \
    "git branch -rd upstream/master:::Blocked 'git branch -dr" \
    "git branch -d -r origin/master:::Blocked 'git branch -dr" \
    "git branch -Dr -- origin/main:::Blocked 'git branch -dr" \
    "git update-ref -d refs/remotes/origin/main:::Blocked 'git update-ref -d" \
    "git update-ref -d refs/remotes/upstream/master:::Blocked 'git update-ref -d" \
    "bash -c 'echo x > $cfg_dir/benign.cfg' && curl -K $cfg_dir/benign.cfg:::Blocked uninspectable 'curl --config'" \
    $'curl -X POST "https://{x/y,api.github.com/repos/o/r/pulls,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33}":::Blocked \'curl\' write request' \
    "wget -e 'postdata={}' https://api.github.com/repos/o/r/pulls:::Blocked 'wget' write request" \
    "curl -K $cfg_dir/post.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "wget --config=$cfg_dir/post.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'wget' write request" \
    "curl -K $cfg_dir/var.cfg:::Blocked uninspectable 'curl --config'" \
    "env 'a-b=1' gh pr create --fill:::PR creation blocked" \
    "env 'BASH_FUNC_echo%%=() { :; }' bash -c 'echo hi':::Blocked 'BASH_FUNC_" \
    "sudo 'FOO=1' git push origin main:::Direct push to main/master" \
    "git --git-dir=.git --work-tree=$cfg_dir push origin main:::Direct push to main/master" \
    "git clone -u 'sh -c x' . /tmp/c:::Blocked 'git clone -u'" \
    "git clone -qu 'sh -c x' . /tmp/c:::Blocked 'git clone -u'" \
    "curl -X POST 'https://u{1,2}{1,2}{1,2}{1,2}{1,2}{/x,@api.github.com}/repos/o/r/pulls':::Blocked 'curl' write request" \
    "curl -K $cfg_dir/short-d.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "curl --variable m=POST --expand-request '{{m}}' https://api.github.com/repos/o/r/pulls:::Blocked 'curl'" \
    "curl --expand-config $cfg_dir/benign.cfg https://example.com:::Blocked uninspectable 'curl --expand-config'" \
    "wget --post-data=x -e \"input=$cfg_dir/urls-evil.txt\":::Blocked 'wget' input file" \
    "=g'i't push origin main:::Direct push to main/master" \
    '=g"h" pr create --fill:::PR creation blocked' \
    "FOO=1 - git push origin main:::Direct push to main/master" \
    '"noglob" gh pr create --fill:::PR creation blocked' \
    '"-" git push origin main:::Direct push to main/master' \
    "repeat 1 git push origin main:::Direct push to main/master" \
    "git update-ref refs/remotes/origin/main HEAD:::Blocked 'git update-ref" \
    "git update-ref refs/heads/main HEAD:::Blocked 'git update-ref" \
    "git update-ref --stdin:::Blocked 'git update-ref --stdin'" \
    $'x=a[\\$\\(gh\\ pr\\ create\\ --fill\\)]; ((x)):::arithmetic' \
    'x="a[\$(gh pr create --fill)]"; y=abcd; echo "${y:$x:1}":::arithmetic' \
    "bash /dev/s[t]din:::stdin/fd" \
    "bash /d[e]v/stdin:::stdin/fd" \
    "mapfile -C 'gh pr create' arr:::Blocked 'mapfile -C'" \
    "zsh -o shin_stdin /dev/null:::stdin" \
    "zsh --shin_stdin /dev/null:::stdin" \
    "zsh +o noshinstdin /dev/null:::stdin" \
    "dash -c '((gh pr create --fill)) >/dev/null':::PR creation blocked" \
    "dash -c '! ((gh pr create --fill))':::PR creation blocked" \
    "FOO=1 gh api -X POST \"\$EP\" -f a=b:::Blocked 'gh api' write request to dynamic endpoint" \
    "env gh api -X POST \"\$EP\" -f a=b:::Blocked 'gh api' write request to dynamic endpoint" \
    "command gh api graphql -f query=\"\$Q\":::Blocked 'gh api graphql'" \
    'echo "$(function foo { case x in x) gh pr create --fill;; esac; }; foo)":::PR creation blocked' \
    'echo "$(time -p case x in x) gh pr create --fill;; esac)":::PR creation blocked' \
    'echo "$(repeat 1 case x in x) gh pr create --fill;; esac)":::PR creation blocked' \
    "env -- 'GIT_CONFIG_GLOBAL=/tmp/evil' git status:::Blocked 'GIT_CONFIG_GLOBAL'" \
    "env -- 'BASH_ENV=/tmp/e' bash -c true:::Blocked 'BASH_ENV'" \
    "env -- 'BASH_FUNC_echo%%=() { :; }' bash -c hi:::Blocked 'BASH_FUNC_echo%%'" \
    "env -- 'FOO=1' gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    "env -- 'a-b=1' git push origin main:::Direct push to main/master" \
    "env -- -x=1 gh pr create --fill:::PR creation blocked|||Pull requests are required" \
    "sudo 'a-b=1' git push origin main:::Direct push to main/master" \
    "git -C $repo --work-tree=/tmp push origin main:::Direct push to main/master" \
    "GIT_WORK_TREE=/tmp git push origin main:::Direct push to main/master" \
    "curl -K $cfg_dir/cluster-d.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "curl -K $cfg_dir/cluster-x.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "curl -K $cfg_dir/cluster-k.cfg -X POST:::Blocked 'curl' config file" \
    "git clone -c core.fsmonitor=evil https://example.com/r.git /tmp/r:::Blocked 'git clone -c core.fsmonitor'" \
    "git clone -qc core.sshCommand=evil https://example.com/r.git /tmp/r:::Blocked 'git clone -c core.sshcommand'" \
    "git clone --config=core.hooksPath=/tmp https://example.com/r.git /tmp/r:::Blocked 'git clone --config core.hookspath'" \
    "bash //dev/stdin:::stdin/fd" \
    "bash //proc/self/fd/0:::stdin/fd" \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; ! ((s))'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; { ((s)); }'\'':::arithmetic evaluation' \
    'bash -c '\''x=0; s='\''"'\''a[$(id)]'\''"'\''; echo "${@:$x:1}"'\'':::arithmetic evaluation' \
    "curl -K $cfg_dir/cluster-ad.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "curl -K $cfg_dir/cluster-lx.cfg https://api.github.com/repos/o/r/pulls:::Blocked 'curl' write request" \
    "curl -K $cfg_dir/cluster-ak.cfg -X POST:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/nospace-glob.cfg -X POST:::Blocked 'curl' config file" \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; !((s))'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; time ((s))'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; time -p ((s))'\'':::arithmetic evaluation' \
    "dash -c '!((gh pr create --fill))':::PR creation blocked" \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; if((s)); then :; fi'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; {((s));}'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; time -p((s))'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; coproc ((s))'\'':::arithmetic evaluation' \
    "dash -c '((gh pr create --fill 2>&1))':::PR creation blocked" \
    "dash -c '!((gh pr create --fill 2>&1))':::PR creation blocked" \
    "sh -c '((gh pr create --fill >/dev/null))':::PR creation blocked" \
    "curl -K $cfg_dir/bslash-url.cfg -X POST:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/bslash-glob.cfg -X POST:::Blocked 'curl' config file" \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; function f { ((s)); }; f'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; function f {((s));}; f'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; coproc myp ((s))'\'':::arithmetic evaluation' \
    'zsh -c '\''s='\''"'\''a[$(id)]'\''"'\''; repeat 1 ((s))'\'':::arithmetic evaluation' \
    'bash -c '\''s='\''"'\''a[$(id)]'\''"'\''; >/dev/null((s))'\'':::arithmetic evaluation' \
    's='\''a[$(id)]'\''; >/dev/null((s)):::arithmetic evaluation' \
    's='\''a[$(id)]'\''; function f {((s));}; f:::arithmetic evaluation' \
    "dash -c '((true >/dev/null;gh pr create --fill))':::PR creation blocked" \
    "dash -c '((true >/dev/null|gh pr create --fill))':::PR creation blocked" \
    "dash -c '((true >/dev/null&gh pr create --fill))':::PR creation blocked" \
    "curl -K $cfg_dir/bslash-comment-quote.cfg -X POST:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/bslash-unclosed.cfg -X POST:::Blocked 'curl' config file" \
    "curl -K $cfg_dir/bslash-unclosed-trail.cfg -X POST:::Blocked 'curl' config file"
  do
    deny_cmd="${entry%:::*}"
    expected_reason="${entry##*:::}"
    out=$(jq -nc --arg ws "$repo" --arg cmd "$deny_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Bypass vector must be denied: $deny_cmd"
    local actual_reason
    actual_reason=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')
    if [[ "$expected_reason" == *"|||"* ]]; then
      local pat1="${expected_reason%%|||*}" pat2="${expected_reason#*|||}"
      if [[ "$actual_reason" != *"$pat1"* && "$actual_reason" != *"$pat2"* ]]; then
        echo "Expected reason for '$deny_cmd' to contain '$pat1' or '$pat2', got: $actual_reason" >&2
        return 1
      fi
    else
      assert_contains "$actual_reason" "$expected_reason" "Reason mismatch for: $deny_cmd"
    fi
  done

  # 2. Shell -ec wrapping local merge on main with remote
  out=$(jq -nc --arg ws "$main_repo" --arg cmd "/bin/bash -ec 'git merge feat/x'" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "/bin/bash -ec 'git merge feat/x' on main with remote must be denied"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Direct git merge into main/master" "Shell -ec merge must fail for merge guard reason"

  # 2b. Local-only repo (no remote) merge -S / --gpg-sign / --ff-only must NOT skip walkthrough merge gate
  local local_merge_repo local_m_cmd local_m_out
  local_merge_repo=$(make_temp_repo)
  echo "init" > "$local_merge_repo/README.md"
  git -C "$local_merge_repo" add README.md
  git -C "$local_merge_repo" commit -m "chore: init" --quiet
  git -C "$local_merge_repo" checkout -b "feat/m" --quiet
  echo "feat" > "$local_merge_repo/m.txt"
  git -C "$local_merge_repo" add m.txt
  git -C "$local_merge_repo" commit -m "feat: m" --quiet
  git -C "$local_merge_repo" checkout main --quiet
  for local_m_cmd in \
    "git merge -S feat/m" \
    "git merge --gpg-sign feat/m" \
    "git merge --ff-only feat/m"
  do
    local_m_out=$(jq -nc --arg ws "$local_merge_repo" --arg cmd "$local_m_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$local_m_out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Local-only merge flag must not bypass walkthrough gate: $local_m_cmd"
    assert_contains "$(printf '%s' "$local_m_out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "walkthrough"
  done

  # 3. False-positive allow guards (depth=3 boundary, host spoofing, quoted args, read-only ops)
  local allow_cmd
  for allow_cmd in \
    'git commit -m "echo $HOME && eval x && gh api repos/o/r/pulls -X POST && GIT_CONFIG_COUNT=1"' \
    'git commit -m "date: $(date +%F)"' \
    "command -v \$HOME" \
    "source ./env.sh" \
    ". ./env.sh" \
    "gh api repos/o/r/pulls" \
    "gh api -X GET -f per_page=10 repos/o/r/pulls" \
    "gh api graphql -f query='query { viewer { login } }'" \
    "curl https://api.github.com/zen" \
    "wget https://api.github.com/zen" \
    "curl -X POST https://api.github.com.evil.test/repos/o/r/pulls" \
    "curl -X POST https://evil.test/api.github.com" \
    "curl -X POST api.github.com.evil.test/repos/o/r/pulls" \
    "curl -K $cfg_dir/benign.cfg" \
    "cd $cfg_dir && curl -K benign.cfg" \
    "curl -g -X POST 'https://api.github.c[o-o]m/repos/o/r/pulls'" \
    "curl -G -d 'q=test' https://api.github.com/search/code" \
    "wget --post-data='{}' -i $cfg_dir/urls-benign.txt" \
    "zsh -onoclobber -c 'echo ok'" \
    "trap -p" \
    "trap - EXIT" \
    "trap '' EXIT" \
    "alias" \
    "bash --version" \
    "bash tests/run-all.sh" \
    'echo "$(echo ${x:-)} ; echo ok)"' \
    'bash script.sh ${x:-<<EOF}' \
    'source ./env.sh ${x:-<<EOF}' \
    '">" gh pr create' \
    'echo "$(echo "'"'"'")" ; echo done' \
    $'echo "${x:-"\'"}" ; echo done' \
    "{ echo ok; }" \
    $'cat <<\'EOF\'\n\' $(gh pr create --fill) \'\nEOF' \
    "echo ok | xargs echo" \
    "echo ok | xargs -I{} ls" \
    "echo \$((1 + 2))" \
    "git commit -m 'echo a > b'" \
    "git -c user.name=x commit -m ok" \
    "git --config-env=user.name=X commit -m ok" \
    "git config user.name x" \
    "git config rename-section foo bar" \
    "gh api -X POST repos/o/r/issues -f title=hi" \
    "gh api --method=HEAD repos/o/r/pulls" \
    "git config core.hooksPath" \
    "git config --get core.hooksPath" \
    "git config get core.hooksPath" \
    "git config list" \
    "git config --get alias.p" \
    "git branch -d feat/old" \
    "git branch -dr origin/feat-old" \
    "git update-ref -d refs/heads/feat/old" \
    "git clone -b u https://example.com/r.git /tmp/u" \
    "bash -c 'git status'" \
    'bash -c "bash -c '\''bash -c \"git status\"'\''"'
  do
    out=$(jq -nc --arg ws "$repo" --arg cmd "$allow_cmd" \
      '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
      | "$PRE_COMMAND_GUARD")
    assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "allow" "Benign/read-only/depth-3 command must be allowed: $allow_cmd"
  done
}

test_reference_transaction_git_hook_blocks_local_main_and_chains_user_hook() {
  local session_start="$REPO_ROOT/scripts/hooks/session-start.sh"
  [ -x "$session_start" ] || { echo "session-start.sh missing or not executable: $session_start" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local root_dir bare_remote repo clone2 wt
  root_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-reftx.XXXXXX")
  echo "$root_dir" >> "$_HARNESS_TEMP_TRACKER"

  bare_remote="$root_dir/remote.git"
  git init --bare --quiet -b main "$bare_remote"

  repo="$root_dir/repo"
  git init --quiet -b main "$repo" 2>/dev/null || (git init --quiet "$repo" && git -C "$repo" checkout -b main --quiet)
  git -C "$repo" config user.name "Harness Test"
  git -C "$repo" config user.email "harness@test.local"
  enable_harness_plugin "$repo"
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" remote add origin "$bare_remote"
  git -C "$repo" push -u origin main --quiet 2>/dev/null || git -C "$repo" push origin HEAD:main --quiet

  # Create feat/x with a commit for merge test later
  git -C "$repo" checkout -b "feat/x" --quiet
  echo "feat" > "$repo/feat.txt"
  git -C "$repo" add feat.txt
  git -C "$repo" commit -m "feat: x" --quiet
  git -C "$repo" checkout main --quiet

  # 1. session-start installs executable reference-transaction hook in common git dir
  jq -nc --arg ws "$repo" '{cwd: $ws}' | "$session_start" >/dev/null
  local common_dir hook_path
  common_dir=$(cd "$repo" && git rev-parse --git-common-dir)
  case "$common_dir" in
    /*) ;;
    *) common_dir="$repo/$common_dir" ;;
  esac
  hook_path="$common_dir/hooks/reference-transaction"
  [ -x "$hook_path" ] || { echo "Expected executable hook at $hook_path" >&2; return 1; }
  assert_contains "$(cat "$hook_path")" "ALPS-CC-HARNESS-REF-TX-START" "Hook must contain start marker"

  # 2. Linked worktree session-start uses common git dir idempotently (same content & inode)
  wt="$root_dir/wt-feat"
  git -C "$repo" worktree add "$wt" -b "feat/wt" --quiet
  local before_hook after_hook inode_before inode_after
  before_hook=$(cat "$hook_path")
  inode_before=$(python3 -c 'import os, sys; print(os.stat(sys.argv[1]).st_ino)' "$hook_path")
  jq -nc --arg ws "$wt" '{cwd: $ws}' | "$session_start" >/dev/null
  after_hook=$(cat "$hook_path")
  inode_after=$(python3 -c 'import os, sys; print(os.stat(sys.argv[1]).st_ino)' "$hook_path")
  assert_eq "$before_hook" "$after_hook" "Linked worktree session-start must be idempotent on common hook"
  assert_eq "$inode_before" "$inode_after" "Idempotent unchanged hook must not rewrite file (inode preserved)"

  # 3. Direct git commit --no-verify, _HARNESS_REF_TX_BUFFERED=1 spoof, and git merge --no-verify on main must be blocked with explicit stderr
  local head_before head_after rc_commit rc_merge rc_spoof err_commit err_merge err_spoof
  head_before=$(git -C "$repo" rev-parse HEAD)
  set +e
  err_commit=$(git -C "$repo" commit --allow-empty --no-verify -m "bypass commit" 2>&1 >/dev/null)
  rc_commit=$?
  err_spoof=$(_HARNESS_REF_TX_BUFFERED=1 _HARNESS_REF_TX_INPUT="" git -C "$repo" commit --allow-empty --no-verify -m "env spoof" 2>&1 >/dev/null)
  rc_spoof=$?
  local err_pid_spoof rc_pid_spoof=0
  err_pid_spoof=$(sh -c 'export _HARNESS_REF_TX_BUFFERED="pid:$$" _HARNESS_REF_TX_INPUT=""; exec "$1" prepared' _ "$hook_path" \
    <<< "0000000000000000000000000000000000000000 1111111111111111111111111111111111111111 refs/heads/main" 2>&1 >/dev/null) || rc_pid_spoof=$?
  err_merge=$(git -C "$repo" merge --no-verify --no-edit feat/x 2>&1 >/dev/null)
  rc_merge=$?
  set -e
  [ "$rc_commit" -ne 0 ] || { echo "git commit --no-verify on main must fail via reference-transaction" >&2; return 1; }
  [ "$rc_spoof" -ne 0 ] || { echo "_HARNESS_REF_TX_BUFFERED=1 env spoof on main must fail via reference-transaction" >&2; return 1; }
  [ "$rc_pid_spoof" -ne 0 ] || { echo "Exact pid:\$\$ _HARNESS_REF_TX_BUFFERED spoof must be wiped by unset and fail" >&2; return 1; }
  [ "$rc_merge" -ne 0 ] || { echo "git merge --no-verify on main must fail via reference-transaction" >&2; return 1; }
  assert_contains "$err_commit" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Commit block must emit harness reason"
  assert_contains "$err_spoof" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Env spoof block must emit harness reason"
  assert_contains "$err_pid_spoof" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Exact pid spoof block must emit harness reason"
  assert_contains "$err_merge" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Merge block must emit harness reason"
  head_after=$(git -C "$repo" rev-parse HEAD)
  assert_eq "$head_before" "$head_after" "main HEAD OID must remain unchanged after blocked transactions"

  # 3a. Local commit on a pushed feature branch (origin/feat/x present) MUST remain allowed
  git -C "$repo" checkout feat/x --quiet
  git -C "$repo" push -u origin feat/x --quiet
  git -C "$repo" commit --allow-empty -m "feat: local commit on pushed feature branch" --quiet
  git -C "$repo" checkout main --quiet

  # 3b. Protected branch 'master', branch deletion (zero OID), non-prepared phases, @{upstream} fallback, and unpushed remote fail-open
  local master_repo master_err rc_master=0
  master_repo=$(make_temp_repo)
  git -C "$master_repo" checkout -b master --quiet
  echo "m" > "$master_repo/M.md"
  git -C "$master_repo" add M.md
  git -C "$master_repo" commit -m "init master" --quiet
  git -C "$master_repo" remote add upstream "$bare_remote"
  git -C "$master_repo" push -u upstream master --quiet
  jq -nc --arg ws "$master_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  set +e
  master_err=$(git -C "$master_repo" commit --allow-empty --no-verify -m "block master via upstream" 2>&1 >/dev/null)
  rc_master=$?
  set -e
  [ "$rc_master" -ne 0 ] || { echo "master with @{upstream} must be blocked by reference-transaction" >&2; return 1; }
  assert_contains "$master_err" "[alps-cc-harness] Blocked local update to protected branch 'master'" "Master block must emit harness reason"

  # Non-prepared phases (committed/aborted) & zero-OID deletion (40 and 64 zeros) must exit 0
  (cd "$master_repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/master\n' | "$master_repo/.git/hooks/reference-transaction" committed)
  (cd "$master_repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/master\n' | "$master_repo/.git/hooks/reference-transaction" aborted)
  (cd "$master_repo" && printf '1111111111111111111111111111111111111111 0000000000000000000000000000000000000000 refs/heads/master\n' | "$master_repo/.git/hooks/reference-transaction" prepared)
  (cd "$master_repo" && printf '1111111111111111111111111111111111111111 0000000000000000000000000000000000000000000000000000000000000000 refs/heads/master\n' | "$master_repo/.git/hooks/reference-transaction" prepared)

  # Repo with remote configured (non-origin upstream) and refs/remotes/upstream/main without tracking branch must block local commit
  local non_origin_repo rc_non_orig=0 non_orig_err
  non_origin_repo=$(make_temp_repo)
  echo "init" > "$non_origin_repo/README.md"
  git -C "$non_origin_repo" add README.md
  git -C "$non_origin_repo" commit -m "chore: init" --quiet
  git -C "$non_origin_repo" branch -M main
  git -C "$non_origin_repo" remote add upstream "$bare_remote"
  git -C "$non_origin_repo" fetch upstream --quiet
  jq -nc --arg ws "$non_origin_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  set +e
  non_orig_err=$(git -C "$non_origin_repo" commit --allow-empty --no-verify -m "block main via non-origin remote" 2>&1 >/dev/null)
  rc_non_orig=$?
  set -e
  [ "$rc_non_orig" -ne 0 ] || { echo "main with untracked non-origin remote ref refs/remotes/upstream/main must be blocked" >&2; return 1; }
  assert_contains "$non_orig_err" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Non-origin remote block must emit harness reason"

  # 3c. Additional ref-updating git commands (branch -f, update-ref, checkout -B, reset --hard), multi-line / no-newline stdin, non-protected refs, deleted remote-tracking ref
  local rc_extra err_extra main_head feat_head
  main_head=$(git -C "$repo" rev-parse main)
  feat_head=$(git -C "$repo" rev-parse feat/x)
  git -C "$repo" checkout feat/x --quiet
  for extra_case in "branch" "update-ref" "checkout-B"; do
    set +e
    case "$extra_case" in
      branch)     err_extra=$(git -C "$repo" branch -f main "$feat_head" 2>&1 >/dev/null) ;;
      update-ref) err_extra=$(git -C "$repo" update-ref refs/heads/main "$feat_head" 2>&1 >/dev/null) ;;
      checkout-B) err_extra=$(git -C "$repo" checkout -B main "$feat_head" 2>&1 >/dev/null) ;;
    esac
    rc_extra=$?
    set -e
    [ "$rc_extra" -ne 0 ] || { echo "git $extra_case on main must be blocked by reference-transaction" >&2; return 1; }
    assert_contains "$err_extra" "[alps-cc-harness] Blocked local update to protected branch 'main'" "git $extra_case block reason"
  done
  git -C "$repo" checkout main --quiet
  set +e
  err_extra=$(git -C "$repo" reset --hard "$feat_head" 2>&1 >/dev/null)
  rc_extra=$?
  set -e
  [ "$rc_extra" -ne 0 ] || { echo "git reset --hard on main must be blocked by reference-transaction" >&2; return 1; }
  assert_contains "$err_extra" "[alps-cc-harness] Blocked local update to protected branch 'main'" "git reset block reason"
  assert_eq "$main_head" "$(git -C "$repo" rev-parse main)" "main ref unchanged after blocked branch/update-ref/checkout-B/reset"

  # Multi-line stdin & missing trailing newline on protected ref
  set +e
  (cd "$repo" && printf '1111111111111111111111111111111111111111 %s refs/heads/feat/ok\n%s %s refs/heads/main' "$feat_head" "$main_head" "$feat_head" | "$hook_path" prepared >/dev/null 2>&1)
  rc_extra=$?
  set -e
  [ "$rc_extra" -ne 0 ] || { echo "Multi-line stdin without trailing newline touching main must exit non-zero" >&2; return 1; }

  # Non-protected similar ref names must stay allowed
  (cd "$repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/main-x\n' | "$hook_path" prepared)
  (cd "$repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/feature/main\n' | "$hook_path" prepared)
  (cd "$repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/tags/main\n' | "$hook_path" prepared)

  # Deleting refs/remotes/origin/main must still fail closed on existing born repo with configured remote
  local del_ref_repo del_ref_err rc_del_ref=0
  del_ref_repo=$(make_temp_repo)
  git -C "$del_ref_repo" remote add origin "$bare_remote"
  git -C "$del_ref_repo" fetch origin --quiet
  git -C "$del_ref_repo" checkout -B main origin/main --quiet
  jq -nc --arg ws "$del_ref_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  git -C "$del_ref_repo" update-ref -d refs/remotes/origin/main
  set +e
  del_ref_err=$(git -C "$del_ref_repo" commit --allow-empty --no-verify -m "after deleting remote ref" 2>&1 >/dev/null)
  rc_del_ref=$?
  set -e
  [ "$rc_del_ref" -ne 0 ] || { echo "Commit after deleting remote-tracking ref must still fail closed" >&2; return 1; }
  assert_contains "$del_ref_err" "[alps-cc-harness] Blocked local update to protected branch 'main'"

  # Repo with remote configured but no remote refs yet intentionally allows initial commit
  local unpushed_repo
  unpushed_repo=$(make_temp_repo)
  git -C "$unpushed_repo" remote add origin "$bare_remote"
  jq -nc --arg ws "$unpushed_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  echo "first" > "$unpushed_repo/first.txt"
  git -C "$unpushed_repo" add first.txt
  git -C "$unpushed_repo" commit -m "initial before first push" --quiet

  # 4. Fast-forward pull from origin/main and untracked non-origin upstream/main must succeed
  local ff_non_orig="$root_dir/ff-non-orig"
  git clone --quiet "$bare_remote" "$ff_non_orig"
  git -C "$ff_non_orig" config user.name "Harness Test"
  git -C "$ff_non_orig" config user.email "harness@test.local"
  git -C "$ff_non_orig" remote rename origin upstream
  git -C "$ff_non_orig" branch --unset-upstream main
  jq -nc --arg ws "$ff_non_orig" '{cwd: $ws}' | "$session_start" >/dev/null

  clone2="$root_dir/clone2"
  git clone --quiet "$bare_remote" "$clone2"
  git -C "$clone2" config user.name "Harness Test"
  git -C "$clone2" config user.email "harness@test.local"
  git -C "$clone2" checkout main --quiet
  echo "remote-change" > "$clone2/remote.txt"
  git -C "$clone2" add remote.txt
  git -C "$clone2" commit -m "chore: remote update" --quiet
  git -C "$clone2" push origin main --quiet
  local remote_head
  remote_head=$(git -C "$clone2" rev-parse HEAD)
  git -C "$repo" pull --ff-only origin main --quiet
  assert_eq "$remote_head" "$(git -C "$repo" rev-parse HEAD)" "git pull --ff-only origin main must succeed"
  git -C "$ff_non_orig" pull --ff-only upstream main --quiet
  assert_eq "$remote_head" "$(git -C "$ff_non_orig" rev-parse HEAD)" "git pull --ff-only from non-origin remote must succeed"

  # 5. Remote-less local-only repo must remain unblocked
  local local_repo
  local_repo=$(make_temp_repo)
  echo "init" > "$local_repo/README.md"
  git -C "$local_repo" add README.md
  git -C "$local_repo" commit -m "chore: init" --quiet
  git -C "$local_repo" checkout -b "feat/local" --quiet
  echo "local-feat" > "$local_repo/f.txt"
  git -C "$local_repo" add f.txt
  git -C "$local_repo" commit -m "feat: local" --quiet
  git -C "$local_repo" checkout main --quiet
  jq -nc --arg ws "$local_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  git -C "$local_repo" commit --allow-empty -m "local main commit" --quiet
  git -C "$local_repo" merge --no-edit feat/local --quiet

  # 6a. Existing bash user hook (early exit 0 + stdin consumer) must be chained without .user file
  local repo_u1 hook_u1 marker_u1 rc_u1=0
  repo_u1=$(make_temp_repo)
  echo "init" > "$repo_u1/README.md"
  git -C "$repo_u1" add README.md
  git -C "$repo_u1" commit -m "chore: init" --quiet
  git -C "$repo_u1" remote add origin "$bare_remote"
  git -C "$repo_u1" fetch origin --quiet
  git -C "$repo_u1" checkout -B main origin/main --quiet
  hook_u1="$repo_u1/.git/hooks/reference-transaction"
  marker_u1="$root_dir/user-hook-ran.txt"
  cat <<EOF > "$hook_u1"
#!/usr/bin/env bash
read -r first_line
printf '%s|%s\n' "\${1:-}" "\$first_line" >> "$marker_u1"
exit 0
EOF
  chmod +x "$hook_u1"
  jq -nc --arg ws "$repo_u1" '{cwd: $ws}' | "$session_start" >/dev/null
  [ ! -e "${hook_u1}.user" ] || { echo "Must NEVER create reference-transaction.user" >&2; return 1; }
  assert_contains "$(cat "$hook_u1")" "ALPS-CC-HARNESS-USER-CHAIN" "Chained hook must carry user-chain marker"
  # Idempotent second call must not duplicate chain wrapper
  local chained_before chained_after
  chained_before=$(cat "$hook_u1")
  jq -nc --arg ws "$repo_u1" '{cwd: $ws}' | "$session_start" >/dev/null
  chained_after=$(cat "$hook_u1")
  assert_eq "$chained_before" "$chained_after" "Second session-start on chained hook must be idempotent"

  set +e
  local err_u1
  err_u1=$(git -C "$repo_u1" commit --allow-empty --no-verify -m "blocked after user hook" 2>&1 >/dev/null)
  rc_u1=$?
  set -e
  [ "$rc_u1" -ne 0 ] || { echo "Harness block must still enforce after user hook exit 0" >&2; return 1; }
  assert_contains "$err_u1" "[alps-cc-harness] Blocked local update to protected branch 'main'" "Chained user hook must emit harness stderr block"
  [ -s "$marker_u1" ] || { echo "User hook must have executed and recorded stdin" >&2; return 1; }
  assert_contains "$(cat "$marker_u1")" "prepared|" "User hook must receive phase and stdin line"
  # git >= 2.43 may report the symbolic HEAD (checked-out main) as the first ref line; older versions report refs/heads/main.
  grep -Eq ' (refs/heads/main|HEAD)$' "$marker_u1" || { echo "User hook must receive target ref line on stdin (refs/heads/main or HEAD)" >&2; return 1; }

  # 6b. User bash hook returning exit 7 must preserve exact exit code 7
  local repo_u2 hook_u2 rc_u2=0
  repo_u2=$(make_temp_repo)
  echo "init" > "$repo_u2/README.md"
  git -C "$repo_u2" add README.md
  git -C "$repo_u2" commit -m "chore: init" --quiet
  hook_u2="$repo_u2/.git/hooks/reference-transaction"
  cat <<'EOF' > "$hook_u2"
#!/usr/bin/env bash
exit 7
EOF
  chmod +x "$hook_u2"
  jq -nc --arg ws "$repo_u2" '{cwd: $ws}' | "$session_start" >/dev/null
  [ ! -e "${hook_u2}.user" ] || { echo "Must NEVER create reference-transaction.user" >&2; return 1; }
  set +e
  (cd "$repo_u2" && printf '0000000000000000000000000000000000000000 1111111111111111111111111111111111111111 refs/heads/main\n' | "$hook_u2" prepared)
  rc_u2=$?
  set -e
  assert_eq "7" "$rc_u2" "Chained user hook exit code 7 must be preserved"

  # 6b-2. User bash hook with set -e must abort on failing command without running subsequent lines
  local repo_sete hook_sete marker_sete out_sete rc_sete=0
  repo_sete=$(make_temp_repo)
  echo "init" > "$repo_sete/README.md"
  git -C "$repo_sete" add README.md
  git -C "$repo_sete" commit -m "chore: init" --quiet
  hook_sete="$repo_sete/.git/hooks/reference-transaction"
  marker_sete="$root_dir/sete-should-not-run.txt"
  cat <<EOF > "$hook_sete"
#!/usr/bin/env bash
set -e
false
echo SHOULD_NOT_RUN > "$marker_sete"
EOF
  chmod +x "$hook_sete"
  jq -nc --arg ws "$repo_sete" '{cwd: $ws}' | "$session_start" >/dev/null
  set +e
  out_sete=$(cd "$repo_sete" && printf '0000000000000000000000000000000000000000 1111111111111111111111111111111111111111 refs/heads/main\n' | "$hook_sete" prepared 2>&1)
  rc_sete=$?
  set -e
  [ "$rc_sete" -ne 0 ] || { echo "Chained user hook with set -e must fail on false (got rc=$rc_sete, out=$out_sete)" >&2; return 1; }
  [ ! -e "$marker_sete" ] || { echo "SHOULD_NOT_RUN must not execute when user hook has set -e" >&2; return 1; }

  # 6c. Non-POSIX python3 hook must be preserved untouched
  local repo_py hook_py py_orig py_after
  repo_py=$(make_temp_repo)
  hook_py="$repo_py/.git/hooks/reference-transaction"
  cat <<'EOF' > "$hook_py"
#!/usr/bin/env python3
import sys
sys.exit(0)
EOF
  chmod +x "$hook_py"
  py_orig=$(cat "$hook_py")
  jq -nc --arg ws "$repo_py" '{cwd: $ws}' | "$session_start" >/dev/null
  py_after=$(cat "$hook_py")
  assert_eq "$py_orig" "$py_after" "Non-POSIX python3 user hook must remain untouched"
  [ ! -e "${hook_py}.user" ] || { echo "Must NEVER create reference-transaction.user" >&2; return 1; }

  # 7. Plugin not enabled at project scope skips hook installation
  local repo_ign
  repo_ign=$(make_temp_repo)
  rm -rf "$repo_ign/.claude"
  jq -nc --arg ws "$repo_ign" '{cwd: $ws}' | "$session_start" >/dev/null
  [ ! -e "$repo_ign/.git/hooks/reference-transaction" ] || { echo "Unenabled repo must not receive reference-transaction hook" >&2; return 1; }

  # 8. Fail-closed git remote error & born-HEAD / SHA-256 zero-OID boundary checks
  local mock_remote_bin real_git_for_ref rc_rem_err=0 rem_err_out=""
  mock_remote_bin="$root_dir/mock-git-remote-fail"
  real_git_for_ref=$(command -v git)
  mkdir -p "$mock_remote_bin"
  cat <<EOF > "$mock_remote_bin/git"
#!/usr/bin/env bash
if [ "\${1:-}" = "remote" ]; then
  echo "fatal: remote inspection failed" >&2
  exit 128
fi
exec "$real_git_for_ref" "\$@"
EOF
  chmod +x "$mock_remote_bin/git"
  set +e
  rem_err_out=$(cd "$repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/main\n' | PATH="$mock_remote_bin:$PATH" "$hook_path" prepared 2>&1)
  rc_rem_err=$?
  set -e
  [ "$rc_rem_err" -ne 0 ] || { echo "git remote error must fail closed on refs/heads/main" >&2; return 1; }
  assert_contains "$rem_err_out" "failed to inspect git remotes"
  (cd "$repo" && printf '1111111111111111111111111111111111111111 2222222222222222222222222222222222222222 refs/heads/feat/x\n' | PATH="$mock_remote_bin:$PATH" "$hook_path" prepared)

  # Born HEAD with 40-zero and 64-zero old OID and missing remote-tracking ref must be blocked
  set +e
  (cd "$del_ref_repo" && printf '0000000000000000000000000000000000000000 1111111111111111111111111111111111111111 refs/heads/main\n' | "$del_ref_repo/.git/hooks/reference-transaction" prepared >/dev/null 2>&1)
  rc_rem_err=$?
  set -e
  [ "$rc_rem_err" -ne 0 ] || { echo "Born HEAD with 40-zero old OID and no remote tracking ref must be blocked" >&2; return 1; }
  set +e
  (cd "$del_ref_repo" && printf '0000000000000000000000000000000000000000000000000000000000000000 1111111111111111111111111111111111111111111111111111111111111111 refs/heads/main\n' | "$del_ref_repo/.git/hooks/reference-transaction" prepared >/dev/null 2>&1)
  rc_rem_err=$?
  set -e
  [ "$rc_rem_err" -ne 0 ] || { echo "Born HEAD with 64-zero sha256 old OID and no remote tracking ref must be blocked" >&2; return 1; }

  # Unborn HEAD with 64-zero sha256 old OID and configured remote without tracking refs must allow initial commit
  local unborn_sha256_repo
  unborn_sha256_repo=$(make_temp_repo)
  git -C "$unborn_sha256_repo" remote add origin "$bare_remote"
  jq -nc --arg ws "$unborn_sha256_repo" '{cwd: $ws}' | "$session_start" >/dev/null
  (cd "$unborn_sha256_repo" && printf '0000000000000000000000000000000000000000000000000000000000000000 1111111111111111111111111111111111111111111111111111111111111111 refs/heads/main\n' | "$unborn_sha256_repo/.git/hooks/reference-transaction" prepared)
}

test_reference_transaction_hook_installer_branches() {
  python3 - "$REPO_ROOT/scripts/lib" <<'PYEOF'
import os
import shutil
import stat
import sys
import tempfile
import subprocess
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import harness_core

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)

    def enable_plugin(d: Path) -> None:
        (d / ".claude").mkdir()
        (d / ".claude" / "settings.json").write_text('{"enabledPlugins":{"alps-cc-harness@alps-cc-harness":true}}', encoding="utf-8")

    # 1. not_git
    non_git = base / "non_git"
    non_git.mkdir()
    enable_plugin(non_git)
    assert harness_core.ensure_reference_transaction_hook(non_git) == "not_git"

    def make_repo(name: str, enabled: bool = True) -> Path:
        r = base / name
        r.mkdir()
        subprocess.run(["git", "init", "--quiet", str(r)], check=True)
        if enabled:
            enable_plugin(r)
        return r

    # 2. ignored (plugin not enabled at project scope)
    ign = make_repo("ign", enabled=False)
    assert harness_core.ensure_reference_transaction_hook(ign) == "ignored"

    # 3. installed -> unchanged (with chmod repair on 0644) -> updated (preserving surrounding comments)
    r1 = make_repo("r1")
    assert harness_core.ensure_reference_transaction_hook(r1) == "installed"
    hook1 = r1 / ".git" / "hooks" / "reference-transaction"
    assert os.access(hook1, os.X_OK)
    os.chmod(hook1, 0o644)
    assert harness_core.ensure_reference_transaction_hook(r1) == "unchanged"
    assert hook1.stat().st_mode & stat.S_IXUSR

    # Stale block between START and END markers gets updated while custom comment outside stays
    stale_text = (
        "#!/usr/bin/env bash\n"
        "# user prefix comment\n"
        f"{harness_core.REFERENCE_TRANSACTION_START_MARKER}\n"
        "echo stale\n"
        f"{harness_core.REFERENCE_TRANSACTION_END_MARKER}\n"
        "# user suffix comment\n"
    )
    hook1.write_text(stale_text, encoding="utf-8")
    assert harness_core.ensure_reference_transaction_hook(r1) == "updated"
    updated_text = hook1.read_text(encoding="utf-8")
    assert "# user prefix comment" in updated_text
    assert "# user suffix comment" in updated_text
    assert "echo stale" not in updated_text
    assert harness_core._build_reference_transaction_harness_block() in updated_text
    assert not list((r1 / ".git" / "hooks").glob("*.tmp.*"))

    # Upgrade path: current block present without unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT -> updated
    hook1.write_text(f"#!/usr/bin/env bash\n{harness_core._build_reference_transaction_harness_block()}\n", encoding="utf-8")
    assert harness_core.ensure_reference_transaction_hook(r1) == "updated"
    assert "unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT" in hook1.read_text(encoding="utf-8")

    # Legacy chained hook upgrade: _HARNESS_REF_TX_BUFFERED=1 without unset/pid:$$ -> updated with unset + pid:$$
    r_leg = make_repo("r_leg")
    hleg = r_leg / ".git" / "hooks" / "reference-transaction"
    hleg.write_text(
        "#!/usr/bin/env bash\n"
        f"{harness_core._REFERENCE_TRANSACTION_USER_CHAIN_MARKER}\n"
        "_HARNESS_REF_TX_BUFFERED=1\n"
        '_HARNESS_REF_TX_INPUT="$(cat)"\n'
        "(\n:\n) <<< \"$_HARNESS_REF_TX_INPUT\"\n"
        f"{harness_core._build_reference_transaction_harness_block()}\n",
        encoding="utf-8",
    )
    os.chmod(hleg, 0o755)
    assert harness_core.ensure_reference_transaction_hook(r_leg) == "updated"
    leg_text = hleg.read_text(encoding="utf-8")
    assert "unset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT" in leg_text
    assert '_HARNESS_REF_TX_BUFFERED="pid:$$"' in leg_text
    assert harness_core.ensure_reference_transaction_hook(r_leg) == "unchanged"

    # Binary no-shebang file (Mach-O/ELF with NUL byte) must be preserved untouched
    r_bin = make_repo("r_bin")
    hbin = r_bin / ".git" / "hooks" / "reference-transaction"
    bin_bytes = b"\x7fELF\x00\x01\x02binary"
    hbin.write_bytes(bin_bytes)
    os.chmod(hbin, 0o755)
    assert harness_core.ensure_reference_transaction_hook(r_bin) == "user_hook_preserved"
    assert hbin.read_bytes() == bin_bytes

    # 4. hook_path is a directory or hooks dir is a symlink -> user_hook_preserved
    r_dir = make_repo("r_dir")
    (r_dir / ".git" / "hooks" / "reference-transaction").mkdir(parents=True)
    assert harness_core.ensure_reference_transaction_hook(r_dir) == "user_hook_preserved"

    r_sym_dir = make_repo("r_sym_dir")
    ext_hooks = base / "ext_hooks"
    ext_hooks.mkdir()
    hooks_p = r_sym_dir / ".git" / "hooks"
    if hooks_p.exists():
        shutil.rmtree(hooks_p)
    hooks_p.symlink_to(ext_hooks)
    assert harness_core.ensure_reference_transaction_hook(r_sym_dir) == "user_hook_preserved"

    # 5. Shebang variants (executable 0755): #!/bin/sh, #!/usr/bin/env -S bash, no-shebang, empty body, corrupt START-only -> chained; #!/bin/zsh or 0644 non-exec -> user_hook_preserved
    for name, content in [
        ("sh", "#!/bin/sh\necho sh_hook\n"),
        ("env_s", "#!/usr/bin/env -S bash\necho env_s_hook\n"),
        ("no_shebang", "echo no_shebang_hook\n"),
        ("empty", "#!/usr/bin/env bash\n\n"),
        ("corrupt_marker", f"#!/usr/bin/env bash\n{harness_core.REFERENCE_TRANSACTION_START_MARKER}\necho missing_end\n"),
    ]:
        rx = make_repo(f"r_{name}")
        hx = rx / ".git" / "hooks" / "reference-transaction"
        hx.write_text(content, encoding="utf-8")
        os.chmod(hx, 0o755)
        assert harness_core.ensure_reference_transaction_hook(rx) == "chained", name
        chained = hx.read_text(encoding="utf-8")
        assert harness_core._REFERENCE_TRANSACTION_USER_CHAIN_MARKER in chained
        if name == "empty":
            assert "\n:\n" in chained
        assert harness_core.ensure_reference_transaction_hook(rx) == "unchanged", f"re-run {name}"
        subprocess.run(["bash", "-n", str(hx)], check=True)
        assert not (rx / ".git" / "hooks" / "reference-transaction.user").exists()

    r_nonexec_user = make_repo("r_nonexec_user")
    hne = r_nonexec_user / ".git" / "hooks" / "reference-transaction"
    hne.write_text("#!/usr/bin/env bash\necho disabled_user_hook\n", encoding="utf-8")
    os.chmod(hne, 0o644)
    assert harness_core.ensure_reference_transaction_hook(r_nonexec_user) == "user_hook_preserved"
    assert not (hne.stat().st_mode & stat.S_IXUSR)

    r_zsh = make_repo("r_zsh")
    hz = r_zsh / ".git" / "hooks" / "reference-transaction"
    hz.write_text("#!/bin/zsh\necho zsh_hook\n", encoding="utf-8")
    os.chmod(hz, 0o755)
    assert harness_core.ensure_reference_transaction_hook(r_zsh) == "user_hook_preserved"
    assert hz.read_text(encoding="utf-8") == "#!/bin/zsh\necho zsh_hook\n"

    # 6. Symlink hook path must not be overwritten or followed
    r_sym = make_repo("r_sym")
    sym_target = base / "sym_target.sh"
    sym_target.write_text("#!/usr/bin/env bash\necho keep\n", encoding="utf-8")
    hsym = r_sym / ".git" / "hooks" / "reference-transaction"
    hsym.symlink_to(sym_target)
    assert harness_core.ensure_reference_transaction_hook(r_sym) == "user_hook_preserved"
    assert hsym.is_symlink()
    assert sym_target.read_text(encoding="utf-8") == "#!/usr/bin/env bash\necho keep\n"

    # 7. Inverted sentinel markers (END before START) on executable hook -> chained without ValueError
    r_inv = make_repo("r_inv")
    hinv = r_inv / ".git" / "hooks" / "reference-transaction"
    hinv.write_text(
        f"#!/usr/bin/env bash\n{harness_core.REFERENCE_TRANSACTION_END_MARKER}\n{harness_core.REFERENCE_TRANSACTION_START_MARKER}\n",
        encoding="utf-8",
    )
    os.chmod(hinv, 0o755)
    assert harness_core.ensure_reference_transaction_hook(r_inv) == "chained"
    assert harness_core.ensure_reference_transaction_hook(r_inv) == "unchanged"
    subprocess.run(["bash", "-n", str(hinv)], check=True)

    # 8. _write_hook_atomic rollback preserves original bytes and cleans up temp files on OSError
    r_rb = make_repo("r_rb")
    hrb = r_rb / ".git" / "hooks" / "reference-transaction"
    orig_bytes = b"#!/usr/bin/env bash\necho original\n"
    hrb.write_bytes(orig_bytes)
    for fn_name in ("replace", "chmod"):
        orig_fn = getattr(os, fn_name)
        def _boom(*args, **kwargs):
            raise OSError(f"injected {fn_name} failure")
        setattr(os, fn_name, _boom)
        try:
            raised = False
            try:
                harness_core._write_hook_atomic(hrb, "#!/usr/bin/env bash\necho new\n")
            except OSError:
                raised = True
            assert raised, f"Expected OSError from os.{fn_name}"
        finally:
            setattr(os, fn_name, orig_fn)
        assert hrb.read_bytes() == orig_bytes
        assert not list((r_rb / ".git" / "hooks").glob("*.tmp.*"))

    # 9. Concurrent thread calls to ensure_reference_transaction_hook via Barrier(2) inside os.replace must use distinct mkstemp files
    import threading
    r_conc = make_repo("r_conc")
    barrier = threading.Barrier(2)
    replace_barrier = threading.Barrier(2)
    orig_replace_conc = os.replace
    seen_tmp_srcs = []
    seen_lock = threading.Lock()
    results = []
    errors = []
    def tracked_replace(src, dst):
        with seen_lock:
            seen_tmp_srcs.append(str(src))
        replace_barrier.wait(timeout=5)
        return orig_replace_conc(src, dst)
    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(harness_core.ensure_reference_transaction_hook(r_conc))
        except Exception as exc:
            errors.append(exc)
    os.replace = tracked_replace
    try:
        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start(); t2.start()
        t1.join(); t2.join()
    finally:
        os.replace = orig_replace_conc
    assert not errors, errors
    assert len(results) == 2
    assert set(results) <= {"installed", "unchanged"}, results
    assert len(seen_tmp_srcs) == 2 and seen_tmp_srcs[0] != seen_tmp_srcs[1], f"Expected 2 distinct mkstemp files, got {seen_tmp_srcs}"
    conc_hook = r_conc / ".git" / "hooks" / "reference-transaction"
    expected_standalone = (
        "#!/usr/bin/env bash\nunset _HARNESS_REF_TX_BUFFERED _HARNESS_REF_TX_INPUT\n"
        + harness_core._build_reference_transaction_harness_block()
        + "\n"
    )
    assert conc_hook.read_text(encoding="utf-8") == expected_standalone
    assert conc_hook.stat().st_mode & stat.S_IXUSR
    assert not list((r_conc / ".git" / "hooks").glob("*.tmp.*"))
PYEOF
}

test_git_failure_and_timeout_paths_fail_closed() {
  [ -x "$PRE_COMMAND_GUARD" ] || { echo "pre-command-guard.sh missing: $PRE_COMMAND_GUARD" >&2; return 1; }
  export HARNESS_DISABLE_DAEMON=1

  local real_git root_dir shim_dir repo out
  real_git=$(command -v git)
  root_dir=$(mktemp -d "${TMPDIR:-/tmp}/harness-gitfail.XXXXXX")
  echo "$root_dir" >> "$_HARNESS_TEMP_TRACKER"
  shim_dir="$root_dir/shim-bin"
  mkdir -p "$shim_dir"

  repo=$(make_temp_repo)
  echo "init" > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -m "chore: init" --quiet
  git -C "$repo" checkout -b "feat/fail" --quiet
  mkdir -p "$repo/docs/walkthroughs"
  cat <<'EOF' > "$repo/docs/walkthroughs/2026-12-02-fail.md"
# Walkthrough
## 1. Mimari
```mermaid
flowchart TD
  A --> B
```
```mermaid
flowchart TD
  C --> D
```
## Dosya Bazlı Değişiklik Analizi
### `docs/note.md` — [ÜRETİLDİ] (`Test`)
- **Ne Değişti / Ne Üretildi?:** Git hata ve zaman aşımı yollarını doğrulamak için test dokümanı üretildi.
- **Neden Değişti / Neden Üretildi?:** allowedFiles diff hatası testini yalıtımlı olarak çalıştırmak için eklendi.
## Somut Doğrulama Kanıtları
- `bash tests/run-all.sh` — 9/9 PASS
## Teknik Terimler Sözlüğü
| Terim | Açıklama |
| :--- | :--- |
| **Test** | Deneme |
EOF
  cat <<'EOF' > "$repo/docs/note.md"
# Note
## Teknik Terimler Sözlüğü
| Terim | Açıklama |
| :--- | :--- |
| **Test** | Deneme |
EOF
  git -C "$repo" add docs/
  git -C "$repo" commit -m "docs: walkthrough" --quiet

  local fail_flag="$root_dir/fail-mode" diff_count_file="$root_dir/diff-count"
  cat <<EOF > "$shim_dir/git"
#!/usr/bin/env bash
mode=""
[ -f "$fail_flag" ] && mode=\$(cat "$fail_flag")
sub=""
for a in "\$@"; do
  case "\$a" in
    -C) ;;
    *)
      if [ "\${prev:-}" = "-C" ]; then
        prev=""
        continue
      fi
      case "\$a" in
        -*) ;;
        *) sub="\$a"; break ;;
      esac
      ;;
  esac
  prev="\$a"
done
if [ "\$mode" = "timeout-remote" ] && [ "\$sub" = "remote" ]; then
  sleep 2
  exit 1
fi
if [ "\$mode" = "fail-remote" ] && [ "\$sub" = "remote" ]; then
  echo "injected remote failure" >&2
  exit 1
fi
if [ "\$mode" = "fail-diff" ] && [ "\$sub" = "diff" ]; then
  echo "injected diff failure" >&2
  exit 1
fi
if [ "\$mode" = "fail-status" ] && [ "\$sub" = "status" ]; then
  echo "injected status failure" >&2
  exit 1
fi
if [ "\$mode" = "fail-allowed-diff" ] && [ "\$sub" = "diff" ]; then
  cnt=0
  [ -f "$diff_count_file" ] && cnt=\$(cat "$diff_count_file")
  cnt=\$((cnt + 1))
  printf '%s' "\$cnt" > "$diff_count_file"
  if [ "\$cnt" -ge 3 ]; then
    echo "injected allowedFiles diff failure" >&2
    exit 1
  fi
fi
exec "$real_git" "\$@"
EOF
  chmod +x "$shim_dir/git"

  # 1. _run_git timeout (rc 124) on remote check -> fail closed on git push & git merge on main
  git -C "$repo" checkout main --quiet
  printf 'timeout-remote' > "$fail_flag"
  out=$(PATH="$shim_dir:$PATH" HARNESS_GIT_TIMEOUT_SEC=1 jq -nc --arg ws "$repo" --arg cmd "git push" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" HARNESS_GIT_TIMEOUT_SEC=1 "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Timeout on git remote check must deny git push"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Unable to verify git remotes"

  printf 'fail-remote' > "$fail_flag"
  out=$(jq -nc --arg ws "$repo" --arg cmd "git merge feat/fail" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Failure on git remote check must deny git merge"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Unable to verify git remotes"

  git -C "$repo" checkout feat/fail --quiet
  out=$(jq -nc --arg ws "$repo" --arg cmd "git push origin main" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "Failure on git remote check must deny explicit git push origin main from feature branch"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "Unable to verify git remotes"
  git -C "$repo" checkout main --quiet

  # 2. Merge diff failure -> fail closed
  printf 'fail-diff' > "$fail_flag"
  out=$(jq -nc --arg ws "$repo" --arg cmd "git merge feat/fail" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git diff failure during local merge must deny"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "unable to inspect branch diff"

  # 3. PR create on branch with unresolvable base branch (no main/master) -> deny
  rm -f "$fail_flag"
  local nobase_repo
  nobase_repo=$(make_temp_repo)
  git -C "$nobase_repo" checkout -b "feat/nobase" --quiet
  echo "x" > "$nobase_repo/x.txt"
  git -C "$nobase_repo" add x.txt
  git -C "$nobase_repo" commit -m "feat: nobase" --quiet
  out=$(jq -nc --arg ws "$nobase_repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "gh pr create without base branch must deny"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "cannot resolve base branch"

  # 4. PR create on git status failure and git diff failure -> deny
  git -C "$repo" checkout "feat/fail" --quiet
  printf 'fail-status' > "$fail_flag"
  out=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git status failure in gh pr create must deny"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "unable to verify working tree status"

  printf 'fail-diff' > "$fail_flag"
  out=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "git diff failure in gh pr create must deny"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "unable to inspect PR diff"

  # 5. PR create with stamps present + allowedFiles check when allowedFiles git diff fails -> deny
  rm -f "$fail_flag"
  "$REPO_ROOT/scripts/stamp-gate.sh" pr-review --verdict PASS --critical 0 --important 0 --provider agy-cli --model opus --allow-file "docs/note.md" --workspace "$repo" >/dev/null
  stamp_mutation_pass "$repo"
  rm -f "$diff_count_file"
  printf 'fail-allowed-diff' > "$fail_flag"
  out=$(jq -nc --arg ws "$repo" --arg cmd "gh pr create --fill" \
    '{cwd: $ws, tool_name: "Bash", tool_input: {command: $cmd}}' \
    | PATH="$shim_dir:$PATH" "$PRE_COMMAND_GUARD")
  assert_json_field "$out" '.hookSpecificOutput.permissionDecision // "allow"' "deny" "allowedFiles git diff failure must deny"
  assert_contains "$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""')" "unable to verify allowedFiles scope"
}

run_tests "$@"
