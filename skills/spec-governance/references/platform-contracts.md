# Consolidated Platform Clean Architecture, JIT Invariants & Task-1 Fitness Contracts

This reference consolidates all four supported platform contracts (`dotnet`, `android`, `angular`, `ios`) into a single source of truth:
- **`<!-- JIT_START:<id> --> ... <!-- JIT_END:<id> -->` Slices:** Injected idempotently once per session by the `PreToolUse` (`Read|Write|Edit`) hook as `additionalContext` the first time a platform file is touched (`~400–600` tokens; zero prompt-cache prefix invalidation). `harness.py` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"` (the SessionStart `cli`).
- **Task-1 Architectural Fitness & Docstring Templates (Outside JIT Tags):** Consulted on demand during `Faz 0` / Task-1 scaffolding, greenfield module setup, or `spec-governance` planning without bloating every turn's context window.

## Cross-Platform Anti-Bloat & Documentation Baseline

1. **Vertical-Slice Co-location ("1 Type = 1 File" Forbidden):**
   - Co-locate each use case's `Command/Query + Validator + Handler + Result` inside one vertical-slice file.
   - Co-locate an `Aggregate Root` with its tightly coupled `Value Object`s, `Domain Event`s, and domain error types up to `~250–300` lines.
   - Define interfaces/protocols (`Repository`, `BillingGateway`, `Clock`) **only** for outbound architectural boundaries—never single-use internal `IFooHelper`, `Factory`, or `AbstractBase` wrappers (**Rule of Three**).
2. **Focused English Boundary Docstrings (Zero Parrot Comments):**
   - Public/exported contracts, Domain Aggregate invariants, outbound ports, and Use-Case entrypoints MUST carry English docstrings (`XMLDoc`, `KDoc`, `TSDoc`, `Swift DocC`) using canonical terms from `docs/canon/glossary.md`.
   - Unit/integration test files and trivial private helpers are exempt. Parrot comments that restate identifier names without business intent, preconditions, invariants, or failure semantics are blocking defects.

---

## 1. `.NET` (`C#` / `ASP.NET Core` / `XAML`)

