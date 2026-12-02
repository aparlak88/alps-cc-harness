# Faz C — Uzak Repo Kapısı ve Sunucu Tarafı Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ajanın GitHub'a yalnızca kapıları doğrulayan harness araçlarıyla ulaşmasını sağlamak; imzalı attestation, `harness-gates` CI doğrulaması, public repolarda ruleset ve private repolarda `main` koruma Action'ını kurmak.

**Architecture:** `harness init` sandbox ağ ayarlarında GitHub alan adlarını reddeder; Bash'ten push/PR/merge işletim sistemi düzeyinde imkânsız olur. `harness_sync/push/pr_create/pr_merge` MCP araçları (sandbox dışında, kullanıcının `gh`/`git` kimliğiyle) kapıları doğrular. `harness_attest` damgaların HMAC ile imzalı özetini repo içine yazar; CI aynı Python paketini sabit bir tag'den çekip `harness ci-verify` ile doğrular.

**Tech Stack:** Python 3.10+ stdlib (`hmac`, `hashlib`, `secrets`), `git`, `gh`, GitHub Actions, GitHub REST API (rulesets, commits→pulls, check-runs).

**Spec:** `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md` (4, 6.2, 6.4, 6.7, 6.8, 9)

**Önkoşul:** Faz A ve B merge edilmiş olmalı. Kullanılan arayüzler: `prgate.missing`, `stamps.status/write`, `treesha.compute/is_clean`, `oracle.state/uncovered`, `walkthrough.validate/find`, `repoconfig.load/config_hash`, `mcp_server.tool/resolve_ctx`, `init.run`, `enforcement.check/REQUIRED_DENY_RULES/REQUIRED_ASK_RULES`, `gates.bash`, `doctor.run`.

## Global Constraints

- Faz A ve B'nin Global Constraints maddeleri geçerlidir.
- Reddedilen alan adları (`sandbox.network.deniedDomains`): `github.com`, `api.github.com`, `uploads.github.com`, `codeload.github.com`, `objects.githubusercontent.com`, `raw.githubusercontent.com`.
- Attestation yolu: `.harness/attestations/<branch_slug>.json`; imza: HMAC-SHA256, anahtar `config_root()/keys/<repo_id>` (32 bayt, hex, izin 600), GitHub secret adı `HARNESS_ATTEST_KEY`.
- İmzalanan içerik: `signature` alanı hariç nesnenin `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)` UTF-8 baytları.
- CI kontrol adı: `harness-gates`. Workflow dosyaları: `.github/workflows/harness-gates.yml`, `.github/workflows/harness-main-guard.yml`.
- CI, plugin'i `https://github.com/aparlak88/alps-cc-harness` reposundan `v<__version__>` tag'iyle çeker (Faz C sonunda `0.3.0`).
- Merge yöntemi varsayılanı `squash`; `.harness/config.json` → `merge.method` ile `merge|squash|rebase`.
- Ruleset adı: `alps-cc-harness main`.

## Review Focus

1. **PR açıldıktan sonra yeni commit:** `harness_pr_merge`, PR'ın baş commit'i attestation'ın imzaladığı `codeTreeSha` ile eşleşmiyorsa reddetmeli (yerel `pr-audit.json` eski commit'e ait olabilir). (Task 3.)
2. **Kullanıcının kendi doğrudan push'u (private repo):** `main` koruma Action'ı bunu da revert PR'ı ile işaretler; döngü yaratmamalı (revert PR'ının kendisi Action'ı tekrar tetiklememeli). (Task 6.)
3. **Repo GitHub'da değil (remote yok veya GitLab):** `harness_push`/`harness_pr_create` anlaşılır hata vermeli; `harness init` ruleset/secret adımlarını atlayıp uyarmalı, çökmemeli. (Task 2, Task 3.)
4. **`gh` oturumu yok/süresi dolmuş:** MCP araçları `gh auth status` hatasını kullanıcıya iletmeli, kısmi işlem (push edilmiş ama PR açılmamış) durumunu açıkça söylemeli. (Task 3.)
5. **Squash merge sonrası koruma:** `main`'deki squash commit'i, PR'ın baş commit'ine değil merge commit'ine sahip; `main` koruma Action'ı ilişkili PR'ı `commits/{sha}/pulls` ile bulup `harness-gates`'i PR'ın baş SHA'sında aramalı. (Task 6.)

