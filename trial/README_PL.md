# R30 – pierwsza próba modelu PLA/PLA

MCU R30-Z-UART-R2, host bazowy 604c410, Orange Pi, InventureBoot 1.7. Ta wersja obsługuje próbkę dwóch materiałów o wymiarach nominalnych 24 × 24 × 1,2 mm. Sześć warstw po 0,20 mm, trzy obrysy, 15 mm/s, 210 °C dla obu załadowanych PLA. Kolejność warstw T0, T0, T1, T1, T0, T0. Gotowy plik trafia do Fluidd podczas instalacji.

## Orange Pi

Po zatrzymaniu poprzedniej próby wykonaj `FIRMWARE_RESTART` w Fluidd i poczekaj na `Ready`. Instalację uruchom przy bezczynnej drukarce, z wyłączonymi celami grzania. W pobranej wersji repozytorium uruchom:

    python3 trial/install.py --apply

Instalator przyjmuje bazowy host R30 lub pierwszą zainstalowaną próbę z commitu `f90bc077f313`. Uruchamia walidację na kopii aktywnej konfiguracji. Używa osobnego katalogu Klippera, osobnego głównego pliku konfiguracji i tych samych plików stanu drukarki. W razie błędu aktywacji przywraca poprzednie ustawienia usługi. Oczekiwany komunikat końcowy zawiera `Ready` i `inventure_model_trial.cfg`. Aby wrócić do bazowego hosta R30, przy bezczynnej drukarce uruchom:

    python3 trial/install.py --restore --apply

## Fluidd

1. Upewnij się, że oba tory mają załadowany PLA, a kosz na odpady jest pusty i osadzony.
2. Dla każdej dyszy ustaw rzeczywiste źródło materiału w dotychczasowym menu. Przykład dla dwóch kaset:

       INVENTURE_JAM_SOURCE TOOL=T0 SOURCE=CASSETTE
       INVENTURE_JAM_SOURCE TOOL=T1 SOURCE=CASSETTE

   Dla dyszy zasilanej ze szpuli zewnętrznej wybierz EXTERNAL.
3. Wywołaj INVENTURE_MODEL_PREPARE. Uruchamia wspólną procedurę operatora G28 z przygotowaniem T0. Poczekaj na potwierdzenie Home i XYZ.
4. Uruchom Inventure_R30_PLA_Dual.gcode z listy plików Fluidd. Obserwuj pierwsze przełączenie, wypływ przy obu dyszach i wysokość pierwszego obrysu po każdej zmianie. W razie nieprawidłowego ruchu użyj Emergency Stop.
5. Po próbie wywołaj `INVENTURE_MODEL_FEED_STATUS`. Klipper wypisuje to samo podsumowanie automatycznie po ukończeniu pliku, a w razie zatrzymania zapisuje je w `klippy.log`.

| Pole dla T0 lub T1 | Znaczenie |
| --- | --- |
| `a` | Obecność filamentu w torze kasety. |
| `b` | Sygnał zapotrzebowania z ostatniej próbki tej kasety. |
| `seen_auto` | Odczyt potwierdził tryb `AUTO` dla aktywnej kasety. |
| `starts` | Przyrost licznika uruchomień podajnika w tym wydruku. Wartość większa od zera potwierdza załączenie przez MCU. |
| `pulses` | Przyrost liczby impulsów na czujniku filamentu. Impulsy mogą pochodzić również od ruchu filamentu wymuszonego przez E. |
| `forward`, `reverse` | Wysłane kroki wspólnego silnika E dla danego toru, osobno w obu kierunkach. |
| `fault` | Ostatni odczyt błędu transportu tej kasety. |

## Zatrzymanie pierwszej próby

W logu operatora Home i przygotowanie T0 ukończyły się poprawnie. Zatrzymanie nastąpiło podczas wycierania T0 po purge, przed pierwszą warstwą i przed wyborem T1. MCU zaraportował `forward=19693`, co odpowiada 20,5135 mm przy 960 krokach/mm. Ostatni widoczny raport T0 miał `a=1 b=0 live=1 mode=1 fault=0 starts=0`. To potwierdza aktywny nadzór kasety i kroki E. Licznik startów nie potwierdził jeszcze uruchomienia podajnika.

