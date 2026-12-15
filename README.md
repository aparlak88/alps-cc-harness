# Alps CC Engineering Harness (`alps-cc-harness` — `v1.2.0`)

Claude Code ortamı için kurumsal düzeyde deterministik mühendislik harness eklentisi.

Bu eklenti, yapay zeka ajanlarının rastgele davranışlarını, katman sızıntılarını, bağlam çürümesini (*context rot*), aşırı mühendisliği (*overengineering*) ve sinsi üretim hatalarını engellemek amacıyla endüstri standardı **Engineering Harness** prensipleriyle tasarlanmıştır.

`alps-cc-harness`, `superpowers` geliştirme çerçevesini ve resmi Claude Code eklentilerini **değiştirmeden ve dosyalarını kopyalamadan** bağımlılık olarak sarmalar; Claude Code yaşam döngüsü kancaları (*hooks*), `jev` olasılıksal değerlendirme motoru, `context7` sürüm kilidi, üç parçalı yaşayan alan kanonu (*Domain Canon*), çok platformlu Clean Architecture kuralları ve derin PR denetim kapıları ekler.

---

## 1. Neden "Engineering Harness"?

Büyük dil modelleri tek başlarına bırakıldığında kapsam kaymasına (*scope creep*), gereksiz soyutlama üretmeye (*enterprise mimicry*) ve bağlam doldukça kuralları unutmaya meyillidir.

**Engineering Harness**, ajanın etrafına kurulan fiziksel güvenlik ve kalite çemberidir:
- **Fiziksel Kancalar (`hooks/hooks.json`):** `main` dalına doğrudan üretim kodu yazılmasını, doğrulanmamış paket kurulmasını, harness çıktılarının git geçmişine eklenmesini ve eksik denetimle PR açılmasını kabuk düzeyinde engeller.
- **Ana Oturum & İki Fazlı `opusplan` Duyarlı Model ve Efor Kilidi (`updatedInput`):** `SessionStart` sırasında kaydedilen ana oturum modelini (`opus`, `sonnet`, `opusplan`, `haiku`) ve aktif efor düzeyini okuyarak `Agent` alt ajan çağrılarında model (`inherit`, `opus`, `sonnet`, `haiku`) ve efor bütçelerini (`low`–`max` / `[EFFORT_PROFILE]`) kilitler; `opusplan` oturumlarında denetçileri `opus` katmanına yükseltir, `Workflow` betiklerindeki izin dışı `model:` tanımlarını reddeder ve Fable modelinin hiçbir koşulda kullanılmamasını garanti eder.
- **Sessiz Başarı Kalkanı (`run-quiet.sh`):** Binlerce satırlık derleme ve test loglarını süzerek bağlam penceresini korur.
- **Sıfır-Context Ön-Eleme (`jev`):** Geçmiş dersleri ve PR diff dosyalarını ana modelin context'ini kirletmeden sunucuda değerlendirir.
- **Sıfır Gecikmeli Arka Plan Daemon'ı (`sidecars/harness-daemon/daemon.py`):** `graphify` güncellemelerini asenkron single-flight kuyruğuna alır; `harness-doctor`, `codeTreeSha` damgaları, spec paketleri, walkthrough doğrulaması ve iOS `.ips` crash raporlarını `.harness/cache/*.json` altında önceden hazırlar. `HARNESS_AUTO_START_DAEMON=1` varsayılanıyla soket yokken kancalar daemon'ı arka planda (stdio/pipe ayrık, `daemon.lock` tekilliğiyle) otomatik başlatır; daemon kapalıysa tüm kancalar sessizce yerel fallback'e (`scripts/lib/harness_core.py`) düşer (`HARNESS_DISABLE_DAEMON=1` ile devre dışı bırakılabilir).
- **Paralel Git Worktree, İzole Oturum & Git-Dışı Harness Çıktıları:** Ana çalışma alanı `main` dalındayken kardeş Git worktree'lerde (`cd <worktree>`, `git -C <worktree>`, harici dosya yolu) çalışan paralel oturumlar otomatik olarak etkin worktree köküne ve dalına çözümlenir; `subagent-dispatch.json` yazma/tüketim işlemleri `fcntl.flock` ile kilitlenir, `stop-gate.sh` ise `session_id` ayrımıyla yalnızca PR açan oturumu durdurur. Harness çıktıları (`docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md`, `.harness/`) asla git'e eklenmez; yerel `docs/walkthroughs/*.md` dosyaları `Ne`/`Neden` ve sözlük doğrulamasından geçirilerek denetlenir.
- **Koşullu UI Kalite ve Anti-Slop Kapısı (`Impeccable`, `ui-pass.json`):** Web (`.html`, `.tsx`, `.css`, `.scss`, `.component.ts`) veya Native UI (`.xaml`, SwiftUI, Jetpack Compose) dosyaları değiştiğinde ve ortamda `impeccable` kurulu olduğunda `stamp-gate.sh ui` (`impeccable detect --json`, `P0=0, P1=0`, `DO_NOT_TRACK=1`, `IMPECCABLE_LIVE_COPY_AGENT=chat|off`) üzerinden `ui-pass.json` PR/merge kapısını devreye alır; saf backend projelerinde tamamen pasiftir.
- **Birleşik Pre-PR Kapısı (`pr-review-pass.json`), 2 Turlu Devre Kesici (`exit 43`) ve Kod-Donması Sonrası Yerel Walkthrough:** Ayrı `canon-pass.json` / `security-pass.json` / `tdd-pass.json` zorunlulukları yerine tek bir salt-okunur `stamp-gate.sh review --kind pre-pr --auto-stamp` geçidi çalışır. 1. turdaki bulgular tek toplu düzeltmede (*batch fix*) çözülür; 2. tur yalnızca regresyon kontrolü yapar ve hâlâ `FAIL` dönerse **`exit 43`** devre kesicisi otomatik döngüyü durdurup kullanıcıya eskalasyon yapar (`--reset-rounds`, `--circuit-breaker-override`, manuel `PASS`, `mutation --llm-report` ve korumalı durum dosyası silme komutları `ask` kullanıcı onayına bağlıdır). `docs/walkthroughs/*.md` ise kod donduktan sonra yalnızca yerelde üretilir (`codeTreeSha` değişmez). (`canon-auditor` ve `security-reviewer` isteğe bağlı **on-demand** uzman alt ajanlar olarak korunur.)
- **`quick_fix` Muafiyeti (`track.json`):** `jev_classify` ile `quick_fix` seçilen dallarda `stamp-gate.sh quick-fix` (`track.json`) dosya/satır sınırı olmaksızın Pre-PR inceleme ve Walkthrough törenini muaf tutar; otomatik **tek geçişli** Post-PR `pr-auditor` çalışmaya devam eder ve Boyut 7'de `N/A (quick_fix exempt)` raporlar.
- **Harici `agy -p` (Gemini) İncelemesi ve Kullanıcı Onaylı OpenRouter Yedeği (`exit 42`):** İncelemenin kodu yazan model ailesinden farklı bir aileyle yapılması için Spec/Plan, birleşik Pre-PR ve TDD incelemeleri varsayılan olarak `agy -p` ile `gemini-4-neon-medium` modeli ve `medium` efor seviyesiyle yürütülür. Her incelemenin modeli ve eforu `.claude/settings.local.json` dosyasından ayrı ayrı değiştirilebilir (bkz. §5). `agy` erişilemediğinde veya hata verdiğinde sessiz fallback yapılmadan **`exit 42`** ve sebep JSON'ı döner; orkestratör `AskUserQuestion` ile kullanıcıya sorar ve onaylanırsa `--provider openrouter` ile devam eder.

