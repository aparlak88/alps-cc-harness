---
name: spec-governance
description: "Minimum-Footprint ADR, Context7 paket kilidi, validate-plan 6 anti-bloat kapısı ve init-worktrees Faz 0 akışını yönetir."
---

# Spec, Dependency & Parallel Plan Governance

Mimari karar (ADR), bağımlılık sürüm sabitlemesi (`context7`), 3 katmanlı paralel Faz planlaması (`validate-plan`) ve sıfır-keşifli worktree kapsülü (`init-worktrees`) adımlarını tek yönetişim akışında birleştirir. Platformlara özel katman değişmezleri ve Görev-1 mimari fitness testi şablonları için [platform-contracts.md](./references/platform-contracts.md) referansını okuyun.

## 1. Minimum-Footprint ADR ve `jev_ask` Ödünleşim Kalibrasyonu

Önemli tasarım veya kütüphane kararlarında (`docs/superpowers/specs/` taslaklanırken) tek seçeneğe erken kilitlenmeyin:
1. **En Az 2–3 Seçenek ve Ayak İzi Sütunu:** Seçenek tablosunda Clean Architecture katman saflığı ve YAGNI yanında **`Tahmini Yeni Dosya / Net LOC`** sütunu ve en az bir **`Minimum-Footprint`** alternatifi bulunması zorunludur.
2. **Toplu `jev_ask` Kalibrasyonu & Kullanıcı Onayı:**
   - Aday yaklaşımların Clean Architecture sınırlarını ihlal etmeden en yalın çözümü sunup sunmadığını tek bir `jev_ask` (`type: "check"`, `yes_at_or_above: 0.65`) çağrısıyla test edin.
   - Önerilen seçeneği ilk sıraya koyarak `AskUserQuestion` ile kullanıcı kararını alın ve yerel Spec dokümanındaki `## Architectural Decisions (ADR)` bölümüne kaydedin.

---

## 2. Bağımlılık Yönetişimi ve `context7` Sürüm Kilidi

`PreToolUse` komut kalkanı, doğrulanmamış hiçbir üçüncü parti paket kurulumuna (`npm install`, `pnpm add`, `dotnet add package`, `uv add`, `swift package` vb.) izin vermez:
1. **Brownfield Önceliği:** Önce kilit dosyalarını (`package-lock.json`, `pnpm-lock.yaml`, `Directory.Packages.props`, `*.csproj`, `gradle/libs.versions.toml`, `Package.resolved`, `Podfile.lock`, `uv.lock`) kontrol edin. Mevcut sürümü kullanıcı istemeden yükseltmek yasaktır (`--source locked`).
2. **Greenfield Yeni Paket:** Güncel kararlı sürümü ve API imzalarını `Context7` dokümantasyonundan doğrulayın, Spec `## Global Constraints` altına işleyin ve kurulum komutundan önce damgalayın:
   ```bash
   python3 <cli> context7 --package "<paket-adı>" --version "<sürüm>" --source locked|greenfield-latest
   ```

---

## 3. Üç Katmanlı Paralel Faz Planı ve 6 Mekanik Anti-Bloat Kapısı

Uygulama planı (`PLAN.md` veya `docs/superpowers/plans/YYYY-MM-DD-<konu>.md`) aşağıdaki mekanik kurallara uymak zorundadır:
1. **Üç Katmanlı Sabit Hiyerarşi:** `Plan -> ## Faz <N>: <Başlık> -> ### Görev <K>: <Başlık>`. Alt faz başlıkları (`Faz 1A`, `Faz 1B`, `Phase 1.1`, `Alt Faz`) ve 4. seviye görev kırılımları `validate-plan` tarafından reddedilir. Çok fazlı her planda paralel fazlardan önce **`Faz 0`** tanımlanır.
2. **Makinece Doğrulanabilir Faz JSON Bloğu ve 1'e 1 `createFiles` Gerekçe Tablosu:**
   Her `## Faz <N>:` başlığı altında tek bir ```` ```json ```` meta veri bloğu yer alır:
   ```json
   {
     "phase": 1,
     "slug": "feature-slice",
     "dependsOn": [0],
     "parallelWith": [2],
     "maxNewFiles": 2,
     "maxNetLoc": 250,
     "modifyFiles": ["src/Orders/PlaceOrder.cs"],
     "createFiles": ["src/Orders/CancelOrder.cs", "tests/Orders/CancelOrderTests.cs"]
   }
   ```
   - **Yeni Dosya Vergisi:** `modifyFiles` varsayılan, `createFiles` istisnadır. Her `createFiles` satırı aynı Faz içindeki gerekçe tablosunda `| Yeni Dosya | İncelenen Mevcut Aday Dosya | Neden Ko-loke Edilemiyor? | Tahmini LOC |` karşılığına sahip olmalıdır.
   - Tek kullanımlık `*Helper`, `*Utils`, `*Wrapper` dosya adları, yapay paralel bölme (`part1`, `bridge`) dosyaları ve kesişen paralel Faz dosya sahiplikleri `validate-plan` tarafından reddedilir.
3. **Dikey Dilim Ko-lokasyonu ve Görev-1 Fitness Testleri:**
   - Aynı Use-Case'e ait `Command/Query + Validator + Handler + Result` tek dosyada, `Aggregate Root + Value Object` tanımları `~250–300` satıra kadar aynı dosyada tutulur; İngilizce docstring yalnızca dışa açık kontratlar ve Domain değişmezlerinde zorunludur ([platform-contracts.md](./references/platform-contracts.md)).

---

## 4. Plan Doğrulama, `spec-plan` İncelemesi ve `Faz 0` Worktree Açılışı

1. **Deterministik Plan ve Kapsül Boyutu Doğrulaması (`0` Token):**
   ```bash
   python3 <cli> validate-plan --plan PLAN.md --check-assets
   ```
   Bu komut JSON bloklarını, DAG döngüsüzlüğünü, ayrık dosya sahipliğini ve her paralel Fazın `phase-brief.md <= 6.144` bayt sınırında üretilebilir olduğunu doğrular.
2. **Çapraz Ajan `spec-plan` İncelemesi (`full_project` Faz 0 Öncesi / ADR'li `small_change`):**
   ```bash
   python3 <cli> review --kind spec-plan --plan PLAN.md --target PLAN.md
   ```
   İnceleme otonom `agy_cli` → `openrouter` zinciriyle çapraz ailede yürür; `exit 42` (hazır sağlayıcı yok) durumunda `python3 <cli> doctor` çalıştırın, `exit 43` devre kesicisinde durup kullanıcıya raporlayın.
3. **`Faz 0` Birleştirmesi ve Paralel Worktree Kapsülleri:**
   `Faz 0` ortak kontratları tamamlanıp `main` dalına birleştirildikten sonra paralel çalışma ortamlarını ve ön-tohumlanmış `track.json` + `phase-brief.md` kapsüllerini üretin:
   ```bash
   python3 <cli> init-worktrees --plan PLAN.md
   ```
   *(Tek faz açmak için `--phase <N>`, `PLAN.md` veya `main` güncellendiğinde kapsülleri tazelemek için `--refresh` kullanın.)*