Klipper zatrzymał próbę po ogólnym `MONITOR_ERROR` i zlecił MCU zatrzymanie. Pierwszy host próbny pomijał szczegóły błędu odczytu. W poprawce próbka UART jest oceniana względem rzeczywistej chwili jej odbioru i obsługi. Brak przyjętej odpowiedzi skutkuje ponowieniem wyłącznie odczytu, maksymalnie trzy zapytania mieszczą się w dotychczasowym oknie 400 ms. Oczekująca odpowiedź z poprzedniej sesji narzędzia jest odrzucana po zmianie właściciela. Utrata komunikacji, brak materiału i błędny stan podajnika zachowują ścieżkę zatrzymania. Szczegóły i faza są widoczne w logu.

## Zastosowane podprocedury

Oryginalna sekwencja DUAL opisana w dokumentacji projektu obejmuje przygotowanie nad koszem, nagrzanie dysz, wybór narzędzia, odniesienie Z, odstęp serwisowy około 20 mm, purge i szybkie czyszczenie. Próba R30 rozdziela zatwierdzony Home wykonywany na bezczynnej drukarce od części wykonywanej z pliku. Pięciopunktowe poziomowanie zachowuje dotychczasowy oddzielny przebieg.

Host używa istniejącego generatora FactoryProgram dla pozycji kosza, dźwigni, purge, czyszczenia i powrotu. Ruch serwisowy jest ograniczony do 20 mm/s, purge i czyszczenie do 15 mm/s, a nacisk dźwigni do prędkości OEM. Przy przełączeniu silnik E jest odłączany po opróżnieniu kolejki, a odtworzenie ruchu z offsetem następuje po zakończeniu przejazdu dźwigni. Pozycja dźwigni jest wnioskowana z ukończenia trasy. Drukowy E i Z obsługuje Klipper. Nadzór źródła i obsługa sygnału doładowania aktywnej kasety korzystają z JamMonitor i MCU. Podczas tej próby błąd monitora przerywa wydruk. Ogólne PRINT_START i procedura wznowienia po zacięciu pozostają poza zakresem tej próby.

Offset zastosowany do ruchu karetki i stołu przy T1 wynosi X −10,950, Y +0,451562 i Z +1,635287 mm. Host sprawdza identyfikację pliku kalibracji. Rutynowa kalibracja przy uruchamianiu pliku nie jest wymagana.

## Wyniki przed próbą fizyczną

Na konfiguracji użytkownika sprawdzono odczyt obu grzałek i powiązania wszystkich trzech wentylatorów termicznych z T1. Klippy w trybie file-output wczytał słownik R30, skonfigurował MCU i doszedł do INVENTURE_UI_READY. Odtworzenie pliku przez interpreter R30 z modelowanymi czujnikami, temperaturami, odpowiedziami kaset i ruchem przeszło przez 72 odcinki odkładania materiału. Test stosował rzeczywisty kod wyboru kolejki E, zmiany polaryzacji, limitów kinematyki i przeliczania offsetu. Sprawdzono brak Home, przerwanie nacisku na T1 i utratę filamentu. Sprawdzono operacje instalatora na kopii plików, także przywrócenie po symulowanym błędzie startu i ręczny powrót do bazowego hosta. Rzeczywiste podanie filamentu, trafienie dźwigni i wysokość wydruku wymagają obserwacji na drukarce.

Powtórzony test pliku używa rzeczywistego monitora kaset i modelu odpowiedzi MCU. Wycieranie T0 przechodzi po utracie pojedynczej odpowiedzi, pełny plik wykonuje oba przełączenia i raportuje modelowane doładowanie T0 oraz T1. Brak wszystkich odpowiedzi w oknie oraz zgłoszenie zacięcia zatrzymują próbę przed pierwszą warstwą z osobnym komunikatem. Testy kodu C na modelu rejestrów MCU przeszły także dla warunków zapotrzebowania obu kaset. Instalator sprawdzono przy aktualizacji pierwszej próby i przywróceniu bazowego hosta.
