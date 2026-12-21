---
name: review-pr
description: "PR veya yerel --ff-only merge sonrası Hibrit/Tam/Lite pr-auditor denetimini ve clear-pr-audit --dimensions kapanışını yürütür."
---

# Review PR: Damga-Duyarlı `pr-auditor` ve Boyut Etiketli Kapanış Akışı

Yeni bir PR açıldığında (`gh pr create`), `main` üzerinde damgalı yerel `git merge --ff-only <dal>` tamamlandığında (`Stop` kancası tarafından `pr-audit-pending.json` üzerinden otomatik talep edilir) veya mevcut bir dış PR incelenirken (`track --class pr_review`) devreye girer. Tam denetim kontrol listesi [pr-auditor.md](../../agents/pr-auditor.md) içinde tanımlıdır.

## 1. Ne Zaman ve Nasıl Başlatılır?

1. **Otomatik `Stop` Kapısı (`mode: "remote"` veya `mode: "local"`):**
   - `PostToolUse` kancası başarılı `gh pr create` veya yerel `git merge --ff-only <dal>` sonrasında `.harness/state/<slug>/pr-audit-pending.json` kaydını yazar.
   - `Stop` kancası oturumu kapatmadan önce `decision: "block"` döndürerek (`stop_hook_active` döngü korumasıyla en fazla 2 kez) bu skill üzerinden tek geçişli `pr-auditor` çağrılmasını zorunlu kılar (`verify-pr-stamps`, bekleyen `pr-audit-pending.json` silinene kadar sonraki birleştirmeleri bloklar).
2. **Harici PR İncelemesi (`track --class pr_review`):**
   - Önce `python3 <cli> track --class pr_review` ile salt-okunur bütçe kilidini (`0` dosya değişikliği) etkinleştirin.
3. **Alt Ajan Çağrısı (`Agent`):**
   `pr-auditor` alt ajanını katman etiketiyle başlatın (`PreToolUse` `[EFFORT_PROFILE: HIGH|XHIGH|MAX]` başlığını kilitler):
   - `subagent_type`: `"alps-cc-harness:pr-auditor"`
   - `description`: `"Post-PR Architectural Auditor"`
   - `prompt`: `"[TIER: critical_architecture_or_audit] Audit branch/PR diff using pr-auditor protocol and run clear-pr-audit."`

---

## 2. Üç Deterministik `pr-auditor` Profili ve Toplu `jev_ask`

`pr-auditor` ilk adımda PR başlığını veya Spec metnini okumadan **Kör 2-Cümle Niyet Geri-Çevirisi** yazar, ardından `.harness/config.json` ve `.harness/state/<slug>/` damgalarına göre profilini seçer:
1. **`pr-auditor-lite` (`<= 6` Tur — Bütçe İçi `quick_fix`):** `0` yeni dosya ve `<= 80` LOC sınırındaki `quick_fix` dallarında `jev_triage` atlanır; Niyet + `d2`/`d4` (TDD ve sessiz hata/kaynak iadesi) + `security-scope` denetlenir (güvenlik-hassas dosya değiştiyse otomatik olarak Tam 7-Boyutlu moda yükselir).
2. **Damga-Duyarlı Hibrit Tamamlayıcı Mod (`review.prAuditorMode == "hybrid"`):** Geçerli `pr-review-pass.json` + `mutation.json` varken (`0` kod sapması, `circuitBreakerOverride == false`), Niyet + `review.prAuditorFullDimensions` (varsayılan `[1, 3, 4]` → `d1`, `d3`, `d4` + mandalla yükseltilmiş boyutlar) + (`"on"` ise) `glossary`/`walkthrough` tam derinlikte; `d2`, `d5`, `d6`, `d7` ise `jev_triage >= 0.50` dosyalarında örneklenir.
3. **Tam 7-Boyutlu Mod (`pro` / `HIGH`):** Harici `pr_review`, `circuitBreakerOverride == true`, onay sonrası üretim sapması veya `prAuditorMode == "full"` durumunda `d1..d7` boyutlarının tamamı `%100` derinlikte incelenir.
- **Tek Çağrılı Toplu `jev_ask`:** Tüm aday bulgular tek bir `jev_ask` çağrısında hem spekülatif yorum süzgecinden (`check >= 0.70`, `< 0.70` elenir) hem de ciddiyet kalibrasyonundan (`Minor | Important | Critical`) geçirilir.

---

## 3. Tek Geçişli Kapanış ve Boyut Mandalı (`clear-pr-audit --dimensions`)

1. **`PASS` (`Critical == 0 && Important == 0`):**
   `pr-auditor` bekleyen denetim kaydını temizler (yerel `mode == "local"` birleştirmelerde bu komut `evolve --close-branch` üzerinden PR karnesini de otomatik kapatır):
   ```bash
   python3 <cli> clear-pr-audit --verdict PASS --critical 0 --important 0
   ```
2. **`CHANGES_REQUESTED` (`Critical > 0 || Important > 0`):**
   - `pr-auditor` önce kaçak boyut etiketlerini (`d1..d7`) telemetriye kaydeder (bu kayıt `evolve` boyut mandalını tetikleyerek ilgili boyutu `prAuditorFullDimensions` listesine otomatik yükseltir):
     ```bash
     python3 <cli> clear-pr-audit --verdict CHANGES_REQUESTED --critical <C> --important <I> --dimensions <d1,d4,...>
     ```
   - Ana ajan bulguları **en fazla 1 odaklı düzeltme commit'inde** giderir (uzak PR dalında commit + `git push`; korumalı `main` üzerine yerel `--ff-only` birleşmiş dalda ise kısa ömürlü düzeltme dalı + kapılı `--ff-only` merge ile), ardından ikinci bir `pr-auditor` döngüsüne girmeden ve mükerrer kaçak metriği yazmamak için `--dimensions` bayrağını tekrarlamadan `python3 <cli> clear-pr-audit --verdict PASS --critical 0 --important 0` komutuyla kilidi kapatıp oturumu sonlandırır.
