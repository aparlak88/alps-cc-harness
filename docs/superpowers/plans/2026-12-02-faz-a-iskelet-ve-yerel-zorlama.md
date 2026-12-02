# Faz A — İskelet ve Yerel Zorlama Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `alps-cc-harness` eklentisinin iskeletini kurmak ve yerel zorlamanın ilk katmanlarını çalışır hale getirmek: etkinleşme/zorlama denetimi, `main` kilidi, korumalı yollar, rota kaydı ve rota şartı, yalın Bash kapısı, `harness init`, `harness doctor`, `SessionStart` bağlamı.

**Architecture:** Tek giriş noktası `bin/harness` (Python 3.10+, yalnız stdlib) alt komutlarla çalışır: `hook <olay>`, `init`, `doctor`, `status`. Tüm mantık `lib/alps_harness/` paketindedir; hook'lar `hooks/hooks.json` içinden `python3 "${CLAUDE_PLUGIN_ROOT}/bin/harness" hook <olay>` olarak çağrılır. Durum proje dışında, kullanıcıya özel bir dizinde tutulur.

**Tech Stack:** Python 3.10+ (stdlib), `unittest`, git, Claude Code plugin/hook API, GitHub Actions (Ubuntu + macOS).

**Spec:** `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md` (bölümler 3, 6.2, 6.3, 6.6, 6.7 git hook kısmı, 6.8, 6.9.1, 6.9.2)

## Global Constraints

- Python `>= 3.10`, yalnız standart kütüphane; çalışma zamanı bağımlılığı yok.
- Kod, tanımlayıcılar, docstring'ler, hook mesajları İngilizce; repo Markdown dokümanları Türkçe ve son `## ` bölümü `## Teknik Terimler Sözlüğü`.
- Korunan dallar: `main`, `master`, `trunk`.
- Rotalar ve ağırlık sırası: `quick_fix < bug_investigation < small_change < full_project`; ek sınıflar `pr_review`, `entropy_sweep` (üretim kodu kapısı açmaz).
- `jev_classify` girdisi tam sınıf listesini (`quick_fix`, `bug_investigation`, `small_change`, `full_project`, `pr_review`, `entropy_sweep`) ve `act_above: 0.80` içermelidir; güven `< 0.80` → `full_project`.
- Durum kökü: `${ALPS_HARNESS_STATE_DIR}` yoksa `${XDG_STATE_HOME:-~/.local/state}/alps-cc-harness`. Yapılandırma kökü: `${ALPS_HARNESS_CONFIG_DIR}` yoksa `~/.config/alps-cc-harness`.
- Etkinleşme işareti: `.claude/settings.json` → `permissions.deny` içinde `Edit(.harness/attestations/**)`.
- PreToolUse kapılarında beklenmeyen istisna → `deny` (fail-closed). Diğer olaylarda istisna → çıkış 0, stderr'e tek satır.
- `allow` kararı açıkça yazılmaz (çıktı boş, çıkış 0) — kullanıcının kendi izin kurallarını ezmemek için.
- Desteklenen platformlar: macOS, Linux, WSL2. Diğerlerinde zorlama `off`.

## Review Focus

1. **Worktree içindeki dosya yolu:** Ana çalışma alanı `main`'deyken kardeş worktree'deki (`feat/x`) bir dosyaya Edit → dal, dosyanın kendi worktree'sinden çözülmeli; izin verilmeli. (Task 4 ve Task 6'da test.)
2. **Repo dışı dosya:** `~/notes.md` veya `/tmp/x.py` gibi git deposu dışındaki bir yola Edit → harness karışmamalı (izin). Korumalı yapılandırma kökü hariç. (Task 4, Task 6.)
3. **Unborn depo (hiç commit yok):** `git init` sonrası ilk dosya → dal adı `symbolic-ref`'ten okunmalı; `main` ise üretim kodu reddedilmeli, çökme olmamalı. (Task 2, Task 6.)
4. **Bozuk/eksik hook girdisi:** stdin boş veya geçersiz JSON → PreToolUse fail-closed `deny`, diğer olaylar sessiz geçiş. (Task 3.)
5. **Çok satırlı ve zincirli Bash komutu:** `cd ../wt && git commit -m x; git push origin main` → her segment ayrı değerlendirilmeli, `push origin main` yakalanmalı. (Task 7, Task 8.)

---

## Dosya Yapısı

```
.claude-plugin/plugin.json          # eklenti manifesti
.claude-plugin/marketplace.json     # tek eklentili marketplace
.github/workflows/ci.yml            # bu reponun kendi testleri (ubuntu + macos)
bin/harness                         # CLI giriş noktası (argparse)
commands/harness-init.md            # /harness-init: kullanıcıya init komutunu gösterir
commands/harness-route.md           # /harness-route <rota>: kullanıcı komutu (işlenişi UserPromptSubmit'te)
hooks/hooks.json                    # olay → harness hook <olay>
hooks/context/session-rules.md      # SessionStart'ta enjekte edilen kısa kural özeti
templates/githooks/pre-commit       # korunan dalda commit'i reddeden git hook'u
lib/alps_harness/__init__.py        # __version__
lib/alps_harness/config.py          # sabitler, kök dizinler
lib/alps_harness/gitinfo.py         # repo/dal/worktree/diff yardımcıları
lib/alps_harness/state.py           # StateStore: atomik JSON, kilit, dal ve oturum dizinleri
lib/alps_harness/hookio.py          # hook girdisi okuma, karar çıktıları, fail-closed sarmalayıcı
lib/alps_harness/paths.py           # yol sınıflandırma (üretim/korumalı/doküman)
lib/alps_harness/enforcement.py     # etkinleşme ve zorlama denetimi
lib/alps_harness/route.py           # rota kaydı, doğrulama, bağlama, düşürme
lib/alps_harness/shellparse.py      # yalın kabuk ayrıştırıcı
lib/alps_harness/gates/__init__.py
lib/alps_harness/gates/edit.py      # PreToolUse Edit/Write/MultiEdit/NotebookEdit
lib/alps_harness/gates/bash.py      # PreToolUse Bash
lib/alps_harness/session.py         # SessionStart ve UserPromptSubmit
lib/alps_harness/hooks.py           # olay dağıtıcısı
lib/alps_harness/init.py            # harness init
lib/alps_harness/doctor.py          # harness doctor
tests/helpers.py                    # geçici repo, ortam izolasyonu, hook çalıştırıcı
tests/test_*.py
README.md                           # Türkçe, kısa kurulum (Faz D'de genişler)
```

---

### Task 1: Eklenti iskeleti, CLI ve test altyapısı

