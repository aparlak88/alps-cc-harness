# Pull Request Mühendislik Rehberi: [Özellik / Düzeltme Başlığı]

> [!IMPORTANT]
> **Yazar / Ajan Kuralı (Yüzeysel Özet Yasağı):** Bu rehber yalnızca `.harness/config.json` içinde `walkthrough == "on"` iken, tüm kod ve `pre-pr-run` damgaları (`pr-review-pass.json`, `mutation.json`, varsa `ui-pass.json`) tamamlanıp kod donduktan sonra yerel `docs/walkthroughs/YYYY-MM-DD-<konu>.md` yoluna üretilir (asla `git add` edilmez). Tek satırlık yüzeysel özetler, `[Feature]Controller` / `A --> B` gibi jenerik yer tutucular veya atlanmış diff dosyaları `verify-pr-stamps` ve `pr-auditor` tarafından bloklanır. Yazarken tüm köşeli parantezleri gerçek proje sembolleriyle değiştirin ve bu kutuyu kaldırın.

---

## 1. Problem Bağlamı ve Mimari Kararlar

### Çözülen Gerçek Problem ve Kök Bağlam
[Kullanıcı veya sistem hangi somut darboğaz, hata veya iş ihtiyacıyla karşılaşıyordu? Mevcut akış neden yetersiz kalıyordu?]

### Seçilen Mimari Yaklaşım ve Gerekçesi
- **Etkilenen Bounded Context ve Katmanlar:** [`Domain`, `Application`, `Infrastructure`, `Presentation` — etkilenen somut modüller]
- **Yaklaşım Özeti:** [Clean Architecture katman sınırlarını, dikey dilim ko-lokasyonunu ve kanonik akışları koruyan çözüm mekanizmasını açıklayın.]

### Değerlendirilen Alternatifler ve Ödünleşimler (ADR)

| Yaklaşım / Seçenek | Yeni Dosya / Net LOC | Avantajlar | Elenme / Seçilme Gerekçesi | Karar |
| :--- | :---: | :--- | :--- | :--- |
| **Seçenek A (Minimum-Footprint):** [Uygulanan desen] | `[+N / +M LOC]` | [Somut teknik kazanım] | [Kabul edilen ödünleşim] | **Seçildi** |
| **Seçenek B:** [Alternatif yaklaşım] | `[+X / +Y LOC]` | [Kazanım] | [Katman sızıntısı veya dosya şişkinliği nedeni] | Elendi |

---

## 2. Mimari ve Veri Akışı Diyagramları

### Katman ve Bileşen Bağımlılık Haritası
```mermaid
flowchart LR
    subgraph Presentation ["Presentation Katmanı"]
        Endpoint["OrdersEndpoint.CreateOrder"]
    end
    subgraph Application ["Application Katmanı"]
        Slice["CreateOrderSlice (Command + Validator + Handler)"]
        Port["IOrderRepository"]
    end
    subgraph Domain ["Domain Katmanı"]
        Aggregate["Order (Aggregate Root + Money VO)"]
    end
    subgraph Infrastructure ["Infrastructure Katmanı"]
        Repo["EfCoreOrderRepository"]
    end

    Endpoint --> Slice
    Slice --> Aggregate
    Slice --> Port
    Repo -.-> Port
```

### Uçtan Uca Çağrı ve Veri Akışı
```mermaid
sequenceDiagram
    autonumber
    actor Client as İstemci
    participant API as OrdersEndpoint
    participant Handler as CreateOrderHandler
    participant Order as Order
    participant Repo as EfCoreOrderRepository

    Client->>API: POST /api/v1/orders
    API->>Handler: HandleAsync(CreateOrderCommand, ct)
    Handler->>Order: Order.Create(customerId, lines)
    Order-->>Handler: Order + OrderCreatedDomainEvent
    Handler->>Repo: AddAsync(order, ct)
    Repo-->>Handler: Persisted
    Handler-->>API: OrderCreatedResult
    API-->>Client: 201 Created
```

---

## 3. Dosya Bazlı Değişiklik Analizi

`git diff --name-status <base>..HEAD` çıktısındaki (`docs/walkthroughs/*` ve `docs/parking-lot.md` hariç) **üretilen, güncellenen ve silinen dosyaların %100'ü** aşağıda kendi `###` başlığı altında analiz edilmiştir:

### `<dosya/tam/yolu>` — [ÜRETİLDİ | GÜNCELLENDİ | SİLİNDİ] (`<Mimari Katman>`)
- **Ne Değişti / Ne Üretildi?:** [Eklenen veya değiştirilen sınıfları, metot imzalarını, veri yapılarını, durum geçişlerini ve kaynak/hata yönetimini somut teknik ayrıntılarla açıklayın.]
- **Neden Değişti / Neden Üretildi?:** [Bu değişikliği zorunlu kılan domain değişmezini (Invariant), Clean Architecture sınırını, API kontratını veya hata kök nedenini açıklayın.]

---

## 4. Kenar Durumlar, Hata Zarfı ve Kaynak Yönetimi

| Senaryo / Kenar Durum | Korunan Değişmez (Invariant) ve Kaynak Davranışı | Yanıt / Hata Sözleşmesi |
| :--- | :--- | :--- |
| **Geçersiz Girdi:** [Ör. negatif tutar veya boş koleksiyon] | [Validator/Domain sınırında reddedilir; dış I/O çağrılmaz] | `400 ProblemDetails (RFC 7807)` |
| **Tekrarlanan İstek (Idempotency):** [Ör. aynı `IdempotencyKey`] | [Benzersiz kilit ile mükerrer yan etki engellenir] | `409 Conflict ProblemDetails` |
| **Altyapı / HTTP `2xx` Gövde Hatası:** [Ör. zaman aşımı veya gövde içi `errors[]`] | [Havuz bağlantısı `await using`/`finally`/`defer` ile anında iade edilir] | `503 Service Unavailable ProblemDetails` |

---

## 5. Somut Doğrulama Kanıtları ve Kapsam Dışı Notlar

- **Sessiz Test & Fitness Kanıtı:** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" quiet test-suite -- <komut>` → `[gerçek çıktı özeti: geçen test sayısı ve süre]`
- **Web Playwright / Mobil `mobile-logs` Teşhisi (İlgiliyse):** `[0 pageerror, 0 console.error, 0 HTTP 5xx / 0 fatal crash]`
- **Birleşik Damga Doğrulaması (`verify-pr-stamps`):**
  - `pr-review-pass.json`: `PASS` (`codeTreeSha` eşleşti)
  - `mutation.json`: `PASS` (`score >= threshold`, `runKind: full|incremental|carried`)
  - `ui-pass.json`: `PASS` (`p0=0, p1=0`) veya `N/A`
- **Kapsam Dışı (`docs/parking-lot.md`) & Operasyonel Notlar:** `[Park edilen maddeler veya migrasyon/yapılandırma notları]`

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Aggregate Root** | İş alanı değişmezlerini (invariants) koruyan ve dış katmanların yalnızca kendisi üzerinden mutasyon yaptığı kök DDD varlığı. |
| **Clean Architecture** | Bağımlılıkların kesin olarak içe (`Domain` katmanına) yöneldiği, iş kurallarını altyapıdan soyutlayan mimari düzen. |
| **RFC 7807 (ProblemDetails)** | HTTP API hatalarını iç yığın izi sızdırmadan standart JSON alanlarıyla döndüren hata zarfı sözleşmesi. |
