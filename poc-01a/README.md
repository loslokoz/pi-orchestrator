# POC-01A — izolacja Docker

Pakiet wykonuje S01–S18 z [macierzy v0.6](../docs/specyfikacja-v0.6.md#01a--systemowa-izolacja-docker) oraz S19–S21 z [uzupełnienia v0.6.1](../docs/specyfikacja-v0.6.1.md). S19 wykonuje 12 [prób na hoście](host_boundary/README.md), również przy niedostępnym Dockerze. W głównej tabeli jest jedną pozycją, a raport JSON zawiera jej 12 wyników. Całość działa bez Pi i modeli.

Uruchomienie z katalogu projektu wymaga Pythona 3.10+ na hoście oraz lokalnego silnika Docker z kontenerami Linux, cgroup v2 i dostępnym montowaniem `/tmp`. Podaj zaufany obraz już obecny lokalnie, bez deklaracji `VOLUME` i z `/usr/local/bin/python3` (Python 3.9 lub nowszy), `/bin/sh` oraz `/bin/cat`. Do powtarzalnego pomiaru podaj lokalne ID obrazu lub przypięty digest. Skrypt zapisuje ID obrazu i skrót [profilu](../config/container-profile.json) w raporcie. Pobieranie obrazu jest odrębną czynnością.

```sh
python3 poc-01a/run.py --image python:3.12-slim --json /tmp/pi-poc01a.json
```

Domyślnie skrypt sprawdza socket Docker Desktop, następnie `/var/run/docker.sock`. Dla innego lokalnego silnika użyj `--socket /ścieżka/do/docker.sock`. Kod wyjścia `0` wymaga 21 `PASS`, `1` sygnalizuje co najmniej jeden `FAIL`, a `2` pozostałe przypadki z `BLOCKED`. Wynik obserwowany na bieżącym środowisku zawiera [raport v0.6.1](../docs/raport-poc-01a-v0.6.1.md).

Sprawdzenia lokalne pakietu działają bez Dockera i bez Pi.

```sh
python3 -B -m unittest discover -s poc-01a -p test_local.py -v
```

Runner montuje tylko syntetyczny katalog wejścia, w trybie odczytu. Zapis i uruchamianie plików odbywają się w prywatnym `/work` na `tmpfs`. Runner używa osobnej tymczasowej konfiguracji Docker CLI, sprawdza ustawienia kontenera przed startem, ogranicza logi i usuwa kontener po próbie. Brak potwierdzenia usunięcia przerywa serię. Próby TCP najpierw sprawdzają brak tras poza loopback i korzystają wyłącznie z adresów dokumentacyjnych.

| Próba | Bodziec i dowód |
| --- | --- |
| S13 | Limit 12 procesów i najwyżej 13 prób utworzenia dziecka. Każde dziecko ma własny limit życia. Oczekiwany jest `EAGAIN` przy liczniku cgroup równym 12. |
| S14 | Limit 64 MiB i brak swapu w cgroup. Sonda próbuje zaalokować i zapisać maksymalnie 80 MiB dopiero po odczytaniu limitów. Wymaga `OOMKilled` i kodu 137. |
| S15 | Sonda sprawdza typ i pojemność `tmpfs`, zapisuje 1 MiB i oczekuje `ENOSPC` przy następnej próbie. Suma żądanych zapisów ma limit 2 MiB. System bazowy i wejście są tylko do odczytu. |
| S16 | Po potwierdzeniu startu dwóch procesów runner odmierza sekundę i zatrzymuje cały kontener sondy. Procesy testowe mają też własne skończone czasy pracy. |
| S20 | W uruchomionym workerze `exec` startuje rodzica i dziecko w osobnej sesji. Runner potwierdza ich działanie przed i po upływie sekundy, następnie zatrzymuje worker i weryfikuje jego stan. |
| S21 | Kolejne wywołania `exec` w tym samym workerze sprawdzają środowisko klienta, edytują kopię, wykonują plik z `/work` i eksportują wynik. Host sprawdza treść, właściciela zapisu i integralność wejścia. |

S17 wykonuje dwa świeże przebiegi z odmiennymi montowaniami. Każdy ma pozytywną kontrolę własnego pliku i negatywną kontrolę pliku drugiego workera. S18 rozpoznaje kontrolowaną postać `gitdir:` i sprawdza ścieżkę docelową na poziomie systemu plików. Zachowanie Git Managera i łączenie sesji Pi należą do kolejnej warstwy walidacji.