**Files:**
- Create: `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `bin/harness`, `lib/alps_harness/__init__.py`, `tests/helpers.py`, `tests/test_cli.py`, `.github/workflows/ci.yml`, `README.md`, `.gitignore`

**Interfaces:**
- Produces:
  - `alps_harness.__version__ = "0.1.0"`
  - `bin/harness` alt komutları: `--version`, `hook <event>`, `init`, `doctor [--json]`, `status` (Task 1'de `hook/init/doctor/status` "not implemented" ile çıkış 2).
  - `tests/helpers.py`:
    - `class HarnessTestCase(unittest.TestCase)` — `setUp` geçici `HOME`, `ALPS_HARNESS_STATE_DIR`, `ALPS_HARNESS_CONFIG_DIR`, `XDG_STATE_HOME` ayarlar; `tearDown` temizler.
    - `make_repo(self, branch: str = "main", commit: bool = True) -> Path` — `git init -b <branch>`, `user.name/email` ayarlı, `commit=True` ise `README.md` ile ilk commit.
    - `run_harness(self, *args: str, stdin: str | dict | None = None, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess` — `sys.executable bin/harness ...` çalıştırır; dict stdin JSON'a çevrilir.
    - `hook(self, event: str, payload: dict) -> dict | None` — `run_harness("hook", event, stdin=payload)`; stdout boşsa `None`, değilse JSON.

- [ ] **Step 1: Write the failing test** (`tests/test_cli.py`)

```python
class CliTests(HarnessTestCase):
    def test_version(self):
        r = self.run_harness("--version")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "alps-cc-harness 0.1.0")

    def test_manifest_valid(self):
        m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(m["name"], "alps-cc-harness")
        self.assertEqual(m["version"], "0.1.0")
        mk = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(mk["plugins"][0]["name"], "alps-cc-harness")
        self.assertEqual(mk["plugins"][0]["source"], "./")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_cli -v`
Expected: FAIL (`bin/harness` yok).

- [ ] **Step 3: Implement**

`plugin.json`: `name`, `version: "0.1.0"`, `description` (İngilizce, tek cümle), `author: {"name": "Alparslan Parlak"}`, `repository: "https://github.com/aparlak88/alps-cc-harness"`, `dependencies: ["superpowers", "context7"]`. `marketplace.json`: `name: "alps-cc-harness"`, `owner: {"name": "Alparslan Parlak"}`, `plugins: [{"name": "alps-cc-harness", "source": "./", "description": ...}]`, `allowCrossMarketplaceDependenciesOn: ["claude-plugins-official"]`. `bin/harness`: shebang `#!/usr/bin/env python3`, `sys.path` başına `<repo>/lib` ekler, `argparse` alt komutları; çalıştırılabilir (`chmod +x`). `ci.yml`: `ubuntu-latest` ve `macos-latest` matrisi, `actions/setup-python` 3.10, `python3 -m unittest discover -s tests -v`. `README.md`: Türkçe başlık, bir paragraf amaç, "Kurulum Faz D'de tamamlanacak" notu, `## Teknik Terimler Sözlüğü`. `.gitignore`: `__pycache__/`, `.claude/settings.local.json`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_cli -v` → PASS.

- [ ] **Step 5: Verify plugin dependency names**

