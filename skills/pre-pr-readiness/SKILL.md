---
name: pre-pr-readiness
description: "PR açılışı öncesi son doğrulama orkestratörü: quick_fix muafiyetini kontrol eder, sessiz derleme/test ve koşullu UI kapısından sonra tek birleşik 2-turlu pre-pr incelemesini (pr-review-pass.json) tamamlar, kod donması sonrası parking-lot temizliğini ve yerel Walkthrough'u üretip damgaları doğrular."
---

# Pre-PR Readiness: Birleşik PR Öncesi Hazırlık ve Kod-Donması Sonrası Rehber

Bu skill, bir geliştirme dalında tüm kodlama görevleri tamamlandığında ve PR açılmadan (veya yerel `git merge` çalıştırılmadan) hemen önce devreye giren zorunlu doğrulama orkestratörüdür.

Tek bir birleşik Pre-PR inceleme kapısı (`pr-review-pass.json`), maksimum **2 turlu devre kesici (`exit 43`)**, **kod donması sonrası Walkthrough üretimi** ve **`quick_fix` dal muafiyeti (`track.json`)** ile kaskad denetim döngülerini engeller.

---

## 1. Kesin Doğrulama Sırası (Post-Freeze Akışı)

PR açılmadan önce aşağıdaki adımlar **tam olarak bu sırayla** yürütülmelidir:

### Adım 0: `quick_fix` Muafiyet Kontrolü (`track.json`)
Önce aktif dalın `.harness/state/<branch-slug>/track.json` kaydını kontrol edin:
- Görev oturum başında `jev_classify` ile `quick_fix` olarak sınıflandırılmış ve `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh quick-fix` (veya `stamp-gate.sh track --class quick_fix`) ile kaydedilmişse (`recordedHeadOid` mevcut `HEAD`'in atasıysa):
  - **Adım 2 (UI damgası), Adım 3 (`pr-review-pass.json`) ve Adım 4 (Walkthrough) tamamen muaftır** (dosya veya satır sınırı yoktur).
  - Yine de **Adım 1 (`run-quiet.sh` testleri)**, temiz `git status --porcelain` ve değiştirilen `.md` dokümanlarının sonunda `## Teknik Terimler Sözlüğü` bulunması zorunludur.
  - Adım 1 geçince doğrudan `gh pr create` çalıştırın (`review-pr` / `pr-auditor` tek geçişli olarak otomatik çalışır).
- *(Güvenlik kuralı: Spec/Plan veya `pre-pr-review.json` oluşmuş bir dalda sonradan `quick-fix` kaydı açmak `pre-command-guard.sh` üzerinde kullanıcı onaylı `ask` kuralına takılır.)*

---

### Adım 1: Sessiz Derleme, Test ve Fitness Koşusu
Tüm platform derleme ve testlerini `run-quiet.sh` üzerinden çalıştırıp her değişikliğin commit edildiğinden emin olun:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/run-quiet.sh test-suite -- dotnet test
# veya
"${CLAUDE_PLUGIN_ROOT}"/scripts/run-quiet.sh test-suite -- npm test
```
- Mimari fitness testlerinin (`NetArchTest`, `Sheriff`, `Konsist`) geçtiğini doğrulayın.
- Web UI dosyaları değiştiyse `playwright-e2e` ile sıfır-konsol-hatası kontrolü yapın.
- Mobil dosyalar değiştiyse `mobile-diagnostics` (`mobile-logs.sh`) ile kilitlenme ve log temizliğini kontrol edin.
- Üretim/test dosyalarını commit edin (`stamp-gate.sh review --kind pre-pr` kirli çalışma ağacında çalışmaz).

---

### Adım 1.5: Mutation Kapısı (`stamp-gate.sh mutation --auto-stamp`)
Sıra: **TDD yeşil → mutation → Pre-PR**. Testler yeşilken değişen kaynak dosyalarda mutasyon testi çalıştırılır:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh mutation --auto-stamp            # varsayılan eşik 70
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh mutation --auto-stamp --threshold 80
```
- `pass` veya gerekçeli `skipped` → `.harness/state/<branch-slug>/mutation.json` (`codeTreeSha`'ya bağlı) damgalanır. `fail`, `error` ve `needs_llm` **asla** damgalanmaz.
- `fail` (exit `1`): hayatta kalan mutantlar için testleri güçlendirin, commit edin ve **bir kez** yeniden çalıştırın. 2. `FAIL` (veya 3 ardışık `error`) → **`exit 43`** devre kesici: DURUN ve kullanıcıya eskalasyon yapın.
- `needs_llm` (araç yok, exit `0`): 5–10 hedefli mutant üretip testleri çalıştırın, raporu yazın ve `--llm-report <dosya>` ile içeri alın (damga `mode: llm`; güvenlik gereği `--llm-report` her zaman `pre-command-guard.sh` üzerinde **`ask` kullanıcı onayına** bağlıdır).
- **Tek-HTML (`index.html`) Teslimatları:** Tüm üretim JS kodunun satır içi `<script>` barındıran tek bir `index.html` içinde yaşadığı projelerde `scripts/lib/mutation/run.py` içindeki `SRC_EXT` `.html` uzantısını içermediğinden `stamp-gate.sh mutation --auto-stamp` doğrudan `status: "skipped"` (`reason: "no changed source files"`) damgalar; bu tür projelerde gerçek mutasyon güvencesi için `os.tmpdir()` üzerinde çalışan otomatik bir mutasyon fitness testi (`tests/mutation-fitness.test.*`) eklenmesi önerilen desendir.
- Kod/test değişirse damga bayatlar; `verify-pr-stamps` geçerli `mutation.json` ister. `quick_fix` dalları muaftır.

---

### Adım 2 (Koşullu): UI/Frontend Kalite ve Anti-Slop Kapısı (`stamp-gate.sh ui`)
Bu adım **yalnızca** dal farkında üretim UI dosyaları (`.html`, `.tsx`, `.css`, `.scss`, `.component.ts`, `.xaml`, SwiftUI `Features`/`Views`, Compose `features`/`ui`) değiştiyse **VE** ortamda `impeccable` kuruluysa zorunludur (saf backend görevlerinde ve `impeccable` kurulu değilken atlanır):
1. Impeccable `critique` / `audit` bulgularında `P0 = 0` ve `P1 = 0` olduğunu doğrulayın (`PRODUCT.md` / `DESIGN.md` uyumu dahil).
2. `stamp-gate.sh ui` komutu Web UI dosyaları için `impeccable detect --json` taramasını (`DO_NOT_TRACK=1 IMPECCABLE_LIVE_COPY_AGENT=off`) otomatik çalıştırır ve sıfır bulgu aldığında `codeTreeSha` özetine bağlı `ui-pass.json` damgasını yazar:
   ```bash
   "${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh ui --verdict PASS --p0 0 --p1 0
   ```
   *(Not: `detect` exit kodu `2` dönerse veya `P0`/`P1 > 0` ise `PASS` damgası reddedilir.)*

---

### Adım 3: Birleşik 2 Turlu Pre-PR İncelemesi (`stamp-gate.sh review --kind pre-pr --auto-stamp`)
Domain Canon (`glossary`, `flows`, `lessons`), Clean Architecture + İngilizce `REMEDIATION:`, YAGNI / Rule of Three, `allowedFiles` kapsam kilidi, 7-Yüzey Güvenlik ve (kod/betik değiştiyse) TDD davranışsal test kapsamı **tek bir birleşik incelemede** denetlenir (salt doküman PR'larında TDD bölümü otomatik `N/A` olur; Walkthrough henüz yazılmadığı için bu incelemeden bilinçli olarak hariç tutulur):

1. **1. Tur — Tam Denetim (`agy -p`; model/efor `HARNESS_AGY_MODEL_PRE_PR`/`HARNESS_AGY_EFFORT_PRE_PR`, varsayılan `gemini-4-neon-medium`/`medium`):**
   ```bash
   "${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review \
     --kind pre-pr \
     --plan "docs/superpowers/plans/YYYY-MM-DD-<konu>.md" \
     --allow-file "src/..." \
     --auto-stamp
   ```
   - **`exit 42` (`agy` erişilemez) OpenRouter Fallback Protokolü:** `agy` CLI kurulu değilse veya hata/zaman aşımı verirse komut `exit 42` ve `reason` JSON'ı döner (tur hakkı yakmaz). Kullanıcıya `reason` bilgisini bildirip `AskUserQuestion` ile aynı incelemenin OpenRouter üzerinden sürdürülüp sürdürülmeyeceğini sorun (zamanlayıcı kurulmaz):
     - **Evet:** Aynı komutu `--provider openrouter` ile yeniden çalıştırın (TDD incelemesinde `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind tdd --provider openrouter --auto-stamp`). Model harness tarafından seçilmez; projenin `.claude/settings.json` `env` alanındaki `HARNESS_OPENROUTER_MODEL_PRE_PR` (`tdd` için `HARNESS_OPENROUTER_MODEL_TDD`) ile `.claude/settings.local.json` `env` alanındaki (veya kabuk ortamındaki) `OPENROUTER_API_KEY` kullanılır, eksik değişken `exit 42` ile adıyla bildirilir:
       ```bash
       "${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind pre-pr --provider openrouter --auto-stamp
       ```
     - **Hayır:** DURUN ve durumu kullanıcıya raporlayın.
   - **1. Tur `PASS` (`criticalCount == 0`, `importantCount == 0`):** `--auto-stamp` doğrudan `pr-review-pass.json` damgasını yazar. Doğrudan **Adım 4**'e geçin.
2. **1. Tur `FAIL` -> Tek Toplu Düzeltme (*Batch Fix*) + 2. Tur Regresyon Modu:**
   - Raporlanan tüm `Critical` ve `Important` bulguları **tek bir toplu düzeltme diliminde** giderin, testleri yeniden `run-quiet.sh` ile doğrulayın ve tüm değişiklikleri **yeni bir tek commit olarak kaydedin** (`git commit --amend` kullanmayın; aynı `mergeBaseOid` üzerindeki `--amend` devre kesiciyi sıfırlamaz ve 2. tura sayılır); dal farkında (`<base>..HEAD`) UI dosyası varsa ve `impeccable` kuruluysa yeni `HEAD` üzerinde **commit sonrasında** Adım 2 (`stamp-gate.sh ui`) damgasını tazeleyin (`ui-pass.json`, `HEAD`'in `codeTreeSha` özetine bağlandığı için commit öncesinde basılan damga commit ile bayatlar).
   - Ardından `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh review --kind pre-pr --auto-stamp` komutunu ikinci kez çalıştırın (varsa yeni test dosyalarını `--allow-file` ile ekleyin; motor 1. tur kümesiyle otomatik birleştirir).
   - 2. tur otomatik olarak **Yalnızca Regresyon Modunda** çalışır: yalnızca 1. tur bulgularının kapanışını ve `<round1HeadOid>..HEAD` düzeltme farkının yeni hata sokmadığını denetler; dokunulmamış kod için yeni stil veya spekülatif istek üretmez.
3. **Devre Kesici (`exit 43`):**
   - 2. tur sonunda hâlâ `FAIL` dönerse (veya ardışık `>= 3` çalıştırma hatası alınırsa) komut **`exit 43`** (`circuitBreakerTripped: true`) ile durur.
   - **Otomatik düzeltme/inceleme döngüsünü derhal kesin** ve kalan bulguları kullanıcıya sunun. Kullanıcı açıkça onaylamadan manuel `pr-review --verdict PASS`, `--reset-rounds` veya `--circuit-breaker-override` çağırmayın (`pre-command-guard.sh` bunları `ask` ile kilitler).

> [!NOTE]
> `canon-auditor` ve `security-reviewer` alt ajanları zorunlu Pre-PR kapısından çıkarılmıştır; yalnızca derin mimari veya tehdit modellemesi gerektiren durumlarda isteğe bağlı (*on-demand*) uzman alt ajan olarak çağrılabilirler.

---

### Adım 4: Kod Donması Sonrası `docs/parking-lot.md` Temizliği ve Walkthrough Üretimi
`pr-review-pass.json` (ve varsa `ui-pass.json`) damgaları alınıp **kod tamamen donduktan sonra** tek seferde PR mühendislik rehberini hazırlayın. `codeTreeSha` hesabı `docs/walkthroughs/` ve `docs/parking-lot.md` yollarını dışarıda bıraktığı için bu adım mevcut damgaları bozmaz. Bu dosyalar harness çıktısıdır: **yalnızca yerelde üretilir/güncellenir, asla `git add` veya commit edilmez** (`pre-command-guard.sh` bu yolları hedefleyen `git add -f` ve commit girişimlerini reddeder).

1. **Tam Dal Farkını Çıkarın:**
   ```bash
   git diff --name-status <base>..HEAD
   git diff --stat <base>..HEAD
   ```
2. **Çözülmüş Otopark Kayıtlarını Temizleyin (`docs/parking-lot.md`):**
   Mevcut dal farkının (`git diff <base>..HEAD`) `docs/parking-lot.md` içindeki herhangi bir maddeyi zaten çözüp çözmediğini kontrol edin; bu dalda çözülmüş maddeleri PR açmadan önce `docs/parking-lot.md` dosyasından yerelde temizleyin.
3. **Şablondan Rehberi Üretin (`docs/walkthroughs/YYYY-MM-DD-<ozellik>.md`):**
   `${CLAUDE_PLUGIN_ROOT}/skills/pre-pr-readiness/templates/walkthrough-template.md` şablonunu okuyup tüm köşeli parantez yer tutucularını gerçek proje bilgileriyle doldurun:
   - **Problem Bağlamı ve Mimari Kararlar:** Kök problem, seçilen yaklaşım ve trade-off'lar.
   - **Mimari ve Veri Akışı Diyagramları (`>= 2` Mermaid):** Gerçek sınıf, arayüz ve metod adlarıyla en az 2 adet ```` ```mermaid ```` diyagramı.
   - **`## 3. Dosya Bazlı Değişiklik Analizi` (Tam Kapsama):** `git diff --name-status <base>..HEAD` içindeki (`docs/walkthroughs/*` ve `docs/parking-lot.md` hariç) **her bir dosya** için `[ÜRETİLDİ | GÜNCELLENDİ | SİLİNDİ]` başlığı altında somut **Ne Değişti / Ne Üretildi?** ve **Neden Değişti / Neden Üretildi?** açıklamaları.
   - **Kenar Durumlar, Somut Doğrulama Kanıtları ve Sözlük:** `pr-review-pass.json` (+ varsa `ui-pass.json`) sonuçları, çalıştırılan komutlar, kapsam dışı notlar ve doküman sonunda boş olmayan `## Teknik Terimler Sözlüğü`.

   *(`pre-command-guard.sh` yerel `.md` dosyasını aynı `Ne`/`Neden` ve sözlük kuralıyla otomatik doğrular.)*

---

### Adım 5: Son Kapı Doğrulaması (`verify-pr-stamps`) ve `gh pr create`
Damgaların güncel `codeTreeSha` özetiyle eşleştiğini doğrulayın:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh verify-pr-stamps
```
Çıkış kodu `0` ise, `docs/walkthroughs/*.md` dal farkındaki tüm dosyaları kapsıyorsa ve `git status --porcelain` tamamen temiz ise `gh pr create` komutunu çalıştırın. PR oluşturulduktan sonra `stop-gate.sh`, tek geçişli `review-pr` (`pr-auditor`) denetimini tetikleyecektir.

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **`codeTreeSha`** | `docs/walkthroughs/*` ve `docs/parking-lot.md` hariç tutularak hesaplanan, Pre-PR damgalarını kriptografik olarak kilitleyen ağaç özeti. |
| **`exit 43` (Circuit Breaker)** | Birleşik Pre-PR incelemesinde 2. tur sonunda `FAIL` veya 3 ardışık hata oluştuğunda döngüyü durduran çıkış kodu. |
| **Post-Freeze Walkthrough** | Tüm kod ve inceleme düzeltmeleri bitip `pr-review-pass.json` alındıktan sonra üretilen mühendislik PR rehberi. |
| **`mutation.json`** | Değişen kaynak kodda mutasyon skorunun eşiği geçtiğini (veya gerekçeli `skipped`) `codeTreeSha`'ya bağlı kanıtlayan damga; `verify-pr-stamps` zorunlu kılar. |
| **`pr-review-pass.json`** | Domain Canon, Clean Architecture, 7-Yüzey Güvenlik ve TDD test kapsamını tek geçişte onaylayan birleşik Pre-PR damgası. |
| **`track.json` (`quick_fix`)** | Küçük düzeltme dallarını Pre-PR incelemesi ve Walkthrough zorunluluğundan muaf tutan dal bazlı durum kaydı. |
