---
name: architecture-tradeoffs
description: "Teknoloji, ürün, kütüphane, altyapı bileşeni veya mimari desen önerilen HER durumda (migration, managed servis değişimi, yeni bağımlılık dahil; rota fark etmeksizin) tek seçenekle gelmeyi yasaklar: 2–3 gerçekçi alternatifi artı/eksi ile sunar, AskUserQuestion ile kullanıcı onayını alır, onaylanan seçenek için gerekiyorsa context7 ile güncel dokümanı çekip öyle başlar ve kararı Spec içine ADR olarak kaydeder. Genel seçenek/ADR yöntemi engineering:architecture skill'ine devredilir."
---

# Architecture Trade-offs (Önce Seçenekler, Sonra Doküman, Sonra Kod)

Bağımlılık: `engineering@knowledge-work-plugins` plugin'i (`engineering:architecture` skill'i) — genel seçenek karşılaştırma ve ADR yöntemi oradan gelir; bu skill harness'a özgü kuralları, kalibrasyonu ve Spec'e yazımı ekler.

Ajanın seçenekleri sessizce eleyip **tek bir ürün/teknolojiyle** gelme eğilimini önler. Doğru teknolojiyi bulmak kadar, kullanıcının karşılaştırarak karar verebilmesi de amaçtır.

> [!CRITICAL]
> **Tek Seçenek Yasağı:** Bir teknoloji, ürün, kütüphane, altyapı bileşeni veya mimari desen önerirken **asla tek seçenekle gelmeyin**. Her zaman **2–3 gerçekçi alternatif** sunun ve seçimi kullanıcıya bırakın. Bu kural `jev_classify` rotasından (`small_change`, `bug_investigation`, `full_project`) ve Spec'in var olup olmamasından **bağımsızdır**.

**Yaşanmış anti-örnek:** Bir projede Google Cloud Platform bağımlılıkları kaldırılıp Kubernetes'e geçilirken ajan, GCP Pub/Sub yerine **yalnızca PostgreSQL** önerdi. Proje için RabbitMQ daha uygundu, ama asıl hata yanlış teknolojiyi seçmek değil, **hiçbir alternatif sunmadan** tek ürünle gelmekti. Doğru davranış, örneğin `RabbitMQ` / `NATS JetStream` / `PostgreSQL tabanlı kuyruk (ör. LISTEN/NOTIFY, SKIP LOCKED)` seçeneklerini karşılaştırıp kullanıcıya sormaktı.

---

## 1. Ne Zaman Tetiklenir?

Aşağıdakilerden herhangi biri olduğunda, **kod veya plan yazmadan önce**:

- **Managed servis değişimi / platform migration:** Bir bulut servisinin (ör. Pub/Sub, Cloud SQL, Cloud Storage, Secret Manager, Cloud Tasks, Firestore) yerine başka bir çözüm konacaksa.
- **Altyapı bileşeni seçimi:** Mesaj kuyruğu/broker, veritabanı, önbellek, nesne depolama, arama, kimlik doğrulama sağlayıcısı, gözlemlenebilirlik (log/metrik/trace), secret yönetimi, ingress/service mesh, CI/CD aracı.
- **Yeni kütüphane / SDK / framework** eklenecekse.
- **Mimari desen kararı:** Kimlik doğrulama, state yönetimi, veri erişim modeli, modüller arası iletişim, önbellekleme, hata kurtarma vb.
- Yeni bir özellik veya modül için Spec (`docs/superpowers/specs/`) yazılırken.
- `jev_check` ile yapılan mimari karar taramasında `yes` veya `uncertain` skoru alındığında (`yes_at_or_above: 0.65`).

**Tetiklenmez:** Projede zaten kilitli olan bir bağımlılığın mevcut kullanımı (ör. var olan ORM ile yeni bir sorgu yazmak) veya kullanıcının teknolojiyi **açıkça belirttiği** durumlar ("RabbitMQ kullan"). Kullanıcı belirttiyse doğrudan §4'e (context7) geçin.

---

## 2. Seçenekleri Çıkarma

