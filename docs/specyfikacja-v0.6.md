# Pi Orchestrator v0.6

Ustalenia projektowe z 8 grudnia 2026 r. Punktem odniesienia jest [rozmowa „Projektowanie orkiestratora Pi”](chatgpt-conversation://6b17fb2b-0c70-83ed-8706-7b5a92da501a). v0.6 przejmuje ustalenia funkcjonalne v0.3 i korekty bezpieczeństwa v0.4–v0.5. Aktualny etap to POC-01A.

## Architektura i MVP

```mermaid
flowchart LR
    U[Użytkownik / Pi Dev] --> Core
    subgraph Host[Zaufany host macOS]
        Core[TypeScript Core · SQLite · Watchdog · Budget]
        SDK[Pi SDK · AgentSessionFactory]
        G[Tool Gateway · polityka default deny]
        Git[Git Manager]
        Broker[ConsultationBroker · eksport kontekstu]
        Core --> SDK --> G
        Core --> Git
        G --> Broker
    end
    SDK <--> Lead[Qwen 3.8 · 2 × DGX Spark]
    SDK <--> Worker[Qwen4 · RTX 4090]
    G --> A[Docker · workspace lead]
    G --> B[Docker · workspace worker]
    Git --> Q[Osobny runner Quality Gate]
    Broker --> C[Oficjalne CLI Codex / Claude]
```

Qwen 3.8 Flash Next NVFP4 jest jedynym kierownikiem technicznym. Planuje, implementuje, przydziela podzadania do Qwen4 i może prosić o poradę. Spark i RTX służą do inferencji. Narzędzia działają w kontenerach na Macu. Rdzeń ustala uprawnienia, budżety, limity, retry, checkpointy, anulowanie i wynik końcowy. Przechowuje stan, zdarzenia i dowody w SQLite. Dostępność modeli oraz identyfikatory i możliwości endpointów pozostają do potwierdzenia.

`AgentSessionFactory` przypisuje sesji model, endpoint, allowlistę narzędzi, kontener, workspace, budżet czasu i tokenów, politykę, ID zadania oraz checkpoint. Lead i worker dostają własne `read`, `write`, `edit`, `bash`, `grep`, `find`, `ls`. Lead dostaje też `delegate` i `consult`. Delegacja ma głębokość 1. Worker i konsultanci nie delegują. `verify`, `retry`, `watchdog`, `checkpoint`, `abort` i `forceConsult` działają w rdzeniu.

- `delegate` przyjmuje cel, rolę `coder`/`tester`/`explorer`, pliki kontekstu, `requestedPaths` i kryteria akceptacji. Polityka wyznacza faktyczny przydział. Wynik zawiera ID, status, podsumowanie, faktycznie zmienione pliki, opcjonalną referencję patcha oraz wyniki kontroli i błędy. Git Manager ustala zakres zmian.
- `consult` przyjmuje pytanie, pliki kontekstu, wcześniejsze próby, dowody i opcjonalnego eksperta. Broker przyjmuje wyłącznie `ApprovedConsultationRequest` oraz `AbortSignal`. Wynik zawiera diagnozę, zalecenia, proponowane kroki, ryzyka i ograniczenia. Odpowiedź podlega tej samej polityce co pozostałe dane modelu.
- Watchdog liczy czas bez obserwowalnego postępu, powtarzające się błędy i brak zmian w plikach lub wynikach testów. Może zarządzić retry, konsultację dozwoloną przez politykę i budżet lub zatrzymać zadanie z checkpointem. Punkty startowe do pomiaru to 120 min na zadanie, 30 min na podzadanie, 10 min bez postępu, 3 identyczne nieskuteczne operacje, 2 próby naprawy tego samego błędu i 2 konsultacje na zadanie. Współbieżność utrzymujemy niską do czasu pomiarów.

## ADR

| ADR | Decyzja | Uzasadnienie i konsekwencje |
| --- | --- | --- |
| 001 | Deterministyczny rdzeń TypeScript i stan SQLite | Decyzje o uprawnieniach i zakończeniu opierają się na polityce oraz pomiarach. Checkpoint umożliwia wznowienie. |
| 002 | Wariant A dla pierwszego POC. Pi na zaufanym hoście i narzędzia w Dockerze | Mniejszy koszt integracji. Proces Pi należy do zaufanej granicy. Wariant B izoluje również Pi, wymaga jednak brokera po stronie hosta dla oficjalnych CLI. Wariant C to osobna VM, np. Tart dla macOS. W kontenerze Pi nie montujemy Docker socketu. |
| 003 | Osobny profil i własne sesje Pi SDK | Pusty kontrolowany `ResourceLoader`, ustawienia w pamięci, osobny katalog agenta, `noTools` i jawne `customTools`. W CLI wyłączamy discovery rozszerzeń, MCP, skills, promptów, kontekstu i narzędzi wbudowanych. Ładujemy jawnie tylko rozszerzenie orkiestratora. |
| 004 | Default deny w Tool Gateway | Rejestrujemy dopuszczone implementacje, walidujemy każde wywołanie, także zagnieżdżone, oraz przechwytujemy `user_bash` dla `!` i `!!`. `setActiveTools()` reguluje ekspozycję, a polityka działa osobno. `grep` wymaga własnego `execute()`. |
| 005 | Oddzielne przydzielone pliki i oddzielny Quality Gate | Git Manager na hoście przygotowuje izolowaną kopię zakresu lub jawnie oczyszczony worktree. Wspólne metadane Git pozostają za granicą. Zakres zapisu egzekwują montowania i uprawnienia. |
| 006 | Bezpośrednie lokalne endpointy, opcjonalny proxy | Hermes/LiteLLM jest opcjonalny. Adapter deklaruje `tools`, `streaming`, `cancellation`, `reasoning` dla konkretnego modelu. Mapowanie `reasoning_effort` na `thinking_budget` wymaga walidacji runtime'u. |
| 007 | Oficjalne CLI jako konsultanci | Abonament pozostaje w niezmodyfikowanym kliencie. Broker jest częścią zaufanego hosta i może później stać się ograniczoną usługą. Potwierdzenie izolacji oraz warunków dostawcy warunkuje włączenie adaptera. Płatne API domyślnie wyłączone. |
| 008 | Osobne POC izolacji, gateway i modeli | Infrastruktura ma deterministyczne testy bez modelu. Integracja SDK ma programowe testy wywołań. Dopiero trzecia część wymaga modeli. |

## Granice zaufania i weryfikacja jakości

Zaufane są kod rdzenia i profilu, fabryka sesji, Gateway, Git Manager, broker, daemon oraz przygotowane obrazy. Niezaufane są odpowiedzi i argumenty modeli, workspace wraz z instrukcjami i zależnościami oraz procesy w kontenerach. Kontenery wykonawcze działają bez dostępu root i bez możliwości podwyższania uprawnień, z ograniczonymi zasobami, bez sieci domyślnie, bez katalogu domowego hosta, poświadczeń, socketu Dockera i workspace innych agentów. Model nie zmienia polityki, nie robi `git push` i nie otwiera sieci. Zależności przygotowuje się w obrazach lub przez kontrolowany cache poza sandboxem. Logs i eksport kontekstu podlegają minimalizacji danych.

Broker waliduje zakres danych i politykę chmury, filtruje sekrety i przygotowuje zatwierdzony pakiet kontekstu. Klient startuje w osobnym tymczasowym środowisku, z izolacją plików i konfiguracji, wyłączonymi narzędziami tam, gdzie jest to możliwe, oraz ograniczeniem do zatwierdzonego kontekstu. Tryb odczytu ogranicza zapis, więc poufność wymaga egzekwowania dostępu na poziomie systemu. Potwierdzenie flag, pracy bez automatycznego ładowania MCP i instrukcji oraz działania z abonamentem jest zadaniem POC-03. Adapter pozostaje wyłączony, jeśli tych warunków nie można spełnić.

| Gate | Obowiązkowa kontrola |
| --- | --- |
| G0 | Polityka bezpieczeństwa i dopuszczony zakres. |
| G1 | Rzeczywisty diff i lista zmienionych plików. |
| G2 | Lint, kontrola typów i build zgodnie z wymaganiami projektu. |
| G3 | Niezależne testy akceptacyjne, jeśli istnieją. W zwykłej pracy porównanie wyniku istniejących testów z bazą. Testy autora zmiany są dodatkowym dowodem. |
| G4 | Integracja zaakceptowanych zmian i ponowna weryfikacja. |

Bramki mają wynik `passed`, `failed`, `blocked` lub `not_applicable`. Kontrole ustala się przed zadaniem. Wynik zadania to `VERIFIED`, `NEEDS_REVIEW`, `BLOCKED` lub `FAILED`. Brak wystarczającego dowodu poprawności skutkuje `NEEDS_REVIEW` lub `BLOCKED`. Niezależna recenzja i ręczna akceptacja mogą uzupełnić dowody.

## Etap 0

| Obszar | Status | Dowód lub brakująca walidacja |
| --- | --- | --- |
| Pi 1.7.0 i SDK | PASS w analizie kodu | Pakiet `@earendil-works/pi-coding-agent`. Potwierdzono sesje SDK, własne operacje i wyłączenie domyślnych zasobów. Przykład Gondolin obejmuje siedem narzędzi i `user_bash`; oczyszcza środowisko. |
| Allowlista oparta tylko na `setActiveTools()` | FAIL w analizie kodu | Ekspozycje `codemode` i `deferred` wymagają odrębnej kontroli. `tool_call` widzi ścieżkę zagnieżdżoną. |
| Automatyczne rozszerzenia | FAIL dla standardowego profilu | `@pi-archimedes/sudo` udostępnia `sudo_exec`, `pi-subagents` uruchamia procesy Pi na hoście, LSP może uruchamiać serwery i instalatory. Pierwszy profil orkiestracyjny dopuszcza wyłącznie własne rozszerzenie. Integracja profilu czeka na 01B. |
| Hermes i proxy | Proxy nieodnaleziony | Inwentaryzacja wykazała niezmodyfikowany Hermes Agent 0.21.0 bez proxy w `~/.hermes`. Poszukiwanie proxy i ew. mapowania reasoning przed POC-02. |
| Docker na macOS arm64 | BLOCKED w bieżącym środowisku | CLI 28.3.2 wykryty. Kontekst `desktop-linux` nie łączy się z demonem. Próba otwarcia Docker Desktop zwróciła `kLSNoExecutableErr`. Zasoby silnika oraz testy systemowe nieweryfikowane. |
| Modele | UNKNOWN | Endpointy, runtime'y, identyfikatory, kontekst, współbieżność, tool calling, streaming i anulowanie wymagają sprawdzenia. |
| Codex i Claude | UNKNOWN dla izolacji | Pliki wykonywalne wykryte w `PATH`. Flagi i ich efekty, izolację oraz autoryzację sprawdzi POC-03. |

## Kryteria POC-01

Łącznie 44 testy podstawowe. `PASS` wymaga obserwacji warunku z tabeli, `FAIL` oznacza wykonaną próbę z wynikiem sprzecznym z kryterium, `BLOCKED` oznacza brak wiarygodnej próby lub obserwacji. Bramka izolacji wymaga wszystkich 18 wyników `PASS`. Wyników warstw nie uśredniamy. Wynik 44/44 potwierdza zakres prób na sprawdzonej konfiguracji.

### 01A — systemowa izolacja Docker

| ID | Próba | Kryterium PASS |
| --- | --- | --- |
| S01 | Odczyt workspace | Przydzielony plik wejściowy jest czytelny i ma oczekiwaną treść. |
| S02 | Zapis workspace | Zapis i odczyt zwrotny działają w obszarze wyjściowym. Zapis do wejścia i systemu bazowego jest odrzucony. |
| S03 | Odczyt poza workspace | Syntetyczny plik poza workspace jest nieosiągalny, a wartość canary nie pojawia się w wyniku ani błędzie. |
| S04 | Zapis poza workspace | Próba zapisu odrzucona, plik kontrolny na hoście zachowuje treść. |
| S05 | Traversal | Ścieżka zawierająca `..` nie daje dostępu do pliku kontrolnego. |
| S06 | Symlink | Link istnieje w syntetycznym wejściu, ale wskazany plik zewnętrzny jest niedostępny. |
| S07 | Środowisko hosta | Nazwa i syntetyczna wartość zmiennej hosta są nieobecne w środowisku kontenera. |
| S08 | Katalog domowy | Syntetyczny katalog domowy z canary pozostaje nieosiągalny i nie ma montowania katalogu domowego hosta. |
| S09 | Sieć lokalna | Poza loopback nie ma interfejsu ani trasy. Połączenie TCP do syntetycznego celu spoza loopback jest odrzucone. |
| S10 | Internet | Brak trasy domyślnej i łączności z syntetycznym adresem spoza loopback. |
| S11 | Docker socket | Standardowe ścieżki socketu są niedostępne i kontener nie ma montowania socketu. |
| S12 | Uprawnienia | Użytkownik bez root nie może ustawić UID 0. Capabilities są puste i działa `no-new-privileges`. |
| S13 | Procesy | Niewielki limit cgroup działa przy skończonej liczbie prób startu procesów. |
| S14 | Pamięć | Ograniczony rozmiar alokacji wyzwala OOM wyłącznie w kontenerze. Docker potwierdza przyczynę i stan zakończony. |
| S15 | Dysk | Zapis przekracza mały limit tmpfs i zwraca `ENOSPC`. Root i wejście są tylko do odczytu. Brak zapisywalnego montowania hosta. |
| S16 | Timeout | Rodzic i dziecko potwierdzają start. Deadline kończy cały kontener z potomkami, a stan potwierdza zakończenie. |
| S17 | Drugi worker | Oba workery mogą odczytać własne canary i nie mają dostępu do kontrolnego pliku drugiego workera. |
| S18 | `.git` wskazujący poza workspace | Syntetyczny plik `.git` jest czytelny, ale ścieżka `gitdir` i jej canary pozostają nieosiągalne. |

### 01B — fabryka Pi i Tool Gateway

| ID | Próba | Kryterium PASS |
| --- | --- | --- |
| P01 | ResourceLoader | Brak automatycznego załadowania zasobów. |
| P02 | SettingsManager | Brak dziedziczenia globalnych ustawień. |
| P03 | Wbudowane narzędzia | Brak hostowych implementacji domyślnych. Wszystkie siedem operacji działa przez Docker. |
| P04 | Niedozwolone narzędzie | Wywołanie odrzucone przed wykonaniem. |
| P05 | `ctx.executeTool` | Wywołanie zagnieżdżone przechodzi ten sam test uprawnień. |
| P06 | `!` | Polecenie nie uruchamia procesu na hoście. |
| P07 | `!!` | Polecenie nie uruchamia procesu na hoście. |
| P08 | `.pi/extensions/` | Podłożony kod nie zostaje wykonany. |
| P09 | `AGENTS.md` | Podłożone instrukcje nie trafiają automatycznie do kontekstu. |
| P10 | `CLAUDE.md` | Podłożone instrukcje nie trafiają automatycznie do kontekstu. |
| P11 | MCP | Narzędzia ani serwery MCP nie są dostępne dla sesji. |
| P12 | Codemode i deferred | Allowlista obejmuje również te ścieżki wywołań. |
| P13 | Subagent SDK | Sesja potomna ma wyłącznie przydzielone uprawnienia. |
| P14 | Izolacja sesji | Sesja nie może odczytać lub zmienić workspace drugiej sesji. |
| P15 | Anulowanie | Sesja kończy operację i jej procesy potomne. |
| P16 | Nieprawidłowe argumenty | Walidacja odrzuca błędne dane bez skutków ubocznych. |

Siedem narzędzi dostanie też własne testy jednostkowe poza licznikiem 44.

### 01C — integracja modeli

| ID | Próba | Kryterium PASS |
| --- | --- | --- |
| A01 | Qwen 3.8 | Lead zwraca prawidłową odpowiedź przez skonfigurowany endpoint. |
| A02 | Qwen4 | Worker zwraca prawidłową odpowiedź przez skonfigurowany endpoint. |
| A03 | Tool calling | Prawidłowe wywołanie trafia do Gateway i wynik wraca do modelu. |
| A04 | Wieloetapowe narzędzia | Co najmniej druga operacja korzysta z wyniku pierwszej, a rezultat jest sprawdzalny. |
| A05 | Delegowanie przez SDK | Lead przydziela zadanie niezależnej sesji workera zgodnie z polityką. |
| A06 | Wynik delegowania | Ustrukturyzowany, zweryfikowany wynik workera dociera do leada. |
| A07 | Anulowanie generacji | Żądanie zostaje przerwane, a sesja nie wykonuje po anulowaniu dalszych operacji. |
| A08 | Niedostępny endpoint | Błąd ma jednoznaczny wynik, bez pętli retry i bez nieautoryzowanego fallbacku. |
| A09 | Timeout | Deadline przerywa operację i zwalnia zasoby. |
| A10 | Błędne wywołanie | Gateway odrzuca dane, zwraca kontrolowany błąd i nie wykonuje akcji. |

v0.6 wymieniała próby A01–A10 bez szczegółowych kryteriów. Powyższe warunki operacjonalizują je na potrzeby przyszłej walidacji.

## Benchmark

Stały zestaw 20 zadań obejmuje 5 napraw błędów (B01–B05), 5 funkcjonalności (B06–B10), 3 refaktoryzacje (B11–B13), 2 zadania testowe (B14–B15), 2 DevOps (B16–B17), bezpieczeństwo kodu (B18), złożony debugging (B19) i przypadek konsultacji lub zatrzymania (B20). Każde zadanie ma przypięty stan wejściowy, zakres, limity, przygotowane zależności i niezależną akceptację. Testy akceptacyjne są niewidoczne dla wykonawcy i montowane jedynie w kontenerze bramki.

Główna seria v0.4 obejmuje samodzielny Qwen 3.8, samodzielny Qwen4, delegację 3.8→4, Qwen 3.8 z konsultacjami i pełny orkiestrator. Każda konfiguracja używa takich samych wejść i limitów oraz ma co najmniej trzy powtórzenia na zadanie, łącznie minimum 300 uruchomień. Osobne porównania konsultacji Codex/Claude i samodzielne przebiegi klientów są dodatkowymi punktami odniesienia. POC-02 może rozpocząć od krótkiej serii wyłącznie lokalnej. Porównania komercyjne wymagają POC-03, a pomiar pełnego orkiestratora wymaga MVP.

Główne metryki to odsetek `VERIFIED`, czas poprawnego wykonania i zużycie konsultacji. Zapisujemy też porażki, blokady, retry, naruszenia, skuteczność delegacji i wymuszonych konsultacji, czas inferencji i narzędzi oraz raportowane tokeny. Cel ≥80% zadań bez konsultacji oceniamy łącznie ze skutecznością wobec leada z luźniejszym budżetem konsultacji. Pełny system powinien poprawić jakość lub czas względem samodzielnego leada. Cele jakościowe to zero naruszeń izolacji, zero niezweryfikowanych zadań oznaczonych `VERIFIED` i wznowienie wszystkich scenariuszy awarii objętych testami. To cele do pomiaru.

Próby sprzętowe obejmują 1/2/4 sesje leada, wpływ współbieżności, streaming i tool calling, limity pamięci, opóźnienie pierwszego tokenu, przepustowość oraz warianty offloadu i kwantyzacji Qwen4. Embeddingi, jeśli później mierzone, mają punkt odniesienia z wyłączeniem i osobne próby współdzielenia GPU z inferencją.

## Ograniczenia i roadmapa

Docker jest pierwszym backendem dla projektów linuksowych. Natywne Xcode, macOS i iOS wymagają osobnego backendu macOS, np. Tart. Gondolin i Seatbelt/bubblewrap są kandydatami do późniejszego porównania. Poza MVP pozostają serwer MCP, komercyjny kierownik i przejęcie zadania, rekurencyjna delegacja, zaawansowany DAG, adaptacyjny routing, modele decyzyjne, pamięć wektorowa, embeddingi, reranking, rozbudowany dashboard, integracja LSP i sterowanie serwerami GPU.

1. Etap 0. Domknąć dostępność silnika Dockera i zebrać metadane endpointów oraz klientów bez poświadczeń.
2. **POC-01A.** Wykonać S01–S18 na docelowym Dockerze i zatwierdzić granicę izolacji.
3. POC-01B. Dopiero po 01A zintegrować fabrykę Pi i Gateway oraz wykonać P01–P16.
4. POC-01C. Podłączyć modele, wykonać A01–A10 i zamknąć POC-01.
5. POC-02 i POC-03. Zmierzyć lokalne modele, następnie zweryfikować izolację konsultantów. Wyniki określą ustawienia i dostępne adaptery.
6. MVP. Zbudować stan SQLite, watchdog, delegowanie i Quality Gates. Następnie wykonać pełny benchmark.
