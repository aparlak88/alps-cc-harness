# Birleşik Alan Kanonu Şablonları (`glossary.md`, `flows.md`, `lessons.md`)

Bu kaynak dosya, üç ayrı mikro-şablon yerine `docs/canon/` altındaki üç kanon bileşeninin resmi başlangıç şablonlarını tek dosyada toplar. Hedef projede ilklendirme yaparken ilgili bölümü ayrıştırıp proje alan modeline uyarlayarak yerel `docs/canon/<ad>.md` dosyasına yazın.

---

## Şablon 1: `docs/canon/glossary.md` (Ortak Dil Sözlüğü)

```markdown
# Alan Kanonu: Ortak Dil Sözlüğü (Ubiquitous Language Glossary)

Bu doküman; iş alanı, mimari belgeler (Spec, Plan, Walkthrough), API şemaları ve kaynak kod arasındaki tekil terim sözleşmesini tanımlar. Kaynak kodda veya docstring'lerde `Forbidden Aliases` sütunundaki yasaklı eş anlamlıların kullanılması deterministik Pre-PR kapısı tarafından bloklanır.

| İngilizce Kod Terimi (Canonical Identifier) | Türkçe Karşılığı | Bağlam (Bounded Context) | İş Tanımı ve Değişmez Kurallar (Invariants) | Kaçınılacak Eş Anlamlılar (Forbidden Aliases) |
| :--- | :--- | :--- | :--- | :--- |
| `CustomerSubscription` | Müşteri Aboneliği | Billing / Subscriptions | Müşterinin aktif, ödemesi gecikmiş veya sona ermiş abonelik kök varlığı; tekil `SubscriptionTier` ve `CurrentPeriodEndUtc` taşır. | `Plan`, `Membership`, `UserTier` |
| `SubscriptionTier` | Abonelik Seviyesi | Billing / Catalog | Değiştirilemez yetki seviyesi değer nesnesi (`Free`, `Pro`, `Enterprise`). | `Level`, `PackageType`, `Grade` |
| `BillingGateway` | Faturalandırma Geçidi | Application Port / Billing | Dış ödeme/abonelik sağlayıcısı (RevenueCat/Stripe) çıkış portu; `Domain`/`Application` içinde yalnızca arayüzü bulunur. | `PaymentProcessor`, `StoreKitBridge` |
| `ClientWorkAddress` | Müşteri İş Adresi | Customer Management | ISO 3166-1 alpha-2 ülke kodlu doğrulanmış sevkiyat ve fatura adresi değer nesnesi. | `OfficeLocation`, `Workplace`, `CompanyAddr` |
| `OrderFulfillmentStatus` | Sipariş Karşılama Durumu | Fulfillment / Shipping | Siparişin deterministik durum makinesi (`Pending`, `Packed`, `Shipped`, `Delivered`). | `ShippingState`, `DeliveryStatus` |
```

---

## Şablon 2: `docs/canon/flows.md` (Kanonik İş Akışları)

````markdown
# Alan Kanonu: Kanonik İş Akışları (Domain Flows)

Sistemdeki kritik uçtan uca iş süreçlerinin zorunlu adım sırasını, hata telafi yollarını ve değişmezlerini (*invariants*) tanımlar. Açık kanon revizyonu onayı olmadan adım sırası değiştirilemez.

---

## FLW-001: Abonelik Satın Alma ve Sunucu Doğrulamalı Yetkilendirme

### 1. Akış Özeti ve Ön Koşullar
- **Akış Kimliği:** `FLW-001`
- **Bounded Context:** `Billing & Entitlements`
- **Tetikleyici:** Kimliği doğrulanmış kullanıcının abonelik yükseltme komutu göndermesi.
- **Ön Koşullar:** Aktif oturum (`Authenticated`) ve aynı seviyede aktif abonelik bulunmaması.

### 2. Sıralı Zorunlu Adımlar
1. **DTO Doğrulama:** Presentation katmanı istek DTO'sunu doğrular; oturumdan `customerId` bağlar.
2. **Mevcut Durum Kontrolü:** Use-case handler, repository üzerinden mevcut `CustomerSubscription` kaydını yükler.
3. **Dış Sağlayıcı Doğrulaması:** `BillingGateway` portu üzerinden ödeme/yetki durumu sunucu tarafında doğrulanır.
4. **Domain Geçişi & Outbox:** `CustomerSubscription.Activate(...)` çağrılır; durum ve `SubscriptionActivatedDomainEvent` aynı veritabanı işleminde (Outbox) kaydedilir.
5. **Yanıt Eşleme:** Güncel yetki durumu kanonik yanıt DTO'suna dönüştürülerek istemciye döndürülür.

