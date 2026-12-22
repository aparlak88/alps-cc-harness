# `alps-cc-harness` (`v2`)

Claude Code için geliştirilmiş, yalnızca proje kapsamında (`--scope project`) çalışan mühendislik ve kalite eklentisidir. `superpowers` iş akışlarını deterministik kapılarla sarar; tüm durum ve günlükler proje içindeki `.harness/` dizininde tutulur (daemon yok, proje dışı yazma yok).

> **Geçiş Notu:** `v2` motoru (`scripts/harness.py`) `release/v2` dalında fazlar hâlinde birleşir ve `Faz 5`'te `hooks/hooks.json` ile `.mcp.json`'a bağlanır. O zamana kadar `v1` kancaları çalışmaya devam eder.

## Ne İşe Yarar?

- **Dal ve Güvenlik Koruması:** `main|master|trunk` dallarına doğrudan commit ve güvenli olmayan referans hareketlerini fiziksel git kancası (`reference-transaction`) ve `PreToolUse` kancalarıyla engeller; `.harness/secrets.env` ve yapılandırma dosyalarını `Read`/`Write`/`Edit`/`Bash` erişimine kapatır.
- **Orantılı Kalite Kapıları:** İşin boyutuna göre (`quick_fix`, `small_change`, `full_project` vb.) `track.json` dosya/LOC bütçesi uygular; `quick_fix` (`0` yeni dosya, `<= 80` LOC) yalnızca yeşil testlerle geçer. Gürültülü derleme/test çıktıları `quiet` ile sıkıştırılır, UI değişikliklerinde Playwright sıfır-konsol doğrulamasıyla tek `ui` damgası istenir.
- **Çapraz Aile İnceleme ve Mutasyon Testi:** Kod Claude tarafından yazıldığı için PR öncesi inceleme farklı bir model ailesine yaptırılır: `agy -p` (Gemini) hazır değilse otonom olarak OpenRouter'a geçilir. Hiçbir sağlayıcı hazır değilse `exit 42`, son turda `FAIL` olursa `exit 43` devre kesicisi döner; `PASS` hükmü `pr-review-pass.json` damgasına yazılır. Ardından 7 dilde artımlı mutasyon testi çalışır.
- **JIT Platform Kuralları:** `.NET`, Android, Angular ve iOS katman kuralları her turda bağlama yüklenmez; ilgili dosyaya ilk dokunulduğunda `PreToolUse` kancası yalnızca o platformun özetini ekler (`skills/spec-governance/references/platform-contracts.md`).
- **Paralel Faz ve Kendi Kendini Geliştirme:** Çok fazlı planları `validate-plan` ile doğrular, her faz için `.worktrees/` altında izole kapsüller (`phase-brief.md`) açar ve birleştirme sonrası telemetriye göre projenin kök `AGENTS.md` kurallarını (`AGR-NNN`) `evolve` ile günceller.

## Çalışma Akışı

```mermaid
flowchart LR
    A["Sınıflandırma (jev_classify → track)"] --> B["Plan (superpowers + validate-plan)"]
    B --> C["Geliştirme (dal / worktree, quiet testler)"]
    C --> D["ui → pre-pr-run (çapraz inceleme → mutasyon → verify-pr-stamps)"]
    D --> E["PR / --ff-only merge"]
    E --> F["pr-auditor → clear-pr-audit → evolve"]
```

1. **Sınıflandırma ve Planlama (`harness-orchestrator`, `spec-governance`):** `jev_classify` iş sınıfını seçer ve `track` damgası yazılır. Büyük işlerde `superpowers:writing-plans` çıktısı 3 katmanlı plana (`Plan → Faz 0..N → Görev 1..K`) uyarlanır ve `validate-plan` ile doğrulanır; `Faz 0` birleşince paralel fazlar `init-worktrees` ile açılır.
2. **Geliştirme ve Test:** Çalışma yalnızca özellik dalında veya faz worktree'sinde yapılır. Derleme/testler `quiet`, cihaz günlükleri `mobile-logs` üzerinden alınır; her yeşil Görev sonunda commit atılır, Faz başına tek PR açılır.
3. **Pre-PR Kapıları (`pre-pr-readiness`):** `pre-pr-run` sırasıyla çapraz aile incelemesini (`review --kind pre-pr --auto-stamp`), artımlı mutasyonu ve `verify-pr-stamps` kontrolünü yürütür; UI değiştiyse önce `ui` damgası alınır.
4. **Birleştirme ve Denetim (`review-pr`):** Damgalar `OK` olduğunda PR açılır veya `main` üzerine `git merge --ff-only` ile birleştirilir. `Stop` kancası, salt-okunur `pr-auditor` tek geçişli denetimi bitirip `clear-pr-audit` çalıştırana kadar oturumu kapatmaz; gerektiğinde `harness-ops` ile `retro`/`evolve` yürütülür.

