---
name: architecture-tradeoffs
description: "Önemli tasarım ve kütüphane kararlarında jev_check ile mimari trade-off kalibrasyonu yapar, Clean Architecture ve YAGNI boyutlarını uygular ve kararı Spec içine ADR olarak kaydeder. Genel seçenek/ADR yöntemi engineering:architecture skill'ine devredilir."
---

# Architecture Trade-offs

Bağımlılık: `engineering@knowledge-work-plugins` plugin'i (`engineering:architecture` skill'i) — genel seçenek karşılaştırma ve ADR yöntemi oradan gelir; bu skill yalnızca harness'a özgü kalibrasyonu ve Spec'e yazımı ekler.

`superpowers:brainstorming` aşamasında ajanın seçenekleri sessizce eleyip tek öneriyle ilerleme eğilimini önlemek için önemli mimari kararlarda (kimlik doğrulama, state yönetimi, veri tabanı erişim modeli, modüller arası iletişim, önbellekleme, hata kurtarma vb.) önce `engineering:architecture` ile **2–3 gerçekçi seçenek** ve artı/eksi matrisi çıkarılır, sonra aşağıdaki harness adımları uygulanır.

---

## 1. Ne Zaman Tetiklenir?

- Yeni bir özellik veya modül için Spec (`docs/superpowers/specs/`) yazılırken.
- Birden fazla uygulanabilir mimari desen veya kütüphane alternatifi olduğunda.
- `jev_check` ile yapılan mimari karar taramasında `yes` veya `uncertain` skoru alındığında (`yes_at_or_above: 0.65`).

---

## 2. Harness Değerlendirme Boyutları

`engineering:architecture` seçeneklerinin her biri ayrıca şu iki boyutta değerlendirilir:
1. **Katman Saflığı (Clean Architecture):** `Domain` katmanı dış bağımlılıklardan tamamen izole kalıyor mu?
2. **YAGNI & Rule of Three:** Şimdiden tek kullanımlık arayüzler ve geleceğe yönelik gereksiz soyutlamalar üretiliyor mu?

---

## 3. `jev` Kalibrasyonu

Seçenekleri formüle ederken `jev_check` ve `jev_score` araçlarını kullanarak nesnel güven analizi yapın:

```json
{
  "statement": "Seçilen Yaklaşım A, sistemin mevcut Clean Architecture ve DDD sınırlarını ihlal etmeden en yalın çözümü sunmaktadır.",
  "yes_at_or_above": 0.65
}
```

Eğer güven skoru eşiğin altında kalıyorsa veya gizli katman sızıntısı riski yüksekse alternatif yaklaşımı (Yaklaşım B) öneri olarak öne çıkarın.

Kullanıcının tercihini `AskUserQuestion` ile alın (önerilen seçenek ilk sırada, YAGNI gerekçesiyle).

---

## 4. Kararın ADR Olarak Spec'e Kaydedilmesi

Kullanıcı onayından sonra seçilen karar, elenen alternatifler ve elenme gerekçeleriyle birlikte Spec dokümanındaki `## Architectural Decisions (ADR)` bölümüne işlenir (Spec yalnızca yerelde tutulur, git'e eklenmez):

```markdown
## Architectural Decisions (ADR)

### ADR-01: [Karar Başlığı]
- **Durum:** Onaylandı
- **Bağlam:** [Çözülmek istenen mimari problem]
- **Karar:** [Seçilen yaklaşım]
- **Elenen Alternatifler:** [Elenen seçenekler ve elenme nedenleri]
- **Sonuçlar:** [Kabul edilen ödünler ve kurallar]
```
