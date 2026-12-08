# Alps CC Engineering Harness (`alps-cc-harness` — `v1.3.2`)

Google Antigravity (AGY) ortamı için kurumsal düzeyde deterministik mühendislik harness eklentisi.

Bu eklenti, yapay zeka ajanlarının rastgele davranışlarını, katman sızıntılarını, bağlam çürümesini (*context rot*), aşırı mühendisliği (*overengineering*) ve sinsi üretim hatalarını engellemek amacıyla endüstri standardı **Engineering Harness** prensipleriyle tasarlanmıştır.

`alps-cc-harness`, köklü `superpowers` (`v7.0.0`+) geliştirme çerçevesini **değiştirmeden ve dosyalarını kopyalamadan** sarmalar; Antigravity'nin yerel yaşam döngüsü kancaları (*hooks*), `jev` olasılıksal değerlendirme motoru, `context7` sürüm kilidi, üç parçalı yaşayan alan kanonu (*Domain Canon*), çok platformlu Clean Architecture kuralları ve derin PR denetim kapıları ekler.

---

## 1. Neden "Engineering Harness"?

Büyük dil modelleri tek başlarına bırakıldığında kapsam kaymasına (*scope creep*), gereksiz soyutlama üretmeye (*enterprise mimicry*) ve bağlam doldukça kuralları unutmaya meyillidir.

