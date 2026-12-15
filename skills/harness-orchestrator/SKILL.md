---
name: harness-orchestrator
description: "Ana orkestrasyon skill'i: kullanıcı talebini jev_classify ile sınıflandırır, superpowers akışlarını orantılı rotalara yönlendirir, worktree izolasyonunu, hibrit alt ajan model/efor atamasını ve PR kapılarını yönetir."
---

# Harness Orchestrator

Bu skill, `alps-cc-harness` eklentisinin **zorunlu ana giriş noktasıdır**. Her yeni kullanıcı talebinde, özellik isteğinde, hata ayıklama oturumunda veya refactoring sürecinde ilk olarak devreye girer.

`superpowers` geliştirme çerçevesini silmeden veya kopyalamadan sarmalar; sürecin boyutuna göre deterministik mühendislik kapıları uygular.

---

## 1. İlk Adım: `jev_classify` ile İş Boyutu Sınıflandırma

Kullanıcının ilk isteğini veya hedefini alarak `jev_classify` çağrısı yapın:

```json
{
  "classes": ["quick_fix", "bug_investigation", "small_change", "full_project", "pr_review", "entropy_sweep"],
  "query": "<Kullanıcının isteği>",
  "act_above": 0.80
}
```

> [!CRITICAL]
> **Sıfır Fallback Kuralı:** Eğer `TYPESAFE_API_KEY` tanımlı değilse veya `jev` MCP çağrısı başarısız olursa **asla varsayım yapmayın veya sessizce atlamayın**. Derhal durun ve geliştiriciye `"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh` komutunu çalıştırmasını söyleyin.

Eğer sınıflandırma güven skoru `< 0.80` ise en güvenli yol olan `full_project` (`superpowers:brainstorming`) rotasını seçin. Sınıflandırma **`quick_fix`** olduğunda gecikmeden `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh quick-fix` (veya `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh track --class quick_fix`) çalıştırarak dal muafiyetini (`track.json`) kaydedin.

---

## 2. Dört Orantılı Rota ve Aşama Matrisi

| Rota / Sınıf | Spec & Brainstorming | Uygulama Planı | Yürütme Modu | Zorunlu PR Kapıları |
| :--- | :--- | :--- | :--- | :--- |
| **`quick_fix` (Trivial)** | Atlanır | `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh quick-fix` (`track.json` + mikro `allowedFiles`) | TDD ile cerrahi düzeltme | Pre-PR & Walkthrough muaf; temiz `git status`, `.md` sözlük kontrolü ve otomatik **tek geçişli (`single-pass`) `pr-auditor`** |
| **`bug_investigation` (Bugfix)** | Atlanır (`systematic-debugging`) | Kök neden sonrası kısa plan | TDD ile düzeltme | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |
| **`small_change` (Standard)** | Atlanır (mimari trade-off yoksa) | Kısa Plan (`<= 5` görev) | SDD veya Inline TDD | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |
| **`full_project` (Architectural)** | Zorunlu (`brainstorming` + `ADR`) | Kapsamlı DDD Planı (`writing-plans`) | SDD (İzole Worktree) | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |

> [!IMPORTANT]
> **PR Sınır Kapıları:**
> - **`quick_fix` dalları (`track.json`):** Dosya/satır sınırı olmaksızın Pre-PR incelemesinden ve Walkthrough'tan muaftır (yalnızca temiz çalışma ağacı, `.md` sözlüğü ve otomatik **tek geçişli** Post-PR `pr-auditor` zorunludur; Spec/Plan veya `pre-pr-review.json` oluşmuş bir dalda sonradan `quick-fix` basmak `ask` gerektirir).
> - **Diğer tüm rotalar:** `pre-pr-readiness` sırasıyla `run-quiet.sh`, UI değiştiyse + `impeccable` kuruluysa koşullu `ui-pass.json`, birleşik 2 turlu `stamp-gate.sh review --kind pre-pr --auto-stamp` (`pr-review-pass.json` veya `exit 43` devre kesici), ardından en pahalı kapı olan mutation kapısı (`mutation.json`; kod değiştiyse artımlı, yalnızca test değiştiyse yeniden koşmadan geçerli), kod donması sonrası 2-Mermaid Walkthrough ve PR sonrası tek geçişli `pr-auditor` zorunludur. (`canon-auditor` ve `security-reviewer` artık yalnızca isteğe bağlı *on-demand* uzman alt ajanlardır.)

