---
name: entropy-sweep
description: "Açık istek üzerine docs/parking-lot.md ve teknik borçları toplu jev_ask ile puanlayıp maks. 5 dosyalık mikro-PR temizliği yürütür."
---

# Entropy Sweep: Kontrollü Teknik Borç ve Hijyen Temizliği

Özellik geliştirme turlarında kapsam dışı bırakılarak `docs/parking-lot.md` dosyasına park edilen teknik borçları, ölü dışa aktarımları ve küçük mimari/kanon sapmalarını yüksek getirili mikro-PR'larla temizler. **Yalnızca kullanıcı açıkça istediğinde çalışır**; özellik veya hata ayıklama oturumlarında kendiliğinden tetiklenmez.

## 1. Aday Toplama ve Zorunlu Bayatlık Kontrolü (`Stale Check`)

1. **V2 Otoparkı (`docs/parking-lot.md`):**
   - `jev` puanlamasına geçmeden önce her satırı güncel kod tabanı ve `git log` karşısında doğrulayın.
   - Önceki PR'larda zaten çözülmüş veya silinmiş dosyalara ait bayat maddeleri mikro-PR açmadan doğrudan yerel `docs/parking-lot.md` dosyasından temizleyin.
2. **Ölü Kod, Kanon Sapması ve Rule of Three Fazlalıkları:**
   - Hiçbir çağrıcısı kalmamış dışa açık sembolleri (dil araçları veya kuruluysa aktif worktree `cwd`'sinde deterministik `graphify` CLI ile; MCP kullanılmaz),
   - `docs/canon/glossary.md` ile uyuşmayan yerel adlandırma/bayat yorum pürüzlerini,
   - Dış altyapı portu olmadığı halde tek somut sınıfı saran gereksiz `*Helper`/`*Wrapper`/arayüz katmanlarını tarayın.

---

## 2. Tek Çağrılı Toplu `jev_ask` ile ROI Puanlaması

Aktif kalan tüm aday maddeleri `jev` MCP sunucusu (`mcp__plugin_alps-cc-harness_jev__jev_ask`, `type: "score"`, `levels: ["Low_Value", "High_ROI_Micro_Fix", "Needs_Full_Spec"]`) ile **tek toplu çağrıda** puanlayın:
- **`Low_Value`:** Kozmetik veya getirisi düşük maddeleri eleyin.
- **`Needs_Full_Spec`:** Katman mimarisini veya dış API kontratını değiştiren maddeleri mikro-temizliğe **almayın** (`full_project` akışına bırakın).
- **`High_ROI_Micro_Fix`:** En fazla 5'er dosyalık bağımsız paketler halinde `AskUserQuestion` ile kullanıcı onayına sunun.

---

## 3. Katı Bütçeli Mikro-PR Yürütmesi (`0` Yeni Dosya, `<= 5` Dosya, `<= 150` Net LOC)

1. **İzole Dal ve Rota Damgası:**
   `main` dışına `chore/entropy-sweep-<konu>` dalı açın ve bütçe kilidini kaydedin:
   ```bash
   python3 <cli> track --class entropy_sweep
   ```
   *(`entropy_sweep` bütçesi `0` yeni üretim dosyası, `<= 5` dokunulan dosya ve `<= 150` net LOC ile sınırlıdır; 5 dosyayı aşan işleri ayrı mikro-PR'lara bölün.)*
2. **Cerrahi Temizlik ve Sessiz Doğrulama:**
   Onaylanan sadeleştirmeleri uygulayın, testleri `python3 <cli> quiet sweep-tests -- <test-komutu>` ile yeşil geçirin ve tamamlanan satırları yerel `docs/parking-lot.md` içinden silin.
3. **Standart Kalite Kapıları:**
   Commit sonrasında [pre-pr-readiness](../pre-pr-readiness/SKILL.md) akışını (`python3 <cli> pre-pr-run` → `verify-pr-stamps`) tamamlayarak PR açın veya damgalı yerel `git merge --ff-only` birleştirmesini yürütün.