---

### Task 1: Attestation üretimi ve doğrulaması

**Files:**
- Create: `lib/alps_harness/attest.py`, `tests/test_attest.py`
- Modify: `lib/alps_harness/mcp_server.py` (`harness_attest`), `lib/alps_harness/prgate.py` (`missing` → attestation kontrolü)

**Interfaces:**
- Produces:
  - `attest.key_path(repo_id: str) -> Path`; `attest.ensure_key(repo_id) -> bytes` (yoksa `secrets.token_hex(32)` yazar, `0o600`); `attest.load_key(repo_id) -> bytes | None`.
  - `attest.build(store, ctx) -> dict` — şema:
    ```json
    {"schema": 1, "branch": "feat/x", "codeTreeSha": "...", "configHash": "...|null",
     "route": "small_change",
     "stamps": {"canon-pass": {...}, "security-pass": {...}, "tdd-pass": {...}, "tests-pass": {...}, "mutation-pass": {...}, "ui-pass": {...}},
     "oracle": {"files": {"tests/acceptance/a.test.py": "<sha256>"}, "criteria": {"AC-1": ["..."]}},
     "clarifications": {"total": 3, "open": 0},
     "walkthrough": "docs/walkthroughs/2026-12-10-x.md",
     "createdAt": "ISO"}
    ```
    Her damga özeti yalnız `verdict, critical, important, provider, model, score, threshold, codeTreeSha, stampedAt` alanlarını taşır (var olanlar).
  - `attest.sign(data: dict, key: bytes) -> dict` — `signature` (hex) ekler.
  - `attest.verify_signature(data: dict, key: bytes) -> bool` — `hmac.compare_digest`.
  - `attest.write(store, ctx) -> Path` — `prgate.missing` (attestation kontrolü hariç) boş değilse `AttestError(missing)`; aksi halde `.harness/attestations/<slug>.json` (2 boşluk girinti, sonda yeni satır).
  - Araç `harness_attest(path?)` → yazılan yol + "commit this file, then call harness_push and harness_pr_create".
  - `prgate.missing` ek madde (en sonda): HEAD ağacındaki attestation dosyası yok → `"attestation not committed"`; içerik `attest.sign(attest.build(...))` ile `createdAt` ve `signature` hariç eşit değil → `"attestation out of date; run harness_attest"`; imza geçersiz → `"attestation signature invalid"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_sign_verify_roundtrip(self):
    k = b"0" * 32; d = attest.sign({"a": 1, "ü": "ş"}, k)
    self.assertTrue(attest.verify_signature(d, k))
    d["a"] = 2; self.assertFalse(attest.verify_signature(d, k))

def test_key_file_private(self):
    attest.ensure_key("abc"); self.assertEqual(attest.key_path("abc").stat().st_mode & 0o777, 0o600)

def test_attest_requires_gates(self):
    repo = self.small_change_ready_repo()
    res = self.call_tool(repo, "harness_attest", {}); self.assertTrue(res["isError"])

def test_attest_then_commit_keeps_stamps_fresh(self):
    repo = self.small_change_ready_repo(); self.fill_all_stamps(repo)
    self.call_tool(repo, "harness_attest", {}); self.commit_all(repo, "attest")
    self.assertEqual(prgate.missing(*self.store_ctx(repo)), [])

def test_hand_edited_attestation_rejected(self):
    ...; p = next((repo / ".harness/attestations").glob("*.json")); d = json.loads(p.read_text()); d["stamps"]["security-pass"]["critical"] = 0; d["route"] = "quick_fix"
    p.write_text(json.dumps(d)); self.commit_all(repo, "tamper")
    self.assertIn("attestation", " ".join(prgate.missing(*self.store_ctx(repo))))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add signed attestation of branch stamps"`

---

### Task 2: `harness init` genişletmesi (ağ, ask kuralları, anahtar, secret, workflow, ruleset)