<!-- JIT_START:dotnet -->
### `[JIT:dotnet]` .NET Clean Architecture & Runtime Contract
- **Inward Layering:** `Presentation` / `Infrastructure` -> `Application` -> `Domain`.
  - `Domain` (Pure C#): Rich Aggregate Roots enforcing invariants + immutable `readonly record struct`/`record` Value Objects co-located (`<= ~300` LOC). Zero `Microsoft.EntityFrameworkCore`, `Microsoft.AspNetCore.*`, `[Table]`/`[Column]`/`[JsonPropertyName]` annotations, XAML, or 3rd-party SDKs (Firebase, RevenueCat, Stripe).
  - `Application`: CQRS vertical slices (`Command/Query + FluentValidation + Handler + Result` in one file) + outbound ports (`IXxxRepository`, `IBillingGateway`, `IClock`). Zero single-use `IFooHelper` interfaces.
  - `Infrastructure`: EF Core `IEntityTypeConfiguration<T>` fluent mapping, explicit DTO/Entity -> `Domain` mappers, resilience pipelines, **Dual Disposal (`IAsyncDisposable` + `IDisposable`)** on `Scoped`/`Transient` services with **zero sync-over-async** (`.Result` / `.GetAwaiter().GetResult()` forbidden in `Dispose()`), immediate `await using`/`using`/`finally` pooled resource release, and explicit prerequisite registration guards on `IServiceCollection` decorators.
  - `Presentation`: Thin Minimal APIs/Controllers emitting **`RFC 7807` (`ProblemDetails`)** via centralized `IExceptionHandler` (no stack traces, SQL, or secret-bearing `RequestUri` query params); inspect **HTTP `2xx` in-body error envelopes** on external HTTP calls; strict XAML MVVM (zero business logic in `.xaml.cs`).
- **Docs & Verification:** English `XMLDoc` (`/// <summary>`, `<param>`, `<returns>`, `<exception>`) on public/domain/port contracts (`*Tests.cs`/`*Specs.cs` exempt; no parrot comments). Preserve `Directory.Packages.props` versions (`harness.py context7` before adding packages), keep `NetArchTest`/`ArchUnitNET` `REMEDIATION:` tests green via `harness.py quiet dotnet-test -- dotnet test --nologo`, and stamp `harness.py ui --verdict PASS --p0 0 --p1 0` when XAML UI changes.
<!-- JIT_END:dotnet -->

### `.NET` Task-1 Architectural Fitness & `XMLDoc` Template

```csharp
using NetArchTest.Rules;
using Xunit;

public sealed class ArchitectureFitnessTests
{
    [Fact]
    public void Domain_Should_Not_Reference_Outer_Layers_Or_Frameworks()
    {
        var result = Types.InAssembly(typeof(OrderAggregate).Assembly)
            .ShouldNot()
            .HaveDependencyOnAny(
                "App.Application",
                "App.Infrastructure",
                "App.Presentation",
                "Microsoft.EntityFrameworkCore",
                "Microsoft.AspNetCore")
            .GetResult();

        Assert.True(
            result.IsSuccessful,
            $"REMEDIATION: Domain layer must remain pure C# without outer layer or framework dependencies ({string.Join(", ", result.FailingTypeNames ?? [])}). Define outbound ports in Domain/Application and move EF Core, HTTP, or SDK adapters to Infrastructure.");
    }

    [Fact]
    public void Presentation_Should_Not_Reference_Infrastructure_Persistence_Directly()
    {
        var result = Types.InAssembly(typeof(Program).Assembly)
            .That().DoNotHaveName("Program").And().DoNotResideInNamespace("App.Presentation.CompositionRoot")
            .ShouldNot()
            .HaveDependencyOn("Microsoft.EntityFrameworkCore")
            .GetResult();

        Assert.True(
            result.IsSuccessful,
            "REMEDIATION: Presentation endpoints/views must not touch DbContext or persistence adapters directly. Dispatch an Application vertical-slice Command/Query handler instead.");
    }
}
```

```csharp
/// <summary>
/// Transitions the subscription to <see cref="SubscriptionStatus.GracePeriod"/> after a failed renewal charge,
/// preserving entitlement access until <paramref name="graceExpiresAtUtc"/> elapses.
/// </summary>
/// <param name="graceExpiresAtUtc">UTC deadline from the billing gateway; must be strictly after <c>CurrentPeriodEndUtc</c>.</param>
/// <exception cref="DomainInvariantViolationException">
/// Thrown when the subscription is canceled or <paramref name="graceExpiresAtUtc"/> precedes <c>CurrentPeriodEndUtc</c>.
/// </exception>
public void EnterGracePeriod(DateTimeOffset graceExpiresAtUtc) { /* ... */ }
```

---

## 2. `Android` (`Kotlin` / `Jetpack Compose` / `Gradle`)

<!-- JIT_START:android -->
### `[JIT:android]` Android & Kotlin Clean Architecture Contract
- **Inward Multi-Module Gradle:** `:app` -> (`:features:*`, `:data`) -> `:domain`.
  - `:domain` (Pure JVM `kotlin("jvm")` — **NEVER `com.android.library`**): Co-locate immutable Entities, `@JvmInline value class` Value Objects, sealed Domain Error/Result hierarchies (`<= ~300` LOC), `operator fun invoke(...)` UseCases, and outbound Repository `interface` ports. Zero `android.*`, `androidx.*`, Room, Retrofit, Hilt runtime, Firebase, or RevenueCat imports.
  - `:data`: Implements `:domain` ports via Hilt `@Binds`; keep Room `@Entity` and Retrofit `@Serializable` DTOs `internal`/`private` with explicit DTO/Entity -> `:domain` mappers; inspect HTTP `2xx` in-body error envelopes; store tokens/secrets/PII strictly in **Android `Keystore`** (AES-GCM / Tink) or **`EncryptedSharedPreferences`** (**never** plaintext `SharedPreferences` or unencrypted `DataStore`).
  - `:features:*`: **MUST NOT depend on `:data` in `build.gradle.kts`**. Enforce UDF: `@HiltViewModel` exposes immutable `StateFlow<UiState>`, Compose screens use `collectAsStateWithLifecycle()`, and stateless `@Composable` views take `(UiState, (UiEvent) -> Unit)`.
- **Diagnostics, Docs & Verification:** Never run raw `adb logcat` without `-d`; always use in-project `harness.py mobile-logs --platform android --package <app.id>` (`Android CLI` plugin for SDK/AVD tooling when installed). English `KDoc` (`/** ... */` with `@param`, `@return`, `@throws`) on public/internal domain, use-case, port, and ViewModel contracts (`*Test.kt` exempt; no parrot comments). Lock versions in `gradle/libs.versions.toml` (`harness.py context7`), run `harness.py quiet gradle-test -- ./gradlew testDebugUnitTest` (`Konsist` `REMEDIATION:` checks green), and stamp `harness.py ui --verdict PASS --p0 0 --p1 0` when Compose UI or `res/layout/*.xml` changes.
<!-- JIT_END:android -->

### `Android` Task-1 Architectural Fitness (`Konsist`) & `KDoc` Template

```kotlin
import com.lemonappdev.konsist.api.Konsist
import com.lemonappdev.konsist.api.verify.assertFalse
import org.junit.jupiter.api.Test

class ArchitectureFitnessTest {
    @Test
    fun `domain module must remain pure Kotlin without android, SDK, or data imports`() {
        Konsist.scopeFromModule("domain")
            .files
            .assertFalse(
                additionalMessage = "REMEDIATION: :domain must use kotlin(\"jvm\") with zero android.*, androidx.*, Room, Retrofit, Firebase, RevenueCat, or :data imports. Keep ports in :domain and move adapters into :data."
            ) { file ->
                file.imports.any { imp ->
                    imp.name.startsWith("android.") ||
                        imp.name.startsWith("androidx.") ||
                        imp.name.startsWith("retrofit2.") ||
                        imp.name.contains(".data.") ||
                        imp.name.startsWith("com.revenuecat.")
                }
            }
    }

    @Test
    fun `feature modules must not import data layer classes directly`() {
        Konsist.scopeFromDirectory("features")
            .files
            .assertFalse(
                additionalMessage = "REMEDIATION: :features:* modules must not reference :data implementations. Inject :domain UseCases or Repository interfaces wired via Hilt @Binds."
            ) { file ->
                file.imports.any { it.name.contains(".data.") }
            }
    }
}
```

```kotlin
/**
 * Promotes [ClientWorkAddress] to the customer's sole primary dispatch destination,
 * atomically demoting any prior primary address in the same unit of work.
 *
 * @param customerId Verified customer identifier from the authenticated session.
 * @param candidate Validated geofence coordinates within supported service polygons.
 * @return Updated [AddressBookSnapshot] preserving the single-primary invariant.
 * @throws ServiceAreaOutOfBoundsException When [candidate] lies outside active dispatch bounds.
 */
suspend operator fun invoke(customerId: CustomerId, candidate: ClientWorkAddress): AddressBookSnapshot { /* ... */ }
```

---

## 3. `Angular` & `TypeScript` (`Web UI` & Playwright Zero-Console Contract)

<!-- JIT_START:angular -->
### `[JIT:angular]` Angular & TypeScript Clean Architecture + Zero-Console Browser Contract
- **Bounded-Context Vertical Slices (`src/app/features/<context>/` or `libs/<context>/`):** `presentation/` & `infrastructure/` -> `application/` -> `model/`.
  - `model/` (Pure TS): Branded IDs, immutable entities/value objects, and pure validators co-located (`<= ~300` LOC). Zero `@angular/*`, `rxjs/ajax`, `HttpClient`, `localStorage`, DOM, Firebase, or RevenueCat imports.
  - `application/`: Angular **Signals** facades/stores (`signal`, `computed` pure/side-effect-free, `linkedSignal`/`rxResource` per locked Angular version) + outbound `InjectionToken<Port>` contracts. Zero concrete `infrastructure/` or `presentation/` imports.
  - `infrastructure/`: `HttpClient`/SDK adapters + explicit DTO -> canonical `model/` mappers (never bind raw snake_case DTOs in templates; check HTTP `2xx` in-body error envelopes).
  - `presentation/` (`*.component.ts`, `*.component.html`): **Standalone components only** (`NgModule` forbidden), `ChangeDetectionStrategy.OnPush`, `input()`/`output()`, native `@if`, `@for (...; track ...)`, `@switch`, `@defer`; strict TypeScript (`noImplicitAny`, `strictNullChecks`); never `innerHTML`/`dangerouslySetInnerHTML` (`deny`) or untrusted `bypassSecurityTrust*` (`force_ask`).
- **Playwright Runtime & Zero-Console Gate:** When `*.component.html`, `*.component.ts`, `.tsx`, `.html`, or `.scss`/`.css` files change, verify runtime behavior via `@playwright/mcp` (`browser_console_messages`, `browser_network_requests`, `getByRole`/`getByLabel` locators; `Chrome DevTools` for payloads/traces) + Zero-Console-Error fixtures (`harness.py quiet pw-e2e -- npx playwright test`): enforce **0 uncaught `pageerror`, 0 unexpected `console.error`, 0 HTTP `5xx`/CORS errors**, and `P0=0, P1=0` UI/accessibility compliance before stamping `harness.py ui --verdict PASS --p0 0 --p1 0`.
- **Docs & Quiet Builds:** English `TSDoc` (`/** ... */` with `@param`, `@returns`, `@throws`) on exported contracts, facades, and mappers (`*.spec.ts`/`*.test.ts` exempt; no parrot comments). Use `typescript-lsp` before editing shared contracts; keep `eslint-plugin-boundaries`/`@softarc/sheriff` `REMEDIATION:` checks green via `harness.py quiet ng-build -- npx ng build` and `harness.py quiet ng-test -- npm test -- --watch=false`.
<!-- JIT_END:angular -->

### `Angular` Task-1 Boundary Rule, Zero-Console E2E Fixture & `TSDoc` Template

```typescript
// eslint.config.js — eslint-plugin-boundaries / @softarc/sheriff layer guard
export default [
  {
    rules: {
      'boundaries/element-types': ['error', {
        default: 'disallow',
        message: 'REMEDIATION: Layer violation (${file.type} -> ${dependency.type}). Keep model/ pure TypeScript without @angular/* or infrastructure/ imports, and route presentation/ strictly through application/ Signal facades.',
        rules: [
          { from: 'model', allow: ['model'] },
          { from: 'application', allow: ['model', 'application'] },
          { from: 'infrastructure', allow: ['model', 'application', 'infrastructure'] },
          { from: 'presentation', allow: ['model', 'application', 'presentation'] },
        ],
      }],
    },
  },
];
```

```typescript
// tests/e2e/zero-console-fixture.ts — Fails E2E on hidden runtime JS or 5xx errors
import { test as base, expect } from '@playwright/test';

export const test = base.extend({
  page: async ({ page }, use) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    const serverFailures: string[] = [];

    page.on('pageerror', (err) => pageErrors.push(err.stack || err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('response', (res) => {
      if (res.status() >= 500) serverFailures.push(`[${res.status()}] ${res.url()}`);
    });

    await use(page);

    if (pageErrors.length || consoleErrors.length || serverFailures.length) {
      throw new Error(
        `REMEDIATION: Web runtime gate failed (pageerror=${pageErrors.length}, console.error=${consoleErrors.length}, http5xx=${serverFailures.length}). Correlate browser console/network state with dev-server logs in .harness/logs/last.log.\n` +
        [...pageErrors, ...consoleErrors, ...serverFailures].join('\n')
      );
    }
  },
});
export { expect };
```

```typescript
/**
 * Computes prorated upgrade credit in minor currency units (`ClientBillingCredit`)
 * prior to dispatching a tier transition to the billing gateway port.
 *
 * @param cycle - Active billing window where `periodEndUtc > periodStartUtc`.
 * @param usedSeconds - Elapsed billable seconds clamped to `[0, totalCycleSeconds]`.
 * @returns Non-negative integer credit in minor units rounded half-even.
 * @throws {InvalidBillingCycleError} When `cycle` timestamps are inverted or zero-length.
 */
export function calculateProratedCredit(cycle: BillingCycle, usedSeconds: number): number { /* ... */ }
```

---

## 4. `iOS` (`Swift` / `SwiftUI` / `Swift Package Manager`)

<!-- JIT_START:ios -->
### `[JIT:ios]` iOS & Swift Clean Architecture Contract
- **Inward Local SPM Targets (`Package.swift`):** `App` -> (`Features`, `Data`) -> `Domain`.
  - `Domain` (`dependencies: []`, Pure Swift): Co-locate value-semantic `struct`/`enum` Entities & Value Objects (`Sendable`, `Equatable`, `<= ~300` LOC), UseCases, Domain Errors, and outbound Repository/Gateway `protocol` ports. **MUST NOT** `import SwiftUI`, `UIKit`, `Combine` UI publishers, `SwiftData`, `CoreData`, `Firebase*`, or `RevenueCat`.
  - `Data`: Implements `Domain` protocols (`URLSession`/`SwiftData`/SDK adapters + explicit DTO -> `Domain` mappers), enforces deterministic `defer` resource cleanup, checks HTTP `2xx` in-body error envelopes, avoids silent `try?` error swallowing, and stores tokens/keys/PII strictly in **`Keychain`** (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` / `WhenUnlockedThisDeviceOnly` — **never** `UserDefaults`, `@AppStorage`, or `Plist`).
  - `Features` (`Features/<BoundedContext>`): Depends only on `Domain` (+ shared UI primitives) — **MUST NOT `import Data`**. Use `@Observable` `@MainActor` ViewModels with unidirectional intent methods and thin declarative SwiftUI `View` structs.
- **Zero-Outside-Read Diagnostics, Docs & Verification:** Never run unbounded `xcrun simctl ... log stream` and **never read OS diagnostic report directories, user home paths, or system temp folders outside `<project>/`**; always run `harness.py mobile-logs --platform ios --bundle-id <bundle.id> --last 2m` (writes filtered `simctl log show` output into `<project>/.harness/logs/`; `XcodeBuildMCP` optional for scheme/simulator inspection). English `Swift DocC` (`///` + `- Parameters:` / `- Returns:` / `- Throws:`) on public/internal domain, use-case, protocol, and ViewModel contracts (`*Tests.swift` exempt; no parrot comments). Verify via `harness.py quiet swift-test -- swift test` (`REMEDIATION:` fitness tests green) and stamp `harness.py ui --verdict PASS --p0 0 --p1 0` on SwiftUI view changes.
<!-- JIT_END:ios -->

### `iOS` Task-1 Architectural Fitness (`Swift Testing`) & `Swift DocC` Template

```swift
import Foundation
import Testing

struct ArchitectureFitnessTests {
    private func swiftFiles(in root: URL) -> [URL] {
        guard let enumerator = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil) else { return [] }
        return enumerator.compactMap { $0 as? URL }.filter { $0.pathExtension == "swift" }
    }

    private func importsModule(_ source: String, pattern: String) -> Bool {
        source.range(of: pattern, options: .regularExpression) != nil
    }

    @Test("Domain and Features SPM targets preserve Clean Architecture import boundaries")
    func verifyCleanArchitectureImports() throws {
        let packageRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()

        let forbiddenInDomain: [(label: String, pattern: String)] = [
            ("SwiftUI", #"(?m)^\s*import\s+SwiftUI\b"#),
            ("UIKit", #"(?m)^\s*import\s+UIKit\b"#),
            ("SwiftData", #"(?m)^\s*import\s+SwiftData\b"#),
            ("CoreData", #"(?m)^\s*import\s+CoreData\b"#),
            ("Firebase*", #"(?m)^\s*import\s+Firebase\w*\b"#),
            ("RevenueCat", #"(?m)^\s*import\s+RevenueCat\w*\b"#),
            ("Data", #"(?m)^\s*import\s+Data\b"#),
        ]
        for file in swiftFiles(in: packageRoot.appendingPathComponent("Sources/Domain")) {
            let source = try String(contentsOf: file, encoding: .utf8)
            for rule in forbiddenInDomain where importsModule(source, pattern: rule.pattern) {
                Issue.record(Comment(rawValue:
                    "REMEDIATION: \(file.lastPathComponent) imports '\(rule.label)' inside Sources/Domain. Keep Domain pure Swift, declare a protocol port in Domain, and move framework/SDK adapters to Sources/Data."
                ))
            }
        }

        for file in swiftFiles(in: packageRoot.appendingPathComponent("Sources/Features")) {
            let source = try String(contentsOf: file, encoding: .utf8)
            #expect(
                !importsModule(source, pattern: #"(?m)^\s*import\s+Data\b"#),
                "REMEDIATION: \(file.lastPathComponent) in Sources/Features must not import Data directly. Depend on Domain protocols and wire concrete adapters in the App Composition Root."
            )
        }
    }
}
```

```swift
/// Evaluates whether the customer's `SubscriptionEntitlement` permits offline export
/// at `evaluationDate`, honoring active billing grace windows.
///
/// - Parameters:
///   - entitlement: Canonical domain entitlement loaded via `SubscriptionRepository`.
///   - evaluationDate: Reference UTC timestamp injected via `ClockProtocol`.
/// - Returns: `true` while active or inside the grace window; `false` once expired or revoked.
/// - Throws: ``EntitlementValidationError/invertedPeriodWindow`` when `expiresAt < startedAt`.
public func canExportOffline(entitlement: SubscriptionEntitlement, evaluationDate: Date) throws -> Bool { /* ... */ }
```
