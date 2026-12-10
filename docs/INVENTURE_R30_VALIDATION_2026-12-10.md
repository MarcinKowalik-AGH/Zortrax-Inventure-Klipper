# R30 — walidacja 2026-12-10

## Wynik i identyfikacja wersji

Poprawiona wersja przeszła pełny zestaw bieżących testów `tests/test_*.py`, walidację zbudowanego środowiska R30 dla dwóch konfiguracji, testy interfejsu Fluidd oraz kompilację i emulację właściwego obrazu ARM. Odtworzono i poprawiono błędy instalatora, obsługi awarii odczytu pliku wydruku oraz rozpoczęcia rozliczania kasety przy niesprawnym zapisie na dysk. Wynik dotyczy zakresu opisanego poniżej; nie jest deklaracją, że każda możliwa usterka całego systemu została wykluczona.

**W tej sesji nie wdrażano aktualizacji na Orange Pi użytkownika, nie otwierano połączenia z jego MCU, nie wgrywano firmware i nie wykonywano ruchów ani wydruku na fizycznej drukarce.** Raporty R30 i ARM zapisują ten zakres wprost jako `deployed: false`, `physical_hardware: false` oraz, dla ARM, `serial_opened: false` i `firmware_flashed: false`.

| Element | Identyfikacja |
| --- | --- |
| Data walidacji | 10 grudnia 2026 |
| Commit bazowy | `4ebaace64f34d2d6891a0866083d19acedd28136` |
| Gałąź publikacji poprawki | `fix/inventure-full-validation-20261210` |
| Tożsamość opublikowanego wydania | Pełny SHA commitu tej gałęzi; należy zapisać go przy pobraniu. Nie zakłada się istnienia tagu wydania. |
| SHA-256 manifestu źródeł podczas końcowej walidacji R30 | `95ae2c1bebad9f6e8401957df395bc6b5cc9672d09f9c369993ff7bfc740c2c5` |
| SHA-256 manifestu zbudowanego środowiska R30 | `a87accbf2145ca970b326674f5982316b94f9c2f308460cb7b21afbbdbcc2c74` |
| Rodzina zgodnego MCU | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR` |

Pole `source_sha` w raportach z uruchomienia wskazuje **commit bazowy**, ponieważ testowano poprawki w drzewie roboczym przed utworzeniem commitu publikacji. Nie należy traktować tego pola jako SHA poprawionej wersji. Badany stan implementacji identyfikują również lista zmian i manifesty zawierające hasze poszczególnych plików. Ostateczny commit publikacji identyfikuje poprawkę wraz z dokumentacją i zapisanymi dowodami.

Dowody: [raport końcowy R30](validation/r30-20261210/final-r30/report.json), [manifest źródeł](validation/r30-20261210/final-r30/source-files.json), [manifest środowiska](validation/r30-20261210/final-r30/runtime-files.json), [raport ARM](validation/r30-20261210/R30_ARM_VALIDATION.json). Integralność dołączonych logów i raportów opisuje [indeks dowodów z SHA-256](validation/r30-20261210/EVIDENCE.json).

## Odtworzone błędy i poprawki

### 1. Przygotowanie instalacji mogło zmienić aktywną konfigurację

Przy absolutnym odwołaniu `[include /…/plik.cfg]` instalator prawidłowo tworzył początkową kopię, lecz następnie nadpisywał jej plik główny tekstem przywracającym odwołanie do aktywnego katalogu. Migracja limitów trafiała wówczas do oryginalnego pliku także bez `--apply`. Na kopii testowej odtworzono zmianę `max_velocity` z 30 do 60 i późniejszy wyjątek dotyczący ścieżki spoza katalogu przygotowania.

Teraz wszystkie proponowane pliki przechodzą wspólnie przez mechanizm kopiowania i normalizacji odwołań. Drzewo przygotowanej konfiguracji jest odczytywane przed migracją. Test porównuje bajty aktywnych plików przed i po wywołaniu publicznego instalatora bez `--apply`.

### 2. Konfiguracja w podkatalogu zatrzymywała aktualizację

Właściciel konfiguracji ruchu zapisany jako `machine/motion.cfg` powodował `ValueError: Invalid name`. Przyczyną było użycie `Path.with_name()` do ścieżki zawierającej podkatalog. Docelową ścieżkę buduje teraz katalog konfiguracji i ścieżka względna. Test sprawdza poprawną migrację przy zachowaniu własnej wartości `max_accel`.

### 3. Własne ustawienia usług mogły blokować aktualizację

Istniejące pliki usług, mesha i ustawień operatora były porównywane z ponownie wygenerowanymi domyślnymi plikami. Prowadziło to do odmowy `Existing trial config differs` także dla poprawnej własnej konfiguracji. Instalator zachowuje teraz aktywną treść tych plików, komentarze, zakończenia wierszy CRLF i blok `SAVE_CONFIG`. Nie dodaje też drugi raz pliku już włączonego przez absolutne lub pośrednie odwołanie. Przygotowana konfiguracja nadal podlega pełnej walidacji przed aktywacją.

Siedem nowych testów obejmuje te przypadki, udaną aktywację i wycofanie zmian po wymuszonym błędzie startu. Test wycofania sprawdza odtworzenie poprzednich bajtów konfiguracji i jednostki usługi oraz usunięcie nowo dodanych plików G-code. Testy korzystają z właściwego parsera przypiętego Klippera i mechanizmu transakcji instalatora; połączenie z MCU oraz usługi systemowe są modelowane.

Dowody przed poprawką: [trzy odtworzone niepowodzenia instalatora](validation/r30-20261210/baseline/upgrade-preservation-before.log). Dowody po poprawce: [7/7 testów zachowania konfiguracji](validation/r30-20261210/upgrade-preservation-after.log), [końcowe 7/7](validation/r30-20261210/full-unittest/test_r30_upgrade_preservation.final.log). Implementacja: [instalator](../trial/install.py) i [testy aktualizacji](../tests/test_r30_upgrade_preservation.py).

### 4. Awaria obsługi pliku wydruku nie zawsze kończyła zadanie jako błąd

Wstrzyknięte błędy odczytu, zmiany pozycji w pliku i nieoczekiwany wyjątek podczas przetwarzania linii ujawniły niespójny stan `virtual_sdcard`. Zależnie od miejsca awarii pozostawało `paused`, `printing` albo `standby`; w przypadkach po rozpoczęciu grzania cel T0 nadal wynosił 210°C w symulacji.

Nowa poprawka kieruje te ścieżki przez wspólną obsługę błędu: zwalnia właściciela wykonania SD, wykonuje skonfigurowane `on_error_gcode`, zapisuje stan `error` i przekazuje zdarzenie do istniejącego mechanizmu kończenia zadania R30. Zachowanie tożsamości wybranego pliku umożliwia anulowanie również przy awarii przed znacznikiem `PRINT_START`. Zwykłe `M24` nie wznawia uszkodzonej sesji; wymagany jest ponowny wybór pliku.

Dodano **osiem scenariuszy**: cztery miejsca awarii dla T0 z zewnętrzną szpulą oraz dla T1 z kasetą i meshem. Sprawdzają stan błędu, wyłączenie celów grzania i wentylatora wydruku, zamknięcie rozliczania kasety, zwolnienie współdzielonego ekstrudera i transformacji mesha, działanie `CANCEL_PRINT` oraz zakończenie kolejnego, ponownie wybranego zadania. Są częścią głównego odtworzenia wydruku, a nie osobnym dodatkowym etapem instalatora.

Dowody przed poprawką: [wyjątek przetwarzania linii](validation/r30-20261210/baseline/regression-sd_dispatch_error.log), [odczyt](validation/r30-20261210/baseline/regression-sd_read_error.log), [początkowe ustawienie pozycji](validation/r30-20261210/baseline/regression-sd_initial_seek_error.log), [ponowne ustawienie pozycji](validation/r30-20261210/baseline/regression-sd_cursor_seek_error.log). Wszystkie osiem przypadków po poprawce znajduje się w [końcowym logu świeżej konfiguracji](validation/r30-20261210/final-r30/fresh/offline-validation.log) i zostało powtórzone dla [konfiguracji z odtworzoną kalibracją](validation/r30-20261210/final-r30/restored/offline-validation.log). Implementacja: [poprawka SD](../trial/sd-error-cleanup.patch), [obsługa startu wydruku](../trial/inventure_print_start.py), [scenariusze wydruku](../trial/replay.py).

### 5. Rozliczanie kasety rozpoczynało się mimo niezapisanego znacznika

Przy wymuszonym błędzie zapisu dziennika na dysk kod rozpoczynał segment zużycia filamentu bez trwałego znacznika otwartego zadania. Po utracie procesu mogłoby zabraknąć informacji potrzebnej do prawidłowego rozpoznania przerwanego rozliczenia.

Teraz rozpoczęcie segmentu wymaga udanego zapisu. Niepowodzenie powoduje odmowę, pozostawia segment nieuruchomiony i cofa stan otwarcia w pamięci. Testy obejmują obie kasety T0/T1, zachowanie poprzedniego dziennika przy wstrzykniętym błędzie, brak dodatkowego zapisu RFID oraz udaną ponowną próbę po przywróceniu zapisu. Jeśli rzeczywisty błąd wystąpi dopiero po atomowym zastąpieniu pliku, otwarty znacznik pozostaje konserwatywnym sygnałem przerwania do późniejszego rozliczenia.

Dowody: [niepowodzenie przed poprawką](validation/r30-20261210/filament/before.log), [T0/T1 po poprawce](validation/r30-20261210/filament/after.log), [powtórzenie w końcowym środowisku](validation/r30-20261210/final-r30/fresh/offline-validation.log). Implementacja: [RFID i dziennik kaset](../trial/inventure_cartridge_rfid.py), [scenariusze materiałowe](../trial/replay_spool.py).

### 6. Historyczny test Z zależał od kolejności importów

Uruchamianie modułów testowych w osobnych procesach ujawniło brak ścieżki do przypiętej zależności `inventure_fans_core` w pomocniczym loaderze historycznego R20. Poprawiono wyłącznie przygotowanie tego testu. Użyty plik pomocniczy ma taki sam SHA-256 jak odpowiednik w zainstalowanym środowisku. Nie zmieniano implementacji ruchu Z.

Dowody: [pierwszy wynik modułu](validation/r30-20261210/full-unittest/test_orange_pi_native_z.log), [53/53 po poprawce loadera](validation/r30-20261210/full-unittest/test_orange_pi_native_z.final.log), [opis rozstrzygnięcia](validation/r30-20261210/full-unittest/summary.json). Zmieniony plik: [test historycznego Z](../tests/test_orange_pi_native_z.py).

## Zakres i wyniki testów

Liczby w tabeli opisują **odrębne warstwy weryfikacji**. Nie sumuje się ich do jednej liczby „wszystkich testów”: istnieją powtórzenia na dwóch konfiguracjach, testy historyczne częściowo nakładają się na publiczny zestaw, a przypadek prywatnego OEM odpowiada jednemu pominięciu w publicznym przebiegu.

| Warstwa | Wynik | Zakres i dowód |
| --- | --- | --- |
| Bieżące `tests/test_*.py` | **86/86 modułów, 1111/1111 testów PASS; 0 pominięć, błędów i niepowodzeń** | Każdy moduł w osobnym procesie, maksymalnie cztery równolegle. [Raport](validation/r30-20261210/full-unittest/summary.json) |
| Zbudowany host R30 | **9/9 etapów dla `fresh` i 9/9 dla `restored`** | Produkcyjny bootstrap, nakładki i przygotowanie konfiguracji; wejściowe pliki pozostały niezmienione. [Raport](validation/r30-20261210/final-r30/report.json) |
| Home i wspólne menu | **800 przypadków Home, 184 poprawne odmowy, 24 uruchomienia wspólnych usług w 12 parach OLED/Fluidd** | Host z modułem XY R30, symulowane interfejsy MCU; brak połączenia z drukarką. [Log](validation/r30-20261210/baseline/r30-home.log) |
| Przeglądarka z dystrybucyjnym Fluidd | **PASS** | Skompilowany interfejs, cztery raportowane grupy kontroli z modelowanym Moonrakerem. [Log](validation/r30-20261210/final-r30/fluidd-browser.log), [manifest](validation/r30-20261210/final-r30/fluidd-files.json) |
| Fluidd zbudowany ze źródeł | **7 plików, 67/67 testów PASS; kontrola typów i build PASS** | Przypięty upstream `b2edab5bc690f5265a5aa1e56ae3f67669053fd4` z nakładkami Inventure; wykonano `vue-tsc --build --noEmit` i produkcyjny build Vite. [Log](validation/r30-20261210/fluidd-source-build.log) |
| Publiczny historyczny zestaw | **591 PASS, 1 udokumentowane pominięcie z 592 przypadków** | Publiczny zestaw nie zawiera prywatnego oryginalnego obrazu OEM. [Podsumowanie](validation/r30-20261210/legacy/SUMMARY.json) |
| Prywatna referencja materiałów OEM | **PASS: 26/26 rekordów** | Osobno wykonano porównanie odpowiadające powyższemu pominięciu. Do repozytorium nie dodano prywatnego obrazu ani tabeli materiałów OEM. [Wynik porównania](validation/r30-20261210/legacy/oem-materials-reference.json) |
| Historyczny zestaw akceptacyjny offline | **28/28 PASS** | Jest to nazwa zestawu testów programowych; nie oznacza nowej akceptacji fizycznej. [Raport](validation/r30-20261210/legacy/VALIDATION_REPRODUCIBLE_RC7.json) |
| Zachowane `tests/regression` | **35/35 PASS** | Korzystają z adaptera publicznego zestawu i częściowo pokrywają te same zachowania. [Log](validation/r30-20261210/legacy/root-regressions.log) |
| Historyczne programy C | **11 PASS** | Natywne programy sprawdzające protokół i modelowane rejestry, raportowane osobno od Python. [Podsumowanie](validation/r30-20261210/legacy/SUMMARY.json) |
| Bieżące sterowanie MCU w C | **11/11 programów PASS** | Produkcyjny kod z modelowanymi rejestrami: grzanie, silniki, kasety, krańcówki, właściciele wyjść, RGB i Power LED. [Log i raport](validation/r30-20261210/baseline/mcu-registers.log) |
| Pamięć kalibracji i przerwanie zapisu | **76 + 1092 scenariusze PASS** | Modele przerwanych zapisów dziennika i banków fabrycznych, zachowanie liczników i innych rekordów. [Log](validation/r30-20261210/baseline/nozzle-bank-registers.log) |
| Dziennik bootloadera i start UART | **109 + 93 asercje PASS** | Dwa dodatkowe programy C sprawdzające kod dziennika i inicjalizacji portu. [Log](validation/r30-20261210/baseline/mcu-extra-registers.log) |
| Pełny obraz ARM R30 | **Kompilacja, linkowanie, emulacja i zgodność IVB PASS** | GCC Arm 14.2.1; szczegóły w następnej sekcji. [Raport](validation/r30-20261210/R30_ARM_VALIDATION.json) |

Pierwszy pełny przebieg bieżących testów zakończył się jednym błędem loadera opisanego wyżej. Zachowano jego log i [pierwotne podsumowanie](validation/r30-20261210/full-unittest/initial-summary.json). Po poprawce ponownie wykonano cały moduł Z oraz trzy moduły instalatora. Wynik końcowy zastępuje odpowiednie wcześniejsze wyniki; ponownych przebiegów nie doliczono do 1111. Raport podaje łącznie 296,453 s dla pierwotnego przebiegu i końcowej weryfikacji wskazanych modułów.

### Dziewięć etapów zbudowanego R30

Każda z dwóch konfiguracji przeszła te same etapy:

1. Konfiguracja R30, rejestracja obiektów i powiązania narzędzi.
2. Start wydruku, transport kaset, pauza, wznowienie, anulowanie i obsługa błędów.
3. Kalibracja dysz przez interfejs MCU, odzyskiwanie i wspólne polecenia zapisu.
4. Mesh pięciu punktów, Tune, zmiany narzędzia i transformacja wydruku.
5. Karta Tool, obsługa kaset i szpuli oraz blokady procedur.
6. Wspólne przejazdy XY/Z i zatrzymania usług materiałowych przez PE12.
7. Menu OLED, budżet UART, uśpienie i podgląd w Fluidd.
8. Ręczne opuszczanie platformy i zatrzymanie przez PE12.
9. Wspólne sterowanie panelem, kolory procedur i sygnalizacja błędów LED.

Wariant `fresh` sprawdza przygotowanie bez przywracania pomiarów konkretnej drukarki. Tymczasowe dane PAD użyte przez odtworzenia są usuwane; końcowa konfiguracja nie zachowuje danych testowych jako kalibracji użytkownika. Wariant `restored` sprawdza zachowanie opublikowanych plików kalibracji bez zmiany ich bajtów. W obu wariantach źródłowa konfiguracja i katalog G-code pozostają niezmienione. Czujniki, ruch i odpowiedzi MCU w tych odtworzeniach są modelowane. [Dowód dla obu wariantów](validation/r30-20261210/final-r30/report.json)

### Wybór dyszy i temperatura obsługi filamentu

Przebiegi potwierdzają działanie `Select T0` i `Select T1`, ręcznego Extrude/Retract po osiągnięciu progu temperatury wybranej dyszy oraz zachowanie temperatury zadanej przez operatora. Load/Unload kasety i szpuli korzystają z dodatniego celu ustawionego w głównym oknie temperatur; bez takiej nastawy przyjmują ustawienie materiału. Sprawdzono również zmianę temperatury w trakcie potwierdzania, schładzanie, anulowanie i przekazanie sterowania grzałką. [Log kontroli T0/T1 i temperatur](validation/r30-20261210/final-r30/fresh/offline-validation.log)

### Zgodność i emulacja MCU

Zbudowano kompletny obraz R30 z obsługą okna UART podczas natywnego Z, panelu, temperatury MCU, banków offsetów dysz i Power LED. Powstały `INVENTUR.IVB` jest bajt w bajt zgodny z opublikowanym [obrazem R30 RGB](../mcu/r30-rgb-scenes/INVENTUR.IVB). SHA-256 obrazu wynosi `d47b4b5ce5fbb46150d4b4df5c1ca2d41b34d838cea131dd9e10d99b9b6f9c88`.

Testy wykonują skompilowane instrukcje Cortex-M3 w modelu rejestrów. Obejmują osiem kanałów ADC i czas próbkowania czujnika wewnętrznego, pięć przypadków pamięci offsetów, 84 kombinacje wznowienia ADC po przerwie Flash oraz ograniczenie czasu oczekiwania na Flash. Osiem scenariuszy STEP obejmuje ruch po przekątnej, zmianę parametrów, krótkie fragmenty, jednoczesne silniki, przerwy próbkowania, rampę i zmianę kierunku. W raportowanych scenariuszach minimalny stan niski impulsu spełnia próg 90 taktów; raport potwierdza również zachowanie impulsu homingu i przerwanie obu trybów ruchu. Są to wyniki emulacji, a nie pomiar oscyloskopem na płycie. [Pełne wyniki ARM](validation/r30-20261210/R30_ARM_VALIDATION.json)

Poprawki tego wydania dotyczą hosta i instalatora. Nie zmieniają współrzędnych, prędkości, sekwencji Home ani zaakceptowanych procedur przełączania narzędzi. Wcześniejszy zapis akceptacji fizycznej pozostaje osobnym źródłem: [Home R24 RC4](INVENTURE_ACCEPTED_HOME_R24_RC4_2026-11-26.md). Nie rozszerza się go automatycznie na całość obecnego wydania.

## Powtarzanie weryfikacji

[Nowy skrypt R30](../ci/check_inventure_r30.py) buduje środowisko przez produkcyjny bootstrap, przygotowuje obie konfiguracje i uruchamia wszystkie dziewięć etapów. Zapisuje raport oraz manifesty źródeł, środowiska i konfiguracji. Sprawdza też, czy źródła nie zmieniły się podczas testu. Nie uruchamia instalacji, usług systemowych ani UART. Katalog wyniku musi być nowy i znajdować się poza checkoutem.

Przykład w przygotowanym środowisku testowym, ze skompilowanym Fluidd i zainstalowanym Chromium:

```bash
python ci/check_inventure_r30.py \
  --destination /tmp/inventure-r30-validation \
  --fluidd-dist /path/to/compiled-fluidd/dist \
  --chromium /path/to/chromium