## Kurulum

1. Eklentiyi ve bağımlılıklarının marketplace kaynaklarını ekleyip hedef projede **proje kapsamında** kurun:
   ```bash
   claude plugin marketplace add anthropics/claude-plugins-official
   claude plugin marketplace add anthropics/knowledge-work-plugins
   claude plugin marketplace add aparlak88/alps-cc-harness
   claude plugin install alps-cc-harness@alps-cc-harness --scope project
   ```
   Kurulum projenin `.claude/settings.json` dosyasındaki `enabledPlugins["alps-cc-harness@alps-cc-harness"]` kaydıyla etkinleşir. Bağımlı eklentiler (`superpowers`, `context7`, `playwright`, `chrome-devtools-mcp`, `typescript-lsp`, `csharp-lsp`, `revenuecat`, `firebase` vb.) kurulumda otomatik gelir. Sistemde `git`, `python3` (`>= 3.10`) ve `gh` bulunmalıdır; `graphify` CLI ve `XcodeBuildMCP` isteğe bağlıdır.
2. Proje kökünde `.harness/secrets.env` dosyasını oluşturup kullandığınız anahtarları ekleyin (ajan araçları bu dosyayı okuyamaz; anahtarlar yalnızca `jev` başlatıcısı ve inceleme motoru tarafından bellekte okunur):
   ```dotenv
   TYPESAFE_API_KEY=<YOUR_TYPESAFE_API_KEY>
   OPENROUTER_API_KEY=<YOUR_OPENROUTER_API_KEY>
   ```
   Çapraz inceleme için `agy` CLI kuruluysa önce o kullanılır; OpenRouter modelleri `.harness/config.json` `review` bölümünden (veya `HARNESS_OPENROUTER_MODEL_PRE_PR` gibi `HARNESS_*` ortam değişkenlerinden) seçilir.

   Harness, tanımadığı her MCP aracı için onay ister. Güvendiğiniz araçları tam adıyla `.harness/config.json` içine ekleyebilirsiniz (joker karakter kabul edilmez): `{"mcp": {"allowTools": ["mcp__playwright__browser_snapshot"]}}`.
3. Ortam doktoruyla `.gitignore` kurallarını, varsayılan yapılandırmayı, kök `AGENTS.md` dosyasını ve git dal kilidini kurup doğrulayın (oturum içinde `SessionStart` mesajındaki `cli` yolunu kullanın):
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" doctor --fix --yes
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" doctor
   ```

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **JIT Platform Kuralı** | Yalnızca ilgili platform dosyasına dokunulduğunda bağlama eklenen kısa katman kuralı dilimi. |
| **Çapraz Aile İnceleme** | Kodu yazan modelden farklı bir model ailesinin (`agy -p`/Gemini veya OpenRouter) yaptığı salt-okunur inceleme. |
| **Damga (Stamp)** | `.harness/state/<slug>/` altındaki, `codeTreeSha`'ya bağlı kapı kanıtı (`pr-review-pass.json`, `ui-pass.json`, `mutation.json`). |
| **Faz Kapsülü** | `init-worktrees` tarafından üretilen, fazın dosya ve bütçe sınırlarını taşıyan `phase-brief.md` + `track.json` çifti. |
| **Workflow** | Claude Code'un çoklu alt ajan orkestrasyon aracı; `Agent` ile birlikte model/efor kilidine tabidir. |
| **OpenRouter** | `agy` hazır olmadığında otonom geçilen ikinci çapraz inceleme sağlayıcısı. |
| **Mutasyon Testi** | Üretim koduna küçük hatalar enjekte edip testlerin bunları yakalayıp yakalamadığını ölçen kalite kapısı. |
