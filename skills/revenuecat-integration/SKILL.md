---
name: revenuecat-integration
description: "Clean Architecture Domain saflığı, sunucu tarafı yetki doğrulaması ve idempotent webhook ile RevenueCat abonelik entegrasyonu kurar."
---

# RevenueCat Integration: Clean Architecture Abonelik ve Webhook Kontratı

iOS, Android, Web/Angular ve `.NET` backend projelerinde RevenueCat abonelik/yetki (*entitlement*) entegrasyonunu Clean Architecture katman saflığı, sıfır istemci-makbuzu güveni ve eştkili (*idempotent*) webhook güvenliğiyle uygular. Paket eklemeden önce sürüm kilidini [spec-governance](../spec-governance/SKILL.md) (`harness.py context7`) üzerinden doğrulayın.

## 1. Pazarlıksız Mimari ve Güvenlik Değişmezleri

1. **Tam `Domain` ve `Presentation` İzolasyonu:**
   - RevenueCat SDK/REST tipleri (`Purchases`, `CustomerInfo`, `Offering`, `Package` vb.) `Domain` veya `Presentation`/`Features` katmanlarına **asla import edilemez**.
   - `Domain` (veya `Application`) katmanında sağlayıcıdan bağımsız çıkış portu (`IBillingGateway` / `SubscriptionRepository`) ve kanonik değer nesneleri (`CustomerSubscription`, `SubscriptionTier` — `docs/canon/glossary.md` ile uyumlu) tanımlanır; SDK/HTTP adaptörü ve DTO eşleyicileri yalnızca `Infrastructure` / `Data` içinde yaşar.
2. **İstemci Makbuzuna Asla Güvenmeme (*Server-Side Entitlement Truth*):**
   - Mobil/web istemciden gelen satın alma dönüşü tek başına kalıcı yetki açamaz; yetki kararı sunucu tarafında doğrulanmış RevenueCat REST API / webhook durumuna dayanır.
   - Mobil tarafta kullanıcı kimliği ve oturum anahtarları yalnızca iOS `Keychain` veya Android `Keystore` / `EncryptedSharedPreferences` içinde tutulur.
3. **Sabit-Zamanlı İmza Doğrulamalı & Eştkili (*Idempotent*) Webhook İşleme:**
   - Webhook `Authorization` paylaşımlı sırrını doğrularken uzunluk sızıntısını önlemek için her iki değeri önce sabit boyutlu `SHA-256` / HMAC özetine indirgeyip sabit-zamanlı karşılaştırma (`CryptographicOperations.FixedTimeEquals`, `hmac.compare_digest`, `timingSafeEqual`) uygulayın.
   - Asenkron mağaza olaylarını (`INITIAL_PURCHASE`, `RENEWAL`, `BILLING_ISSUE`, `CANCELLATION`, `EXPIRATION`) benzersiz `event.id` (`IdempotencyKey` + Outbox) ile tekilleştirin ve sıra dışı (*out-of-order*) teslimlerin daha yeni `event_timestamp_ms` durumunu geri düşürmesini engelleyin.
   - Dış RevenueCat HTTP çağrılarında yalnızca `2xx` durum koduna güvenmeyip gövde-içi hata alanlarını doğrulayın ve hata yanıtlarında `RequestUri` gizli sorgu parametrelerini asla loglamayın.

---

## 2. Dikey Dilim Port ve Adaptör Referansı (`.NET` Örneği)

```csharp
namespace App.Domain.Subscriptions;

/// <summary>Canonical immutable entitlement tier aligned with <c>docs/canon/glossary.md</c>.</summary>
public readonly record struct SubscriptionTier(string Value)
{
    public static readonly SubscriptionTier Free = new("free");
    public static readonly SubscriptionTier Pro = new("pro");
}

/// <summary>Outbound billing port isolating Domain/Application from RevenueCat SDK and transport DTOs.</summary>
public interface IBillingGateway
{
    Task<SubscriptionTier> GetVerifiedTierAsync(string customerId, string entitlementId, CancellationToken ct = default);
}
```

```csharp
namespace App.Infrastructure.Billing;

using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using App.Domain.Subscriptions;

/// <summary>Infrastructure RevenueCat adapter enforcing constant-time webhook auth, in-body error checks, and fail-closed entitlement verification.</summary>
public sealed class RevenueCatBillingGateway(HttpClient httpClient, TimeProvider timeProvider) : IBillingGateway
{
    /// <summary>Verifies webhook bearer secret in length-hiding constant time using SHA-256 digests.</summary>
    public static bool VerifyWebhookAuthorization(string? providedHeader, string expectedHeader)
    {
        if (string.IsNullOrEmpty(providedHeader) || string.IsNullOrEmpty(expectedHeader)) return false;
        Span<byte> left = stackalloc byte[32];
        Span<byte> right = stackalloc byte[32];
        SHA256.HashData(Encoding.UTF8.GetBytes(providedHeader), left);
        SHA256.HashData(Encoding.UTF8.GetBytes(expectedHeader), right);
        return CryptographicOperations.FixedTimeEquals(left, right);
    }

    public async Task<SubscriptionTier> GetVerifiedTierAsync(string customerId, string entitlementId, CancellationToken ct = default)
    {
        using var response = await httpClient.GetAsync($"v1/subscribers/{Uri.EscapeDataString(customerId)}", ct);
        response.EnsureSuccessStatusCode();
        await using var stream = await response.Content.ReadAsStreamAsync(ct);
        using var doc = await JsonDocument.ParseAsync(stream, cancellationToken: ct);
        var root = doc.RootElement;

        if (root.TryGetProperty("code", out _) || root.TryGetProperty("errors", out _))
            throw new InvalidOperationException("RevenueCat returned an in-body logical error payload inside HTTP 2xx.");

        if (!root.TryGetProperty("subscriber", out var sub) ||
            !sub.TryGetProperty("entitlements", out var entitlements) ||
            !entitlements.TryGetProperty(entitlementId, out var ent))
        {
            return SubscriptionTier.Free;
        }

        if (!ent.TryGetProperty("expires_date", out var expProp) || expProp.ValueKind == JsonValueKind.Null)
            return SubscriptionTier.Pro; // Lifetime verified entitlement

        return expProp.TryGetDateTimeOffset(out var expiresAtUtc) && expiresAtUtc > timeProvider.GetUtcNow()
            ? SubscriptionTier.Pro
            : SubscriptionTier.Free;
    }
}
```

---

## 3. Zorunlu Doğrulama Testleri

- **Mimari Fitness Testi:** `Domain` ve `Presentation`/`Features` katmanlarının `RevenueCat` ad alanına sıfır bağımlılık taşıdığını `REMEDIATION:` mesajlı fitness testiyle kanıtlayın.
- **Webhook Eşzamanlılık & Tekrarlama Testi:** Aynı `event.id` ile çift teslimin ikinci kez yan etki üretmediğini ve eşzamanlı yarışta deterministik bariyerle (`TaskCompletionSource` / `Barrier`) ileri durumun korunduğunu doğrulayın.
