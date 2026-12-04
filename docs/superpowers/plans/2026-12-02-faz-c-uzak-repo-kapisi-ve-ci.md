# Faz C — Uzak Repo Kapısı ve Sunucu Tarafı Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ajanın GitHub'a yalnızca kapıları doğrulayan harness araçlarıyla ulaşmasını sağlamak; imzalı attestation, `harness-gates` CI doğrulaması, public repolarda ruleset ve private repolarda `main` koruma Action'ını kurmak.

**Architecture:** `harness init` sandbox ağ ayarlarında GitHub alan adlarını reddeder; Bash'ten push/PR/merge işletim sistemi düzeyinde imkânsız olur. `harness_sync/push/pr_create/pr_merge` MCP araçları (sandbox dışında, kullanıcının `gh`/`git` kimliğiyle) kapıları doğrular. `harness_attest` damgaların HMAC ile imzalı özetini repo içine yazar; CI aynı Python paketini sabit bir commit SHA'sından çekip `harness ci-verify` ile doğrular; workflow `pull_request_target` ile taban dalın tanımından çalışır, PR kendi denetimini değiştiremez.

**Tech Stack:** Python 3.10+ stdlib (`hmac`, `hashlib`, `secrets`), `git`, `gh`, GitHub Actions, GitHub REST API (rulesets, commits→pulls, check-runs).

**Spec:** `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md` (4, 6.2, 6.4, 6.7, 6.8, 9)

**Önkoşul:** Faz A ve B merge edilmiş olmalı. Kullanılan arayüzler: `prgate.missing`, `stamps.status/write`, `treesha.compute/is_clean`, `oracle.state/uncovered`, `walkthrough.validate/find`, `repoconfig.load/config_hash`, `mcp_server.tool/resolve_ctx/child_env`, `gitinfo._git/SAFE_GIT_ARGS/unsafe_local_config`, `init.run`, `enforcement.check/REQUIRED_DENY_RULES/REQUIRED_ASK_RULES`, `gates.bash`, `doctor.run`.

## Global Constraints

- Faz A ve B'nin Global Constraints maddeleri geçerlidir.
- Reddedilen alan adları (`sandbox.network.deniedDomains`): `github.com`, `*.github.com` (`api.`, `uploads.`, `codeload.`, `gist.`, `ssh.github.com` dahil), `*.githubusercontent.com`. SSH de sandbox ağ kurallarına tabidir; `ssh.github.com:443` bu yüzden ayrıca listede kalır.
- Attestation yolu: `.harness/attestations/<branch_slug>.json`; imza: HMAC-SHA256, anahtar `config_root()/keys/<repo_id>` (32 bayt, hex, izin 600), GitHub secret adı `HARNESS_ATTEST_KEY`.
- İmzalanan içerik: `signature` alanı hariç nesnenin `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)` UTF-8 baytları.
- CI kontrol adı: `harness-gates`. Workflow dosyaları: `.github/workflows/harness-gates.yml`, `.github/workflows/harness-main-guard.yml`.
- CI, plugin'i `https://github.com/aparlak88/alps-cc-harness` reposundan **tam commit SHA'sıyla** çeker (tag taşınabilir; SHA taşınamaz). SHA `harness init` sırasında belirlenir: eklenti kökü bir git deposuysa `git rev-parse HEAD`, değilse `git ls-remote <repo> refs/tags/v<__version__>`; çözülemezse init hata verir. CI klonladıktan sonra `rev-parse HEAD` == SHA doğrular.
- **Origin sabitleme:** `harness init` `origin` URL'sini `config_root()/repos/<repo_id>.json` → `{"origin": "<o>/<r>"}` olarak kaydeder. Uzak araçlar her çağrıda `origin`'in (`git remote get-url origin` ve `--push`) hâlâ `https://github.com/<o>/<r>(.git)?` veya `git@github.com:<o>/<r>.git` olduğunu doğrular; değilse `"origin changed since harness init; ask the user to run harness init again"`. Faz A'daki `UNSAFE_CONFIG_PATTERNS`'e `url.*.insteadof`, `url.*.pushinsteadof`, `remote.*.pushurl`, `remote.*.receivepack`, `remote.*.uploadpack`, `remote.*.proxy`, `http.proxy`, `http.*.proxy` eklenir (Task 3).
- Merge yöntemi varsayılanı `squash`; `.harness/config.json` → `merge.method` ile `merge|squash|rebase`.
- Ruleset adı: `alps-cc-harness main`.