**Files:**
- Modify: `lib/alps_harness/init.py`, `lib/alps_harness/enforcement.py`, `tests/test_init.py`, `tests/test_enforcement.py`
- Create: `templates/workflows/harness-gates.yml`, `templates/workflows/harness-main-guard.yml`, `lib/alps_harness/ghsetup.py`, `tests/test_ghsetup.py`

**Interfaces:**
- Produces:
  - `enforcement.DENIED_DOMAINS` (Global Constraints listesi); `enforcement.check` ek problemler: `sandbox.network.deniedDomains` eksik alan adı; `.github/workflows/harness-gates.yml` yok veya içeriği `render_workflow("harness-gates")` ile aynı değil.
  - `init.run(repo_root, *, gh: GhClient | None = None, assume_yes: bool = False) -> list[str]` ek adımlar:
    1. `settings.json`: `sandbox.network.deniedDomains` ∪ `DENIED_DOMAINS` (`permissions.ask` kuralları Faz B Task 9'da eklendi).
    2. `.harness/config.json` yoksa `templates/harness-config.json`'dan kopyala.
    3. `attest.ensure_key(repo_id)`.
    4. Workflow'lar: `render_workflow(name: str) -> str` şablondaki `{{HARNESS_REF}}` → `v<__version__>`; `harness-gates.yml` her zaman, `harness-main-guard.yml` yalnız repo private ise yazılır.
    5. `gh` varsa ve `origin` GitHub'ı gösteriyorsa (`ghsetup.repo_info`): `HARNESS_ATTEST_KEY` secret'ı (`assume_yes` değilse `input()` ile onay sorulur); public ise ruleset (`ghsetup.ensure_ruleset`). `origin` yoksa/GitHub değilse bu adımlar atlanır ve listeye `"skipped GitHub setup: <neden>"` eklenir.
  - `ghsetup.GhClient` — `run(args: list[str], input: str | None = None) -> subprocess.CompletedProcess` (gerçek: `gh` ikilisi; testte sahte).
  - `ghsetup.repo_info(gh) -> dict | None` — `gh repo view --json nameWithOwner,visibility,defaultBranchRef`.
  - `ghsetup.set_secret(gh, owner_repo: str, key_hex: str) -> None` — `gh secret set HARNESS_ATTEST_KEY --repo <o/r>` stdin'den.
  - `ghsetup.ensure_ruleset(gh, owner_repo) -> bool` — `gh api repos/<o/r>/rulesets` listesinde ad varsa `False`; yoksa `POST` ile oluşturur, `True`. Gövde:
    ```json
    {"name": "alps-cc-harness main", "target": "branch", "enforcement": "active",
     "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
     "rules": [{"type": "deletion"}, {"type": "non_fast_forward"},
               {"type": "pull_request", "parameters": {"required_approving_review_count": 0, "dismiss_stale_reviews_on_push": false, "require_code_owner_review": false, "require_last_push_approval": false, "required_review_thread_resolution": false}},
               {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": true, "required_status_checks": [{"context": "harness-gates"}]}}]}
    ```
  - `templates/workflows/harness-gates.yml`: `on: pull_request` (tüm dallar), `permissions: {contents: read, pull-requests: read}`, tek job adı **`harness-gates`**: `actions/checkout` (`fetch-depth: 0`, `ref: ${{ github.event.pull_request.head.sha }}`), `actions/setup-python` (`3.12`), `git clone --depth 1 --branch {{HARNESS_REF}} https://github.com/aparlak88/alps-cc-harness "$RUNNER_TEMP/h"`, `python3 "$RUNNER_TEMP/h/bin/harness" ci-verify --base "${{ github.event.pull_request.base.sha }}" --head "${{ github.event.pull_request.head.sha }}" --branch "${{ github.head_ref }}"`, `env: HARNESS_ATTEST_KEY: ${{ secrets.HARNESS_ATTEST_KEY }}`. Tüm `uses:` öğeleri tam commit SHA'sına sabitlenir (sürüm yorumu ile).
  - `templates/workflows/harness-main-guard.yml`: Task 6'da doldurulur (bu görevde iskelet).

- [ ] **Step 1: Write the failing tests**

```python
def test_init_network_and_ask_rules(self):
    repo = self.make_repo("feat/s"); init.run(repo, gh=None)
    s = json.loads((repo / ".claude/settings.json").read_text())
    self.assertTrue(set(enforcement.DENIED_DOMAINS) <= set(s["sandbox"]["network"]["deniedDomains"]))
    self.assertTrue(set(enforcement.REQUIRED_ASK_RULES) <= set(s["permissions"]["ask"]))
    self.assertIn("v0.3.0", (repo / ".github/workflows/harness-gates.yml").read_text())

def test_init_public_creates_ruleset_once(self):
    gh = FakeGh(visibility="PUBLIC"); repo = self.github_repo()
    init.run(repo, gh=gh, assume_yes=True); init.run(repo, gh=gh, assume_yes=True)
    self.assertEqual(gh.count("api", "POST", "rulesets"), 1)
    self.assertFalse((repo / ".github/workflows/harness-main-guard.yml").exists())

def test_init_private_installs_guard(self):
    gh = FakeGh(visibility="PRIVATE"); repo = self.github_repo(); init.run(repo, gh=gh, assume_yes=True)
    self.assertTrue((repo / ".github/workflows/harness-main-guard.yml").exists())
    self.assertEqual(gh.count("api", "POST", "rulesets"), 0)

def test_init_non_github_skips(self):
    repo = self.make_repo("feat/s"); changes = init.run(repo, gh=FakeGh(no_repo=True), assume_yes=True)
    self.assertTrue(any(c.startswith("skipped GitHub setup") for c in changes))

def test_secret_value_not_in_output(self): ...   # run_harness("init", "--yes") stdout anahtar hex'ini içermez
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement (`bin/harness init` → `--yes` bayrağı). **Step 4:** → PASS.
- [ ] **Step 5: Verify against GitHub docs** — Rulesets REST gövdesindeki kural tiplerini ve `~DEFAULT_BRANCH` biçimini GitHub REST dokümanından ("Create a repository ruleset") teyit et; workflow'daki `uses:` SHA'larını güncel sürümlerden al.
- [ ] **Step 6: Commit** — `git commit -m "feat: extend init with GitHub-denied network, ask rules, key, secret, workflows, and ruleset"`

---

### Task 3: Uzak repo MCP araçları ve Bash yönlendirmesi

**Files:**
- Create: `lib/alps_harness/remote.py`, `tests/test_remote.py`
- Modify: `lib/alps_harness/mcp_server.py`, `lib/alps_harness/gates/bash.py`, `lib/alps_harness/prgate.py` (Faz B'deki `on_post_bash` ve Bash `gh pr create` kuralı kaldırılır)

**Interfaces:**
- Consumes: `prgate.missing`, `attest.*`, `repoconfig.load`
- Produces (`remote.py`; her fonksiyon `gh: GhClient`, `git` çağrıları `gitinfo._git` ile):
  - `harness_sync(op: "fetch"|"pull", path?)` — `fetch`: `git fetch --prune origin`; `pull`: yalnız fast-forward (`git pull --ff-only`); korunan dalda da serbest.
  - `harness_push(path?)` — geçerli dal korunan ise veya detached ise hata; `git push -u origin <dal>` (force yok). Ağaç temiz değilse hata.
  - `harness_pr_create(title: str, body: str, base?: str, path?)` — `prgate.missing` boş değilse hata (liste ile); uzak dal yerel HEAD ile aynı değilse `"push first (harness_push)"`; `gh pr create --title --body --base <base|varsayılan> --head <dal>`; çıktıdan PR numarası; `pr-audit-pending.json` = `{"pr", "url", "sessionId": null, "headSha": HEAD, "blocks": 0}`; dönüş: URL + "dispatch the pr-auditor agent for PR #n". (`sessionId` MCP'de bilinmediği için `null`; `prgate.on_stop` `null` olanı her oturumda geçerli sayar.)
  - `harness_pr_merge(number: int, path?)` — kontroller (her biri ayrı hata metni): `pr-audit.json` bu PR için `PASS` ve `critical == important == 0`; `gh pr view <n> --json headRefOid,state,statusCheckRollup,mergeable` → `state == "OPEN"`, `headRefOid` == yerel HEAD, `statusCheckRollup` içinde `harness-gates` `SUCCESS` ve hiçbir kontrol `FAILURE`/`PENDING` değil; `mergeable != "CONFLICTING"`. Hepsi geçerse `gh pr merge <n> --<method> --delete-branch`. (Kullanıcı onayı `permissions.ask` ile Claude Code tarafından istenir.)
  - `gates.bash` yeni kurallar (Faz B'deki `gh pr create` kuralının yerine): `git push|fetch|pull|clone|ls-remote` (uzak adres GitHub ise veya `origin`) → `deny("network to GitHub is blocked in the sandbox; use harness_push / harness_sync")`; `gh pr create|merge|edit|close|ready|review|comment`, `gh api` (yöntem `GET` değilse veya belirtilmemiş ve `-f/-F/--input` varsa), `gh repo`, `gh release`, `gh secret`, `gh workflow run`, `gh ruleset` → `deny("GitHub writes go through harness tools")`. `gh pr view|list|checks|diff`, `gh api` GET → izin (ağ yine de engelli olabilir; ret mesajı yanıltmasın diye izin verilir, çalışmazsa Claude ağ hatasını görür).

- [ ] **Step 1: Write the failing tests** (sahte `GhClient`, yerel `origin` için çıplak bir `git init --bare` uzak repo)

```python
def test_push_refuses_main(self):
    repo = self.with_bare_origin(self.active_repo("main"))
    self.assertTrue(self.call_tool(repo, "harness_push", {})["isError"])

def test_push_feature(self):
    repo = self.with_bare_origin(self.active_repo("feat/a")); self.commit_file(repo, "x.md", "x")
    self.assertFalse(self.call_tool(repo, "harness_push", {})["isError"])
    self.assertEqual(git(self.origin(repo), "rev-parse", "feat/a"), git(repo, "rev-parse", "HEAD"))

def test_pr_create_requires_gates_and_push(self): ...
def test_pr_create_writes_pending(self): ...       # FakeGh "https://github.com/o/r/pull/9"
def test_merge_checks(self):
    for rollup, expect in [([{"name": "harness-gates", "conclusion": "SUCCESS"}], False),
                           ([{"name": "harness-gates", "conclusion": "FAILURE"}], True),
                           ([], True)]:
        with self.subTest(rollup=rollup): ...
def test_merge_head_mismatch(self): ...            # Review Focus 1
def test_gh_auth_failure_reported(self): ...       # Review Focus 4
def test_bash_redirects(self):
    repo = self.active_repo("feat/a")
    self.assertDenied(self.bash("git push origin feat/a", repo), "harness_push")
    self.assertDenied(self.bash("gh pr create -t t -b b", repo), "harness tools")
    self.assertDenied(self.bash("gh api repos/o/r/pulls -f title=x", repo), "harness tools")
    self.assertIsNone(self.bash("gh pr view 3", repo))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: route push, PR creation, and merge through gated harness tools"`

---

### Task 4: GitHub MCP yazma araçlarının reddi

**Files:**
- Create: `lib/alps_harness/gates/github_mcp.py`, `tests/test_gate_github_mcp.py`
- Modify: `hooks/hooks.json` (PreToolUse matcher `mcp__.*[Gg]it[Hh]ub.*__.*`)

**Interfaces:**
- Produces: `gates.github_mcp.evaluate(payload) -> Decision` — araç adının son `__` sonrası kısmı (`op`) şu öneklerden biriyle başlıyorsa `deny("GitHub writes go through harness tools (harness_push / harness_pr_create / harness_pr_merge)")`: `create`, `update`, `delete`, `merge`, `push`, `fork`, `add`, `remove`, `request`, `submit`, `close`, `reopen`, `assign`, `lock`, `unlock`, `dismiss`, `enable`, `disable`, `rerun`, `cancel`, `run`, `trigger`, `set`, `edit`, `star`, `unstar`, `mark`, `resolve`. `get`, `list`, `search` ve diğerleri → izin. Harness etkin değilse izin.

- [ ] **Step 1: Write the failing tests**

```python
CASES = [("mcp__plugin_github_github__create_pull_request", "deny"), ("mcp__github__merge_pull_request", "deny"),
         ("mcp__github__push_files", "deny"), ("mcp__github__create_or_update_file", "deny"),
         ("mcp__plugin_github_github__get_pull_request", None), ("mcp__github__search_code", None),
         ("mcp__github__list_commits", None)]
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Verify tool names** — GitHub marketplace eklentisini kur, `/mcp` ile araç listesini al; yazma yapan ama yukarıdaki öneklerle başlamayan araç varsa listeye ekle ve test et.
- [ ] **Step 6: Commit** — `git commit -m "feat: deny GitHub MCP write tools"`

---

### Task 5: `harness ci-verify`

**Files:**
- Create: `lib/alps_harness/ci.py`, `tests/test_ci_verify.py`
- Modify: `bin/harness` (`ci-verify`, `ci-guard` alt komutları)

**Interfaces:**
- Produces:
  - `ci.verify(repo: Path, base: str, head: str, branch: str, key: bytes | None) -> list[str]` — sorun listesi; boş = geçti. Kontroller:
    - `key` yok → `"HARNESS_ATTEST_KEY secret missing"`.
    - `.harness/attestations/<slug(branch)>.json` head ağacında yok → `"attestation missing"`; imza → `"attestation signature invalid"`.
    - `codeTreeSha` == `treesha.compute(ctx, head)`; değilse `"attestation does not match PR head"`.
    - Damgalar: `canon-pass`, `security-pass` `PASS` ve `critical == important == 0`; head'de `merge-base(base, head)...head` farkında üretim dosyası varsa `tdd-pass`, `tests-pass`, `mutation-pass` (`score >= threshold`) da zorunlu; her damganın `codeTreeSha`'sı attestation'ınkiyle aynı.
    - Rota `small_change|full_project` → `oracle.files` hash'leri head'deki dosyalarla eşleşir; spec/plan'daki her `AC-n` `oracle.criteria`'da var.
    - `clarifications.open == 0`.
    - `configHash` == head'deki `.harness/config.json` SHA-256'sı (yoksa her ikisi `null`).
    - `walkthrough.validate(<head'deki walkthrough>, diff)` boş.
    - Farkta değişen `docs/**/*.md` (hariç: `docs/canon/glossary.md`, `docs/parking-lot.md`) son `## ` başlığı sözlük.
  - CLI `harness ci-verify --base B --head H --branch BR` — `HARNESS_ATTEST_KEY` ortamdan (hex); sorunları `::error::<metin>` satırları olarak basar; sorun varsa çıkış 1.

- [ ] **Step 1: Write the failing tests** — `fill_all_stamps` + `harness_attest` + commit ile geçerli bir dal; geçerli durumda `[]`; tek tek bozma senaryoları: imza anahtarı farklı, attestation sonrası kod commit'i, kahin dosyası değişmiş, walkthrough'dan dosya bölümü silinmiş, `docs/x.md` sözlüksüz, config değişmiş.
- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add ci-verify for server-side gate re-validation"`

---

### Task 6: `main` koruma Action'ı (private repolar)

**Files:**
- Modify: `templates/workflows/harness-main-guard.yml`, `lib/alps_harness/ci.py`
- Create: `tests/test_ci_guard.py`

**Interfaces:**
- Produces:
  - `ci.guard(sha: str, owner_repo: str, gh: GhClient) -> tuple[bool, str]` — `gh api repos/<o/r>/commits/<sha>/pulls` → `merged_at` dolu ve `merge_commit_sha == sha` olan PR; yoksa `(False, "no merged PR for <sha7>")`. PR'ın `head.sha`'sı için `gh api repos/<o/r>/commits/<head>/check-runs?check_name=harness-gates` → en az bir `conclusion == "success"`; yoksa `(False, "harness-gates did not pass for PR #n")`. Aksi halde `(True, "PR #n passed harness-gates")`.
  - CLI `harness ci-guard --sha S --repo O/R` — geçerse çıkış 0; geçmezse: `git switch -c harness-revert-<sha7>`; `git revert --no-edit [-m 1 merge commit ise] <sha>`; `git push origin harness-revert-<sha7>`; `gh pr create --base <varsayılan> --title "Revert <sha7>: reached main without harness gates" --body <neden>`; çıkış 1.
  - Workflow: `on: push: branches: [<varsayılan dal adı, init sırasında yazılır>]`; `if: github.actor != 'github-actions[bot]'`; `permissions: {contents: write, pull-requests: write}`; plugin'i `{{HARNESS_REF}}` ile çeker; `git config user.name/email github-actions[bot]`; `harness ci-guard --sha ${{ github.sha }} --repo ${{ github.repository }}` (`GH_TOKEN: ${{ github.token }}`). GITHUB_TOKEN ile açılan PR ve push başka workflow tetiklemez (döngü yok).

- [ ] **Step 1: Write the failing tests** — sahte `GhClient` ile: (a) PR yok → False; (b) PR var, check-run `failure` → False; (c) squash merge commit, PR head'de `success` → True (Review Focus 5); (d) `ci-guard` CLI başarısızlıkta revert dalı ve `gh pr create` çağrılarını yapar (yerel çıplak origin ile).
- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add main guard that reverts ungated commits on private repositories"`

---

### Task 7: Doctor genişletmesi, bağlantılar ve uçtan uca doğrulama

**Files:**
- Modify: `lib/alps_harness/doctor.py`, `hooks/hooks.json`, `hooks/context/session-rules.md`, `tests/test_doctor.py`, `tests/test_hooks_manifest.py`
- Create: `tests/test_e2e_phase_c.py`

**Interfaces:**
- Produces: yeni doctor kontrolleri:
  - `network.github_denied` (FAIL eksikse), `attest.key` (anahtar dosyası yok/izin 600 değil → FAIL),
  - `gh.secret` (`gh secret list --repo <o/r>` çıktısında `HARNESS_ATTEST_KEY` yok → FAIL; GitHub dışı repo → INFO),
  - `gh.ruleset` (public ve ruleset yok → FAIL), `workflow.gates`, `workflow.guard` (private ve yok → FAIL; içerik farklı → WARN "re-run harness init"),
  - `mcp.github_writers` (INFO/WARN): `~/.claude.json` ve `.mcp.json`'daki MCP sunucu adlarında `github`/`gitlab`/`git` geçenler listelenir.
  - `session-rules.md`: uzak repo akışı (`harness_attest` → commit → `harness_push` → `harness_pr_create` → `pr-auditor` → CI → `harness_pr_merge` kullanıcı onayıyla) ve "Bash cannot reach GitHub".

- [ ] **Step 1: Write the failing tests** (doctor kontrolleri sahte `GhClient` ile; e2e: Faz B akışı + attest + commit + `harness_push` (çıplak origin) + `harness_pr_create` (FakeGh) + pr-auditor + `ci.verify` geçer + `harness_pr_merge` (FakeGh rollup SUCCESS)).
- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** Tüm suite → PASS.
- [ ] **Step 5: Manual end-to-end (gerçek GitHub, kullanıcı makinesi)** — Public bir test reposunda `harness init`; Claude Code oturumunda küçük bir değişikliği uçtan uca yürüt: Bash'te `git push`'un ağ nedeniyle başarısız olduğunu, `harness_pr_create` ile PR açıldığını, `harness-gates`'in çalışıp geçtiğini, `harness_pr_merge`'ün onay istediğini doğrula. Private bir repoda doğrudan `main` push'unun revert PR'ı açtığını doğrula.
- [ ] **Step 6: Commit** — `git commit -m "feat: extend doctor and wire remote gate into hooks and session rules"`
- [ ] **Step 7: Version** — `__version__`, `plugin.json` → `0.3.0`; merge sonrası kullanıcı `v0.3.0` tag'ini oluşturur (CI şablonu bu tag'i çeker).

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Attestation** | Damgaların HMAC ile imzalanmış, repoya commit edilen özeti. |
| **Check Run** | GitHub'da bir commit için çalışan CI kontrolünün sonucu. |
| **deniedDomains** | Claude Code sandbox'ında Bash'in erişemeyeceği alan adları listesi. |
| **Main Koruma Action'ı** | Private repolarda `main`'e kapılardan geçmeden gelen commit'i tespit edip revert PR'ı açan GitHub Actions workflow'u. |
| **Ruleset** | GitHub'da dal koruma ve zorunlu kontrolleri tanımlayan kural seti. |
| **Squash Merge** | PR'daki commit'lerin `main`'e tek bir yeni commit olarak birleştirilmesi. |