---

## 2. Proje Kapsamlı Kurulum

`alps-cc-harness` **yalnızca proje kapsamında (`--scope project`)** kurulumu destekler. Eklentiyi hedef proje dizininde aşağıdaki komutlarla kurun:

```bash
# Önce eklenti bağımlılıklarının kaynağı olan resmi marketplace'leri ekleyin
claude plugin marketplace add anthropics/claude-plugins-official
claude plugin marketplace add anthropics/knowledge-work-plugins

# Ardından harness'i ekleyip kurun
claude plugin marketplace add aparlak88/alps-cc-harness
claude plugin install alps-cc-harness@alps-cc-harness --scope project
```

> **Not:** Resmi marketplace'ler eklenmeden harness kurulursa `dependency "...@claude-plugins-official" was not installed` uyarısı çıkar ve `alps-cc-harness` yüklenmez. Marketplace'ler eklendikten sonra bağımlılıklar kurulumda otomatik gelir; gelmezse §3'teki tek komutlu `harness-doctor --fix --only plugins` ile tamamlayabilirsiniz.

### Etkinleştirme ve Kapsam Doğrulaması

Kurulum, projenin `.claude/settings.json` (veya `.claude/settings.local.json`) dosyasındaki `enabledPlugins["alps-cc-harness@alps-cc-harness"]` kaydı üzerinden etkinleşir:

```json
{
  "enabledPlugins": {
    "alps-cc-harness@alps-cc-harness": true
  }
}
```

Her kanca, çalışma anında eklentinin `$CLAUDE_PROJECT_DIR/.claude/settings.json` veya `.claude/settings.local.json` içindeki `enabledPlugins` alanında etkin olduğunu doğrular. Eklenti yalnızca kullanıcı kapsamında (`~/.claude/settings.json`) etkinleştirilmişse tüm kancalar pasif geçer, `SessionStart` yalnızca proje kurulumunun desteklendiğini bildiren bir uyarı üretir ve `harness-doctor` `FAIL` verir.

> [!NOTE]
> - **Otomatik Arka Plan Daemon'ı:** `session-start.sh` ve kanca istemcileri (`HARNESS_AUTO_START_DAEMON=1` varsayılanıyla) `sidecars/harness-daemon/daemon.py` sürecini stdin/stdout/stderr'den tamamen ayrık biçimde (`daemon.lock` tekilliği korunarak) otomatik başlatır. Devre dışı bırakmak için `HARNESS_DISABLE_DAEMON=1` ayarlayın.
> - **Git-Dışı Harness Çıktıları:** Harness'ın projede ürettiği `docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md` ve `.harness/` yolları yalnızca yerelde tutulur ve **asla git'e eklenmez**. `pre-command-guard.sh` bu yolları hedefleyen `git add` (ör. `-f`) ve commit girişimlerini fiziksel olarak reddeder (`deny`).

---

## 3. Ön Gereksinimler

Harness kurulumundan önce geliştirme makinenizde aşağıdaki araçların ve eklenti bağımlılıklarının hazır olması gerekir:

1. **Sistem Araçları ve Platform İkilileri:**
   - POSIX `bash`, `jq`, `git`, `python3`, `uv`, `node` (`>= 20`).
   - GitHub CLI: `gh` (ve `gh auth status` ile doğrulanmış oturum).
   - Kod grafiği ve LSP ikilileri: `graphify` (`uv tool install graphifyy`); C# projeleri için `csharp-ls` ve `csharplspmcp` (`dotnet tool install -g csharp-ls`, `dotnet tool install -g csharplspmcp`).
   - Mobil geliştirme araçları (ilgili projelerde): iOS için `xcrun simctl`, Android için `adb` ve önerilen `android` CLI ikilisi (`PATH` üzerinde değilse `harness-doctor` `[WARN]` üretir).
2. **Claude Code Eklenti Bağımlılıkları (`.claude-plugin/plugin.json`):**
   - Marketplace kaynakları:
     ```bash
     claude plugin marketplace add anthropics/claude-plugins-official
     claude plugin marketplace add anthropics/knowledge-work-plugins
     ```
   - Proje kapsamında (`claude plugin install <eklenti> --scope project`) kurulması gereken zorunlu bağımlılıklar:
     - `superpowers@claude-plugins-official`
     - `chrome-devtools-mcp@claude-plugins-official`
     - `firebase@claude-plugins-official`
     - `postman@claude-plugins-official`
     - `playwright@claude-plugins-official`
     - `context7@claude-plugins-official`
     - `code-review@claude-plugins-official`
     - `pr-review-toolkit@claude-plugins-official`
     - `security-guidance@claude-plugins-official`
     - `revenuecat@claude-plugins-official`
     - `typescript-lsp@claude-plugins-official`
     - `csharp-lsp@claude-plugins-official`
     - `engineering@knowledge-work-plugins`
3. **Impeccable (Opsiyonel — UI/Frontend Projeleri İçin Önerilen):**
   - `npx impeccable install --scope=global` (kuruluysa ve dalda UI dosyası değişirse `ui-pass.json` sert PR/merge kapısı otomatik devreye girer; saf backend projelerinde tamamen pasiftir).
   - > **Tek Komutla Otomatik Kurulum:** Eksik marketplace kaynaklarını ve tüm eklenti bağımlılıklarını proje kapsamında idempotent biçimde kurmak için `"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only plugins --dry-run` ile önizleme yapıp `"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only plugins --yes` çalıştırabilirsiniz.
   - > **Not:** Kendi terminalinizde `${CLAUDE_PLUGIN_ROOT}` tanımlı değildir; komutlardaki bu ifadeyi eklentinin kurulu olduğu yolla değiştirin (GitHub marketplace kurulumunda `~/.claude/plugins/cache/alps-cc-harness/alps-cc-harness/<sürüm>`; oturumun `SessionStart` bağlamındaki `Harness scripts:` satırı mutlak betik yolunu da yazar). Dilerseniz doktoru doğrudan Claude'a oturum içinde çalıştırtabilirsiniz.

---

## 4. MCP Sunucuları Yapılandırması (`.mcp.json`)

Eklenti kök dizinindeki `.mcp.json` dosyası, harness'a özgü zorunlu `jev` ve `graphify` sunucularını ve macOS/iOS projeleri için opsiyonel `XcodeBuildMCP` sunucusunu tanımlar:

```json
{
  "mcpServers": {
    "jev": {
      "command": "/bin/bash",
      "args": ["-c", "$HOME/.config/typesafe/run-jev-mcp.sh"]
    },
    "graphify": {
      "command": "graphify",
      "args": ["serve"]
    },
    "XcodeBuildMCP": {
      "command": "npx",
      "args": ["-y", "xcodebuildmcp@latest", "mcp"]
    }
  }
}
```

