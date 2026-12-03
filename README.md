# alps-cc-harness

Claude Code için hook tabanlı bir iş akışı zorlama eklentisi: işleri rotalara ayırır, korunan dallarda üretim kodu düzenlemesini engeller ve gerekli kanıtların (attestation) varlığını denetler.

> Kurulum Faz D'de tamamlanacak.

## Teknik Terimler Sözlüğü

- **Hook**: Claude Code'un belirli olaylarda (ör. araç çağrısından önce) çalıştırdığı komut.
- **Rota**: Bir işin türünü belirleyen sınıf (`quick_fix`, `bug_investigation`, `small_change`, `full_project`, `pr_review`, `entropy_sweep`).
- **Attestation**: Bir kapının geçildiğini belgeleyen, `.harness/attestations/` altındaki kayıt.
- **Fail-closed**: Beklenmeyen hatada işleme izin vermek yerine reddetme davranışı.