### 3. Değişmez Kurallar (Invariants)
- **İstemci Makbuzuna Güvenmeme:** İstemci beyanıyla kalıcı yetki açılmaz; `BillingGateway` sunucu doğrulaması şarttır.
- **Atomik Kayıt:** Abonelik durumu ve Outbox olayı tek transaction içinde kalıcılaşır.

### 4. Sıralı Mesajlaşma ve Durum Diyagramları
```mermaid
sequenceDiagram
    autonumber
    actor User as Kullanıcı
    participant API as Presentation
    participant Handler as PurchaseSubscriptionHandler
    participant Sub as CustomerSubscription
    participant Gateway as BillingGateway
    participant DB as Repository / Outbox

    User->>API: POST /api/v1/subscriptions
    API->>Handler: PurchaseSubscriptionCommand
    Handler->>Gateway: VerifyReceiptAsync(productId, ct)
    Gateway-->>Handler: VerifiedEntitlement
    Handler->>Sub: Activate(verifiedEntitlement)
    Handler->>DB: SaveWithOutboxAsync(Sub, ct)
    DB-->>Handler: Persisted
    Handler-->>API: SubscriptionDto(Active)
    API-->>User: 200 OK
```

```mermaid
stateDiagram-v2
    [*] --> Inactive
    Inactive --> PendingVerification: PurchaseRequested
    PendingVerification --> Active: ServerVerified
    PendingVerification --> Inactive: VerificationFailed
    Active --> GracePeriod: RenewalChargeFailed
    GracePeriod --> Active: ChargeRecovered
    GracePeriod --> Expired: GraceElapsed
    Expired --> [*]
```

### 5. Hata ve Telafi Yolları
- **Doğrulama Başarısızlığı:** `Domain` durumu değiştirilmeden `RFC 7807` (`402`/`422 ProblemDetails`) döndürülür.
- **Ağ Tekrarı:** `Idempotency-Key` üzerinden mükerrer istekler yan etkisiz sonlandırılır.

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Invariants** | İş akışının her aşamasında korunması zorunlu tutarlılık kuralları. |
| **Outbox Deseni** | Veritabanı mutasyonu ile domain olayını aynı yerel işlemde atomik kaydeden güvenilirlik deseni. |
````

---

## Şablon 3: `docs/canon/lessons.md` (Bileşik Öğrenilmiş Dersler)

```markdown
# Alan Kanonu: Bileşik Öğrenilmiş Dersler Hafızası (Compound Lessons)

Yalnızca sinsi mimari, eşzamanlılık, ORM ve SDK kök nedenleri kaydedilir. **Executable Lesson Guard:** Test edilebilir her `LSN-*` satırı hem koruyucu otomatik testi hem de PR CI kapısını belirtmek zorundadır (yalnızca CI dışı dış bulut/donanım davranışları açık `[Runtime-Only]` gerekçesi taşıyabilir).

| Ders Kimliği | Tarih / Kaynak | Modül / Katman | Sinsi Kök Neden | Zorunlu Önleyici Kural | Koruyucu Test & PR CI Kapısı |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `LSN-001` | 2026-12-01 (PR #12) | Persistence / ORM | `AsNoTracking` sorgusuyla okunan aggregate mutasyonlarının sessizce veritabanına yazılmaması. | Komut (`Command`) işleyicilerinde izlemeli repository metodu zorunludur; salt-okunur sorgular ayrılır. | `tests/Persistence.Tests/CommandTrackingTests.cs` + `.github/workflows/ci.yml` (`dotnet-test`) |
| `LSN-002` | 2026-12-05 (PR #19) | Frontend / Signals | `computed()` seçicisi içinde yan etkili HTTP çağrısı tetiklenmesinin sonsuz yenileme döngüsü yaratması. | `computed` seçicileri saf tutulur; dış yan etkiler yalnızca açık komut/facade metotlarında çalışır. | `tests/arch/signal-purity.spec.ts` + `.github/workflows/ci.yml` (`web-unit`) |
| `LSN-003` | 2026-12-10 (PR #27) | Billing / Webhook | Asenkron webhook teslim sırasının daha ileri abonelik durumunu eski olaya geri düşürmesi. | Webhook işleyicisi `eventId` idempotency kilidi ve monotonik durum zaman damgası kontrolü uygular. | `[Runtime-Only]` Canlı mağaza teslim sırası dış bulutta gözlenir; çekirdek kilit `tests/Billing.Tests/WebhookOrderTests.cs` + `.github/workflows/ci.yml` ile korunur. |

---

## Teknik Terimler Sözlüğü

| Terim | Açıklama |
| :--- | :--- |
| **Executable Lesson Guard** | Her test edilebilir `LSN-*` kuralının otomatik test ve PR CI iş akışıyla doğrulanmasını şart koşan kanon kuralı. |
| **Idempotency** | Aynı olay veya isteğin tekrar işlendiğinde ek yan etki üretmemesi güvencesi. |
```
