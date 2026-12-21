---
name: harness-ops
description: "Proje içi doctor (--only agents-md ve bütçe kapısı), telemetri retro ve kök AGENTS.md AGR-<NNN> ekleme-çıkarma evolve akışını yönetir."
---

# Harness Operations: Proje Doktoru, Telemetri ve Kök `AGENTS.md` Öz-Geliştirme

Hiçbir proje-dışı dizine (kullanıcı ev dizini, global yapılandırma/önbellek klasörleri veya sistem geçici dizinleri) dokunmadan ortam sağlığını, sabit bağlam token bütçesini, kalite/performans telemetrisini ve yaşayan kök `<proje>/AGENTS.md` dosyasının `AGR-<NNN>` ekleme-çıkarma evrimini yönetir.

## 1. Proje Kapsamlı Ortam ve Sabit Bağlam Bütçesi Doktoru (`doctor`)

Oturum başlangıcında kapsam/sağlayıcı uyarısı alındığında veya yeni hedef projede kurulum yapılırken çalıştırın:

```bash
python3 <cli> doctor [--json]
python3 <cli> doctor --fix --dry-run
python3 <cli> doctor --fix --only gitignore --yes
python3 <cli> doctor --fix --only agents-md --yes
```

- **Denetlenen Sert Kapılar (`FAIL` / `WARN`):**
  1. `project_scope`: `${CLAUDE_PLUGIN_ROOT}` eklenti kurulumu ile proje kökünün (veya öz-geliştirme kök/worktree kurulumunun) doğru çözüldüğünü doğrular; eklenti içine sızmış bir `AGENTS.md` veya proje dışına yazan durum dizini **`FAIL`** üretir.
  2. `reference_transaction`: `git rev-parse --git-path hooks` altındaki fiziksel `main|master|trunk` dal-ucu kilidinin aktifliğini doğrular (eksikse **`FAIL`**).
  3. `review_providers`: `.harness/config.json` `review.providers` zincirinde (`agy_cli`, `openrouter`) **en az 1 hazır sağlayıcı** şart koşar (anahtar değerlerini asla ekrana basmaz).
  4. `fixed_context_budget`: 4 bileşenli toplamı (`rules/AGENTS.md` + yukarı-yönlü keşfedilen tüm `AGENTS.md`/`CLAUDE.md` + sıkıştırılmış MCP `tools/list <= 3.500` B + `SKILL.md` `description` alanları) ölçer (`> 8.000` token **`WARN`**, `> 20.000` token kural bütçesi aşımı **`FAIL`**).
  5. Bütünlük Özetleri: `configSha256`, `evolvedBlockSha256` ve `roundsStateSha256` araç-dışı müdahalelerinde **`WARN`** üretir.
- **Yaşayan Kök `<proje>/AGENTS.md` İlklendirmesi (`--fix --only agents-md`):**
  Hedef proje kökünde `AGENTS.md` yoksa projenin teknoloji yığınını ve derleme/test komutlarını tarayarak (1) kullanıcıya ait `## Proje Temel Kuralları` ve (2) `<!-- HARNESS_EVOLVED_START --> ... <!-- HARNESS_EVOLVED_END -->` (`<= 3 KB` sert tavan, toplam `<= 6 KB` hedef) bölümlerini üretir; dosya mevcutsa kullanıcı metnini asla ezmez (`--only config` yazımları `PreToolUse` `force_ask` onayına tabidir).

---

## 2. Salt-Okunur Telemetri Analizi (`retro` & `lessons-suggest`)

Proje içi `.harness/metrics.jsonl` kayıtlarından (`escapeCount`, `escapedDimensions`, `rule_hit`, `code_footprint`/`nanoFileCount`, `hook_latency_ms` `p50`/`p95`, `mutation_efficiency`, `context_shield`, `token_ledger`) özet rapor üretir:

```bash
python3 <cli> retro --last 10 [--out .harness/logs/retro-report.md]
python3 <cli> lessons-suggest
```

Rapor salt-okunurdur; önerilen `LSN-*` maddeleri yalnızca kullanıcı onaylarsa [domain-canon](../domain-canon/SKILL.md) kurallarına (`Executable Lesson Guard`) uygun biçimde yerel `docs/canon/lessons.md` dosyasına eklenir.

---

## 3. Kalite-Öncelikli Post-Merge Öz-Geliştirme (`evolve`)

Öncelik sırası kesin olarak **`1. Kalite (escapeCount == 0)` > `2. Dokunulmaz Güvenlik Tabanı` > `3. Token ve Süre Tasarrufu`** şeklindedir:
1. **Otomatik Boyut Mandalı:** Birleşen PR'da `escapedDimensions` boş değilse ilgili boyut otomatik olarak `.harness/config.json` `review.prAuditorFullDimensions` listesine yükseltilir.
2. **Zorunlu Kök `<proje>/AGENTS.md` Ekleme-Çıkarma Analizi (`--check` / `--propose`):**
   ```bash
   python3 <cli> evolve --check [--json]
   python3 <cli> evolve --propose [--json]
   ```
   - **Ekleme / Güncelleme:** Kaçak bulgulardan, tekrarlayan Pre-PR 1. tur hatalarından, `< 35` satırlık üretim `nanoFileCount` parçalanmasından veya değişen komutlardan `- [AGR-<NNN>] [review|hook|fitness_test] ...` formatında yeni maddeler önerir.
   - **Çıkarma / Yaşlandırma (Yalnızca `HARNESS_EVOLVED` Bloğunda):** Kanca veya mimari fitness testiyle artık deterministik yakalanan mükerrer kuralları, `forceAskOverrides` sürtünmesi yaratan maddeleri, silinmiş yollara atıf yapan kuralları ve son `evolution.staleRuleWindowMerges` (`6`) birleştirmede `0` `rule_hit` üreten maddeleri budar (tarihsel değeri olanları yerel `docs/canon/lessons.md` arşivine taşır).
3. **Temiz Dal Uygulaması ve Eşli Geri-Alma (`--apply` / `--rollback`):**
   - Fark önerisini `AskUserQuestion` ile kullanıcıya sunun; onay alındığında (`PreToolUse` `force_ask` kilidiyle) uygulayın:
     ```bash
     python3 <cli> evolve --apply <oneri-id>
     python3 <cli> evolve --rollback <evrim-id>
     ```
   - `<proje>/AGENTS.md` git'te izleniyorsa ve depo `main` dalındaysa `--apply` kısa ömürlü `harness/evolve-<id>` dalı/worktree'si üzerinden temiz `--ff-only` birleştirme yapar ve anlık görüntüyü + `evolvedBlockSha256` özetini `.harness/evolution.jsonl` içine yazar. İzleyen pencerede `escapeCount` artarsa otomatik `--rollback` önerilir.
   - **Dokunulmaz Güvenlik Tabanı:** `hooks.json`, `command_guard.py`, `shell_parser.py`, `reference-transaction`, `.harness/secrets.env` kalkanı, `mutationThreshold >= 70` ve `review.maxReviewRounds` (`1..5`) hiçbir evrim adımıyla gevşetilemez.