`context7`, `playwright`, `revenuecat`, `typescript-lsp` ve `csharp-lsp` entegrasyonları doğrudan ilgili Claude Code eklenti bağımlılıkları tarafından sağlanır; `.mcp.json` içine ayrıca kopyalanmaz.

---

## 5. Güvenli `TYPESAFE_API_KEY` ve OpenRouter Yedeği Kurulumu

### `TYPESAFE_API_KEY` (`jev` Motoru)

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

### `agy` İnceleme Modeli ve Efor Ayarı (`.claude/settings.local.json` `env` Bloğu)

Her harici incelemenin (`spec-plan`, `pre-pr`, `tdd`) `agy -p` modeli ve efor seviyesi ayrı anahtarlarla belirlenir. Anahtar tanımlı değilse varsayılan `gemini-4-neon-medium` modeli ve `medium` efor kullanılır. Öncelik sırası: komut satırındaki `--model`/`--effort` > kabuk ortamı > `.claude/settings.local.json` > `.claude/settings.json` > varsayılan.

```json
{
  "env": {
    "HARNESS_AGY_MODEL_SPEC_PLAN": "gemini-4-neon-medium",
    "HARNESS_AGY_EFFORT_SPEC_PLAN": "medium",
    "HARNESS_AGY_MODEL_PRE_PR": "gemini-4-neon-medium",
    "HARNESS_AGY_EFFORT_PRE_PR": "medium",
    "HARNESS_AGY_MODEL_TDD": "gemini-4-neon-medium",
    "HARNESS_AGY_EFFORT_TDD": "medium"
  }
}
```

Örneğin yalnızca Pre-PR incelemesini daha güçlü bir modelle çalıştırmak için `HARNESS_AGY_MODEL_PRE_PR` değerini `gemini-4-carbon-high`, `HARNESS_AGY_EFFORT_PRE_PR` değerini `high` yapmanız yeterlidir. `-` ile başlayan değerler reddedilir.

### Sağlayıcı Öncelik Sırası (`.claude/settings.json` `env` Bloğu)

Harici inceleme sağlayıcılarının önceliği `HARNESS_REVIEW_PROVIDER_ORDER` ile belirlenir (virgülle ayrılmış `agy` ve/veya `openrouter`; varsayılan `agy,openrouter`). Listedeki ilk sağlayıcı `--provider` verilmediğinde çalışır; başarısız olursa (`exit 42`) JSON'daki `fallback` alanı listedeki sonraki sağlayıcıyı gösterir ve harness yine **sessiz fallback yapmaz**, kullanıcıdan onay ister. Listede olmayan sağlayıcı yedek olarak önerilmez; geçersiz değer `harness-doctor` tarafından `FAIL` raporlanır. Komut satırındaki `--provider` her zaman önceliklidir.

```json
{
  "env": {
    "HARNESS_REVIEW_PROVIDER_ORDER": "openrouter,agy"
  }
}
```

### OpenRouter İnceleme Yapılandırması (`.claude/settings.json` ve `.claude/settings.local.json` `env` Blokları)

OpenRouter modeli tanımlı değilse varsayılan `meta/muse-ember-1.1:free` kullanılır. Öncelik: `HARNESS_OPENROUTER_MODEL_<KIND>` (`SPEC_PLAN` / `PRE_PR` / `TDD`) > `HARNESS_OPENROUTER_MODEL` (tüm incelemeler) > varsayılan. Aynı genel anahtar `agy` için de vardır: `HARNESS_AGY_MODEL` / `HARNESS_AGY_EFFORT` (inceleme başına `HARNESS_AGY_*_<KIND>` anahtarları bunları ezer). Modeller paylaşılan proje ayar dosyası `.claude/settings.json` içindeki `env` bloğunda tanımlanır:

```json
{
  "enabledPlugins": {
    "alps-cc-harness@alps-cc-harness": true
  },
  "env": {
    "HARNESS_OPENROUTER_MODEL": "meta/muse-ember-1.1:free",
    "HARNESS_OPENROUTER_MODEL_PRE_PR": "<VENDOR/PRE_PR_MODEL_ID>"
  }
}
```

API anahtarı ise git'e girmeyen yerel `.claude/settings.local.json` dosyasının `env` bloğuna (veya kabuk ortamına) yazılır:

```json
{
  "env": {
    "OPENROUTER_API_KEY": "<YOUR_OPENROUTER_API_KEY>"
  }
}
```

`.claude/settings.local.json` dosyası mutlaka git tarafından yok sayılmalıdır: Claude Code dosyayı kendisi oluştururken `.gitignore`'a ekler; dosyayı elle oluşturduysanız `.claude/settings.local.json` satırını `.gitignore`'a kendiniz ekleyin. Anahtarı asla commit etmeyin.

`harness-doctor`, `OPENROUTER_API_KEY` değerini hiçbir zaman ekrana veya günlüklere basmaz; ancak anahtar eksikse veya `HARNESS_REVIEW_PROVIDER_ORDER` geçersizse `FAIL` raporlar. Model değişkenleri isteğe bağlıdır (varsayılan model kullanılır).

> [!CAUTION]
> Asla gerçek gizli anahtarınızı (`TYPESAFE_API_KEY`, `OPENROUTER_API_KEY`) git tarafından izlenen kaynak kodlara, paylaşılan ayar dosyalarına, dokümanlara veya genel kanallara eklemeyin.

---

## 6. Ortam Doğrulaması (`harness-doctor`)

Kurulumu tamamladıktan sonra proje kapsamını, eklenti bağımlılıklarını, `.mcp.json` sunucularını, OpenRouter değişkenlerini, `.gitignore` kapsamını ve proje kurallarını doğrulamak için `harness-doctor` çalıştırın. Betikler projede değil, eklentinin kurulu olduğu dizindedir: `${CLAUDE_PLUGIN_ROOT}` bu dizini gösterir ve her oturumun `SessionStart` bağlamındaki `Harness scripts:` satırı mutlak yolu verir (kendi terminalinizde bu yolu kullanın):

```bash
# İnsan tarafından okunabilir renkli terminal çıktısı
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh

# Belirli bir proje çalışma alanını dışarıdan denetlemek için
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --workspace /yol/proje

# Makine tarafından okunabilir JSON çıktısı
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --json
```

Eksik eklenti bağımlılıklarını (proje kapsamında), harness çıktıları için zorunlu `.gitignore` satırlarını ve proje kurallarını (`.claude/rules/`) idempotent biçimde onarmak için:

```bash
# Yalnızca uygulanacak düzeltmeleri önizle (değişiklik yapmaz)
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --dry-run

# Tüm grupları (plugins, gitignore, rules) onay sormadan onar
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --yes

# Yalnızca tek bir grubu onar: plugins | gitignore | rules
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only plugins --yes
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only gitignore --yes
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only rules --yes

# Eklenti bağımlılıkları için eşdeğer alt komut kullanımı
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh setup-deps --yes
```

- **Proje Kurallarının Kopyalanması (`.claude/rules/`):** Claude Code eklentileri kural dosyalarını doğrudan dağıtamadığından `--fix` (veya `--fix --only rules`), eklentideki `rules/*.md` dosyalarını (`AGENTS.md`, `android-kotlin.md`, `angular-typescript.md`, `dotnet-clean-arch.md`, `ios-swift.md`) projenin `.claude/rules/` dizinine kopyalar. Eksik dosya varsa `FAIL`, yerel kopya eklentideki sürümden farklıysa `WARN` üretilir; mevcut farklı dosyalar asla ezilmez.
- **Git-Dışı Harness Çıktıları (`.gitignore`):** `harness-doctor`, projenin `.gitignore` dosyasının `docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md` ve `.harness/` yollarını kapsadığını denetler (eksikse `FAIL`); `--fix` (veya `--fix --only gitignore`) eksik satırları otomatik ekler.

