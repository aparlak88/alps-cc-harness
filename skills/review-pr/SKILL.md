---
name: review-pr
description: "Açık bir PR için çok boyutlu pr-auditor denetimini orkestre eder: 2 cümlelik niyet çapası çıkarır, jev_triage ve spekülatif yorum süzgeciyle 7 boyutta kod incelemesi yapar ve PR denetim bayrağını temizler."
---

# Review PR: Tek Geçişli PR İnceleme ve pr-auditor Orkestrasyonu

Bu skill, yeni bir PR açıldığında (`stop-gate.sh` kancası tarafından otomatik olarak talep edildiğinde — `quick_fix` dahil tüm PR'larda) veya mevcut bir GitHub PR'ını denetlemek için kullanıcı tarafından çağrıldığında devreye girer.

`pr-auditor` alt ajanını **tek geçişli (`single-pass`)** olarak yönetir; spekülatif soyutlama gürültüsünü filtreleyerek somut mimari bulguları raporlar. Model ve efor kilidini `pre-subagent-guard.sh` ana oturum durumuna göre kendisi uygular (Opus oturumunda `inherit`, diğerlerinde `opus`; efor `HIGH`/`XHIGH`/`MAX`).

Bağımlılıklar: `code-review@claude-plugins-official` ve `pr-review-toolkit@claude-plugins-official` plugin'leri genel inceleme mekaniğini (yorum, test, tip tasarımı, sessiz hata analizi) sağlar; bu skill yalnızca `jev_triage`, spekülatif süzgeç, `clear-pr-audit` ve stop-gate adımlarını ekler.

---

## 1. Ne Zaman Çalıştırılır?

1. **`gh pr create` Sonrası (Otomatik Durdurma Engeli):**
   - PR oluşturulduğunda `post-command-hooks.sh` kancası `.harness/state/<branch>/pr-audit-pending.json` dosyasını yazar.
   - Oturumu kapatmak istediğinizde `stop-gate.sh` durmayı engelleyerek bu skill'in çalıştırılmasını zorunlu tutar.
2. **Mevcut PR Denetimi:**
   - Ekip arkadaşınızın veya açık bir PR'ın (`gh pr checkout <num>`) derin mimari incelemesi istendiğinde.

---

## 2. İnceleme Süreci ve `pr-auditor` Yürütme

### Adım 1: Alt Ajan Kaydı (Subagent Dispatch)
Önce `stamp-gate.sh dispatch` ile `pr-auditor` için kayıt oluşturun:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh dispatch \
  --role "PR Auditor" \
  --type "alps-cc-harness:pr-auditor" \
  --tier "critical_architecture_or_audit"
```

### Adım 2: `Agent` ile pr-auditor Çağrısı
`Agent` aracını `subagent_type: "alps-cc-harness:pr-auditor"` ile çağırın (Claude Code eklenti ajanlarını `<eklenti>:<ajan>` adıyla sunar). `pre-subagent-guard.sh` modeli ve `effort` alanını kilitler, prompt başlığını `[EFFORT_PROFILE: ...]` ile yeniden yazar.

---

## 3. `pr-auditor` Tarafından Yürütülen 7 Boyutlu Denetim

Alt ajan aşağıdaki adımları sırayla icra eder:

1. **Niyet Çapası (Intent Backtranslation):**
   - Kod bulgularına geçmeden önce yalnızca `git diff` inceleyerek **"Bu değişiklik gerçekte hangi kullanıcı amacını çözüyor?"** sorusunu 2 cümleyle yanıtlar ve Spec'in `Intent` ve `Non-Goals` bölümleriyle karşılaştırır.
2. **`jev_triage` ile Ön-Eleme:**
   - Diff içindeki dosyaları sunucu tarafında tarayarak şüpheli katman ihlallerini ve gizli riskleri saptar.
3. **7 Boyutta İnceleme:**
   1. Kod Dokümantasyonu ve Papağan/Bayat Yorum Analizi (İngilizce standart).
   2. Test Kapsamı ve Eksik Kenar Durumlar.
   3. Tip Tasarımı ve Arayüz Kontratları.
   4. Hata Yönetimi ve Sessiz Hata (Silent Failure) Analizi.
   5. **DDD & Clean Architecture Sınır Denetimi (Bloklayıcı).**
   6. **Fazlalık, Kapsam Kayması ve Overengineering Cezası (Bloklayıcı).**
   7. Okunabilirlik, Basitleştirme, Glossary Uyumu ve Walkthrough Kapsamı (ancak dalın `.harness/state/<branch-slug>/track.json` kaydı `quick_fix` ise Boyut 7 Walkthrough kontrolü **`N/A (quick_fix exempt)`** olarak işaretlenir — eksik Walkthrough hatası üretilmez).
4. **`jev_check` ile Spekülatif Yorum Süzgeci:**
   - Somut bir hata veya katman ihlali kanıtlamayan *"gelecekte genişletilebilirlik için soyutla"* şeklindeki önerileri (`yes_at_or_above < 0.70`) bloklayıcı listeden düşürür.
5. **`jev_score` Ciddiyet Derecelendirmesi:**
   - Bulguları `[Minor, Important, Critical]` olarak sınıflandırır.

---

## 4. Tek Geçişli Kapanış ve Denetim Bayrağının Temizlenmesi (`clear-pr-audit`)

Post-PR `pr-auditor` denetimi kesin olarak **tek geçişlidir (`single-pass`)**:
1. İnceleme tamamlandığında `pr-auditor` `pr-audit-pending.json` bayrağını temizler:
   ```bash
   "${CLAUDE_PLUGIN_ROOT}"/scripts/stamp-gate.sh clear-pr-audit
   ```
   Bu komut `pr-audit-pending.json` dosyasını silerek `stop-gate.sh` kilidini açar (`{}`).
2. Eğer `pr-auditor` raporu `PASS` ise oturumu temiz biçimde sonlandırın.
3. Eğer `CHANGES_REQUESTED` (`Critical` veya `Important` bulgular) varsa: `clear-pr-audit` sonrasında açık PR dalında **en fazla 1 odaklı düzeltme commit'i + `git push`** uygulayın ve yeniden `pre-pr-readiness` veya ikinci bir `pr-auditor` inceleme döngüsüne **kesinlikle girmeyin**; yapılan düzeltmeleri kullanıcıya özetleyip oturumu tamamlayın.