```

Bez dwóch parametrów przeglądarki skrypt nadal wykonuje oba przebiegi hosta, a przeglądarkę oznacza jako niewykonaną. Test obrazu ARM można powtórzyć przez [skrypt ARM](../ci/check_inventure_r30_arm.py):

```bash
python ci/check_inventure_r30_arm.py \
  /path/to/r30-build /path/to/arm-gnu-toolchain/bin \
  --expected-ivb mcu/r30-rgb-scenes/INVENTUR.IVB \
  --output /tmp/R30_ARM_VALIDATION.json
```

[Workflow R30](../.github/workflows/inventure-r30-validation.yml) zapisuje zależności, komendy i artefakty dla testów hosta, skompilowanego Fluidd oraz pełnego obrazu ARM. Wyniki w tym raporcie pochodzą z wykonanej lokalnej walidacji; samo dodanie workflow nie stanowi dowodu, że jego zdalny przebieg GitHub Actions już się odbył.

## Aktualizacja istniejącej instalacji R30

Poniższa procedura dotyczy istniejącego R30 i repozytorium w `~/inventure-r30-nvm`. Tworzy osobny worktree poprawki. Dla świeżego KIAUH obowiązuje [instrukcja pierwszej instalacji](INVENTURE_R30_KIAUH_PL.md).

Wykonaj polecenia na Orange Pi jako użytkownik uruchamiający Klippera, gdy drukarka jest bezczynna i cele grzania są wyłączone. Pobranie gałęzi i utworzenie worktree nie aktywują nowego hosta. Aktywację, walidację oraz kontrolę startu wykonuje ostatnie polecenie:

Przed aktualizacją wykonaj w konsoli Fluidd `FIRMWARE_RESTART` i poczekaj na `Ready`. Następnie uruchom instalator przed kolejnym Home lub grzaniem. Pozwala to wejść w instalację bez aktywnego nadzoru wyjść pozostawionego po poprzedniej operacji, który istniejący instalator sprawdza przed zatrzymaniem usługi.

```bash
git -C "$HOME/inventure-r30-nvm" fetch origin \
  refs/heads/fix/inventure-full-validation-20261210 &&
git -C "$HOME/inventure-r30-nvm" worktree add --detach \
  "$HOME/inventure-r30-validated-20261210" FETCH_HEAD &&
cd "$HOME/inventure-r30-validated-20261210" &&
git rev-parse HEAD &&
python3 trial/install.py --apply --rfid --fluidd-github
```

Zapisz wypisany pełny SHA commitu razem z wynikiem instalatora. Jeżeli ten worktree już istnieje, sprawdź jego SHA przed ponownym uruchomieniem instalatora; nie usuwaj go w ciemno. Uruchomienie instalatora bez `--apply` przygotowuje plan i wykonuje walidację offline dla zastanej konfiguracji.

Instalator wymaga zgodnego MCU R30 i sprawdza stan po uruchomieniu. Szczegóły walidacji i startu znajdują się w katalogu `~/inventure-installations/model-…/`; należy zachować `klipper-config-audit.json`, `offline-validation.log`, `startup-observation.json` i ewentualny `rollback.json`. Sukces instalacji oznacza pomyślnie zweryfikowany start hosta, a sprawdzenie fizycznych czujników, mechaniki, grzania i rzeczywistego wydruku pozostaje następnym etapem na konkretnej drukarce. Tego etapu niniejsza sesja nie wykonała.
