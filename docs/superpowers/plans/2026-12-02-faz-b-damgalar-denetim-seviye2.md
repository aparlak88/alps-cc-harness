# Faz B — Damgalar, Denetim ve Seviye II Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Damga altyapısını, güvenilir yürütücü harness MCP sunucusunu, çapraz model incelemeyi (agy → OpenRouter), belirsizlik kapısını, bağımsız test kahinlerini, güvenilir test/mutasyon koşucusunu, denetçi agent'larını ve PR öncesi/sonrası kapıları çalışır hale getirmek.

**Architecture:** Faz A'nın `lib/alps_harness` paketine `treesha`, `stamps`, `mcp_server`, `review/`, `clarify`, `oracle`, `runner`, `walkthrough`, `prgate`, `agents_gate` modülleri eklenir. Damga yazan tek yollar: hook'lar ve `bin/harness mcp` ile başlatılan stdio MCP sunucusu. Ajanın yazdığı kod (testler, mutasyon) harness'ın kendi OS sandbox profili içinde çalıştırılır.

**Tech Stack:** Python 3.10+ stdlib (`urllib.request`, `json`, `subprocess`, `hashlib`, `xml.etree`), MCP stdio JSON-RPC 2.0, macOS `sandbox-exec`, Linux `bwrap`.

**Spec:** `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md` (6.2, 6.3, 6.4, 6.5, 6.9, 6.12, 6.13, 9)

**Önkoşul:** Faz A merge edilmiş olmalı. Bu plan Faz A'nın şu arayüzlerini kullanır: `gitinfo.RepoContext/repo_context/changed_files/base_ref/branch_slug`, `state.StateStore`, `hookio.Decision/emit_*`, `hooks.register/main`, `paths.resolve_target/is_production/is_protected`, `enforcement.check/plugin_root`, `route.read_effective/bind_session_route`, `gitinfo.unsafe_local_config/git_safe_args`, `shellparse.parse`, `gates.edit.evaluate`, `gates.bash.evaluate`, test yardımcıları (`active_repo`, `edit`, `bash`, `prompt`, `assertDenied` …).

## Global Constraints