---

## 3. Çalışma Alanı ve Worktree İzolasyonu

Kodlama aşamasına geçmeden önce `main` dalında doğrudan kod yazımı `pre-edit-guard.sh` tarafından fiziksel olarak kilitlenmiştir:
1. `superpowers:using-git-worktrees` skill'ini çağırarak veya `git checkout -b feat/<konu>` ile izole bir dal açın.
2. Tasarım dokümanları (`docs/superpowers/specs/` ve `docs/canon/`) `main` üzerinde taslaklanabilir; ancak üretim koduna dokunmadan önce özellik dalına geçiş zorunludur.

---

## 4. Hibrit `jev` ve Ana Oturum Duyarlı Alt Ajan Yönlendirme

Claude Code `Agent` aracı ve `Workflow` betiklerindeki `agent({model: ...})` çağrıları yalnızca `inherit | haiku | sonnet | opus` modellerini kabul eder (`inherit` = ana oturumun aktif modeli). Harness'ın yasakladığı bir modeli `model` alanında taşıyan `Agent` çağrısı ve bu dört değer dışında bir `model:` değeri içeren `Workflow` betiği reddedilir (`deny`).

Her dinamik `Agent` çağrısından önce, işin karmaşıklığına göre `stamp-gate.sh dispatch` çalıştırarak yönlendirme kararını kaydedin (`--role`, `Agent` çağrısının `description` alanıyla; `--type`, `subagent_type` alanıyla aynı olmalıdır):

```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh dispatch \
  --role "<Alt Ajan Rolü>" \
  --type "general-purpose" \
  --tier "trivial_lookup|bounded_execution|multi_module_integration|critical_architecture_or_audit" \
  [--effort "LOW|MEDIUM|HIGH|XHIGH|MAX"]
```

Claude Code yerleşik ajan tipleri (`general-purpose`, `Explore`, `Plan`) de bu kayda tabidir. Eklenti ajanları `alps-cc-harness:<ajan>` adıyla (ör. `alps-cc-harness:canon-auditor`) hem `--type` hem `subagent_type` olarak verilir.

Ana oturum modeli `SessionStart` sırasında `.harness/state/` altındaki oturum durum dosyasına yazılır; ana oturum eforu canlı `PreToolUse` girdisinden okunur. Ana Oturum Duyarlı Model Eşlemesi:

