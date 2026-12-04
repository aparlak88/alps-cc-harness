# Faz D — Skill ve Kural Taşıma Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AGY harness'ının 11 süreç skill'ini, evrensel ve platform kurallarını, yardımcı betikleri ve koşullu UI kapısını Claude Code sürümüne taşımak; Türkçe README'yi tamamlamak.

**Architecture:** Skill'ler `skills/<ad>/SKILL.md` olarak, AGY içeriğinden uyarlanır: AGY'ye özgü kısımlar çıkarılır, damgalama ve uzak repo adımları harness MCP araçlarına çevrilir. Kurallar `harness-rules` skill'inde toplanır, platform kuralları onun `references/` dosyalarıdır. İçerik bir lint testiyle korunur.

**Tech Stack:** Markdown skill'ler, Bash (`run-quiet.sh`, `mobile-logs.sh`), Python 3.10+ stdlib (UI kapısı, lint testi).

**Spec:** `docs/superpowers/specs/2026-12-02-alps-cc-harness-design.md` (6.10, 6.11, 6.12, 6.13)

**Kaynak:** `aparlak88/alps-agy-harness` @ `a3270b7` — `skills/`, `rules/`, `scripts/run-quiet.sh`, `scripts/mobile-logs.sh`, `README.md`.

**Önkoşul:** Faz A–C merge edilmiş olmalı. Kullanılan araç adları: `harness_status`, `harness_review`, `harness_clarify`, `harness_clarify_add`, `harness_run_tests`, `harness_mutation_check`, `harness_oracle_reseal`, `harness_attest`, `harness_ui_check`, `harness_sync`, `harness_push`, `harness_pr_create`, `harness_pr_merge`; agent'lar `canon-auditor`, `security-reviewer`, `pr-auditor`, `oracle-author`.

## Global Constraints

- Faz A–C Global Constraints maddeleri geçerlidir.
- Skill frontmatter: `name` (dizin adıyla aynı), `description` (Türkçe, ne zaman kullanılacağını söyler, ≤ 1024 karakter).
- Skill gövdeleri Türkçe; komut, araç ve tanımlayıcı adları İngilizce; her `SKILL.md` `## Teknik Terimler Sözlüğü` ile biter.
- Yasaklı AGY kalıntıları (lint testi): `stamp-gate.sh`, `invoke_subagent`, `run_workflow`, `swarm`, `Hydrogen`, `Neon`, `Carbon`, `flash_lite`, `agy --conversation`, `pre-command-guard.sh`, `pre-edit-guard.sh`, `.harness-ignore`, `~/.gemini`, `claude -p`, `--verdict PASS`.
- `jev` sıfır yedek kuralı korunur: `jev` erişilemezse dur, `harness doctor` öner.
- Kurulum proje bazındadır (Faz A Global Constraints); README ve skill'ler kullanıcı kapsamında kurulum veya `~/.claude` düzenlemesi önermez.
- UI kapısı yalnız UI dosyası değiştiyse **ve** `impeccable` kuruluysa zorunlu; `DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=off`; eşik `P0 = 0`, `P1 = 0`.

## Review Focus

1. **Skill ile hook çelişkisi:** Bir skill, hook'un reddedeceği bir adımı önermemeli (ör. `git push` veya `gh pr create`). Lint testi bu komutların skill'lerde yalnız "yasak/kullanma" bağlamında geçtiğini kontrol eder. (Task 6.)
2. **Saf backend projesi:** UI dosyası değişmeyen bir dalda `ui-pass` istenmemeli; `impeccable` kurulu olmayan makinede UI dosyası değişse bile kapı pasif olmalı ve doctor INFO vermeli. (Task 5.)
3. **`run-quiet.sh` başarısız komut:** çıkış kodu korunmalı, son 40 satır ve log yolu basılmalı. (Task 4.)
4. **SessionStart bağlam bütçesi:** `session-rules.md` + durum satırları 10.000 karakteri aşmamalı (Faz A testi bütçeyi korur; burada kurallar güncellenince yeniden doğrulanır). (Task 1.)
5. **Platform kuralının yanlış projede yüklenmesi:** iOS kuralları bir Angular projesinde bağlamı doldurmamalı; `harness-rules` yalnız ilgili `references/` dosyasını, dokunulan dosya türüne göre okumayı söyler. (Task 1.)

