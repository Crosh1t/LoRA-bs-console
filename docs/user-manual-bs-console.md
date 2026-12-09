# Руководство BS Console (фрагмент)

Полное руководство оператора: [`../user-manual-bs-console.md`](../user-manual-bs-console.md).

Раздел **«Стенд: 2 ПК»** — в [§10 полного руководства](../user-manual-bs-console.md#10-стенд-2-пк).

Кратко:

- `bench_mode: true` в `configs/console.json` или галочка в **Настройки**.
- На каждом ПК: `scripts\bench_endpoint.bat` (`echo` | `chat` | `line_test_helper`).
- Pulsar RS-232/RS-485 между USB ПК и SH-2.
- Тест линии «прямой» → `line_test_helper` на ПК концентратора; «обратный» → на ПК НСУ.