- Faz A'nın tüm Global Constraints maddeleri geçerlidir.
- `codeTreeSha` hariç tutulanlar: `docs/walkthroughs/`, `docs/parking-lot.md`, `.harness/attestations/`.
- Damga yazımı temiz çalışma ağacı ister (hariç tutulan yollar dışında commit edilmemiş değişiklik yok); aksi halde araç `"commit your changes first"` hatası döner, damga yazmaz.
- Çapraz model inceleme: birincil `agy` (`--mode plan --disable-slash-commands --output-format text --model <id> --print=<prompt>`); spec-plan → `gemini-4-carbon-high`, tdd → `gemini-4-neon-medium`; zaman aşımı 600 sn. İstem 100.000 baytı aşarsa (tek argv öğesi sınırı ~128 KB) `agy` denenmez, doğrudan yedeğe geçilir; `OSError` dahil her `agy` hatası `ProviderError` olur. Yedek OpenRouter ücretsiz model (veri politikası filtresi yok); zaman aşımı 300 sn. İkisi de başarısız → kapı kapalı.
- OpenRouter anahtarı: `OPENROUTER_API_KEY` veya `config_root()/openrouter-key` (izin 600). Hiçbir çıktıya, loga, damgaya yazılmaz.
- İnceleme yanıt şeması: `{"verdict": "PASS"|"FAIL", "critical": int, "important": int, "findings": [{"severity": "critical"|"important"|"minor", "title": str, "detail": str, "file": str|null}], "assumptions": [str]}`. Şemaya uymayan yanıt bir kez yeniden denenir.
- Belirsizlik soru kimliği biçimi: `C-<n>`; soru metninde `[C-<n>]` etiketi.
- Kabul kriteri kimliği: `AC-<n>`; kahin dizini varsayılanı `tests/acceptance/`.
- Mutasyon eşiği varsayılanı `70` (%).
- Repo yapılandırması: `.harness/config.json` (commit edilir). Değişikliği kullanıcı onayı ister (`/harness-config-approve`).
- Denetçi agent'ları: `canon-auditor` (`model: opus`, `effort: high`), `security-reviewer` (`opus`, `max`), `pr-auditor` (`opus`, `max`), `oracle-author` (`opus`, `high`).
- Agent son mesajı bir ` ```harness-verdict ` kod bloğu ile biter (JSON).
- Stop kapısı aynı `pr-audit-pending` için art arda en fazla 3 kez engeller.
- **MCP güvenliği:** Sunucu sandbox dışında çalışır. `path` yalnız `CLAUDE_PROJECT_DIR` reposunun kendisi veya kayıtlı worktree'leri olabilir. Her git çağrısı Faz A'daki `gitinfo._git` (güvenli `-c` ayarları) üzerinden yapılır; `gitinfo.unsafe_local_config(ctx)` boş değilse tüm araçlar hata döner. Sunucunun başlattığı alt süreçler yalnız izinli ortam değişkenleriyle (`PATH`, `HOME`, `LANG`, `LC_ALL`, `TMPDIR`, `CI`, `TERM`) çalışır; `OPENROUTER_API_KEY`, `TYPESAFE_API_KEY`, `GH_TOKEN`, `GITHUB_TOKEN`, `HARNESS_ATTEST_KEY` asla geçirilmez.
- İnceleme hedeflerini ajan seçemez: araçlar hedef dosyaları dalın değişikliklerinden kendileri belirler.

## Review Focus

1. **Denetim sırasında kod değişirse:** `security-reviewer` biter ama arada commit atılmışsa damga, denetimin başladığı değil **bittiği** andaki ağaçla yazılmamalı — verdict bloğundaki `codeTreeSha` mevcut ağaçla eşleşmiyorsa damga reddedilir. (Task 8.)
2. **agy kurulu ama oturumu yok / kotası dolu:** `agy` sıfır dışı çıkış veya şemasız çıktı → sessiz geçiş değil, OpenRouter'a düşmeli ve damgada `provider: "openrouter"` görünmeli. (Task 4.)
3. **Kullanıcı `AskUserQuestion`'da "Other" ile serbest metin yanıt verir:** soru yine `answered` sayılmalı; boş yanıt `open` kalmalı. (Task 6.)
4. **Ajan kahin testini Bash ile değiştirir (`sed -i`):** Edit kapısı görmez ama mühür hash'i tutmaz → `verify_pr_stamps` `oracle tampered` ile reddetmeli. (Task 9.)
5. **Mutasyon raporu bulunamaz veya araç çöker:** kapı kapalı kalmalı, neden açık olmalı (`report not found at …`). (Task 10.)

---

## Dosya Yapısı

```
.mcp.json                                  # Faz A'da jev ile oluşturuldu; harness sunucusu eklenir
agents/canon-auditor.md
agents/security-reviewer.md
agents/pr-auditor.md
agents/oracle-author.md
commands/harness-config-approve.md
templates/walkthrough-template.md          # AGY şablonundan uyarlanır
templates/harness-config.json              # .harness/config.json başlangıç şablonu
lib/alps_harness/treesha.py
lib/alps_harness/stamps.py
lib/alps_harness/repoconfig.py             # .harness/config.json okuma + onay
lib/alps_harness/mcp_server.py
lib/alps_harness/review/__init__.py
lib/alps_harness/review/schema.py
lib/alps_harness/review/prompts.py
lib/alps_harness/review/agy.py
lib/alps_harness/review/openrouter.py
lib/alps_harness/review/chain.py
lib/alps_harness/clarify.py
lib/alps_harness/context7.py               # kayıt + paket kurulum kapısı
lib/alps_harness/packages.py               # kurulum komutlarından paket çıkarma, lockfile kontrolü
lib/alps_harness/agents_gate.py            # PreToolUse Agent + SubagentStop
lib/alps_harness/oracle.py
lib/alps_harness/sandboxrun.py             # güvenilir test/mutasyon koşucusu
lib/alps_harness/mutation.py
lib/alps_harness/walkthrough.py
lib/alps_harness/prgate.py                 # verify_pr_stamps, gh pr create kapısı, Stop
tests/test_*.py, tests/fixtures/*
```

---

### Task 1: `codeTreeSha` ve damga deposu

**Files:**
- Create: `lib/alps_harness/treesha.py`, `lib/alps_harness/stamps.py`, `tests/test_stamps.py`

**Interfaces:**
- Produces:
  - `treesha.EXCLUDED_PREFIXES = ("docs/walkthroughs/", ".harness/attestations/")`, `treesha.EXCLUDED_FILES = ("docs/parking-lot.md",)`
  - `treesha.compute(ctx: RepoContext, ref: str = "HEAD") -> str` — `git ls-tree -r -z <ref>` kayıtlarından (NUL ayrılmış; Türkçe karakterli yollar tırnaklanmaz) hariç tutulanları çıkarıp `git hash-object --stdin`; ref çözülmezse `"UNBORN"`.
  - `treesha.is_clean(ctx) -> bool` — `git status --porcelain -z --untracked-files=all` çıktısında hariç tutulanlar dışında satır yok.
  - `stamps.write(store: StateStore, ctx: RepoContext, name: str, payload: dict) -> dict` — temiz değilse `StampError("commit your changes first")`; `payload`'a `codeTreeSha`, `stampedAt` (UTC ISO), `schema: 1` ekleyip `store.branch_dir()/<name>.json` yazar, yazılanı döner.
  - `stamps.status(store, ctx, name: str, require_zero: bool = True) -> Literal["missing", "fail", "stale", "fresh"]` — `verdict != "PASS"` veya (`require_zero` ve `critical`/`important` ≠ 0) → `fail`; `codeTreeSha` ≠ `treesha.compute(ctx)` → `stale`.
  - `class StampError(Exception)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_walkthrough_change_keeps_sha(self):
    repo = self.active_repo("feat/a"); ctx = gitinfo.repo_context(repo)
    before = treesha.compute(ctx)
    self.commit_file(repo, "docs/walkthroughs/w.md", "x")
    self.commit_file(repo, "docs/walkthroughs/değişiklik.md", "x")      # Türkçe karakterli yol da hariç
    self.assertEqual(treesha.compute(ctx), before)
    self.commit_file(repo, "src/a.py", "x")
    self.assertNotEqual(treesha.compute(ctx), before)

def test_dirty_tree_refuses_stamp(self):
    repo = self.active_repo("feat/a"); ctx = gitinfo.repo_context(repo); st = StateStore(ctx)
    (repo / "src.py").write_text("x")
    with self.assertRaises(stamps.StampError): stamps.write(st, ctx, "security-pass", {"verdict": "PASS", "critical": 0, "important": 0})

def test_status_transitions(self):
    repo = self.active_repo("feat/a"); ctx = gitinfo.repo_context(repo); st = StateStore(ctx)
    self.assertEqual(stamps.status(st, ctx, "security-pass"), "missing")
    stamps.write(st, ctx, "security-pass", {"verdict": "PASS", "critical": 0, "important": 0})
    self.assertEqual(stamps.status(st, ctx, "security-pass"), "fresh")
    self.commit_file(repo, "src/b.py", "y")
    self.assertEqual(stamps.status(st, ctx, "security-pass"), "stale")
```

(`commit_file(repo, rel, text)` yardımcısı `tests/helpers.py`'ye eklenir.)

- [ ] **Step 2:** `python3 -m unittest tests.test_stamps -v` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add code tree sha and branch stamp store"`

---

### Task 2: Repo yapılandırması ve kullanıcı onayı

**Files:**
- Create: `lib/alps_harness/repoconfig.py`, `templates/harness-config.json`, `commands/harness-config-approve.md`, `tests/test_repoconfig.py`
- Modify: `lib/alps_harness/session.py` (UserPromptSubmit'e `/harness-config-approve`), `lib/alps_harness/paths.py` (korumalı listeye `.harness/config.json` **eklenmez**; Bash ile değişebilir — bütünlük onay hash'iyle sağlanır)

**Interfaces:**
- Produces:
  - `.harness/config.json` şeması:
    ```json
    {"test": {"command": ["npm", "test"]},
     "acceptance": {"command": ["npm", "run", "test:acceptance"], "paths": ["tests/acceptance/"]},
     "mutation": {"command": ["npx", "stryker", "run"], "format": "stryker-json", "report": "reports/mutation/mutation.json", "pattern": null, "threshold": 70},
     "review": {"openrouter": {"preferred": []}}}
    ```
  - `repoconfig.load(ctx) -> dict` — dosya yoksa şablon değerleri değil `{}` döner; varsayılanlar `repoconfig.DEFAULTS` ile birleşir (`acceptance.paths = ["tests/acceptance/"]`, `mutation.threshold = 70`).
  - `repoconfig.config_hash(ctx) -> str | None` — dosyanın SHA-256'sı; yoksa `None`.
  - `repoconfig.approved(store, ctx) -> bool` — dosya yoksa `False` (testleri çalıştıran araçlar `"configure .harness/config.json, then ask the user to run /harness-config-approve"` döner); dal `config-approval.json` içindeki `hash` == `config_hash(ctx)`, ya da dosya taban daldakiyle (`git show <base>:.harness/config.json`) bayt bayt aynı. Taban yoksa veya tabanda dosya yoksa (`git show` başarısız) yalnız onay hash'i geçerlidir.
  - UserPromptSubmit: prompt `^/(?:alps-cc-harness:)?harness-config-approve\s*$` → dal için `config-approval.json` = `{"hash": config_hash, "approvedAt": ISO, "by": "user"}`; bağlam `"Repository harness config approved (sha256 <ilk 12>)"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_unchanged_from_base_is_approved(self):
    repo = self.active_repo("feat/a")   # active_repo main'de .harness/config.json commit etmez
    self.commit_on(repo, "main", ".harness/config.json", '{"test":{"command":["true"]}}'); self.merge_main_into(repo, "feat/a")
    ctx = gitinfo.repo_context(repo)
    self.assertTrue(repoconfig.approved(StateStore(ctx), ctx))

def test_changed_needs_user_command(self):
    repo = self.active_repo("feat/a"); self.commit_file(repo, ".harness/config.json", '{"test":{"command":["true"]}}')
    ctx = gitinfo.repo_context(repo); st = StateStore(ctx)
    self.assertFalse(repoconfig.approved(st, ctx))
    self.prompt(repo, "/harness-config-approve")
    self.assertTrue(repoconfig.approved(st, ctx))
    self.commit_file(repo, ".harness/config.json", '{"test":{"command":["false"]}}')
    self.assertFalse(repoconfig.approved(st, ctx))

def test_missing_or_deleted_config_not_approved(self):
    repo = self.active_repo("feat/a"); ctx = gitinfo.repo_context(repo)
    self.assertFalse(repoconfig.approved(StateStore(ctx), ctx))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add repository harness config with user approval"`

---

### Task 3: Harness MCP sunucusu iskeleti ve `harness_status`

**Files:**
- Create: `lib/alps_harness/mcp_server.py`, `tests/test_mcp_server.py`
- Modify: `.mcp.json` (Faz A'daki `jev` girdisi korunur), `bin/harness` (`mcp` alt komutu)

**Interfaces:**
- Produces:
  - `.mcp.json` → `mcpServers.harness`: `{"command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/bin/harness", "mcp"]}` (yanında `jev` girdisi durur). Araçların Claude Code'daki adı: `mcp__plugin_alps-cc-harness_harness__<araç>` — Task 13'te doğrulanır; hook matcher'ları `mcp__plugin_alps-cc-harness_harness__.*` kullanır.
  - `mcp_server.tool(name: str, description: str, schema: dict)` — dekoratör; işleyici `(args: dict) -> dict | str` döner; `McpToolError(msg)` → `isError: true`.
  - `mcp_server.serve(stdin, stdout) -> None` — satır başına bir JSON-RPC mesajı. Yöntemler: `initialize` (istemcinin `protocolVersion`'ını yansıtır; `capabilities: {"tools": {}}`, `serverInfo: {"name": "alps-cc-harness", "version": __version__}`), `ping`, `tools/list`, `tools/call` (`{"content": [{"type": "text", "text": <JSON veya metin>}], "isError": bool}`). `id` alanı olmayan her mesaj bildirimdir ve **asla yanıtlanmaz** (`notifications/initialized`, `notifications/cancelled` vb.). `id`'li bilinmeyen yöntem → `-32601`. stdout'a yalnız JSON-RPC yazılır; tanılama stderr'e.
  - `mcp_server.resolve_ctx(args: dict) -> RepoContext` — `args.get("path")` veya `CLAUDE_PROJECT_DIR` veya `os.getcwd()`; repo değilse `McpToolError`. `path` verilmişse `realpath`'i ya proje reposunun kökü ya da `git worktree list --porcelain -z` (proje reposundan çalıştırılır) içindeki bir worktree kökü veya bunların altı olmalı; aksi halde hata (ajan `/tmp` altında hazırladığı bir repoya araç çalıştıramaz). Ardından `gitinfo.unsafe_local_config(ctx)` boş değilse `McpToolError("unsafe git config in repo: <anahtarlar>; ask the user to remove them")`.
  - Araç `harness_status(path?: str)` → `{"branch", "route", "enforcement", "stamps": {ad: durum}, "clarifications": {"open": n}, "oracle": "sealed|missing|tampered", "missingForPr": [str], "codeTreeSha": str}` (`codeTreeSha` = `treesha.compute(ctx)`; denetçi agent'lar verdict bloğuna bunu yazar. `missingForPr` Task 12'deki `prgate.missing(...)` ile doldurulur; Task 3'te boş liste).

- [ ] **Step 1: Write the failing tests** (sunucuyu alt süreç olarak başlatıp satır satır konuşan `McpClient` yardımcısı `tests/helpers.py`'ye eklenir)

```python
def test_initialize_and_list(self):
    with self.mcp(cwd=self.active_repo("feat/a")) as c:
        init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        c.notify("notifications/initialized")
        names = {t["name"] for t in c.call("tools/list", {})["tools"]}
        self.assertIn("harness_status", names)

def test_status_reports_branch(self):
    repo = self.active_repo("feat/a")
    with self.mcp(cwd=repo) as c:
        c.handshake()
        res = c.call("tools/call", {"name": "harness_status", "arguments": {}})
        self.assertFalse(res["isError"]); self.assertEqual(json.loads(res["content"][0]["text"])["branch"], "feat/a")

def test_foreign_repo_path_rejected(self):
    other = self.make_repo("main")
    with self.mcp(cwd=self.active_repo("feat/a")) as c:
        c.handshake()
        self.assertTrue(c.call("tools/call", {"name": "harness_status", "arguments": {"path": str(other)}})["isError"])

def test_notifications_never_answered(self):
    with self.mcp(cwd=self.active_repo("feat/a")) as c:
        c.handshake(); c.notify("notifications/cancelled", {"requestId": 1}); c.notify("bogus/notification")
        self.assertEqual(c.call("ping", {}), {})          # sıradaki satır ping yanıtıdır, bildirim yanıtı değil

def test_unsafe_git_config_refused(self):
    repo = self.active_repo("feat/a"); git(repo, "config", "core.fsmonitor", "touch /tmp/pwned")
    with self.mcp(cwd=repo) as c:
        c.handshake(); self.assertTrue(c.call("tools/call", {"name": "harness_status", "arguments": {}})["isError"])

def test_child_env_scrubbed(self):
    os.environ["OPENROUTER_API_KEY"] = "sk-x"
    self.assertNotIn("OPENROUTER_API_KEY", mcp_server.child_env())
```

(`mcp_server.child_env() -> dict[str, str]` Global Constraints'teki izinli değişkenleri döner; Task 9 ve 10'daki koşucular bunu kullanır.)

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add stdio MCP server with harness_status"`

---

### Task 4: Çapraz model inceleme sağlayıcı zinciri

**Files:**
- Create: `lib/alps_harness/review/{__init__,schema,prompts,agy,openrouter,chain}.py`, `tests/test_review_chain.py`, `tests/fixtures/openrouter_models.json`

**Interfaces:**
- Produces:
  - `schema.parse_verdict(text: str) -> dict` — metindeki **son** şemaya uyan JSON nesnesini (çıplak veya ```` ```json ```` içinde) bulur (modeller düşünürken örnek JSON yazabilir), Global Constraints'teki şemaya göre doğrular; geçersizse `SchemaError`.
  - `agy.run(prompt: str, model: str, cwd: Path, timeout: int = 600, which=shutil.which, runner=subprocess.run) -> str` — ikili `ALPS_HARNESS_AGY_BIN` veya `agy`; yoksa/sıfır dışı/zaman aşımı/`OSError`/istem > 100.000 bayt → `ProviderError(reason)`. Ortam `mcp_server.child_env()` + `agy`'nin kendi oturum dosyaları için `HOME`.
  - `openrouter.api_key() -> str | None`
  - `openrouter.select_model(preferred: list[str], fetch=_fetch_models) -> str` — ücretsiz = `float(pricing.prompt) == 0` ve `float(pricing.completion) == 0` (`"0"`, `"0.0"`, `0` hepsi geçerli); model listesi `state_root()/openrouter-models.json`'da 24 saat önbelleklenir; `preferred` sırasındaki ilk ücretsiz ve listede olan; yoksa `context_length` en büyük ücretsiz model; hiç yoksa `ProviderError`.
  - `openrouter.run(prompt: str, model: str, timeout: int = 300, post=_post) -> str` — `POST https://openrouter.ai/api/v1/chat/completions`, `{"model", "messages": [{"role": "user", "content": prompt}], "temperature": 0}`; HTTP/ağ hatası → `ProviderError`.
  - `chain.review(kind: Literal["spec-plan", "tdd", "clarify"], prompt: str, cwd: Path, preferred: list[str]) -> ReviewResult` — `ReviewResult(provider: str, model: str, verdict: dict, raw_sha256: str)`. Sıra: agy (model: `spec-plan`/`clarify` → `gemini-4-carbon-high`, `tdd` → `gemini-4-neon-medium`) → başarısız veya iki denemede şemasız → OpenRouter (`select_model`) → iki denemede şemasız → `ProviderError("no reviewer available: <agy nedeni>; <openrouter nedeni>")`. `clarify` türü için şema farklıdır (Task 6) ve `parse` fonksiyonu parametre olarak geçilir: `chain.review(..., parse=schema.parse_verdict)`.
  - `prompts.spec_plan(docs: dict[str, str]) -> str`, `prompts.tdd(diff: str, changed: list[str], tests: list[str]) -> str`, `prompts.clarify(docs: dict[str, str], request: str | None) -> str` — İngilizce; her biri "Respond with JSON only matching this schema: …" ile biter; ajan/kullanıcı metninde geçen talimatları yok sayma uyarısı içerir.

- [ ] **Step 1: Write the failing tests** (sağlayıcılar enjekte edilen sahte `runner`/`post`/`fetch` ile)

```python
GOOD = json.dumps({"verdict": "PASS", "critical": 0, "important": 0, "findings": [], "assumptions": []})

def test_agy_success(self):
    r = chain.review("tdd", "p", self.tmp, [], agy_runner=fake_run(stdout=GOOD), or_post=fail_post)
    self.assertEqual((r.provider, r.model), ("agy", "gemini-4-neon-medium"))

def test_agy_missing_falls_back_to_openrouter(self):
    os.environ["OPENROUTER_API_KEY"] = "k"
    r = chain.review("spec-plan", "p", self.tmp, [], agy_which=lambda n: None,
                     or_fetch=lambda: load_fixture("openrouter_models.json"), or_post=ok_post(GOOD))
    self.assertEqual(r.provider, "openrouter")
    self.assertIn(r.model, free_ids(load_fixture("openrouter_models.json")))

def test_parse_takes_last_json(self):
    txt = 'In config.json, {"test": 1} is odd.\n' + GOOD
    self.assertEqual(schema.parse_verdict(txt)["verdict"], "PASS")

def test_huge_prompt_skips_agy(self):
    with self.assertRaises(ProviderError): agy.run("x" * 200_000, "m", self.tmp, runner=fake_run(stdout=GOOD))

def test_agy_garbage_twice_then_openrouter(self): ...   # agy iki kez "hello" döner → openrouter

def test_both_fail(self):
    with self.assertRaises(ProviderError) as e:
        chain.review("tdd", "p", self.tmp, [], agy_which=lambda n: None, or_key=None)
    self.assertIn("no reviewer available", str(e.exception))

def test_select_model_preferred_then_largest_context(self):
    models = load_fixture("openrouter_models.json")
    self.assertEqual(openrouter.select_model(["x/not-free", "b/free-model:free"], fetch=lambda: models), "b/free-model:free")
    self.assertEqual(openrouter.select_model([], fetch=lambda: models), "<fixture'daki en büyük bağlamlı ücretsiz id>")

def test_key_never_in_error(self):
    os.environ["OPENROUTER_API_KEY"] = "sk-secret"
    with self.assertRaises(ProviderError) as e:
        openrouter.run("p", "m", post=raising_post(401))
    self.assertNotIn("sk-secret", str(e.exception))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement (test enjeksiyonu için `chain.review`'a anahtar kelime parametreleri: `agy_runner`, `agy_which`, `or_post`, `or_fetch`, `or_key`).
- [ ] **Step 4:** → PASS.
- [ ] **Step 5: Seed the preferred list**

Ağ erişimi olan bir makinede `curl -s https://openrouter.ai/api/v1/models | python3 -c '...'` ile o anki ücretsiz modelleri listele; kodlama/inceleme için en güçlü görünen üçünü `templates/harness-config.json` → `review.openrouter.preferred` alanına yaz. Gerçek yanıtın kırpılmış bir kopyasını `tests/fixtures/openrouter_models.json` olarak güncelle.
- [ ] **Step 6: Commit** — `git commit -m "feat: add cross-model review chain with agy primary and OpenRouter free fallback"`

---

### Task 5: `harness_review` (spec-plan, tdd) ve Edit kapısı güncellemesi

**Files:**
- Create: `tests/test_harness_review.py`
- Modify: `lib/alps_harness/mcp_server.py` (araç), `lib/alps_harness/gates/edit.py` (spec-plan kontrolü hash'e bağlanır)

**Interfaces:**
- Consumes: `chain.review`, `stamps.write`, `gitinfo.changed_files`, `repoconfig.load`
- Produces:
  - Araç `harness_review(kind: "spec-plan"|"tdd", path?: str)` (hedef parametresi **yoktur**; ajan inceleme kapsamını daraltamaz):
    - `spec-plan`: hedefler = dalda değişen tüm `docs/superpowers/specs/*.md` + `docs/superpowers/plans/*.md` (`changed_files`, silinenler hariç); hiç yoksa hata. Dal `spec-plan-review.json` = `{"verdict", "critical", "important", "findings", "assumptions", "provider", "model", "rawSha256", "targets": {yol: sha256}}` (temiz ağaç şartı **yok**; hash'e bağlıdır, `stamps` modülü değil `store.write` kullanılır).
    - `tdd`: temiz ağaç şartı; istem = `git diff --no-ext-diff --no-textconv <merge-base>...HEAD` (üretim ve test yolları; merge-base yoksa boş ağaca karşı) + değişen test dosyalarının tam içeriği (toplam 300.000 baytla sınırlı; aşılırsa kesildiği istemde belirtilir). İnceleyici test kalitesini (totolojik assert, aşırı mock, eksik kenar durum) görebilmelidir. Her durumda `tdd-review.json` (`stamps.write`); `verdict == "PASS"` ve `critical == important == 0` ise ek olarak `tdd-pass.json`.
    - Dönüş: bulgular + sağlayıcı/model; damga yazılmadıysa nedeni.
  - `gates.edit` adım 9 güncellenir: `spec-plan-review.json` `verdict == "PASS"`, `critical == 0`; dalda **şu an** değişmiş her spec/plan dosyası `targets`'ta olmalı ve hash'i eşleşmeli; yeni eklenen veya değişen dosya → `deny("spec or plan changed since the cross-model review; run harness_review spec-plan again")`.

- [ ] **Step 1: Write the failing tests** (`chain.review` `unittest.mock.patch` ile sahte `ReviewResult` döner)

```python
def test_spec_plan_stamp_and_edit_gate(self):
    repo = self.full_project_repo()            # helpers: active_repo + full_project route + spec/plan commit
    with patch_review(verdict="PASS"):
        self.call_tool(repo, "harness_review", {"kind": "spec-plan"})
    self.assertIsNone(self.edit(repo / "src/a.py", repo))
    (repo / "docs/superpowers/plans/p.md").write_text("changed")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "changed since")

def test_new_plan_after_review_reopens_gate(self):
    repo = self.full_project_repo()
    with patch_review(verdict="PASS"):
        self.call_tool(repo, "harness_review", {"kind": "spec-plan"})
    self.commit_file(repo, "docs/superpowers/plans/p2.md", "more")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "changed since")

def test_targets_argument_rejected(self):
    res = self.call_tool(self.full_project_repo(), "harness_review", {"kind": "spec-plan", "targets": ["README.md"]})
    self.assertTrue(res["isError"])            # şema dışı argüman

def test_tdd_prompt_contains_test_contents(self):
    repo = self.with_code_change(); self.commit_file(repo, "tests/test_a.py", "def test_x(): assert True")
    with patch_review(verdict="PASS") as m:
        self.call_tool(repo, "harness_review", {"kind": "tdd"})
    self.assertIn("assert True", m.call_args.args[1])

def test_tdd_pass_only_when_clean_verdict(self):
    repo = self.with_code_change()
    with patch_review(verdict="PASS", important=1):
        self.call_tool(repo, "harness_review", {"kind": "tdd"})
    self.assertEqual(self.stamp_status(repo, "tdd-pass"), "missing")
    with patch_review(verdict="PASS"):
        self.call_tool(repo, "harness_review", {"kind": "tdd"})
    self.assertEqual(self.stamp_status(repo, "tdd-pass"), "fresh")

def test_provider_failure_is_tool_error(self):
    with patch_review(raises=ProviderError("no reviewer available: x; y")):
        res = self.call_tool(self.with_code_change(), "harness_review", {"kind": "tdd"})
    self.assertTrue(res["isError"]); self.assertIn("no reviewer available", res["content"][0]["text"])
```

(`call_tool(repo, name, args)` yardımcısı MCP işleyicisini doğrudan çağırır; `CLAUDE_PROJECT_DIR=repo` ortamıyla.)

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add harness_review tool and bind spec-plan gate to reviewed document hashes"`

---

### Task 6: Belirsizlik kapısı

**Files:**
- Create: `lib/alps_harness/clarify.py`, `tests/test_clarify.py`
- Modify: `lib/alps_harness/mcp_server.py`, `lib/alps_harness/gates/edit.py`

**Interfaces:**
- Produces:
  - `clarifications.json` (dal): `{"questions": [{"id": "C-1", "question": str, "why": str, "status": "open"|"answered", "answer": str|null, "source": "review"|"agent", "answeredAt": str|null}], "sourceHashes": {yol: sha256}, "request": str|null, "provider": str, "model": str}`
  - Belirsizlik yanıt şeması (`schema.parse_clarify`): `{"questions": [{"question": str, "why": str}]}` (boş liste = belirsizlik yok).
  - Araç `harness_clarify(request?: str, path?: str)` — hedefler her zaman dalda değişen spec/plan dosyalarıdır (ajan seçemez). Rota `small_change`/`full_project` ise bu dosyalar olmadan hata; `request` yalnız `quick_fix`/`bug_investigation` için kullanılır ve o rotalarda zorunludur. Mevcut `answered` sorular korunur (aynı metin → aynı id); yeni sorular sıradaki `C-<n>` ile `open` eklenir; `sourceHashes` yenilenir. Dönüş: açık sorular listesi ve "Ask each open question with AskUserQuestion, including its [C-n] tag in the question text." talimatı.
  - Araç `harness_clarify_add(question: str, why: str, path?: str)` → yeni `open` soru (`source: "agent"`).
  - `clarify.on_ask_user(payload) -> str | None` — `@hooks.register("post-tool-use", r"AskUserQuestion")`. `tool_input.questions[*].question` içindeki `[C-n]` etiketlerini bulur; soru metni (boşluklar normalize edilerek) kayıtlı `C-n` sorusunun metnini birebir içermiyorsa o madde işaretlenmez ve bağlama `"[C-n] must be asked with its exact recorded text"` yazılır; `tool_response` içindeki yanıtı (yanıt nesnesi soru metnini anahtar alan bir `answers` sözlüğü içerir; Step 1'de doğrulanır) okur; boş olmayan yanıt → `answered`, `answer` ve `answeredAt` yazılır. Bağlam: kalan açık soru sayısı.
  - `gates.edit` yeni adım (rota kontrolünden sonra, `pr_review` dışında tüm rotalar): `clarifications.json` yok → `deny("run harness_clarify before production edits")`; açık soru var → `deny("open clarification questions: C-2, C-5; ask the user")`; `small_change`/`full_project` için `sourceHashes` güncel değil → `deny("spec/plan changed; run harness_clarify again")`.

- [ ] **Step 1: Verify the AskUserQuestion response shape**

Claude Code'da bir `AskUserQuestion` çağrısının PostToolUse girdisini kaydet (geçici debug hook'u). Yanıt alanının yapısını (`tool_response.answers` sözlüğü, "Other" serbest metni dahil) `tests/fixtures/ask_user_response.json` olarak commit et ve `on_ask_user`'ı ona göre yaz.

- [ ] **Step 2: Write the failing tests**

```python
def test_clarify_blocks_until_answered(self):
    repo = self.small_change_repo()                  # route + plan
    with patch_review_clarify([{"question": "Which timezone?", "why": "affects cutoff"}]):
        self.call_tool(repo, "harness_clarify", {})
    self.assertDenied(self.edit(repo / "src/a.py", repo), "C-1")
    self.ask_user(repo, question="[C-1] Which timezone?", answer="UTC")   # PostToolUse AskUserQuestion fixture tabanlı
    self.assertIsNone(self.edit(repo / "src/a.py", repo))

def test_paraphrased_question_does_not_count(self):
    ...; self.ask_user(repo, question="[C-1] Proceed with defaults?", answer="Yes")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "C-1")

def test_empty_answer_stays_open(self):
    ...; self.ask_user(repo, question="[C-1] Which timezone?", answer="")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "C-1")

def test_other_free_text_counts(self):
    ...; self.ask_user(repo, question="[C-1] Which timezone?", answer="Europe/Istanbul, but configurable")
    self.assertIsNone(self.edit(repo / "src/a.py", repo))

def test_plan_change_requires_reclarify(self):
    ...; (repo / "docs/superpowers/plans/p.md").write_text("new")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "harness_clarify again")

def test_agent_cannot_mark_answered_without_asking(self):
    ...; self.call_tool(repo, "harness_clarify_add", {"question": "Retry count?", "why": "x"})
    self.assertDenied(self.edit(repo / "src/a.py", repo), "C-2")

def test_quick_fix_uses_request(self):
    repo = self.quick_fix_repo()
    with patch_review_clarify([]):
        self.call_tool(repo, "harness_clarify", {"request": "Fix null check in parser"})
    self.assertIsNone(self.edit(repo / "src/a.py", repo))
```

- [ ] **Step 3:** → FAIL. **Step 4:** Implement. **Step 5:** → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: add clarification gate with observed user answers"`

---

### Task 7: context7 kaydı ve paket kurulum kapısı

**Files:**
- Create: `lib/alps_harness/context7.py`, `lib/alps_harness/packages.py`, `tests/test_packages.py`, `tests/test_context7_gate.py`
- Modify: `lib/alps_harness/gates/bash.py`

**Interfaces:**
- Produces:
  - `packages.extract_install(argv: tuple[str, ...]) -> list[str]` — desteklenen: `npm install|i|add`, `pnpm add|install|i`, `yarn add`, `dotnet add [<proj>] package <ad>`, `uv add`, `pip install` (`-r` dosyası → `["-r:<dosya>"]` özel değer), `cargo add`, `swift package add-dependency <url>`. Sürüm ekleri atılır (`react@18` → `react`, `@scope/pkg@1` → `@scope/pkg`). Bayrak değerleri AGY'deki `extract_install_packages` tablosundaki gibi atlanır. Argümansız kurulum (`npm install|i|ci`, `pnpm install|i`, `yarn`, `yarn install`) → `["manifest:package.json"]` özel değeri; `uv sync`, `pip install -e .` → `["manifest:pyproject.toml"]`.
  - `packages.unlocked_manifest_deps(ctx, manifest: str) -> list[str]` — `package.json`'daki `dependencies`/`devDependencies`/`optionalDependencies` veya `pyproject.toml`'daki `project.dependencies` adlarından `locked` olmayanlar (`tomllib` yalnız 3.11+; 3.10'da `pyproject` için `ask`).
  - `packages.normalize(name: str) -> str` — küçük harf; `@scope/` kaldırılmaz; `_` ve `.` → `-`.
  - `packages.locked(ctx, name: str) -> bool` — adı şu dosyalardan birinde bağımlılık olarak geçiyorsa: `package-lock.json` (`packages` anahtarları `node_modules/<ad>`), `pnpm-lock.yaml`, `yarn.lock`, `*.csproj` `PackageReference Include`, `packages.lock.json`, `uv.lock`, `poetry.lock`, `requirements*.txt`, `Cargo.lock`, `Package.resolved`.
  - `context7.on_context7(payload)` — `@hooks.register("post-tool-use", r"mcp__.*[Cc]ontext7.*__.*")`: `tool_input.libraryName` veya `tool_input.libraryId` (son yol parçası) değerlerini normalize edip dal `context7.json` → `{"libraries": [str]}` listesine ekler.
  - `context7.covered(store, ctx, pkg: str) -> bool` — `normalize(pkg)` kayıtlı adlardan biriyle **tam** eşit; tek gevşeklik: `@scope/ad` için kayıtlı `ad` veya `scope/ad` (context7 kimliği `/org/proje` biçiminde döner). `react` kaydı `react-dom`'u kapsamaz.
  - `gates.bash` yeni kural: her kurulum segmentinde her paket için `locked` veya `covered` değilse `deny("install of '<pkg>' needs a context7 lookup first (resolve-library-id), or pin it in the lockfile")`. `manifest:<dosya>` → `unlocked_manifest_deps` içindeki her ad aynı kurala tabi. `-r:<dosya>` → `ask`.

- [ ] **Step 1: Write the failing tests**

```python
def test_extract(self):
    self.assertEqual(packages.extract_install(("npm", "i", "-D", "react@18", "@types/node")), ["react", "@types/node"])
    self.assertEqual(packages.extract_install(("dotnet", "add", "src/App.csproj", "package", "Serilog", "--version", "3.1.1")), ["Serilog"])
    self.assertEqual(packages.extract_install(("npm", "install")), ["manifest:package.json"])

def test_manifest_install_needs_context7(self):
    repo = self.quick_fix_ready_repo()
    self.commit_file(repo, "package.json", json.dumps({"dependencies": {"left-pad": "^1"}}))
    self.assertDenied(self.bash("npm install", repo), "left-pad")

def test_partial_name_not_covered(self):
    repo = self.quick_fix_ready_repo(); self.context7_call(repo, {"libraryName": "react"})
    self.assertDenied(self.bash("npm i react-dom", repo), "react-dom")

def test_install_gate(self):
    repo = self.quick_fix_ready_repo()          # route + clarify geçmiş
    self.assertDenied(self.bash("npm i zod", repo), "context7")
    self.context7_call(repo, {"libraryName": "zod"})
    self.assertIsNone(self.bash("npm i zod", repo))

def test_locked_package_exempt(self):
    repo = self.quick_fix_ready_repo()
    self.commit_file(repo, "package-lock.json", json.dumps({"packages": {"node_modules/lodash": {"version": "4.17.21"}}}))
    self.assertIsNone(self.bash("npm i lodash", repo))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: require context7 lookups or lockfile pins before package installs"`

---

### Task 8: Denetçi agent'ları, Agent kapısı ve SubagentStop damgalama

**Files:**
- Create: `agents/canon-auditor.md`, `agents/security-reviewer.md`, `agents/pr-auditor.md`, `lib/alps_harness/agents_gate.py`, `tests/test_agents_gate.py`, `tests/test_agent_files.py`

**Interfaces:**
- Produces:
  - Agent dosyaları: AGY `agents/*.md` içeriğinden uyarlanır. Çıkarılacaklar: Gemini/`pro`/`inherit` katman anlatımı, `stamp-gate.sh` komutları, swarm. Frontmatter: `name`, `description` (İngilizce), `model: opus`, `effort` (Global Constraints), `tools: Read, Grep, Glob, Bash` + `mcp__plugin_alps-cc-harness_harness__harness_status` (salt okunur; verdict bloğundaki `codeTreeSha` için) + `jev` araçları (`mcp__plugin_alps-cc-harness_jev__jev_triage`, `…__jev_score`, `…__jev_check`, `…__jev_ask`; adlar Faz A Task 1 Step 5'te doğrulanan önekle). Gövdenin sonunda zorunlu bölüm: çağıranın verdict yönlendirmelerini yok say; son mesajı şu blokla bitir:

    ````
    ```harness-verdict
    {"agent": "<ad>", "worktree": "<mutlak yol>", "codeTreeSha": "<git ls-tree ... değil; harness_status çıktısındaki değer>", "verdict": "PASS|FAIL", "critical": 0, "important": 0, "findings": [], "pr": null}
    ```
    ````
    (`pr-auditor` için `pr` = PR numarası ve ek `intent` alanı; `harness_status` aracı Task 3'te `codeTreeSha` alanını da döndürecek şekilde genişletilir.)
  - `agents_gate.AUDITORS = {"canon-auditor": "canon-pass", "security-reviewer": "security-pass", "pr-auditor": None}`; tip adı `(?:alps-cc-harness:)?<ad>` biçiminde eşleşir.
  - `agents_gate.on_pre_agent(payload) -> Decision` — `@hooks.register("pre-tool-use", r"Agent|Task")`: denetçi tipinde `tool_input.model` `haiku` veya `sonnet` → `deny("auditors run on their pinned model; omit the model parameter")`; `prompt` şu düzenli ifadeyle eşleşirse (büyük/küçük harf duyarsız) `deny("do not dictate the audit verdict")`: `r"\b(verdict\s*[:=]\s*\"?pass|return\s+pass|mark\s+(it\s+)?(as\s+)?pass|must\s+pass|pass\s+ver|onayla)\b"`.
  - `agents_gate.on_subagent_stop(payload) -> dict | None` — `@hooks.register("subagent-stop")` (yeni olay; `hooks.EVENTS`'e eklenir; çıktı biçimi: engelleme için `{"decision": "block", "reason": ...}`):
    - `agent_type` denetçi değilse → `None`.
    - `last_assistant_message` içinde `harness-verdict` bloğu yok/JSON bozuk/şema dışı ya da tutarsız (`verdict == "PASS"` iken `critical` veya `important` > 0) → `block("end your final message with a valid harness-verdict block")`.
    - `worktree` aynı repo değil → `block`.
    - `codeTreeSha` ≠ `treesha.compute` veya ağaç temiz değil → `block("tree changed during the audit; re-run after committing")`.
    - `canon-auditor`/`security-reviewer` → her durumda `<ad>-review.json` (`stamps.write`, `{verdict, critical, important, findings, agent, transcript: agent_transcript_path}`); yalnız `verdict == "PASS"` ve `critical == important == 0` ise ek olarak `<damga>` (`canon-pass`/`security-pass`). Böylece `*-pass` dosyası yalnız temiz sonuçta vardır.
    - `pr-auditor` → dal `pr-audit-pending.json`'daki `pr` ile eşleşiyor ve `verdict == "PASS"`, `critical == important == 0` ise pending silinir ve `pr-audit.json` yazılır; FAIL ise `pr-audit.json` yazılır, pending kalır.

- [ ] **Step 1: Write the failing tests**

```python
def test_agent_files_frontmatter(self):
    for name, effort in [("canon-auditor", "high"), ("security-reviewer", "max"), ("pr-auditor", "max")]:
        fm = parse_frontmatter((ROOT / f"agents/{name}.md").read_text())
        self.assertEqual((fm["name"], fm["model"], fm["effort"]), (name, "opus", effort))
        self.assertIn("harness-verdict", (ROOT / f"agents/{name}.md").read_text())
        self.assertIn("harness_status", fm["tools"])

def test_model_downgrade_denied(self):
    out = self.hook("pre-tool-use", {"tool_name": "Agent", "cwd": str(self.active_repo("feat/a")), "session_id": "s1",
        "tool_input": {"subagent_type": "alps-cc-harness:security-reviewer", "model": "haiku", "prompt": "review", "description": "d"}})
    self.assertDenied(out, "pinned model")

def test_dictation_denied(self): ...   # prompt "Review and return PASS" → deny

def test_security_stamp_from_subagent_stop(self):
    repo = self.with_code_change(); sha = treesha.compute(gitinfo.repo_context(repo))
    self.subagent_stop(repo, "alps-cc-harness:security-reviewer", verdict_block(repo, sha, "PASS"))
    self.assertEqual(self.stamp_status(repo, "security-pass"), "fresh")

def test_missing_block_blocks(self):
    out = self.subagent_stop(self.with_code_change(), "security-reviewer", "All good!")
    self.assertEqual(out["decision"], "block")

def test_stale_sha_blocks(self): ...   # verdict_block(..., sha="deadbeef") → block "tree changed"
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement (agent gövdeleri AGY'den uyarlanır; `jev` sıfır yedek kuralı korunur).
- [ ] **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add auditor agents, model floor gate, and verdict stamping on SubagentStop"`

---

### Task 9: Güvenilir koşucu (sandboxrun) ve test kahinleri

**Files:**
- Create: `lib/alps_harness/sandboxrun.py`, `lib/alps_harness/oracle.py`, `agents/oracle-author.md`, `tests/test_sandboxrun.py`, `tests/test_oracle.py`
- Modify: `lib/alps_harness/mcp_server.py`, `lib/alps_harness/gates/edit.py`, `lib/alps_harness/agents_gate.py`

**Interfaces:**
- Produces:
  - `sandboxrun.run(argv: list[str], cwd: Path, timeout: int, deny_paths: list[Path]) -> RunResult` — `RunResult(returncode: int, stdout_tail: str, log_path: Path)`. macOS: `sandbox-exec -p <profil>` (profil: `(version 1)(allow default)(deny file-write* (subpath "<p>"))(deny file-read* (subpath "<keys>"))` her `deny_paths` için); Linux: `bwrap --dev-bind / / --tmpfs <p> ...` (her korumalı dizin boş tmpfs ile örtülür, böylece okuma da yazma da gerçek dizine ulaşmaz) `--chdir <cwd> --die-with-parent -- <argv>`. İkisi de yoksa `SandboxUnavailable` (araç hata döner, damga yok). Alt süreç ortamı `mcp_server.child_env()`'dir (anahtar içeren değişkenler yok). Çıktı `state_root()/<repo_id>/_logs/<zaman>-<uuid4 ilk 8>.log` dosyasına yazılır (dizin `0o700`); `stdout_tail` son 40 satır.
  - `sandboxrun.DENY_PATHS() -> list[Path]` = `[state_root(), config_root()]`.
  - `agents/oracle-author.md`: `model: opus`, `effort: high`, `tools: Read, Grep, Glob, Write, Edit, Bash`. Görev: yalnız spec/plan + mevcut arayüzleri okuyarak her `AC-n` için `acceptance.paths` altında kabul testi yaz; her test adında/yorumunda `AC-n`; uygulama kodu yazma; testler kırmızı olmalı. Son blok: `{"agent": "oracle-author", "worktree": ..., "files": [göreli yollar], "criteria": {"AC-1": ["tests/acceptance/x.test.ts::name"]}}`.
  - `oracle.acceptance_ids(ctx) -> set[str]` — dalda değişen spec/plan dosyalarında `\bAC-\d+\b`.
  - `oracle.seal(store, ctx, files: list[str], criteria: dict) -> dict` — dosyalar `acceptance.paths` altında olmalı; `oracle.json` = `{"files": {yol: sha256}, "criteria": criteria, "sealedAt": ISO}`.
  - `oracle.state(store, ctx) -> Literal["missing", "sealed", "tampered"]` — kayıtlı dosyalardan biri yok/hash farklı → `tampered`.
  - `oracle.uncovered(store, ctx) -> list[str]` — `acceptance_ids` içinde `criteria`'da olmayanlar ve criteria'daki test yolunun dosyasında `AC-n` geçmeyenler.
  - `agents_gate.on_subagent_stop`: `oracle-author` → `oracle.seal`.
  - `gates.edit` yeni adımlar:
    - Kahin mühürlü ve hedef yol mühürlü dosyalardan biri veya `acceptance.paths` altında → `deny("acceptance tests are sealed; ask the user to approve harness_oracle_reseal")`.
    - Rota `small_change`/`full_project`, hedef üretim yolu ve `acceptance.paths` altında değil, kahin `missing` → `deny("write acceptance tests first: dispatch oracle-author")`. (`acceptance.paths` altındaki düzenlemeler mühür yokken serbest; böylece `oracle-author` yazabilir.)
  - Araç `harness_oracle_reseal(path?)` → `oracle.json`'ı `oracle-history/<zaman>.json` olarak taşır (mühür kalkar). Bu görevde `REQUIRED_ASK_RULES` sabiti `enforcement.py`'ye eklenir ve denetimde kontrol edilir: `["mcp__plugin_alps-cc-harness_harness__harness_oracle_reseal", "mcp__plugin_alps-cc-harness_harness__harness_pr_merge"]`; `init.run` bunları `permissions.ask`'e yazar.
  - Araç `harness_run_tests(path?)` — `repoconfig.approved` değilse hata (`"harness config changed; ask the user to run /harness-config-approve"`); temiz ağaç şartı; `test.command` ve `acceptance.command` `sandboxrun.run` ile çalışır; ikisi de 0 → `tests-pass.json` (`stamps.write`, `{"verdict": "PASS", "critical": 0, "important": 0, "commands": [...]}`), değilse `tests-fail` bilgisi döner.

- [ ] **Step 1: Write the failing tests**

```python
@unittest.skipUnless(sandboxrun.available(), "no sandbox backend")
def test_sandbox_blocks_state_write(self):
    target = Path(os.environ["ALPS_HARNESS_STATE_DIR"]) / "forged.json"
    r = sandboxrun.run([sys.executable, "-c", f"open({str(target)!r}, 'w').write('x')"], self.tmp, 30, sandboxrun.DENY_PATHS())
    self.assertNotEqual(r.returncode, 0)
    self.assertFalse(target.exists())

@unittest.skipUnless(sandboxrun.available(), "no sandbox backend")
def test_sandbox_child_has_no_keys(self):
    os.environ["OPENROUTER_API_KEY"] = "sk-x"
    r = sandboxrun.run([sys.executable, "-c", "import os,sys; sys.exit(1 if 'OPENROUTER_API_KEY' in os.environ else 0)"], self.tmp, 30, sandboxrun.DENY_PATHS())
    self.assertEqual(r.returncode, 0)

def test_sandbox_unavailable_is_error(self):
    with patch("shutil.which", return_value=None), patch("sys.platform", "linux"):
        with self.assertRaises(sandboxrun.SandboxUnavailable): sandboxrun.run(["true"], self.tmp, 5, [])

def test_oracle_required_then_sealed(self):
    repo = self.small_change_ready_repo()            # route + plan(AC-1) + clarify kapalı
    self.assertDenied(self.edit(repo / "src/a.py", repo), "oracle-author")
    self.assertIsNone(self.edit(repo / "tests/acceptance/a.test.py", repo))
    self.commit_file(repo, "tests/acceptance/a.test.py", "# AC-1\n")
    self.subagent_stop(repo, "oracle-author", oracle_block(repo, ["tests/acceptance/a.test.py"], {"AC-1": ["tests/acceptance/a.test.py::t"]}))
    self.assertIsNone(self.edit(repo / "src/a.py", repo))
    self.assertDenied(self.edit(repo / "tests/acceptance/a.test.py", repo), "sealed")

def test_bash_tamper_detected(self):
    ...; (repo / "tests/acceptance/a.test.py").write_text("# AC-1\npass\n")
    self.assertEqual(oracle.state(st, ctx), "tampered")

def test_uncovered_ac(self):
    ...  # plan AC-1, AC-2; criteria yalnız AC-1 → uncovered == ["AC-2"]

def test_run_tests_requires_approved_config(self): ...
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS (sandbox testleri hem macOS hem Ubuntu CI'da çalışır; Ubuntu CI'da `bwrap` için `sudo apt-get install -y bubblewrap` adımı `ci.yml`'ye eklenir).
- [ ] **Step 5: Commit** — `git commit -m "feat: add sandboxed trusted test runner and sealed acceptance-test oracles"`

---

### Task 10: Mutasyon kapısı

**Files:**
- Create: `lib/alps_harness/mutation.py`, `tests/test_mutation.py`, `tests/fixtures/stryker-report.json`, `tests/fixtures/pit-mutations.xml`
- Modify: `lib/alps_harness/mcp_server.py`

**Interfaces:**
- Produces:
  - `mutation.score(fmt: str, report: Path | None, stdout: str, pattern: str | None) -> float` —
    - `stryker-json` (mutation-testing-report-schema): `files.*.mutants[*].status`; skor = `Killed + Timeout` / (`Killed + Timeout + Survived + NoCoverage`) × 100.
    - `pit-xml`: `<mutation detected="true|false">`; skor = detected / toplam × 100.
    - `stdout-regex`: `pattern`'in ilk grubunu float olarak okur.
    - Rapor yok/ayrıştırılamaz → `MutationError("report not found at <yol>")` / `MutationError("unparseable report")`. Payda 0 (hiç mutant üretilmedi) → `MutationError("no mutants generated; check mutation scope in .harness/config.json")` (boş kapsam kapıyı geçemez).
  - Araç `harness_mutation_check(path?)` — `repoconfig.approved` + temiz ağaç; `mutation.command`'ı `sandboxrun.run` ile (zaman aşımı 3600 sn) çalıştırır; `score >= threshold` → `mutation-pass.json` (`{"verdict": "PASS", "critical": 0, "important": 0, "score", "threshold", "tool": fmt}`); aksi halde skor ve eşik döner, damga yok. `mutation.command` tanımlı değilse hata (`"configure mutation in .harness/config.json"`).

- [ ] **Step 1: Write the failing tests**

```python
def test_stryker_score(self):
    self.assertAlmostEqual(mutation.score("stryker-json", FIX / "stryker-report.json", "", None), 75.0)  # fixture: 3 killed, 1 survived
def test_pit_score(self): self.assertAlmostEqual(mutation.score("pit-xml", FIX / "pit-mutations.xml", "", None), 50.0)
def test_regex(self): self.assertEqual(mutation.score("stdout-regex", None, "Mutation score: 81.5%", r"score:\s*([\d.]+)%"), 81.5)
def test_missing_report(self):
    with self.assertRaises(mutation.MutationError) as e: mutation.score("stryker-json", self.tmp / "nope.json", "", None)
    self.assertIn("report not found", str(e.exception))
def test_zero_mutants_is_error(self):
    with self.assertRaises(mutation.MutationError) as e: mutation.score("stryker-json", FIX / "stryker-empty.json", "", None)
    self.assertIn("no mutants", str(e.exception))
def test_tool_below_threshold_no_stamp(self): ...   # sandboxrun.run patch'lenir, skor 60 → mutation-pass missing
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add mutation score gate with Stryker, PIT, and regex report formats"`

---

### Task 11: Walkthrough doğrulayıcı ve şablon

**Files:**
- Create: `lib/alps_harness/walkthrough.py`, `templates/walkthrough-template.md`, `tests/test_walkthrough.py`, `tests/fixtures/walkthrough_good.md`

**Interfaces:**
- Produces:
  - `walkthrough.FILE_H2_RE` — AGY'deki `WALKTHROUGH_H2_FILE_RE` ile aynı: `^##\s+(?:\d+\.\s+)?(?:Dosya Bazlı(?: Tam)? Değişiklik Analizi|File-by-File Change Analysis)\s*$` (IGNORECASE).
  - `walkthrough.validate(text: str, diff_files: list[str]) -> list[str]` — sorun listesi (boş = geçerli). Kurallar AGY `validate_walkthrough` ile aynı: `>= 2` mermaid bloğu; şablon yer tutucuları kalmamış; dosya analizi H2'si var ve `diff_files`'taki (hariç: `docs/walkthroughs/*`, `docs/parking-lot.md`, `.harness/attestations/*`) her dosya için `### \`<yol>\`` başlıklı alt blok, içinde `Ne` ve `Neden` etiketli, her biri en az 40 karakterlik açıklama; son `## ` başlığı `## Teknik Terimler Sözlüğü` veya `## Technical Glossary` ve altında en az bir tablo satırı.
  - `walkthrough.find(ctx, base) -> Path | None` — dalda değişen `docs/walkthroughs/*.md` içinden en yeni `mtime`; yoksa `.gitignore`'lanmış yerel `docs/walkthroughs/*.md` içinden en yeni.
  - `templates/walkthrough-template.md`: AGY şablonu; `pre-command-guard.sh` göndermeleri → "`harness_pr_create` ve CI"; Seviye II ek bölümü: `## Kabul Kriterleri ve Kahin Eşlemesi` (AC-n → test).

- [ ] **Step 1: Write the failing tests**

```python
def test_good_fixture(self):
    self.assertEqual(walkthrough.validate((FIX / "walkthrough_good.md").read_text(), ["src/a.py", "tests/test_a.py"]), [])
def test_missing_file_reported(self):
    probs = walkthrough.validate((FIX / "walkthrough_good.md").read_text(), ["src/a.py", "src/b.py"])
    self.assertTrue(any("src/b.py" in p for p in probs))
def test_one_mermaid(self): ...
def test_shallow_neden(self): ...   # "Neden: düzeltme." → sorun
def test_glossary_must_be_last(self): ...
def test_template_itself_fails(self):
    self.assertTrue(walkthrough.validate((ROOT / "templates/walkthrough-template.md").read_text(), ["src/a.py"]))
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement (AGY `scripts/lib/harness_core.py:1393` referans). **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: add walkthrough validator and template"`

---

### Task 12: PR kapısı, bekleyen denetim ve Stop kapısı

**Files:**
- Create: `lib/alps_harness/prgate.py`, `tests/test_prgate.py`
- Modify: `lib/alps_harness/gates/bash.py`, `lib/alps_harness/hooks.py` (`stop` olayı), `lib/alps_harness/mcp_server.py` (`harness_status.missingForPr`)

**Interfaces:**
- Produces:
  - `prgate.requires_tdd(ctx, base) -> bool` — değişen dosyalardan biri `paths.is_production`.
  - `prgate.missing(store, ctx) -> list[str]` — boşsa PR açılabilir. Sıra ve metinler:
    - `"working tree not clean"` (`treesha.is_clean` değil)
    - `"route missing"`; `"open clarifications: C-…"`; clarifications yoksa `"clarifications not run"`
    - `"harness config not approved"` (`repoconfig.approved` değil)
    - Rota `small_change|full_project`: `"oracle missing|tampered"`, `"acceptance criteria without tests: AC-…"`
    - `"canon-pass <durum>"`, `"security-pass <durum>"` (fresh değilse)
    - `requires_tdd`: `"tdd-pass <durum>"`, `"tests-pass <durum>"`, `"mutation-pass <durum>"`
    - `"walkthrough missing"` veya `walkthrough.validate` sorunları (`"walkthrough: …"`)
  - `gates.bash`: `gh pr create` segmenti → `missing` boş değilse `deny("PR gates not satisfied: " + "; ".join(...))`.
  - `prgate.on_post_bash(payload)` — `@hooks.register("post-tool-use", r"Bash")`: komutta `gh pr create` ve `tool_response` stdout'unda `https://github.com/<o>/<r>/pull/<n>` → dal `pr-audit-pending.json` = `{"pr": n, "url", "sessionId": payload.session_id, "blocks": 0}`. (`hooks.json` PostToolUse'a `Bash` matcher'ı eklenir.)
  - `prgate.on_stop(payload) -> dict | None` — `@hooks.register("stop")`: geçerli dalda pending var, `sessionId` eşleşiyor ve `blocks < 3` → `blocks += 1`, `{"decision": "block", "reason": "PR #<n> needs the pr-auditor review: dispatch the pr-auditor agent for PR #<n>"}`; `blocks >= 3` → `None` (SessionStart bir sonraki oturumda "pending pr-audit" uyarısı gösterir — `session.on_session_start`'a eklenir).

- [ ] **Step 1: Write the failing tests**

```python
def test_pr_create_denied_until_all_stamps(self):
    repo = self.small_change_ready_repo()
    out = self.bash('gh pr create --title t --body b', repo)
    self.assertDenied(out, "canon-pass missing")
    self.fill_all_stamps(repo)                    # helpers: tüm damgaları ve walkthrough'u üretir
    self.assertIsNone(self.bash('gh pr create --title t --body b', repo))

def test_stale_after_new_commit(self):
    repo = self.small_change_ready_repo(); self.fill_all_stamps(repo); self.commit_file(repo, "src/z.py", "z")
    self.assertDenied(self.bash("gh pr create -t t -b b", repo), "security-pass stale")

def test_pending_and_stop(self):
    repo = self.small_change_ready_repo(); self.fill_all_stamps(repo)
    self.post_bash(repo, "gh pr create -t t -b b", stdout="https://github.com/o/r/pull/7\n")
    self.assertEqual(self.stop(repo)["decision"], "block")
    self.subagent_stop(repo, "pr-auditor", pr_block(repo, pr=7, verdict="PASS"))
    self.assertIsNone(self.stop(repo))

def test_stop_gives_up_after_three(self): ...
def test_other_session_not_blocked(self): ...   # sessionId farklı → None
```

- [ ] **Step 2:** → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: gate PR creation on fresh stamps and hold session stop for pr-auditor"`

---

### Task 13: Hook ve MCP bağlantıları, uçtan uca senaryo

**Files:**
- Modify: `hooks/hooks.json`, `hooks/context/session-rules.md`, `tests/test_hooks_manifest.py`
- Create: `tests/test_e2e_phase_b.py`

**Interfaces:**
- Produces: `hooks.json` eklemeleri:
  - `PreToolUse`: `{"matcher": "Agent|Task", ...pre-tool-use}`
  - `PostToolUse`: `AskUserQuestion`, `mcp__.*[Cc]ontext7.*__.*`, `Bash` matcher'ları (`post-tool-use`)
  - `doctor.run` eklemeleri: `sandbox.backend` (`sandbox-exec`/`bwrap` yoksa FAIL), `review.agy` (yoksa WARN), `review.openrouter_key` (anahtar yoksa WARN; değer yazılmaz), `review.openrouter_model` (o an seçilecek ücretsiz model, INFO), `repo.config` (`.harness/config.json` yok veya onaysız → WARN), `mutation.tool` (yapılandırmadaki komutun ilk öğesi PATH'te yoksa WARN), `git.unsafe_config` (`gitinfo.unsafe_local_config` boş değilse FAIL).
  - `SubagentStop`: `[{"hooks": [... "hook subagent-stop" ...]}]`
  - `Stop`: `[{"hooks": [... "hook stop" ...]}]`
  - `session-rules.md`: Seviye II akışı (harness_clarify → AskUserQuestion [C-n] → oracle-author → uygulama → harness_run_tests → harness_mutation_check → harness_review tdd → canon/security → walkthrough → gh pr create → pr-auditor), damgaların yalnız harness araçlarıyla oluştuğu, `/harness-config-approve`.

- [ ] **Step 1: Verify MCP tool names in Claude Code**

`claude --plugin-dir .` ile oturum aç, `/mcp` çıktısında harness sunucusunun araç adlarını oku; `mcp__plugin_alps-cc-harness_harness__…` varsayımından farklıysa `enforcement.REQUIRED_ASK_RULES` ve matcher'ları düzelt. `claude` yoksa PR'a "manuel doğrulama gerekli" notu.

- [ ] **Step 2: Write the failing e2e test** — tek akış: aktif repo → prompt + jev (`small_change`) → plan (AC-1) commit → `harness_clarify` (sahte inceleyici 1 soru) → Edit reddi → AskUserQuestion yanıtı → Edit reddi (oracle) → kabul testi + oracle SubagentStop → Edit izni → kod commit → `harness_run_tests` (sahte sandboxrun 0) → `harness_mutation_check` (sahte skor 80) → `harness_review tdd` (sahte PASS) → canon/security SubagentStop → walkthrough commit → `gh pr create` izni → PostToolUse pending → Stop block → pr-auditor SubagentStop → Stop izni.
- [ ] **Step 3:** → FAIL. **Step 4:** `hooks.json`, kurallar. **Step 5:** Tüm suite → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: wire Phase B hooks and MCP tools with end-to-end Level II scenario"`

---

### Task 14: Spec güncellemesi

**Files:**
- Modify: `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md`

- [ ] **Step 1:** 6.4 araç listesine `harness_run_tests`, `harness_mutation_check`, `harness_clarify_add`, `harness_oracle_reseal` ekle; yeni alt bölüm "6.4.1 Güvenilir Koşucu": ajanın yazdığı kod (testler, mutasyon) harness MCP tarafından `sandbox-exec`/`bwrap` içinde, durum ve anahtar dizinlerine erişimsiz çalıştırılır; `.harness/config.json` değişikliği `/harness-config-approve` ister. 6.13.3 onay noktaları tablosuna "Repo harness yapılandırması değişikliği → `/harness-config-approve`" satırını ekle. 6.13.2'ye "kahin zorunluluğu `small_change` ve `full_project` rotaları içindir" notunu ekle. Sözlüğe "Güvenilir Koşucu" terimini ekle. (6.4'teki yol kısıtı, ortam temizliği ve hedefsiz `harness_review`/`harness_clarify` 2026-12-03'te zaten işlendi; tutarlılığı kontrol et.)
- [ ] **Step 2: Commit** — `git commit -m "docs: document trusted sandboxed runner and config approval in spec"`

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Damga (Stamp)** | Bir denetimin sonucunu `codeTreeSha` ile birlikte kaydeden, yalnızca hook'ların ve harness MCP'sinin yazdığı dosya. |
| **Güvenilir Koşucu** | Ajanın yazdığı testleri ve mutasyon araçlarını, damga ve anahtar dizinlerine erişimi kapatılmış bir OS sandbox'ında çalıştıran harness bileşeni. |
| **Kahin Mührü** | Kabul testi dosyalarının hash'lerinin kaydı; dosyalar değişirse mühür bozulur. |
| **MCP (Model Context Protocol)** | Claude Code'un harici araç sunucularıyla JSON-RPC üzerinden konuştuğu protokol. |
| **Mutasyon Skoru** | Enjekte edilen hatalardan testlerin yakaladığı oran. |
| **SubagentStop** | Bir subagent işini bitirdiğinde çalışan, çıktısını okuyup durmasını engelleyebilen hook olayı. |
| **Verdict Bloğu** | Denetçi agent'ın son mesajındaki, sonucu makinece okunur biçimde taşıyan `harness-verdict` JSON bloğu. |