---

### Task 1: `harness-rules` skill'i ve platform referansları

**Files:**
- Create: `skills/harness-rules/SKILL.md`, `skills/harness-rules/references/{dotnet-clean-arch,angular-typescript,ios-swift,android-kotlin}.md`
- Modify: `hooks/context/session-rules.md` (yalnız özet; ayrıntı skill'e işaret eder)

**Interfaces:**
- Produces: `harness-rules` — AGY `rules/AGENTS.md` bölümlerinin CC karşılığı: 1 rota ve belirsizlik kapısı, 2 dal/worktree, 3 sürüm yönetimi (context7 kapısı), 4 ADR, 5 kanon, 6 orantılılık ve kapsam kilidi, 7 denetçi agent'lar (model sabit), 8 bağlam kalkanı (`run-quiet.sh`, `mobile-logs.sh`), 9 dil/sözlük, 10 Seviye II doğrulama zinciri ve onay noktaları, 11 uzak repo araçları. Bölüm 7'deki Gemini katman matrisi ve 11'deki swarm **taşınmaz**. Platform tablosu: `.cs/.csproj` → `dotnet-clean-arch.md`; `.ts/.html/.scss` (Angular) → `angular-typescript.md`; `.swift` → `ios-swift.md`; `.kt/.kts` → `android-kotlin.md`. `references/*.md` AGY `rules/*.md` içeriğidir (yalnız hook/komut adları güncellenir).

- [ ] **Step 1:** AGY dosyalarını oku, uyarla, yaz.
- [ ] **Step 2: Verify** — `python3 -m unittest tests.test_session_start -v` (bütçe testi) → PASS.
- [ ] **Step 3: Commit** — `git commit -m "feat: port universal and platform rules as harness-rules skill"`

---

### Task 2: Orkestrasyon ve PR skill'leri

**Files:**
- Create: `skills/harness-orchestrator/SKILL.md`, `skills/pre-pr-readiness/SKILL.md`, `skills/pre-pr-readiness/templates/walkthrough-template.md` (→ `templates/walkthrough-template.md`'ye sembolik değil, kopya; lint testi ikisinin aynı olduğunu doğrular), `skills/review-pr/SKILL.md`

**Interfaces:**
- Produces:
  - `harness-orchestrator`: AGY §1 (jev_classify; kanonik çağrı `state`/`question`/`options`/`act_above`, Faz A Global Constraints'te ve `config.JEV_QUESTION`/`JEV_OPTIONS`'ta), §2 rota matrisi (Seviye II sütunları eklenir: belirsizlik kapısı tüm rotalar, kahin `small_change`/`full_project`), §3 worktree, §5 `run-quiet.sh`, §6 parking-lot, §7 UI kapısı, yeni §: Seviye II akışı (sıra: `harness_clarify` → `AskUserQuestion` `[C-n]` → spec/plan → `harness_review spec-plan` → `oracle-author` → uygulama (TDD) → `harness_run_tests` → `harness_mutation_check` → `harness_review tdd` → (UI dosyası değiştiyse) `harness_ui_check` → `canon-auditor` + `security-reviewer` → walkthrough → `harness_attest` → commit → `harness_push` → `harness_pr_create` → `pr-auditor` → CI → `harness_pr_merge` (kullanıcı onayı)). AGY §4 (Gemini dispatch), §8 (swarm), §9 (Orchestrator), §10 (`claude -p`) çıkarılır; `/harness-route` ve `/harness-config-approve` anlatılır.
  - `pre-pr-readiness`: AGY adımları; damgalama adımları → ilgili agent/araç; walkthrough kuralları aynı; son kapı `harness_status` → `missingForPr` boş.
  - `review-pr`: `pr-auditor`'ın 7 boyutu ve niyet çapası aynı; ek boyut "kahin bütünlüğü ve kayıt dışı varsayımlar"; bayrak temizliği SubagentStop ile otomatik (`clear-pr-audit` komutu yok).

- [ ] **Step 1:** Uyarla ve yaz.
- [ ] **Step 2: Commit** — `git commit -m "feat: port orchestrator, pre-PR readiness, and PR review skills"`

---

### Task 3: Alan skill'leri

**Files:**
- Create: `skills/{dependency-versions,architecture-tradeoffs,domain-canon,entropy-sweep,harness-doctor,mobile-diagnostics,playwright-e2e,revenuecat-integration}/SKILL.md`, `skills/domain-canon/templates/{glossary,flows,lessons}-template.md`

**Interfaces:**
- Produces: AGY içeriğinden uyarlamalar. Özel notlar:
  - `dependency-versions`: `stamp-gate.sh context7 --source` → "context7 `resolve-library-id` çağrısı veya lockfile'da sabit sürüm; Bash kapısı kontrol eder".
  - `domain-canon`: `graphify` adımı çıkarılır (Spec 6.10: skill'lerde yer almaz).
  - `entropy-sweep`: mikro-PR'lar normal kapılardan geçer; eski `.harness/attestations/*.json` temizliği madde olarak eklenir.
  - `harness-doctor`: `python3 <plugin_root>/bin/harness doctor [--json]`, `harness init` (kullanıcı terminali).
  - `mobile-diagnostics`: `bin/mobile-logs.sh` yolu.
  - `playwright-e2e`: Playwright ve Chrome DevTools marketplace eklentileri.
  - `revenuecat-integration`: RevenueCat MCP elle eklenir.

- [ ] **Step 1:** Uyarla ve yaz.
- [ ] **Step 2: Commit** — `git commit -m "feat: port domain, dependency, canon, diagnostics, and integration skills"`

---

### Task 4: `run-quiet.sh` ve `mobile-logs.sh`

**Files:**
- Create: `bin/run-quiet.sh`, `bin/mobile-logs.sh`, `tests/test_scripts.py`

**Interfaces:**
- Produces:
  - `bin/run-quiet.sh <label> -- <cmd...>` — AGY davranışı: başarıda tek satır `✅ PASS [<label>] (<sn>s)`; hatada `❌ FAIL [<label>] exit=<kod>`, son 40 satır, log yolu; çıkış kodu komutunkiyle aynı. Log dizini: `.harness/logs/` yerine `${TMPDIR:-/tmp}/alps-cc-harness-logs/<repo-adı>/last.log` (sandbox'ta yazılabilir ve repo dışı).
  - `bin/mobile-logs.sh --platform ios|android [...]` — AGY betiği; `.harness/` yolları aynı şekilde geçici dizine taşınır.

- [ ] **Step 1: Write the failing tests**

```python
def test_run_quiet_pass(self):
    r = subprocess.run(["bash", ROOT / "bin/run-quiet.sh", "t", "--", "true"], capture_output=True, text=True)
    self.assertEqual(r.returncode, 0); self.assertIn("PASS [t]", r.stdout); self.assertEqual(len(r.stdout.strip().splitlines()), 1)
def test_run_quiet_fail_keeps_code(self):
    r = subprocess.run(["bash", ROOT / "bin/run-quiet.sh", "t", "--", "bash", "-c", "seq 100; exit 3"], capture_output=True, text=True)
    self.assertEqual(r.returncode, 3); self.assertIn("100", r.stdout); self.assertNotIn("\n1\n", r.stdout); self.assertIn("last.log", r.stdout)
def test_mobile_logs_help(self):
    self.assertEqual(subprocess.run(["bash", ROOT / "bin/mobile-logs.sh", "--help"]).returncode, 0)
```

- [ ] **Step 2:** → FAIL. **Step 3:** Port. **Step 4:** → PASS (`shellcheck` varsa uyarısız).
- [ ] **Step 5: Commit** — `git commit -m "feat: port run-quiet and mobile-logs scripts"`

---

### Task 5: Koşullu UI kapısı

**Files:**
- Create: `lib/alps_harness/uigate.py`, `tests/test_uigate.py`
- Modify: `lib/alps_harness/mcp_server.py` (`harness_ui_check`), `lib/alps_harness/prgate.py`, `lib/alps_harness/attest.py`, `lib/alps_harness/ci.py`, `lib/alps_harness/doctor.py`

**Interfaces:**
- Produces:
  - `uigate.UI_PATTERNS` — AGY `classify_ui_files` ile aynı: `.html`, `.tsx`, `.jsx`, `.css`, `.scss`, `.component.ts`, `.xaml`, SwiftUI (`/Views/` veya `/Features/` altındaki `.swift`), Compose (`/ui/` veya `/features/` altındaki `.kt`).
  - `uigate.ui_files(changed: set[str]) -> list[str]`
  - `uigate.impeccable_path(which=shutil.which) -> Path | None` — `which("impeccable")`'ın `realpath`'i; repo kökü veya herhangi bir worktree altındaysa (ör. `node_modules/.bin`) `None` (ajanın sahte ikili koyması engellenir). `npx` kullanılmaz. `uigate.impeccable_available()` = `impeccable_path() is not None`.
  - `uigate.requires_ui(ctx, base) -> bool` — `ui_files` boş değil ve `impeccable_available()`.
  - Araç `harness_ui_check(path?)` — temiz ağaç; `sandboxrun.run([str(impeccable_path()), "detect", "--json", "--", *ui_files], env DO_NOT_TRACK=1, IMPECCABLE_LIVE_COPY_AGENT=off)` (`--` sonrası dosyalar; `-` ile başlayan dosya adı bayrak olamaz; `--` desteklenmiyorsa Step 1'de doğrulanır ve yollar `./` önekiyle verilir); çıktı JSON'unda `P0`/`P1` sayıları (alan adları Step 1'de doğrulanır); ikisi 0 ve çıkış kodu 0 → `ui-pass.json` (`verdict PASS, critical = P0, important = P1`).
  - `prgate.missing`: `requires_ui` → `"ui-pass <durum>"`. `attest.build`: `ui-pass` ve `uiRequired: bool`. `ci.verify`: `uiRequired` true ise `ui-pass` zorunlu; `uiRequired` false iken farkta UI dosyası varsa `::warning::` (CI'da impeccable kurulu olmadığı için yeniden hesaplanamaz; kalan risk Spec 9'a yazılır). Doctor: `impeccable` (INFO, kurulu/değil).

- [ ] **Step 1: Verify impeccable detect output** — `npx impeccable detect --json <dosya>` çıktısını bir örnek projede al, `tests/fixtures/impeccable_detect.json` olarak kaydet.
- [ ] **Step 2: Write the failing tests** — UI dosyası yok → `requires_ui` False; UI var ama impeccable yok → False (Review Focus 2); UI var + impeccable var → PR `missing` içinde `ui-pass missing`; `impeccable` yalnız `<repo>/node_modules/.bin`'de → `impeccable_path()` `None`; `-rf.tsx` adlı UI dosyası argv'de `--`'den sonra; `harness_ui_check` fixture'la P1=1 → damga yok; P0=P1=0 → damga.
- [ ] **Step 3:** → FAIL. **Step 4:** Implement. **Step 5:** → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: add conditional impeccable UI gate"`

---

### Task 6: İçerik lint testi ve README

**Files:**
- Create: `tests/test_content_lint.py`
- Modify: `README.md`

**Interfaces:**
- Produces:
  - Lint testi:
    - Her `skills/*/SKILL.md` frontmatter'ında `name` = dizin adı, `description` dolu ve ≤ 1024 karakter.
    - Hiçbir `skills/**`, `agents/**`, `hooks/context/**`, `commands/**`, `README.md` dosyası Global Constraints'teki yasaklı kalıntıları ve `clear-pr-audit`, `graphify`, `--scope user` ifadelerini içermez (büyük/küçük harf duyarsız; `Swarm`, `SWARM` da yakalanır).
    - `git push`, `gh pr create`, `gh pr merge` ifadeleri skill'lerde yalnız aynı satırda "kullanma", "yasak", "do not", "blocked" kelimelerinden biriyle geçer (Review Focus 1).
    - `docs/**/*.md` (hariç: `docs/canon/glossary.md`, `docs/parking-lot.md`), `README.md` ve tüm `SKILL.md`'lerin son `## ` başlığı sözlük.
    - Skill'lerde adı geçen her `harness_*` aracı `mcp_server` kayıtlı araç listesinde var.
    - `templates/walkthrough-template.md` ile `skills/pre-pr-readiness/templates/walkthrough-template.md` aynı.
  - `README.md` (Türkçe): amaç ve Seviye II tanımı; mimari diyagram (4 katman, Mermaid); önkoşullar (`git`, `gh` oturumu, `python3 >= 3.10`, `node >= 20`, `jq`, macOS/Linux/WSL2, Linux'ta `bubblewrap`); kurulum **proje bazında** (proje dizininde: `/plugin marketplace add aparlak88/alps-cc-harness`, `/plugin install alps-cc-harness@alps-cc-harness --scope project`; ardından `harness init` aynı `enabledPlugins` girdilerini doğrular; harness'ın kurulmadığı projelerde hiçbir kapı çalışmaz); bağımlı ve önerilen eklentiler (Spec 6.11, hepsi `--scope project`); `jev` eklentiyle gelir, yalnız anahtar gerekir (`~/.config/typesafe/key` veya `TYPESAFE_API_KEY`; `claude mcp add` gerekmez); isteğe bağlı MCP'ler (`revenuecat`, `XcodeBuildMCP`) `claude mcp add --scope project ...` ile; OpenRouter anahtarı; proje kurulumu (`harness init` kullanıcı terminalinde, `.harness/config.json` doldurma, `/harness-config-approve`); `harness doctor`; iş akışı diyagramı (Spec 6.9); onay noktaları tablosu (Spec 6.13.3); bilinen sınırlar (Spec 9; GitHub dışı uzak repo yok; Windows yok); `## Teknik Terimler Sözlüğü`.

- [ ] **Step 1: Write the lint test** → mevcut içerikte çalıştır → kalan kalıntıları düzelt.
- [ ] **Step 2: Write README.**
- [ ] **Step 3: Verify** — `python3 -m unittest discover -s tests -v` → tümü PASS.
- [ ] **Step 4: Manual check** — `claude --plugin-dir .` ile oturumda `/` menüsünde skill'lerin ve komutların göründüğünü, `harness-orchestrator`'ın yeni bir istekte tetiklendiğini doğrula (`claude` yoksa PR notu).
- [ ] **Step 5: Version** — `__version__`, `plugin.json` → `1.0.0`; merge sonrası kullanıcı `v1.0.0` tag'ini oluşturur; projelerde `harness init` yeniden çalıştırılınca workflow'lardaki `{{HARNESS_SHA}}` bu sürümün commit SHA'sıyla güncellenir (CI tag değil SHA çeker).
- [ ] **Step 6: Commit** — `git commit -m "docs: add Turkish README and content lint for skills and docs"`

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Frontmatter** | Markdown dosyasının başındaki, `---` ile ayrılmış YAML üst veri bloğu. |
| **Impeccable** | UI kodunda yapay zekâ kaynaklı tasarım kusurlarını tespit eden opsiyonel araç. |
| **Lint Testi** | İçerik kurallarını (yasaklı ifadeler, zorunlu bölümler) otomatik denetleyen test. |
| **Platform Referansı** | Yalnızca ilgili dosya türü düzenlenirken okunan, platforma özgü mimari kurallar dosyası. |
| **Skill** | Claude Code'un belirli bir iş türünde yüklediği talimat paketi. |
