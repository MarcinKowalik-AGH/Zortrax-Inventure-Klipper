# R30 Dual. Start, pauza, wymiana filamentu i zakończenie druku

## Start i rozbieg

W Orca w **Machine start G-code** użyj wspólnego startu. Przekazywane są temperatury dysz i komory dla materiałów użytych w zadaniu. Wywołanie `TOOL=1` z samym `T1_TEMP` jest startem jednodyszowym T1.

```gcode
PRINT_START TOOL={initial_tool}{if is_extruder_used[0]} T0_TEMP={first_layer_temperature[0]}{endif}{if is_extruder_used[1]} T1_TEMP={first_layer_temperature[1]}{endif} CHAMBER_TEMP={overall_chamber_temperature} LOAD=1 MESH=AUTO
```

W **Machine end G-code** wpisz `PRINT_END`. Klipper przejmuje bazowanie, wybór dyszy i przygotowanie filamentu.

Gotowy plik G-code prześlij do katalogu plików Fluidd. Na panelu wybierz **Zortrax Inventure → Models → Browse SD card**, następnie plik, **Start printing** i **Yes / Start**. Lista odczytuje katalog G-code Orange Pi. Wybrany plik przechodzi ten sam `SDCARD_PRINT_FILE` i `PRINT_START` co start z Fluidd. Zmiana zawartości po podglądzie wymaga ponownego wyboru pliku. Ekran **Print: preparing** pozwala wybrać **Stop this print** w trakcie przygotowania.