**Engineering Harness**, ajanın etrafına kurulan fiziksel güvenlik ve kalite çemberidir:
- **Fiziksel Kancalar (`hooks.json`):** `main` dalına doğrudan kod yazılmasını, doğrulanmamış paket kurulmasını ve eksik denetimle PR açılmasını kabuk düzeyinde engeller.
- **Gemini 4 & İki Fazlı `Orchestrator` Duyarlı Model ve Efor Kilidi (`overwrite`):** Ana oturumun modelini (`HOOK_INPUT.modelName`: Neon, Carbon, Hydrogen, `Orchestrator (Neon|Carbon)`, `Claude Opus/Sonnet 5.5`) algılayarak alt ajan ve `run_workflow` katmanlarını (`inherit`, `pro`, `flash`, `flash_lite`) ve efor bütçelerini (`LOW`, `MEDIUM`, `HIGH`, `XHIGH` [`Extra`], `MAX`) kilitler; `Orchestrator` yürütme turunda denetçileri `pro` katmanına yükselterek `Hydrogen` miras almasını engeller ve `2026-11-30` emeklilik uyarılarını `SessionStart` ile bildirir.
- **Sessiz Başarı Kalkanı (`run-quiet.sh`):** Binlerce satırlık derleme ve test loglarını süzerek bağlam penceresini korur.
- **Sıfır-Context Ön-Eleme (`jev`):** Geçmiş dersleri ve PR diff dosyalarını ana modelin context'ini kirletmeden sunucuda değerlendirir.
- **Sıfır Gecikmeli Arka Plan Daemon'ı (`sidecars/harness-daemon/`, `v1.1.0`):** `graphify` güncellemelerini asenkron single-flight kuyruğuna alır; `harness-doctor`, `codeTreeSha` damgaları, spec paketleri, walkthrough doğrulaması ve iOS `.ips` crash raporlarını `.harness/cache/*.json` altında önceden hazırlar. Hem global hem proje bazlı (`.agents/plugins/`) kurulumlarda `HARNESS_AUTO_START_DAEMON=1` varsayılanıyla soket yokken kancalar daemon'ı arka planda (stdio/pipe ayrık, `daemon.lock` tekilliğiyle) otomatik başlatır; daemon kapalıysa tüm kancalar sessizce yerel fallback'e (`scripts/lib/harness_core.py`) düşer (`HARNESS_DISABLE_DAEMON=1` ile devre dışı bırakılabilir).
- **Paralel Git Worktree & İzole Oturum Desteği:** Ana çalışma alanı `main` dalındayken kardeş Git worktree'lerde (`cd <worktree>`, `git -C <worktree>`, harici dosya yolu) çalışan paralel oturumlar otomatik olarak etkin worktree köküne ve dalına çözümlenir; `subagent-dispatch.json` yazma/tüketim işlemleri `fcntl.flock` ile kilitlenir, `stop-gate.sh` ise `conversationId` ayrımıyla yalnızca PR açan oturumu durdurur. `.gitignore` kapsamındaki yerel `docs/walkthroughs/*.md` dosyaları da `Ne`/`Neden` ve sözlük doğrulamasından geçirilerek desteklenir.
- **Koşullu UI Kalite ve Anti-Slop Kapısı (`Impeccable`, `ui-pass.json`):** Web (`.html`, `.tsx`, `.css`, `.scss`, `.component.ts`) veya Native UI (`.xaml`, SwiftUI, Jetpack Compose) dosyaları değiştiğinde ve ortamda `impeccable` kurulu olduğunda `stamp-gate.sh ui` (`impeccable detect --json`, `P0=0, P1=0`, `DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=chat|off`) üzerinden `ui-pass.json` PR/merge kapısını devreye alır; saf backend projelerinde tamamen pasiftir.
- **Birleşik Pre-PR Kapısı (`pr-review-pass.json`), 2 Turlu Devre Kesici (`exit 43`) ve Kod-Donması Sonrası Walkthrough:** Ayrı `canon-pass.json` / `security-pass.json` / `tdd-pass.json` zorunlulukları yerine tek bir salt-okunur `stamp-gate.sh review --kind pre-pr --auto-stamp` (`claude -p` `opus`/`high` -> `exit 42` + 30 sn `schedule` -> `agy -p` `claude-opus-5-5-high`/`gemini-4-carbon-high`) geçidi çalışır. 1. turdaki bulgular tek toplu düzeltmede (*batch fix*) çözülür; 2. tur yalnızca regresyon kontrolü yapar ve hâlâ `FAIL` dönerse **`exit 43`** devre kesicisi otomatik döngüyü durdurup kullanıcıya eskalasyon yapar (`--reset-rounds`, `--circuit-breaker-override`, manuel `PASS` ve korumalı durum dosyası silme komutları `force_ask` ile kilitlidir). `docs/walkthroughs/*.md` ise kod donduktan sonra tek seferde üretilir (`codeTreeSha` değişmez). (`canon-auditor` ve `security-reviewer` isteğe bağlı **on-demand** uzman alt ajanlar olarak korunur.)
- **`quick_fix` Muafiyeti (`track.json`) ve Swarm Hard-Deny Politikası:** `jev_classify` ile `quick_fix` seçilen dallarda `./scripts/stamp-gate.sh quick-fix` (`track.json`) dosya/satır sınırı olmaksızın Pre-PR inceleme ve Walkthrough törenini muaf tutar (otomatik **tek geçişli** Post-PR `pr-auditor` çalışmaya devam eder ve Boyut 7'de `N/A (quick_fix exempt)` raporlar). Ayrıca `/swarm` ve tüm `swarm` araç çağrıları (`.harness-ignore` yoksa) `"Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."` mesajıyla fiziksel olarak engellenir (`hooks.json`: `invoke_subagent|swarm|run_workflow`) ve tüm işler standart `jev_classify` akışına yönlendirilir.
- **Claude Code CLI (`claude -p`) Spec/Plan & Birleşik Pre-PR İncelemesi + 30 sn `agy` Fallback:** Spec/Plan incelemelerini `claude -p` (`opus`/`medium`), birleşik Pre-PR incelemelerini `claude -p` (`opus`/`high`) ile yürütür. `claude` erişilemediğinde sessiz fallback yapmadan `exit 42` ve sebep JSON'ı döner; orkestratör kullanıcıya sorup 30 sn `schedule` sonrası `agy --mode plan --print=<prompt>` (`claude-opus-5-5-medium`/`gemini-4-carbon-high` veya `claude-opus-5-5-high`/`gemini-4-carbon-high`) ile devam eder.

---

## 2. Kurulum Modları

Eklenti dinamik çalışma alanı tespiti (`$WORKSPACE_ROOT`) ile çalışır ve iki kurulum modunu tam olarak destekler:

### Seçenek A: Global Kurulum (Önerilen)
Tüm Antigravity oturumlarında eklentiyi tek merkezden etkinleştirmek için eklentiyi kullanıcı yapılandırma dizinine kurun:

```bash
mkdir -p ~/.gemini/config/plugins
cd ~/.gemini/config/plugins
git clone https://github.com/aparlak88/alps-cc-harness.git alps-cc-harness
```

#### Global Kurulumda `.harness-ignore` Kaçışı
Global kurulum etkin olduğunda kişisel hobi, deneme veya tek seferlik betik klasörlerinizi harness kısıtlamalarından muaf tutmak için çalışma alanının kök dizinine boş bir `.harness-ignore` dosyası eklemeniz yeterlidir:
```bash
touch .harness-ignore
```
Bu dosya mevcut olduğunda tüm hook'lar sessizce pasif geçer (`decision: allow` / `{}`).

---

### Seçenek B: Proje Bazlı Kurulum
Eklentiyi yalnızca belirli bir ekip projesine dahil etmek için projenin `.agents/plugins/` dizinine yerleştirin — Antigravity `.agents/plugins/alps-cc-harness` dizinini ek bir manifesto gerektirmeden **otomatik keşfeder**:

```bash
mkdir -p .agents/plugins
git submodule add https://github.com/aparlak88/alps-cc-harness.git .agents/plugins/alps-cc-harness
```

Eklentiyi standart `.agents/plugins/` dışında özel/paylaşılan bir dizinde barındırıyorsanız `.agents/plugins.json` dosyasını Antigravity'nin `entries` şemasıyla tanımlayın:
```json
{
  "entries": [
    {
      "path": "tools/agents/plugins"
    }
  ]
}
```

> [!NOTE]
> Proje bazlı (`.agents/plugins/`) kurulumlarda IDE yerleşik sidecar yöneticisi daemon'ı otomatik başlatmasa bile, `session-start.sh` ve kanca istemcileri (`HARNESS_AUTO_START_DAEMON=1` varsayılanıyla) `sidecars/harness-daemon/daemon.py` sürecini stdin/stdout/stderr'den tamamen ayrık biçimde (`daemon.lock` tekilliği korunarak) otomatik başlatır. Devre dışı bırakmak için `HARNESS_DISABLE_DAEMON=1` ayarlayın.

---

## 3. Ön Gereksinimler

Harness kurulumundan önce geliştirme makinenizde aşağıdaki araçların kurulu olması gerekir:

1. **Sistem Araçları:**
   - POSIX `bash`, `jq`, `git`, `python3`, `uv`, `node` (`>= 20`).
   - GitHub CLI: `gh` (ve `gh auth status` ile doğrulanmış oturum).
2. **Superpowers Eklentisi:**
   - `git clone https://github.com/obra/superpowers.git ~/.gemini/config/plugins/superpowers` (en az sürüm `v7.0.0`).
3. **Marketplace Eklentileri (`agy plugin install <plugin>@<marketplace>`):**
   - **Chrome DevTools (Zorunlu):** `agy plugin install chrome-devtools-plugin@antigravity-plugins-official`
   - **Firebase:** `agy plugin install firebase@antigravity-plugins-official`
   - **Postman:** `agy plugin install postman@antigravity-plugins-partners`
   - **Android CLI (Önerilen):** `agy plugin install android-cli-plugin@antigravity-plugins-official`
   - **Impeccable (Opsiyonel — UI/Frontend Projeleri İçin Önerilen):** `npx impeccable install --scope=global` (kuruluysa ve dalda UI dosyası değişirse `ui-pass.json` sert PR/merge kapısı otomatik devreye girer; saf backend projelerinde tamamen pasiftir).
   - > **Tek Komutla Otomatik Kurulum:** Eksik `superpowers` ve Marketplace eklentilerini idempotent biçimde kurmak için `./scripts/harness-doctor.sh --fix --only plugins --dry-run` ile önizleme yapıp `./scripts/harness-doctor.sh --fix --only plugins --yes` çalıştırabilirsiniz.

---

## 4. MCP Sunucuları Yapılandırması (`mcp_config.json`)

Tüm 8 zorunlu MCP sunucusunu ve macOS/iOS geliştiricileri için opsiyonel `XcodeBuildMCP` sunucusunu aşağıdaki şablonu `~/.gemini/config/mcp_config.json` dosyanıza kopyalayarak yapılandırın:

```json
{
  "mcpServers": {
    "jev": {
      "command": "/bin/bash",
      "args": ["-c", "$HOME/.config/typesafe/run-jev-mcp.sh"]
    },
    "context7": {
      "command": "npx",
      "args": ["-y", "@upstash/context7-mcp"]
    },
    "csharp-lsp": {
      "command": "csharp-lsp-mcp",
      "args": []
    },
    "typescript-lsp": {
      "command": "npx",
      "args": ["-y", "@mizchi/lsmcp", "-p", "typescript"]
    },
    "playwright": {
      "command": "npx",
      "args": ["-y", "@playwright/mcp@latest"]
    },
    "graphify": {
      "command": "graphify",
      "args": ["serve"]
    },
    "revenuecat": {
      "url": "https://mcp.revenuecat.ai/mcp"
    },
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users"]
    },
    "XcodeBuildMCP": {
      "command": "npx",
      "args": ["-y", "xcodebuildmcp@latest", "mcp"]
    }
  }
}
```

---

## 5. Güvenli `TYPESAFE_API_KEY` Kurulumu

`jev` olasılıksal değerlendirme motoru TypeSafe API anahtarına ihtiyaç duyar. Düz metin anahtarların repoya veya komut geçmişine sızmasını önlemek için güvenli sarmalayıcı desenini uygulayın:

1. Anahtarınızı yalnızca sizin erişebileceğiniz güvenli dosyaya yazın:
   ```bash
   mkdir -p ~/.config/typesafe
   echo "<YOUR_TYPESAFE_API_KEY>" > ~/.config/typesafe/key
   chmod 600 ~/.config/typesafe/key
   ```
2. Güvenli sarmalayıcı betiğini oluşturun (`~/.config/typesafe/run-jev-mcp.sh`):
   ```bash
   cat << 'EOF' > ~/.config/typesafe/run-jev-mcp.sh
   #!/usr/bin/env bash
   set -euo pipefail
   KEY_FILE="$HOME/.config/typesafe/key"
   if [ -f "$KEY_FILE" ]; then
     export TYPESAFE_API_KEY="$(cat "$KEY_FILE" | tr -d '[:space:]')"
   fi
   exec npx -y jev-mcp "$@"
   EOF
   chmod 700 ~/.config/typesafe/run-jev-mcp.sh
   ```

> [!CAUTION]
> Asla gerçek gizli anahtarınızı kaynak koda, dokümanlara veya genel kanallara eklemeyin.

---

## 6. Ortam Doğrulaması (`harness-doctor`)

Kurulumu tamamladıktan sonra tüm bileşenlerin ve MCP sunucularının sağlıklı olduğunu doğrulamak için `harness-doctor` çalıştırın:

```bash
./scripts/harness-doctor.sh
```

Makine tarafından okunabilir JSON çıktısı için:
```bash
./scripts/harness-doctor.sh --json
```

Eksik eklenti bağımlılıklarını (`superpowers`, `chrome-devtools-plugin`, `firebase`, `postman`) otomatik ve idempotent biçimde kurmak için:
```bash
# Yalnızca çalıştırılacak komutları önizle (değişiklik yapmaz)
./scripts/harness-doctor.sh --fix --only plugins --dry-run

# Onay sormadan eksik eklentileri kur ve doktor özetini yenile
./scripts/harness-doctor.sh --fix --only plugins --yes

# Eşdeğer alt komut kullanımı
./scripts/harness-doctor.sh setup-deps --yes
```

Herhangi bir eksiklik olduğunda `harness-doctor` doğrudan kopyala-yapıştır hazır düzeltme komutları sunar; `--fix` mevcut kurulu eklentileri atlar, kullanıcı yapılandırmasını/gizli anahtarları asla ezmez ve oturum/UI onayı gereken bir Marketplace eklentisi CLI üzerinden kurulamazsa manuel kurulum yönlendirmesi verir.

---

## 7. Yaşam Döngüsü ve Mimari Akış

```mermaid
flowchart TD
    Start(["Oturum Başlatma"]) --> H1["SessionStart Hook (Dal, Kanon & /swarm Koruması)"]
    H1 --> Orch["harness-orchestrator (jev_classify ile İş Boyutlandırma)"]
    Orch -->|quick_fix| Quick["stamp-gate.sh quick-fix (track.json Muafiyeti)"]
    Quick --> ExecQuick["Cerrahi TDD & run-quiet.sh"]
    ExecQuick --> PR["gh pr create (Sert Kapı)"]
    Orch -->|bug / small / full| Brain["superpowers:brainstorming / Plan"]
    Brain --> Dep["dependency-versions (Context7 & Sürüm Kilidi)"]
    Dep --> Arch["architecture-tradeoffs (ADR & Artı/Eksi Seçimi)"]
    Arch --> Plan["superpowers:writing-plans (DDD & Fitness Testleri)"]
    Plan --> Worktree["superpowers:using-git-worktrees (İzole Dal)"]
    Worktree --> Exec["SDD / Yürütme (Hibrit jev Model Kilidi)"]
    Exec --> Ready["pre-pr-readiness (UI -> 2-Tur pre-pr -> Post-Freeze Walkthrough)"]
    Ready --> PR
    PR --> Stop["Stop Gate (Tek Geçişli pr-auditor Zorunluluğu)"]
    Stop --> Review["review-pr (pr-auditor 7 Boyutlu Tek Geçiş + clear-pr-audit)"]
    Review --> Done(["PR İncelemesi Tamamlandı"])
```

### Birleşik Pre-PR Kapısı, `quick_fix` Muafiyeti ve Swarm Hard-Deny Politikası

- **Birleşik 2 Turlu Pre-PR Kapısı (`pr-review-pass.json`, `exit 43`):** `pre-pr-readiness` sırasıyla `(1) run-quiet.sh` derleme/test/fitness koşusunu, `(2)` UI değiştiyse + `impeccable` kuruluysa `stamp-gate.sh ui` (`ui-pass.json`) damgasını ve `(3)` `./scripts/stamp-gate.sh review --kind pre-pr --auto-stamp` incelemesini yürütür. 1. turda Domain Canon, Clean Architecture, 7-Yüzey Güvenlik ve TDD kapsamı tek geçişte denetlenir; bulgu varsa tek toplu düzeltme (*batch fix*) commit edilir ve 2. tur yalnızca regresyon/kapanış kontrolü yapar. 2. turda da `FAIL` (veya 3 ardışık hata) olursa **`exit 43`** devre kesicisi tetiklenip döngü durdurulur (`--reset-rounds`, `--circuit-breaker-override`, manuel `PASS` ve korumalı `.harness/state/` dosyalarını silme komutları `force_ask` onayına bağlıdır).
- **Kod Donması Sonrası Walkthrough (`docs/walkthroughs/*.md`):** `pr-review-pass.json` (`PASS`) alındıktan **sonra** `docs/parking-lot.md` çözülmüş maddeleri temizlenir ve tüm diff dosyalarını `Ne`/`Neden` açıklamalarıyla kapsayan 2-Mermaid Walkthrough tek seferde commit edilir (`codeTreeSha` değişmez). Ardından `stamp-gate.sh verify-pr-stamps` ve temiz `git status` doğrulanarak `gh pr create` açılır.
- **`quick_fix` Dal Muafiyeti (`track.json`) ve Tek Geçişli Post-PR:** `stamp-gate.sh quick-fix` (veya `track --class quick_fix`) kayıtlı dallarda `verify-pr-stamps`, `gh pr create` ve yerel `git merge` kapıları dosya/satır sınırı olmaksızın Pre-PR damgalarını ve Walkthrough'u atlar (Spec/Plan veya `pre-pr-review.json` varken geç `quick-fix` kaydı `force_ask` gerektirir). `gh pr create` sonrası `stop-gate.sh` tüm dallarda tek geçişli `pr-auditor` denetimini zorunlu kılar (`quick_fix` için Boyut 7 Walkthrough `N/A (quick_fix exempt)` olur).
- **Mutasyon Kapısı (`mutation.json`) ve Telemetri:** TDD yeşil olduktan sonra, Pre-PR incelemesinden **önce** `./scripts/stamp-gate.sh mutation --auto-stamp` değişen kaynak dosyalarda mutasyon testi çalıştırır (7 yerleşik profil: `ts-stryker`, `dotnet-stryker`, `kotlin-pit`, `swift-muter`, `python-mutmut`, `go-mutesting`, `rust-cargo-mutants`; eşik varsayılan `70`). `pass` veya gerekçeli `skipped` sonucu `codeTreeSha`'ya bağlı `mutation.json` damgası üretir; `fail`/`error`/`needs_llm` asla damgalanmaz. 2. `FAIL` (veya 3 ardışık hata) **`exit 43`** devre kesicisini tetikler. Araç yoksa `needs_llm` döner: ajan 5–10 hedefli mutant üretir ve `--llm-report` ile içeri alır (`mode: llm`). `verify-pr-stamps` bu damgayı zorunlu kılar (`quick_fix` muaf). Mutasyon ve Pre-PR kapı sonuçları `.harness/metrics.jsonl` dosyasına (git dışı) eklenir; `stamp-gate.sh lessons-suggest` yalnızca **önerilen** `lessons.md` satırlarını stdout'a basar, dosyaya yazmaz.
- **Retro ve Mutant Belleği:** `./scripts/stamp-gate.sh retro [--last N] [--out FILE]` metrik kayıtlarından Markdown retro raporu (kapı FAIL oranları, `exit 43` sayısı, skipped/llm payı, hayatta kalan mutatörler, **PROPOSED harness changes**, **Eşik kalibrasyonu önerisi** ve başarılı `mode: llm` koşuları için **Taslak mutasyon profili önerisi**) üretir; `lessons-suggest` tekrar eden mutantlar için TDD ipuçları önerir. Yalnızca öneri/stdout; `.harness/mutation.json`, hook, guard ve kurallar asla otomatik değişmez — onaylanan öneriler `harness-retro` skill'iyle normal feature dalı + PR akışından geçer.
- **On-Demand Uzman Alt Ajanlar (`canon-auditor` & `security-reviewer`):** Zorunlu PR kapısından çıkarılmıştır; derin Pre-Spec/Pre-Plan, `entropy-sweep` veya özel güvenlik/kanon denetimleri için isteğe bağlı (**on-demand**) olarak çağrılır.
- **Swarm Hard-Deny Politikası (`invoke_subagent|swarm|run_workflow`):** `hooks.json` içindeki `PreToolUse` eşleştiricisi `invoke_subagent|swarm|run_workflow` üzerinden her `swarm` aracını (`.harness-ignore` yoksa) `"Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."` mesajıyla fiziksel olarak reddeder (`deny`); `SessionStart` ise `/swarm` girişimlerini `[SWARM UNSUPPORTED]` ile işaretleyip standart `jev_classify` rotalarına yönlendirir. `run_workflow` çağrılarında AST tabanlı güvenlik/model doğrulaması ve `invoke_subagent` çağrılarında `flock`-atomik `pendingQueues` model/efor kilidi devam eder.
- **Kararlı `detached-wt-*` Slug'ı:** Linked Git worktree'lerde `detached HEAD` durumunda `common.sh` ve `harness_core.py`, commit hash'ine bağlı değişen `detached-<7sha>` yerine worktree dizin adına sabitlenen `detached-wt-*` (`detached-wt-<ad>`) slug'ını üretir. Böylece işçi/worktree oturumunda yeni commit atıldığında `.harness/state/detached-wt-<ad>/` altındaki `context7` ve diğer damgalar bozulmaz.

---

## 8. Bileşenler Özeti

| Kategori | Bileşen | Açıklama |
| :--- | :--- | :--- |
| **Kancalar (`hooks.json`)** | `session-start.sh` | Oturum başında dal, aktif model ailesi (`modelName`), kanon, `tree-state.json` damga/devre-kesici durumu ve `/swarm` engel uyarısını enjekte eder; soket yoksa `harness-daemon`'ı başlatır. |
| | `pre-edit-guard.sh` | `main` dalı kod kilidi, kardeş worktree çözümlemesi, `.harness/state/` korumalı durum dosyası yazma kilidi, doküman sonu sözlük kapısı ve güvenlik süzgeci. |
| | `pre-command-guard.sh` | `cd`/`git -C` worktree çözümlemesi, paket kurulum doğrulaması, logcat koruması, devre kesici / geç `quick_fix` `force_ask` kilidi ve `.gitignore` + `quick_fix` uyumlu sert PR açma kapısı. |
| | `pre-subagent-guard.sh` | `invoke_subagent\|swarm\|run_workflow` eşleştiricisiyle tüm `swarm` çağrılarını fiziksel olarak reddeder (`deny`), Gemini 4 & `Orchestrator` duyarlı model/efor `overwrite` kilidi, `run_workflow` güvenlik kapısı ve `flock`-atomik `pendingQueues` tüketimi uygular. |
| | `post-command-hooks.sh` | Başarılı PR sonrası etkin worktree + `conversationId` kayıtlı denetim bayrağı (`pr-audit-pending.json`) ve asenkron `graphify` güncellemesi. |
| | `stop-gate.sh` | `conversationId` izolasyonuyla yalnızca PR açan oturumda tek geçişli `pr-auditor` çalıştırılmadan çıkışı engeller. |
| **Arka Plan Sidecar (`sidecars/`)** | `harness-daemon/sidecar.json` & `daemon.py` | Sıfır gecikmeli Unix socket kanca motoru (`HARNESS_AUTO_START_DAEMON=1` otomatik başlatma), tekil kuyruklu asenkron `graphify`, doktor/`tree-state.json`/spec önbelleği ve iOS crash izleyici. |
| **Ortak Çekirdek (`scripts/lib/`)** | `harness_core.py` | `harness-daemon` ile tüm yerel fallback kanca ve teşhis betikleri arasında paylaşılan tek doğruluk kaynağı. |
| **Yardımcı Betikler** | `run-quiet.sh` | Derleme/test loglarını sessize alır; tek satır özet ve log kaydı döner. |
| | `mobile-logs.sh` | iOS Simulator `.ips` crash ve Android Emulator logcat süzgeci. |
| | `stamp-gate.sh` | Birleşik Pre-PR damgası (`pr-review-pass.json`), `track` / `quick-fix` (`track.json`), koşullu `ui-pass.json`, on-demand `canon`/`security`/`tdd`, `claude -p` / `agy -p` (`review --kind spec-plan|pre-pr` + 2 turlu `exit 43` devre kesici), `select-model` ve `dispatch` yöneticisi. |
| | `harness-doctor.sh` | 8 MCP, gizli anahtar, koşullu `impeccable_ui`, Git hook bütünlüğü ve ortam sağlığı kontrol aracı. |
| **Alt Ajanlar (`agents/`)** | `canon-auditor.md` | Domain glossary, flows ve Clean Architecture için on-demand uzman denetçi (`inherit`/`pro` + `HIGH` taban). |
| | `security-reviewer.md` | 7-yüzey PR diff güvenlik açığı ve secret taraması için on-demand uzman denetçi (frontier `inherit`/`pro` + `MAX`). |
| | `pr-auditor.md` | Niyet çapası, `quick_fix` Walkthrough muafiyetli 7 boyutlu tek geçişli Post-PR denetçisi (frontier `inherit`/`pro` + `HIGH`/`MAX`). |
| **Skill'ler (`skills/`)** | 12 Süreç Skill'i | Orkestrasyon, birleşik Pre-PR, tek geçişli `review-pr`, mimari trade-off, sürüm kilidi, E2E, mobil ve RevenueCat. |

---

## 9. İki Dilli Dil ve Doküman Sonu Sözlük Kuralı

- **Kaynak Kod ve Dokümantasyon (`TSDoc`, `XMLDoc`, `DocC`, `KDoc`):** Kesinlikle **İngilizce**.
- **Repo Markdown Dokümanları (`docs/`, PR Walkthrough, Spec, Plan):** Varsayılan olarak **Türkçe**.
- **Doküman Sonu Sözlük Zorunluluğu:** Üretilen tüm teknik Markdown dokümanları (Spec, Plan, Walkthrough, `README.md`, `flows.md`, `lessons.md`) en son `## ` bölümü olarak `## Teknik Terimler Sözlüğü` tablosu içermek zorundadır.

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Bound Context** | Domain-Driven Design (DDD) yaklaşımında bir iş modelinin ve terminolojisinin geçerli olduğu sınırlandırılmış alan. |
| **Circuit Breaker (Devre Kesici — `exit 43`)** | Birleşik Pre-PR incelemesini en fazla 2 turla (`1. Tur Tam Denetim + 2. Tur Regresyon`) sınırlayıp 2. tur sonunda `FAIL` veya 3 ardışık hata oluşunca otomatik döngüyü kesen koruma. |
| **Clean Architecture** | İş kurallarını (Domain ve Application) veritabanı, UI ve dış kütüphanelerden (Infrastructure) izole eden yazılım mimarisi. |
| **Context Rot (Bağlam Çürümesi)** | Uzun terminal ve derleme çıktılarıyla yapay zeka modelinin çalışma belleğinin dolması ve kuralları unutmaya başlaması sorunu. |
| **Engineering Harness** | Yapay zeka ajanlarının hata yapmasını ve kurallardan sapmasını engelleyen kancalar, kurallar ve denetim kapıları çerçevesi. |
| **Flowchart** | Bileşenler arasındaki katman hiyerarşisini ve bağımlılık yönünü gösteren görsel akış şeması. |
| **Idempotency** | Aynı komut veya işlemin defalarca çalıştırıldığında sistemde ilk işlem haricinde ek bir yan etki üretmemesi güvencesi. |
| **Impeccable (Conditional UI Gate)** | UI/Frontend dosyaları değiştiğinde ve Impeccable kurulu olduğunda `stamp-gate.sh ui` (`impeccable detect --json` / `P0=0, P1=0`) ile `ui-pass.json` damgasını zorunlu kılan; `DO_NOT_TRACK=1` ve `IMPECCABLE_LIVE_COPY_AGENT=chat\|off` korumalı opsiyonel modül. |
| **jev (TypeSafe System One)** | Ajan kararlarını ve kod diff'lerini sunucu tarafında bağlam kirletmeden olasılıksal olarak puanlayan değerlendirme motoru. |
| **LSP (Language Server Protocol)** | Derleyici düzeyinde tip kontrolü, referans sorgulama ve sembol tanılamalarını ajana sunan standart protokol. |
| **MCP (Model Context Protocol)** | Yapay zeka ajanlarının harici araçlar, dil sunucuları ve platformlara bağlanmasını sağlayan açık protokol. |
| **Outbox Pattern** | Veritabanı durum değişikliği ile buna bağlı olay bildirimlerinin aynı işlemde atomik olarak kaydedilip güvenle iletilmesi deseni. |
| **Harness Retro (`stamp-gate.sh retro`)** | Telemetriden (`.harness/metrics.jsonl`) kapı başarısızlıklarını özetleyen ve yalnızca metin olarak iyileştirme önerileri sunan, insan onaylı retro raporu. |
| **Mutation Gate (`mutation.json`)** | Kaynak koda küçük kasıtlı hatalar (mutant) enjekte edip testlerin bunları yakalama oranını (mutasyon skoru) ölçen, `codeTreeSha`'ya bağlı kalite kapısı. |
| **Orchestrator (Two-Phase Planner/Executor)** | Salt-okunur Planlama (`Neon`/`Carbon`/`Opus 5.5`) ile hızlı Yürütme (`Hydrogen`/`Sonnet 5.5`) fazları arasında el değiştiren Antigravity oturum modu. |
| **run_workflow** | Python iş akışı betiği üzerinden paralel ve aşamalı ajan orkestrasyonu sağlayan Antigravity aracı. |
| **Post-Freeze Walkthrough** | Tüm testler ve `pr-review-pass.json` incelemesi bitip kod sabitlendikten sonra `codeTreeSha` bozulmadan tek seferde üretilen mühendislik PR rehberi. |
| **PreToolUse & PostToolUse** | Antigravity'de bir aracın çalışmasından hemen önce (Pre) ve tamamlanmasından hemen sonra (Post) tetiklenen kancalar. |
| **Sequence Diagram** | İstemci ile sunucu arasındaki mesajlaşma ve metot çağrı sırasını adım adım gösteren zaman eksenli UML diyagramı. |
| **Sidecar (`harness-daemon`)** | Antigravity'nin ana ajandan bağımsız yönettiği, arka plan önbellekleme ve Unix domain socket üzerinden sıcak kanca değerlendirmesi sunan yardımcı süreç. |
| **Subagent Dispatch** | Ana ajanın alt ajan çalıştırmadan önce işin karmaşıklığını puanlayıp uygun model ve efor profilini damgalaması süreci. |
| **Swarm Hard Deny** | Harness kurulu projelerde `/swarm` ve tüm `swarm` araç çağrılarını `"Bu harness'ın kurulu olduğu projelerde swarm kullanımı desteklenmiyor."` mesajıyla fiziksel olarak reddedip standart `jev_classify` rotalarına zorlayan kural. |
| **Track Exemption (`track.json` / `quick_fix`)** | `jev_classify` ile `quick_fix` olarak sınıflandırılan dalları dosya/satır sınırı olmaksızın Pre-PR damgaları ve Walkthrough zorunluluğundan muaf tutan dal bazlı durum kaydı. |
| **Ubiquitous Language** | Ekip, dokümanlar ve kaynak kod arasında terim karmaşasını önlemek için kullanılan ortak ve tekil alan dili sözlüğü. |
| **Unified Pre-PR Gate (`pr-review-pass.json`)** | Domain Canon, Clean Architecture, 7-Yüzey Güvenlik ve TDD kapsamını tek salt-okunur CLI geçişinde doğrulayan birleşik Pre-PR damgası. |
| **Walkthrough** | Bir PR'ın mimari kararlarını, değişen katmanlarını ve doğrulama kanıtlarını görsel diyagramlarla anlatan rehber doküman. |
