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
> **Sıfır Fallback Kuralı:** Eğer `TYPESAFE_API_KEY` tanımlı değilse veya `jev` MCP çağrısı başarısız olursa **asla varsayım yapmayın veya sessizce atlamayın**. Derhal durun ve geliştiriciye `./scripts/harness-doctor.sh` komutunu çalıştırmasını söyleyin.

Eğer sınıflandırma güven skoru `< 0.80` ise en güvenli yol olan `full_project` (`superpowers:brainstorming`) rotasını seçin. Sınıflandırma **`quick_fix`** olduğunda gecikmeden `./scripts/stamp-gate.sh quick-fix` (veya `./scripts/stamp-gate.sh track --class quick_fix`) çalıştırarak dal muafiyetini (`track.json`) kaydedin.

---

## 2. Dört Orantılı Rota ve Aşama Matrisi

| Rota / Sınıf | Spec & Brainstorming | Uygulama Planı | Yürütme Modu | Zorunlu PR Kapıları |
| :--- | :--- | :--- | :--- | :--- |
| **`quick_fix` (Trivial)** | Atlanır | `./scripts/stamp-gate.sh quick-fix` (`track.json` + mikro `allowedFiles`) | TDD ile cerrahi düzeltme | Pre-PR & Walkthrough muaf; temiz `git status`, `.md` sözlük kontrolü ve otomatik **tek geçişli (`single-pass`) `pr-auditor`** |
| **`bug_investigation` (Bugfix)** | Atlanır (`systematic-debugging`) | Kök neden sonrası kısa plan | TDD ile düzeltme | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |
| **`small_change` (Standard)** | Atlanır (mimari trade-off yoksa) | Kısa Plan (`<= 5` görev) | SDD veya Inline TDD | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |
| **`full_project` (Architectural)** | Zorunlu (`brainstorming` + `ADR`) | Kapsamlı DDD Planı (`writing-plans`) | SDD (İzole Worktree) | Koşullu `ui-pass.json`, 2 turlu `pr-review-pass.json`, kod donması sonrası Walkthrough, tek geçişli `pr-auditor` |

> [!IMPORTANT]
> **PR Sınır Kapıları:**
> - **`quick_fix` dalları (`track.json`):** Dosya/satır sınırı olmaksızın Pre-PR incelemesinden ve Walkthrough'tan muaftır (yalnızca temiz çalışma ağacı, `.md` sözlüğü ve otomatik **tek geçişli** Post-PR `pr-auditor` zorunludur; Spec/Plan veya `pre-pr-review.json` oluşmuş bir dalda sonradan `quick-fix` basmak `force_ask` gerektirir).
> - **Diğer tüm rotalar:** `pre-pr-readiness` sırasıyla `run-quiet.sh`, mutation kapısı (`mutation.json`), UI değiştiyse + `impeccable` kuruluysa koşullu `ui-pass.json`, birleşik 2 turlu `stamp-gate.sh review --kind pre-pr --auto-stamp` (`pr-review-pass.json` veya `exit 43` devre kesici), kod donması sonrası 2-Mermaid Walkthrough ve PR sonrası tek geçişli `pr-auditor` zorunludur. (`canon-auditor` ve `security-reviewer` artık yalnızca isteğe bağlı *on-demand* uzman alt ajanlardır.)

---

## 3. Çalışma Alanı ve Worktree İzolasyonu

Kodlama aşamasına geçmeden önce `main` dalında doğrudan kod yazımı `pre-edit-guard.sh` tarafından fiziksel olarak kilitlenmiştir:
1. `superpowers:using-git-worktrees` skill'ini çağırarak veya `git checkout -b feat/<konu>` ile izole bir dal açın.
2. Tasarım dokümanları (`docs/superpowers/specs/` ve `docs/canon/`) `main` üzerinde taslaklanabilir; ancak üretim koduna dokunmadan önce özellik dalına geçiş zorunludur.

---

