---
name: mobile-diagnostics
description: "iOS Simulator ve Android Emulator çökmelerini/loglarını sıfır proje-dışı erişimli mobile-logs süzgeciyle .harness/logs/ altına toplar."
---

# Mobile Diagnostics: Sıfır Dış-Erişimli Simülatör ve Emülatör Teşhisi

iOS Simulator ve Android Emulator üzerinde çalışan uygulamaların çalışma zamanı hatalarını, çökme izlerini (`FATAL EXCEPTION`, `ANR`, sinyal/istisna kayıtları) ve ekran görüntülerini bağlam penceresini taşırmadan ve **proje kökü dışındaki hiçbir dizine dokunmadan** toplar.

## 1. Kum Havuzu İzolasyonu ve Kabuk Kalkanı Kuralları

1. **Süresiz Akış Yasağı:** `PreToolUse` kalkanı oturumu kilitleyen süresiz `adb logcat` (`-d` bayraksız) ve `xcrun simctl ... log stream` komutlarını engeller veya `mobile-logs` içine sarar.
2. **Sıfır Proje-Dışı Okuma/Yazma:** `mobile-logs` komutu kullanıcı ev dizini altındaki işletim sistemi tanılama klasörlerine veya sistem geçici dizinlerine erişmez; yalnızca `xcrun simctl spawn booted log show` ve `adb logcat -d` çıktılarını süzerek `<proje>/.harness/logs/` altına yazar.
3. **Güvenli Mobil Veri Kuralı:** Log çıktılarında hassas belirteçlerin düz metin görünmemesi ve `Keychain` / `Keystore` saklama kuralları için [platform-contracts.md](../spec-governance/references/platform-contracts.md) sözleşmesini izleyin.

---

## 2. `harness.py mobile-logs` Komutları

### iOS Simulator (`xcrun simctl spawn booted log show`)
```bash
# Son 2 dakikalık uygulama/bundle süreç loglarını süzerek getir
python3 <cli> mobile-logs --platform ios --bundle-id com.example.app --last 2m

# Simülatör ekran görüntüsünü proje içi .harness/logs/ altına kaydederek teşhis al
python3 <cli> mobile-logs --platform ios --bundle-id com.example.app --last 2m --screenshot .harness/logs/ios-screen.png
```

### Android Emulator (`adb logcat -d` & Crash Buffer)
```bash
# Çalışan paketin PID değerine göre uygulama loglarını ve crash/ANR yığın izlerini çek
python3 <cli> mobile-logs --platform android --package com.example.app

# Emülatör ekran görüntüsüyle birlikte teşhis al
python3 <cli> mobile-logs --platform android --package com.example.app --screenshot .harness/logs/android-screen.png
```

---

## 3. Bağlam Ekonomisi ve Derleme Entegrasyonu

- Ham süzülmüş çıktı `<proje>/.harness/logs/mobile-<ios|android>-last.log` dosyasına yazılır; `stdout` üzerine yalnızca kompakt durum satırı ve sınırlı hata/stack-trace dilimi basılır.
- Tam derleme ve birim testi koşularını her zaman `quiet` kalkanıyla yürütün:
  ```bash
  python3 <cli> quiet swift-test -- swift test
  python3 <cli> quiet gradle-test -- ./gradlew testDebugUnitTest
  ```
- macOS iş istasyonlarında şema/simülatör incelemesi gerektiğinde eklentinin `.mcp.json` içindeki opsiyonel `XcodeBuildMCP` sunucusu kullanılabilir; Android SDK/AVD yönetiminde kuruluysa `Android CLI` araçlarından yararlanın.