---

## 7. Yaşam Döngüsü ve Mimari Akış

```mermaid
flowchart TD
    Start(["Oturum Başlatma"]) --> H1["SessionStart Hook (Proje Kapsamı, Dal, Model & Kanon Durumu)"]
    H1 --> Orch["harness-orchestrator (jev_classify ile İş Boyutlandırma)"]
    Orch -->|quick_fix| Quick["stamp-gate.sh quick-fix (track.json Muafiyeti)"]
    Quick --> ExecQuick["Cerrahi TDD & run-quiet.sh"]
    ExecQuick --> PR["gh pr create (Sert Kapı)"]
    Orch -->|bug / small / full| Brain["superpowers:brainstorming / Plan"]
    Brain --> Dep["dependency-versions (Context7 & Sürüm Kilidi)"]
    Dep --> Arch["architecture-tradeoffs (ADR & Artı/Eksi Seçimi)"]
    Arch --> Plan["superpowers:writing-plans (DDD & Fitness Testleri)"]
    Plan --> Worktree["superpowers:using-git-worktrees (İzole Dal)"]
    Worktree --> Exec["SDD / Yürütme (Ana Oturum Duyarlı Model Kilidi)"]
    Exec --> Ready["pre-pr-readiness (Build/Test -> UI -> 2-Tur pre-pr -> Mutation (artımlı) -> Retro -> Yerel Walkthrough)"]
    Ready --> PR
    PR --> Stop["Stop Gate (Tek Geçişli pr-auditor Zorunluluğu)"]
    Stop --> Review["review-pr (pr-auditor 7 Boyutlu Tek Geçiş + clear-pr-audit)"]
    Review --> Done(["PR İncelemesi Tamamlandı"])
```

### Birleşik Pre-PR Kapısı, Harici İnceleme, `quick_fix` Muafiyeti ve Model Yönlendirme

