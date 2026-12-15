---
name: harness-doctor
description: "Geliştirme ortamı, sistem araçları, eklenti bağımlılıkları, harness MCP sunucuları, proje kapsamı, OpenRouter yapılandırması, .gitignore ve proje kuralları kontrollerini tek komutla denetler; eksikliklerde sıfır gizli anahtar sızıntısıyla hazır onarım adımları sunar."
---

# Harness Doctor

Bu skill, geliştiricinin makinesindeki ortam hazırlığını, bağımlılıkları ve MCP sunucularını denetlemek ve eksiklikleri gidermek için rehberlik sağlar.

Oturum başlangıcında uyarı alındığında veya yeni bir projeye başlarken doğrudan çalıştırılır.

---

## 1. Çalıştırma Komutları

Geliştirici ortamını test etmek için çalışma alanı kökünde `harness-doctor.sh` betiğini yürütün:

```bash
# İnsan tarafından okunabilir renkli terminal çıktısı
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh

# Makine tarafından okunabilir JSON çıktısı
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --json

# Belirli bir çalışma alanını hedeflemek için
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --workspace /yol/proje

# Eksik düzeltmeleri önizle (değişiklik yapmaz)
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --dry-run

# Eksik eklentileri (proje kapsamında), .gitignore satırlarını ve proje kurallarını onay sormadan düzelt
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --yes

# Yalnızca bir grubu düzelt: plugins | gitignore | rules
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only plugins --yes

# Eşdeğer setup-deps alt komutu
"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh setup-deps --yes
```

---

## 2. Denetlenen Kontrol Grupları

`harness-doctor` aşağıdaki gruplarda kontrol yapar:

1. **Sistem İkilileri & CLI Araçları:**
   - `git`, `jq`, `node` (`>= 20`), `python3`, `uv` ve `gh` CLI.
   - `gh auth status`: GitHub kimlik doğrulamasının geçerliliği.
2. **Eklenti Bağımlılıkları (`claude plugin list --json`; kullanılamazsa `enabledPlugins` ayarlarına düşer):**
   - Zorunlu: `superpowers`, `chrome-devtools-mcp`, `firebase`, `postman`, `playwright`, `context7`, `code-review`, `pr-review-toolkit`, `security-guidance`, `revenuecat`, `typescript-lsp`, `csharp-lsp` (hepsi `@claude-plugins-official`) ve `engineering@knowledge-work-plugins`.
   - Eksik eklenti için hazır komut: `claude plugin install <id> --scope project`.
3. **Harness MCP Sunucuları (eklentinin `.mcp.json` dosyası):**
   - Zorunlu: `jev`, `graphify`. Opsiyonel: macOS ve iOS projeleri için `XcodeBuildMCP`.
4. **`jev` ve `TYPESAFE_API_KEY` Hazırlığı (Sıfır Gizlilik Sızıntısı):**
   - `TYPESAFE_API_KEY` ortam değişkeni, `~/.config/typesafe/key` dosyası veya `jev` sarmalayıcı betiğinin mevcudiyeti.
   - Anahtar değerini **asla ekrana veya günlüklere basmaz**; yalnızca `present` veya `missing` raporlar.
5. **Platform LSP & Mobil Teşhis Araçları:**
   - `csharp-ls` ikilisi ve `graphify` erişilebilirliği.
   - iOS (`.swift`, `Package.swift`) veya Android (`.kt`, `build.gradle.kts`) projelerinde `xcrun simctl` ve `adb` hazırlığı.
6. **Yönlendirme Profili (`routing_profile`):**
   - `HARNESS_ROUTING_PROFILE` değerini (`quality` | `economy`) ve kaynağını gösterir: `Routing profile: economy (source: settings.json)`. Geçersiz değer `WARN` verir (guard bu durumda `quality` kullanır).
   - `android_cli`: `android` ikilisi `PATH` üzerinde değilse `[WARN]` (önerilen; Claude Code eklentisi yoktur).
