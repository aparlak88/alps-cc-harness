# `alps-cc-harness` — Claude Code Mühendislik Harness Eklentisi Tasarım Dokümanı

- **Tarih:** 2026-12-02
- **Durum:** Onaylandı; 2026-12-03'te çapraz model inceleme bulguları ve proje kapsamlı kurulum işlendi
- **Kaynak:** `aparlak88/alps-agy-harness` @ `a3270b7` (v1.3.2, Faz 1 öncesi)

---

## 1. Amaç ve Neden

`alps-agy-harness`, Antigravity için yazılmış, `superpowers` üzerine kurulu bir mühendislik harness'ıdır: işi boyutlandırır, `main` dalını kilitler, sürüm/kanon/ADR disiplinini ve PR öncesi/sonrası denetim kapılarını zorunlu kılar. Aynı disiplini Claude Code'da istiyoruz.

Temel gözlem: **modeller skill'lerde kendilerine tavsiye edilen adımları her zaman uygulamıyor.** Bu yüzden her kural "fiziksel" olmalıdır — ajan bir kapıyı ancak gereken eylemi *gerçekten yaparak* geçebilmeli; kapıyı iddia ederek, damga uydurarak veya kabuk hileleriyle aşamamalıdır.

AGY sürümü bu hedefe kabuk komutlarını giderek daha derin ayrıştırarak yaklaştı (main'deki Faz 2: ~25 commit'lik bypass kapatma yarışı). Claude Code farklı ve daha güçlü yapı taşları sunar: araç çağrılarını gözleyen hook'lar, işletim sistemi düzeyinde Bash sandbox'ı ve sandbox dışında çalışan güvenilir süreçler (hook'lar, MCP sunucuları). Bu tasarım bunları kullanır.

## 2. Hedefler, Kapsam Dışı ve Anti-Hedefler

### 2.1. Hedefler
1. AGY harness'ının platformdan bağımsız değerini Claude Code'a taşımak: `jev` ile iş boyutlandırma ve dört rota, `main` kilidi, context7 sürüm kilidi, ADR, üç parçalı kanon, kapsam kilidi/parking-lot, `codeTreeSha`'ya bağlı damgalar, walkthrough kapısı, PR sonrası `pr-auditor` zorunluluğu, iki dilli doküman + sözlük kuralı, çok platformlu Clean Architecture kuralları.
2. Her zorunlu adımı **gözlenen eylem → güvenilir tarafın yazdığı damga → kapı** zinciriyle fiziksel hale getirmek.
3. Spec/plan ve TDD incelemelerini **çapraz model** (Claude dışı) inceleyiciyle yapmak.
4. Ajanın `main`'e giden tek yolunu harness kapılarından geçirmek: Bash'in GitHub'a ağ erişimi yoktur, uzak repo işlemleri yalnızca kapıları doğrulayan harness MCP araçlarıyla yapılır; CI her PR'da yeniden doğrular. Ücretli GitHub planı gerektirmez.
5. MCP'leri mümkün olduğunca Claude Code marketplace eklentileriyle sağlamak.
6. **Harness Seviye II (İş Hattı Otonomisi), kontrol kullanıcıda:** Ajan tasarım, kodlama, test ve güvenlik denetimini uçtan uca devralır. İnsan kod yazmaz ve kod incelemesi yapmaz; gereksinimi/spec'i verir, sistemin sorduğu teknik ve iş sorularını yanıtlar ve tanımlı onay noktalarında (bkz. 6.13) karar verir. Ara çıktılar insan tarafından incelenmediği için **belirsizlik kapısı** ve **bağımsız test kahinleri** zorunludur.

### 2.2. Kapsam Dışı (Non-Goals)
- Canlıya alma (deployment/CD): pipeline merge ile biter.
- İnsan onayının yerine otomatik karar koymak: kullanıcı kontrolü elinde tutmak istiyor (bkz. 6.13).
- Antigravity Swarm, koordinatör-only modu, 5 saatlik/haftalık kota bekleme ve otomatik devam.
- Arka plan daemon'ı (`harness-daemon`) ve sidecar.
- Gemini 4 / Orchestrator model-efor eşleme matrisi ve `run_workflow` AST koruması.
- `claude -p` ile harici inceleme (Claude Code içinde anlamsız).
- `filesystem` MCP (Claude Code'un kendi araçları var).
- Native Windows / WSL1 (Claude Code sandbox'ı desteklemiyor). Desteklenen: macOS, Linux, WSL2.

### 2.3. Anti-Hedefler (çalışsa bile başarısızlık sayılır)
- Bir kapının, ajanın kendi çalıştırabildiği bir komutla (`stamp ... --verdict PASS` gibi) açılabilmesi.
- Faz 2 tarzı sonu gelmeyen kabuk ayrıştırıcı yarışına girmek; güvenliği ayrıştırıcının kusursuzluğuna bağlamak.
- Kapı eksik kurulduğunda sessizce açık çalışmak (fail-open). Zorlama altyapısı yoksa harness **kapalı** davranır.
- Erişilemeyen bir bağımlılıkta (jev, inceleyici) sessizce adım atlamak.
- Günlük işi gereksiz sürtünmeye boğmak: kapılar yalnızca anlamlı sınırlarda (üretim kodu düzenleme, paket kurma, PR açma, merge, oturum bitirme) devreye girer.

## 3. Kısıtlar ve Doğrulanmış Platform Gerçekleri

Aşağıdakiler 2026-12-02 tarihli Claude Code dokümantasyonundan doğrulandı ve tasarımı belirler:

1. **Plugin sandbox/izin ayarı taşıyamaz.** Bunlar projenin `.claude/settings.json` (commit edilir), kullanıcı veya managed ayarlarında olmalıdır → bir `harness-init` kurulum adımı gerekir. Ayar öncelik sırası: managed > yerel proje (`settings.local.json`) > proje (`settings.json`) > kullanıcı (`~/.claude/settings.json`).
2. **Sandbox:** `sandbox.enabled`, `sandbox.filesystem.{allowWrite,denyWrite,denyRead}`, `sandbox.network.{allowedDomains,deniedDomains}`, `sandbox.excludedCommands`, `sandbox.allowUnsandboxedCommands: false`. `allowedDomains` dışındaki bir alan adı izin moduna göre kullanıcıya sorulur (manual/acceptEdits), reddedilir (auto/dontAsk) veya sorulmadan izin alır (bypassPermissions); `deniedDomains` ise her modda reddeder. SSH gibi proxy kullanmayan trafik de bu kurallara tabidir (Linux/WSL2'de izinli hosta bağlanabilir). `excludedCommands` içindeki komutlar sandbox dışında, tam ağ erişimiyle çalışır. Varsayılan olarak Bash yalnızca proje klasörüne ve geçici dizinlere yazabilir. `.claude/settings*.json`, `.mcp.json`, `.git/hooks` her zaman yazmaya kapalıdır. Göreli yolların `denyWrite` içindeki anlamı belgelenmemiştir.
3. **Hook'lar ve MCP sunucuları sandbox dışında çalışır.** Güvenilir yazar bunlardır.
4. **İzin kuralları:** `permissions.deny` önceliklidir. `Edit(...)` kuralı tüm dosya düzenleme araçlarını kapsar. Bash için bir sınır değildir (bunu sandbox sağlar). Kişi başına `Bash(dangerouslyDisableSandbox:true)` kuralı ile kaçış çağrıları reddedilebilir.
5. **Hook olayları:** PreToolUse (`permissionDecision: allow|deny|ask`, `updatedInput`), PostToolUse (MCP araçlarına `mcp__<sunucu>__<araç>` ile eşleşir; `tool_input` ve `tool_response` gelir), SubagentStop (`agent_type`, `last_assistant_message`, `agent_transcript_path`; engelleyebilir), Stop (`decision: block`, `stop_hook_active`; art arda 8 engelleme sınırı), SessionStart/UserPromptSubmit (`additionalContext`, 10.000 karakter sınırı).
6. **Subagent aracı `Agent`'tır** (`subagent_type`, `model`, `effort`, `isolation`, `prompt`). `updatedInput` ile modeli değiştirmek açıkça belgelenmemiştir → model zorlaması agent tanımında sabitlenir, düşürme girişimi reddedilir.
7. **Plugin agent'ları** `model`, `effort`, `tools` alanlarını kullanır; `hooks`, `mcpServers`, `permissionMode` alanlarını yok sayar.
8. **Plugin bağımlılıkları:** `plugin.json` içinde `dependencies`; başka marketplace'ten bağımlılık için kendi `marketplace.json`'ımızda `allowCrossMarketplaceDependenciesOn` gerekir.
9. Resmi LSP eklentileri: `typescript-lsp`, `csharp-lsp`, `swift-lsp`, `kotlin-lsp` (`claude-plugins-official`).
10. **Kurulum kapsamı:** Eklentiler `--scope project` ile kurulabilir; bu, projenin `.claude/settings.json` dosyasına `enabledPlugins` (ve gerekirse `extraKnownMarketplaces`) yazar ve eklenti yalnız o projede yüklenir. Plugin kendi `.mcp.json`'ında MCP sunucusu taşıyabilir; araç adları `mcp__plugin_<eklenti>_<sunucu>__<araç>` biçimindedir. `disableAllHooks: true` ayarı tüm hook'ları kapatır.

Ortam: `bash`, `git`, `gh` (oturum açık), `python3 >= 3.10`, `node >= 20`, `jq`; Linux ve WSL2'de `bubblewrap` ve `socat` (yoksa Claude Code Bash'i sandbox'sız çalıştırır). `jev` için `TYPESAFE_API_KEY`, yedek inceleyici için OpenRouter API anahtarı.

## 4. Değerlendirilen Yaklaşımlar

| Yaklaşım | Artı | Eksi | Karar |
| :--- | :--- | :--- | :--- |
| **A. Yalnızca hook'lar + güçlü kabuk ayrıştırıcı** (AGY modeli) | En az sürtünme, sandbox gerekmez | Damga ajan tarafından uydurulabilir; bypass yarışı sürer | Elendi |
| **B. Gözlem + güvenilir yazar + sandbox (yerel katmanlar 1–3)** | Yerelde kabuk hileleriyle aşılamaz | Yerel ayarları elle değiştiren biri dışarıda kalır | C'nin alt kümesi |
| **C. B + uzak repo kapısı + CI** | Ajan `main`'e kapılardan geçmeden ulaşamaz | Her repoda CI workflow; Bash'ten GitHub'a erişim yok | **Seçildi** (kullanıcı) |

**4. katmanın biçimi:** İlk tasarımda 4. katman GitHub ruleset + zorunlu durum kontrolüydü. Kullanıcı ücretli GitHub planı kullanmıyor ve hem public hem private repolarda çalışacak; ücretsiz planda private repolarda ruleset ve branch protection yok. Bu yüzden 4. katman ajanın GitHub'a ulaştığı yola taşındı (6.7): Bash sandbox'ında GitHub ağ erişimi yok, push/PR/merge yalnızca harness MCP araçlarıyla. Public repolarda ruleset ek güvence olarak açılır; private ücretsiz repolarda `main`'e kapı dışı gelen commit'ler bir Action tarafından tespit edilip revert PR'ı açılır.

## 5. Kullanıcının Verdiği Kararlar

1. **`jev` zorunlu**, sıfır yedek kuralı: erişilemezse durulur, `harness-doctor` önerilir.
2. **Çekirdek yalın yeniden yazılır**; AGY'ye özgü katmanlar taşınmaz (bkz. 2.2).
3. **Swarm ve kota bekleme yok.**
4. **Spec/plan ve TDD incelemesi çapraz modelle** yapılır. Erişilemediğinde **OpenRouter'daki en güçlü ücretsiz modellerden biri** kullanılır (kullanıcının API anahtarı var). **Kodun ücretsiz modellere gönderilmesi kabul**; veri saklama politikasına göre filtreleme yapılmaz.
5. **Yaklaşım C**, 4. katman "uzak repo kapısı" biçiminde (bkz. 4 ve 6.7). Ücretli GitHub planı yok; hedef repolar public veya private olabilir.
6. **Şimdilik tek kullanıcı.** Ekip kurulumu ve anahtar dağıtımı v1'de yok.
7. **Harness Seviye II** tanımına uygun çalışır; **canlıya alma kapsam dışı**.
8. **Belirsizlik kapısı teknik ve teknik olmayan tüm soruları kullanıcıya sorar.**
9. **Onay noktaları otomatikleştirilmez, kullanıcıya sorulur** ("kontrol bende olsun").
10. **Proje bazında kurulum:** Harness Claude Code'a global (kullanıcı kapsamında) değil, her projeye ayrı kurulur. Eklenti ve bağımlılıkları projenin `.claude/settings.json` dosyasında etkinleştirilir; harness yalnız etkinleştirildiği projelerde çalışır (bkz. 6.8, 6.9.2).

## 6. Mimari

### 6.1. Dört Zorlama Katmanı

```mermaid
flowchart TD
    Agent["Claude ana ajanı"] -->|araç çağrısı| Pre["Katman 3: PreToolUse niyet kapıları<br/>(main kilidi, PR/merge/push, paket kurulumu, rota şartı)"]
    Agent -->|gerçek eylem| Obs["Katman 1: Gözlem<br/>PostToolUse (jev, context7), SubagentStop (denetçiler), harness MCP (inceleme)"]
    Obs --> Writer["Katman 2: Güvenilir yazar<br/>(hook + harness MCP, sandbox dışı)"]
    Writer --> State[("Özel durum deposu<br/>~/.local/state/alps-cc-harness/...")]
    State --> Pre
    State --> Stop["Stop / SubagentStop kapıları"]
    Writer --> Att["İmzalı attestation (commit edilir)<br/>.harness/attestations/&lt;branch&gt;.json"]
    State --> Gw["Katman 4: Uzak repo kapısı<br/>harness_push / harness_pr_create / harness_pr_merge"]
    Gw -->|kapılar geçtiyse| GH[("GitHub")]
    Att --> CI["CI 'harness-gates' (her PR)<br/>+ public: ruleset / private: main koruma Action'ı"]
    GH --> CI
    Sandbox["Bash sandbox: durum deposu yazmaya, anahtarlar okumaya,<br/>github.com ağ erişimine kapalı"] -.korur.-> State
    Sandbox -.engeller.-> GH
```

1. **Gözlem:** Skill'de tavsiye olarak yazan her adım, Claude Code'un gördüğü gerçek bir olaya bağlanır (MCP çağrısı, subagent bitişi, harness MCP aracı). Olay olmadan kayıt olmaz.
2. **Güvenilir yazar:** Damgaları yalnızca hook'lar ve harness MCP sunucusu yazar. Ajanın damga yazan bir komutu yoktur.
3. **Niyet kapıları:** Yalın PreToolUse kontrolleri dikkatsizliği yakalar ve damga şartlarını uygular.
4. **Uzak repo kapısı:** Bash'in GitHub'a ağ erişimi yoktur (`deniedDomains`); push, PR açma, merge ve fetch/pull yalnızca kapıları kendisi doğrulayan harness MCP araçlarıyla yapılır. CI her PR'da deterministik kapıları yeniden hesaplar. Public repolarda ruleset, private ücretsiz repolarda `main` koruma Action'ı ek güvencedir.

### 6.2. Durum ve Attestation

- **Özel durum deposu:** `${XDG_STATE_HOME:-~/.local/state}/alps-cc-harness/<repo-id>/<branch-slug>/` — proje klasörü dışında olduğu için sandbox varsayılanıyla Bash'e yazmaya kapalıdır; ayrıca `harness-init` bu yolu `sandbox.filesystem.denyWrite` ve `permissions.deny Edit(...)` kurallarına ekler. İçerik: `route.json`, `context7.json`, `canon-pass.json`, `security-pass.json`, `tdd-pass.json`, `tests-pass.json`, `mutation-pass.json`, `ui-pass.json`, `spec-plan-review.json`, `clarifications.json`, `oracle.json` (+ `oracle-history/`), `config-approval.json`, `pr-audit-pending.json`, `pr-audit.json`; ayrıca ayrıntılı inceleme kayıtları (`*-review.json`). Yazımlar atomik (`tmp + rename`) ve dosya kilitli.
- **`codeTreeSha`:** AGY ile aynı tanım — `git ls-tree -r HEAD` çıktısından `docs/walkthroughs/`, `docs/parking-lot.md` ve `.harness/attestations/` satırları çıkarılıp `git hash-object --stdin`. Damga, üretildiği andaki `codeTreeSha`'yı taşır; kod değişirse damga bayatlar.
- **Attestation:** PR açılmadan önce harness MCP aracı `harness_attest`, geçerli damgaların özetini `.harness/attestations/<branch-slug>.json` olarak çalışma ağacına yazar (verdict'ler, `codeTreeSha`, sağlayıcı/model, zaman, inceleme çıktısının SHA-256'sı). Ajan bu dosyayı commit eder. Her dal kendi dosyasını kullandığı için `main`'i feature dalına merge etmek çakışma üretmez; birikmiş eski dosyalar `entropy-sweep` ile temizlenebilir.
- **Attestation koruması (benim kararım):** Repo içindeki yollar sandbox `denyWrite` ile kapatılmaz, çünkü bu `git checkout/merge/rebase/stash` işlemlerini bozar. Koruma: `Edit` deny kuralı + PreToolUse Edit kapısı + **HMAC imzası**. Bütünlüğün asıl güvencesi imzadır; ajan dosyayı Bash ile değiştirebilir ama geçerli imza üretemez.
- **İmza:** HMAC-SHA256. Anahtar `~/.config/alps-cc-harness/keys/<repo-id>` dosyasındadır (izin 600); sandbox `denyRead` + `Read` deny ile ajana kapalıdır. Aynı anahtar ilgili repoda `HARNESS_ATTEST_KEY` GitHub secret'ı olarak durur; CI imzayı doğrular. Tek kullanıcı olduğu için anahtar repo başına bir kez `harness-init` ile üretilir ve secret'a kullanıcı onayıyla `gh secret set` ile yazılır; ekip dağıtımı yoktur.

### 6.3. Hook Tablosu

| Olay | Matcher | Görev |
| :--- | :--- | :--- |
| `SessionStart` | — | Zorlama altyapısını doğrula (sandbox açık mı, deny kuralları, git hook'ları, `jev` ve inceleyici erişimi). Eksikse `enforcement: off` kaydet ve uyarı enjekte et. Dal, rota, kanon durumu, bekleyen damgalar ve kuralların özetini (`≤ 10.000` karakter) enjekte et. |
| `UserPromptSubmit` | — | Geçerli dalda rota yoksa `jev_classify` hatırlatması enjekte et. |
| `PreToolUse` | `Edit\|Write\|MultiEdit\|NotebookEdit` | (a) `enforcement: off` → üretim dosyası düzenlemesini reddet. (b) `main/master/trunk` üzerinde doküman dışı düzenlemeyi reddet (`docs/superpowers/`, `docs/adr/`, `docs/canon/`, `docs/parking-lot.md` serbest). (c) Korumalı yollar: durum deposu, `.harness/attestations/`, `.claude/**`, `.mcp.json`, `.git/**`, `.githooks/`, harness CI workflow dosyaları → reddet; karşılaştırma büyük/küçük harf duyarsızdır (macOS) ve hem sözcüksel yol hem `realpath` denetlenir. (d) Detached HEAD'de üretim düzenlemesi reddedilir. (e) Rota şartı: rota yoksa üretim kodu düzenlemeyi reddet; `full_project` ise spec + plan + `spec-plan-review` PASS olmadan, `small_change` ise plan olmadan reddet; `pr_review` ve `entropy_sweep` rotalarında üretim düzenlemesi reddedilir. (f) Seviye II (6.13): açık veya güncel olmayan belirsizlik kaydı varken; `small_change`/`full_project`'te kabul testleri mühürlenmeden üretim düzenlemesi reddedilir; mühürlü kabul testi dosyalarına düzenleme reddedilir. Sıra: rota → belirsizlik → spec-plan incelemesi → kahin. |
| `PreToolUse` | `Bash` | `enforcement: off` → reddet (onarım komutuyla). Yalın ayrıştırıcı (bkz. 6.6): korunan dalda veya detached HEAD'de commit, yerel merge/rebase/reset, korunan dalı yeniden yazan `checkout -B`/`switch -C`/`branch -f`/`fetch . x:main`, `--no-verify`, `core.hooksPath` değişikliği → reddet. Paket kurulumu → o paket için `context7` kaydı yoksa ve paket lockfile'da zaten kilitli değilse reddet. `git push`, `gh pr ...`, `gh api` → ağ zaten kapalı olduğu için anlaşılır bir yönlendirme mesajıyla reddet ("`harness_push` / `harness_pr_create` kullanın"). (Geçiş: Faz B'de `harness_pr_create` henüz yokken `gh pr create` Bash'te PR kapısından geçirilir ve bekleyen denetim PostToolUse(Bash) ile kaydedilir; Faz C bu yolu kaldırır.) |
| `PreToolUse` | GitHub MCP yazma araçları (ör. `mcp__.*github.*__(create_pull_request\|merge_pull_request\|push_files\|create_or_update_file\|delete_file\|create_branch\|update_pull_request_branch)`) | Reddet; okuma araçları serbest. Tam araç adları uygulama sırasında eklentiden doğrulanır; matcher sunucu adına değil araç adına göre geniş tutulur. |
| `PreToolUse` | `Agent` | Harness agent'larında (`canon-auditor`, `security-reviewer`, `pr-auditor`, `oracle-author`) `opus` dışında bir `model` parametresi verilirse reddet (agent tanımındaki model kullanılır); prompt'ta verdict dikte eden ifadeler (ör. "PASS ver") varsa reddet (en iyi çaba). |
| `UserPromptSubmit` (ek görev) | — | Kullanıcının son mesajını oturum durumuna kaydet (rota doğrulaması için). |
| `PostToolUse` | `mcp__plugin_alps-cc-harness_jev__jev_classify` | Rota kaydı (bkz. 6.9.1). `jev` sunucusu eklentiyle birlikte gelir (6.11). |
| `PostToolUse` | `AskUserQuestion` | Belirsizlik sorularının yanıtlarını `clarifications.json`'a işle (6.13.1). |
| `PostToolUse` | `harness_pr_create` | Açılan PR'ın `pr-audit-pending.json` kaydına oturum kimliğini (`session_id`) yazar. |
| `PostToolUse` | context7 araçları | Sorgulanan kütüphane adını (`resolve-library-id` girdisindeki ad), kütüphane kimliğini ve kimlikte varsa sürümü `context7.json`'a ekle. Hata dönen çağrılar kaydedilmez. |
| `SubagentStop` | harness agent'ları | Denetçiler: `last_assistant_message` içindeki zorunlu JSON verdict bloğunu ayrıştır; şema geçerliyse ilgili damgayı yaz (`canon`, `security`) veya `pr-audit-pending`'i temizle (`pr-auditor`). `oracle-author`: kahin bloğunu ayrıştır, kabul testlerinin commit'li ve kırmızı olduğunu güvenilir koşucuyla doğrula, `oracle.json` mührünü yaz (6.13.2). Blok yoksa, bozuksa veya doğrulama başarısızsa engelle ve agent'tan düzeltmesini iste. |
| `Stop` | — | `pr-audit-pending` varsa `decision: block` (yalnızca PR'ı açan oturum için; `session_id` ile ayrım). Döngü koruması harness'ın kendi sayacıdır: aynı bekleyen denetim için art arda en fazla 3 engelleme (platformun 8 sınırının altında); `stop_hook_active` yalnız bilgi amaçlı okunur. Sonrasında `SessionStart` bekleyen denetimi uyarı olarak gösterir. |

### 6.4. Harness MCP Sunucusu (plugin içinde, stdio, yalnız stdlib Python)

Sandbox dışında çalışan güvenilir yürütücü. **Yol kısıtı:** Araçların isteğe bağlı `path` parametresi yalnızca oturumun proje dizinini (`CLAUDE_PROJECT_DIR`) ve o reponun `git worktree list` ile kayıtlı worktree'lerini kabul eder; aksi halde hata döner. Sunucu ve hook'lar git'i güvenli ayarlarla çağırır (`-c core.hooksPath=/dev/null -c core.fsmonitor=false -c core.sshCommand=false -c diff.external= -c protocol.ext.allow=never`, `--no-ext-diff --no-textconv`), repodaki hook ve yapılandırma kodunu sandbox dışında çalıştırmaz. Ajan sandbox içinden `.git/config`'e yazabildiği için, repo yerel yapılandırmasında komut çalıştırabilen bir anahtar (`core.fsmonitor`, `filter.*`, `diff.*.command`, `include.path`, `credential.helper`, `url.*.insteadOf`, `remote.*.pushurl` vb.) bulunursa zorlama `off` olur ve araçlar hata döner; Bash kapısı bu anahtarların yazılmasını reddeder. Uzak araçlar `origin`'in `harness init`'te kaydedilen GitHub reposu olduğunu her çağrıda doğrular. Sunucunun başlattığı alt süreçlere (testler, mutasyon, `impeccable`) anahtar içeren ortam değişkenleri geçirilmez. Araçlar:
- `harness_review(kind: "spec-plan" | "tdd")` — incelenecek dosyaları ajandan almaz, kendisi belirler (spec-plan: dalda değişen tüm `docs/superpowers/{specs,plans}/*.md`; tdd: dal diff'i ve değişen test dosyalarının içeriği); çapraz model incelemeyi çalıştırır (6.5), sonucu `spec-plan-review.json` veya (temizse) `tdd-pass.json` olarak damgalar, bulguları ajana döner.
- `harness_clarify(note?)` ve `harness_clarify_add(question, why)` — belirsizlik kapısı (6.13.1).
- `harness_run_tests()` — `.harness/config.json`'daki birim ve kabul testi komutlarını güvenilir koşucuda (6.4.1) çalıştırır; ikisi de geçerse `tests-pass.json` yazar.
- `harness_mutation_check()` — mutasyon aracını güvenilir koşucuda çalıştırır, skoru değişen üretim dosyaları için hesaplar; eşik üstündeyse `mutation-pass.json` yazar (6.13.2).
- `harness_oracle_reseal()` — kabul testi mührünü kaldırır; yalnız spec/plan mühürden sonra değiştiyse çalışır. `harness-init` bu aracı `permissions.ask` listesine ekler.
- `harness_ui_check()` — koşullu UI kapısı: `impeccable`'ı repo dışındaki güvenilir bir yoldan (yapılandırılmış mutlak yol veya global kurulum; `node_modules/.bin` değil) `detect --json -- <dosyalar>` ile çalıştırır (`DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=off`), `P0=0, P1=0` ise `ui-pass.json` yazar.
- `harness_status()` — rota, damgalar, bayat olanlar, PR için eksikler.
- `harness_attest()` — 6.2'deki attestation dosyasını üretir.
- `harness_sync(op: "fetch" | "pull", ref?)` — uzak repodan okuma.
- `harness_push()` — yalnız mevcut dalı push eder; `main/master/trunk`'a, detached HEAD'e ve force push'a izin vermez.
- `harness_pr_create(title, body, base?)` — `verify-pr-stamps` (damgalar güncel, attestation commit'li ve imzalı, walkthrough tam, çalışma ağacı temiz) geçerse PR'ı `gh` ile açar ve `pr-audit-pending.json` yazar.
- `harness_pr_merge(number)` — `pr-auditor` tamamlanmış, PR'ın CI kontrolleri (`harness-gates` dahil) yeşil ve attestation PR başındaki commit'le eşleşiyorsa merge eder. `harness-init` bu aracı `permissions.ask` listesine ekler: her merge kullanıcı onayı ister.

`permissions.ask` dışındaki harness araçları `harness-init` ile `permissions.allow` listesine yazılır; böylece her çağrıda izin sorulmaz ve reddedilen bir izin akışı kesmez.

#### 6.4.1. Güvenilir Koşucu ve Repo Yapılandırması

- **Repo yapılandırması:** `.harness/config.json` (commit edilir) test, kabul testi ve mutasyon komutlarını, kabul testi yollarını, mutasyon eşiğini ve OpenRouter model tercihini tutar. Dosya taban daldakiyle aynı değilse kullanıcının yazdığı `/harness-config-approve` komutuyla onaylanmalıdır. Bu dosyayı okuyan her araç (inceleme, belirsizlik, testler, mutasyon, kahin mührü) onaysız bir yapılandırmayla çalışmaz; dosya hiç yoksa varsayılanlar kullanılır, test ve mutasyon araçları ise yapılandırma ister.
- **Güvenilir koşucu:** Ajanın yazdığı kod (testler, mutasyon) harness MCP sunucusu veya hook tarafından `sandbox-exec`/`bwrap` içinde, durum deposu ve anahtar dizinlerine erişimsiz, anahtar içermeyen bir ortamla çalıştırılır. Yasak yollar hem sözcüksel hem `realpath` biçimleriyle verilir.

Bu araçlar kullanıcının `gh` oturumunu kullanır (MCP sandbox dışında çalıştığı için erişebilir). Damga yazan ve GitHub'a yazan başka bir yol yoktur. `stamp-gate.sh`'nin AGY'deki `canon/security/tdd --verdict PASS` alt komutları **taşınmaz**.

### 6.5. Çapraz Model İnceleme

1. **Birincil: `agy -p`** (salt-okunur plan modu). Spec/plan → `gemini-4-carbon-high`; TDD → `gemini-4-neon-medium`. (Kullanıcı CLI'ı açıkça seçmedi; mevcut kullanımı nedeniyle benim önerim.)
2. **Yedek: OpenRouter ücretsiz modeli** (veri saklama politikasına göre filtre yok; kullanıcı kararı). `agy` kurulu değil, oturum yok, kota/rate-limit, ağ hatası veya zaman aşımında devreye girer. Model seçimi: yapılandırmadaki sıralı tercih listesi (`config.json: review.openrouter.preferred`) → çalışma anında OpenRouter `/api/v1/models` sorgulanır, fiyatı 0 olanlardan listede ilk erişilebilen seçilir; liste boşsa veya hiçbiri yoksa en büyük bağlam penceresine sahip ücretsiz model. Seçim ve gerekçe damgaya yazılır.
3. **İkisi de yoksa:** kapı kapalı kalır, sebep ajana ve kullanıcıya bildirilir.
4. **Anahtar:** `OPENROUTER_API_KEY` ya da `~/.config/alps-cc-harness/openrouter-key` (izin 600). Repoya ve loglara asla girmez; `harness-doctor` yalnızca varlığını denetler.
5. **Girdi/çıktı sözleşmesi:** İnceleme prompt'u diff'i (TDD) veya hedef dokümanları (spec-plan) içerir ve yalnızca belirli bir JSON şemasıyla yanıt ister (`verdict`, `critical`, `important`, `findings[]`). Şemaya uymayan yanıt bir kez yeniden denenir, sonra kapı kapalı kalır.

### 6.6. Yalın Bash Ayrıştırıcısı

Amaç dikkatsizliği yakalamaktır; güvenlik sınırı değildir (sınır = sandbox + güvenilir yazar + CI). Kapsam: `&&`, `||`, `;`, `|`, alt kabuk `( )` ve `{ }` grupları, `bash/sh/zsh -c` bir seviye (birleşik bayraklar `-lc`, `-ec` dahil), komut adının `basename`'i (`/usr/bin/git` = `git`), `cd`/`git -C` ile çalışma dizini takibi, `env` önekleri, tırnaklar. `eval`, `source`, `-c`'siz kabuk çağrısı, komut konumunda değişken (`$G commit`), `xargs` ve `find -exec` her zaman `ask` döner. Diğer karmaşık sözdiziminde (komut ikamesi, heredoc) içerikte `git`/`gh` geçiyorsa `ask` döner — reddetmez, kullanıcıya sorar. AGY'deki `harness_core.py` ayrıştırıcısı başlangıç referansıdır, ancak Faz 2 sertleştirmesi taşınmaz.

### 6.7. Uzak Repo Kapısı, Git ve Sunucu Tarafı

- **Ağ kapısı:** `harness-init`, GitHub alan adlarını `sandbox.network.deniedDomains` listesine yazar: `github.com`, `*.github.com` (`api`, `uploads`, `codeload`, `ssh`, `gist` dahil), `*.githubusercontent.com`. Ret listesi seçildi, çünkü izin listesinin dışında kalan bir alan adı kullanıcıya sorulur ve onaylanabilir; `deniedDomains` her izin modunda engeller. Paket kayıt sunucuları `allowedDomains`'e eklenebilir (sürtünme azaltma; güvenlik için gerekmez). `enforcement.check`, kullanıcı/proje/yerel ayarlarda `excludedCommands` içinde `git`, `gh` veya bir kabuk bulunmamasını ve `disableAllHooks` açık olmamasını da denetler. Böylece Bash'ten push, PR, merge ve GitHub API çağrısı işletim sistemi düzeyinde imkânsızdır. Uzak repo işlemleri 6.4'teki harness MCP araçlarıyla yapılır. GitHub dışı uzak repo (GitLab vb.) v1 kapsamı dışıdır.
- **Git hook'ları (ek savunma):** `harness-init`, repoya `.githooks/pre-commit` ekler ve `core.hooksPath=.githooks` ayarlar: `main/master/trunk` üzerinde commit'i reddeder. `.githooks/` sandbox ile kapatılmaz (dal değişimini bozar); `Edit` deny ile korunur, `SessionStart` ve `harness-doctor` içeriğini plugin'deki sürümün hash'iyle ve `core.hooksPath` ayarını doğrular, sapma varsa `enforcement: off`.
- **CI workflow (`.github/workflows/harness-gates.yml`, `harness-init` ile kopyalanır):** `pull_request_target` olayıyla çalışır; böylece workflow tanımı PR dalından değil taban daldan gelir ve PR içinde değiştirilerek etkisizleştirilemez. PR kodu çalıştırılmaz, yalnızca git verisi ve dosyalar okunur. PR'dan gelen değerler (`head_ref` vb.) `run:` satırına doğrudan değil, ortam değişkeniyle geçirilir. Şunları doğrular:
  - `.harness/attestations/<branch>.json` mevcut, imzası geçerli, `codeTreeSha` CI'ın yeniden hesapladığıyla eşleşiyor;
  - `canon`, `security` PASS (`critical = important = 0`); kod/betik değiştiyse `tdd` PASS; UI dosyası değiştiyse ve attestation'da UI kapısı etkinse `ui` PASS;
  - `docs/walkthroughs/*.md` diff'teki her dosyayı `Ne`/`Neden` ile kapsıyor, `≥ 2` Mermaid, sonda `## Teknik Terimler Sözlüğü`;
  - değişen Türkçe dokümanlar sözlük bölümüyle bitiyor.
  - Doğrulama mantığı plugin'deki Python paketiyle aynıdır; CI, public `aparlak88/alps-cc-harness` reposunu tam commit SHA'sıyla çeker (etiket değil; ek token gerekmez). SHA, `harness-init` sırasında kurulu eklentinin sürümünden yazılır.
- **Public repolar — GitHub ruleset (`main`):** PR zorunlu, `harness-gates` zorunlu durum kontrolü, force-push ve silme yasak. `harness-init` kullanıcı onayıyla `gh api` ile kurar; `harness-doctor` denetler.
- **Private ücretsiz repolar — `main` koruma Action'ı (`.github/workflows/harness-main-guard.yml`):** `main`'e her push'ta çalışır ve push'taki **tüm** commit'leri (`before..after`) denetler; bir commit, `harness-gates` kontrolü yeşil olan bir PR'ın merge commit'i değilse (veya attestation imzası geçersizse) otomatik bir revert PR'ı açar ve workflow'u başarısız işaretler (GitHub bildirimi). Action'ın kendi açtığı `harness-revert-*` dalından gelen ve yalnızca revert içeren PR'ların merge'ü geçerli sayılır (aksi halde revert'ün revert'ü döngüsü oluşur). Bu bir engelleme değil, tespit ve geri alma güvencesidir; asıl engel ağ kapısıdır.
- **Kapsam:** Hedef ajanın kendisidir. Kullanıcı kendi terminalinden veya GitHub arayüzünden her şeyi yapabilir; bu bilinçli bir insan eylemi sayılır.

### 6.8. `harness-init` ve `harness-doctor`

- **Kurulum (proje bazında):** Kullanıcı eklentiyi proje kapsamında kurar (`/plugin install alps-cc-harness@alps-cc-harness --scope project`). `harness-init` ayrıca projenin `.claude/settings.json` dosyasına `extraKnownMarketplaces` (harness marketplace'i) ve `enabledPlugins` (`alps-cc-harness`, `superpowers`, `context7`) girdilerini yazar; böylece repo klonlandığında aynı eklentiler aynı projede etkinleşir. Kullanıcı kapsamında hiçbir şey yazılmaz; kullanıcı düzeyindeki dosyalar yalnızca anahtarlar (`~/.config/alps-cc-harness/`, `~/.config/typesafe/key`) ve repo başına durum deposudur.
- **`/harness-init` (slash komutu + betik):** Projeye `.claude/settings.json` zorlama bloğunu yazar/birleştirir (sandbox açık, `allowUnsandboxedCommands: false`, `deniedDomains` (GitHub), `denyWrite`/`denyRead` yolları, `permissions.deny`: `Edit` korumalı yollar, `Read` anahtar dizinleri (tüm `~/.config/alps-cc-harness/` ve `~/.config/typesafe/`), `Bash(dangerouslyDisableSandbox:true)`; `permissions.allow`: yalnızca `jev_classify` aracı, böylece rota sınıflandırması her seferinde izin sormaz ve reddedilen bir izin oturumu rotasız bırakmaz), git hook'unu ve CI workflow'larını kurar, attestation anahtarını üretip secret'a yazar, repo public ise ruleset'i, private ise `main` koruma Action'ını kurar. İdempotenttir; eklenti yeni zorunlu kurallar getirdiğinde (ör. Faz B'nin `permissions.ask` kuralı) kurulu repolarda yeniden çalıştırılır, o zamana dek `SessionStart` ve `harness-doctor` zorlamayı `off` gösterip bu komutu önerir. `settings.json` ve `.claude/` dosyaları sandbox ve deny ile korunduğu için ajan sonradan gevşetemez. `harness init` kullanıcı tarafından kendi terminalinde çalıştırılır (`python3 <plugin-kökü>/bin/harness init`); sandbox açıldıktan sonra ajan ayar dosyalarına zaten yazamaz. `/harness-init` slash komutu ve `SessionStart` tam komut yolunu gösterir.
- **`harness-doctor`:** araçlar, Python sürümü, sandbox ve deny kuralları, git hook'ları, CI dosyası, ruleset, `jev` + `TYPESAFE_API_KEY`, `agy` erişimi, OpenRouter anahtarı ve o an seçilecek ücretsiz model, sandbox arka ucu (macOS'ta `sandbox-exec`, Linux/WSL2'de `bwrap` ve `socat`; eksikse FAIL), mutasyon aracı, bağımlı eklentilerin **projenin** `.claude/settings.json` `enabledPlugins` girdisinde etkin olması, yerel/kullanıcı ayarlarında harness'ı veya hook'ları kapatan (`enabledPlugins: false`, `disableAllHooks`) ya da sandbox'ı delen (`excludedCommands`) girdiler. Metin ve `--json` çıktısı; eksiklerde kopyala-yapıştır onarım komutları.
- **Ayar kapsamı sorunu:** Göreli `denyWrite` yolları belgelenmediği için `harness-init` mutlak yolları kullanıcıya özel `.claude/settings.local.json`'a yazar; commit edilen `settings.json`'da yalnızca yol bağımsız kurallar durur. `SessionStart` ikisini de doğrular.

### 6.9. Rotalar ve Akış

```mermaid
flowchart TD
    S(["Oturum"]) --> SS["SessionStart: zorlama + bağlam"]
    SS --> J["jev_classify (PostToolUse → route.json)"]
    J -->|quick_fix| QF["Dal aç"]
    J -->|bug_investigation| BI["superpowers:systematic-debugging (kök neden)"]
    J -->|small_change| SC["Dal aç → plan (≤ 5 görev, AC-n) commit"]
    J -->|full_project| FP["brainstorming → ADR → Spec → writing-plans (main'de, commit'siz)"]
    FP --> BR["git switch -c feat/* → spec/plan commit"]
    SC --> CL
    BR --> CL["harness_clarify → AskUserQuestion [C-n] → yanıtlar spec/plan'a, commit (açık soru kalmayana dek)"]
    QF & BI --> CLQ["harness_clarify (istek = jev'e verilen kullanıcı mesajı)"]
    CL --> RV["harness_review spec-plan (çapraz model; full_project)"]
    CL -->|small_change| OR
    RV --> OR["oracle-author → kabul testleri (kırmızı, mühürlü)"]
    OR --> WT["(isteğe bağlı) bu daldan worktree → SDD/TDD"]
    CLQ --> IMP["TDD"]
    WT & IMP --> RT["harness_run_tests + harness_mutation_check"]
    RT --> PR1["pre-pr-readiness: walkthrough"]
    PR1 --> AUD["canon-auditor + security-reviewer (SubagentStop → damga)"]
    AUD --> TDD["harness_review tdd → tdd-pass"]
    TDD --> UI["(koşullu) harness_ui_check"]
    UI --> AT["harness_attest → commit"]
    AT --> PU["harness_push"]
    PU --> GH["harness_pr_create (verify-pr-stamps)"]
    GH --> STOP["Stop kapısı: pr-auditor bekleniyor"]
    STOP --> PA["pr-auditor (SubagentStop → pending temizlenir)"]
    PA --> CI["CI harness-gates yeşil"]
    CI --> MG["harness_pr_merge"]
```

**Spec'ten dala geçiş:** `main`'de commit yasak olduğundan spec ve plan `main`'de commit'lenmeden yazılır, `git switch -c feat/<ad>` ile commit'lenmemiş halleriyle yeni dala taşınır ve orada commit edilir. Worktree gerekiyorsa bu feature dalından açılır. Rota şartındaki "spec/plan değişti" kontrolü silinmiş dosyaları saymaz. Belirsizlik yanıtları spec/plan'a işlenip commit edildikten sonra `harness_clarify` yeniden çalışır; `harness_review spec-plan` belirsizlik kaydı güncel olduktan sonra çalıştırılır (yanıtlar spec'i değiştirir ve inceleme damgasını bayatlatır). ADR'ler `docs/adr/` altında yazılır.

#### 6.9.1. Rota Yaşam Döngüsü (benim kararım)

- **Doğrulama:** `jev_classify` (jev-mcp 0.5.1) girdisi `state` (değerlendirilecek içerik), `question` (modelin gördüğü tek talimat), `options` (seçenek adı → açıklama eşlemi), isteğe bağlı `add_none` (varsayılan `true`, eşleşme yok seçeneği ekler) ve `act_above`'dur. PostToolUse hook'u kanonik çağrıyı şart koşar: `options` tam olarak altı rotayı (`quick_fix`, `bug_investigation`, `small_change`, `full_project`, `pr_review`, `entropy_sweep`) `config.JEV_OPTIONS`'taki açıklamalarıyla birebir içerir; `question` `config.JEV_QUESTION`'a birebir eşittir; `act_above` yoksa ya da `0.80` ise, `add_none` yoksa ya da boolean ise kabul edilir. `state` bir metin olmalı, `UserPromptSubmit`'te kaydedilen kullanıcı mesajını içermeli ve ondan en fazla 64 karakter uzun olmalıdır. `question` ve seçenek açıklamaları da yönlendirici metin olduğundan ajan ne mesajı yönlendirici bir metne gömebilir ne de soruyu veya açıklamaları değiştirebilir. Kanonik çağrı `SessionStart` bağlamında ve "No route yet" hatırlatmasında aynen gösterilir. Slash komutları son mesaj olarak kaydedilmez. Uymazsa rota kaydedilmez ve ajana nedeni bildirilir.
- **Sonuç:** Yanıttaki `choice` ve `confidence` okunur (`structuredContent` ya da `content` metnindeki aynı JSON); `isError` → kayıt yok. `choice` eşleşme yok seçeneğiyse (`none_option`, yoksa `none`) en ağır ve güvenli rota `full_project` kaydedilir. `action` alanı yalnız bilgi amaçlıdır; güven `< 0.80` → `full_project`. `route.json` kullanıcı mesajını `state` alanında saklar.
- **Bağlama:** Rota önce oturuma (`session_id`) kaydedilir; o oturumda rotası olmayan bir feature dalında ilk kapı kontrolünde o dala bağlanır ve oturum rotası "bağlandı" olarak işaretlenir. Bağlanmış bir oturum rotası ikinci bir dala kopyalanmaz; yeni dal yeni `jev_classify` ister. Detached HEAD ve korunan dallara bağlama yapılmaz. Dalda rota zaten varsa korunur.
- **Yalnızca yukarı:** Yeniden sınıflandırma rotayı yalnızca daha ağır bir rotaya taşıyabilir (`quick_fix < bug_investigation < small_change < full_project`). Daha hafif sonuç uygulanmaz, `pendingDowngrade` olarak kaydedilir. Düşürme yalnızca kullanıcının yazdığı `/harness-route <rota>` komutuyla olur: `UserPromptSubmit` hook'u bu komutu kullanıcının prompt'unda görünce uygular. (Hook `ask` yanıtı kullanıcının onay verip vermediğini harness'a bildirmediği için bu yol seçildi; ajan kullanıcı adına prompt yazamaz.)

#### 6.9.2. Etkinleşme

Harness yalnızca eklentinin etkinleştirildiği projelerde yüklenir (proje kapsamlı kurulum, 6.8). Yüklendiği projede, `.claude/settings.json` dosyasında `harness-init`'in yazdığı işaret kuralı (`permissions.deny` içinde `Edit(.harness/attestations/**)`) varsa **etkindir**. Bu dosya sandbox tarafından her zaman yazmaya kapalı ve Edit kapısıyla korunduğu için ajan harness'ı kapatamaz. İşaret yoksa harness **pasiftir** (kapılar izin verir) ve `SessionStart` `harness init` komutunu önerir. AGY'deki `.harness-ignore` kaçışı taşınmaz (ajan tarafından oluşturulabilir).

`pr_review` ve `entropy_sweep` sınıfları ilgili skill'e yönlenir ve üretim kodu kapısı açmaz: bu rotalarda üretim kodu düzenlemesi reddedilir. Entropy taramasının bulduğu her temizlik ayrı bir iş olarak yeniden sınıflandırılır (çoğunlukla `quick_fix`) ve kendi kapılarından geçer (kullanıcı kararı, 2026-12-03).

### 6.10. Bileşenler (taşıma haritası)

| AGY | CC | Not |
| :--- | :--- | :--- |
| `plugin.json` | `.claude-plugin/plugin.json` + `.claude-plugin/marketplace.json` | Repo aynı zamanda tek eklentili marketplace'tir. |
| `hooks.json` | `hooks/hooks.json` | 6.3 tablosu. |
| `scripts/lib/harness_core.py` (7.6k) | `lib/alps_harness/` (Python paketi, stdlib) | Modüller: `state`, `gitinfo`, `treesha`, `shellparse`, `gates`, `walkthrough`, `review`, `attest`, `doctor`, `init`. |
| `stamp-gate.sh` | `harness` CLI (`bin/`) yalnızca salt-okunur/yardımcı alt komutlar (`status`, `verify-pr-stamps`, `doctor`, `init`) + harness MCP | Damga yazan alt komut yok. |
| `run-quiet.sh`, `mobile-logs.sh` | Aynen taşınır (`bin/`) | |
| `agents/*.md` (3) | `agents/*.md` (4: + `oracle-author`) | `model: opus`, `effort: max` (security, pr-auditor), `high` (canon, oracle-author); denetçilerin çıktısının sonunda zorunlu JSON verdict bloğu, `oracle-author`'ınkinde kahin bloğu; `jev_*` araçları. |
| `skills/*` (11) | `skills/*` | Swarm, Gemini, `run_workflow`, `claude -p`, `stamp-gate --verdict` bölümleri çıkarılır; damgalama talimatları harness MCP araçlarına çevrilir. |
| `rules/AGENTS.md` + platform kuralları | `skills/harness-rules/` (+ platform alt dosyaları) ve `SessionStart` özeti | Platform kuralları ilgili dosya türleri düzenlenirken skill olarak yüklenir. |
| `mcp_config.json` (elle) | Eklenti bağımlılıkları + eklentinin `.mcp.json`'ı (`harness`, `jev`) + README | Bkz. 6.11. |
| `sidecars/`, swarm, kota | — | Taşınmaz. |

### 6.11. Eklenti ve MCP Bağımlılıkları

- **`dependencies` (zorunlu):** `superpowers`, `context7`.
- **Önerilen (doctor INFO, kurulum komutuyla):** `playwright`, `chrome-devtools-mcp`, `github`, `typescript-lsp`, `csharp-lsp`, `swift-lsp`, `kotlin-lsp`, `security-guidance`, `pr-review-toolkit`, `frontend-design`.
- **Eklentiyle gelen MCP:** `jev` (zorunlu) eklentinin `.mcp.json`'ında `${CLAUDE_PLUGIN_ROOT}/bin/run-jev-mcp.sh` ile tanımlanır; sarmalayıcı anahtarı `TYPESAFE_API_KEY` ortam değişkeninden veya `~/.config/typesafe/key` (izin 600) dosyasından okur ve sabitlenmiş sürümle `npx -y jev-mcp@<sürüm>` çalıştırır. `HTTPS_PROXY` tanımlıysa ve `NODE_USE_ENV_PROXY` ayarlanmamışsa `NODE_USE_ENV_PROXY=1` verir; Node'un yerleşik `fetch`'i proxy değişkenini başka türlü okumaz. Böylece `jev` de proje kapsamında gelir; elle `claude mcp add` gerekmez.
- **Marketplace dışı (README'de, `claude mcp add --scope project`):** `revenuecat` (yalnız RevenueCat projeleri), `XcodeBuildMCP` (iOS), `graphify` (opsiyonel; AGY'deki PR sonrası güncelleme v1'de yok, skill'lerde de yer almaz).
- Önerilen eklentiler de `--scope project` ile kurulur.
- Bağımlılık isimleri ve marketplace kimlikleri uygulama sırasında `claude plugin` ile doğrulanır.

### 6.12. Dil ve Doküman Kuralı

AGY ile aynı: kod, tanımlayıcılar ve kod içi dokümantasyon İngilizce; repo Markdown dokümanları (spec, plan, walkthrough, `docs/canon/{flows,lessons}.md`, README) Türkçe ve son `## ` bölümü `## Teknik Terimler Sözlüğü`. Walkthrough şablonu ve kanon şablonları aynen taşınır (yalnızca hook/komut adları güncellenir). Sözlük ve walkthrough kuralları hem `harness_pr_create` hem CI'da doğrulanır.

### 6.13. Seviye II: Belirsizlik Kapısı, Test Kahinleri ve Onay Noktaları

#### 6.13.1. Belirsizlik Kapısı (Clarification Gate)

- **Ne zaman:** Her rotada üretim kodu düzenlemesinden önce. `full_project`'te spec + plan üzerinde; `small_change`'de plan üzerinde; `quick_fix` ve `bug_investigation`'da kullanıcı isteği + kök neden notu üzerinde.
- **Nasıl:** `harness_clarify(note?)` (harness MCP; hedef dosyaları ajandan almaz, dalda değişen spec/plan dosyalarını kendisi belirler; spec/plan'ı olmayan rotalarda kullanıcı isteğini ajandan değil rota kaydındaki `state` alanından, yoksa oturumda kaydedilen son kullanıcı mesajından okur; ajanın `note` metni yalnız "doğrulanmamış ajan notu" etiketiyle eklenir) çapraz model inceleyiciyi (6.5 ile aynı sağlayıcı zinciri) **yalnızca belirsizlik avı** için çalıştırır: tanımsız terimler, çelişkiler, eksik kenar durumlar, ölçülemeyen kabul kriterleri, sessiz varsayımlar, teknik seçim belirsizlikleri. Çıktı `clarifications.json`: her soru için `id`, `soru`, `neden önemli`, `durum: open|answered`.
- **Kapı:** `open` soru varken üretim kodu düzenlemesi reddedilir (PreToolUse Edit).
- **Soru sormak gözlenir:** Ajan soruları kullanıcıya `AskUserQuestion` ile sorar. PostToolUse(`AskUserQuestion`) hook'u yanıtı alır ve sorulan metin hem `[C-n]` etiketini hem de kayıtlı soru metnini birebir (boşluk normalize edilerek) içeriyorsa maddeyi `answered` yapar ve yanıtı kaydeder. Ajan bir soruyu kendi kendine "yanıtlanmış" işaretleyemez.
- **Kapsam:** Teknik ve teknik olmayan tüm sorular kullanıcıya sorulur (kullanıcı kararı). Yanıtlar spec/plan'a işlenir; spec değişirse `harness_clarify` yeniden çalışır ve yeni sorular kapıyı tekrar kapatır.
- **Yürütme sırasında ortaya çıkan belirsizlik:** Ajan `harness_clarify_add(soru, neden)` ile yeni bir `open` madde açar; kapı yeniden kapanır, soru sorulup yanıtlanınca açılır. `pr-auditor` ve TDD incelemesi, spec'te karşılığı olmayan davranışları "kayıt dışı varsayım" bulgusu olarak raporlar (Important).

#### 6.13.2. Bağımsız Test Kahinleri (Test Oracles)

İnsan kod incelemesinin yerini alan doğrulama zinciri:

1. **Kabul kriterleri:** Spec/plan her davranış için numaralı, ölçülebilir kabul kriteri içerir (`AC-1`, `AC-2`...). Belirsizlik kapısı ölçülemeyen kriteri soru olarak açar.
2. **Kahin yazarı ayrı ajandır:** Yeni `oracle-author` subagent'ı, uygulama kodu yazılmadan **önce**, yalnızca spec/plan ve mevcut kod arayüzlerini okuyarak her `AC-n` için çalıştırılabilir kabul testleri yazar (konum: `tests/acceptance/` veya stack'e uygun eşdeğeri; her test `AC-n` etiketi taşır). Testler o an kırmızı olmalıdır; `oracle-author` testleri commit eder ve SubagentStop hook'u kabul testi komutunu güvenilir koşucuda çalıştırarak kırmızı olduklarını doğrular (komut başarıyla biterse mühür yazılmaz).
3. **Mühürleme:** `oracle-author` bittiğinde SubagentStop hook'u kabul testi dosyalarının hash'lerini `oracle.json` olarak damgalar. Bundan sonra bu dosyalara ana ajanın düzenlemesi PreToolUse Edit ile reddedilir. Değişiklik yalnızca spec değiştiğinde ve `oracle-author` yeniden çalıştığında olur: mühür, mühürleme anındaki spec/plan hash'lerini saklar; spec/plan sonradan değişirse mühür bayatlar (üretim düzenlemesi ve PR kapısı kapanır) ve yalnız o durumda `harness_oracle_reseal` çalışır. Mühür değişimi `oracle-history/` altında saklanır ve attestation'a yazılır.
4. **Kapsama eşlemesi:** Her `AC-n` en az bir kabul testiyle eşlenmiş olmalı (CI ve `harness_pr_create` doğrular).
5. **Doğrulama zinciri (PR kapısı):** kabul testleri yeşil + birim testler yeşil + mutasyon testi skoru eşik üstünde (değişen üretim dosyaları için; **dilden bağımsız**: araç ve rapor biçimi `.harness/config.json`'da tanımlanır, harness belirli bir dile bağlı değildir. Örnek araçlar: Stryker ailesi (JS/TS, .NET, Scala), PIT (JVM/Kotlin), mutmut (Python), Muter (Swift), cargo-mutants (Rust). Harness ortak rapor biçimlerini (mutation-testing-report şeması, PIT XML) dosya bazında süzer; sayaç veya yüzde basan diğer araçlar için kapsam komuta değişen dosya listesiyle verilir. Eşik `config.json`, başlangıç %70; araç yoksa veya yapılandırılmamışsa `harness-doctor` uyarır ve kapı kapalı kalır) + çapraz model TDD incelemesi + `canon-auditor` + `security-reviewer` + `pr-auditor`.
6. **Kahin bütünlüğü:** `pr-auditor`, kabul testlerinin spec'i gerçekten sınayıp sınamadığını (boş/totolojik assert, aşırı mock) ayrıca denetler.

#### 6.13.3. Onay Noktaları (kullanıcıya sorulur)

| Nokta | Mekanizma |
| :--- | :--- |
| Belirsizlik soruları (teknik + iş) | `AskUserQuestion` + `clarifications.json` |
| Spec/tasarım onayı (`full_project`) | superpowers brainstorming akışı |
| Daha hafif rotaya inme | Kullanıcının yazdığı `/harness-route <rota>` komutu |
| Tanınmayan/karmaşık kabuk sözdizimi | PreToolUse `ask` |
| Kabul testi mührünün yenilenmesi | `harness_oracle_reseal` aracı `permissions.ask` listesinde |
| Repo harness yapılandırması değişikliği | Kullanıcının yazdığı `/harness-config-approve` komutu |
| Merge | `harness_pr_merge` `permissions.ask` listesinde |

Kullanıcı kod, plan veya PR içeriği incelemez; yukarıdaki noktalarda karar verir.

## 7. Uygulama Fazları (önerim)

1. **Faz A — İskelet ve yerel zorlama:** plugin/marketplace manifesti, Python paketi iskeleti, `harness-init`, `harness-doctor`, `SessionStart`, Edit ve Bash kapıları (main kilidi, korumalı yollar), git hook'ları, rota kaydı (`jev` PostToolUse) ve rota şartı, test altyapısı.
2. **Faz B — Damgalar, denetim ve Seviye II:** `codeTreeSha`, durum deposu, harness MCP (`harness_review`, `harness_status`, `harness_clarify`), çapraz model inceleme + OpenRouter yedek, belirsizlik kapısı, `oracle-author` + kahin mührü + AC eşlemesi + mutasyon eşiği, denetçi agent'ları ve SubagentStop damgalama, walkthrough doğrulayıcı, Stop kapısı.
3. **Faz C — Uzak repo kapısı ve sunucu tarafı:** sandbox ağ izin listesi, `harness_sync/push/pr_create/pr_merge`, GitHub MCP yazma reddi, attestation + HMAC, `harness-gates` CI, ruleset (public) ve `main` koruma Action'ı (private), doctor kontrolleri.
4. **Faz D — Skill/kural taşıma:** 11 skill, platform kuralları, `run-quiet`, `mobile-logs`, koşullu UI kapısı, README (Türkçe).

Her faz kendi spec bölümüne referans veren ayrı bir plan ve PR'dır. **Dogfooding (benim kararım):** `alps-cc-harness` reposu kendi kapılarını, devreye girdikleri fazdan itibaren kullanır; Faz A PR'ı normal akışla açılır, Faz C'den sonra tüm PR'lar tam kapılardan geçer.

## 8. Uygulayıcıya Bırakılanlar

- Python modül sınırları, fonksiyon adları ve test çerçevesi (öneri: stdlib `unittest`, ek bağımlılık yok; CI'da Ubuntu + macOS).
- Durum dosyalarının tam JSON şemaları (6.2'deki alanlar zorunludur).
- Yalın ayrıştırıcının tam kapsamı (6.6'daki sınırlar içinde).
- `harness_review` prompt metinleri ve JSON şeması ayrıntısı.
- OpenRouter tercih listesinin başlangıç içeriği (uygulama anında güncel ücretsiz modellerden).
- `harness-init`'in mevcut `settings.json` ile birleştirme stratejisi (mevcut kuralları silmemek şartıyla).

## 9. Bilinen Artık Riskler

- **Denetçiye yönlendirilmiş prompt:** Ana ajan denetçi subagent'ın prompt'unu yazar; denetçiyi yönlendirmeye çalışabilir. Azaltma: denetçi tanımı çağıranın verdict talimatlarını yok saymasını söyler, PreToolUse bariz dikteleri reddeder, `pr-auditor` ve CI deterministik kontrolleri bağımsız yapar. Tam kapatmak kapsam dışı.
- **Yerel ayarların kullanıcı tarafından gevşetilmesi:** Bilinçli bir kullanıcı eylemidir; CI + imzalı attestation, public repolarda ruleset, private repolarda `main` koruma Action'ı yine de görünürlük ve geri alma sağlar.
- **Private ücretsiz repolarda sunucu engeli yok:** `main` koruma Action'ı engellemez, tespit edip revert PR'ı açar. Ajan için asıl engel ağ kapısıdır.
- **Sandbox dışındaki diğer MCP sunucuları:** Yeni eklenen bir MCP sunucusu GitHub'a yazabiliyorsa ağ kapısını atlatabilir. Azaltma: GitHub yazma araçları adına göre geniş matcher ile reddedilir; `harness-doctor` GitHub'a yazabilecek yeni MCP sunucularını uyarı olarak listeler.
- **Ücretsiz model gizliliği:** TDD incelemesinde diff, OpenRouter ücretsiz modellerine gidebilir; kullanıcı bunu kabul etti.
- **Sandbox desteklenmeyen platform:** Harness `enforcement: off` durumunda kalır ve üretim kodu düzenlemeyi reddeder. WSL1 `/proc/version` ile ayırt edilir.
- **Proje kapsamlı kurulumun sınırı:** Kullanıcı kendi yerel veya kullanıcı ayarlarında eklentiyi (`enabledPlugins: false`) ya da hook'ları (`disableAllHooks`) kapatırsa yerel kapılar hiç çalışmaz; ajan bu dosyalara yazamaz. Bu bilinçli bir kullanıcı eylemidir; CI ve `main` koruma Action'ı yine çalışır, `harness-doctor` durumu raporlar.
- **`main` koruma Action'ı ve güvenilmeyen commit:** `push` olayında workflow, `main`'e gelen commit'teki tanımdan çalışır; kapı dışı bir commit workflow dosyasını da değiştirmişse koruma etkisizleşebilir. Ücretsiz private repolarda bunun sunucu tarafı çözümü yoktur; asıl engel ajanın GitHub'a ulaşamamasıdır.
- **Bash ile repo içi dosya yazımı:** Bash, proje içinde Edit kapısını atlayarak dosya yazabilir (ör. `.github/workflows/`). Bu yerel olarak engellenmez; `harness-gates` `pull_request_target` ile taban daldaki tanımdan çalıştığı ve imzalı attestation'ı doğruladığı için uzak tarafta yakalanır.

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Attestation** | Damgaların özetini taşıyan, imzalı ve commit edilen kanıt dosyası; CI tarafından doğrulanır. |
| **codeTreeSha** | Walkthrough, parking-lot ve attestation dosyaları hariç tutularak hesaplanan git ağaç özeti; damgaların güncelliğini bağlar. |
| **Çapraz Model İnceleme** | Kodu yazan modelden farklı bir model ailesiyle yapılan bağımsız inceleme. |
| **Damga (Stamp)** | Bir denetimin geçtiğini `codeTreeSha` ile birlikte kaydeden, yalnızca güvenilir yazarın oluşturduğu durum dosyası. |
| **Fail-closed** | Zorlama altyapısı eksik veya bozukken kapıların kapalı kalması. |
| **Güvenilir Koşucu** | Ajanın yazdığı testleri ve mutasyon aracını OS sandbox'ında, durum deposu ve anahtarlara erişimsiz çalıştıran harness bileşeni; sonuçları yalnız o damgalar. |
| **Güvenilir Yazar** | Sandbox dışında çalışan ve ajanın doğrudan yönetemediği hook'lar ve harness MCP sunucusu. |
| **HMAC** | Paylaşılan gizli anahtarla üretilen mesaj doğrulama kodu; attestation'ın uydurulmadığını kanıtlar. |
| **Hook** | Claude Code'un belirli olaylarda (araç öncesi/sonrası, oturum başı, durma) çalıştırdığı komut. |
| **Rota** | `jev_classify` sonucuna göre işin izleyeceği süreç (`quick_fix`, `bug_investigation`, `small_change`, `full_project`). |
| **Uzak Repo Kapısı** | Bash'in GitHub'a ağ erişimi kapatılarak push, PR ve merge işlemlerinin yalnızca kapıları doğrulayan harness MCP araçlarıyla yapılması. |
| **Belirsizlik Kapısı (Clarification Gate)** | Spec/plan'daki açık sorular kullanıcıya sorulup yanıtlanmadan üretim kodu yazılmasını engelleyen kapı. |
| **Harness Seviye II (İş Hattı Otonomisi)** | Ajanın tasarım, kodlama, test ve güvenlik denetimini devraldığı; insanın gereksinimi verip soruları yanıtladığı ve onay noktalarında karar verdiği işleyiş. |
| **Proje Kapsamlı Kurulum** | Eklentinin kullanıcının tüm projelerine değil, yalnızca `.claude/settings.json` dosyasında etkinleştirildiği projeye kurulması. |
| **Mutasyon Testi** | Koda küçük bilinçli hatalar enjekte edip testlerin bunları yakalayıp yakalamadığını ölçen yöntem; test kalitesinin göstergesi. |
| **Test Kahini (Test Oracle)** | Uygulamadan bağımsız yazılmış ve mühürlenmiş, kodun doğru davranıp davranmadığına karar veren kabul testleri. |
| **Ruleset** | GitHub'da dal koruma ve zorunlu durum kontrollerini tanımlayan kural seti. |
| **Sandbox** | Bash komutlarının dosya sistemi ve ağ erişimini işletim sistemi düzeyinde kısıtlayan Claude Code özelliği. |
| **Walkthrough** | PR'daki her dosya değişikliğini `Ne`/`Neden` ile anlatan, diyagramlı mühendislik rehberi. |