- **Birleşik 2 Turlu Pre-PR Kapısı (`pr-review-pass.json`, `exit 43`):** `pre-pr-readiness` sırasıyla `(1) run-quiet.sh` derleme/test/fitness koşusunu, `(2)` UI değiştiyse + `impeccable` kuruluysa `stamp-gate.sh ui` (`ui-pass.json`) damgasını, `(3)` `stamp-gate.sh review --kind pre-pr --auto-stamp` incelemesini, `(4)` mutasyon kapısını (`mutation.json`), `(5)` retro'yu, `(6)` kod donması sonrası parking-lot/Walkthrough'u ve `(7)` `verify-pr-stamps` kontrolünü yürütür (v1.0.6: pahalı mutasyon kapısı artık en sonda). 1. turda Domain Canon, Clean Architecture, 7-Yüzey Güvenlik ve TDD kapsamı tek geçişte denetlenir; bulgu varsa tek toplu düzeltme (*batch fix*) commit edilir ve 2. tur yalnızca regresyon/kapanış kontrolü yapar. 2. turda da `FAIL` (veya 3 ardışık hata) olursa **`exit 43`** devre kesicisi tetiklenip döngü durdurulur (`--reset-rounds`, `--circuit-breaker-override`, manuel `PASS`, `mutation --llm-report` ve korumalı `.harness/state/` dosyalarını silme komutları `ask` onayına bağlıdır).
- **Harici `agy -p` + Gemini İncelemesi ve OpenRouter Fallback (`exit 42`):** Harici incelemeler birincil olarak `agy -p` üzerinden Gemini modelleriyle yürütülür (varsayılan: her inceleme için `gemini-4-neon-medium` / `medium`; `HARNESS_AGY_MODEL_*` / `HARNESS_AGY_EFFORT_*` ile incelemeye özel değiştirilebilir). `agy` yalnızca o çalıştırmaya özel, salt okunur bir `--settings` JSON'ı ile çağrılır: tüm MCP araçları (`mcp(*)`), komut çalıştırma ve dosya yazma/düzenleme araçları reddedilir, yalnızca `read_file(*)` izinlidir; `--dangerously-skip-permissions` asla kullanılmaz. Başsız (headless) modda bir araç izni otomatik reddedilirse sebep `agy headless permission denied (mcp/tool)` olarak raporlanır. `agy` CLI kurulu değilse, erişilemezse veya zaman aşımına uğrarsa komut tur hakkı yakmadan ve sessiz fallback yapmadan `reason`/`fallback` JSON çıktısıyla **`exit 42`** döner. Ana ajan kullanıcıya `AskUserQuestion` ile sorar; kullanıcı onaylarsa aynı komut `--provider openrouter` bayrağıyla (`.claude/settings.json` `env` bloğundaki `HARNESS_OPENROUTER_MODEL_*` ve `OPENROUTER_API_KEY` kullanılarak) yeniden çalıştırılır. 2 turlu **`exit 43`** devre kesicisi her iki sağlayıcıda da aynı şekilde geçerlidir.
- **Kod Donması Sonrası Yerel Walkthrough (`docs/walkthroughs/*.md`, isteğe bağlı — `HARNESS_WALKTHROUGH`):** Walkthrough **varsayılan olarak üretilmez ve zorunlu değildir**. Projenin `.claude/settings.json` `env` bloğuna `"HARNESS_WALKTHROUGH": "on"` (`1`/`true`/`yes`/`enabled`/`required`) eklenirse (ya da ortam değişkeni olarak verilirse) etkinleşir; `pre-command-guard.sh` yalnızca o zaman `gh pr create` ve yerel `git merge` öncesi walkthrough arar, `pr-auditor` Boyut 7 aksi halde `N/A (walkthrough disabled)` raporlar. Etkinken: `pr-review-pass.json` (`PASS`) alındıktan **sonra** `docs/parking-lot.md` üzerindeki çözülmüş maddeler temizlenir ve tüm diff dosyalarını `Ne`/`Neden` açıklamalarıyla kapsayan 2-Mermaid Walkthrough **yalnızca yerelde** üretilir (harness çıktıları git'e eklenmez ve commit edilmez; `codeTreeSha` değişmez). Ardından `stamp-gate.sh verify-pr-stamps` ve temiz `git status` doğrulanarak `gh pr create` açılır.
- **`quick_fix` Dal Muafiyeti (`track.json`) ve Tek Geçişli Post-PR:** `stamp-gate.sh quick-fix` (veya `track --class quick_fix`) kayıtlı dallarda `verify-pr-stamps`, `gh pr create` ve yerel `git merge` kapıları dosya/satır sınırı olmaksızın Pre-PR damgalarını ve Walkthrough'u atlar (Spec/Plan veya `pre-pr-review.json` varken geç `quick-fix` kaydı `ask` kullanıcı onayı gerektirir). `gh pr create` sonrası `stop-gate.sh` tüm dallarda tek geçişli `pr-auditor` denetimini zorunlu kılar (`quick_fix` için Boyut 7 Walkthrough `N/A (quick_fix exempt)` olur).
- **Mutasyon Kapısı (`mutation.json`) ve Telemetri:** Pre-PR incelemesinden **sonra** (v1.0.6; en pahalı kapı en sonda) `stamp-gate.sh mutation --auto-stamp` değişen kaynak dosyalarda mutasyon testi çalıştırır (7 yerleşik profil: `ts-stryker`, `dotnet-stryker`, `kotlin-pit`, `swift-muter`, `python-mutmut`, `go-mutesting`, `rust-cargo-mutants`; eşik varsayılan `70`). `pass` veya gerekçeli `skipped` sonucu `codeTreeSha`'ya bağlı `mutation.json` damgası üretir; `fail`/`error`/`needs_llm` asla damgalanmaz. 2. `FAIL` (veya 3 ardışık hata) **`exit 43`** devre kesicisini tetikler. Araç yoksa `needs_llm` döner: ajan 5–10 hedefli mutant üretir ve `ask` onayına bağlı `--llm-report` ile içeri alır (`mode: llm`). `verify-pr-stamps` bu damgayı zorunlu kılar (`quick_fix` muaf). Mutasyon ve Pre-PR kapı sonuçları `.harness/metrics.jsonl` dosyasına (git dışı) eklenir; `stamp-gate.sh lessons-suggest` yalnızca **önerilen** `lessons.md` satırlarını stdout'a basar, dosyaya yazmaz.
- **Mutasyon Çalışma Klasörü, `{solution}` ve `root` (v1.0.3):** Profil hangi klasörde eşleştiyse (repo kökü ya da bir seviye alt klasör; klasör adı sabit değildir) `check` ve `run` o klasörde çalışır; `report`, `cleanupPaths` ve `{repeat:…}` / `{changed_files}` / `{changed_files_space}` yolları da o klasöre göre göreli çözülür, klasör dışındaki dosyalar atılır. `.harness/mutation.json` override'ı da aynı klasör çözümünü kullanır (override `detect` alanı varsa marker taraması, yoksa repo kökü). Yer tutucular: `{solution}` (çalışma klasöründeki tek `.slnx`/`.sln` dosya adı; yoksa boş), `{solution:--solution}` (varsa `--solution X.slnx`, yalnızca `.csproj` eşleşmesinde tamamen düşer) ve `{exclude:--mutate}` (profildeki `exclude` listesi). `dotnet-stryker` varsayılanları: `check` = `dotnet stryker --help` (Stryker 5.x'te `--version` hata verir), `exclude` = `["!**/tests/**"]` (test destek projeleri mutasyona girmez; override'da `"exclude": [...]` ile değiştirilir, `[]` ile kapatılır) ve **`timeout` = 5400 sn** (Stryker her proje için ayrı ilk test koşusu yapar; override'da `"timeout"` ile ayarlanır, diğer profillerde varsayılan 1800 sn). Override'a `"root": "src/backend"` eklenerek bir seviyeden derin klasörler seçilir (repo köküne göreli, kök dışına çıkamaz); birden fazla `.sln` varsa `"solution": "X.slnx"` ile seçilir. **Aynı profil birden fazla alt klasörde eşleşirse** (ör. `backend/` ve `tools/`) ilki sessizce seçilmez: `matches multiple directories … set "root"` hatasıyla `status: error` döner. **Farklı dillerdeki eşleşmelerde** (ör. `backend/` .NET + `admin/` TypeScript) mevcut davranış korunur: kökte eşleşme varsa o, yoksa alfabetik ilk alt klasörün profili seçilir; diğer dillerdeki değişen dosyalar `uncoveredFiles` olarak raporlanır (`--llm-fallback` ile `needs_llm`, yoksa `error`). Çoklu profil desteği kapsam dışıdır (parking-lot).
- **Mutasyon Grupları (`dotnet-stryker`, v1.0.4, opt-in):** `.harness/mutation.json` içinde `groups` ile proje grubu ↔ test projesi eşleştirilir; her grup `--project <proje>` ve her test projesi için `--test-project` ile koşar (Stryker 5.x tek `--project` aldığından grup içi projeler ayrı koşulara bölünür; yalnızca değişen dosyası olan projeler koşar). Gruplar **sırayla** çalışır (aynı anda tek Stryker süreci), her biri `StrykerOutput/<grup>/…` altına yazar. Skor tüm gruplarda **mutant sayısıyla ağırlıklıdır** (`Σ(killed+timeout) / Σ mutant`; grup ortalaması değil); `survived` birleşir ve her kayda `group` eklenir; JSON çıktıda `groups[]` özeti (`name, status, durationSec, killed, survived, timeout, score`) bulunur. Bir grup hata verirse (rapor yok, çökme, timeout) kapı `status: error` olur ve `reason` hangi grubun neden düştüğünü yazar; diğer grupların özeti korunur. Değişen dosyası olmayan grup `skipped` raporlanır. `timeout` toplam, `groupTimeout` grup başına süredir. `skipTrivialProjects: true` hiç `.cs` içermeyen ya da yalnızca bildirim/sabit üye içeren projeleri eler (şüphede projeyi dahil eder; atlananlar `skippedProjects`, hiçbir grubun koşmadığı dosyalar `unmappedFiles` içinde listelenir). `projects` / `excludeProjects` glob destekli; `groups` olmadan bu alanlar tek örtük `default` grubu tanımlar (üst düzey `testProjects` gerekir). Alanlar yoksa 1.0.3 davranışı aynen korunur. Örnek:

```json
{
  "profile": "dotnet-stryker",
  "root": "backend",
  "skipTrivialProjects": true,
  "excludeProjects": ["src/Legacy/*/*.csproj"],
  "timeout": 5400,
  "groupTimeout": 1800,
  "groups": [
    {"name": "core",
     "projects": ["src/BuildingBlocks/Kedo.BuildingBlocks/Kedo.BuildingBlocks.csproj"],
     "testProjects": ["tests/Kedo.UnitTests/Kedo.UnitTests.csproj"]},
    {"name": "persistence",
     "projects": ["src/BuildingBlocks/Kedo.BuildingBlocks.Persistence/*.csproj"],
     "testProjects": ["tests/Kedo.IntegrationTests/Kedo.IntegrationTests.csproj",
                      "tests/Kedo.UnitTests/Kedo.UnitTests.csproj"]}
  ]
}
```