6. **Aktif Çalışma Alanı ve Daemon Sağlığı:**
   - Git `reference-transaction` kancası ve `core.hooksPath` bütünlüğü.
   - `docs/canon/{glossary,flows,lessons}.md` ve `graphify-out/graph.json` mevcudiyeti.
   - `impeccable_ui`: UI yüzeyi varsa ve Impeccable kuruluysa `[OK]`, kurulu değilse `[WARN]` (`Fix: npx impeccable install --scope=global`; çıkış kodunu bozmaz), UI yüzeyi yoksa `[INFO]`.
   - `harness_daemon`: `sidecars/harness-daemon/daemon.py` varlığı ve canlı Unix socket `/health` durumu (`[OK]` çalışıyor, `[INFO]` soğuk fallback aktif). Kancalar (`HARNESS_AUTO_START_DAEMON=1`) soket yokken daemon'ı arka planda otomatik başlatır.
7. **Proje Kapsamı (`project_scope`, FAIL):** Eklenti yalnızca kullanıcı kapsamında etkinse veya projede etkin değilse FAIL; harness yalnızca projenin `.claude/settings.json` (veya `settings.local.json`) dosyasındaki `enabledPlugins` ile çalışır.
8. **OpenRouter Yedeği (FAIL):**
   - `openrouter_key`: `OPENROUTER_API_KEY` mevcut mu (değer asla basılmaz).
   - `openrouter_models`: etkin OpenRouter modelini (`HARNESS_OPENROUTER_MODEL`, inceleme başına `HARNESS_OPENROUTER_MODEL_*` veya varsayılan `meta/muse-ember-1.1:free`) raporlar. `review_provider_order`: `HARNESS_REVIEW_PROVIDER_ORDER` geçerli mi (`agy`/`openrouter`, virgülle ayrılmış) ve etkin sıra nedir. Değerler süreç ortamından veya projenin `.claude/settings.json` `env` bloğundan okunur.
9. **Harness Çıktıları `.gitignore` (`harness_outputs_gitignored`, FAIL):** `docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/walkthroughs/`, `docs/canon/`, `docs/parking-lot.md` ve `.harness/` git dışında olmalıdır. `--fix` eksik satırları projenin `.gitignore` dosyasına ekler.
10. **Proje Kuralları (`rules_installed`):** Eklentinin `rules/*.md` dosyaları projenin `.claude/rules/` dizininde bulunmalıdır; eksikse FAIL, içerik farklıysa WARN. `--fix` eksik dosyaları birebir kopyalar, mevcut (farklı) kopyaları ezmez.

---

## 3. Onarım ve Problem Giderme Rehberi

`harness-doctor` çıktısında `[FAIL]` veya `[WARN]` ile işaretlenen her satırın altında hazır kopyala-yapıştır düzeltme komutu (`Fix: ...`) yer alır.

### Sık Karşılaşılan Eksiklikler ve Çözümleri

- **Eksik `TYPESAFE_API_KEY`:**
  ```bash
  mkdir -p ~/.config/typesafe
  echo "<YOUR_TYPESAFE_API_KEY>" > ~/.config/typesafe/key
  chmod 600 ~/.config/typesafe/key
  ```
- **Eksik C# LSP Araçları:**
  ```bash
  dotnet tool install -g csharp-ls
  dotnet tool install -g csharplspmcp
  ```
- **Eksik Graphify:**
  ```bash
  uv tool install graphifyy
  ```
- **Eksik Eklenti Bağımlılıkları (Otomatik veya Manuel):**
  ```bash
  # Tek komutla idempotent otomatik onarım (önerilen): eksik marketplace'leri ekler, eklentileri proje kapsamında kurar
  "${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only plugins --yes

  # Manuel kurulum komutları
  claude plugin marketplace add anthropics/claude-plugins-official
  claude plugin marketplace add anthropics/knowledge-work-plugins
  claude plugin install superpowers@claude-plugins-official --scope project
  ```
- **Eksik OpenRouter Yapılandırması:** `OPENROUTER_API_KEY` anahtarını kabuk ortamında veya `.claude/settings.local.json` `env` bloğunda tanımlayın. Model isteğe bağlıdır: `HARNESS_OPENROUTER_MODEL` / `HARNESS_OPENROUTER_MODEL_*` ile değiştirilir, aksi halde `meta/muse-ember-1.1:free` kullanılır.
- **Eksik `.gitignore` Satırları / Proje Kuralları:**
  ```bash
  "${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only gitignore --yes
  "${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh --fix --only rules --yes
  ```

Tüm düzeltmeleri uyguladıktan sonra `"${CLAUDE_PLUGIN_ROOT}"/scripts/harness-doctor.sh` komutunu yeniden çalıştırarak çıkış kodunun `0` olduğunu doğrulayın.
