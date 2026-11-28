# R30 – pierwsza próba modelu PLA/PLA

MCU R30-Z-UART-R2, host bazowy 604c410, Orange Pi, InventureBoot 1.7. Ta wersja obsługuje próbkę dwóch materiałów o wymiarach nominalnych 24 × 24 × 1,2 mm. Sześć warstw po 0,20 mm, trzy obrysy, 15 mm/s, 210 °C dla obu załadowanych PLA. Kolejność warstw T0, T0, T1, T1, T0, T0. Gotowy plik trafia do Fluidd podczas instalacji.

## Orange Pi

Na bezczynnej drukarce wyłącz cele grzania. Jeśli sterowanie pozostało uzbrojone po ruchu, wykonaj FIRMWARE_RESTART w Fluidd i poczekaj na Ready. W pobranej wersji repozytorium uruchom:

    python3 trial/install.py --apply

Instalator uruchamia walidację na kopii aktywnej konfiguracji. Używa osobnego katalogu Klippera, osobnego głównego pliku konfiguracji i tych samych plików stanu drukarki. W razie błędu aktywacji przywraca poprzednie ustawienia usługi. Oczekiwany komunikat końcowy zawiera Ready i inventure_model_trial.cfg. Powrót do dotychczasowego hosta po próbie, przy bezczynnej drukarce:

    python3 trial/install.py --restore --apply

## Fluidd

1. Upewnij się, że oba tory mają załadowany PLA, a kosz na odpady jest pusty i osadzony.
2. Dla każdej dyszy ustaw rzeczywiste źródło materiału w dotychczasowym menu. Przykład dla dwóch kaset:

       INVENTURE_JAM_SOURCE TOOL=T0 SOURCE=CASSETTE
       INVENTURE_JAM_SOURCE TOOL=T1 SOURCE=CASSETTE

   Dla dyszy zasilanej ze szpuli zewnętrznej wybierz EXTERNAL.
3. Wywołaj INVENTURE_MODEL_PREPARE. Uruchamia wspólną procedurę operatora G28 z przygotowaniem T0. Poczekaj na potwierdzenie Home i XYZ.
4. Uruchom Inventure_R30_PLA_Dual.gcode z listy plików Fluidd. Obserwuj pierwsze przełączenie, wypływ przy obu dyszach i wysokość pierwszego obrysu po każdej zmianie. W razie nieprawidłowego ruchu użyj Emergency Stop.

## Zastosowane podprocedury

Oryginalna sekwencja DUAL opisana w dokumentacji projektu obejmuje przygotowanie nad koszem, nagrzanie dysz, wybór narzędzia, odniesienie Z, odstęp serwisowy około 20 mm, purge i szybkie czyszczenie. Próba R30 rozdziela zatwierdzony Home wykonywany na bezczynnej drukarce od części wykonywanej z pliku. Pięciopunktowe poziomowanie zachowuje dotychczasowy oddzielny przebieg.

Host używa istniejącego generatora FactoryProgram dla pozycji kosza, dźwigni, purge, czyszczenia i powrotu. Ruch serwisowy jest ograniczony do 20 mm/s, purge i czyszczenie do 15 mm/s, a nacisk dźwigni do prędkości OEM. Przy przełączeniu silnik E jest odłączany po opróżnieniu kolejki, a odtworzenie ruchu z offsetem następuje po zakończeniu przejazdu dźwigni. Pozycja dźwigni jest wnioskowana z ukończenia trasy. Drukowy E i Z obsługuje Klipper. Nadzór źródła i obsługa sygnału doładowania aktywnej kasety korzystają z JamMonitor i MCU. Podczas tej próby błąd monitora przerywa wydruk. Ogólne PRINT_START i procedura wznowienia po zacięciu pozostają poza zakresem tej próby.

Offset zastosowany do ruchu karetki i stołu przy T1 wynosi X −10,950, Y +0,451562 i Z +1,635287 mm. Host sprawdza identyfikację pliku kalibracji. Rutynowa kalibracja przy uruchamianiu pliku nie jest wymagana.

## Wyniki przed próbą fizyczną

Na konfiguracji użytkownika sprawdzono odczyt obu grzałek i powiązania wszystkich trzech wentylatorów termicznych z T1. Klippy w trybie file-output wczytał słownik R30, skonfigurował MCU i doszedł do INVENTURE_UI_READY. Odtworzenie pliku przez interpreter R30 z modelowanymi czujnikami, temperaturami, odpowiedziami kaset i ruchem przeszło przez 72 odcinki odkładania materiału. Test stosował rzeczywisty kod wyboru kolejki E, zmiany polaryzacji, limitów kinematyki i przeliczania offsetu. Sprawdzono brak Home, przerwanie nacisku na T1 i utratę filamentu. Sprawdzono operacje instalatora na kopii plików, także przywrócenie po symulowanym błędzie startu i ręczny powrót do bazowego hosta. Rzeczywiste podanie filamentu, trafienie dźwigni i wysokość wydruku wymagają obserwacji na drukarce.