| Katman (varsayılan efor) | `opus` / `custom` | `sonnet` | `opusplan` | `haiku` / `unset` |
|---|---|---|---|---|
| `trivial_lookup` (`LOW`) | `haiku` | `haiku` | `haiku` | `haiku` |
| `bounded_execution` (`MEDIUM`) | `opus` | `inherit` | `inherit` | `sonnet` |
| `multi_module_integration` (`HIGH`, on-demand `canon-auditor` tabanı) | `inherit` | `opus` | `opus` | `opus` |
| `critical_architecture_or_audit` (`MAX`, on-demand `security-reviewer`; `pr-auditor` modelini bu katmandan alır, eforu varsayılan `HIGH`'tır) | `inherit` | `opus` | `opus` | `opus` |

- Düşük eforlu (`low`) `opus` oturumu `sonnet` sütununu kullanır.
- `pr-auditor` varsayılan eforu `HIGH`'tır; ana oturum eforu `xhigh` veya `max` ise (ya da dispatch kaydı `XHIGH`/`MAX` ise) efor buna yükselir.

- **Yönlendirme profili (`HARNESS_ROUTING_PROFILE`, `quality` | `economy`; ortam değişkeni veya projenin `.claude/settings.json` `env` alanı; varsayılan `quality`):** `quality` yukarıdaki tablodur. `economy` yalnızca tek hücreyi değiştirir: ana oturum `opus`/`fable`/`custom` iken `bounded_execution` → `sonnet`. Diğer tüm hücreler, `multi_module_integration`, `critical_architecture_or_audit`, sabit ajanlar (`pr-auditor`, `security-reviewer`), `canon-auditor` tabanı ve efor kilidi aynen kalır. Geçersiz değerde `dispatch`/`select-model` 1 koduyla çıkar; guard `quality`'ye düşüp uyarıyı bildirir. Uygulanan profil dispatch kaydında (`routingProfile`), guard çıktısının `permissionDecisionReason` alanında ve `.harness/metrics.jsonl` içinde görünür.

`pre-subagent-guard.sh` (`Agent|Workflow`), `Agent` çağrılarında ana oturum modelini ve dispatch kaydını okuyup (`consumed: true`) `updatedInput` ile `model` (`inherit` ise `model` alanı kaldırılır), `effort` ve `[EFFORT_PROFILE: ...]` başlığını kilitler.

---

## 5. Sessiz Komut Çalıştırma (`run-quiet.sh`)

Context çürümesini önlemek için tüm derleme, test ve statik analiz komutlarını `scripts/run-quiet.sh` üzerinden yürütün:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/run-quiet.sh <etiket> -- <komut...>
```
Başarılı komutlar tek satır özet döner (`✅ PASS [...]`); ham çıktılar `.harness/logs/last.log` dosyasında saklanır.

---

## 6. Kapsam Kilidi ve V2 Otoparkı (`docs/parking-lot.md`)

Harness'ın ürettiği dosyalar (`docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md`, `.harness/`) yalnızca yerelde tutulur; hiçbir adımda `git add` veya commit edilmez.

Görev yürütülürken plan dışı dosyalarda düzenleme (*drive-by refactoring*) yapmayın. Görevle doğrudan ilgisi olmayan bir eksiklik veya teknik borç fark ederseniz:
1. Koda dokunmayın.
2. Maddeyi tek satır olarak `docs/parking-lot.md` dosyasına kaydedin.
3. Mevcut görevin kapsamına sadık kalın.

---

## 7. Yaşam Döngüsü Tamamlama ve Koşullu UI Tasarım Kapısı (`impeccable`)

UI/Frontend içeren `small_change` veya `full_project` görevlerinde `impeccable` kurulu ise:
- **Araç Görev Ayrımı:** Görsel tasarım yönlendirme (`shape`, `bolder`, `polish`), UX eleştirisi (`critique`) ve statik AI-slop tespiti (`detect`) için `impeccable` kullanın; sıfır-konsol/5xx hatası, fonksiyonel E2E ve LCP/ağ incelemeleri için `playwright-e2e` (`playwright` ve `chrome-devtools-mcp` plugin'leri) kullanın.
- **Güvenli Ortam:** `impeccable` komutlarını ve `/impeccable live` oturumlarını her zaman `DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=chat` (veya `off`) ile çalıştırın; `.impeccable/` dizini ve kök `PRODUCT.md`/`DESIGN.md` dosyaları `main` kilidine takılmadan taslaklanabilir.
- **Saf Backend İzolasyonu:** Backend/CLI görevlerinde `impeccable` tamamen pasiftir ve `ui-pass.json` üretilmez.

Uygulama tamamlandığında:
1. `pre-pr-readiness` skill'ini çağırın: (0) `track.json == "quick_fix"` muafiyetini kontrol edin; (1) `run-quiet.sh` testleri (TDD yeşil; + e2e/mobil); (2) UI değiştiyse + `impeccable` kuruluysa `stamp-gate.sh ui` (`ui-pass.json`); (3) birleşik 2 turlu `stamp-gate.sh review --kind pre-pr --auto-stamp` (`pr-review-pass.json` veya 2. tur sonunda `exit 43` devre kesici; PASS sonrası yalnızca test değişirse onay geçerli kalır, üretim kodu değişirse regresyon modu); (4) **mutation kapısı** `stamp-gate.sh mutation --auto-stamp` (`mutation.json`; Pre-PR onayı yokken uyarır ama engellemez; kod değiştiyse **artımlı** — yalnızca değişen üretim dosyaları, test-only değişiklikte araç hiç çalışmaz; `--full` ile tam koşu; 2. `FAIL` veya 3 hata → `exit 43`); (5) `stamp-gate.sh retro` (yalnızca öneri); (6) kod donması sonrası `docs/parking-lot.md` temizliği + `docs/walkthroughs/*.md` üretimi (yalnızca yerelde; harness çıktıları git'e eklenmez ve commit edilmez); (7) `stamp-gate.sh verify-pr-stamps`.
   - **Mutation LLM-Fallback (`ask`) ve Tek-HTML (`index.html`) Akışı:** Mutasyon aracı kurulu değilse `stamp-gate.sh mutation` `needs_llm` döner (exit `0`, damga yok). Ajan değişen kaynaklarda 5–10 hedefli mutant üretir (koşulları çevir, sınırları değiştir, çağrıları sil), her biri için ilgili testleri çalıştırır, sonucu JSON rapora yazar ve `stamp-gate.sh mutation --auto-stamp --llm-report <dosya>` ile içeri alır (`mode: llm`); kendi kendine beyan edilen `--llm-report` bayrağı `pre-command-guard.sh` üzerinde güvenlik gereği her zaman **`ask` kullanıcı onayına** bağlıdır. Tüm üretim JS kodunun satır içi `<script>` olarak tek bir `index.html` içinde yaşadığı projelerde `SRC_EXT` `.html` içermediğinden `mutation.json` doğrudan `status: "skipped"` (`no changed source files`) damgalanır; bu tür tek-HTML teslimatlarında gerçek mutasyon güvencesi için `os.tmpdir()` üzerinde geçici kopya mutasyonları koşturan otomatik bir fitness testi (`tests/mutation-fitness.test.*`) eklenmesi önerilen desendir. Telemetri `.harness/metrics.jsonl`'a yazılır; `stamp-gate.sh lessons-suggest` yalnızca **önerilen** `lessons.md` satırlarını stdout'a basar (insan onayı olmadan yazılmaz).
2. `gh pr create` komutunu çalıştırın.
3. `stop-gate.sh` devreye girdiğinde **tek geçişli (`single-pass`)** `review-pr` (`pr-auditor` + `clear-pr-audit`) denetimini tamamlayın (`CHANGES_REQUESTED` varsa en fazla 1 düzeltme commit + `git push`; yeniden denetim döngüsüne girmeyin).

---

## 8. İki Fazlı `opusplan` (`Planner ↔ Executor`) ve `Workflow` Modu

- **İki Fazlı `opusplan` oturumu (plan modunda Opus Planner ↔ yürütmede Sonnet Executor):**
  1. **Planner Fazı (Salt-Okunur):** `jev_classify`, kod tabanı keşfi, `jev_check` (`ADR`), `context7` doküman sorguları ve `AskUserQuestion` kararlarını tamamlayıp `Re-plan if:` tetikleyicileriyle `ExitPlanMode` üzerinden yürütmeye devredin.
  2. **Executor Fazı:** İzole `feat/*` dalı/worktree açıp Spec/Plan/kod yazın, `stamp-gate.sh` ve `run-quiet.sh` doğrulamalarını çalıştırın; başarısız doğrulama veya plan dışı karar gereksiniminde `EnterPlanMode` ile Planner'a dönün.
- **`Workflow` Koruması:** `hooks/hooks.json` (`Agent|Workflow`) `Workflow` betiklerindeki `model:` değerlerini metin taramasıyla denetler; `inherit | haiku | sonnet | opus` dışındaki bir değer görülürse çağrı reddedilir.

---

## 9. Harici Spec/Plan ve Birleşik Pre-PR İncelemesi (`agy -p`, 2 Tur Devre Kesici, OpenRouter Fallback)

Spec/Plan onayı öncesi ve PR öncesi birleşik denetimler birincil olarak `agy -p` ile Gemini modelleri üzerinden yürütülür (inceleme, kodu yazan model ailesinden farklı bir aileyle yapılır):

```bash
# 1. Spec / Plan İncelemesi (HARNESS_AGY_MODEL_SPEC_PLAN, varsayılan gemini-4-neon-medium/medium — maks. 2 tur full->regression, kayıt: spec-plan-review.json)
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind spec-plan --target "docs/superpowers/specs/<spec>.md" --target "docs/superpowers/plans/<plan>.md"

# 2. Birleşik Pre-PR İncelemesi (HARNESS_AGY_MODEL_PRE_PR, varsayılan gemini-4-neon-medium/medium — maks. 2 tur, temizse pr-review-pass.json damgalar)
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind pre-pr --plan "docs/superpowers/plans/<plan>.md" --allow-file "src/..." --auto-stamp
```

### `exit 42` (`agy` Erişilemez) Durumunda OpenRouter Fallback Protokolü
1. `agy` CLI kurulu değilse veya hata/zaman aşımı verirse komut **sessiz fallback yapmaz**; `reason` ve `fallback` içeren JSON dönüp `exit 42` ile çıkar (tur hakkı yakmaz).
2. Ana ajan `reason` değerini kullanıcıya bildirir ve `AskUserQuestion` ile aynı incelemenin OpenRouter üzerinden sürdürülüp sürdürülmeyeceğini sorar (zamanlayıcı kurulmaz):
   - **Evet:** Aynı komutu `--provider openrouter` ekleyerek yeniden çalıştırın (ör. `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind pre-pr --provider openrouter --auto-stamp`; TDD için `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind tdd --provider openrouter --auto-stamp`). Sağlayıcı sırası projenin `.claude/settings.json` `env` alanındaki `HARNESS_REVIEW_PROVIDER_ORDER` ile belirlenir (varsayılan `agy,openrouter`); JSON'daki `fallback` alanı sıradaki sağlayıcıyı verir, `--provider` değeri olarak onu kullanın. OpenRouter modeli `HARNESS_OPENROUTER_MODEL_<KIND>` > `HARNESS_OPENROUTER_MODEL` > varsayılan `meta/muse-ember-1.1:free` sırasıyla çözülür; `.claude/settings.local.json` `env` alanındaki (veya kabuk ortamındaki) `OPENROUTER_API_KEY` eksikse `exit 42` ile adı belirtilerek bildirilir.
   - **Hayır:** DURUN ve durumu kullanıcıya raporlayın.

### 2 Turlu Devre Kesici (`exit 43`) ve `ask` Koruması
- **1. Tur (`full`):** Canon, Clean Architecture, 7-Yüzey Güvenlik ve (kod değiştiyse) TDD davranışsal kapsamını tek geçişte denetler. `FAIL` dönerse tüm bulguları **tek toplu düzeltme (batch fix)** commit'inde giderin.
- **2. Tur (`regression`):** Hem `pre-pr` hem de aynı hedeflerdeki `spec-plan` incelemesinde yalnızca 1. tur bulgularının kapanışını ve revizyon/düzeltme farkındaki regresyonları denetler (`--allow-file` listeleri birleştirilir; yeni spekülatif istek üretilmez). Hâlâ `FAIL` dönerse (veya `pre-pr` üzerinde ardışık `>= 3` hata oluşursa) **`exit 43`** döner — otomatik döngüyü derhal durdurup açık bulguları kullanıcı/orkestratör kararına bırakın.
- Manuel `pr-review --verdict PASS`, `--reset-rounds`, `--circuit-breaker-override`, `mutation --llm-report` ve korunmuş durum dosyası silme komutları `pre-command-guard.sh` üzerinde `ask` (kullanıcı onayı) kuralına bağlıdır.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
|---|---|
| **Harness / Orkestratör** | Görevleri sınıflandırma, planlama, TDD, doğrulama, mutasyon ve inceleme kapılarından sırayla geçiren kural ve otomasyon katmanı. |
| **TDD (Test-Driven Development)** | Önce başarısız olan testi yazıp ardından testi geçecek en küçük kodu üretme disiplini. |
| **Mutasyon Kapısı (Mutation Gate)** | Değişen kaynak dosyalarda yapay hata (mutant) enjekte ederek testlerin hata yakalama gücünü (varsayılan eşik `>= 70%`) ölçen kapı. |
| **Pre-PR İnceleme** | PR açılmadan önce harici bir sağlayıcıya (`agy -p` Gemini; onayla OpenRouter) diff gönderip yapısal bulgu (`Critical`/`Important`) toplayan ön inceleme kapısı. |
| **Devre Kesici (Circuit Breaker)** | Ardışık başarısız inceleme/mutasyon turlarında veya hata tekrarlarında sonsuz döngüyü durduran (`exit 43`) güvenlik kilidi. |
| **Damga (Stamp) / `codeTreeSha`** | Bir kapının geçildiğini kanıtlayan ve mevcut commit ağacının kod karmasına bağlanan `.harness/state/<dal>/` altındaki JSON dosyası. |
| **Walkthrough** | Yapılan değişiklikleri, doğrulama çıktılarını ve kalan riskleri belgeleyen kapanış raporu. |
