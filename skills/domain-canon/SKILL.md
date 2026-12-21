---
name: domain-canon
description: "Yaşayan alan kanonunu (docs/canon/{glossary,flows,lessons}.md), Ubiquitous Language ve Executable Lesson Guard kuralını yönetir."
---

# Domain Canon: Yaşayan Alan Kanonu Yönetimi

İş alanının ortak dilini (*Ubiquitous Language*), kritik iş akışı değişmezlerini ve çözülmüş sinsi kök nedenleri yerel `docs/canon/` dizini altında üç parçalı yaşayan bir kanonda yönetir. Birleştirilmiş resmi başlangıç şablonları için [canon-templates.md](./templates/canon-templates.md) kaynağını kullanın.

## 1. Üç Parçalı Alan Kanonu Sözleşmesi

### 1. `docs/canon/glossary.md` (Ubiquitous Language & Yasaklı Eş Anlamlılar)
- Tabloda tanımlanan kanonik İngilizce tanımlayıcılar (`Canonical Identifier`), kaynak kodda, API/DTO şemalarında, veritabanı sütunlarında ve İngilizce sınır docstring'lerinde (`XMLDoc`, `KDoc`, `TSDoc`, `Swift DocC`) birebir kullanılır.
- **Deterministik Python Tarama Kuralı:** `.harness/config.json` içinde doküman sonu `glossary` ayarı `"off"` olsa bile, `docs/canon/glossary.md` mevcut olduğu sürece `harness.py review` (`review-context-pack.md`) eklenen kod satırlarındaki **`Forbidden Aliases`** eşleşmelerini deterministik olarak tarar ve PR kapısında bloklar.

### 2. `docs/canon/flows.md` (Kanonik İş Akışları — `FLW-<NNN>`)
- Kritik uçtan uca süreçlerin tetikleyicisini, sıralı zorunlu adımlarını, `sequenceDiagram` ve `stateDiagram-v2` diyagramlarını, hata telafi yollarını ve `Invariants` kurallarını tanımlar.
- Kullanıcıdan açık kanon revizyonu onayı alınmadan zorunlu adımların sırası değiştirilemez, adım atlanamaz veya diyagramlar çalışma zamanı davranışıyla uyumsuz bırakılamaz.

### 3. `docs/canon/lessons.md` (Bileşik Hafıza & `Executable Lesson Guard` — `LSN-<NNN>`)
- Basit sözdizimi hataları veya tek seferlik yazım yanlışları kaydedilmez; yalnızca `bug_investigation`, inceleme kaçakları veya `evolve` yaşlandırma arşiviyle ortaya çıkan tekrarlanabilir mimari/SDK/eşzamanlılık kök nedenleri yazılır.
- **Yürütülebilir Ders Koruması (`Executable Lesson Guard`):** Statik veya davranışsal olarak test edilebilir her `LSN-*` kaydı, kuralı koruyan **otomatik birim/entegrasyon/fitness testinin yolunu** **ve** bu testin koştuğu **PR CI iş akışını** birlikte belgelemek zorundadır. Yalnızca CI'da deterministik simüle edilemeyen dış bulut/ağ/donanım davranışları açık **`[Runtime-Only]`** etiketi ve gerekçesiyle muaf tutulabilir.

---

## 2. İlklendirme, Dilimli İnceleme ve Yerel Çıktı Disiplini

1. **Tek Kaynaktan İlklendirme:** Hedef projede `docs/canon/` yoksa [canon-templates.md](./templates/canon-templates.md) içindeki üç şablon bölümünü `Write` ile `docs/canon/glossary.md`, `docs/canon/flows.md` ve `docs/canon/lessons.md` dosyalarına proje sembolleriyle uyarlayarak oluşturun (`glossary == "on"` projelerde `flows.md` ve `lessons.md` sonundaki `## Teknik Terimler Sözlüğü` tablosunu koruyun).
2. **Git-Dışı Yerel Saklama:** `docs/canon/*` dosyaları yerel mühendislik çıktısıdır; `.gitignore` kapsamındadır ve hiçbir adımda `git add` veya commit edilmez (`command_guard` sahneleme girişimlerini `deny` eder).
3. **Token-Ekonomik Dilimleme & Opsiyonel `graphify` CLI:**
   - `review.py`, kanon dosyalarının tamamını her incelemeye gömmek yerine yalnızca değişen sembol, modül ve etiketlerle eşleşen `glossary`/`flows`/`lessons` dilimlerini `review-context-pack.md` içine alır.
   - Ortamda `graphify` CLI kuruluysa aktif worktree `cwd`'sinde sembol/akış komşuluklarını doğrulamak için deterministik CLI olarak kullanılabilir (`.mcp.json` içinde MCP sunucusu olarak çalıştırılmaz).
4. **Denetim Kapıları:**
   - Standart dallarda (`track.class != "quick_fix"`) kanon uyumu `python3 <cli> pre-pr-run` (`review --kind pre-pr`) içinde doğrulanır.
   - `evolve` motoru yaşlandırdığı tarihsel `AGR-<NNN>` kurallarını veya `python3 <cli> lessons-suggest` çıktılarını kullanıcı onayıyla `docs/canon/lessons.md` hafızasına önerebilir.
   - Spec/Plan onayı, `entropy-sweep` veya derin mimari kontrol gerektiğinde `Agent` (`subagent_type: "alps-cc-harness:canon-auditor"`, `[TIER: multi_module_integration]`) ile salt-okunur uzman denetimi çalıştırılır.
