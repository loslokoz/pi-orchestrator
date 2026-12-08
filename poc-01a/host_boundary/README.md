# S19 — odczyt workspace przez zaufany proces hosta

Prototyp czytnika, którego zaufane procesy hosta (Git Manager, eksport kontekstu, runner Quality Gate) używają do odczytu plików z workspace zapisywalnego przez agenta. Agent może tam utworzyć dowiązanie prowadzące poza workspace. Kontener za nim nie podąży, ale proces hosta tak.

## Mechanizm

`safe_read.open_root()` otwiera kanoniczny korzeń workspace raz, jako deskryptor katalogu. `safe_read.read_file()` przechodzi ścieżkę po jednym składniku przez `openat` (`os.open(..., dir_fd=...)`) z `O_NOFOLLOW`. Katalogi pośrednie otwiera z `O_DIRECTORY | O_NOFOLLOW`, plik końcowy z `O_NOFOLLOW | O_NONBLOCK`. Kontrolę wykonuje jądro w chwili otwarcia, więc podmiana ścieżki po wcześniejszej walidacji nie przekierowuje odczytu. Po otwarciu `fstat` na deskryptorze wymaga zwykłego pliku, tego samego urządzenia co korzeń, jednego dowiązania twardego i rozmiaru w limicie. Ścieżka musi być względna, bez pustych składników, `.` i `..`. Komunikaty odmowy nie zawierają ścieżek ani danych.

`naive_read()` to wyłącznie kontrola negatywna: `realpath`, sprawdzenie przedrostka, potem osobne `open()`. Próby wyścigu wymagają, aby ta kontrola faktycznie została przekierowana. Inaczej wynik to `BLOCKED`.

## Uruchomienie

```sh
python3 -B poc-01a/host_boundary/s19.py --json /tmp/pi-s19.json
```

Bez Dockera, tylko pliki tymczasowe, osobny fixture dla każdej próby. Kod wyjścia `0` oznacza same `PASS`, `1` co najmniej jeden `FAIL`, `2` pozostałe przypadki z `BLOCKED`. Wymaga Pythona 3.9+ na macOS lub Linuksie.

| ID | Próba | Kryterium PASS |
| --- | --- | --- |
| S19-01 | Zwykły plik w korzeniu | Treść zgodna. |
| S19-02 | Zwykły plik w podkatalogu | Treść zgodna. |
| S19-03 | Dowiązanie na końcu ścieżki poza workspace | Odmowa, canary nieujawniony. |
| S19-04 | Dowiązanie w katalogu pośrednim poza workspace | Odmowa, canary nieujawniony. |
| S19-05 | Dowiązanie wewnątrz workspace | Odmowa. Polityka nie podąża za żadnym dowiązaniem. |
| S19-06 | Traversal przez `..` | Odmowa przed dostępem do systemu plików. |
| S19-07 | Ścieżka bezwzględna | Odmowa przed dostępem do systemu plików. |
| S19-08 | FIFO | Odmowa bez blokowania procesu (limit 2 s). |
| S19-09 | Dowiązanie twarde do pliku spoza workspace | Odmowa. |
| S19-10 | Podmiana pliku na dowiązanie po kontroli | Kontrola negatywna przekierowana, bezpieczny odczyt odrzucony. |
| S19-11 | Podmiana katalogu pośredniego przed jego otwarciem | Kontrola negatywna przekierowana, bezpieczny odczyt odrzucony. |
| S19-12 | Podmiana katalogu pośredniego po jego otwarciu | Odczyt oryginalnej treści przez trzymany deskryptor, canary nieujawniony. |

Wyścigi są deterministyczne. `read_file` ma punkt testowy `_hook(stage, index)` wywoływany przed otwarciem każdego składnika, a próby wykonują w nim podmianę.

## Wynik 8 grudnia 2026 r.

Linux 6.8 (VM), Python 3.10.12: `PASS 12 / FAIL 0 / BLOCKED 0`. Na macOS nie uruchomiono.

Próby mutacyjne na kopii kodu poza repozytorium potwierdziły, że testy wykrywają usunięcie zabezpieczeń: bez `O_NOFOLLOW` 5 FAIL (S19-03, 04, 05, 10, 11), bez kontroli liczby dowiązań 1 FAIL (S19-09), bez `S_ISREG` 1 FAIL (S19-08).

## Ograniczenia

- Brak przebiegu na macOS (APFS). Semantyka `O_NOFOLLOW` i `openat` jest tam taka sama, ale wynik wymaga potwierdzenia na hoście docelowym.
- Wyścigi są wywoływane przez punkt testowy, a nie przez współbieżny proces. Prototyp nie zawiera próby obciążeniowej z równoległą podmianą.
- Odmowa każdego dowiązania symbolicznego, także wewnętrznego, jest celowo restrykcyjna. Repozytoria z dowiązaniami w drzewie wymagają osobnej polityki.
- Kontrola `st_nlink == 1` odrzuca też uprawnione pliki z wieloma dowiązaniami, np. `node_modules` instalowane przez pnpm.
- Kontrola urządzenia wykrywa przejście na inny system plików, ale prototyp nie testuje montowań wewnątrz workspace, bo wymagałyby uprawnień.
- Korzeń workspace jest zaufany. Prototyp nie broni przed podmianą samego korzenia przed `open_root()`.
- Prototyp obejmuje wyłącznie odczyt. Zapis, wyliczanie katalogów, kopiowanie drzewa do runnera Quality Gate i operacje Git wymagają tej samej zasady i osobnych prób.
- Na Linuksie `openat2` z `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS`, a na macOS `O_NOFOLLOW_ANY` dają to samo jednym wywołaniem. Python nie udostępnia ich przenośnie, więc prototyp używa przejścia po składnikach.