## 4. Hibrit `jev` ve Gemini 4 / `Orchestrator` Duyarlı Alt Ajan Yönlendirme

Antigravity'nin `invoke_subagent` ve `run_workflow` (`agent(model=...)`) araçları yalnızca `inherit | flash_lite | flash | pro` katmanlarını kabul eder (`pro` = frontier Gemini 4 katmanı, `flash` = hızlı yürütme katmanı, `inherit` = ana oturumun aktif modeli). **Not:** `Gemini 4 Argon`, `Gemini 3.8 Flash`, `GPT-OSS-120b` ve `Claude 4.6` modelleri **30 Kasım 2026**'da emekliye ayrılır (`SessionStart` uyarısı verilir).

Her dinamik `invoke_subagent` çağrısından önce, işin karmaşıklığına göre `stamp-gate.sh dispatch` çalıştırarak yönlendirme kararını kaydedin:

```bash
./scripts/stamp-gate.sh dispatch \
  --role "<Alt Ajan Rolü>" \
  --type "self" \
  --tier "trivial_lookup|bounded_execution|multi_module_integration|critical_architecture_or_audit" \
  [--effort "LOW|MEDIUM|HIGH|XHIGH|MAX"]
```

Ana Oturum (`HOOK_INPUT.modelName`) Duyarlı Katman Eşlemesi:
- **`trivial_lookup` (`LOW`):** Tüm ana oturumlarda `flash_lite`.
- **`bounded_execution` (`MEDIUM` / `XHIGH`):** `Orchestrator` (`Neon`/`Carbon`), **Gemini 4 Hydrogen**, `Claude Sonnet 5.5` ve `frontier_low` (`Neon/Carbon/Opus Low`) oturumlarında `inherit`; **Gemini 4 Neon**, **Gemini 4 Carbon**, `Claude Opus 5.5` ve `custom` oturumlarında `pro`; eski `3.8 Flash` ve `unset` oturumlarında `flash`.
- **`multi_module_integration` (`HIGH`, on-demand `canon-auditor` tabanı):** `Orchestrator`, **Gemini 4 Hydrogen**, `Claude Sonnet 5.5`, `frontier_low` ve `Flash` oturumlarında `pro` (yürütme turundaki Executor'ın miras alınmasını önler); `Neon` ve `Carbon` oturumlarında varsayılan `pro` (açık `Model: "inherit"` verilirse korunur); `Claude Opus 5.5` ve `custom` oturumlarında `inherit`.
- **`critical_architecture_or_audit` (`MAX`, `pr-auditor` ve on-demand `security-reviewer`):** `Neon`, `Carbon`, `Claude Opus 5.5` ve `custom` oturumlarında `inherit` (tekil frontier oturumlarda düşürülmez; `Neon/Hydrogen (Extra)` için `pr-auditor` varsayılan eforu `XHIGH` olur); **`Orchestrator`**, `Hydrogen`, `Claude Sonnet 5.5`, `frontier_low` ve `Flash` oturumlarında `pro` (Executor turundaki denetimler frontier `pro` katmanına kilitlenir).

`pre-subagent-guard.sh` (`invoke_subagent|swarm|run_workflow`) tüm `swarm` araç çağrılarını koşulsuz reddeder; `invoke_subagent` çağrılarında canlı `HOOK_INPUT.modelName` alanını ve dispatch kaydını okuyup (`consumed: true`) Antigravity `overwrite` ile model ve `[EFFORT_PROFILE: ...]` başlığını kilitler.

---

## 5. Sessiz Komut Çalıştırma (`run-quiet.sh`)

Context çürümesini önlemek için tüm derleme, test ve statik analiz komutlarını `scripts/run-quiet.sh` üzerinden yürütün:
```bash
./scripts/run-quiet.sh <etiket> -- <komut...>
```
Başarılı komutlar tek satır özet döner (`✅ PASS [...]`); ham çıktılar `.harness/logs/last.log` dosyasında saklanır.

---

## 6. Kapsam Kilidi ve V2 Otoparkı (`docs/parking-lot.md`)

Görev yürütülürken plan dışı dosyalarda düzenleme (*drive-by refactoring*) yapmayın. Görevle doğrudan ilgisi olmayan bir eksiklik veya teknik borç fark ederseniz:
1. Koda dokunmayın.
2. Maddeyi tek satır olarak `docs/parking-lot.md` dosyasına kaydedin.
3. Mevcut görevin kapsamına sadık kalın.

---

## 7. Yaşam Döngüsü Tamamlama ve Koşullu UI Tasarım Kapısı (`impeccable`)

UI/Frontend içeren `small_change` veya `full_project` görevlerinde `impeccable` kurulu ise:
- **Araç Görev Ayrımı:** Görsel tasarım yönlendirme (`shape`, `bolder`, `polish`), UX eleştirisi (`critique`) ve statik AI-slop tespiti (`detect`) için `impeccable` kullanın; sıfır-konsol/5xx hatası, fonksiyonel E2E ve LCP/ağ incelemeleri için `playwright-e2e` ve `chrome-devtools-plugin` kullanın.
- **Güvenli Ortam:** `impeccable` komutlarını ve `/impeccable live` oturumlarını her zaman `DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=chat` (veya `off`) ile çalıştırın; `.impeccable/` dizini ve kök `PRODUCT.md`/`DESIGN.md` dosyaları `main` kilidine takılmadan taslaklanabilir.
- **Saf Backend İzolasyonu:** Backend/CLI görevlerinde `impeccable` tamamen pasiftir ve `ui-pass.json` üretilmez.

Uygulama tamamlandığında:
1. `pre-pr-readiness` skill'ini çağırın: (0) `track.json == "quick_fix"` muafiyetini kontrol edin; (1) `run-quiet.sh` testleri (TDD yeşil) ve ardından **mutation kapısı** `stamp-gate.sh mutation --auto-stamp` (`mutation.json`; 2. `FAIL` veya 3 hata → `exit 43`); (2) UI değiştiyse + `impeccable` kuruluysa `stamp-gate.sh ui` (`ui-pass.json`); (3) birleşik 2 turlu `stamp-gate.sh review --kind pre-pr --auto-stamp` (`pr-review-pass.json` veya 2. tur sonunda `exit 43` devre kesici); (4) kod donması sonrası `docs/parking-lot.md` temizliği + `docs/walkthroughs/*.md` commit'i; (5) `stamp-gate.sh verify-pr-stamps`.
   - **Mutation LLM-Fallback (`force_ask`) ve Tek-HTML (`index.html`) Akışı:** Mutasyon aracı kurulu değilse `stamp-gate.sh mutation` `needs_llm` döner (exit `0`, damga yok). Ajan değişen kaynaklarda 5–10 hedefli mutant üretir (koşulları çevir, sınırları değiştir, çağrıları sil), her biri için ilgili testleri çalıştırır, sonucu JSON rapora yazar ve `stamp-gate.sh mutation --auto-stamp --llm-report <dosya>` ile içeri alır (`mode: llm`); kendi kendine beyan edilen `--llm-report` bayrağı `pre-command-guard.sh` üzerinde güvenlik gereği her zaman **`force_ask` kullanıcı onayına** bağlıdır. Tüm üretim JS kodunun satır içi `<script>` olarak tek bir `index.html` içinde yaşadığı projelerde `SRC_EXT` `.html` içermediğinden `mutation.json` doğrudan `status: "skipped"` (`no changed source files`) damgalanır; bu tür tek-HTML teslimatlarında gerçek mutasyon güvencesi için `os.tmpdir()` üzerinde geçici kopya mutasyonları koşturan otomatik bir fitness testi (`tests/mutation-fitness.test.*`) eklenmesi önerilen desendir. Telemetri `.harness/metrics.jsonl`'a yazılır; `stamp-gate.sh lessons-suggest` yalnızca **önerilen** `lessons.md` satırlarını stdout'a basar (insan onayı olmadan yazılmaz).
2. `gh pr create` komutunu çalıştırın.
3. `stop-gate.sh` devreye girdiğinde **tek geçişli (`single-pass`)** `review-pr` (`pr-auditor` + `clear-pr-audit`) denetimini tamamlayın (`CHANGES_REQUESTED` varsa en fazla 1 düzeltme commit + `git push`; yeniden denetim döngüsüne girmeyin).

---

## 8. Swarm Desteklenmez Politikası (Swarm Hard-Deny)

Bu harness'ın kurulu olduğu projelerde (`.harness-ignore` bulunmadığı sürece) `/swarm` ve tüm `swarm` araç çağrıları **fiziksel olarak desteklenmez ve yasaktır**:

1. **Fiziksel Engelleme (`hooks.json` & `SessionStart`):**
   - `pre-subagent-guard.sh` (`invoke_subagent|swarm|run_workflow`) gelen her `swarm` çağrısını (`add`, `title`, `status`, `models`, `model`, `kill`) istisnasız `decision: "deny"` ve şu tam mesajla reddeder:
     `"Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."`
   - `SessionStart`, kullanıcı mesajında `/swarm` tespit ettiğinde `[SWARM UNSUPPORTED]` uyarısını enjekte eder.
2. **Zorunlu Ajan Davranışı:**
   - Kullanıcı `/swarm` başlatsa veya çoklu Swarm işçisi istese bile kesinlikle `swarm` aracı çağırmayın, yukarıdaki standart Türkçe uyarıyı gösterin ve işi doğrudan Bölüm 1 (`jev_classify`) standart rotaları üzerinden (gerekirse sıradan `invoke_subagent` / `run_workflow` ile) yürütün.

---

## 9. İki Fazlı `Orchestrator` (`Planner ↔ Executor`) ve `run_workflow` Modu

- **İki Fazlı `Orchestrator` (`Neon`/`Carbon`/`Opus 5.5` Planner ↔ `Hydrogen`/`Sonnet 5.5` Executor):**
  1. **Planner Fazı (Salt-Okunur):** `jev_classify`, kod tabanı keşfi, `jev_check` (`ADR`), `context7` doküman sorguları ve `ask_question` kararlarını tamamlayıp `Re-plan if:` tetikleyicileriyle `exit_plan_mode` üzerinden yürütmeye devredin.
  2. **Executor Fazı:** İzole `feat/*` dalı/worktree açıp Spec/Plan/kod yazın, `stamp-gate.sh` ve `run-quiet.sh` doğrulamalarını çalıştırın; başarısız doğrulama veya plan dışı karar gereksiniminde `enter_plan_mode` ile Planner'a dönün.
- **`run_workflow` Koruması:** `hooks.json` (`invoke_subagent|swarm|run_workflow`) dinamik Python iş akışı betiklerinde doğrudan `subprocess`/`os.system` kabuk atlatmalarını, `pty`/`eval`/`exec` kaçışlarını, gömülü gizli anahtarları ve geçersiz statik `agent(model=...)` katmanlarını AST tabanlı analizle fiziksel olarak reddeder.

---

## 10. Claude Code CLI (`claude -p`) Spec/Plan & Birleşik Pre-PR İncelemesi (2 Tur Devre Kesici & 30 sn Fallback)

Spec/Plan onayı öncesi ve PR öncesi birleşik denetimler birincil olarak yerel salt-okunur `claude -p` (`--permission-mode plan --no-session-persistence --tools Read,Grep,Glob`) üzerinden yürütülür:

```bash
# 1. Spec / Plan İncelemesi (opus / medium — maks. 2 tur full->regression, kayıt: spec-plan-review.json)
./scripts/stamp-gate.sh review --kind spec-plan --target "docs/superpowers/specs/<spec>.md" --target "docs/superpowers/plans/<plan>.md"

# 2. Birleşik Pre-PR İncelemesi (opus / high — maks. 2 tur, temizse pr-review-pass.json damgalar)
./scripts/stamp-gate.sh review --kind pre-pr --plan "docs/superpowers/plans/<plan>.md" --allow-file "src/..." --auto-stamp
```

### `exit 42` (`claude_unavailable`) Durumunda 30 Saniyelik Fallback Protokolü
1. `claude` CLI kurulu değilse veya hata/zaman aşımı verirse komut **sessiz fallback yapmaz**; `reason` ve `fallbackChoices` içeren JSON dönüp `exit 42` ile çıkar (tur hakkı yakmaz).
2. Ana ajan, `reason` değerini kullanıcıya bildirerek Antigravity'deki **Claude** modelini mi yoksa **Gemini 4** modelini mi kullanacağını sorar ve **aynı turda** `schedule(DurationSeconds=30, TimerCondition="any")` kurar:
   - **Spec / Plan (`--kind spec-plan`):** `claude-opus-5-5-medium` | Gemini / 30 sn timeout → `gemini-4-carbon-high`
   - **Birleşik Pre-PR (`--kind pre-pr`):** `claude-opus-5-5-high` | Gemini / 30 sn timeout → `gemini-4-carbon-high`

### 2 Turlu Devre Kesici (`exit 43`) ve `force_ask` Koruması
- **1. Tur (`full`):** Canon, Clean Architecture, 7-Yüzey Güvenlik ve (kod değiştiyse) TDD davranışsal kapsamını tek geçişte denetler. `FAIL` dönerse tüm bulguları **tek toplu düzeltme (batch fix)** commit'inde giderin.
- **2. Tur (`regression`):** Hem `pre-pr` hem de aynı hedeflerdeki `spec-plan` incelemesinde yalnızca 1. tur bulgularının kapanışını ve revizyon/düzeltme farkındaki regresyonları denetler (`--allow-file` listeleri birleştirilir; yeni spekülatif istek üretilmez). Hâlâ `FAIL` dönerse (veya `pre-pr` üzerinde ardışık `>= 3` hata oluşursa) **`exit 43`** döner — otomatik döngüyü derhal durdurup açık bulguları kullanıcı/orkestratör kararına bırakın.
- Manuel `pr-review --verdict PASS`, `--reset-rounds`, `--circuit-breaker-override`, `mutation --llm-report` ve korunmuş durum dosyası silme komutları `pre-command-guard.sh` üzerinde `force_ask` kullanıcı onayına bağlıdır.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
|---|---|
| **Harness / Orkestratör** | Görevleri sınıflandırma, planlama, TDD, doğrulama, mutasyon ve inceleme kapılarından sırayla geçiren kural ve otomasyon katmanı. |
| **TDD (Test-Driven Development)** | Önce başarısız olan testi yazıp ardından testi geçecek en küçük kodu üretme disiplini. |
| **Mutasyon Kapısı (Mutation Gate)** | Değişen kaynak dosyalarda yapay hata (mutant) enjekte ederek testlerin hata yakalama gücünü (varsayılan eşik `>= 70%`) ölçen kapı. |
| **Pre-PR İnceleme** | PR açılmadan önce harici bir sağlayıcıya (Codex/Gemini/Claude CLI) diff gönderip yapısal bulgu (`Critical`/`Important`) toplayan ön inceleme kapısı. |
| **Devre Kesici (Circuit Breaker)** | Ardışık başarısız inceleme/mutasyon turlarında veya hata tekrarlarında sonsuz döngüyü durduran (`exit 43`) güvenlik kilidi. |
| **Damga (Stamp) / `codeTreeSha`** | Bir kapının geçildiğini kanıtlayan ve mevcut commit ağacının kod karmasına bağlanan `.harness/state/<dal>/` altındaki JSON dosyası. |
| **Walkthrough** | Yapılan değişiklikleri, doğrulama çıktılarını ve kalan riskleri belgeleyen kapanış raporu. |