1. Mevcut kodu ve kısıtları okuyun: kullanılan mesajlaşma/veri desenleri (ör. fan-out, sıralama garantisi, at-least-once, gecikmeli mesaj, DLQ), ölçek, ekibin işletme kapasitesi, hedef platform (Kubernetes operator/Helm chart varlığı).
2. `engineering:architecture` ile **2–3 gerçekçi seçenek** çıkarın. Seçenekler birbirinin varyasyonu değil, gerçekten farklı yaklaşımlar olmalıdır (ör. "ayrı broker" / "hafif broker" / "mevcut DB'yi kullan").
3. Her seçeneği şu boyutlarda değerlendirin:
   - **Gereksinim uyumu:** Mevcut kodun bağımlı olduğu semantiği (ör. Pub/Sub'ın ack/redelivery, ordering key, push subscription) karşılıyor mu?
   - **İşletme maliyeti:** Kubernetes'te çalıştırma, yedekleme, izleme, yükseltme yükü.
   - **Migration eforu:** Değişecek kod yüzeyi ve risk.
   - **Katman Saflığı (Clean Architecture):** `Domain` katmanı dış bağımlılıklardan izole kalıyor mu? Seçim bir port/adapter arkasına alınabiliyor mu?
   - **YAGNI & Rule of Three:** Şimdiden gereksiz soyutlama veya fazla güçlü (overkill) altyapı getiriyor mu?
4. Gerçekten yalnızca **tek uygulanabilir seçenek** varsa bile, değerlendirilip elenen alternatifleri ve **elenme nedenlerini** açıkça yazın; sessiz eleme yapılmaz.

### `jev` Kalibrasyonu

Önerilen seçeneği belirlerken `jev_check` / `jev_score` ile nesnel güven analizi yapın:

```json
{
  "statement": "Seçenek A, mevcut gereksinimleri karşılarken Clean Architecture sınırlarını ihlal etmeden en yalın çözümü sunmaktadır.",
  "yes_at_or_above": 0.65
}
```

Güven skoru eşiğin altında kalıyorsa veya gizli katman sızıntısı riski yüksekse alternatif seçeneği öneri olarak öne çıkarın.

---

## 3. Kullanıcıya Sunma ve Onay

Seçenekleri önce kısa bir karşılaştırma tablosuyla gösterin, sonra `AskUserQuestion` ile sorun:

```markdown
| Seçenek | Artılar | Eksiler | İşletme Maliyeti | Uyum |
|---|---|---|---|---|
| A — RabbitMQ (Önerilen) | ... | ... | ... | ... |
| B — NATS JetStream | ... | ... | ... | ... |
| C — PostgreSQL tabanlı kuyruk | ... | ... | ... | ... |
```

- `AskUserQuestion` içinde önerilen seçenek **ilk sırada** ve etiketinde `(Recommended)` ile yer alır; her seçeneğin `description` alanı ana ödünleşimi tek cümlede söyler.
- Kullanıcı "Other" ile listede olmayan bir seçenek verirse onu onaylanan seçenek olarak kabul edin.
- **Onay alınmadan** seçilen teknolojiye göre plan, kod, manifest veya paket kurulumu yapılmaz.
- `opusplan` oturumunda bu adım Planner fazında tamamlanır; Executor'a yalnızca onaylanmış seçenek devredilir.

---

## 4. Onay Sonrası: `context7` ile Güncel Doküman (Gerekiyorsa)

Doküman yalnızca **onaylanan seçenek** için çekilir; elenen seçenekler için `context7` sorgusu yapılmaz.

**Gerekir** — onaylanan seçenek aşağıdakilerden birini getiriyorsa:
- Projeye yeni bir kütüphane, SDK, istemci (ör. `amqplib`, `RabbitMQ.Client`, `pika`), framework veya Helm chart/operator ekleniyorsa,
- Kod, sürüme özgü bir API veya yapılandırma (ör. quorum queue, stream, publisher confirm ayarları) kullanacaksa,
- Projede kilitli sürümü olan ama ajanın kullanacağı API'si sürümler arası değişmiş bir bağımlılık varsa.

**Gerekmez** — saf kavramsal/desen kararlarında (ör. "modüller arası iletişim domain event ile olsun") ve yeni bir dış API kullanılmayacaksa. Bu durumda neden atlandığını tek cümleyle belirtin.

Adımlar:
1. `context7` plugin'i ile `resolve-library-id` → `query-docs` çağırarak onaylanan seçeneğin **güncel** dokümanını (kurulum, istemci API'si, Kubernetes dağıtımı, bilinen breaking change'ler) okuyun.
2. Sürümü `dependency-versions` skill'i ile doğrulayıp sabitleyin (brownfield kilidi korunur; greenfield için güncel kararlı sürüm) ve `stamp-gate.sh context7` damgasını basın.
3. Plan ve kodu **yalnızca bu dokümana dayanarak** yazmaya başlayın; eğitim verisindeki eski API'leri kullanmayın.

---

## 5. Kararın ADR Olarak Kaydedilmesi

Spec varsa (veya `full_project` rotasındaysanız) seçilen karar, elenen alternatifler ve elenme gerekçeleriyle birlikte Spec dokümanındaki `## Architectural Decisions (ADR)` bölümüne işlenir (Spec yalnızca yerelde tutulur, git'e eklenmez). Spec olmayan `small_change` işlerinde aynı özet Plan dokümanına yazılır.

```markdown
## Architectural Decisions (ADR)

### ADR-01: [Karar Başlığı]
- **Durum:** Onaylandı
- **Bağlam:** [Çözülmek istenen mimari problem]
- **Değerlendirilen Seçenekler:** [A, B, C — kısa artı/eksi]
- **Karar:** [Kullanıcının onayladığı seçenek]
- **Elenen Alternatifler:** [Elenen seçenekler ve elenme nedenleri]
- **Doküman Kaynağı:** [context7 kütüphane kimliği + sürüm, veya "gerekmedi: <neden>"]
- **Sonuçlar:** [Kabul edilen ödünler ve kurallar]
```

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
|---|---|
| **ADR (Architecture Decision Record)** | Bir mimari kararın bağlamını, değerlendirilen seçenekleri, seçilen yaklaşımı ve sonuçlarını kaydeden kısa doküman. |
| **Managed Servis** | Bulut sağlayıcının işlettiği hizmet (ör. GCP Pub/Sub); migration sırasında kendi işletilen bir alternatifle değiştirilir. |
| **Trade-off (Ödünleşim)** | Bir seçeneğin kazandırdıkları karşılığında kabul edilen eksiler. |
| **`context7`** | Kütüphane ve ürünlerin güncel, sürüme özgü dokümantasyonunu getiren plugin. |
| **YAGNI** | "You Aren't Gonna Need It": henüz ihtiyaç olmayan soyutlama ve altyapıyı eklememe ilkesi. |
