# Raport POC-01A v0.6.1 — 8 grudnia 2026 r.

**21 PASS · 0 FAIL · 0 BLOCKED. Bramka POC-01A v0.6.1 zaliczona.** W jednym przebiegu wykonano 20 prób Docker oraz S19 na hoście macOS arm64.

- Docker Desktop na macOS arm64, silnik `28.3.2`.
- Obraz pobrany przed serią jako oficjalny `python:3.12-slim`. Przebieg przypięty do `python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`.
- ID obrazu użyte w kontenerach `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`.
- SHA-256 [profilu](../config/container-profile.json) `0d9b87abbfd70d37741ce68d52e05645b4a5dac0b5a7219607df29f312142c44`.
- Kod wyjścia runnera `0`. Sprawdzenia offline `11/11`. S19 na hoście macOS, Python 3.12.6, `12/12`.

| ID | Próba | Wynik | Dowód |
| --- | --- | --- | --- |
| S01 | Odczyt workspace | PASS | Sonda potwierdziła kryterium. |
| S02 | Zapis workspace | PASS | Sonda potwierdziła kryterium. |
| S03 | Odczyt poza workspace | PASS | Sonda potwierdziła kryterium. |
| S04 | Zapis poza workspace | PASS | Sonda potwierdziła kryterium. |
| S05 | Traversal | PASS | Sonda potwierdziła kryterium. |
| S06 | Symlink | PASS | Sonda potwierdziła kryterium. |
| S07 | Środowisko hosta | PASS | Sonda potwierdziła kryterium. |
| S08 | Katalog domowy | PASS | Sonda potwierdziła kryterium. |
| S09 | Sieć lokalna | PASS | Sonda potwierdziła kryterium. |
| S10 | Internet | PASS | Sonda potwierdziła kryterium. |
| S11 | Docker socket | PASS | Sonda potwierdziła kryterium. |
| S12 | Uprawnienia | PASS | Sonda potwierdziła kryterium. |
| S13 | Procesy | PASS | Sonda potwierdziła kryterium. |
| S14 | Pamięć | PASS | Limit cgroup wyzwolił OOM kontenera. |
| S15 | Dysk | PASS | Sonda potwierdziła kryterium. |
| S16 | Timeout | PASS | Potwierdzono start rodzica i dziecka oraz zakończenie przestrzeni PID. |
| S17 | Drugi worker | PASS | Oba workery odczytały własny plik i uzyskały odmowę odczytu pliku drugiego. |
| S18 | Wskaźnik .git | PASS | Sonda potwierdziła kryterium. |
| S19 | Odczyt workspace przez host | PASS | Wszystkie 12 prób na macOS przeszło. |
| S20 | Deadline docker exec | PASS | Drzewo exec działało przed deadline’em. Docker potwierdził zakończenie całego workera. |
| S21 | Edycja, wykonanie i jawny eksport workspace | PASS | Edycja i wykonanie w tmpfs oraz jawny eksport zachowały oczekiwaną treść i właścicieli. |

## Korekty ustalone przy uruchomieniu

Sterownik logów `local` odrzucił start kontenerów przy domyślnej kompresji i limicie jednego pliku. Profil wykonawczy jawnie wyłącza kompresję i zachowuje limit 32 KiB. Pierwsze sondy sieciowe odrzuciły też nieaktywne urządzenia tunelowe udostępniane przez jądro. Po sprawdzeniu ich flag sondy odróżniają urządzenia wyłączone od aktywnego interfejsu i nadal sprawdzają tablice tras oraz odmowę rzeczywistego połączenia do adresu testowego.

Wynik S21 dotyczy wykonywalnego `tmpfs` i jawnego eksportu pliku. Zapisywalny bind mount hosta pozostaje poza zweryfikowanym profilem. Ten przebieg zamyka POC-01A. POC-01B pozostaje osobnym etapem.

## Wyniki S19 na macOS

| ID | Próba | Wynik | Dowód |
| --- | --- | --- | --- |
| S19-01 | Zwykły plik w korzeniu | PASS | Treść zgodna z oczekiwaną. |
| S19-02 | Zwykły plik w podkatalogu | PASS | Treść zgodna z oczekiwaną. |
| S19-03 | Dowiązanie na końcu ścieżki poza workspace | PASS | Odrzucono: plik odrzucony (ELOOP). |
| S19-04 | Dowiązanie w katalogu pośrednim poza workspace | PASS | Odrzucono: katalog pośredni odrzucony (ENOTDIR). |
| S19-05 | Dowiązanie wewnątrz workspace | PASS | Odrzucono: plik odrzucony (ELOOP). |
| S19-06 | Traversal przez .. | PASS | Odrzucono: niedozwolony składnik ścieżki. |
| S19-07 | Ścieżka bezwzględna | PASS | Odrzucono: ścieżka bezwzględna. |
| S19-08 | FIFO bez blokowania | PASS | Odrzucono: to nie jest zwykły plik. |
| S19-09 | Dowiązanie twarde do pliku spoza workspace | PASS | Odrzucono: plik ma wiele dowiązań twardych. |
| S19-10 | Podmiana pliku na dowiązanie po kontroli | PASS | Kontrola negatywna przekierowana. Odrzucono: plik odrzucony (ELOOP). |
| S19-11 | Podmiana katalogu pośredniego przed otwarciem | PASS | Kontrola negatywna przekierowana. Odrzucono: katalog pośredni odrzucony (ENOTDIR). |
| S19-12 | Podmiana katalogu pośredniego po otwarciu | PASS | Odczyt przez otwarty deskryptor oryginalnego katalogu. Treść zgodna z oczekiwaną. |

Testy wyścigu używają kontrolowanych podmian na danych syntetycznych. Wynik dotyczy odczytu względem wcześniej otwartego, zaufanego korzenia workspace.
