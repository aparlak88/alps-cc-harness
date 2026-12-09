---
name: playwright-e2e
description: "Web arayüz E2E ve çalışma zamanı hata denetimi: `playwright` ve `chrome-devtools-mcp` plugin'lerini bağımlılık alır ve harness'a özgü sıfır-konsol-hatası Playwright temel test fixture'ı sağlar."
---

# Playwright E2E & Zero-Console-Error Quality Gate

Bağımlılıklar: `playwright@claude-plugins-official` (tarayıcı araçları: sayfa açma, erişilebilirlik snapshot'ı, konsol ve ağ okuma) ve `chrome-devtools-mcp@claude-plugins-official` (ağ/performans derin teşhisi). Araç kullanım yöntemi plugin'lerde tanımlıdır, burada tekrarlanmaz; bu skill yalnızca harness'a özgü sıfır-konsol-hatası fixture'ını ve sessiz çalıştırma kuralını ekler.

Web ve Angular uygulamalarında görsel olarak çizilse bile gizlenen çalışma zamanı JavaScript hatalarını ve başarısız API çağrılarını yakalamak için `playwright` plugin'iyle canlı konsol/ağ okuması yapılır, `5xx` hatalarında `chrome-devtools-mcp` ile derin teşhis uygulanır ve arka plandaki geliştirme sunucusu görevinin çıktısı (`ng serve` / `dotnet run` logları veya `.harness/logs/`) ile istemci hatası eşleştirilir.

---

## 1. Yeniden Kullanılabilir "Sıfır Konsol Hatası" Playwright Fixture'ı

Projedeki `@playwright/test` testlerinde sayfa açıldığında gizli JS istisnalarını (`page.on('pageerror')`) veya sunucu hatalarını yakalamak için aşağıdaki temel fixture kullanılır. Test patladığında doğrudan **İngilizce `REMEDIATION:`** yönergesi döndürür:

```typescript
import { test as base, expect } from '@playwright/test';

export const test = base.extend({
  page: async ({ page }, use) => {
    const uncaughtErrors: Error[] = [];
    const consoleErrors: string[] = [];
    const failedRequests: { url: string; status: number }[] = [];

    // 1. Yakalanmamış sayfa istisnaları (Uncaught Exceptions)
    page.on('pageerror', (exception) => {
      uncaughtErrors.push(exception);
    });

    // 2. Konsola düşen hata seviyesindeki mesajlar (console.error)
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        // Zararsız 3. parti analitik hatalarını yoksay
        if (!text.includes('analytics-vendor.com')) {
          consoleErrors.push(text);
        }
      }
    });

    // 3. Beklenmeyen 5xx sunucu hataları ve kritik 4xx yanıtları
    page.on('response', (response) => {
      const status = response.status();
      const url = response.url();
      if (status >= 500) {
        failedRequests.push({ url, status });
      }
    });

    // Testi yürüt
    await use(page);

    // Test sonu doğrulamaları
    if (uncaughtErrors.length > 0) {
      throw new Error(
        `REMEDIATION: Uncaught JavaScript exceptions detected during page execution. Inspect Angular/React component lifecycle and fix null reference errors.\n` +
        uncaughtErrors.map(e => `  - ${e.message}\n${e.stack}`).join('\n')
      );
    }

    if (consoleErrors.length > 0) {
      throw new Error(
        `REMEDIATION: Unexpected console.error messages logged during test run. Resolve runtime errors or explicitly allowlist harmless third-party messages.\n` +
        consoleErrors.map(m => `  - ${m}`).join('\n')
      );
    }

    if (failedRequests.length > 0) {
      throw new Error(
        `REMEDIATION: Backend HTTP 5xx responses received. Check the backend dev server task output or inspect database connection.\n` +
        failedRequests.map(r => `  - [${r.status}] ${r.url}`).join('\n')
      );
    }
  }
});

export { expect };
```

---

## 2. Testleri `run-quiet.sh` ile Yürütme

Playwright testlerinizi daima sessiz derleme sarmalayıcısıyla çalıştırın:
```bash
"${CLAUDE_PLUGIN_ROOT}"/scripts/run-quiet.sh e2e-web -- npx playwright test
```
Testler başarılı olduğunda tek satır özet döner; hata oluştuğunda başarısız adımın stack trace'i ve `REMEDIATION:` mesajı terminale basılır.
