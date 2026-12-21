# `alps-cc-harness` v2.0.0 — AGY Sadeleştirmelerinin Geri Taşınması: Paralel Uygulama Planı (`Rev. 2`)

- **Kaynak Referans:** `alps-agy-harness` `SPEC.md` (`v1.2.3`) ve `PLAN.md` (`Rev. 6`) + kod (`v1.2.3`, `6b832bc`). Bu plan AGY SPEC'ini **temel spesifikasyon** kabul eder; CC'ye özgü farklar aşağıdaki "SPEC Delta" tablosundadır.
- **Durum:** Onaylandı (2026-12-21) — K1–K6 önerilen seçeneklerle kabul edildi; Faz 0 `faz-0-core-contracts` dalında yürütülüyor (taban: `release/v2`).
- **İş Sınıfı (`track`):** `full_project`
- **Standart Test Koşucusu:** `python3 -m unittest discover -s tests -v` *(yalnızca stdlib; pytest yok)*
- **Hiyerarşi Kuralı:** `Plan -> Fazlar (Faz 0 .. Faz 5) -> Görevler (Görev 1 .. Görev K)`; alt faz kırılımları yasaktır.
- **Commit ve PR Kuralı:** Her **Görev** doğrulaması yeşil geçtiğinde kendi Faz dalında atomik commit atılır. Faz birleştirmesi/PR **asla tekil Görev sonunda yapılmaz**; Fazın tüm Görevleri bitince **Faz başına tek PR** açılır.

---

## SPEC Delta (AGY SPEC → Claude Code)