- **Mutasyon Pre-PR'dan Sonra + Artımlı Yeniden Onay + Yalnızca-Test Kuralları (v1.0.6):** Pre-PR dakikalar, mutasyon saatler sürer; mutasyon Pre-PR'dan önce koşunca her Pre-PR düzeltmesi pahalı kapıyı yeniden ödetiyordu (gerçek projede 92 dosyalık değişiklik için 3 tam koşu). Yeni sıra: `build/test → UI → Pre-PR → mutasyon → retro → post-freeze → verify-pr-stamps → gh pr create`. Mutasyon geçerli bir Pre-PR onayı olmadan çalıştırılırsa **uyarı verir, engellemez**.
  - **Artımlı mutasyon:** `mutation.json` artık taban bilgisini taşır (`schemaVersion: 2`, `headOid`, `runKind`, `basedOn`, `chain`, `configHash`, `mutatedFiles`, `carriedFiles`, dosya bazında `fileResults`). Önceki onay geçerli bir tabansa (aynı dal, `codeTreeSha` kayıtlı `headOid` ağacıyla eşleşiyor, profil/grup yapılandırması aynı) `stamp-gate.sh mutation --auto-stamp` **otomatik** olarak yalnızca taban→HEAD farkındaki üretim dosyalarını mutasyona sokar (grup modunda yalnızca ilgili birimler), diğer sonuçları taşır, birleşik ağırlıklı skoru eşikle karşılaştırır ve yeni `codeTreeSha` ile damgalar. `--full` her zaman tam koşu zorlar; `--incremental` tam koşuya düşmek yerine hata verir (saatlerce sürecek sürprizi önler). Otomatik varsayılan güvenlidir çünkü her şüpheli durum tam/geniş koşuya düşer ve nedeni JSON'a yazar. Stryker'ın kendi `--since` özelliği kullanılmadı (kapsam dışı; parking-lot).
  - **Yalnızca test değişikliği** (test kalıbı `testPatterns` ile profil bazında; .NET: `tests/**`, `**/*Tests.cs`, `**/*.Tests/**`): test **eklemek/değiştirmek** mutasyon onayını geçerli bırakır (araç hiç çalışmaz, `runKind: "carried"`); test **silmek** etkilenen grupların tamamını yeniden koşturur; üretim dosyası silme/yeniden adlandırma o dosyanın grubunu, `.csproj`/build/yapılandırma değişikliği veya bozuk/eski/kopuk taban tam koşuyu gerektirir. Pre-PR onayı (`pr-review-pass.json`, `headOid` taşır) PASS sonrası yalnızca test eklendi/değişti ise geçerli kalır (dış inceleme çağrılmaz); üretim dosyası değiştiyse **regresyon modunda** yalnızca yeni fark incelenir (2 turlu devre kesici aynen); test silinmesi veya doküman değişikliği Pre-PR onayını bayatlatır (TDD kapsamı sessizce düşebilir).
  - **`verify-pr-stamps` sınıflandırır:** `codeTreeSha` uyuşmazlığı doğrudan hata yerine `test-only change (added: N, modified: M) ... stamp still valid` notu (exit 0) veya `production files changed: <liste>; run ... mutation --auto-stamp (incremental ...)` / `review --kind pre-pr --auto-stamp (regression mode ...)` (exit 1) verir. Yerel `git merge` kapısı ve `ui-pass.json` katı kalır.
  - **Güvenlik:** eşik (`>= 70`), 2. `FAIL`/3 hata → `exit 43`, `--reset-rounds`/`--llm-report`/`--threshold < 70`/manuel `PASS`/`--circuit-breaker-override` `ask` kilitleri değişmedi. `retro` raporu tam/artımlı/taşınan koşuları süre ve dosya sayısıyla ayrı gösterir.
  - **Örnek artımlı damga (özet):**
    ```json
    {"status":"pass","score":71.43,"threshold":70,"schemaVersion":2,"runKind":"incremental",
     "codeTreeSha":"<yeni>","headOid":"<HEAD>",
     "basedOn":{"codeTreeSha":"<önceki>","headOid":"<önceki HEAD>","runKind":"full","timestamp":"..."},
     "chain":[{"codeTreeSha":"<önceki>","headOid":"...","runKind":"full","timestamp":"..."}],
     "mutatedFiles":["backend/src/Core/A.cs"], "carriedFiles":["backend/src/Core/B.cs","..."],
     "incremental":{"rerunGroups":["core"],"carriedGroups":["pers"],"droppedFiles":[],
       "classification":{"state":"production","prodModified":["backend/src/Core/A.cs"],"testAdded":[]}},
     "fileResults":[{"files":["backend/src/Core/A.cs"],"group":"core","project":"src/Core/Core.csproj",
       "killed":2,"timeout":0,"survived":8,"noCoverage":0,
       "survivedMutants":[{"file":"backend/src/Core/A.cs","line":100,"mutator":"Cond"}]}],
     "configHash":"…","durationSec":612.4}
    ```
- **Mutasyon Grupları: Çözüm Bağlamı, Tanı ve `--dry-run` (v1.0.5):** Stryker 5.x, çalışma klasöründe `.sln`/`.slnx` görürse çözüm moduna geçer ve `--test-project` kabul etmez. Bu yüzden her grup birimi varsayılan olarak kaynak projenin kendi klasöründen koşar (`"unitCwd": "project"`); `--project`, `--test-project`, `--output` yolları o klasöre göre otomatik üretilir (`../../tests/T/T.csproj` gibi `..` içerebilir, kullanıcı yapılandırmasındaki `..` / kök dışı yollar yine reddedilir). `"unitCwd": "root"` 1.0.4 düzenini (override `root` klasörü) korur. Seçilen klasörde hâlâ çözüm dosyası varsa Stryker başlamadan klasör/dosya/çözüm yolu içeren açık hata verilir. Her koşunun stdout+stderr çıktısı `StrykerOutput/<grup>/<n>-<proje>/stryker.log` dosyasına yazılır; hata olursa son 25 satır `reason` ve grup özetine (`logTail`, `logFile`) eklenir ve log git dışı `.harness/mutation-logs/<grup>/<n>-<proje>.log` yoluna kopyalanır (`StrykerOutput` yine temizlenir; aksi halde bırakılan dosyalar sonraki koşuda "kirli ağaç" hatası verirdi). `stamp-gate.sh mutation --dry-run` yapılandırmayı doğrular ve her birim için komut, cwd ve log yolunu basar; Stryker'ı, kontrol komutunu, damgaları, tur/hata sayaçlarını ve metrikleri çalıştırmaz/değiştirmez. **Devre kesici:** araç başlamadan bulunan yapılandırma hataları (geçersiz override, eşleşmeyen glob, çözüm bağlamı vb.; JSON'da `errorKind: "config"`) `consecutiveErrors` sayacını artırmaz; araç çalıştıktan sonraki gerçek hatalar (çökme, timeout, rapor yok) artırır. Gerçek dotnet-stryker 5.x ile doğrulanmadı (testler stub kullanır); ilk gerçek koşudan önce `--dry-run` önerilir.