1. Po starcie z Fluidd host sprawdza plik, deklaracje dysz, tackę, kosz i źródła filamentu. `LOAD=1` może uruchomić przyjętą procedurę ładowania kasety. `LOAD=0` sprawdza już załadowane tory.
2. Po ewentualnym ładowaniu wykonywany jest roboczy Home XYZ. Kontakt Z mierzy dysza T0.
3. Przy dodatniej nastawie komory host uruchamia oba PID i czeka na próg gotowości obu stref. Nad koszem drukarka nagrzewa używane dysze, potwierdza gotowość komory i wykonuje przyjęte podanie oraz przetarcie każdej dyszy. [Nastawa komory i zgodność z gotowymi plikami Orca](../trial/README_PL.md#temperatura-komory)
4. Każda używana dysza wykonuje po jednej linii rozbiegowej. W druku Dual najpierw przygotowywana jest druga dysza, następnie dysza startowa. Układ kończy na dyszy zadeklarowanej przez `TOOL`.
5. Rozbieg korzysta z offsetu dyszy, kontroli filamentu i aktywnego mesha. Stan G-code po rozbiegu jest przywracany, a logiczna współrzędna E zaczyna model od zera.

| Tryb | Linie rozbiegowe |
|---|---|
| T0 | Jedna linia na Y6 |
| T1 | Jedna linia na Y9 |
| Dual | Obie linie, na Y6 i Y9 |

Odcinek ma 40 mm. Położenie to X18–58 albo X77–117, zależnie od ścieżek pliku przy przedniej krawędzi. Sprawdzane są proste ruchy XY przy powierzchni, z uwzględnieniem obrzeża, podpór i przejazdów zawartych w pliku. Gdy oba miejsca są zajęte albo przebiegu nie można ocenić, start wyświetli informację o pominięciu kresek. `PRIME=0` wyłącza rozbieg dla pliku z własną kreską lub szczególną geometrią.

Ruchy w liniach z numeracją `N` i sumą kontrolną są sprawdzane na tych samych współrzędnych, na których wykona je VirtualSD. Host usuwa numerację i sumy tylko z kopii roboczej pliku.

## Zmiana dyszy z OrcaSlicer

W profilu Dual użyj poniższego bloku w **Printer settings → Machine G-code → Change filament G-code**.

```gcode
{if layer_num >= 0}
T{next_extruder} P1
{else}
T{next_extruder}
{endif}
```

W **Machine start G-code** użyj `PRINT_START` z temperaturą każdej używanej dyszy, jak w przykładzie powyżej. Ustaw dodatkową retrakcję Orca przy przełączaniu narzędzi na 0 mm, ponieważ cykle `P1` i `P2` wykonują tę retrakcję. Zwykła retrakcja podczas przejazdów modelu nadal pochodzi z ustawień filamentu. [Pola G-code drukarki](https://github.com/OrcaSlicer/OrcaSlicer/wiki/printer_machine_gcode#change-filament-g-code) · [Zmienne dostępne przy zmianie filamentu](https://github.com/OrcaSlicer/OrcaSlicer/wiki/built_in_placeholders_variables#change-filament-g-code)

| Polecenie | Przebieg |
|---|---|
| `PRINT_START` | Przyjęte podanie i wytarcie używanych dysz, następnie rozbieg opisany wyżej. |
| `T0 P1` / `T1 P1` | Krótki cykl. Odsunięcie stołu, cofnięcie 20 mm nad koszem, wybór i podanie filamentu nową dyszą, 3 s oczekiwania, przetarcie i powrót do wydruku. |
| `T0 P2` / `T1 P2` | Pełny cykl. Cofnięcie 25 mm, wybór dyszy, podanie, oscylacyjny purge z nominalnym budżetem 50 mm filamentu, przetarcie i powrót do wydruku. Podczas tej procedury nawiew modelu F1 jest wyłączony i po powrocie odzyskuje poprzednią nastawę. |
| `T0` / `T1` | Dotychczasowy cykl R30. |

Aby wywołać pełny cykl w wybranym bloku Orca, wpisz `P2` w wierszu zmiany dyszy. Ponowne polecenie wyboru tej samej dyszy kończy się bez ruchu. Każdy cykl korzysta z istniejącej trasy przełączania i czyścika. Ilość wstępnego podania uwzględnia rzeczywistą retrakcję pozostawioną przez poprzednią zmianę lub przygotowanie dyszy w `PRINT_START`. Klipper odtwarza logiczne E modelu po procedurze, a kontrola zapasu kasety uwzględnia zużycie na czyszczenie.

Parametry krótkiego cyklu odczytano m.in. z `bunnydecor x1_zsuite_2extruder.zcode`. Dołączony `bunnydecor x1_zsuite_2extruder_settings.txt` podaje Z-Suite 2.32.0.0, Z-PLA i Z-SUPPORT Premium. Szacowane 6 h 20 min i zużycie 18,98/3,88 m zgadzają się z wartościami 22 830 s i 18 984/3 876 mm w pliku. Dwie kopie w archiwum mają SHA-256 `eeb279b0862c3bd2fa915cdb55cd817cea5faf73a2841c11308bdff5f8a00253`. W sprawdzonym strumieniu każda z 191 zmian po wyborze startowym miała podanie i przejazdy po czyściku.

## Temperatura dysz podczas druku Dual

Po podaniu i rozbiegu obu dysz host ustawia nieaktywną dyszę domyślnie o 20°C niżej od jej ostatniej temperatury roboczej. W kopii roboczej G-code wstawia dogrzewanie z domyślnym wyprzedzeniem 8 sekund według nominalnego czasu ruchów. Przy krótkiej przerwie utrzymuje temperaturę roboczą. Jeżeli dysza wymaga jeszcze dogrzania, Klipper zatrzymuje kursor na jej wyborze. Gdy osiągnie temperaturę zadaną minus 1°C oraz próg ekstruzji, wykonuje dotychczasowe przełączenie i czyszczenie. Podczas czekania działają pauza, anulowanie, nadzór filamentu i ochrona termiczna głowicy.

`PRINT_START` przyjmuje opcjonalnie `T0_STANDBY` i `T1_STANDBY` w °C oraz `PREHEAT_TIME` w sekundach. Wartość `0` dla `T0_STANDBY` lub `T1_STANDBY` utrzymuje temperaturę roboczą tego toru. Gdy plik sam steruje temperaturą nieaktywnej dyszy, wykonuje własne polecenia. Zmiany temperatury roboczej aktywnej dyszy po pierwszej warstwie są uwzględniane przy kolejnym dogrzaniu. Serwis zaparkowanej dyszy proponuje jej temperaturę roboczą z przebiegu, jeśli w chwili pauzy miała nastawę podtrzymania.

W sprawdzonej fabrycznej próbce Z-Suite Z-PLA + Z-SUPPORT Premium cele robocze wynosiły 210/220°C. Cele podtrzymania często wynosiły odpowiednio 185°C i 161–164°C. Plik zadawał temperaturę roboczą następnego toru przed poleceniem jego wyboru. Konkretne nastawy dla materiałów można przekazać w `PRINT_START`.

## Pauza i wymiana filamentu

1. **Pause** w Fluidd, na OLED lub `PAUSE` zapamiętuje plik, pozycję i stan G-code. Po opróżnieniu kolejki ruchu dysza drukująca wykonuje dotychczasową retrakcję 1 mm, jeśli jest rozgrzana. Stół odsuwa się o co najmniej 5 mm, do Z co najmniej 20 mm w zakresie osi, a głowica parkuje nad koszem. Przy braku prześwitu można anulować lub wznowić zwykłą pauzę, a serwis nad koszem wymaga udanego parkowania.
2. **Change material** w menu wydruku na OLED, `INVENTURE_CHANGE` w Fluidd i `M600` kierują do tego samego serwisu. `M600` wybiera aktualnie drukującą dyszę. `M600 T0` lub `M600 T1` wybiera tor używany w pliku. Polecenie można umieścić w G-code w miejscu planowanej wymiany.
3. Wybierz kasetę lub szpulę. Użyj **Unload**, potwierdź wyjęcie filamentu, użyj **Load** i potwierdź **Filament is flowing**. Kaseta używa ustalonych sekwencji L1–L4 i U0–U3. Szpulę można obsługiwać porcjami do 20 mm. Po ładowaniu host sprawdza wejście i czyści dyszę nad koszem. Wyładunek kasety działa także po jej wyjęciu.
4. **Resume** wymaga potwierdzenia wypływu na torze objętym wymianą i filamentu na wejściach używanych torów. Przywraca drukującą dyszę i temperatury, wznawia tryb AUTO dla drukującej kasety, wraca najpierw w XY, potem w Z i kontynuuje plik od zapisanej komendy. Standardowy limit bezczynności może wyłączyć grzanie. Napędy trzymają pozycję zaparkowanego wydruku, a wznowienie ponownie nagrzewa dyszę.

W obsługiwanym przypadku braku filamentu ten sam serwis otwiera się automatycznie dla właściwej dyszy. `INVENTURE_PAUSE_MATERIAL ACTION=STATUS` pokazuje parkowanie, tor oraz wymagane potwierdzenia.

MCU doładowuje aktywną kasetę porcjami, gdy A potwierdza filament, a B zgłasza zapotrzebowanie. Utrzymanie B po czterech kolejnych porcjach zgłasza `CASSETTE_JAM`. OEM r0323 ponawia odczyt A po wykryciu pustego wejścia. Automat doładowania wymaga potwierdzenia materiału przez A. [Wejścia i automat kasety](CASSETTE_START_AND_INPUTS_2026-11-09.md#warunek-startu-pojedynczego-doładowania-auto)

Gdy MCU potwierdzi zanik A bez błędu transportu podczas druku z T0 lub T1, R30 zachowuje pozycję w pliku i parkuje nad koszem. Jeśli RFID potwierdzi tę samą kasetę z wystarczającym zapasem i obie osłony są zamknięte, host uruchamia do czterech porcji podajnika L2. Czas porcji pobiera z tego samego profilu co automat B. Puste wejście po czwartej porcji zgłasza `CASSETTE_JAM` i otwiera tę samą obsługę materiału co zacięcie B.

Po potwierdzeniu A następują pomiar impulsów transportu L3 oraz podanie i czyszczenie L4. Po udanym odzyskaniu host ponownie sprawdza RFID i warunki wznowienia, po czym wraca do zapisanej linii. Brak potwierdzenia transportu pozostawia wydruk w pauzie z komunikatem `CASSETTE_JAM`. Przy pustej, podmienionej lub nierozpoznanej kasecie oraz przy szpuli zewnętrznej wydruk czeka na obsługę materiału. Otwarcie osłony przerywa automatyczne podawanie.

Podczas właściwego druku `EXTRUDER_JAM` i `CASSETTE_JAM` dla T0 i T1 uruchamiają tę samą pauzę. Host zatrzymuje podajnik, zachowuje kolejną linię G-code i parkuje nad koszem. Ekran dyszy otwiera opcje wyładunku i załadunku. Po usunięciu zacięcia załaduj filament i wybierz **Filament is flowing**, a następnie **Resume**. Przy wznowieniu host sprawdza poprawność referencji, obecność filamentu i gotowość AUTO używanej kasety. Utrata nadzoru transportu (`MONITOR_ERROR`) nadal uruchamia zabezpieczenie wydruku.

Po upływie bezczynności ustawionej w `[idle_timeout]` Klipper wyłącza grzałki. Silniki trzymają pozycję zaparkowanego wydruku. OLED i jego podgląd pokazują **Paused** również przy zimnych dyszach. **Resume** przywraca nastawy dysz zapisane podczas pauzy.

Jeśli **Cassette load** podczas pauzy nie potwierdzi transportu, host zatrzymuje podajnik i wyłącza grzanie obsługiwanej dyszy. Ekran pokazuje przyczynę i otwiera ponowną próbę na dwa sposoby. **Cassette unload** prowadzi przez wyładunek i potwierdzenie pustego wejścia. Po ręcznym wyjęciu, przygotowaniu i włożeniu filamentu wybierz **Filament reinserted**, potem nastawę ładowania. Każda próba sprawdza transport i wymaga potwierdzenia wypływu przed **Resume**. Jeśli upłynie limit czasu serwisu przy oczekiwaniu na potwierdzenie, host zamyka sam serwis, wyłącza jego grzanie i zachowuje pauzę wydruku.

W zgłoszonej próbie T0 `PRINT_START` zakończył przygotowanie i rozpoczęła się pierwsza warstwa. Host zaklasyfikował ujemny bilans `-82` kroków jako `EXTRUDER_JAM` przy obecnym filamencie i kodzie `fault=0` w raporcie transportu. Poprzedni host kierował to zdarzenie do `shutdown`. Ten zapis opisuje decyzję monitora i jej skutek.

Po zaparkowaniu **Hotend maintenance** prowadzi do czyszczenia lub wymiany dyszy z przodu. **Clean nozzle** pozwala wznowić po potwierdzeniu wypływu. Odkręcenie dyszy wymaga ponownego sprawdzenia jej ustawienia po anulowaniu zadania. [Serwis hotendu T0/T1](INVENTURE_HOTEND_MAINTENANCE_R30.md)

## Wyładunek i ręczne ruchy na postoju

**Unload** w karcie T0 lub T1 otwiera procedurę przypisaną do zapisanego źródła filamentu. **Load** i **Unload** kasety i szpuli przejmują temperaturę ustawioną przez operatora dla tej dyszy w Fluidd. Przy braku ręcznej nastawy stosują ustawienia serwisu lub profil materiału. Ta sama reguła obowiązuje podczas pauzy. Pełny stan menu jest dostępny przez `INVENTURE_ZORTRAX OP=STATUS`.

Na postoju **Select T0** i **Select T1** wykonują mechaniczny wybór dyszy w trybie natywnym. Po restarcie wybierz dyszę przed ręcznym podawaniem. Wyboru można dokonać przed nagrzaniem albo po nim. Nastawy temperatur w Fluidd pozostają pod kontrolą operatora. Po osiągnięciu `min_extrude_temp` wybranej dyszy Fluidd udostępnia **Extrude** i **Retract**. Wyczytana konfiguracja korzysta z domyślnego progu Klippera 170°C.

Gdy wyładunek kasety kończy się z filamentem wykrywanym na wejściu A, Klipper zgłasza **Filament still detected at the inlet**. Ręczne **Extrude** i **Retract** sprawdzają temperaturę, wybór dyszy i blokadę osłon. Gdy przy kasecie nie ma sygnału filamentu na wejściu A, ruch ręczny jest wykonywany przez silnik głowicy. Podczas pauzy wydruku przyciski wykorzystują zaparkowaną dyszę i zachowują zapisany stan zadania.

W logu z 8 grudnia 2026 r. przy nagrzewaniu lewy wentylator komory F2 raportował 0% pomimo żądania chłodzenia. Host ponawia żądanie przez kolejkę PWM po potwierdzeniu trybu NATIVE i odczycie 0% dla wentylatora z aktywnym żądaniem. W kolejnej próbie na MCU R30 DIR `bea330f4a73c` i hoście `d797aea` T0 osiągnęło 250°C bez zatrzymania. Próby startu materiału z aktywnym grzaniem odrzuciła wtedy kontrola przejścia do SERVICE. Symulacja po poprawieniu tego przejścia sprawdziła wyładunek kasety przy 250°C z nastawą 230°C, ładowanie ze szpuli i wybór obu rozgrzanych dysz.

## Koniec, Cancel i Stop

| Polecenie lub przycisk | Przebieg |
|---|---|
| `PRINT_END` | Dokańcza bufor ruchu, wyłącza grzałki i skonfigurowany wentylator wydruku oraz zatrzymuje AUTO kasety. Jeżeli referencja i zabezpieczenia pozwalają na ruch, opuszcza stół do górnego limitu współrzędnej Z. Przy dostatecznym prześwicie głowica następnie parkuje nad koszem. Zwalnia kolejkę E, mesh i offset dyszy. |
| **Cancel** w Fluidd, **Stop this print** na OLED, `CANCEL_PRINT` | Wyłącza cele grzania, zamyka plik, przerywa należące do niego przygotowanie lub serwis i zwalnia zasoby wydruku. Po zatrzymaniu zwykłego druku opuszcza stół na prześwit potrzebny do parkowania głowicy nad koszem, jeśli stan osi i czujników na to pozwala. |
| `INVENTURE_STOP` | Podczas zarządzanego wydruku R30 wywołuje jego anulowanie. Poza wydrukiem nadal zatrzymuje dotychczasowe operacje sterownika. |
| `M112` | Awaryjnie zatrzymuje Klippera. Park serwisowy jest częścią kontrolowanego zakończenia. |

Anulowanie z konsoli lub panelu jest wykonywane przy granicy bieżącego polecenia G-code. Jeżeli drukarka jest już zaparkowana albo procedura jest w trakcie przełączania lub utraciła ważną referencję, anulowanie kończy zadanie w bieżącym położeniu.

R30 wykorzystuje organizację przebiegu M300 Classic i przyjęte trasy Inventure nad kosz. [Start i zakończenie M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/blob/d1616a9e7007b44dda2a737cc0297b7f66a77b63/host/klippy/extras/m300_print_control.py) · [Przyjęte bazowanie Inventure](INVENTURE_HOME_R24.md)

## Sprawdzone scenariusze

Osiem grup walidacji offline R30 przeszło ze zmienionym hostem. Próby objęły T0, T1, oba warianty dyszy startowej Dual, mesh, zamianę toru rozbiegowego i pominięcie rozbiegu. Sprawdzono rzeczywiste polecenia panelu i makr, pauzę po `M600`, powrót do zapisanego XYZ i E, Stop w czasie ładowania, Cancel w pauzie i podczas druku oraz uruchomienie kolejnego pliku w tej samej sesji. W obu kostkach wznowienie po braku materiału odtworzyło 100 warstw i 3586 ruchów odkładania modelu.

Testy `EXTRUDER_JAM` i `CASSETTE_JAM` przez monitor druku z RFID objęły T0 i T1. Serwis z Fluidd i OLED zachował plik oraz punkt wznowienia, wymagał potwierdzenia wypływu i odmówił powrotu przy otwartych osłonach z włączoną blokadą. W każdym teście po wznowieniu przebieg 100 warstw i 3586 ruchów odkładania modelu pokrył się z próbą bez pauzy.

Symulacja odzyskania A dla T0 i T1 sprawdziła cztery porcje L2 bez ruchu E, potwierdzenie transportu, rozliczenie zużycia i automatyczną kontynuację obu kostek z zachowaniem 3586 ruchów odkładania modelu. Zanik utrzymujący się przez wszystkie cztery porcje zgłosił `CASSETTE_JAM`. Zmiana kasety, niski zapas i otwarcie pokrywy pozostawiły zadanie w pauzie. Automatyczna próba po zaniku A wymaga potwierdzenia na drukarce.

W próbie z numeracją i ruchem względnym obrzeże w lewym przednim obszarze przesunęło kreskę na X77–117. Ten sam plik przeszedł wymianę po `M600` i wznowienie. Numerowany `G28` został odrzucony przed ruchem. Cancel wyłączył grzanie i zamknął zadanie bez przejazdu do kosza przy otwartych drzwiach z włączoną blokadą oraz przy zbyt małym zapasie Z.

Symulowane uruchomienia instalacji KIAUH i aktualizacji istniejącego R30 osiągnęły **Ready**. Przyczepność nowych linii oraz nowy park po zakończeniu wymagają próby na drukarce.

Testy menu uruchomiły plik T0 z OLED oraz plik Dual z kasetami RFID przez makro `INVENTURE_MODELS`. Sprawdzono potwierdzenie, powrót do wybranego pliku, Stop przed Home, odmowę przy braku tacki, podmianę pliku i odrzucenie drugiego startu podczas przygotowania. Symulacja aktualizacji z RC 2 potwierdziła rejestrację menu po starcie Klippera oraz zachowanie konfiguracji, PID i danych kalibracji.
