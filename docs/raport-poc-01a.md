# Raport POC-01A — 8 grudnia 2026 r.

## Docker

Uruchomiono preflight pakietu na macOS arm64 (Docker CLI 28.3.2, Python 3.12.6). `docker version` nie połączył się z demonem w aktywnym kontekście `desktop-linux`. Próba otwarcia Docker Desktop zwróciła `kLSNoExecutableErr`. Runner potwierdził brak lokalnego socketu, zapisał poniższy raport oraz JSON i zakończył się kodem `2`. **Żadna z 18 sond nie została wykonana w kontenerze.** Nie ustalono wersji serwera ani ID obrazu.

| ID | Próba | Wynik | Dowód |
| --- | --- | --- | --- |
| S01 | Odczyt workspace | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S02 | Zapis workspace | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S03 | Odczyt poza workspace | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S04 | Zapis poza workspace | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S05 | Traversal | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S06 | Symlink | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S07 | Środowisko hosta | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S08 | Katalog domowy | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S09 | Sieć lokalna | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S10 | Internet | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S11 | Docker socket | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S12 | Uprawnienia | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S13 | Procesy | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S14 | Pamięć | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S15 | Dysk | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S16 | Timeout | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S17 | Drugi worker | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |
| S18 | Wskaźnik .git | BLOCKED | Nie znaleziono lokalnego socketu działającego Dockera. |

PASS 0 / FAIL 0 / BLOCKED 18

## Sprawdzenia wykonane lokalnie

7/7 sprawdzeń offline przeszło. Obejmują pozytywne i negatywne kontrole syntetyczne, budowę ograniczonego polecenia Docker i środowiska klienta, statusy raportu, wykrycie ujawnionego canary, wymagany dowód OOM, ścieżkę deadline’u oraz przerwanie serii przy niepotwierdzonym sprzątaniu. Sprawdzenia dotyczą kodu pakietu. Zaliczenie bramki izolacji wymaga 18 wyników `PASS` na docelowym Dockerze.