Run (kullanıcı makinesinde veya `claude` kuruluysa): `claude plugin marketplace add ./ && claude plugin install alps-cc-harness@alps-cc-harness`
Expected: kurulum başarılı. Bağımlılık çözümlenemezse (`superpowers`/`context7` hangi marketplace'te olduğu): doğru `name@marketplace` biçimini `claude plugin` çıktısından alıp `plugin.json`'u güncelle; yine çözülmüyorsa `dependencies` alanını kaldır ve durumu commit mesajına yaz (doctor Task 12'de bu eklentileri denetler). `claude` bu ortamda yoksa adımı atla ve PR açıklamasına "manuel doğrulama gerekli" notu düş.

- [ ] **Step 6: Commit**

```bash
git add .claude-plugin bin lib tests .github README.md .gitignore
git commit -m "feat: scaffold plugin manifest, CLI entry point, and test harness"
```

---

### Task 2: Yapılandırma, git bilgisi ve durum deposu

**Files:**
- Create: `lib/alps_harness/config.py`, `lib/alps_harness/gitinfo.py`, `lib/alps_harness/state.py`, `tests/test_gitinfo.py`, `tests/test_state.py`

**Interfaces:**
- Produces:
  - `config.PROTECTED_BRANCHES: frozenset[str] = {"main", "master", "trunk"}`
  - `config.ROUTE_ORDER: tuple[str, ...] = ("quick_fix", "bug_investigation", "small_change", "full_project")`
  - `config.JEV_CLASSES: tuple[str, ...]` (Global Constraints'teki 6 sınıf, bu sırayla)
  - `config.JEV_ACT_ABOVE: float = 0.80`
  - `config.state_root() -> Path`, `config.config_root() -> Path` (Global Constraints'teki ortam değişkeni önceliğiyle)
  - `gitinfo.RepoContext` (frozen dataclass): `root: Path` (worktree kökü), `common_dir: Path`, `branch: str | None` (detached → `None`), `head: str | None` (unborn → `None`), `repo_id: str`
  - `gitinfo.repo_context(path: Path) -> RepoContext | None` — `path` bir dosya olabilir ve henüz var olmayabilir: mevcut en yakın üst dizinden `git rev-parse --show-toplevel --git-common-dir` çalıştırır; depo değilse `None`. Dal: `git symbolic-ref --short -q HEAD`.
  - `gitinfo.repo_id(common_dir: Path) -> str` — `sha256(str(common_dir.resolve()))[:16]` (worktree'ler aynı id'yi paylaşır).
  - `gitinfo.branch_slug(ctx: RepoContext) -> str` — dal adında `/` → `__`, `[^A-Za-z0-9._-]` → `-`; detached → `detached-<head[:7]>`.
  - `gitinfo.base_ref(ctx) -> str | None` — sırayla `origin/HEAD`'in hedefi, `main`, `master`, `trunk` içinden ilk çözülen; yoksa `None`.
  - `gitinfo.changed_files(ctx, base: str | None) -> set[str]` — `git diff --name-only <merge-base>...HEAD` ∪ `git diff --name-only HEAD` ∪ `git ls-files --others --exclude-standard`; `base` yoksa yalnız çalışma ağacı ve izlenmeyenler. Yollar repo köküne göreli, POSIX.
  - `state.StateStore(ctx: RepoContext)`:
    - `branch_dir() -> Path` = `state_root()/<repo_id>/<branch_slug>/`
    - `session_dir(session_id: str) -> Path` = `state_root()/<repo_id>/_sessions/<session_id>/` (`session_id` `[A-Za-z0-9_-]` dışı karakter içeriyorsa `ValueError`)
    - `read(scope: Path, name: str) -> dict | None`
    - `write(scope: Path, name: str, data: dict) -> None` — dizini `0o700` oluşturur; `tempfile` + `os.replace`; dosya `0o600`.
    - `locked(scope: Path)` — context manager, `fcntl.flock` ile `scope/.lock`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_gitinfo.py
def test_repo_context_main(self):
    repo = self.make_repo("main")
    ctx = gitinfo.repo_context(repo / "src" / "new.py")   # henüz yok
    self.assertEqual(ctx.root, repo.resolve())
    self.assertEqual(ctx.branch, "main")
    self.assertIsNotNone(ctx.head)

def test_unborn_repo(self):
    repo = self.make_repo("main", commit=False)
    ctx = gitinfo.repo_context(repo)
    self.assertEqual(ctx.branch, "main")
    self.assertIsNone(ctx.head)

def test_worktree_shares_repo_id(self):
    repo = self.make_repo("main")
    wt = self.tmp / "wt"
    git(repo, "worktree", "add", "-b", "feat/x", str(wt))
    a, b = gitinfo.repo_context(repo), gitinfo.repo_context(wt / "f.py")
    self.assertEqual(a.repo_id, b.repo_id)
    self.assertEqual(b.branch, "feat/x")
    self.assertEqual(gitinfo.branch_slug(b), "feat__x")

def test_outside_repo(self):
    self.assertIsNone(gitinfo.repo_context(self.tmp / "nothing" / "x.py"))

def test_changed_files_includes_untracked_and_committed(self):
    repo = self.make_repo("main")
    git(repo, "checkout", "-b", "feat/y")
    (repo / "a.py").write_text("x"); git(repo, "add", "a.py"); git(repo, "commit", "-m", "a")
    (repo / "b.py").write_text("y")
    ctx = gitinfo.repo_context(repo)
    self.assertEqual(gitinfo.changed_files(ctx, gitinfo.base_ref(ctx)), {"a.py", "b.py"})

# tests/test_state.py
def test_write_read_atomic_and_private(self):
    ctx = gitinfo.repo_context(self.make_repo("main"))
    st = StateStore(ctx)
    st.write(st.branch_dir(), "route.json", {"route": "quick_fix"})
    self.assertEqual(st.read(st.branch_dir(), "route.json"), {"route": "quick_fix"})
    self.assertEqual(oct((st.branch_dir() / "route.json").stat().st_mode & 0o777), "0o600")
    self.assertTrue(str(st.branch_dir()).startswith(os.environ["ALPS_HARNESS_STATE_DIR"]))

def test_bad_session_id_rejected(self):
    st = StateStore(gitinfo.repo_context(self.make_repo()))
    with self.assertRaises(ValueError):
        st.session_dir("../etc")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_gitinfo tests.test_state -v` → FAIL (modüller yok).

- [ ] **Step 3: Implement** `config.py`, `gitinfo.py`, `state.py` yukarıdaki imzalarla. Tüm `git` çağrıları tek bir `_git(cwd: Path, *args) -> subprocess.CompletedProcess` yardımcısından, `check=False`, `capture_output=True`, `text=True`, `timeout=10`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_gitinfo tests.test_state -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/config.py lib/alps_harness/gitinfo.py lib/alps_harness/state.py tests/test_gitinfo.py tests/test_state.py
git commit -m "feat: add git context resolution and private state store"
```

---

### Task 3: Hook girdi/çıktı ve fail-closed dağıtıcı

**Files:**
- Create: `lib/alps_harness/hookio.py`, `lib/alps_harness/hooks.py`, `tests/test_hookio.py`
- Modify: `bin/harness` (`hook` alt komutu → `hooks.main(event)`)

**Interfaces:**
- Produces:
  - `hookio.Decision` (frozen dataclass): `kind: Literal["allow", "deny", "ask"]`, `reason: str = ""`; yardımcılar `Decision.allow()`, `Decision.deny(reason)`, `Decision.ask(reason)`.
  - `hookio.read_input(stream=sys.stdin) -> dict` — boş/geçersiz JSON → `HookInputError`.
  - `hookio.emit_pretool(decision: Decision) -> str` — `allow` → `""`; diğerleri → `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": kind, "permissionDecisionReason": "alps-cc-harness: " + reason}}`.
  - `hookio.emit_context(event: str, text: str) -> str` — `{"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}`; `text` boşsa `""`. `text` 9.500 karakterden uzunsa kesilip `"\n[truncated]"` eklenir.
  - `hooks.EVENTS = {"session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use"}` (sonraki fazlar `subagent-stop`, `stop` ekler).
  - `hooks.register(event: str, tool_pattern: str | None = None)` — dekoratör; `tool_pattern` `re.fullmatch` ile `tool_name`'e uygulanır.
  - `hooks.main(event: str) -> int` — girdiyi okur, eşleşen işleyicileri sırayla çağırır. PreToolUse işleyicileri `Decision` döner; birleştirme önceliği `deny > ask > allow`; ilk `deny` sonrası durur. Bağlam işleyicileri `str | None` döner; metinler `\n\n` ile birleşir. Herhangi bir istisna: `pre-tool-use` → `deny("internal error: <ExcType>")` yazılır, çıkış 0; diğer olaylar → stderr'e `alps-cc-harness: <ExcType>: <msg>`, çıkış 0.

- [ ] **Step 1: Write the failing tests**

```python
def test_pretool_invalid_json_fails_closed(self):
    r = self.run_harness("hook", "pre-tool-use", stdin="not json")
    out = json.loads(r.stdout)
    self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
    self.assertIn("internal error", out["hookSpecificOutput"]["permissionDecisionReason"])
    self.assertEqual(r.returncode, 0)

def test_session_start_invalid_json_is_silent(self):
    r = self.run_harness("hook", "session-start", stdin="")
    self.assertEqual(r.stdout, "")
    self.assertEqual(r.returncode, 0)

def test_emit_allow_is_empty(self):
    self.assertEqual(hookio.emit_pretool(hookio.Decision.allow()), "")

def test_merge_precedence(self):
    self.assertEqual(hooks.merge([Decision.allow(), Decision.ask("a"), Decision.deny("d")]).kind, "deny")
    self.assertEqual(hooks.merge([Decision.allow(), Decision.ask("a")]).kind, "ask")

def test_unknown_event_exit_2(self):
    self.assertEqual(self.run_harness("hook", "bogus", stdin={}).returncode, 2)
```

- [ ] **Step 2: Run tests to verify they fail** — `python3 -m unittest tests.test_hookio -v` → FAIL.

- [ ] **Step 3: Implement** `hookio.py`, `hooks.py` (`merge(decisions: list[Decision]) -> Decision` dahil), `bin/harness hook` bağlantısı.

- [ ] **Step 4: Run tests to verify they pass** — PASS.

- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/hookio.py lib/alps_harness/hooks.py bin/harness tests/test_hookio.py
git commit -m "feat: add hook I/O contract and fail-closed dispatcher"
```

---

### Task 4: Yol sınıflandırma

**Files:**
- Create: `lib/alps_harness/paths.py`, `tests/test_paths.py`

**Interfaces:**
- Consumes: `gitinfo.repo_context`, `config.state_root`, `config.config_root`
- Produces:
  - `paths.FileTarget` (frozen dataclass): `abs_path: Path`, `ctx: RepoContext | None`, `rel: str | None` (repo köküne göre POSIX; repo dışıysa `None`)
  - `paths.resolve_target(file_path: str, cwd: Path) -> FileTarget` — göreli yol `cwd`'ye göre; `os.path.realpath` ile symlink çözülür.
  - `paths.is_protected(t: FileTarget) -> str | None` — korunuyorsa nedeni döner. Korumalı:
    - `abs_path` `state_root()` veya `config_root()` altında,
    - `rel` eşleşmeleri: `.harness/attestations/**`, `.githooks/**`, `.claude/settings.json`, `.claude/settings.local.json`, `.github/workflows/harness-*.yml`.
  - `paths.is_production(t: FileTarget) -> bool` — repo dışı → `False`; aşağıdakiler `False`, gerisi `True`: `docs/**`, repo kökündeki `*.md`, `.impeccable/**`, `.harness/**`.
  - `paths.MAIN_ALLOWED_DOCS = ("docs/superpowers/", "docs/canon/", "docs/parking-lot.md")` — korunan dalda yalnız bunlar ve kök `*.md` düzenlenebilir.

- [ ] **Step 1: Write the failing tests**

```python
def test_production_and_docs(self):
    repo = self.make_repo()
    p = lambda rel: paths.is_production(paths.resolve_target(rel, repo))
    self.assertTrue(p("src/app.py"))
    self.assertTrue(p("tests/test_app.py"))
    self.assertFalse(p("docs/superpowers/specs/x.md"))
    self.assertFalse(p("README.md"))

def test_protected(self):
    repo = self.make_repo()
    prot = lambda rel: paths.is_protected(paths.resolve_target(rel, repo))
    self.assertIsNotNone(prot(".claude/settings.json"))
    self.assertIsNotNone(prot(".harness/attestations/feat__x.json"))
    self.assertIsNotNone(prot(".github/workflows/harness-gates.yml"))
    self.assertIsNone(prot(".github/workflows/ci.yml"))
    self.assertIsNotNone(prot(str(Path(os.environ["ALPS_HARNESS_STATE_DIR"]) / "x.json")))

def test_symlink_into_protected(self):
    repo = self.make_repo()
    (repo / ".claude").mkdir(); (repo / ".claude/settings.json").write_text("{}")
    os.symlink(repo / ".claude/settings.json", repo / "link.json")
    self.assertIsNotNone(paths.is_protected(paths.resolve_target("link.json", repo)))

def test_outside_repo_not_production(self):
    t = paths.resolve_target(str(self.tmp / "notes.md"), self.tmp)
    self.assertIsNone(t.ctx)
    self.assertFalse(paths.is_production(t))
```

- [ ] **Step 2: Run tests to verify they fail** — `python3 -m unittest tests.test_paths -v` → FAIL.
- [ ] **Step 3: Implement** `paths.py`. Glob eşlemesi için `fnmatch` değil, önek/sonek kontrolü (`**` anlamı "altındaki her şey").
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/paths.py tests/test_paths.py
git commit -m "feat: classify production, documentation, and protected paths"
```

---

### Task 5: Etkinleşme ve zorlama denetimi

**Files:**
- Create: `lib/alps_harness/enforcement.py`, `tests/test_enforcement.py`

**Interfaces:**
- Consumes: `gitinfo.RepoContext`
- Produces:
  - `enforcement.MARKER_RULE = "Edit(.harness/attestations/**)"`
  - `enforcement.REQUIRED_DENY_RULES: tuple[str, ...]` = `MARKER_RULE`, `"Edit(.githooks/**)"`, `"Edit(.claude/settings.json)"`, `"Edit(.claude/settings.local.json)"`, `"Edit(.github/workflows/harness-*.yml)"`, `"Read(~/.config/alps-cc-harness/keys/**)"`, `"Bash(dangerouslyDisableSandbox:true)"`
  - `enforcement.Status` (frozen dataclass): `state: Literal["inactive", "on", "off"]`, `problems: tuple[str, ...]`
  - `enforcement.check(ctx: RepoContext, platform: str = sys.platform) -> Status`:
    - `.claude/settings.json` yok veya `MARKER_RULE` içermiyor → `inactive`.
    - Aksi halde problemler: platform `darwin`/`linux` değil; birleşik ayarlarda (`settings.json` üzerine `settings.local.json`) `sandbox.enabled is not True`; `sandbox.allowUnsandboxedCommands is not False`; `REQUIRED_DENY_RULES`'tan eksik olanlar (her biri ayrı problem); `git config core.hooksPath` ≠ `.githooks`; `.githooks/pre-commit` yok veya SHA-256'sı `templates/githooks/pre-commit` ile aynı değil. Problem yoksa `on`, varsa `off`.
  - `enforcement.plugin_root() -> Path` — `bin/harness`'in iki üst dizini.

- [ ] **Step 1: Write the failing tests**

```python
def write_settings(self, repo, data, local=None): ...  # yardımcı

def test_inactive_without_marker(self):
    repo = self.make_repo()
    self.assertEqual(enforcement.check(gitinfo.repo_context(repo)).state, "inactive")

def test_on_when_complete(self):
    repo = self.make_repo(); self.install_full_enforcement(repo)  # helpers: ayarlar + githooks + hooksPath
    self.assertEqual(enforcement.check(gitinfo.repo_context(repo), "darwin"), enforcement.Status("on", ()))

def test_off_lists_problems(self):
    repo = self.make_repo(); self.install_full_enforcement(repo)
    self.write_settings(repo, {"permissions": {"deny": [enforcement.MARKER_RULE]}, "sandbox": {"enabled": False}})
    st = enforcement.check(gitinfo.repo_context(repo), "linux")
    self.assertEqual(st.state, "off")
    self.assertIn("sandbox.enabled is not true", st.problems)

def test_tampered_githook_is_off(self):
    repo = self.make_repo(); self.install_full_enforcement(repo)
    (repo / ".githooks/pre-commit").write_text("#!/bin/sh\nexit 0\n")
    self.assertEqual(enforcement.check(gitinfo.repo_context(repo), "linux").state, "off")

def test_windows_off(self):
    repo = self.make_repo(); self.install_full_enforcement(repo)
    self.assertEqual(enforcement.check(gitinfo.repo_context(repo), "win32").state, "off")
```

`tests/helpers.py` eklemeleri:
- `install_full_enforcement(self, repo: Path) -> None` — ayarları, `.githooks/pre-commit`'i ve `core.hooksPath`'i elle yazar; Task 11'deki `init.run`'ı **kullanmaz**, böylece Task 5 bağımsız test edilir.
- `write_settings(self, repo: Path, data: dict, local: dict | None = None) -> None`
- `active_repo(self, branch: str) -> Path` — `make_repo("main")`; `branch != "main"` ise `git checkout -b <branch>`; ardından `install_full_enforcement`. (Böylece `main` dalı her zaman vardır.)

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement** `enforcement.py` ve `templates/githooks/pre-commit`:

```sh
#!/bin/sh
# alps-cc-harness: block commits on protected branches
branch=$(git symbolic-ref --short -q HEAD)
case "$branch" in
  main|master|trunk) echo "alps-cc-harness: commits on '$branch' are blocked; use a feature branch." >&2; exit 1 ;;
esac
exit 0
```

- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/enforcement.py templates/githooks/pre-commit tests/test_enforcement.py tests/helpers.py
git commit -m "feat: detect harness activation and verify enforcement settings"
```

---

### Task 6: Rota modeli ve Edit kapısı

**Files:**
- Create: `lib/alps_harness/route.py`, `lib/alps_harness/gates/__init__.py`, `lib/alps_harness/gates/edit.py`, `tests/test_gate_edit.py`, `tests/test_route_store.py`

**Interfaces:**
- Consumes: `paths.*`, `enforcement.check`, `state.StateStore`, `gitinfo.changed_files/base_ref`
- Produces:
  - `route.Route` (dict şeması, `route.json`): `{"route": str, "confidence": float, "query": str, "recordedAt": ISO8601, "source": "jev"|"user", "pendingDowngrade": str | null}`
  - `route.load_effective(store: StateStore, ctx: RepoContext, session_id: str) -> dict | None` — önce dal `route.json`; yoksa ve dal korunan değilse oturum `route.json`'u dala kopyalar (bağlama) ve onu döner; korunan dalda oturum rotasını bağlamadan döner.
  - `route.heavier(a: str, b: str) -> str` — `ROUTE_ORDER`'a göre ağır olanı.
  - `gates.edit.evaluate(payload: dict) -> Decision` — `@hooks.register("pre-tool-use", r"Edit|Write|MultiEdit|NotebookEdit")` ile kayıtlı. Yol: `tool_input.file_path` (NotebookEdit için `notebook_path`); `cwd` alanı yoksa `os.getcwd()`. Sıra:
    1. Korumalı yol → `deny("protected path: <neden>")` (etkinlikten bağımsız).
    2. Repo dışı → `allow`.
    3. `enforcement.check` `inactive` → `allow`; `off` ve üretim yolu → `deny("enforcement off: " + "; ".join(problems) + ". Run: python3 <plugin_root>/bin/harness init")`.
    4. Dal korunan ve yol `MAIN_ALLOWED_DOCS`/kök `*.md` dışında → `deny("edits on '<dal>' are limited to design docs; create a feature branch or worktree first")`.
    5. Üretim yolu değil → `allow`.
    6. Rota yok → `deny("no route recorded; call jev_classify with the user's request first")`.
    7. Rota `pr_review` → `deny("pr_review route does not permit production edits")`; `entropy_sweep` → izin (mikro-PR normal kapılardan geçer).
    8. `small_change`: `changed_files` içinde `docs/superpowers/plans/*.md` yoksa `deny("small_change requires a plan in docs/superpowers/plans/")`.
    9. `full_project`: `docs/superpowers/specs/*.md` ve `docs/superpowers/plans/*.md` değişmiş olmalı; ayrıca dal `spec-plan-review.json` damgası `verdict == "PASS"` olmalı (Faz B üretir) → yoksa `deny("full_project requires spec, plan, and a passing cross-model spec-plan review")`.
    10. `allow`.

- [ ] **Step 1: Write the failing tests** (`tests/test_gate_edit.py`; her test `self.hook("pre-tool-use", {...})` kullanır)

```python
def edit(self, path, cwd, session="s1"):
    return self.hook("pre-tool-use", {"session_id": session, "cwd": str(cwd), "hook_event_name": "PreToolUse",
                                      "tool_name": "Write", "tool_input": {"file_path": str(path), "content": "x"}})

def test_inactive_repo_allows(self):
    repo = self.make_repo()
    self.assertIsNone(self.edit(repo / "src/a.py", repo))

def test_protected_settings_denied_even_inactive(self):
    repo = self.make_repo()
    self.assertDenied(self.edit(repo / ".claude/settings.json", repo), "protected path")

def test_main_blocks_production(self):
    repo = self.active_repo("main")          # helpers: make_repo + install_full_enforcement
    self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")

def test_main_allows_spec(self):
    repo = self.active_repo("main")
    self.assertIsNone(self.edit(repo / "docs/superpowers/specs/x.md", repo))

def test_feature_branch_requires_route(self):
    repo = self.active_repo("feat/a")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "no route recorded")

def test_session_route_binds_to_branch(self):
    repo = self.active_repo("feat/a")
    self.put_session_route(repo, "s1", "quick_fix")
    self.assertIsNone(self.edit(repo / "src/a.py", repo))
    self.assertEqual(self.branch_route(repo)["route"], "quick_fix")

def test_worktree_from_main_session(self):
    repo = self.active_repo("main")
    wt = self.add_worktree(repo, "feat/w")
    self.put_branch_route(wt, "quick_fix")
    self.assertIsNone(self.edit(wt / "src/a.py", repo))      # cwd main, dosya worktree'de

def test_full_project_needs_review_stamp(self):
    repo = self.active_repo("feat/b")
    self.put_branch_route(repo, "full_project")
    self.write(repo, "docs/superpowers/specs/s.md"); self.write(repo, "docs/superpowers/plans/p.md")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "spec-plan review")
    self.put_branch_stamp(repo, "spec-plan-review.json", {"verdict": "PASS"})
    self.assertIsNone(self.edit(repo / "src/a.py", repo))

def test_enforcement_off_denies_production_with_init_hint(self):
    repo = self.active_repo("feat/c"); (repo / ".githooks/pre-commit").write_text("x")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "harness init")

def test_outside_repo_allowed(self):
    self.assertIsNone(self.edit(self.tmp / "notes.md", self.tmp))
```

`tests/helpers.py` eklemeleri: `edit(repo_path, cwd, session="s1") -> dict | None`, `assertDenied(out, substring)` (karar `deny` ve neden alt dizgiyi içerir), `assertAsk(out)`, `put_session_route(repo, session, route)`, `put_branch_route(repo, route)`, `branch_route(repo) -> dict | None`, `put_branch_stamp(repo, name, data)`, `write(repo, rel, text="x")`, `add_worktree(repo, branch, checkout: str | None = None) -> Path` (`checkout` verilirse mevcut dalı açar, yoksa `-b <branch>` ile yeni dal). Rota/damga yardımcıları `StateStore`'u doğrudan kullanır.

Ek test (Review Focus 3):

```python
def test_unborn_main_blocks_production(self):
    repo = self.make_repo("main", commit=False); self.install_full_enforcement(repo)
    self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")
```

`tests/test_route_store.py`: `route.heavier("quick_fix", "full_project") == "full_project"`; `load_effective` korunan dalda oturum rotasını dala yazmaz.

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement** `route.py` (yalnız `load_effective`, `heavier`, `save_session`, `save_branch`), `gates/edit.py`; `hooks.py` içinde `gates` paketini import ederek kayıtları yükle.
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/route.py lib/alps_harness/gates tests/test_gate_edit.py tests/test_route_store.py lib/alps_harness/hooks.py tests/helpers.py
git commit -m "feat: enforce main lock, protected paths, and route requirements on edits"
```

---

### Task 7: Yalın kabuk ayrıştırıcı

**Files:**
- Create: `lib/alps_harness/shellparse.py`, `tests/test_shellparse.py`

**Interfaces:**
- Produces:
  - `shellparse.Segment` (frozen dataclass): `argv: tuple[str, ...]`, `cwd: Path`, `env: dict[str, str]`
  - `shellparse.ParseResult` (frozen dataclass): `segments: tuple[Segment, ...]`, `opaque: bool`, `opaque_reason: str`
  - `shellparse.parse(command: str, cwd: Path) -> ParseResult`
    - Ayırıcılar: `&&`, `||`, `;`, `|`, `&`, yeni satır (tırnak dışında). POSIX satır devamı (`\\\n`) birleştirilir.
    - Tokenizasyon: `shlex.shlex(posix=True, punctuation_chars=";&|")`.
    - Önekler atılır: `VAR=val` atamaları (`env`'e), `env [-i] [VAR=val...]`, `command`, `nohup`, `time`, `exec`, `builtin`.
    - `bash|sh|zsh -c '<metin>'` → metin aynı `cwd` ile bir seviye özyinelemeli ayrıştırılır; ikinci seviye `-c` → `opaque`.
    - `cd <dir>` sonraki segmentlerin `cwd`'sini günceller (`cd` tek başına → `HOME`; `cd -` → `opaque`). `pushd/popd` → `opaque`.
    - `opaque=True` durumları: tokenizasyon hatası (kapanmamış tırnak), `eval`, `source`/`.`, `sudo`, komut ikamesi (`$(`, backtick) **veya** heredoc (`<<`) içinde `git`/`gh` kelimesi geçmesi, alias tanımı.
  - Ayrıştırıcı hiçbir şeyi reddetmez; yalnızca yapıyı çıkarır.

- [ ] **Step 1: Write the failing tests** (tablo testi)

```python
CASES = [
    ("git status", [["git", "status"]], False),
    ("cd sub && git commit -m 'a b'", [["git", "commit", "-m", "a b"]], False),   # cd segmenti argv olarak da döner; testte git segmenti ve cwd==sub kontrol edilir
    ("FOO=1 env -i BAR=2 git push origin main", [["git", "push", "origin", "main"]], False),
    ("bash -c \"git push origin main\"", [["git", "push", "origin", "main"]], False),
    ("bash -c \"bash -c 'git push'\"", [], True),
    ("eval \"$X\"", [], True),
    ("echo $(git rev-parse HEAD)", [], True),
    ("cat <<EOF\ngit push\nEOF", [], True),
    ("echo 'unterminated", [], True),
    ("ls\ngit push origin main", [["ls"], ["git", "push", "origin", "main"]], False),
]
def test_cases(self):
    for cmd, expect_git_like, opaque in CASES:
        with self.subTest(cmd=cmd):
            r = shellparse.parse(cmd, self.tmp)
            self.assertEqual(r.opaque, opaque)
            if not opaque:
                got = [list(s.argv) for s in r.segments if s.argv and s.argv[0] not in ("cd",)]
                self.assertEqual(got, expect_git_like)

def test_cd_updates_cwd(self):
    r = shellparse.parse("cd sub && git status", self.tmp)
    self.assertEqual(r.segments[-1].cwd, (self.tmp / "sub").resolve())
```

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement** `shellparse.py`. AGY referansı: `scripts/lib/harness_core.py` içindeki `parse_command_segments` ve `iter_command_segments_with_cwd` (yalnız yapı fikri; Faz 2 sertleştirmeleri taşınmaz).
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/shellparse.py tests/test_shellparse.py
git commit -m "feat: add lean shell segment parser with opaque-syntax detection"
```

---

### Task 8: Bash kapısı

**Files:**
- Create: `lib/alps_harness/gates/bash.py`, `tests/test_gate_bash.py`

**Interfaces:**
- Consumes: `shellparse.parse`, `gitinfo.repo_context`, `enforcement.check`, `config.PROTECTED_BRANCHES`
- Produces: `gates.bash.evaluate(payload: dict) -> Decision`, `@hooks.register("pre-tool-use", r"Bash")`. Girdi `tool_input.command`, `cwd`.
  - Etkinlik `inactive` → `allow` (repo `cwd`'den çözülür; repo değilse `allow`).
  - `opaque` ve komut metninde `git` veya `gh` kelimesi geçiyor → `ask("command too complex to verify (<opaque_reason>); confirm it does not commit, push, or merge on a protected branch")`. Diğer `opaque` → `allow`.
  - Her segment için (segmentin `cwd`'si ve `git -C <dir>` ile çözülen repo/dal):
    - `git commit` korunan dalda → `deny`.
    - `git merge|rebase|cherry-pick|am|revert` korunan dalda → `deny`.
    - `git commit|push|merge` içinde `--no-verify` veya (`commit` için) `-n` → `deny`.
    - `git config ... core.hooksPath` (okuma `--get` hariç) veya herhangi bir git çağrısında `-c core.hooksPath=...` → `deny`.
    - `git push`: hedef refspec'te korunan dal adı (ör. `origin main`, `HEAD:main`, `:main`), `--force`, `-f`, `--force-with-lease`, `--mirror`, `--delete` → `deny`.
    - `git branch -f|-D|-M|-m <korunan>` ve `git update-ref refs/heads/<korunan>` → `deny`.
    - `gh pr merge` → `deny("merges go through the harness merge gate with user approval (Phase C); merge manually for now")`.
  - Ret nedenleri İngilizce, kısa, ne yapılacağını söyler.

- [ ] **Step 1: Write the failing tests**

`tests/helpers.py` eklemesi: `bash(cmd, cwd) -> dict | None` (aşağıdaki gibi). Testlerde tanımlı gösterilir:

```python
def bash(self, cmd, cwd):
    return self.hook("pre-tool-use", {"session_id": "s1", "cwd": str(cwd), "tool_name": "Bash", "tool_input": {"command": cmd}})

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
    repo = self.active_repo("feat/a"); main_wt = self.add_worktree(repo, "main-wt", checkout="main")
    self.assertDenied(self.bash(f"cd {main_wt} && git commit -m x", repo), "protected branch")

def test_git_dash_C(self):
    repo = self.active_repo("feat/a"); main_wt = self.add_worktree(repo, "main-wt", checkout="main")
    self.assertDenied(self.bash(f"git -C {main_wt} commit -m x", repo), "protected branch")

def test_no_verify_and_hookspath(self):
    repo = self.active_repo("feat/a")
    self.assertDenied(self.bash("git commit --no-verify -m x", repo), "no-verify")
    self.assertDenied(self.bash("git config core.hooksPath /dev/null", repo), "hooksPath")
    self.assertDenied(self.bash("git -c core.hooksPath=x commit -m y", repo), "hooksPath")
    self.assertIsNone(self.bash("git config --get core.hooksPath", repo))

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
```

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement** `gates/bash.py`. `git` argv'sinden alt komutu bulmak için global seçenekleri (`-C <dir>`, `-c <k=v>`, `--git-dir=`, `--work-tree=`, `--no-pager`, `-P`) atlayan `_git_subcommand(argv) -> tuple[str | None, list[str], Path | None, list[str]]` (alt komut, kalan argümanlar, `-C` dizini, `-c` değerleri).
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/gates/bash.py tests/test_gate_bash.py tests/helpers.py
git commit -m "feat: gate protected-branch git mutations and hook bypass flags in Bash"
```

---

### Task 9: Rota kaydı (jev PostToolUse) ve kullanıcı komutları (UserPromptSubmit)

**Files:**
- Modify: `lib/alps_harness/route.py`
- Create: `lib/alps_harness/session.py` (yalnız `UserPromptSubmit` kısmı), `commands/harness-route.md`, `tests/test_route_record.py`

**Interfaces:**
- Consumes: `StateStore`, `config.JEV_CLASSES/JEV_ACT_ABOVE/ROUTE_ORDER`
- Produces:
  - `session.on_user_prompt(payload) -> str | None` — `@hooks.register("user-prompt-submit")`:
    - `prompt`'u oturum dizinine `last_prompt.json` (`{"prompt": str, "at": ISO}`) olarak yazar.
    - Prompt `^/(?:alps-cc-harness:)?harness-route\s+(quick_fix|bug_investigation|small_change|full_project)\s*$` ile eşleşirse: geçerli dalın (korunan dalda oturumun) rotasını `source: "user"` ile o değere ayarlar, `pendingDowngrade`'i temizler; bağlam olarak `"Route set to <r> by the user."` döner.
    - Geçerli dalda ve oturumda rota yoksa ve harness etkinse: `"No route yet: call jev_classify with the user's request verbatim, classes [...], act_above 0.8."`
  - `route.extract_jev_result(tool_response) -> tuple[str, float] | None` — `tool_response` dict ya da JSON metni (MCP içerik listesi `[{"type":"text","text":...}]` dahil) olabilir; sınıf anahtarları `class|label|prediction|top_class`, güven anahtarları `confidence|score|probability`. Bulunamazsa `None`.
  - `route.on_jev(payload) -> str | None` — `@hooks.register("post-tool-use", r"mcp__jev__jev_classify")`:
    1. `tool_input.classes` kümesi `JEV_CLASSES` kümesine eşit değil veya `act_above != 0.8` → kayıt yok; bağlam `"jev_classify ignored: must use the full class list and act_above 0.8"`.
    2. `normalize(s) = " ".join(s.split()).casefold()`; `normalize(tool_input.query)` içinde `normalize(last_prompt)[:4000]` yoksa → kayıt yok; bağlam `"jev_classify ignored: query must contain the user's latest request verbatim"`.
    3. Sonuç çıkarılamazsa → kayıt yok, nedeni bağlamda.
    4. Güven `< 0.80` → rota `full_project`. `pr_review`/`entropy_sweep` olduğu gibi kaydedilir.
    5. Mevcut etkin rota daha ağırsa: yeni değer `pendingDowngrade` olarak yazılır, rota değişmez; bağlam `"Route stays <old>; downgrade to <new> requires the user to type /harness-route <new>"`.
    6. Aksi halde oturum `route.json`'u (dal korunan değilse dal `route.json`'u da) yazılır; bağlam `"Route recorded: <r> (confidence <c>)"`.
- `commands/harness-route.md`: kullanıcıya rotanın ayarlandığını teyit etmesini söyleyen kısa komut gövdesi (`argument-hint: <route>`); asıl işlem hook'tadır.

- [ ] **Step 1: Verify the real jev response shape**

`jev` erişilebilir bir makinede bir kez `jev_classify` çağır ve `tool_response`'u kaydet (Claude Code'da PostToolUse girdisini `harness hook post-tool-use` yerine geçici olarak dosyaya yazan bir debug hook'u veya MCP inspector ile). Örneği `tests/fixtures/jev_classify_response.json` olarak commit et. Erişim yoksa `extract_jev_result`'ı yukarıdaki anahtar listesiyle uygula ve fixture'ı `{"class": "...", "confidence": ...}` biçiminde yaz; PR açıklamasına "gerçek jev yanıtıyla doğrulanmadı" notu düş.

- [ ] **Step 2: Write the failing tests** (`prompt` ve `jev` yardımcıları `tests/helpers.py`'ye taşınır; Task 13 da kullanır)

```python
def prompt(self, repo, text, session="s1"):
    return self.hook("user-prompt-submit", {"session_id": session, "cwd": str(repo), "prompt": text})

def jev(self, repo, query, cls, conf, classes=None, act=0.8, session="s1"):
    return self.hook("post-tool-use", {"session_id": session, "cwd": str(repo), "tool_name": "mcp__jev__jev_classify",
        "tool_input": {"classes": classes or list(JEV_CLASSES), "query": query, "act_above": act},
        "tool_response": [{"type": "text", "text": json.dumps({"class": cls, "confidence": conf})}]})

def test_records_route(self):
    repo = self.active_repo("feat/a"); self.prompt(repo, "Add login rate limiting")
    self.jev(repo, "Add login rate limiting", "small_change", 0.91)
    self.assertEqual(self.branch_route(repo)["route"], "small_change")

def test_low_confidence_is_full_project(self):
    repo = self.active_repo("feat/a"); self.prompt(repo, "x y")
    self.jev(repo, "x y", "quick_fix", 0.5)
    self.assertEqual(self.branch_route(repo)["route"], "full_project")

def test_partial_class_list_ignored(self):
    repo = self.active_repo("feat/a"); self.prompt(repo, "q")
    out = self.jev(repo, "q", "quick_fix", 0.99, classes=["quick_fix"])
    self.assertIsNone(self.branch_route(repo))
    self.assertIn("full class list", out["hookSpecificOutput"]["additionalContext"])

def test_query_must_contain_prompt(self):
    repo = self.active_repo("feat/a"); self.prompt(repo, "Rewrite the billing module")
    self.jev(repo, "fix a typo", "quick_fix", 0.99)
    self.assertIsNone(self.branch_route(repo))

def test_downgrade_requires_user_command(self):
    repo = self.active_repo("feat/a"); self.put_branch_route(repo, "full_project")
    self.prompt(repo, "small thing"); self.jev(repo, "small thing", "quick_fix", 0.95)
    r = self.branch_route(repo)
    self.assertEqual((r["route"], r["pendingDowngrade"]), ("full_project", "quick_fix"))
    self.prompt(repo, "/harness-route quick_fix")
    self.assertEqual(self.branch_route(repo)["route"], "quick_fix")

def test_upgrade_applies(self):
    repo = self.active_repo("feat/a"); self.put_branch_route(repo, "quick_fix")
    self.prompt(repo, "bigger"); self.jev(repo, "bigger", "full_project", 0.9)
    self.assertEqual(self.branch_route(repo)["route"], "full_project")
```

- [ ] **Step 3: Run tests to verify they fail** — FAIL.
- [ ] **Step 4: Implement** `route.on_jev`, `route.extract_jev_result`, `session.on_user_prompt`, `commands/harness-route.md`.
- [ ] **Step 5: Run tests to verify they pass** — PASS.
- [ ] **Step 6: Commit**

```bash
git add lib/alps_harness/route.py lib/alps_harness/session.py commands/harness-route.md tests/test_route_record.py tests/fixtures
git commit -m "feat: record jev routes from observed calls with escalation-only policy"
```

---

### Task 10: SessionStart bağlamı

**Files:**
- Modify: `lib/alps_harness/session.py`
- Create: `hooks/context/session-rules.md`, `tests/test_session_start.py`

**Interfaces:**
- Consumes: `enforcement.check`, `route.load_effective`, `gitinfo`
- Produces: `session.on_session_start(payload) -> str | None` — `@hooks.register("session-start")`. `cwd`'de repo yoksa `None`. Çıktı (İngilizce, Markdown):
  - `inactive` → tek blok: `"alps-cc-harness is installed but not initialized in this repo. Ask the user to run in their own terminal: python3 <plugin_root>/bin/harness init"`.
  - Aksi halde: `## alps-cc-harness` başlığı; `Enforcement: on|off` (+ `off` ise problemler ve init komutu); `Branch: <dal>` (+ korunan dalsa "production edits blocked; create a feature branch or worktree"); `Route: <rota | none>` (+ `pendingDowngrade` varsa not); ardından `hooks/context/session-rules.md` içeriği.
- `session-rules.md` (≤ 3.000 karakter, İngilizce): rotalar ve gereklilikleri, `main` kilidi, `jev_classify` zorunluluğu ve sıfır yedek kuralı, `/harness-route`, kapsam kilidi/parking-lot, iki dilli doküman + sözlük kuralı, "gates are physical: do not try to bypass; ask the user instead".

- [ ] **Step 1: Write the failing tests**

```python
def test_inactive_suggests_init(self):
    repo = self.make_repo()
    ctx = self.hook("session-start", {"session_id": "s1", "cwd": str(repo), "source": "startup"})["hookSpecificOutput"]["additionalContext"]
    self.assertIn("bin/harness init", ctx)

def test_active_shows_branch_route_rules(self):
    repo = self.active_repo("feat/a"); self.put_branch_route(repo, "small_change")
    ctx = self.hook("session-start", {"session_id": "s1", "cwd": str(repo), "source": "startup"})["hookSpecificOutput"]["additionalContext"]
    self.assertIn("Enforcement: on", ctx); self.assertIn("Route: small_change", ctx)
    self.assertIn("Branch: feat/a", ctx); self.assertIn("jev_classify", ctx)
    self.assertLess(len(ctx), 10000)

def test_no_repo_silent(self):
    self.assertIsNone(self.hook("session-start", {"session_id": "s1", "cwd": str(self.tmp), "source": "startup"}))
```

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Commit**

```bash
git add lib/alps_harness/session.py hooks/context/session-rules.md tests/test_session_start.py
git commit -m "feat: inject enforcement, branch, route, and rules at session start"
```

---

### Task 11: `harness init`

**Files:**
- Create: `lib/alps_harness/init.py`, `commands/harness-init.md`, `tests/test_init.py`
- Modify: `bin/harness` (`init` alt komutu)

**Interfaces:**
- Consumes: `enforcement.REQUIRED_DENY_RULES`, `enforcement.plugin_root`, `config.state_root/config_root`
- Produces:
  - `init.run(repo_root: Path) -> list[str]` — yapılan değişikliklerin insan okunur listesi; idempotent (ikinci çalıştırma `[]`).
    1. `.claude/settings.json`: yoksa oluştur; derin birleştir — `sandbox.enabled = true`, `sandbox.allowUnsandboxedCommands = false`, `sandbox.filesystem.denyRead` ∪ `["~/.config/alps-cc-harness/keys"]`, `permissions.deny` ∪ `REQUIRED_DENY_RULES`. Mevcut anahtar ve liste öğeleri **asla silinmez**; listeler sırası korunarak birleşir. JSON 2 boşluk girintili + sonda yeni satır.
    2. `.claude/settings.local.json`: aynı birleştirme kuralıyla `sandbox.filesystem.denyWrite` ∪ `[str(state_root()), str(config_root())]`, `permissions.deny` ∪ `[f"Edit(/{state_root()}/**)", f"Edit(/{config_root()}/**)"]` (mutlak yol için `//` öneki: `"/" + "/abs/path"`).
    3. `.githooks/pre-commit` ← `templates/githooks/pre-commit` (çalıştırılabilir); `git config core.hooksPath .githooks`.
    4. `.gitignore`'da `.claude/settings.local.json` satırı yoksa ekle.
  - CLI: `harness init [--repo PATH]` (varsayılan `cwd`'nin repo kökü; repo değilse çıkış 1 ve mesaj). Sonda değişiklik listesi ve "Commit .claude/settings.json, .githooks/, .gitignore on a feature branch" hatırlatması basar.
- `commands/harness-init.md`: Claude'a, kullanıcıya şu komutu **kendi terminalinde** çalıştırmasını söylemesini ve kendisinin çalıştırmamasını bildirir: `python3 "${CLAUDE_PLUGIN_ROOT}/bin/harness" init`. (Komut gövdesinde `${CLAUDE_PLUGIN_ROOT}` genişlemiyorsa: `harness doctor` çıktısındaki mutlak yol kullanılır.)

- [ ] **Step 1: Write the failing tests**

```python
def test_init_creates_and_activates(self):
    repo = self.make_repo("feat/setup")
    changes = init.run(repo)
    self.assertTrue(changes)
    self.assertEqual(enforcement.check(gitinfo.repo_context(repo), "linux").state, "on")

def test_init_idempotent(self):
    repo = self.make_repo("feat/setup"); init.run(repo)
    self.assertEqual(init.run(repo), [])

def test_init_preserves_existing_settings(self):
    repo = self.make_repo("feat/setup")
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(npm test)"], "deny": ["Read(./.env)"]}, "model": "opus"}))
    init.run(repo)
    s = json.loads((repo / ".claude/settings.json").read_text())
    self.assertEqual(s["model"], "opus")
    self.assertIn("Bash(npm test)", s["permissions"]["allow"])
    self.assertEqual(s["permissions"]["deny"][0], "Read(./.env)")
    self.assertIn(enforcement.MARKER_RULE, s["permissions"]["deny"])

def test_init_local_settings_absolute_paths(self):
    repo = self.make_repo("feat/setup"); init.run(repo)
    loc = json.loads((repo / ".claude/settings.local.json").read_text())
    self.assertIn(os.environ["ALPS_HARNESS_STATE_DIR"], loc["sandbox"]["filesystem"]["denyWrite"])
    self.assertIn(".claude/settings.local.json", (repo / ".gitignore").read_text())

def test_cli_outside_repo(self):
    self.assertEqual(self.run_harness("init", cwd=self.tmp).returncode, 1)
```

- [ ] **Step 2: Run tests to verify they fail** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run tests to verify they pass** — PASS.
- [ ] **Step 5: Verify setting key names against the docs**

Claude Code ayar dokümanından (`https://code.claude.com/docs/en/settings-reference.md`, `.../sandboxing.md`, `.../permissions.md`) şu adları teyit et: `sandbox.enabled`, `sandbox.allowUnsandboxedCommands`, `sandbox.filesystem.denyRead/denyWrite`, `Bash(dangerouslyDisableSandbox:true)` kural biçimi, `Read(~/...)` ve `Edit(//abs/...)` yol biçimleri. Fark varsa `enforcement.REQUIRED_DENY_RULES` ve `init.py`'yi düzelt, testleri tekrar çalıştır.

- [ ] **Step 6: Commit**

```bash
git add lib/alps_harness/init.py commands/harness-init.md bin/harness tests/test_init.py lib/alps_harness/enforcement.py
git commit -m "feat: add idempotent harness init that writes enforcement settings and git hooks"
```

---

### Task 12: `harness doctor`

**Files:**
- Create: `lib/alps_harness/doctor.py`, `tests/test_doctor.py`
- Modify: `bin/harness` (`doctor [--json]`)

**Interfaces:**
- Consumes: `enforcement.check`, `enforcement.plugin_root`
- Produces:
  - `doctor.Check` (frozen dataclass): `id: str`, `level: Literal["PASS", "WARN", "FAIL", "INFO"]`, `message: str`, `fix: str = ""`
  - `doctor.run(repo_root: Path | None, which=shutil.which, env=os.environ) -> list[Check]`. Kontroller (id'ler sabit):
    - `tool.git`, `tool.gh`, `tool.jq` (yoksa FAIL), `tool.node` (`node --version` ≥ 20, yoksa FAIL), `tool.python` (çalışan yorumlayıcı ≥ 3.10).
    - `gh.auth` (`gh auth status` çıkış 0 değilse FAIL).
    - `enforcement` (repo varsa; `inactive` → WARN + init komutu, `off` → FAIL + problemler, `on` → PASS).
    - `jev.configured`: `~/.claude.json` içindeki `mcpServers` veya projenin `.mcp.json`'ında `jev` anahtarı yoksa FAIL (fix: README'deki `claude mcp add` komutu).
    - `jev.key`: `TYPESAFE_API_KEY` ortamda veya `~/.config/typesafe/key` dosyası yoksa FAIL.
    - `plugin.superpowers`, `plugin.context7`: `~/.claude/plugins/installed_plugins.json` içinde adı geçmiyorsa FAIL (dosya yoksa WARN "could not verify"); fix: `/plugin install <ad>@<marketplace>`.
    - `harness.path` (INFO): `python3 <plugin_root>/bin/harness` mutlak komutu.
  - Metin çıktısı: her satır `[LEVEL] id — message` (+ girintili `fix:`); `--json`: `{"checks": [...], "ok": bool}`. Çıkış kodu: FAIL varsa 1, yoksa 0.

- [ ] **Step 1: Verify the installed-plugins file location**

Bir Claude Code kurulumunda yüklü eklentilerin kaydedildiği dosyayı (`~/.claude/plugins/installed_plugins.json` varsayımı) `ls ~/.claude/plugins` ile doğrula; farklıysa `doctor.py`'de yolu ona göre ayarla.

- [ ] **Step 2: Write the failing tests** (sahte `which` ve geçici `HOME` ile)

```python
def test_missing_tools_fail(self):
    checks = doctor.run(None, which=lambda n: None, env={})
    ids = {c.id: c.level for c in checks}
    self.assertEqual(ids["tool.gh"], "FAIL"); self.assertEqual(ids["jev.key"], "FAIL")

def test_enforcement_off_reported(self):
    repo = self.active_repo("feat/a"); (repo / ".githooks/pre-commit").write_text("x")
    c = next(c for c in doctor.run(repo) if c.id == "enforcement")
    self.assertEqual(c.level, "FAIL"); self.assertIn("harness init", c.fix)

def test_json_output_and_exit_code(self):
    r = self.run_harness("doctor", "--json", cwd=self.tmp)
    data = json.loads(r.stdout)
    self.assertIn("checks", data)
    self.assertEqual(r.returncode, 0 if data["ok"] else 1)

def test_jev_key_from_file(self):
    keyf = Path(os.environ["HOME"]) / ".config/typesafe/key"; keyf.parent.mkdir(parents=True); keyf.write_text("k")
    self.assertEqual(next(c for c in doctor.run(None, env={}) if c.id == "jev.key").level, "PASS")
```

- [ ] **Step 3: Run tests to verify they fail** — FAIL.
- [ ] **Step 4: Implement.** Anahtar değerleri hiçbir çıktıya yazılmaz.
- [ ] **Step 5: Run tests to verify they pass** — PASS.
- [ ] **Step 6: Commit**

```bash
git add lib/alps_harness/doctor.py bin/harness tests/test_doctor.py
git commit -m "feat: add harness doctor with text and JSON output"
```

---

### Task 13: Hook bağlantıları ve uçtan uca senaryo

**Files:**
- Create: `hooks/hooks.json`, `tests/test_e2e.py`, `tests/test_hooks_manifest.py`

**Interfaces:**
- Consumes: tüm önceki görevlerin kayıtlı işleyicileri.
- Produces: `hooks/hooks.json`:

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/bin/harness\" hook session-start", "timeout": 15}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/bin/harness\" hook user-prompt-submit", "timeout": 10}]}],
    "PreToolUse": [
      {"matcher": "Edit|Write|MultiEdit|NotebookEdit", "hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/bin/harness\" hook pre-tool-use", "timeout": 15}]},
      {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/bin/harness\" hook pre-tool-use", "timeout": 15}]}
    ],
    "PostToolUse": [
      {"matcher": "mcp__jev__jev_classify", "hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/bin/harness\" hook post-tool-use", "timeout": 15}]}
    ]
  }
}
```

- [ ] **Step 1: Write the failing tests**

```python
# test_hooks_manifest.py
def test_every_command_targets_known_event(self):
    data = json.loads((ROOT / "hooks/hooks.json").read_text())
    for event, groups in data["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                self.assertRegex(h["command"], r'bin/harness" hook (session-start|user-prompt-submit|pre-tool-use|post-tool-use)$')

# test_e2e.py — tek akış: init → main'de üretim reddi → feature dalı → rota yok reddi → prompt + jev → izin → main'e push reddi
def test_flow(self):
    repo = self.make_repo("main"); git(repo, "checkout", "-b", "feat/e2e"); init.run(repo); git(repo, "checkout", "main")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "design docs")
    git(repo, "checkout", "feat/e2e")
    self.assertDenied(self.edit(repo / "src/a.py", repo), "no route")
    self.prompt(repo, "Add a health endpoint"); self.jev(repo, "Add a health endpoint", "quick_fix", 0.93)
    self.assertIsNone(self.edit(repo / "src/a.py", repo))
    self.assertDenied(self.bash("git push origin main", repo), "push")
```

Not: `init.run` `feat/e2e` dalında çalışır; `main`'e dönüldüğünde `.claude/settings.json` commit edilmediği için çalışma ağacında kalır (izlenmeyen dosya) ve zorlama etkin kalır.

- [ ] **Step 2: Run tests to verify they fail** — FAIL (`hooks.json` yok).
- [ ] **Step 3: Implement** `hooks/hooks.json`.
- [ ] **Step 4: Run full suite** — `python3 -m unittest discover -s tests -v` → tümü PASS.
- [ ] **Step 5: Manual smoke test (Claude Code'un olduğu makinede)**

`claude --plugin-dir <repo>` ile bir test reposunda oturum aç, `harness init`'i terminalden çalıştır, yeni oturumda: SessionStart bağlamının göründüğünü, `main`'de `src/x.py` yazma girişiminin reddedildiğini, `git push origin main` komutunun reddedildiğini doğrula. Bu ortamda `claude` yoksa adımı PR açıklamasında "manuel doğrulama gerekli" olarak işaretle.

- [ ] **Step 6: Commit**

```bash
git add hooks/hooks.json tests/test_e2e.py tests/test_hooks_manifest.py
git commit -m "feat: wire hooks and add end-to-end enforcement scenario"
```

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Bağlama (Route Binding)** | Oturumda kaydedilen rotanın, ilk üretim düzenlemesinde ilgili özellik dalına kopyalanması. |
| **Etkinleşme İşareti** | `.claude/settings.json` içindeki, harness'ın bu repoda etkin olduğunu gösteren deny kuralı. |
| **Fail-closed** | Hata veya eksik altyapı durumunda kapının kapalı kalması. |
| **Korunan Dal** | Doğrudan commit, merge ve push yapılmasına izin verilmeyen `main`, `master`, `trunk` dalları. |
| **Opak Komut** | Yalın ayrıştırıcının güvenle çözümleyemediği, bu yüzden kullanıcı onayına bırakılan kabuk komutu. |
| **Rota** | `jev_classify` sonucuna göre işin izleyeceği süreç. |
| **Worktree** | Aynı git deposunun farklı bir dalını ayrı bir klasörde açan git özelliği. |