- **Retro ve Mutant Belleği:** `stamp-gate.sh retro [--last N] [--out FILE]` metrik kayıtlarından Markdown retro raporu (kapı FAIL oranları, `exit 43` sayısı, skipped/llm payı, hayatta kalan mutatörler, **PROPOSED harness changes**, **Eşik kalibrasyonu önerisi** ve başarılı `mode: llm` koşuları için **Taslak mutasyon profili önerisi**) üretir; `lessons-suggest` tekrar eden mutantlar için TDD ipuçları önerir. Yalnızca öneri/stdout üretir; `.harness/mutation.json`, hook, guard ve kurallar asla otomatik değişmez — onaylanan öneriler `harness-retro` skill'iyle normal feature dalı + PR akışından geçer.
- **On-Demand Uzman Alt Ajanlar (`canon-auditor` & `security-reviewer`):** Zorunlu PR kapısından çıkarılmıştır; derin Pre-Spec/Pre-Plan, `entropy-sweep` veya özel güvenlik/kanon denetimleri için isteğe bağlı (**on-demand**) olarak çağrılır.
- **Ana Oturum Duyarlı Alt Ajan Model Yönlendirmesi, `Workflow` Koruması ve Fable Yasağı:** `Agent` aracı ve `Workflow` betikleri yalnızca `inherit | haiku | sonnet | opus` modellerini kabul eder. Fable modeli **hiçbir yerde kullanılmaz**: yasaklı bir modeli taşıyan `Agent` çağrıları ve izin verilen dört değer dışında `model:` içeren `Workflow` betikleri `pre-subagent-guard.sh` tarafından fiziksel olarak reddedilir (`deny`); ana oturum Fable ise `inherit` çözümlemesi `opus` yazar. Her dinamik `Agent` çağrısından önce `stamp-gate.sh dispatch` ile kaydedilen karmaşıklık katmanı, ana oturum modeline göre aşağıdaki tabloyla çözümlenir:

  | Katman (varsayılan efor) | `opus` / `custom` | `sonnet` | `opusplan` | `haiku` / `unset` |
  | :--- | :--- | :--- | :--- | :--- |
  | `trivial_lookup` (`LOW`) | `haiku` | `haiku` | `haiku` | `haiku` |
  | `bounded_execution` (`MEDIUM`) | `opus` | `inherit` | `inherit` | `sonnet` |
  | `multi_module_integration` (`HIGH`, on-demand `canon-auditor` tabanı) | `inherit` | `opus` | `opus` | `opus` |
  | `critical_architecture_or_audit` (`MAX`, on-demand `security-reviewer`; `pr-auditor` modelini bu katmandan alır, eforu varsayılan `HIGH`'tır) | `inherit` | `opus` | `opus` | `opus` |

  Düşük eforlu (`low`) `opus` oturumu `sonnet` sütununu kullanır; `pr-auditor` varsayılan eforu `HIGH`'tır; ana oturum eforu `xhigh` veya `max` ise (ya da dispatch kaydı `XHIGH`/`MAX` ise) efor buna yükselir. `pre-subagent-guard.sh`, dispatch kuyruğunu `flock` ile atomik tüketip `updatedInput` üzerinden `model`, `effort` ve `[EFFORT_PROFILE: ...]` başlığını kilitler.

- **Yönlendirme profili (`HARNESS_ROUTING_PROFILE`, `quality` | `economy`; ortam değişkeni veya projenin `.claude/settings.json` `env` alanı; varsayılan `quality`):** `quality` yukarıdaki tablodur. `economy` yalnızca tek hücreyi değiştirir: ana oturum `opus`/`fable`/`custom` iken `bounded_execution` → `sonnet`. Diğer tüm hücreler, `multi_module_integration`, `critical_architecture_or_audit`, sabit ajanlar (`pr-auditor`, `security-reviewer`), `canon-auditor` tabanı ve efor kilidi aynen kalır. Geçersiz değerde `dispatch`/`select-model` 1 koduyla çıkar; guard `quality`'ye düşüp uyarıyı bildirir. Uygulanan profil dispatch kaydında (`routingProfile`), guard çıktısının `permissionDecisionReason` alanında ve `.harness/metrics.jsonl` içinde görünür.
- **Kararlı `detached-wt-*` Slug'ı:** Linked Git worktree'lerde `detached HEAD` durumunda `common.sh` ve `harness_core.py`, commit hash'ine bağlı değişen `detached-<7sha>` yerine worktree dizin adına sabitlenen `detached-wt-*` (`detached-wt-<ad>`) slug'ını üretir. Böylece işçi/worktree oturumunda yeni commit atıldığında `.harness/state/detached-wt-<ad>/` altındaki `context7` ve diğer damgalar bozulmaz.

---

## 8. Bileşenler Özeti

| Kategori | Bileşen | Açıklama |
| :--- | :--- | :--- |
| **Kancalar (`hooks/hooks.json`)** | `session-start.sh` | Oturum başında proje kapsamını (`enabledPlugins`) doğrular; dal, aktif oturum modeli (`model`), kanon ve `tree-state.json` damga/devre-kesici durumunu `additionalContext` ile enjekte eder; soket yoksa `harness-daemon`'ı başlatır. |
| | `pre-edit-guard.sh` | `Write\|Edit` çağrılarında `main` dalı üretim kodu kilidi, kardeş worktree çözümlemesi, `.harness/state/` korumalı durum dosyası yazma kilidi, doküman sonu sözlük kapısı ve güvenlik süzgeci. |
| | `pre-command-guard.sh` | `Bash` çağrılarında `cd`/`git -C` worktree çözümlemesi, paket kurulum doğrulaması, harness çıktılarının git'e eklenme engeli (`deny`), logcat koruması, devre kesici / `--llm-report` / geç `quick_fix` `ask` kilidi ve `quick_fix` uyumlu sert PR açma kapısı. |
| | `pre-subagent-guard.sh` | `Agent\|Workflow` eşleştiricisiyle ana oturum (`opus`, `sonnet`, `opusplan`, `haiku`) duyarlı model ve efor `updatedInput` kilidi, Fable ve izin dışı `model:` reddi (`deny`) ve `flock`-atomik `pendingQueues` tüketimi. |
| | `post-command-hooks.sh` | Başarılı PR sonrası etkin worktree + `session_id` kayıtlı denetim bayrağı (`pr-audit-pending.json`) ve asenkron `graphify` güncellemesi. |
| | `stop-gate.sh` | `session_id` izolasyonuyla yalnızca PR açan oturumda tek geçişli `pr-auditor` çalıştırılmadan çıkışı engeller (`decision: block`). |
| **Arka Plan Daemon (`sidecars/harness-daemon/`)** | `daemon.py` | Sıfır gecikmeli Unix socket kanca motoru (`HARNESS_AUTO_START_DAEMON=1` otomatik başlatma, `daemon.lock` tekilliği), tekil kuyruklu asenkron `graphify`, doktor/`tree-state.json`/spec önbelleği ve iOS crash izleyici. |
| **Ortak Çekirdek (`scripts/lib/`)** | `harness_core.py` | `harness-daemon` ile tüm yerel fallback kanca ve teşhis betikleri arasında paylaşılan tek doğruluk kaynağı. |
| **Yardımcı Betikler (`scripts/`)** | `run-quiet.sh` | Derleme/test loglarını sessize alır; tek satır özet ve `.harness/logs/last.log` kaydı döner. |
| | `mobile-logs.sh` | iOS Simulator `.ips` crash ve Android Emulator logcat süzgeci. |
| | `stamp-gate.sh` | Birleşik Pre-PR damgası (`pr-review-pass.json`), mutasyon kapısı (`mutation.json`), `track` / `quick-fix` (`track.json`), koşullu `ui-pass.json`, on-demand `canon`/`security`/`tdd`, `agy -p` / OpenRouter (`review --kind spec-plan\|pre-pr\|tdd`, `exit 42` fallback + 2 turlu `exit 43` devre kesici), `retro`, `lessons-suggest` ve `dispatch` yöneticisi. |
| | `harness-doctor.sh` | Proje kapsamı, 13 eklenti bağımlılığı, `.mcp.json`, `TYPESAFE_API_KEY`, OpenRouter `env` değişkenleri, `.gitignore`, `.claude/rules/`, koşullu `impeccable_ui`, Git hook bütünlüğü ve ortam sağlığı denetim/onarım aracı. |
| **Proje Kuralları (`rules/`)** | `AGENTS.md` ve 4 platform kuralı | `harness-doctor.sh --fix` ile projenin `.claude/rules/` dizinine kopyalanan koşulsuz (`AGENTS.md`) ve `paths:` kapsamlı (`android-kotlin.md`, `angular-typescript.md`, `dotnet-clean-arch.md`, `ios-swift.md`) mimari kurallar. |
| **Alt Ajanlar (`agents/`)** | `canon-auditor.md` | Domain glossary, flows ve Clean Architecture için on-demand uzman denetçi (`inherit`/`opus` + `HIGH` taban). |
| | `security-reviewer.md` | `security-guidance` destekli, 7-yüzey PR diff güvenlik açığı ve secret taraması için on-demand uzman denetçi (`inherit`/`opus` + `MAX`). |
| | `pr-auditor.md` | Niyet çapası ve `quick_fix` Walkthrough muafiyetli 7 boyutlu tek geçişli Post-PR denetçisi (`inherit`/`opus` + varsayılan `HIGH`; ana oturum eforu `XHIGH`/`MAX` ise `XHIGH`/`MAX`). |
| **Skill'ler (`skills/`)** | 12 Süreç Skill'i | Orkestrasyon, birleşik Pre-PR, tek geçişli `review-pr`, mimari trade-off, sürüm kilidi, alan kanonu, entropi taraması, retro, doktor, E2E, mobil teşhis ve RevenueCat. |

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
| **Circuit Breaker (Devre Kesici — `exit 43`)** | Birleşik Pre-PR ve Spec/Plan incelemelerini en fazla 2 turla (`1. Tur Tam Denetim + 2. Tur Regresyon`) sınırlayıp 2. tur sonunda `FAIL` veya 3 ardışık hata oluşunca otomatik döngüyü kesen koruma. |
| **Clean Architecture** | İş kurallarını (Domain ve Application) veritabanı, UI ve dış kütüphanelerden (Infrastructure) izole eden yazılım mimarisi. |
| **Context Rot (Bağlam Çürümesi)** | Uzun terminal ve derleme çıktılarıyla yapay zeka modelinin çalışma belleğinin dolması ve kuralları unutmaya başlaması sorunu. |
| **Engineering Harness** | Yapay zeka ajanlarının hata yapmasını ve kurallardan sapmasını engelleyen kancalar, kurallar ve denetim kapıları çerçevesi. |
| **Flowchart** | Bileşenler arasındaki katman hiyerarşisini ve bağımlılık yönünü gösteren görsel akış şeması. |
| **Harness Retro (`stamp-gate.sh retro`)** | Telemetriden (`.harness/metrics.jsonl`) kapı başarısızlıklarını özetleyen ve yalnızca metin olarak iyileştirme önerileri sunan, insan onaylı retro raporu. |
| **Idempotency** | Aynı komut veya işlemin defalarca çalıştırıldığında sistemde ilk işlem haricinde ek bir yan etki üretmemesi güvencesi. |
| **Impeccable (Conditional UI Gate)** | UI/Frontend dosyaları değiştiğinde ve Impeccable kurulu olduğunda `stamp-gate.sh ui` (`impeccable detect --json` / `P0=0, P1=0`) ile `ui-pass.json` damgasını zorunlu kılan; `DO_NOT_TRACK=1` ve `IMPECCABLE_LIVE_COPY_AGENT=chat\|off` korumalı opsiyonel modül. |
| **jev (TypeSafe System One)** | Ajan kararlarını ve kod diff'lerini sunucu tarafında bağlam kirletmeden olasılıksal olarak puanlayan değerlendirme motoru. |
| **LSP (Language Server Protocol)** | Derleyici düzeyinde tip kontrolü, referans sorgulama ve sembol tanılamalarını ajana sunan standart protokol. |
| **MCP (Model Context Protocol)** | Yapay zeka ajanlarının harici araçlar, dil sunucuları ve platformlara bağlanmasını sağlayan açık protokol. |
| **Mutation Gate (`mutation.json`)** | Kaynak koda küçük kasıtlı hatalar (mutant) enjekte edip testlerin bunları yakalama oranını (mutasyon skoru) ölçen, `codeTreeSha`'ya bağlı kalite kapısı. |
| **OpenRouter** | `HARNESS_REVIEW_PROVIDER_ORDER` ile birincil veya yedek yapılabilen inceleme sağlayıcısı; `exit 42` durumunda `AskUserQuestion` üzerinden kullanıcı onayıyla devreye girer. Varsayılan model `meta/muse-ember-1.1:free`, `.claude/settings.json` `env` bloğundan değiştirilebilir. |
| **opusplan** | Salt-okunur Planlama (`EnterPlanMode` — Opus Planner) ile hızlı Yürütme (`ExitPlanMode` — Sonnet Executor) fazları arasında geçiş yapan ve denetçi alt ajanları `opus` katmanına kilitleyen iki fazlı Claude Code oturum modu. |
| **Outbox Pattern** | Veritabanı durum değişikliği ile buna bağlı olay bildirimlerinin aynı işlemde atomik olarak kaydedilip güvenle iletilmesi deseni. |
| **Post-Freeze Walkthrough** | Tüm testler ve `pr-review-pass.json` incelemesi bitip kod sabitlendikten sonra `codeTreeSha` ve git geçmişi bozulmadan yerelde tek seferde üretilen mühendislik PR rehberi. |
| **PreToolUse & PostToolUse** | Claude Code'da bir aracın çalışmasından hemen önce (Pre) ve tamamlanmasından hemen sonra (Post) tetiklenen yaşam döngüsü kancaları. |
| **Sequence Diagram** | İstemci ile sunucu arasındaki mesajlaşma ve metot çağrı sırasını adım adım gösteren zaman eksenli UML diyagramı. |
| **Subagent Dispatch** | Ana ajanın `Agent` alt ajanını çalıştırmadan önce işin karmaşıklığını sınıflandırıp uygun model ve efor profilini damgalaması süreci. |
| **Track Exemption (`track.json` / `quick_fix`)** | `jev_classify` ile `quick_fix` olarak sınıflandırılan dalları dosya/satır sınırı olmaksızın Pre-PR damgaları ve Walkthrough zorunluluğundan muaf tutan dal bazlı durum kaydı. |
| **Ubiquitous Language** | Ekip, dokümanlar ve kaynak kod arasında terim karmaşasını önlemek için kullanılan ortak ve tekil alan dili sözlüğü. |
| **Unified Pre-PR Gate (`pr-review-pass.json`)** | Domain Canon, Clean Architecture, 7-Yüzey Güvenlik ve TDD kapsamını tek salt-okunur CLI geçişinde doğrulayan birleşik Pre-PR damgası. |
| **Walkthrough** | Bir PR'ın mimari kararlarını, değişen katmanlarını ve doğrulama kanıtlarını görsel diyagramlarla anlatan yerel rehber doküman. |
| **Workflow** | Claude Code'da JavaScript betikleri üzerinden aşamalı ajan orkestrasyonu sağlayan ve `pre-subagent-guard.sh` tarafından yalnızca `inherit \| haiku \| sonnet \| opus` modellerine izin verecek şekilde denetlenen araç. |
