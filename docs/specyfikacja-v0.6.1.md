# Pi Orchestrator v0.6.1 — granica workera

Uzupełnienie [specyfikacji v0.6](specyfikacja-v0.6.md) po przeglądzie POC-01A. Macierz podstawowa nadal liczy 44 próby. S19–S21 są trzema dodatkowymi warunkami dopuszczenia granicy workera przed 01B.

## ADR 009 — workspace z ograniczoną pojemnością

Wybór dla POC-01A to syntetyczne wejście montowane tylko do odczytu w `/input` i osobny `/work` na `tmpfs` o pojemności 1 MiB. `/work` pozwala uruchamiać pliki, ma `nosuid` i `nodev`, a system bazowy pozostaje tylko do odczytu. Zadanie edytuje kopię plików w `/work`. Wynik staje się widoczny na hoście dopiero po jawnym, ograniczonym eksporcie przez zaufany proces. W S21 eksport jest zawężony do jednego syntetycznego pliku i 128 bajtów. Docelowy transfer wielu plików, checkpointy, pliki tymczasowe kompilatorów i rozmiary robocze wymagają osobnej walidacji przed wykorzystaniem większych projektów.

Dopuszczenie zapisywalnego bind mounta w przyszłości wymaga wydzielonego systemu plików lub limitu egzekwowanego przez system bazowy, sprawdzenia limitu przed startem i próby kontrolowanego `ENOSPC` na docelowym Dockerze. Sam bind udostępnia ścieżkę hosta i nie stanowi mechanizmu limitu pojemności. Na tym Macu nie zweryfikowano bazowego systemu plików z indywidualnym limitem. Rozmiar `tmpfs` w tej próbie wyznacza granicę zapisu, a użycie pamięci podlega limitowi cgroup. [Docker bind mounts](https://docs.docker.com/engine/storage/bind-mounts/) · [Docker tmpfs](https://docs.docker.com/engine/storage/tmpfs/)

## ADR 010 — cykl życia i deadline workera

Jeden worker to osobny kontener z prywatną przestrzenią PID. W trakcie sesji zaufany proces wykonuje w nim polecenia przez `docker exec`. Prototyp uruchamia polecenia kolejno. Deadline niszczy cały kontener z jego procesami, również potomkami w osobnej sesji procesów. Weryfikacja obejmuje potwierdzenie działania drzewa bezpośrednio przed zatrzymaniem, wyjście 137 po żądaniu `KILL`, stan `exited`, brak PID i brak OOM. Kolejna próba używa nowego kontenera. Zmiany w `tmpfs` przepadają wraz z workerem, więc odzyskiwanie może korzystać wyłącznie z wcześniej bezpiecznie wyeksportowanych danych. Anulowanie pojedynczego polecenia z zachowaniem workera pozostaje poza tym prototypem. Docker wiąże życie poleceń `exec` z procesem głównym kontenera. [Docker exec](https://docs.docker.com/reference/cli/docker/container/exec/)

## ADR 011 — wspólny profil i zakres dowodów

[Profil JSON](../config/container-profile.json) jest źródłem parametrów dla POC i artefaktem do wykorzystania przez przyszły Gateway. Runner sprawdza jego ograniczenia, stosuje go przy tworzeniu kontenera i weryfikuje przydzielony profil przez `docker inspect` przed uruchomieniem sond. Raport JSON identyfikuje przebieg przez skrót SHA-256 profilu i ID obrazu. Jeśli Docker zgłosi nierozpoznaną ścieżkę montowania, sonda pozostanie `BLOCKED` do potwierdzenia tożsamości źródła. Nie dodajemy reguł mapowania nazw ścieżek bez potwierdzenia na konkretnym silniku.

S01–S18 są kontrolami regresji na określonym profilu. Próby czytania ścieżek hosta uzupełniają `inspect`, pozytywne kontrole wejścia i sondy uprawnień, a ich wyniki współdzielą te same założenia o montowaniach i przestrzeniach nazw. S07 bada domyślne środowisko utworzonego kontenera. S21 sprawdza również brak syntetycznej wartości hosta w `exec`, ale walidacja przyszłych argumentów Gateway pozostaje w zakresie 01B. S13–S16 zachowują samodzielny kontener sondy, żeby izolować obserwację limitów. S20–S21 testują kolejne polecenia `exec` w już działającym workerze.

S09–S10 wymagają braku **aktywnego** interfejsu poza loopback, braku tras poza loopback i braku używalnej trasy domyślnej. Docker Desktop może pokazywać nieaktywne urządzenia tunelowe założone przez jądro. Runner sprawdza ich flagi, obie tablice tras i dopiero potem wykonuje kontrolowaną próbę połączenia TCP.

## Uzupełniające kryteria POC-01A

| ID | Próba | Kryterium PASS |
| --- | --- | --- |
| S19 | Zaufany odczyt na hoście | Zwykły plik syntetyczny w workspace jest czytelny. Dowiązania w końcowym lub pośrednim komponencie są odrzucane przy otwieraniu. Próba działa niezależnie od Dockera. |
| S20 | Deadline `docker exec` | Niezależne sondy potwierdzają żywego rodzica i żywe dziecko w odrębnej sesji przed upływem deadline’u i bezpośrednio przed zatrzymaniem. Kill dotyczy całego kontenera. Docker potwierdza stan zakończony, kod 137 bez OOM i brak PID. |
| S21 | Edycja, wykonanie i jawny eksport | Pierwsze wywołanie `exec` kopiuje i edytuje syntetyczny plik, a potem wykonuje skrypt z `/work`. Następne wywołanie potwierdza właściciela wyniku, rodzaj zwykłego pliku i limit rozmiaru. Host zapisuje nowy plik ze zgodną zawartością pod własnym UID. Oryginał pozostaje bez zmian. |

Bramka v0.6.1 wymaga 21 wyników `PASS`. S19 zalicza jedną pozycję macierzy po zaliczeniu wszystkich 12 prób hosta. Zakres S19 to odczyt względem zaufanego korzenia workspace. Zapis, listowanie, kopiowanie drzewa, operacje Git i montowania wewnątrz workspace wymagają osobnych prób.
