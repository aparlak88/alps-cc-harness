---
name: harness-retro
description: "Harness'ın kendi telemetrisinden (.harness/metrics.jsonl) retro raporu üretir; kapı FAIL oranlarını, devre kesici tetiklenmelerini ve hayatta kalan mutantları özetler; onaylanan iyileştirme önerilerini normal feature dalı + PR akışıyla uygular, koruma katmanlarını asla otomatik değiştirmez."
---

# Harness Retro

Bu skill, harness'ın kendi performansını **insan onayıyla** iyileştirmek içindir. Rapor üretmek salt-okunurdur; hiçbir öneri kendiliğinden uygulanmaz.

---

## 1. Rapor Üretimi

```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh retro [--last N] [--out FILE]
```

- Veri kaynağı `.harness/metrics.jsonl` (git dışı; harness çıktıları yalnızca yerelde kalır, commit edilmez). `--last N` yalnızca son N kaydı okur.
- Rapor stdout'a basılır ve varsayılan olarak `.harness/state/retro-report.md` dosyasına (git dışı) yazılır; `--out FILE` ile değiştirilebilir.
- İçerik: kapı FAIL oranları, en çok başarısız kapılar, devre kesici (`exit 43`) sayısı, `skipped`/`llm` mutasyon payı, en çok hayatta kalan mutatörler, tekrarlayan hata sınıfları, **PROPOSED harness changes**, **Eşik kalibrasyonu önerisi** ve (uygun `mode: llm` koşuları varsa) **Taslak mutasyon profili önerisi** bölümü.
- Mutasyon belleği için ayrıca `"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh lessons-suggest` (yalnızca stdout; `lessons.md`'ye yazmaz).

## 2. Öneri Sunumu ve Onay

1. Raporu kullanıcıya özetleyin; her öneriyi ayrı ayrı listeleyin.
2. **Mutasyon koşu türleri** (`## Mutasyon koşu türleri (tam / artımlı / taşınan)`): tam, artımlı (`incremental`) ve taşınan (`carried`, test-only) koşuların sayısı, ortalama/toplam süresi ve yeniden koşan/taşınan dosya sayıları ayrı gösterilir; artımlı koşular tam koşuya göre ne kadar zaman kazandırdığını yorumlayın, sık `fullReason` geri dönüşleri (yapılandırma değişikliği, eski taban) varsa nedenini araştırmayı önerin.
3. **Eşik kalibrasyonu önerisi** (`## Eşik kalibrasyonu önerisi`) varsa ortalama/medyan/min skorları ve önerilen eşiği kullanıcıya sunun; `.harness/mutation.json` veya başka bir yapılandırma dosyasına asla otomatik yazmayın.
4. **Taslak mutasyon profili önerisi** (`## Taslak mutasyon profili önerisi`) varsa taslak `.harness/mutation.json` içeriğini kullanıcı incelemesine sunun; onay olmadan oluşturmayın.
5. Herhangi bir kural (`rules/`), skill (`skills/`) veya `.harness/mutation.json` değişikliği önermeden önce **`AskUserQuestion` ile kullanıcıdan açık onay** alın. Onay olmadan hiçbir dosya değiştirilmez.
6. Kullanıcı reddederse öneriyi bırakın; ısrar etmeyin.

## 3. Onaylanan Önerilerin Uygulanması

- Onaylanan her öneri **normal bir feature dalı** (`feat/...`) üzerinde, `harness-orchestrator` rotasıyla (TDD -> Pre-PR -> mutasyon kapısı -> PR) uygulanır; tüm kapılardan geçer.
- `lessons.md` satırları yalnızca kullanıcı onayından sonra, `domain-canon` kurallarına uygun elle eklenir.

> [!CRITICAL]
> **Koruma Katmanı Yasağı:** Retro çıktısı veya öneriler `hooks.json`, `scripts/stamp-gate.sh`, `scripts/hooks/*` guard'ları, `.harness/state/*` damgaları ve `rules/` dosyalarını **asla otomatik** değiştirmez. Bu katmanlardaki değişiklikler yalnızca kullanıcı onayıyla, kendi PR'ında ve tüm kapılardan geçerek yapılır. Kapıları atlatmak, eşik düşürmek veya devre kesiciyi sıfırlamak retro önerisi olarak sunulamaz.

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
|---|---|
| **Retro** | Biriken telemetriye bakıp süreci iyileştirme toplantısı/raporu. |
| **Devre Kesici (`exit 43`)** | 2 FAIL turundan veya 3 ardışık hatadan sonra otomatik döngüyü durdurup kullanıcıya devreden mekanizma. |
| **Mutatör** | Koda kasıtlı küçük hata ekleyen dönüşüm türü (ör. sınır, olumsuzlama). |
| **Hayatta Kalan Mutant** | Testlerin yakalayamadığı mutant; zayıf test göstergesi. |
| **Koruma Katmanı** | Hook, guard, damga ve kural dosyalarının oluşturduğu değiştirilemez kapı düzeni. |