| AGY SPEC | AGY Davranışı | CC v2 Karşılığı |
| :--- | :--- | :--- |
| §2.1 kurulum kapsamı | `<proje>/.agents/plugins/alps-agy-harness/`, global kurulum `FAIL` | Claude Code plugin/marketplace kurulumu; kapsam bekçisi `${CLAUDE_PLUGIN_ROOT}` + proje kökü üzerinden (Faz 0 Görev 1'de doğrulanır) |
| §3.1 öncelik | CLI > env > `config.json` > varsayılan; `HARNESS_MAX_REVIEW_ROUNDS` yalnız düşürür; sağlayıcı/model sapması `force_ask` | **Aynen.** Mevcut `HARNESS_*` env'leri kaldırılmaz, bu katmana oturur |
| §4.2 sağlayıcı zinciri | `agy_opus` (exit 44 + `run_workflow`) → `claude_cli` → `openrouter` | Kod Claude tarafından yazıldığı için çapraz aile: **`agy_cli` (`agy -p`, Gemini) → `openrouter`**. `exit 44`/`run_workflow`/`opus-reviewer` taşınmaz |
| §4.1, §4.3 | `review-context-pack.md`, `providersLocked`, fail-closed tur tavanı, hibrit `pr-auditor` + boyut mandalı | **Aynen** |
| §6 Faz mimarisi | `validate-plan`, `init-worktrees`, `phase-brief.md`, Görev commit / Faz PR | **Aynen** (CC'de `faz-<N>-<slug>` + `.worktrees/`) |
| §7.1 fail-closed | Antigravity fail-open → 25 sn watchdog + olaya-özel `protojson` zarfı | CC'de sıfır-dışı çıkış (2 hariç) hata-yok sayılır → aynı ilke: `exit 0` + `permissionDecision: "deny"` zarfı, hook timeout'undan kısa watchdog |
| §7.2 `PreInvocation` JIT | Oturumda bir kez platform özeti | CC'de olay yok → `PreToolUse` (`Read|Write|Edit`) `hookSpecificOutput.additionalContext` (CC ≥ 2.1.9) |
| §7.2 `SessionStart` | `metadata.user_markdown` (0 token) + `<= 120` token `systemMessage` | `systemMessage` (kullanıcıya) + `<= 120` token `additionalContext` (modele) — Faz 0 Görev 1'de doğrulanır |
| §7.2 `PreToolUse` `overwrite` | `autoQuiet` sarması | `updatedInput` (CC v1 bunu `Agent` için zaten kullanıyor) |
| §7.2 `Stop` `decision: continue` | bekleyen `pr-audit-pending` | `decision: "block"` + `stop_hook_active` döngü koruması |
| §7.2 `[TIER: ...]` | prompt etiketi | CC v1'in ana-oturum-duyarlı model/efor tablosu + `updatedInput` kilidi korunur; ayrı `dispatch` adımı yerine `[TIER: ...]` etiketi okunur |
| §1.3 anti-hedefler | daemon, `.sh` sarmalayıcı, `graphify` MCP yok | **Aynen** (`graphify` yalnızca kuruluysa CLI) |
| §9 dizin yapısı | `harness_lib/` 13 modül | **Aynen**; Claude Code dosya adları: `.claude-plugin/plugin.json`, `hooks/hooks.json`, `.mcp.json` |

---

## Mimari Karar Özeti (ADR — Minimum-Footprint)

| Alternatif | Yaklaşım | Tahmini Yeni Dosya (Üretim + Test) | Bütçe Tavanı (Net LOC) | Karar |
| :--- | :--- | :---: | :---: | :--- |
| **A — Yerinde Strangler Refactor** | 36 `harness_core_parts` parçasını CC içinde modüllere çevir, bash testlerini kademeli emekliye ayır (Rev. 1) | ~22 | ~16.000 | Reddedildi (parite iki kez kurulur; AGY'nin zaten denetlenmiş modülleri yeniden yazılır) |
| **B — Özellik Ekleme** | v1 mimarisi korunur, bütçe + `plan_guard` + `evolve` eklenir | ~8 | ~45.000 (artış) | Reddedildi (sadeleştirme hedefinin tersi) |
| **C — AGY Çekirdeği Üzerine Minimum-Footprint Geri Taşıma (Seçilen)** | AGY `harness_lib` dikey dilimleri temel alınır; yalnızca Claude Code adaptörleri (hook zarfı, araç adları, `agy_cli` sağlayıcısı, model/efor kilidi) yazılır; CC v1 güvenlik test vektörleri parite kanıtı olarak taşınır | **~30 (`25 + 5`)** | **~17.500** *(tahmini gerçek ~14.500 + her Fazda `>= %20` pay)* | **Seçildi** (41.130 → ~14.500 satır; iki harness ortak çekirdekte senkron kalır) |

---

## Kararlar (2026-12-21'de onaylandı)

| # | Karar | Onaylanan |
| :-: | :--- | :--- |
| K1 | `superpowers` sarmalaması | Kalsın; `writing-plans` çıktısı bu planın biçimine (Faz/Görev + JSON blok) uyarlanır ve `validate-plan`'den geçer |
| K2 | `impeccable`, `playwright-e2e`, `graphify` | `graphify` MCP çıkar (CLI kuruluysa kullanılır), `impeccable` canlı guard'ı çıkar; UI kapısı tek `ui` damgası; `playwright-e2e` `pre-pr-readiness` içine iner |
| K3 | İnceleme zinciri `exit 42` davranışı | AGY gibi otonom geçiş (`agy_cli` → `openrouter`); v1'deki "OpenRouter'a geçeyim mi?" sorusu kalkar, sağlayıcı/model **sapması** `force_ask` kalır |
| K4 | Kapsül dışı dosya düzenleme | AGY gibi yalnız talimat + `verify-pr-stamps` Faz bütçesi (yeni `ask` kuralı eklenmez) |
| K5 | Entegrasyon dalı | Faz PR'ları `release/v2` dalına; `main` v1 olarak çalışır kalır; Faz 5 sonunda tek `release/v2 → main` sürüm PR'ı |
| K6 | `PLAN.md`/`SPEC.md` izleme | AGY'de git-dışı. CC'de bulut oturumları worktree paylaşmadığı için `release/v2` üzerinde izlenir, `budgetExcludeGlobs` ile bütçe dışı |

---

## Bootstrap Kapısı, Faz PR Modeli ve Birleştirme Sırası

1. **Bootstrap Kapısı (`Faz 0 .. Faz 4`):** Yeni motor `Faz 5`'e kadar `hooks/hooks.json`'a bağlanmaz; v1 hook'ları çalışmaya devam eder. Her Faz kapanışında sırayla: (a) `python3 -m unittest discover -s tests -v` `%100` yeşil, (b) `Faz 0` sonrası `python3 scripts/harness.py validate-plan --plan PLAN.md`; `--check-assets` bayrağı `Faz 4` kapanışından itibaren zorunludur (v1 skill açıklamaları `> 140` karakter ve `rules/AGENTS.md` `> 3.072` bayt olduğundan varlık kapısı ancak Faz 4'ün yeniden yazımıyla yeşile döner), (c) **çapraz aile** salt-okunur diff incelemesi: OpenRouter `z-ai/glm-5.3:free` (kod Claude tarafından yazıldığından; kullanıcı kararıyla `agy -p` yerine, 2026-12-21; ilk seçilen `nvidia/nemotron-3-ultra-550b-a55b:free` sağlayıcıda devre dışı kaldığı için kullanıcı GLM'e geçirdi), (d) Faz PR'ı.
2. **Faz Dalı ve PR:** Her Faz `faz-<N>-<slug>` dalında geliştirilir (`Faz 0` dahil; `release/v2` üzerine doğrudan Görev commit'i atılmaz). Görev commit'leri korunur: PR GitHub'da **"Rebase and merge"** ile birleştirilir (AGY'deki `--ff-only` karşılığı, doğrusal geçmiş). Tek Görev = tek commit; Faz PR'ı tek seferde.
3. **Sıra:** `Faz 0` PR'ı birleşmeden paralel Fazlar açılmaz. `Faz 0` birleşince `init-worktrees` ile `Faz 1..4` **4 paralel oturumda** `.worktrees/faz-<N>-<slug>` altında açılır. `Faz 5`, `Faz 1..4`'ün tamamı birleşince açılır.
4. **Sıralı Birleştirme ve Rebase Damga Kuralı:** Paralel Faz PR'ları `release/v2`'ye sırayla birleşir; sıradaki dal `git rebase release/v2` ile güncellenir, `codeTreeSha` değiştiği için testler ve damgalar yeniden doğrulanır.
5. **Paralellik Kontratı:** `Faz 1..4` `modifyFiles` listeleri ortak dosya içermez; modüller arası çağrılar yalnızca `Faz 0`'da dondurulan `COMMANDS` tembel kaydı üzerinden yapılır. Bir paralel Faz ortak kontrata ihtiyaç duyarsa ihtiyaç `Faz 0` kontratına geri bildirilir, paralel Fazda değiştirilmez.
6. **PR Sonrası:** `Faz 5`'ten itibaren (motor etkin) her PR/merge sonrası `pr-audit-pending.json` → `Stop` → `pr-auditor` → `clear-pr-audit` döngüsü kapanmadan sonraki birleştirme yapılmaz.

---

## 21 CLI Alt Komutu Modül ve Faz Sahiplik Matrisi

| # | Alt Komut | Sahip Modül (`scripts/harness_lib/...`) | Faz |
| :-: | :--- | :--- | :-: |
| 1 | `hook` | `hooks.py` *(Faz 0'da `harness.py` watchdog + fail-closed zarf + tembel çağrı)* | 0 → 1 |
| 2–3 | `validate-plan`, `init-worktrees` | `plan_guard.py` | 0 |
| 4–11 | `track`, `quick-fix`, `context7`, `ui`, `security-scope`, `security`, `verify-pr-stamps`, `clear-pr-audit` | `stamps.py` | 0 |
| 12–13 | `review`, `pr-review` | `review.py` | 2 |
| 14–18 | `pre-pr-run`, `quiet`, `mobile-logs`, `retro`, `lessons-suggest` | `ops.py` | 2 |
| 19 | `mutation` | `mutation/__init__.py` | 3 |
| 20 | `doctor` | `doctor.py` | 3 |
| 21 | `evolve` | `evolve.py` | 3 |

*v1'den kaldırılanlar:* `dispatch` (K6/`[TIER]`), `tdd`/`canon-pass` damgaları (AGY SPEC §1.3), `harness-doctor.sh`/`run-quiet.sh`/`stamp-gate.sh`/`mobile-logs.sh` sarmalayıcıları.

---

## Paralel Çalışma Grafiği ve Ayrık Dosya Sahipliği

```mermaid
flowchart LR
    F0["Faz 0: Canlı Hook Sözleşmesi, Ortak Çekirdek, stamps + plan_guard"]
    F1["Faz 1 (Oturum A): Kabuk Ayrıştırıcı, Komut Kalkanı, Kancalar"]
    F2["Faz 2 (Oturum B): Çapraz İnceleme, jev Başlatıcı, Ops"]
    F3["Faz 3 (Oturum C): Mutasyon, Doctor, Evolve"]
    F4["Faz 4 (Oturum D): Anayasa, JIT Kontratlar, Ajanlar, Skill'ler"]
    F5["Faz 5: Aktivasyon, v1 Söküm, E2E, Sürüm"]
    F0 --> F1
    F0 --> F2
    F0 --> F3
    F0 --> F4
    F1 --> F5
    F2 --> F5
    F3 --> F5
    F4 --> F5
```

| Faz | Dal / Worktree | Bağımlılık | Paralel Grup | `createFiles` | Tahmini LOC / `maxNetLoc` |
| :-: | :--- | :-: | :-: | :-: | :-: |
| 0 | `faz-0-core-contracts` | — | Ön-hazırlık | 7 | ~2.900 / 3.500 |
| 1 | `.worktrees/faz-1-hooks-security` | 0 | A | 4 | ~3.500 / 4.300 |
| 2 | `.worktrees/faz-2-review-mcp-ops` | 0 | B | 4 | ~2.450 / 3.000 |
| 3 | `.worktrees/faz-3-mutation-doctor-evolve` | 0 | C | 7 | ~3.000 / 3.600 |
| 4 | `.worktrees/faz-4-rules-agents-skills` | 0 | D | 4 | ~1.600 / 2.000 |
| 5 | `.worktrees/faz-5-activation-e2e` | 1..4 | Kapanış | 1 | ~600 / 900 *(silmeler net LOC'u eksiye çeker)* |

---

## Faz 0: Canlı Claude Code Hook Sözleşmesi, Ortak Çekirdek Kontratlar ve Plan Aracı

```json
{
  "phase": 0,
  "slug": "core-contracts",
  "dependsOn": [],
  "parallelWith": [],
  "maxNewFiles": 7,
  "maxNetLoc": 3500,
  "modifyFiles": [".gitignore", ".github/workflows/test.yml", "tests/test-manifest.sh", "tests/test-plugin-bundle.sh"],
  "createFiles": [
    "scripts/harness.py",
    "scripts/harness_lib/__init__.py",
    "scripts/harness_lib/config.py",
    "scripts/harness_lib/state.py",
    "scripts/harness_lib/stamps.py",
    "scripts/harness_lib/plan_guard.py",
    "tests/test_core_and_plan.py"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `scripts/harness.py` | `scripts/stamp-gate.sh`, `scripts/lib/harness_core.py` | 21 alt komutun tek `argparse` girişi, watchdog ve olaya-özel fail-closed CC zarfı; bash yönlendiricisinin yerini alır | ~260 |
| `scripts/harness_lib/__init__.py` | `harness_core_parts/01_constants_and_state_helpers.py` | Paralel Faz 1..4'ün dondurulmuş kontrat yüzeyi (`COMMANDS`, `STAMP_SCHEMAS`, `METRIC_SCHEMAS`, çıkış kodları, `TOOL_NAMES`, `VERDICT_SCHEMA`) | ~260 |
| `scripts/harness_lib/config.py` | `scripts/lib/hooks-common/30-model-routing.sh` | `config.json` + env öncelik katmanı, `secrets.env` bellek-içi okuma, `agy_cli`/`openrouter` `provider_readiness()` | ~320 |
| `scripts/harness_lib/state.py` | `scripts/lib/hooks-common/20-state.sh`, `harness_core_parts/02_write_hook_atomic.py` | Worktree/`--git-common-dir` çözümü, `codeTreeSha`, atomik yazım, `append_metric`, `reference-transaction` kurucusu, Web-UI merge tespiti | ~460 |
| `scripts/harness_lib/stamps.py` | `scripts/lib/stamp-gate/01..05`, `harness_core_parts/17,18,26,36` | Damga dikey dilimi; `verify-pr-stamps` `OK/STAMP_MISSING/BUDGET_EXCEEDED` ve boyut etiketli `clear-pr-audit` | ~460 |
| `scripts/harness_lib/plan_guard.py` | `scripts/harness_lib/stamps.py` | `validate-plan` + `init-worktrees` + `<= 6 KB` `phase-brief.md`; bu planın kendisini Faz 0'dan itibaren doğrular | ~560 |
| `tests/test_core_and_plan.py` | `tests/test-stamp-and-common.sh` | Canlı hook golden fikstürleri, şema kontratları, `reference-transaction` ve plan motoru birim testleri | ~480 |

### Görev 1: Canlı Claude Code Hook Sözleşmesi (Go/No-Go) ve Golden Fikstür Kaydı
- **Kapsam:** Git-dışı geçici bir yoklama eklentisiyle aşağıdaki yüzeyleri canlı doğrulamak ve sonuçları `.harness/state/runtime-capabilities.json` şemasına kilitlemek:
  1. `PreToolUse` `updatedInput` ile `Bash` komutunu yeniden yazma → *Uygulanmıyorsa:* `autoQuiet` `deny` + kopyalanabilir `Run: python3 <cli> quiet ...` moduna geçer.
  2. `PreToolUse` `additionalContext` (`Read|Write|Edit`) → *Görünmüyorsa:* JIT platform özleri skill referansıyla yüklenir.
  3. `SessionStart` `systemMessage` (kullanıcı) vs `additionalContext` (model) ayrımı → *Ayrım yoksa:* yalnız `<= 120` token bağlam basılır.
  4. `Stop` `decision: "block"` + `stop_hook_active` → *Desteklenmiyorsa:* bekleyen denetim `SessionStart`'ta hatırlatılır, `verify-pr-stamps` sonraki birleştirmeyi bloklar.
  5. `PostToolUse` `Bash` çıktısında başarı tespiti (`gh pr create` URL'si, `git merge` sonucu) ve `updatedToolOutput` → *Yoksa:* çıktı sıkıştırma yalnız `autoQuiet` ile yapılır.
  6. Hook non-zero çıkış ve timeout davranışı (fail-open mı) → watchdog süresi buna göre sabitlenir.
  7. `Agent`/`Workflow` `updatedInput` model/efor kilidi (v1 davranışının korunduğu).
  8. `openrouter` (`nemotron` ücretsiz model) erişimi ve `VERDICT_JSON` üretimi; `agy -p` bayrakları bu ortamda `agy` kurulu olmadığı için `ready=False` beklentisiyle kaydedilir.
  9. Plugin manifest alanları, `${CLAUDE_PLUGIN_ROOT}` ve proje kapsamlı kurulumda kapsam bekçisinin kök çözümü.
- **Doğrulama & Commit:** Temizlenmiş gerçek payload'ları `tests/test_core_and_plan.py` içine `GOLDEN_RUNTIME_FIXTURES` olarak yazıp yeşil geçirmek; commit: `test(faz-0): lock live claude code hook golden fixtures and go-no-go matrix`.

### Görev 2: `.gitignore` ve CI
- **Kapsam:** `.gitignore`'a `.worktrees/` (mevcut), `.harness/` (mevcut) ve `.agents/` eklemek; `.github/workflows/test.yml`'nin `test` işine `python3 -m unittest discover -s tests -v` adımını v1 bash suite'inin yanına eklemek ve tetikleyicileri `[main, release/v2]` yapmak (v1 `tests/test-manifest.sh` CI sözleşmesi iş kümesini `{test, test-macos}` olarak sabitlediğinden ayrı iş açılmaz; sözleşmenin tetikleyici regex'i `release/v2`'yi kabul edecek şekilde genişletilir). v1 suite Faz 5'e kadar kalır.
- **Doğrulama & Commit:** CI iki suite ile yeşil; commit: `ci(faz-0): add stdlib unittest job alongside v1 suite`.

### Görev 3: Dondurulmuş Kontrat Yüzeyi ve CLI Yönlendiricisi
- **Kapsam:** AGY `harness_lib/{__init__,config,state,stamps}.py` temel alınarak:
  - `__init__.py`: `COMMANDS` tembel tablosu, 11 `STAMP_SCHEMAS` (AGY'nin 14 şemasından `exit 44` akışına ait `agent-step`/`workflow-verdict`/`workflow-executed` taşınmaz), `METRIC_SCHEMAS` (`rule_hit`, `hook_latency_ms`, `token_ledger`, `code_footprint`), çıkış kodları `42/43` (`44` yok), `TOOL_NAMES = Bash/Read/Write/Edit/Agent/Workflow`, `PLATFORM_IDS`, `JIT_START/END` dilbilgisi, `VERDICT_SCHEMA`.
  - `config.py`: SPEC §3.1 şeması; `review.providers = ["agy_cli", "openrouter"]`, `review.agyModels{spec-plan,pre-pr,tdd}`, `review.agyEfforts{...}`; v1 `HARNESS_AGY_MODEL_*`/`HARNESS_OPENROUTER_MODEL_*`/`HARNESS_ROUTING_PROFILE`/`HARNESS_WALKTHROUGH` env eşlemesi; `HARNESS_MAX_REVIEW_ROUNDS` yalnız düşürür.
  - `state.py`: worktree çözümü, `codeTreeSha`/`securityTreeSha`, `split_agents_md()`, oturum durumu (`session_id` anahtarlı), `append_metric()`, `reference-transaction` kurucusu, `detect_merged_lifecycles()`.
  - `stamps.py`: SPEC §10 damga komutları; iş sınıfı bütçeleri (`quick_fix` `0` yeni / `<= 80` LOC — v1'deki sınırsız muafiyet kapanır).
  - `harness.py`: 21 alt komut, eksik paralel modül için `FAIL <cmd> module-not-loaded`, watchdog, CC fail-closed zarfı.
- **Doğrulama & Commit:** Şema, kapsam, `reference-transaction` (`--ff-only` izni / `main` üzerinde doğrudan commit reddi) ve damga testleri yeşil; commit: `feat(faz-0): freeze shared schemas, stamps slice, ref lock and CLI router`.

### Görev 4: Plan Doğrulayıcı, Worktree Hazırlayıcı ve Faz 0 PR'ı
- **Kapsam:** `plan_guard.py`: SPEC §6 kuralları (üç katman, alt-faz yasağı, tek JSON blok, `maxNetLoc > 0`, 1'e 1 `createFiles` gerekçesi, `*Helper/*Utils/*Wrapper` ve `part1/bridge` reddi, ayrık paralel sahiplik, DAG, `phase-brief.md <= 6.144` bayt) ve `init-worktrees` (`--phase`, `--refresh`, bağımlılıkların taban dalda birleşmiş olma kontrolü, ön-tohumlanmış `track.json`). Taban dal `release/v2` (K5) olarak çözülür.
- **Doğrulama & Faz 0 PR'ı:** `validate-plan --plan PLAN.md` bu planı `OK` ile doğrulamalı; Bootstrap Kapısı; `faz-0-core-contracts → release/v2` PR'ı (Rebase and merge); birleşince `init-worktrees --plan PLAN.md` ile `Faz 1..4` worktree'leri ve kapsülleri açılır.

---

## Faz 1: Kabuk Güvenlik Ayrıştırıcısı, Komut Kalkanı ve Claude Code Kancaları

```json
{
  "phase": 1,
  "slug": "hooks-security",
  "dependsOn": [0],
  "parallelWith": [2, 3, 4],
  "maxNewFiles": 4,
  "maxNetLoc": 4300,
  "modifyFiles": [],
  "createFiles": [
    "scripts/harness_lib/shell_parser.py",
    "scripts/harness_lib/command_guard.py",
    "scripts/harness_lib/hooks.py",
    "tests/test_security_and_hooks.py"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `scripts/harness_lib/shell_parser.py` | `harness_core_parts/03..06,08,10,11,19`, AGY `shell_parser.py` | Saf POSIX/git/`gh api`/`curl` ayrıştırıcısı; tek sorumluluk ve diferansiyel parite birimi | ~1.700 |
| `scripts/harness_lib/command_guard.py` | `harness_core_parts/07,09,12..16,20..22`, AGY `command_guard.py` | `Bash` kapıları, korumalı ref kilitleri, damgalı `--ff-only`, `gh pr create` kapısı, `force_ask` kilitleri, ikinci geçişli `autoQuiet` | ~700 |
| `scripts/harness_lib/hooks.py` | `scripts/hooks/*.sh`, `harness_core_parts/23,24,30`, AGY `hooks.py` | CC olay adaptörü + ana-oturum-duyarlı model/efor kilidi (`Agent|Workflow`) aynı dilimde | ~650 |
| `tests/test_security_and_hooks.py` | `tests/test-command-hooks-*.sh`, `test-edit-and-session-hooks.sh`, `test-subagent-and-stop-hooks.sh` | v1 bash güvenlik vektörlerinin tablo güdümlü `%100` karar paritesi | ~1.100 |

### Görev 1: Kabuk ve Git/API Güvenlik Ayrıştırıcısı
- **Kapsam:** AGY `shell_parser.py`'yi temel alıp v1 `harness_core_parts` ayrıştırıcılarıyla farkları kapatmak; v1 bash testlerindeki tüm komut vektörlerini tabloya çevirmek.
- **Doğrulama & Commit:** `%100` karar paritesi; commit: `feat(faz-1): port shell and git/api security parser with v1 parity vectors`.

### Görev 2: Komut Kalkanı, Ref Kilitleri ve `gh pr create` Kapısı
- **Kapsam:** SPEC §7.2 `run_command` kurallarının `Bash` karşılığı: `.harness/secrets.env` okuma/yazma `deny`; `.harness/{config.json,state/**,evolution.jsonl,mutation.json}` kabuk yazımı `deny`; `main|master|trunk` (ve `release/v2`) ref hareketlerinin tamamı `deny`; `verify-pr-stamps` `STAMP_MISSING` → `deny`, `BUDGET_EXCEEDED` → `ask`; `gh pr create` tek segment, korumalı daldan değil, `--repo/--base` sapması `deny`; geçişte `pr-create-intent.json` + `pr-lifecycle.json`; tüm `force_ask` kilitleri; `autoQuiet` sarmasının `command_guard`'dan ikinci geçişi.
- **Faz 0 inceleme devri (GLM F1/F4):** `verify-pr-stamps` `track.json` sınıfına ve damga JSON'larına imzasız güvenir; bütünlük tasarım gereği hash ile değil yazma yasağıyla sağlanır. Bu Görev, `Write`/`Edit` ile `.harness/state/**` yazımını (`HOOK-HARNESS-WRITE`) ve `git -c core.hooksPath=`/`GIT_CONFIG_*` ile `reference-transaction` atlatmasını `deny` eden vektörleri içermek zorundadır (`track.json` sınıf değişimi ve `full_project` bütçe şişirmesi dahil).
- **Doğrulama & Commit:** Damgalı/damgasız/bütçe-aşan merge, ref-hareketi, *verdict shopping* ve ikinci geçiş vektörleri yeşil; commit: `feat(faz-1): implement command guard, protected ref locks and gated pr creation`.

### Görev 3: Claude Code Kanca Adaptörleri ve Model/Efor Kilidi
- **Kapsam:** `SessionStart` (kapsam, `reference-transaction` kurulumu, Web-UI merge kapanışı, bayat `phase-brief.md` yenilemesi, `<= 120` token bağlam), `PreToolUse` `Read|Write|Edit` (`secrets.env` okuma dahil `deny`, `.harness/*` yazım `deny`, `HARNESS_EVOLVED` `sha256` kilidi, `main` üretim yazımı `deny`, JIT `additionalContext`), `Bash` (Görev 2), `Agent|Workflow` (v1 model/efor tablosu, `[TIER: ...]` okuma, izinsiz `model:` reddi), `PostToolUse` (`pr-create-intent → pr-audit-pending`, kapanış, çıktı sıkıştırma), `Stop` (`pr-audit-pending` için en fazla 2 kez `block`).
- **Doğrulama & Faz 1 PR'ı:** Tüm `tests/test_security_and_hooks.py` yeşil; commit: `feat(faz-1): implement claude code hook adapters and subagent routing lock`; Bootstrap Kapısı; `faz-1-hooks-security → release/v2` PR'ı.

---

## Faz 2: Çapraz Aile İnceleme Motoru, `jev` Başlatıcısı ve Operasyonel Kalkanlar

```json
{
  "phase": 2,
  "slug": "review-mcp-ops",
  "dependsOn": [0],
  "parallelWith": [1, 3, 4],
  "maxNewFiles": 4,
  "maxNetLoc": 3000,
  "modifyFiles": [],
  "createFiles": [
    "scripts/run-jev-mcp.py",
    "scripts/harness_lib/review.py",
    "scripts/harness_lib/ops.py",
    "tests/test_review_mcp_and_ops.py"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `scripts/run-jev-mcp.py` | `.mcp.json` (`$HOME/.config/typesafe/run-jev-mcp.sh`) | `.mcp.json`'ın doğrudan başlattığı uzun ömürlü stdio köprüsü; ayrı süreç giriş noktası olmak zorunda | ~250 |
| `scripts/harness_lib/review.py` | `stamp-gate/05-review-clear.sh`, `harness_core_parts/28,29`, AGY `review.py` | `review-context-pack.md`, `SECRET_REDACT_RE`, tür bazlı `maxReviewRounds`/`providersLocked`, `agy_cli → openrouter` zinciri | ~1.000 |
| `scripts/harness_lib/ops.py` | `scripts/run-quiet.sh`, `scripts/mobile-logs.sh`, `harness_core_parts/35` | `quiet`, `pre-pr-run`, `mobile-logs`, `retro`, `lessons-suggest` operasyonel dilimi | ~520 |
| `tests/test_review_mcp_and_ops.py` | `tests/test-agy-review-invocation.sh`, `test-pre-pr-post-pass-drift.sh`, `test-utilities.sh` | Şema bayt bütçesi, maskeleme, tur kilitleri ve `pre-pr-run` hattı testleri | ~680 |

### Görev 1: Proje Kapsamlı `jev` Başlatıcısı ve Şema Sıkıştırıcısı
- **Kapsam:** `secrets.env`'den `TYPESAFE_API_KEY`, ebeveyn ortamı izin listesi, `NPM_CONFIG_CACHE` proje içi, `tools/list <= 3.500` bayt (`jev_models` ve `outputSchema` düşer).
- **Doğrulama & Commit:** Sahte MCP alt süreciyle bayt bütçesi ve şeffaf `tools/call`; commit: `feat(faz-2): add project-scoped jev launcher with tools/list compression`.

### Görev 2: İnceleme Paketi, Tur/Sağlayıcı Kilidi ve `agy_cli → openrouter` Zinciri
- **Kapsam:** SPEC §4.1–4.3; `agy_cli` v1 `agy -p` çağrısının salt-okunur bayraklarıyla; fail-closed tur/çıktı tavanı (`VERDICT_JSON` yoksa `insufficient_evidence`, tur yakılmaz); tümü kapalıysa `exit 42`, son turda `FAIL` → `exit 43`; `PASS` sonrası sayaç arşivlenir.
- **Doğrulama & Commit:** Kilit, *verdict shopping*, maskeleme, silme-hunk koruması ve `1/2/3` tur testleri; commit: `feat(faz-2): implement review context pack and locked cross-family provider chain`.

### Görev 3: `quiet`, `mobile-logs` ve `pre-pr-run` Hattı
- **Kapsam:** `quiet` (`.harness/logs/last.log`, bayt tavanlı hata dilimi, fitness `rule_hit`), `mobile-logs` (proje dışına yazmadan), `retro`/`lessons-suggest`, `pre-pr-run` (`quick_fix` muafiyeti → `review --kind pre-pr --auto-stamp` → `mutation --auto-stamp` → `verify-pr-stamps`).
- **Doğrulama & Faz 2 PR'ı:** Tüm `tests/test_review_mcp_and_ops.py` yeşil; commit: `feat(faz-2): add quiet shield, mobile logs and pre-pr-run pipeline`; Bootstrap Kapısı; `faz-2-review-mcp-ops → release/v2` PR'ı.

---

## Faz 3: 7 Dilli Artımlı Mutasyon, Proje Doktoru ve Post-Merge `evolve`

```json
{
  "phase": 3,
  "slug": "mutation-doctor-evolve",
  "dependsOn": [0],
  "parallelWith": [1, 2, 4],
  "maxNewFiles": 7,
  "maxNetLoc": 3600,
  "modifyFiles": [],
  "createFiles": [
    "scripts/harness_lib/mutation/profiles.json",
    "scripts/harness_lib/mutation/discover.py",
    "scripts/harness_lib/mutation/parsers.py",
    "scripts/harness_lib/mutation/__init__.py",
    "scripts/harness_lib/doctor.py",
    "scripts/harness_lib/evolve.py",
    "tests/test_mutation_doctor_evolve.py"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `scripts/harness_lib/mutation/profiles.json` | `scripts/lib/mutation/profiles/*.json` (7 dosya) | 7 mikro-JSON tek bildirimsel dosyada birleşir (6 dosya tasarrufu) | ~240 |
| `scripts/harness_lib/mutation/discover.py` | `scripts/lib/mutation/{detect,groups,drift}.py` | Dil/grup keşfi ve `full/incremental/carried` sapma sınıflandırıcısı tek dilimde | ~500 |
| `scripts/harness_lib/mutation/parsers.py` | `scripts/lib/mutation/parsers.py` | 7 araç çıktı ayrıştırıcısı ve ağırlıklı skor; v1 fikstürleri korunur | ~400 |
| `scripts/harness_lib/mutation/__init__.py` | `scripts/lib/mutation/run.py`, `harness_core_parts/34` | `cmd_mutation` orkestratörü (`.slnx`, sıralı `dotnet-stryker` grupları, `--dry-run` korunur) | ~450 |
| `scripts/harness_lib/doctor.py` | `scripts/harness-doctor.sh`, `harness_core_parts/31,32` | Proje kapsamı, `reference-transaction`, en-az-1 sağlayıcı, 4 bileşenli `fixed_context_budget`, `--fix` | ~360 |
| `scripts/harness_lib/evolve.py` | `harness_core_parts/35`, AGY `evolve.py` | Yaşam döngüsü kapanışı, boyut mandalı, kök `AGENTS.md` `AGR-<NNN>` ekleme-çıkarma, `--rollback` | ~680 |
| `tests/test_mutation_doctor_evolve.py` | `tests/test-mutation-*.sh`, `test-retro-and-lessons.sh`, `tests/fixtures/mutation/*` | Hermetik 7 dil + `doctor`/`evolve` kapı testleri | ~700 |

### Görev 1: 7 Dilli Artımlı Mutasyon Motoru
- **Kapsam:** v1 mutasyon motorunun (sıralı gruplar, ağırlıklı birleştirme, önemsiz proje atlama, Pre-PR sonrası artımlı yeniden onay) AGY `schemaVersion: 2` biçimine taşınması; `tests/fixtures/mutation/*` korunur.
- **Doğrulama & Commit:** 7 dil ve `full/incremental/carried` testleri; commit: `feat(faz-3): port incremental mutation engine with consolidated profiles`.

### Görev 2: Proje Doktoru ve Kök `AGENTS.md` Üretici
- **Kapsam:** SPEC §4.3 ve §8: `project_scope`, `reference_transaction` (`FAIL`), `review_providers` (en az 1), `fixed_context_budget` (`rules/AGENTS.md` + keşfedilen `AGENTS.md`/`CLAUDE.md` + sıkıştırılmış MCP şeması + `SKILL.md` açıklamaları; `> 8k` `WARN`, `> 20k` `FAIL`), sha256 bütünlük `WARN`'ları, `--fix --only gitignore|config|agents-md`.
- **Doğrulama & Commit:** `FAIL/WARN/OK` senaryoları; commit: `feat(faz-3): implement project doctor with root AGENTS.md bootstrap and budget gates`.

### Görev 3: Post-Merge Telemetri ve `evolve`
- **Kapsam:** SPEC §8.2: çift merge tetikleyicisi, boyut mandalı, `AGR-<NNN>` ekleme-çıkarma (`staleRuleWindowMerges = 6`), `harness/evolve-<id>` temiz dalı, dokunulmaz güvenlik tabanı, `--rollback`.
- **Doğrulama & Faz 3 PR'ı:** Tüm test paketi yeşil; commit: `feat(faz-3): implement post-merge evolve with rule_hit driven AGENTS.md evolution`; Bootstrap Kapısı; `faz-3-mutation-doctor-evolve → release/v2` PR'ı.

---

## Faz 4: Özlü Anayasa, JIT Platform Kontratları, Denetçi Ajanlar ve Skill Konsolidasyonu

```json
{
  "phase": 4,
  "slug": "rules-agents-skills",
  "dependsOn": [0],
  "parallelWith": [1, 2, 3],
  "maxNewFiles": 4,
  "maxNetLoc": 2000,
  "modifyFiles": [
    "rules/AGENTS.md",
    "agents/canon-auditor.md",
    "agents/security-reviewer.md",
    "agents/pr-auditor.md",
    "skills/harness-orchestrator/SKILL.md",
    "skills/pre-pr-readiness/SKILL.md",
    "skills/pre-pr-readiness/templates/walkthrough-template.md",
    "skills/review-pr/SKILL.md",
    "skills/domain-canon/SKILL.md",
    "skills/entropy-sweep/SKILL.md",
    "skills/mobile-diagnostics/SKILL.md",
    "skills/revenuecat-integration/SKILL.md",
    "README.md",
    "tests/test-plugin-bundle.sh",
    "tests/test-rules-and-agents.sh",
    "tests/test-retro-and-lessons.sh",
    "tests/test-mutation-incremental.sh",
    "tests/test-utilities.sh"
  ],
  "createFiles": [
    "skills/spec-governance/SKILL.md",
    "skills/spec-governance/references/platform-contracts.md",
    "skills/harness-ops/SKILL.md",
    "skills/domain-canon/templates/canon-templates.md"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `skills/spec-governance/SKILL.md` | `skills/dependency-versions/SKILL.md`, `skills/architecture-tradeoffs/SKILL.md` | İki skill + plan/Faz yönetişimi tek skill'de birleşir; eski ikisi silinir | ~80 |
| `skills/spec-governance/references/platform-contracts.md` | `rules/{android-kotlin,ios-swift,angular-typescript,dotnet-clean-arch}.md` | 4 platform kuralı `JIT_START/END` bloklarıyla tek referansta; her tur bağlam vergisinden çıkar | ~330 |
| `skills/harness-ops/SKILL.md` | `skills/harness-doctor/SKILL.md`, `skills/harness-retro/SKILL.md` | `doctor` + `retro` + `evolve` tek operasyon skill'inde birleşir; eski ikisi silinir | ~65 |
| `skills/domain-canon/templates/canon-templates.md` | `skills/domain-canon/templates/{glossary,flows,lessons}-template.md` | Üç şablon tek dosyada (2 dosya tasarrufu); eski üçü silinir | ~125 |

### Görev 1: Özlü Anayasa ve JIT Platform Kontratları
- **Kapsam:** `rules/AGENTS.md` `<= 3.072` bayt (AGY anayasası + CC araç adları); 4 platform kuralı `platform-contracts.md` içine `JIT_START/END` blokları + Görev-1 fitness test şablonları olarak; eski `rules/*.md` platform dosyaları silinir.
- **Doğrulama & Commit:** `validate-plan --check-assets` (bayt sınırı, 4 JIT bloğu); commit: `feat(faz-4): author slim AGENTS.md constitution and consolidated JIT platform contracts`.

### Görev 2: Salt-Okunur Denetçi Ajanlar
- **Kapsam:** `pr-auditor` (hibrit / tam 7 boyut / `lite` `<= 6` tur, `clear-pr-audit --dimensions`), `canon-auditor`, `security-reviewer`; tek toplu `jev_ask`, `<= 8` dosyada `jev_triage` atlanır.
- **Doğrulama & Commit:** Frontmatter ve yazma yetkisi olmadığı doğrulanır; commit: `feat(faz-4): align auditor subagents with batched jev_ask and hybrid profiles`.

### Görev 3: Skill Konsolidasyonu ve README
- **Kapsam:** Orkestratör AGY'deki tek tören matrisine iner; `pre-pr-readiness` (`pre-pr-run`), `review-pr` (Faz PR / `pr-audit-pending` akışı); `spec-governance`, `harness-ops`, `canon-templates.md`; silinenler: `dependency-versions`, `architecture-tradeoffs`, `harness-doctor`, `harness-retro`, (K2) `playwright-e2e`, eski 3 kanon şablonu. Tüm `description` alanları `<= 140` karakter. README: Ne İşe Yarar / Çalışma Akışı / Kurulum.
- **Doğrulama & Faz 4 PR'ı:** `validate-plan --check-assets` yeşil; commit: `feat(faz-4): consolidate skills and rewrite README for v2`; Bootstrap Kapısı; `faz-4-rules-agents-skills → release/v2` PR'ı.

---

## Faz 5: Aktivasyon, v1 Sökümü, Uçtan Uca Test ve v2.0.0 Sürümü

```json
{
  "phase": 5,
  "slug": "activation-e2e",
  "dependsOn": [1, 2, 3, 4],
  "parallelWith": [],
  "maxNewFiles": 1,
  "maxNetLoc": 900,
  "modifyFiles": [
    "hooks/hooks.json",
    ".mcp.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".github/workflows/test.yml",
    "CHANGELOG.md",
    "scripts/harness_lib/hooks.py",
    "scripts/harness_lib/review.py",
    "scripts/harness_lib/doctor.py",
    "scripts/harness_lib/ops.py"
  ],
  "createFiles": [
    "tests/test_e2e_self_hosting.py"
  ]
}
```

| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |
| :--- | :--- | :--- | :-: |
| `tests/test_e2e_self_hosting.py` | `tests/test_{core,security,review,mutation}*.py` | Faz 1..4 birleştikten sonra tüm alt sistemleri gerçek PR yaşam döngüsünde birlikte sertifikalayan entegrasyon paketi | ~520 |

### Görev 1: Aktivasyon ve v1 Sökümü
- **Kapsam:** `hooks/hooks.json` her olay için `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" hook <olay>`; `.mcp.json` `run-jev-mcp.py`'ye, `graphify` girdisi çıkar; silinenler: `sidecars/`, `scripts/hooks/`, `scripts/lib/`, `scripts/*.sh`, v1 `tests/*.sh`; CI'dan bash suite ve `shellcheck` çıkar.
- **Doğrulama & Commit:** unittest yeşil, `doctor` `OK`; commit: `feat(faz-5): activate v2 engine and remove v1 bash/daemon tree`.

### Görev 2: Uçtan Uca Yaşam Döngüsü Paketi
- **Kapsam:** Worktree içinde öz-geliştirme aktivasyonuyla: `doctor --fix --only agents-md` → `SessionStart` → JIT `additionalContext` → `autoQuiet` ikinci geçiş → `HARNESS_EVOLVED` kilidi → ref-hareketi engelleri → `maxReviewRounds` `1/2/3` → `providersLocked` → `pre-pr-run` → `gh pr create`/`--ff-only` (`pr-audit-pending`) → `Stop` kilidi → `clear-pr-audit --dimensions` → `evolve` ekleme-çıkarma + mandal + `--rollback`.
- **Doğrulama & Commit:** 5 test modülü birlikte yeşil; commit: `test(faz-5): add full lifecycle self-hosting integration suite`.

### Görev 3: Kabul Sertifikasyonu ve Sürüm PR'ı
- **Kapsam:** AGY SPEC §11'in CC uyarlaması: proje dışı yazma yok (`sys.addaudithook`), `tools/list <= 3.500` bayt, `rules/AGENTS.md <= 3.072` bayt, `fixed_context_budget < 8.000` token, `validate-plan` bu planı `OK` ile doğrular, üretim kodunda `nanoFileCount == 0`, toplam satır `<= 17.500`, `PreToolUse p95 <= 100 ms` (daemon'suz); CHANGELOG v1 → v2 geçiş notu, sürüm `2.0.0`.
- **Doğrulama & Faz 5 PR'ı:** Artık etkin olan kendi `pre-pr-run` kapısı yeşil; commit: `chore(release): v2.0.0`; `faz-5-activation-e2e → release/v2` PR'ı ve ardından `release/v2 → main` sürüm PR'ı; ikisi de `pr-auditor` → `clear-pr-audit` ile kapanır.