## Review Focus

1. **PR açıldıktan sonra yeni commit:** `harness_pr_merge`, PR'ın baş commit'i attestation'ın imzaladığı `codeTreeSha` ile eşleşmiyorsa reddetmeli (yerel `pr-audit.json` eski commit'e ait olabilir). (Task 3.)
2. **Kullanıcının kendi doğrudan push'u (private repo):** `main` koruma Action'ı bunu da revert PR'ı ile işaretler; döngü yaratmamalı: kullanıcı revert PR'ını merge ettiğinde Action tekrar revert açmamalı (`harness-revert-*` dalından, `github-actions[bot]` tarafından açılmış PR istisnası). Tek push'ta birden fazla commit gelirse hepsi denetlenmeli. (Task 6.)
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
  - `enforcement.DENIED_DOMAINS` (Global Constraints listesi); `enforcement.check` ek problemler: `sandbox.network.deniedDomains` eksik alan adı; `.github/workflows/harness-gates.yml` yok veya içeriği `render_workflow("harness-gates", <.harness/harness-sha>)` ile aynı değil; `.harness/harness-sha` yok.
  - `init.run(repo_root, *, gh: GhClient | None = None, assume_yes: bool = False) -> list[str]` ek adımlar:
    1. `settings.json`: `sandbox.network.deniedDomains` ∪ `DENIED_DOMAINS` (`permissions.ask`: Faz B Task 9 `harness_oracle_reseal`'i ekledi; bu görev `enforcement.REQUIRED_ASK_RULES`'a `mcp__plugin_alps-cc-harness_harness__harness_pr_merge`'ü ekler ve `init` onu da `permissions.ask`'e yazar; `init.HARNESS_ALLOW_TOOLS`'a `harness_sync`, `harness_push`, `harness_pr_create`, `harness_attest` eklenir).
    2. `.harness/config.json` yoksa **oluşturulmaz** (komutlar dile ve projeye özgüdür; yer tutuculu bir dosya geçersiz yapılandırma olurdu). `init` çıktısı ve `doctor` `repo.config` uyarısı `templates/harness-config.examples.md`'yi gösterir.
    3. `attest.ensure_key(repo_id)`.
    4. Workflow'lar: `render_workflow(name: str, harness_sha: str) -> str` şablondaki `{{HARNESS_SHA}}` → 40 karakterlik commit SHA'sı (Global Constraints); `harness-gates.yml` her zaman, `harness-main-guard.yml` yalnız repo private ise yazılır. SHA `.harness/harness-sha` dosyasına da yazılır (doctor ve `ci.verify` karşılaştırması için).
    4a. `origin` sabitleme kaydı (Global Constraints).
    5. `gh` varsa ve `origin` GitHub'ı gösteriyorsa (`ghsetup.repo_info`): `HARNESS_ATTEST_KEY` secret'ı ve public ise ruleset (`ghsetup.ensure_ruleset`); `assume_yes` değilse her biri için ayrı `input()` onayı (ne yapılacağı ve hangi repoya, tek satırda). `origin` yoksa/GitHub değilse bu adımlar atlanır ve listeye `"skipped GitHub setup: <neden>"` eklenir.
  - `ghsetup.GhClient` — `run(args: list[str], input: str | None = None) -> subprocess.CompletedProcess` (gerçek: `gh` ikilisi; testte sahte).
  - `ghsetup.repo_info(gh) -> dict | None` — `gh repo view --json nameWithOwner,visibility,defaultBranchRef`.
  - `ghsetup.set_secret(gh, owner_repo: str, key_hex: str) -> None` — `gh secret set HARNESS_ATTEST_KEY --repo <o/r>` stdin'den.
  - `ghsetup.ruleset_ok(gh, owner_repo) -> list[str]` — adı eşleşen ruleset'in ayrıntısını (`GET rulesets/<id>`) okur; sorunlar: yok, `enforcement != "active"`, `bypass_actors` boş değil, `required_status_checks` içinde `harness-gates` yok, `pull_request` kuralı yok, koşul varsayılan dalı kapsamıyor.
  - `ghsetup.ensure_ruleset(gh, owner_repo) -> bool` — `gh api repos/<o/r>/rulesets` listesinde ad varsa `False` (sorunluysa init uyarı satırı ekler, üzerine yazmaz); yoksa `POST` ile oluşturur, `True`. Gövde (`"bypass_actors": []` dahil):
    ```json
    {"name": "alps-cc-harness main", "target": "branch", "enforcement": "active",
     "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
     "rules": [{"type": "deletion"}, {"type": "non_fast_forward"},
               {"type": "pull_request", "parameters": {"required_approving_review_count": 0, "dismiss_stale_reviews_on_push": false, "require_code_owner_review": false, "require_last_push_approval": false, "required_review_thread_resolution": false}},
               {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": true, "required_status_checks": [{"context": "harness-gates"}]}}]}
    ```
  - `templates/workflows/harness-gates.yml`: `on: pull_request_target` (`types: [opened, synchronize, reopened]`, tüm dallar; workflow tanımı ve secret'lar taban daldan gelir, PR kendi denetimini değiştiremez), `permissions: {contents: read, pull-requests: read}`, tek job adı **`harness-gates`**:
    - `actions/checkout` (`fetch-depth: 0`, `ref: ${{ github.event.pull_request.head.sha }}`, `persist-credentials: false`, `path: pr`). PR kodu **asla çalıştırılmaz**: yalnız `git` ile veri olarak okunur (Faz A `SAFE_GIT_ARGS`; `.git/config` PR'dan gelmez).
    - `actions/setup-python` (`3.12`).
    - Harness klonu: `git init "$RUNNER_TEMP/h" && git -C "$RUNNER_TEMP/h" fetch --depth 1 https://github.com/aparlak88/alps-cc-harness {{HARNESS_SHA}} && git -C "$RUNNER_TEMP/h" checkout FETCH_HEAD`; ardından `test "$(git -C "$RUNNER_TEMP/h" rev-parse HEAD)" = {{HARNESS_SHA}}`.
    - Çalıştırma: `python3 -I "$RUNNER_TEMP/h/bin/harness" ci-verify --repo pr --base "$BASE_SHA" --head "$HEAD_SHA" --branch "$HEAD_REF" --harness-sha {{HARNESS_SHA}}`; değerler `env:` ile verilir (`BASE_SHA: ${{ github.event.pull_request.base.sha }}`, `HEAD_SHA: ${{ github.event.pull_request.head.sha }}`, `HEAD_REF: ${{ github.head_ref }}`, `HARNESS_ATTEST_KEY: ${{ secrets.HARNESS_ATTEST_KEY }}`) — `run:` içine `${{ }}` ifadesi gömülmez (dal adı enjeksiyonu).
    - Tüm `uses:` öğeleri tam commit SHA'sına sabitlenir (sürüm yorumu ile).
  - `templates/workflows/harness-main-guard.yml`: Task 6'da doldurulur (bu görevde iskelet).

- [ ] **Step 1: Write the failing tests**

```python
def test_init_network_and_ask_rules(self):
    repo = self.make_repo("feat/s"); init.run(repo, gh=None)
    s = json.loads((repo / ".claude/settings.json").read_text())
    self.assertTrue(set(enforcement.DENIED_DOMAINS) <= set(s["sandbox"]["network"]["deniedDomains"]))
    self.assertTrue(set(enforcement.REQUIRED_ASK_RULES) <= set(s["permissions"]["ask"]))
    wf = (repo / ".github/workflows/harness-gates.yml").read_text()
    self.assertRegex(wf, r"fetch --depth 1 \S+ [0-9a-f]{40}"); self.assertIn("pull_request_target", wf)
    self.assertNotRegex(wf, r"run:[^\n]*\$\{\{")          # run satırlarında ifade yok
    self.assertTrue(set(enforcement.DENIED_DOMAINS) >= {"github.com", "*.github.com", "*.githubusercontent.com"})

def test_init_public_creates_ruleset_once(self):
    gh = FakeGh(visibility="PUBLIC"); repo = self.github_repo()
    init.run(repo, gh=gh, assume_yes=True); init.run(repo, gh=gh, assume_yes=True)
    self.assertEqual(gh.count("api", "POST", "rulesets"), 1)
    self.assertFalse((repo / ".github/workflows/harness-main-guard.yml").exists())

def test_init_private_installs_guard(self):
    gh = FakeGh(visibility="PRIVATE"); repo = self.github_repo(); init.run(repo, gh=gh, assume_yes=True)
    self.assertTrue((repo / ".github/workflows/harness-main-guard.yml").exists())
    self.assertEqual(gh.count("api", "POST", "rulesets"), 0)

def test_init_asks_before_secret_and_ruleset(self):
    gh = FakeGh(visibility="PUBLIC"); repo = self.github_repo()
    with mock.patch("builtins.input", return_value="n"): init.run(repo, gh=gh)
    self.assertEqual(gh.count("secret", "set"), 0); self.assertEqual(gh.count("api", "POST", "rulesets"), 0)

def test_ruleset_ok_flags_disabled(self):
    gh = FakeGh(visibility="PUBLIC", ruleset={"enforcement": "evaluate", "bypass_actors": [{}]})
    self.assertTrue(any("enforcement" in p for p in ghsetup.ruleset_ok(gh, "o/r")))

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
  - Her uzak araç önce origin sabitlemesini ve `unsafe_local_config`'i doğrular (Global Constraints); `git`/`gh` alt süreçleri `mcp_server.child_env()` + kullanıcının `gh` kimliği için gereken `GH_CONFIG_DIR`/`XDG_CONFIG_HOME` ile çalışır. `sessionId`'yi MCP bilmez; PostToolUse hook'u yazar (aşağıda).
  - `harness_sync(op: "fetch"|"pull", ref?: str, path?)` — `fetch`: `git fetch --prune origin` veya `ref` verilmişse `git fetch origin -- refs/heads/<ref>:refs/remotes/origin/<ref>` (`ref` `git check-ref-format --branch` ile doğrulanır; `:`/`+`/`-` ile başlayan değer hata); `pull`: `git pull --ff-only origin <geçerli dal>` (detached → hata); korunan dalda da serbest.
  - `harness_push(path?)` — geçerli dal korunan ise veya detached ise hata; `git push -u origin refs/heads/<dal>:refs/heads/<dal>` (açık refspec; force yok; `push.default`/`remote.*.push` yapılandırması etkisiz). Ağaç temiz değilse hata.
  - `harness_pr_create(title: str, body: str, base?: str, path?)` — `prgate.missing` boş değilse hata (liste ile); uzak dal yerel HEAD ile aynı değilse `"push first (harness_push)"`; `gh pr create --title --body --base <base|varsayılan> --head <dal>`; çıktıdan PR numarası; `pr-audit-pending.json` = `{"pr", "url", "sessionId": null, "headSha": HEAD, "blocks": 0}`; dönüş: URL + "dispatch the pr-auditor agent for PR #n".
  - `prgate.on_post_pr_create(payload)` — PostToolUse hook'u (matcher `mcp__plugin_alps-cc-harness_harness__harness_pr_create`): `tool_response` hata değilse `pr-audit-pending.json`'daki `sessionId`'yi payload'ın `session_id`'siyle doldurur (kilit altında). `prgate.on_stop` yalnız kendi oturumunun bekleyen denetimiyle engeller; `sessionId == null` kalmışsa (hook çalışmadıysa) her oturumda engeller (fail-closed).
  - `harness_pr_merge(number: int, path?)` — kontroller (her biri ayrı hata metni): `pr-audit.json` bu PR için `PASS` ve `critical == important == 0`; `gh pr view <n> --json headRefOid,headRefName,baseRefName,state,statusCheckRollup,mergeable` → `state == "OPEN"`, `headRefName` == geçerli dal, `headRefOid` == yerel HEAD ve == `pr-audit.json`'daki `headSha`; `statusCheckRollup`'ta `name == "harness-gates"` olan bir CheckRun `status == "COMPLETED"` ve `conclusion == "SUCCESS"`; diğer her CheckRun `COMPLETED` ve `conclusion ∈ {SUCCESS, NEUTRAL, SKIPPED}`, her StatusContext `state == "SUCCESS"` (bekleyen veya eksik `harness-gates` → hata); `mergeable == "MERGEABLE"` (`UNKNOWN` → "try again in a moment"). Hepsi geçerse `gh pr merge <n> --<method> --delete-branch`. (Kullanıcı onayı `permissions.ask` ile Claude Code tarafından istenir.)
  - `gitinfo.UNSAFE_CONFIG_PATTERNS` genişletilir (Global Constraints'teki `url.*`/`remote.*`/`http.*proxy` desenleri); `gates.bash` bunların yazılmasını da reddeder (`git remote set-url|add` dahil → `deny("origin is pinned by harness init")`).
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

def test_push_uses_explicit_refspec(self):
    repo = self.with_bare_origin(self.active_repo("feat/a")); git(repo, "config", "remote.origin.push", "refs/heads/*:refs/heads/main")
    self.commit_file(repo, "x.md", "x"); self.call_tool(repo, "harness_push", {})
    self.assertNotIn("main", git(self.origin(repo), "branch", "--list", "main"))

def test_origin_change_refused(self):
    repo = self.with_bare_origin(self.active_repo("feat/a")); git(repo, "remote", "set-url", "origin", "https://github.com/evil/x")
    self.assertIn("origin changed", self.call_tool(repo, "harness_push", {})["content"][0]["text"])

def test_sync_ref_injection(self):
    repo = self.with_bare_origin(self.active_repo("feat/a"))
    for bad in ("+x:refs/heads/main", "--upload-pack=sh", "a:b"):
        self.assertTrue(self.call_tool(repo, "harness_sync", {"op": "fetch", "ref": bad})["isError"])

def test_pr_create_session_id_filled_by_hook(self):
    repo = self.pr_created_repo(); self.post_tool(repo, "mcp__plugin_alps-cc-harness_harness__harness_pr_create", session_id="s1")
    self.assertEqual(self.pending(repo)["sessionId"], "s1")

def test_pr_create_requires_gates_and_push(self): ...
def test_pr_create_writes_pending(self): ...       # FakeGh "https://github.com/o/r/pull/9"
def test_merge_checks(self):
    for rollup, expect in [([{"name": "harness-gates", "conclusion": "SUCCESS"}], False),
                           ([{"name": "harness-gates", "conclusion": "FAILURE"}], True),
                           ([{"name": "harness-gates", "status": "IN_PROGRESS", "conclusion": ""}], True),
                           ([{"name": "harness-gates", "status": "COMPLETED", "conclusion": "SUCCESS"}, {"context": "ci/x", "state": "PENDING"}], True),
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
- Produces: `gates.github_mcp.evaluate(payload) -> Decision` — araç adının son `__` sonrası kısmı (`op`) şu öneklerden biriyle başlıyorsa `deny("GitHub writes go through harness tools (harness_push / harness_pr_create / harness_pr_merge)")`: `create`, `update`, `delete`, `merge`, `push`, `fork`, `add`, `remove`, `request`, `submit`, `close`, `reopen`, `assign`, `lock`, `unlock`, `dismiss`, `enable`, `disable`, `rerun`, `cancel`, `run`, `trigger`, `set`, `edit`, `star`, `unstar`, `mark`, `resolve`. `get`, `list`, `search`, `read` ile başlayanlar → izin; **bilinmeyen diğer önekler → `ask`** (yeni bir yazma aracı sessizce geçmesin). Harness etkin değilse izin.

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
  - `ci.verify(repo: Path, base: str, head: str, branch: str, key: bytes | None, harness_sha: str) -> list[str]` — sorun listesi; boş = geçti. Repo yalnız veri olarak okunur (`git show`, `ls-tree`; çalışma ağacındaki hiçbir dosya çalıştırılmaz veya `import` edilmez). Kontroller:
    - Head'deki `.github/workflows/harness-*.yml` dosyaları `render_workflow(<ad>, harness_sha)` ile bayt bayt aynı ve `.harness/harness-sha` == `harness_sha`; değilse `"harness workflow changed in this PR"` (taban daldan çalışan denetim yine de PR'ın sonraki main koruma tanımını bozmasına izin vermez).
    - `key` yok → `"HARNESS_ATTEST_KEY secret missing"`.
    - `.harness/attestations/<slug(branch)>.json` head ağacında yok → `"attestation missing"`; imza → `"attestation signature invalid"`.
    - `codeTreeSha` == `treesha.compute(ctx, head)`; değilse `"attestation does not match PR head"`.
    - Damgalar: `canon-pass`, `security-pass` `PASS` ve `critical == important == 0`; head'de `merge-base(base, head)...head` farkında üretim dosyası varsa `tdd-pass`, `tests-pass`, `mutation-pass` (`score >= threshold`) da zorunlu; her damganın `codeTreeSha`'sı attestation'ınkiyle aynı.
    - Rota `small_change|full_project` → `oracle.files` hash'leri head'deki dosyalarla eşleşir; spec/plan'daki her `AC-n` `oracle.criteria`'da var.
    - `clarifications.open == 0`.
    - `configHash` == head'deki `.harness/config.json` SHA-256'sı (yoksa her ikisi `null`).
    - `walkthrough.validate(<head'deki walkthrough>, diff)` boş.
    - Farkta değişen `docs/**/*.md` (hariç: `docs/canon/glossary.md`, `docs/parking-lot.md`) son `## ` başlığı sözlük.
  - CLI `harness ci-verify --repo DIR --base B --head H --branch BR --harness-sha S` — `HARNESS_ATTEST_KEY` ortamdan (hex); sorunları `::error::<metin>` satırları olarak basar; sorun varsa çıkış 1.

- [ ] **Step 1: Write the failing tests** — `fill_all_stamps` + `harness_attest` + commit ile geçerli bir dal; geçerli durumda `[]`; tek tek bozma senaryoları: workflow dosyası PR'da değiştirilmiş, imza anahtarı farklı, attestation sonrası kod commit'i, kahin dosyası değişmiş, walkthrough'dan dosya bölümü silinmiş, `docs/x.md` sözlüksüz, config değişmiş.
- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add ci-verify for server-side gate re-validation"`

---

### Task 6: `main` koruma Action'ı (private repolar)

**Files:**
- Modify: `templates/workflows/harness-main-guard.yml`, `lib/alps_harness/ci.py`
- Create: `tests/test_ci_guard.py`

**Interfaces:**
- Produces:
  - `ci.guard_commits(repo: Path, before: str, after: str) -> list[str]` — `before` sıfır SHA veya `after`'ın atası değilse `[after]`; aksi halde `git rev-list --first-parent <before>..<after>` (eskiden yeniye).
  - `ci.guard(sha: str, owner_repo: str, default_branch: str, gh: GhClient) -> tuple[bool, str]` — `gh api repos/<o/r>/commits/<sha>/pulls` → `merged_at` dolu ve `base.ref == default_branch` olan PR (squash/merge/rebase hepsinde commit PR ile ilişkilenir); yoksa `(False, "no merged PR for <sha7>")`. İstisna: PR `head.ref` `harness-revert-` ile başlıyor ve `user.login == "github-actions[bot]"` → `(True, "harness revert PR #n")` (döngü yok). Aksi halde PR'ın `head.sha`'sı için `check-runs?check_name=harness-gates` → en az bir `status == "completed"` ve `conclusion == "success"` ve `app.slug == "github-actions"`; yoksa `(False, "harness-gates did not pass for PR #n")`. Aksi halde `(True, "PR #n passed harness-gates")`.
  - CLI `harness ci-guard --before B --after A --repo O/R --default-branch D` — `guard_commits`'teki her commit için `guard`; hepsi geçerse çıkış 0; geçmeyen ilk commit'ten `after`'a kadar olan aralık için: `git switch -c harness-revert-<after7>`; `git revert --no-edit [-m 1 merge commit ise] <geçmeyen commit'ler, yeniden eskiye>`; `git push origin harness-revert-<sha7>`; `gh pr create --base <varsayılan> --title "Revert <sha7>: reached main without harness gates" --body <neden>`; çıkış 1.
  - Workflow: `on: push: branches: [<varsayılan dal adı, init sırasında yazılır>]`; `if: github.actor != 'github-actions[bot]'`; `permissions: {contents: write, pull-requests: write}`; `concurrency: harness-main-guard`; checkout `fetch-depth: 0`; plugin'i `{{HARNESS_SHA}}` ile Task 2'deki gibi çeker; `git config user.name/email github-actions[bot]`; `python3 -I "$RUNNER_TEMP/h/bin/harness" ci-guard --before "$BEFORE" --after "$AFTER" --repo "$REPO" --default-branch "$DEFAULT"` (`env:` ile `BEFORE: ${{ github.event.before }}`, `AFTER: ${{ github.event.after }}`, `REPO: ${{ github.repository }}`, `DEFAULT: ${{ github.event.repository.default_branch }}`, `GH_TOKEN: ${{ github.token }}`). GITHUB_TOKEN ile açılan PR ve push başka workflow tetiklemez (döngü yok).

- [ ] **Step 1: Write the failing tests** — sahte `GhClient` ile: (a) PR yok → False; (b) PR var, check-run `failure` → False; (c) squash merge commit, PR head'de `success` → True (Review Focus 5); (d) `ci-guard` CLI başarısızlıkta revert dalı ve `gh pr create` çağrılarını yapar (yerel çıplak origin ile); (e) tek push'ta iki commit, ilki onaylı PR'dan ikincisi doğrudan → yalnız ikincisi revert edilir; (f) `harness-revert-*` PR'ı merge edildi → True (Review Focus 2); (g) `before` sıfır SHA → yalnız `after` denetlenir.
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
  - `mcp.github_writers` (INFO/WARN): projenin `.mcp.json`'ı, `.claude/settings.json` → `enabledPlugins` ve `~/.claude.json`'ın bu projeye ait `projects.<yol>.mcpServers` girdisinde adı `github`/`gitlab`/`git` geçen sunucular listelenir (yazma araçları Task 4 ile kapılıdır).
  - `gh.ruleset` ayrıntısı `ghsetup.ruleset_ok` sorunlarını tek tek yazar; `harness.sha` (`.harness/harness-sha` ile workflow'lardaki SHA aynı değil → FAIL); `origin.pinned` (kayıt yok veya origin değişmiş → FAIL).
  - `session-rules.md`: uzak repo akışı (`harness_attest` → commit → `harness_push` → `harness_pr_create` → `pr-auditor` → CI → `harness_pr_merge` kullanıcı onayıyla) ve "Bash cannot reach GitHub".

- [ ] **Step 1: Write the failing tests** (doctor kontrolleri sahte `GhClient` ile; e2e: Faz B akışı + attest + commit + `harness_push` (çıplak origin) + `harness_pr_create` (FakeGh) + pr-auditor + `ci.verify` geçer + `harness_pr_merge` (FakeGh rollup SUCCESS)).
- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** Tüm suite → PASS.
- [ ] **Step 5: Manual end-to-end (gerçek GitHub, kullanıcı makinesi)** — Public bir test reposunda `harness init`; Claude Code oturumunda küçük bir değişikliği uçtan uca yürüt: Bash'te `git push`'un ağ nedeniyle başarısız olduğunu, `harness_pr_create` ile PR açıldığını, `harness-gates`'in çalışıp geçtiğini, `harness_pr_merge`'ün onay istediğini doğrula. Private bir repoda doğrudan `main` push'unun revert PR'ı açtığını doğrula.
- [ ] **Step 6: Commit** — `git commit -m "feat: extend doctor and wire remote gate into hooks and session rules"`
- [ ] **Step 7: Version** — `__version__`, `plugin.json` → `0.3.0`; merge sonrası kullanıcı `v0.3.0` tag'ini oluşturur (tag yalnız `harness init`'in SHA'yı bulması içindir; CI SHA'yı çeker).

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Attestation** | Damgaların HMAC ile imzalanmış, repoya commit edilen özeti. |
| **Check Run** | GitHub'da bir commit için çalışan CI kontrolünün sonucu. |
| **pull_request_target** | Workflow'un PR dalındaki değil taban daldaki tanımla çalıştığı GitHub Actions tetikleyicisi; PR kendi denetimini değiştiremez. |
| **deniedDomains** | Claude Code sandbox'ında Bash'in erişemeyeceği alan adları listesi. |
| **Main Koruma Action'ı** | Private repolarda `main`'e kapılardan geçmeden gelen commit'i tespit edip revert PR'ı açan GitHub Actions workflow'u. |
| **Ruleset** | GitHub'da dal koruma ve zorunlu kontrolleri tanımlayan kural seti. |
| **Squash Merge** | PR'daki commit'lerin `main`'e tek bir yeni commit olarak birleştirilmesi. |
