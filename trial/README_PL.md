# R30 – PRINT_START i pierwsza warstwa

MCU R30-Z-UART-R2, host bazowy 604c410, Orange Pi i InventureBoot 1.7.
Instalator dodaje `Inventure_R30_Pierwsza_Warstwa_T0.gcode` do Fluidd. Plik wywołuje to samo `PRINT_START`, którego używa profil Orca. Po automatycznym rozbiegu wykonywane są dwie linie próbne PLA o długości 24 mm przy 210°C i 10 mm/s. Linia `Y56` ma Z0,35 mm, a `Y61` Z0,25 mm. Z=0 pochodzi z aktualnego kontaktowego Home R30.

[Start, kreski rozbiegowe, pauza, M600, Cancel i Stop](../docs/INVENTURE_R30_PRINT_LIFECYCLE_PL.md)

[Czyszczenie, przepłukanie hotendu i wymiana dyszy T0/T1](../docs/INVENTURE_HOTEND_MAINTENANCE_R30.md)

## Machine G-code w Orca

W profilu z dwoma filamentami przypisz pierwszy do fizycznej T0, drugi do T1. Makro otrzymuje indeks pierwszego filamentu i temperatury pierwszej warstwy dla używanych filamentów. Wymagana jest zgodność tej kolejności z komendami `T0` i `T1` w pliku. [Zmienne OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer_WIKI/blob/main/developer_reference/built_in_placeholders_variables.md)

W polu **Machine start G-code** użyj poniższego wywołania.

```gcode
PRINT_START TOOL={initial_tool}{if is_extruder_used[0]} T0_TEMP={first_layer_temperature[0]}{endif}{if is_extruder_used[1]} T1_TEMP={first_layer_temperature[1]}{endif} CHAMBER_TEMP={overall_chamber_temperature} LOAD=1 MESH=AUTO
```

Profil z jednym filamentem T0 używa krótszego wywołania.

```gcode
PRINT_START TOOL=0 T0_TEMP={first_layer_temperature[0]} CHAMBER_TEMP={overall_chamber_temperature} LOAD=1 MESH=AUTO
```

W **Machine end G-code** wpisz `PRINT_END`. Wyeksportuj plik tekstowy dla Klippera. Trasę i przypisanie filamentu rozpoznaje host na podstawie poleceń `T0` i `T1` w pliku. Zmianę narzędzia na początku i automatyczne polecenia grzania Orca przed znacznikiem przejmuje `PRINT_START`. Pozostałe fizyczne czynności przygotowania oraz wcześniejsze własne polecenia `G28` usuń ze startu profilu. Aktualny profil ma płytę bez grzałki.

| Dane z pliku | Wykonanie |
| --- | --- |
| Tylko T0 | Ładowanie lub kontrola obecności T0, purge i linia T0. |
| Tylko T1 | Ładowanie lub kontrola obecności T1, purge i linia T1. T0 służy do kontaktowego Home Z. |
| T0 i T1 | Przygotowanie obu dysz i po jednej linii dla każdego toru. Jako ostatnia jedzie dysza podana w `TOOL`. Zmiany w modelu wykonują późniejsze komendy `T0` i `T1`. |

`LOAD=1` pozwala załadować używane tory kasetowe. Przy aktywnej obsłudze RFID host pomija załadunek toru, gdy świeży odczyt potwierdza tożsamość ostatnio załadowanej kasety, a czujnik wejścia widzi filament. Potwierdzenie działa też po restarcie na podstawie zapisanego powiązania. `LOAD=0` wymaga obecności już załadowanego filamentu i tak ustawiono plik próbny. Ręcznie podany filament z ustawionym źródłem **External** przechodzi kontrolę wejścia przy obu ustawieniach `LOAD`. Każdy wykonany załadunek korzysta z istniejącej procedury serwisowej. Po przygotowaniu materiału następują robocze Home XYZ i purge nad koszem.

Po przygotowaniu i Home Klipper nagrzewa komorę, jeśli plik zadał dodatnią temperaturę. Następnie makro parkuje nad koszem, nagrzewa używane dysze, wykonuje ich przygotowanie i ustawia pierwszą dyszę z właściwą kolejką E. Dopiero wtedy drukuje model. Błąd kasety, brak filamentu lub nieudane Home kończy przygotowanie.

### Temperatura komory

`overall_chamber_temperature` wybiera najwyższą nastawę spośród filamentów użytych w zadaniu. Pliki bez `CHAMBER_TEMP` nadal korzystają z temperatury z ostatniego `M141` lub `M191` przed `PRINT_START`, jeśli taki wiersz istnieje. Jawne `CHAMBER_TEMP=0` wyłącza obie strefy i pomija czekanie. Plik bez żadnej nastawy komory zachowuje dotychczasowe zachowanie.

Klipper używa obu PID i progu z `M191`. Lewa i prawa strefa muszą osiągnąć nastawę minus 1°C, a odczyt środka musi być aktualny. Przed rozbiegiem host ponownie sprawdza gotowość. Po 30 minutach bez osiągnięcia progu przygotowanie kończy się błędem i wyłączeniem grzałek. Postęp widać w karcie **Chamber** i konsoli Fluidd oraz na ekranie **Print: heating chamber**. **Cancel**, **Stop this print** i `INVENTURE_STOP` działają także podczas nagrzewania.

## Nadmuch modelu F1

Orca steruje dolną dmuchawą modelu F1 przez `M106 S0` do `M106 S255`. `M106` bez `S` ustawia pełne wysterowanie, a `M107` wyłącza nadmuch. Domyślne polecenie i `P0` wybierają wentylator wydruku. Polecenia dla opcjonalnych kanałów `P1` i wyższych są pomijane. F1 to oznaczenie wyjścia Inventure na PB14. Tachometr PE13 jest dostępny w `INVENTURE_FANS`.

W Fluidd użyj suwaka wentylatora wydruku, a na OLED wybierz **Klipper → Control → Part cooling F1**. Oba wejścia korzystają z natywnego `[fan]` Klippera. Nowy wydruk zaczyna z F1 wyłączonym, pauza zachowuje ostatnią nastawę, a `PRINT_END`, anulowanie i błąd pliku wyłączają F1. Podczas zimnego testu wentylatorów nadmuch z druku oddaje wyjście sterownikowi serwisowemu.

Dodanie wyjścia PWM zmienia konfigurację MCU w Klipperze. Aktualizacja nakładkowa korzysta z istniejącej aplikacji R30 DIR, a Klipper przeładowuje konfigurację MCU przy starcie.

## Bed Mesh w pięciu punktach

1. Zakończ i zapisz standardowe **Platform leveling**. Użyj tacki przeznaczonej do druku i czystej dyszy T0. Jeśli poziomowanie tej tacki jest już zapisane, przejdź do pomiaru mesh.
2. Na bezczynnej drukarce z wyłączonymi celami grzania wybierz **Tune → Bed Mesh Controls → Calibrate** w Fluidd, **Klipper → Control → Bed mesh (5 points) → Measure 5 pads** na OLED albo makro `BED_MESH`. Każde wejście uruchamia tę samą procedurę. Postęp i anulowanie dostępne są w Tune i na OLED.
3. Po potwierdzonym zakończeniu profil `inventure_pads` pojawi się w Tune i zostanie wybrany do druku. Host zapisuje profil bez restartu w `inventure_pad_mesh.json`. `INVENTURE_PAD_MESH_STATUS` zwraca współrzędne i pięć odczytów, `BED_MESH_CALIBRATE PROFILE=pla` zapisuje pomiar pod własną nazwą, a `BED_MESH_PROFILE LOAD=pla` wybiera zapisany profil. **Clear Profile** usuwa podgląd z Tune do ponownego wczytania. Zapisany wybór `AUTO` pozostaje dostępny.

Środek i cztery narożne pola tacki mierzy czujnik PC14 z dyszą T0. Siatka wykresu 21 × 21 jest interpolacją tych pięciu odczytów. Poza prostokątem pól używana jest najbliższa wartość z jego krawędzi. Pomiar korzysta z przygotowania, sterowania grzaniem, prześwitu i zakończenia fabrycznego poziomowania. Przy włączonej globalnej blokadzie drzwi obowiązują jej interlocki. Po zmianie tacki, śrub lub kalibracji dysz zmierz profil ponownie.

**Tune → Temperatures** pokazuje bieżące temperatury i cele T0, T1 oraz obu stref komory. Środek komory ma tylko odczyt. **Five-point contact map** rysuje pięć pól względem zmierzonego środka T0. Podczas mechanicznego poziomowania ta sama karta pokazuje etap, kolejne pole, wyniki i animowany znacznik karetki z pozycji SERVICE. Wyświetla też wynik oczekujący na zapis. Po utracie referencji znacznik znika.

`PRINT_START` i alias `START_PRINT` domyślnie używają `MESH=AUTO`. Korekcja działa po aktualnym Home XYZ dla linii rozbiegowych i modelu. Zero siatki pokrywa się z punktem kontaktowym Home, a oba narzędzia korzystają z korekcji dla tej samej pozycji ścieżki na tacce. Przed pierwszym zapisem `AUTO` pozwala drukować z samą kalibracją mechaniczną. `MESH=NONE` wyłącza korekcję dla danego pliku, a `MESH=pla` wybiera konkretny profil. Profil z wcześniejszej zapisanej kalibracji płyty lub dysz wymaga ponownego pomiaru.

Aktualizację hosta wraz z Tune wykonuje `python3 trial/install.py --apply --fluidd-github` po wgraniu opisanej niżej aplikacji MCU. Walidacja instalatora odtwarza wejścia OLED i Tune, zapis, interlocki i pięć odczytów oraz korekcję dla T0 i T1, pauzę, wznowienie i anulowanie. Pomiar i pierwsza warstwa wymagają potwierdzenia na drukarce.

## Kalibracja położenia dysz w MCU

We Fluidd otwórz **Tune → Nozzle offsets**. **FULL with hot cleaning** przyjmuje temperaturę i długość retrakcji osobno dla każdego załadowanego materiału. Istniejąca procedura `PREP=RETRACT` cofa filament nad koszem i czyści kolejno T0 i T1. Po schłodzeniu do 100°C wykonuje przetarcia i pomiar `T0 → T1 → T0`. Fizyczne zapisy R23 potwierdzają przebiegi dla pustych dysz. [Przygotowanie załadowanych dysz](../docs/NOZZLE_PAD_CALIBRATION.md) · [Zapisy R23](../docs/acceptance/INVENTURE_PAD_R23_2026-11-19.md)

**FULL with empty nozzles** uruchamia `PREP=EMPTY` i wykonuje przetarcie przy 100°C bez cofania filamentu. Oba warianty używają współrzędnych wejściowych, limitów PE12, prześwitu i tolerancji z próby R23. Przed startem potwierdź stan obu dysz oraz sprawdzoną geometrię tacki i dysz. Po pomiarze sprawdź wynik oraz powtarzalność T0 i użyj **Review / save PAD**. Karta pokazuje, kiedy STM32 potwierdzi zapis.

Podczas FULL karta **Tune → Temperatures** odczytuje temperatury i cele z aktywnego sterowania SERVICE. Przy gorącym przygotowaniu pokazuje osobne cele retrakcji T0 i T1, a po przetarciu cel pomiarowy 100°C. `INVENTURE_PAD_CALIBRATE ACTION=STATUS` zwraca też wybrany wariant i początkowe cele w polach `prep` i `hot_targets_c`.

**Nozzle alignment calibration** otwiera wspólny z OLED kreator wydruku i wyboru linii OEM XY. **Use PAD** oraz **Use OEM XY** wybierają zapisane wyniki po potwierdzeniu. OEM XY korzysta z wysokości T1 zapisanej w PAD. Otwarcie Tune wyświetla aktualny stan, a ruch uruchamia dopiero zatwierdzenie procedury. [Geometria pola i warunki przygotowania](../docs/NOZZLE_PAD_CALIBRATION.md)

| Zatwierdzony wynik | Zapis i wykorzystanie |
| --- | --- |
| **Nozzle alignment** według Zortraxa, **Yes / Save** na OLED albo `INVENTURE_NOZZLE_XY ACTION=APPLY` | Dwie poprawki XY z grzebieni. Klipper przelicza je z geometrii nominalnej 10,8 mm na przesunięcie karetki T1. |
| **FULL** na polach kontaktowych, `INVENTURE_PAD_CALIBRATE ACTION=SAVE` | Przesunięcie karetki T1 w X, Y i Z z potwierdzonego pomiaru PC14. To źródło wysokości T1 również wtedy, gdy aktywne jest fabryczne XY. |

Oba wyniki są dostępne po restarcie i mają wspólny numer rewizji. Każdy nowy zapis wybiera swoją metodę dla XY. `INVENTURE_NOZZLE_OFFSETS` odczytuje profil aktywny, zapisane wyniki obu metod, przesunięcie T1 użyte w druku i stan oczekującego zapisu. `INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=OEM` wybiera zapisane XY z grzebieni. `SOURCE=PAD` przywraca pełny wynik PC14. Przy pierwszym uruchomieniu z pustym dziennikiem host importuje zweryfikowany plik FULL i zachowane poprawki XY, jeśli są dostępne. Wybiera wynik FULL, którego używał poprzedni R30.

Po zatwierdzeniu zapis jest kolejkowany, dopóki STM32 nie ma bezpiecznego okna OFF, podobnie jak aktualizacja licznika godzin. **Saved and verified on MCU** oznacza, że host odczytał wynik z powrotem. Przy dłuższym oczekiwaniu na OFF na bezczynnej drukarce z wyłączonym grzaniem można wykonać `FIRMWARE_RESTART`. Klipper odzyska oczekujący zapis z zachowanej intencji. Przy wydruku T1 `PRINT_START` odczytuje i sprawdza aktualny profil przed Home XYZ. W obrębie zadania używa tych samych współrzędnych przy przełączeniach T0/T1, korekcji mesh oraz pauzie i wznowieniu. Pliki z geometrią pomiarów pozostają źródłem szczegółów PC14, w tym położenia pól do ponownego pomiaru mesh.

Jeżeli restart nastąpił przed zatwierdzeniem FULL, `INVENTURE_NOZZLE_OFFSETS ACTION=RECOVER_LOG RUN_ID=...` przywraca wynik do przeglądu z bieżącego `klippy.log`. Dla podanego przebiegu ta sama sesja w logu musi zawierać kompletny wynik FULL, zweryfikowaną tożsamość z `INVENTURE_INFO` i odczyt `INVENTURE_NOZZLE_OFFSETS` z oczekującym wynikiem. Host przelicza przesunięcie ze zmierzonych danych i sprawdza aktualną rewizję oraz wartości na tej samej płycie. Zapis nadal wymaga **Review / save PAD** i odczytu zwrotnego z MCU. Po utrwaleniu nowej kalibracji ponownie zmierz mesh.

W próbie z 2 grudnia 2026 gorący FULL `1c79d86f255d4e05b5633983480c333f` zakończył się wynikiem gotowym do zatwierdzenia po 37 min 35 s. Log potwierdza retrakcję po 4800 kroków E przy zadanych 230°C, gorące czyszczenie T0 i T1 oraz pomiar T0 → T1 → T0 po schłodzeniu do 100°C. Odczyt po tej próbie pokazał aktywną rewizję 1. Dziennik czekał na zapis 82 783 min z banku A, a STM32 zgłaszał bank B z niezmienionym stanem 82 780 min. Host w oknie OFF aktualizuje w oczekującej intencji bank i sumę ustawień przed zapisem. Liczbę minut zalicza po odczycie poprawnego wyniku z MCU. Inny od oczekiwanego stan licznika pozostaje błędem.

W tej samej sesji mesh przerwał bazowanie przed grzaniem przy 40,13°C. W SERVICE STM32 odcina część ułamkową i wymaga wentylatora F0 dopiero powyżej odczytu 40°C albo gdy działa grzałka. Host stosuje ten sam próg i zachowuje limit 10 s dla braku impulsów, gdy chłodzenie jest wymagane.

Wersja wymaga aplikacji **R30 z `INVENTURE_NOZZLE_OFFSETS_BANKS_ABI=1` i `INVENTURE_NVM_TIMER_RESUME_ABI=1`**. Po wgraniu `INVENTUR.IVB` przez InventureBoot 1.7 i powrocie do **Ready** uruchom `python3 trial/install.py --apply`. Host `4626751` już obsługuje ten format zapisu i po aktualizacji samego IVB może dalej pracować. `INVENTURE_NOZZLE_OFFSETS` pokazuje rozpoznaną pojemność Flash, rodzaj banków i wynik kontroli zapisu. Na V9 z 256 KiB i zapisaną kalibracją oczekuj `flash_kib: 256`, `backend: factory_AB`, `storage_status: 0`, `revision` co najmniej 1 i `pending: false`. [Aplikacja MCU](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/tree/artifacts/inventure-r30-nozzle-offsets)

Wcześniejsza wersja zgłaszała `status 7`, ponieważ przyjmowała 1 MiB Flash. Na V9 z 256 KiB offsety używają pary banków fabrycznych `0x08008000` i `0x0800C000` z zapisem w SRAM podczas bezczynności. Blok danych wykorzystuje 17 dwubajtowych rekordów ID 23–39. Zapis jest możliwy, gdy te rekordy są puste albo należą do poprawnego bloku kalibracji. Przed przełączeniem banku firmware sprawdza jego kompletną kopię, w tym minuty ID0 i wszystkie pozostałe ustawienia. Licznik czasu na tym samym MCU akceptuje teraz rozpoznaną pojemność 256 KiB. Jego aktualizacja przenosi również zapisane offsety. Wersja dla 1 MiB nadal czyta poprzedni dziennik w sektorze 11.

W logu drukarki z 1 grudnia pierwszy zapis offsetów zakończył się zapisem danych i zatrzymaniem harmonogramu z komunikatem `Rescheduled timer in the past`. Po pauzie Flash timer ADC odtworzył termin próbki ze starej podstawy czasu. Poprawka przesuwa podstawę czasu ADC razem z kolejką i wznawia SysTick przez pusty wpis, tak jak w M300. Limit oczekiwania na Flash korzysta z zegara rdzenia DWT, ponieważ TIM2 w R30 obsługuje kroki XY. Na skompilowanym ARM test odtwarza błąd poprzedniego obrazu, sprawdza 84 kombinacje przerwy, okresu próbkowania i przepełnienia zegara oraz limit oczekiwania w SRAM. [Obsługa powrotu po zapisie w M300](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/blob/d1616a9e7007b44dda2a737cc0297b7f66a77b63/mcu/SOURCE_MCU/tools/patch_upstream.py)

W modelu sprawdzono przerwania zapisu i kasowania banku, ponowienie po resecie, utratę odpowiedzi, konflikt z zajętym rekordem i zastosowanie obu metod przez `PRINT_START`. Osobna próba dwóch skompilowanych obrazów ARM odtwarza `status 7` na 256 KiB i potwierdza rozpoczęcie odczytu z banków A/B w poprawionej wersji. Odczyt przy pierwszym uruchomieniu, utrwalenie danych i ponowny odczyt na fizycznej drukarce wymagają potwierdzenia po instalacji.

## Pierwsza próba na płycie w Fluidd

Po aktualizacji uruchom `Inventure_R30_Pierwsza_Warstwa_T0.gcode` z listy plików. Plik automatycznie wykona Home i rozgrzeje T0. Do próby użyj tego samego załadowanego PLA i źródła ustawionego dla T0. Zapisz, przy którym Y zostaje ciągła linia. Wynik `INVENTURE_MODEL_FEED_STATUS` rozróżnia kroki E od startów podajnika i impulsów czujnika. Dziennik zapisuje również wysokość pierwszego zaplanowanego ruchu z dodatnim E.

Jeśli linia T0 na Y61 (Z0,25 mm) jest ciągła i trzyma się płyty, usuń próbkę i wgraj plik [Inventure_R30_PLA_Dual_PrintStart.gcode](Inventure_R30_PLA_Dual_PrintStart.gcode) do Fluidd. Przy obu załadowanych szpulach `INVENTURE_MODEL_FEED_STATUS` ma wskazywać `EXTERNAL` dla T0 i T1. Plik dual używa `PRINT_START` z `LOAD=0` i temperaturą 210°C dla obu dysz. Wykonuje Home, przygotowuje obie dysze nad koszem, drukuje sześć warstw w kolejności T0 → T1 → T0 i kończy przez `PRINT_END`.

W ostatnim logu próbki dual Klipper doszedł do `T1` i wrócił na `T0`. Zatrzymanie nastąpiło po podaniu Z1,00 w piątej warstwie ze stanem `EXTRUDER_JAM`. T0 miał sześć uruchomień doładowania, jeden dodatkowy impuls czujnika i ostatni budżet `-109` kroków przy `fault=0`. To jest potwierdzenie wysłanych kroków E oraz zarejestrowanego zapotrzebowania, bez pomiaru ilości PLA wypływającego z dyszy nad płytą. Przerwanie po wyczerpaniu budżetu pozostaje aktywne.

Zapis poziomowania podaje 138,310 mm od zwolnionej krańcówki PE12. Najnowsze Home podaje 139,277 mm od jej zadziałania. Zapisany odstęp pomiędzy tymi odniesieniami to 829 kroków, czyli około 1,034 mm. Po zrównaniu odniesień różnica wynosi około 0,067 mm. Ta arytmetyka nie jest pomiarem szczeliny na ścieżce druku.

## Kostka PLA 20 mm osobno na T0 i T1

OrcaSlicer 2.5.2 wygenerował [kostkę T0](Inventure_R30_Kostka20_PLA_T0.gcode) i [kostkę T1](Inventure_R30_Kostka20_PLA_T1.gcode) z identyczną geometrią. Każdy plik ma 100 warstw po 0,20 mm, dwie ścianki, cztery warstwy dna i góry, wypełnienie 15% i brim pod pierwszą warstwą. Środek obydwu kostek jest przy X67,5 Y67,5. Temperatura drukującej dyszy wynosi 210°C.

Po aktualizacji wybierz w Fluidd folder **R30** i plik **Inventure_R30_Kostka20_PLA_T0.gcode**. Instalator sprawdza SHA-256 i zapisuje obie kostki z GitHuba w tym folderze. Każda ma 222 670 bajtów. Po zakończeniu zdejmij kostkę i brim, a potem uruchom plik T1. Oba pliki wywołują `PRINT_START` z `LOAD=0` dla swojej dyszy. Home Z używa T0 w obu próbach. Po Home makro wybiera i przygotowuje dyszę wybraną dla tego pliku.

Oba pliki przeszły kolejno w jednej sesji Klippera z modelowanymi czujnikami, grzaniem i ruchem. Walidacja potwierdziła 3586 ruchów odkładania materiału dla każdej dyszy, 100 wysokości warstw, kierunek E i wyłączenie grzałek przez `PRINT_END`. Przyczepność pierwszej warstwy sprawdza wydruk na drukarce.

## Temperatura MCU i hosta

| Seria w Fluidd | Źródło i częstotliwość |
| --- | --- |
| **Host** | Czujnik CPU Orange Pi z `/sys/class/thermal/thermal_zone0/temp`. Standardowy `temperature_host` odczytuje milistopnie i pokazuje °C co sekundę. |
| **MCU** | Wewnętrzny czujnik STM32F207 na ADC1_IN16. Co 5 sekund Klipper otrzymuje wynik oparty na ośmiu próbkach z natywnego ADC. |

Odczyt MCU korzysta z nominalnej charakterystyki F207, 0,76 V przy 25°C i 2,5 mV/°C. To orientacyjna temperatura struktury układu. Firmware ustawia próbkowanie ADC1_IN16 na 480 cykli, czyli 16 µs przy zegarze ADC 30 MHz. Dla tej aplikacji limit okresu raportowania wynosi 15 s ze względu na okno zegara STM32. [Rozwiązanie M300](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/blob/3c578a9/HOST_TEMPERATURE_PL.md) · [Karta STM32F207, tabela 69](https://www.st.com/resource/en/datasheet/stm32f207vg.pdf#page=127)

Na postoju z wyłączonymi grzałkami wgraj obraz z karty FAT32 przez InventureBoot 1.7. Obok obrazu jest `SHA256SUMS`. Po uruchomieniu drukarki wykonaj `FIRMWARE_RESTART` w Fluidd, poczekaj na **Ready** i na Orange Pi uruchom `python3 trial/install.py --apply --temperatures` z tej wersji repozytorium. Instalator włącza dwa standardowe include nad `SAVE_CONFIG`. Przy zwykłej aktualizacji oba pliki są dostępne do osobnego włączenia. Jeśli CPU hosta znajduje się w innej strefie, ustaw `sensor_path` w `inventure_host_temperature.cfg`. [INVENTUR.IVB](../mcu/r30-panel2-temperature/INVENTUR.IVB)

Po uruchomieniu Klippera i odebraniu pierwszej próbki wpisz w konsoli Fluidd:

```gcode
INVENTURE_MCU_TEMPERATURE
```

`state=READY` oraz `sample_age` potwierdzają świeży pomiar. Przy utracie próbek wartość temperatury MCU staje się `null`. W `inventure_mcu_temperature.cfg` można ustawić napięcie odniesienia `adc_voltage` i zmierzoną korektę `temperature_offset`. `show_on_graph: False` pozostawia diagnostykę w konsoli. Aby wyłączyć pomiar, zakomentuj odpowiedni include w aktywnym `inventure_model_trial.cfg` i wykonaj `FIRMWARE_RESTART`.

Walidacja objęła dwie identyczne kompilacje ARM, zmianę ustawienia ADC1_IN16 w skompilowanym kodzie i 400 przebiegów procedury Z z transmisją UART. Klipper na konfiguracji testowej sprawdził oba obiekty wykresu, poprawne przeliczenie próbki, odczyt przez konsolę, przepełnienie zegara i odrzucanie starych próbek. Temperatury na fizycznej drukarce wymagają odczytu po aktualizacji.

## Kalibracja PID po zatrzymaniu na tachometrze

W R30 żądanie grzania dowolnej strefy komory uruchamia również F0. F0, F2 i F3 pracują podczas stygnięcia, także gdy powyżej 40°C pozostaje środkowy czujnik komory. MCU dalej nadzoruje sygnały tachometrów. `PID_CHAMBER SIDE=LEFT TARGET=45` i `PID_CHAMBER SIDE=RIGHT TARGET=45` stroją oddzielne strefy. Po ukończeniu obu pomiarów sprawdź wpisy w `PID_STATUS` i użyj `PID_SAVE`.

Jeśli restart skasował oczekujący wynik strojenia dysz, `trial/install.py --apply --nozzle-pid` przyjmuje sześć wartości z zakończonych prób tej drukarki w kolejności T0 Kp, Ki, Kd, potem T1 Kp, Ki, Kd. Instalator zapisuje je w kopii konfiguracji metodą Klippera, sprawdza ponowny odczyt i aktywuje razem z hostem. Na końcu `PID_STATUS` pokazuje oba regulatory dysz w trybie `pid`.

## Temperatura na ekranie głównym OLED

Cztery pola OLED pokazują dysze T0 i T1 oraz lewy i prawy bok komory. Każde pole zmienia liczbę, gdy świeży pomiar odchyla się o więcej niż 1,5°C od ostatniej wyświetlonej wartości. Brak ważnego odczytu od razu pokazuje `--`. W karcie **Chamber** Fluidd oraz w `INVENTURE_CHAMBER_STATUS` główna temperatura pochodzi ze środkowego czujnika PA4.

Histerezę cyfr można ustawić w sekcji `[inventure_display]` pliku `inventure_display.cfg` przez `temperature_hysteresis: 1.5`. Wartość `0` przywraca zwykłe zaokrąglanie. Podgląd OLED w Fluidd używa tej samej klatki co panel. Regulatory, zabezpieczenia i wykresy Fluidd korzystają z odczytów źródłowych.

## Nawigacja i ikony OLED R30

**Back** na ekranie **Main menu** wraca do ekranu statusu Klippera. W gałęziach **Klipper** i **Zortrax Inventure** wraca do poprzedniego menu z kursorem na pozycji, z której otwarto podmenu. Krótkie naciśnięcie **Power** również wraca o jeden poziom. Powrót z podglądu pliku zachowuje zaznaczony model i przewinięcie listy.

Zestaw zawiera 40 czteroklatkowych ikon w skali szarości SSD1322. Klipper używa aktualnego znaku i napisu z panelu M300 Classic. Ikony kategorii Inventure korzystają z fabrycznych kształtów r0323 z animowanym cieniowaniem. **Move the platform** pokazuje te same dwie pionowe strzałki w menu i na ekranie sterowania. Zestaw pozostawia oryginalne grafiki faz poziomowania, obsługi materiału i wyników procedur. [Źródło grafiki M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/d1616a9e7007b44dda2a737cc0297b7f66a77b63/host/klippy/extras)

Zmiana jest w hoście R30 i korzysta z istniejącego firmware MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR`. Podgląd OLED w Fluidd odbiera klatki z tego samego renderera.

## Menu materiału na OLED i w Fluidd

Na panelu wybierz **Zortrax Inventure → Material**. W Fluidd wpisz `INVENTURE_MATERIAL_MENU`. W obu miejscach **Model** oznacza T0, a **Support** oznacza T1. W trakcie zaparkowanej pauzy do tego menu prowadzi **Change material**.

| Pozycja dla wybranej dyszy | Działanie |
| --- | --- |
| **Unload the model material** / **Unload the support material** | Otwiera wyładunek ze źródła zapamiętanego dla tej dyszy. Przy źródle `UNKNOWN` wybierz **Unload from cartridge** lub **Unload from spool**. |

**Unload** na karcie Tool również otwiera potwierdzenie dla zapamiętanego źródła dyszy. Nazwa na ekranie pozwala sprawdzić, czy będzie to wyładunek kasety, czy szpuli. Przyciski obu źródeł są dostępne, gdy źródło jest jeszcze nieznane.
| **Load the model material** / **Load the support material** | **Load from cartridge** otwiera obsługę kasety. **Load from spool** od razu pokazuje materiały dla wybranej dyszy (17 dla T0, 5 dla T1). |

Po potwierdzonym zakończeniu OLED i Fluidd pokazują **Done** z dyszą i wykonaną czynnością. **OK** wraca do menu danej dyszy, a podczas pauzy do ekranu wydruku. Wznowienie wymaga osobnego **Resume**. **Cancelled** oznacza zatrzymanie przez operatora. **Failed** pokazuje przyczynę, np. filament nadal obecny na czujniku po wyładunku kasety. Diagnostyka odzyskiwania filamentu jest pod **Klipper → Diagnostics → Filament recovery**.

W oryginalnym firmware 1.6.1 r0323 drzewa materiału w gotowości i w pauzie zaczynają się pod `0x200002C0` i `0x200005B4`. Funkcje wyładunku T0 i T1 (`0x08016A50`, `0x08016ABC`) sprawdzają źródło przez `0x080148CC`. Funkcje wyboru szpuli przechodzą do katalogu przez `0x080175B0`. Cztery komunikaty poprawnego zakończenia używają tej samej ikony OLED 50 × 50 z deskryptora `0x0802DC10`. [Drzewo menu odczytane z r0323](../docs/validation/INVENTURE_OEM_MENU_R0323.json)

W logu z drukarki wyładunek kasety T1 miał wynik `success=true`, `terminal=UNLOAD`, pusty czujnik i `fault=0`. Pole `factory_transport_completed` opisuje ładowanie kasety i przy poprawnym wyładunku ma wartość `false`. R30 wyświetla wynik danej sesji na podstawie fazy i potwierdzenia odpowiedniego dla operacji.

## RFID w kasetach Model i Support

Na hoście R30, przy bezczynnej drukarce i wyłączonych celach grzania, uruchom `python3 trial/install.py --apply --rfid --fluidd-github`. Aktualizacja korzysta z dwóch kanałów UART w aplikacji MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224` w wariancie DIR. Przyciski **Cassette** w Fluidd i menu **Material** na panelu uruchamiają wspólną procedurę.

| Kaseta | Dysza i pozycja w menu |
| --- | --- |
| 0 | T0 · **Model** |
| 1 | T1 · **Support** |

Przy **Load** ekran potwierdzenia pokazuje materiał, kolor, długość z tagu i ewentualne ostrzeżenie o używanej kasecie. Host odczytuje tag ponownie przed rozpoczęciem ładowania. Błędny odczyt, materiał przypisany do drugiej dyszy albo podmiana kasety po wyświetleniu potwierdzenia zatrzymują ładowanie przed ruchem i grzaniem.

**Cassette → Unload** działa również po ręcznym wyjęciu kasety. Procedura korzysta z profilu ostatniego potwierdzonego ładowania danego toru albo z istniejących ustawień wyładunku tej dyszy. W zaparkowanej pauzie **Retract filament** pozwala wycofać resztę filamentu ekstruderem w ograniczonych porcjach. Zakończenie wyładunku nadal sprawdza zwolnienie czujnika wejścia.

`INVENTURE_CARTRIDGE_INFO` w konsoli Fluidd raportuje oba czytniki. `remaining_mm` to wartość odczytana z tagu. `effective_remaining_mm` uwzględnia zużycie od ostatniego zapisu. `stock_state` pokazuje stan rozliczenia, a `stock_write_error` ostatni błąd synchronizacji. Odczyt na postoju można wymusić przez `INVENTURE_RFID_SCAN CHANNEL=0` lub `CHANNEL=1`, a wynik pobrać przez `INVENTURE_RFID_WAIT` dla tego kanału.

W karcie **Tool → Cassette** widać materiał, kolor, UID i bieżący zapas dla T0 i T1. OLED pokazuje te dane w **Diagnostics → RFID / material**, a podczas zadania pokazuje pozostałą długość w menu wydruku. **Loaded** wraca po restarcie po odczycie zgodnego UID i danych tagu oraz potwierdzeniu filamentu na wejściu danego toru z ustawionym źródłem **Cassette**. Jeżeli po aktualizacji filament jest już w torze, przed pierwszym drukiem z `LOAD=0` wykonaj jedno potwierdzone ładowanie w nowej wersji.

Podgląd **Tool** utrzymuje stałą wysokość kart i zachowuje ostatni rozpoznany tag podczas przerw w skanowaniu. **Last RFID read** oznacza dane z potwierdzonego ładowania w tym torze. Dwa kolejne wyniki bez wykrytego tagu czyszczą dane kasety. Procedury ładowania i diagnostyka surowego wejścia korzystają ze świeżych odczytów.

Host wybudza oba czytniki sekwencją startową r0323. Firmware OEM wysyła 24 bajty z `0x08027556` przez funkcję `0x0801C260`. Następnie klient sprawdza potwierdzenie i odpowiedź czytnika. `MODULE_SELFTEST: ACK_TIMEOUT` oznacza brak potwierdzenia przed odczytem kasety, a `NO_TAG` oznacza odebraną odpowiedź czytnika z zerem wykrytych tagów. R30 zezwala na cztery ponowienia aktywacji pasywnej w jednym poleceniu. Pole `uart` pokazuje ostatnie liczniki wysłanych i odebranych bajtów oraz błędów ze STM32. `INVENTURE_SENSORS` wymusza świeży odczyt obu liczników.

Przed `PRINT_START` host porównuje dostępny zapas każdej używanej kasety z poleceniami E w sprawdzonym pliku. Uwzględnia tryb względny i bezwzględny, `G92 E`, przepływ `M221`, purge przy zmianach dyszy i rozbieg. Rezerwa załadunku dotyczy tylko toru, który wykona załadunek. Brak zapasu jest raportowany w milimetrach przed grzaniem, ładowaniem i Home. Gdy ruch E pochodzi z nierozpoznanego makra, zadanie kasetowe zgłasza numer linii. Szpula zewnętrzna nie wymaga odczytu RFID.

Podczas zadania host odejmuje postęp E raportowany przez MCU i rozlicza cofnięcie z następującym po nim powrotem filamentu. Liczy też odpad z potwierdzonego automatycznego ładowania przy starcie i po wymianie w pauzie. Na postoju aktualizuje pełne milimetry w bloku 8 tego samego tagu i potwierdza zapis odczytem. Ułamek milimetra oraz oczekujący zapis pozostają w `inventure_cartridge_stock.json` obok konfiguracji. `stock_writeback: False` w sekcji `[inventure_rfid]` zostawia rozliczenie na hoście. Jeżeli przerwanie zasilania uniemożliwi odczyt ostatnich wykonanych kroków albo tag otrzyma inne saldo poza tym hostem, **Stock unavailable** wskazuje kasetę do weryfikacji.

Po twardym zatrzymaniu `stock_state=interrupted` oznacza, że końcowe zużycie filamentu pozostaje nieznane. Przy bezczynnej drukarce odczytaj UID przez `INVENTURE_CARTRIDGE_INFO`. Potwierdź pozostającą długość albo jej dolną granicę na podstawie znanego zużycia. Wstaw UID tej kasety i długość w pełnych milimetrach.

```text
INVENTURE_RFID_RECONCILE CHANNEL=0 EXPECTED_UID=<UID> REMAINING_MM=<mm> ACK=CONFIRM_CASSETTE_STOCK
```

`CHANNEL=0` wybiera T0, `CHANNEL=1` wybiera T1. Host ponownie odczytuje tag, sprawdza jego UID i ostatnie znane saldo. Przed komunikatem **Confirmed stock** zapisuje korektę w dzienniku tej kasety. Jeżeli włączono `stock_writeback`, następny odczyt na postoju synchronizuje saldo z tagiem. Po komunikacie **Confirmed stock** można ponownie wybrać plik. Start sprawdza obie kasety zgodnie z wymaganiami zadania.

Walidacja offline obejmuje oba kanały UART, ponowny odczyt zapisu, utratę odpowiedzi po zapisaniu bloku, zatrzymanie startu przy niedoborze każdej z kaset, pauzę i wymianę, anulowanie, odtworzenie przypisania po restarcie i podmianę UID. Fizyczne rozliczenie i zapis na tagu pozostają do potwierdzenia na drukarce. [Kontrakt RFID r0323](https://docs.google.com/document/d/1NxKjQNQI4MHO8H4edeEllUeTHRuLGlI8/edit)

## Filament w karcie Tool

Fluidd domyślnie tworzy przyciski `T0` i `T1` z poleceń zmiany dyszy. W wersji R30 karta **Tool** pokazuje dla każdej dyszy dwa wiersze, **Cassette** i **Manual spool**, z przyciskami **Load** i **Unload**. Z pliku Orca Klipper wykonuje `PRINT_START` i kolejne polecenia zmiany dyszy `T0` oraz `T1`.

| Wiersz | Load | Unload |
| --- | --- | --- |
| **Cassette** | Potwierdza wybraną dyszę i temperaturę, po czym uruchamia istniejące ładowanie L1–L4. Po sukcesie zapisuje dla tej dyszy źródło kasetowe. | Otwiera potwierdzenie i uruchamia wyładunek U0–U3. |
| **Manual spool** | Otwiera katalog materiałów dla wybranej dyszy. Potwierdź temperaturę, a potem wypływ filamentu. | Otwiera ustawienie temperatury i cofa E o maksymalnie 100 mm. Potwierdź ręczne wyjęcie filamentu. |

Przy bezczynnej drukarce po zakończeniu automatycznej sekwencji kasetowej użyj **Finish / heaters off** w Fluidd albo na OLED. Dostępne są też porcje **Feed 5 mm** i **Retract 5 mm**. Podczas ruchu wydruku przyciski serwisowe są blokowane. Po anulowaniu potwierdzenie z poprzedniego okna traci ważność.

Na postoju wybierz dyszę przyciskiem **Select T0** lub **Select T1**. W **Extrude Length** możesz wpisać od 0,1 do 100 mm. **Extrude** i **Retract** są dostępne po osiągnięciu przez aktywną dyszę skonfigurowanego `min_extrude_temp`. Temperaturę ustawiasz w polu **Extruder 0** lub **Extruder 1**. Wybór dyszy i ręczne ruchy E nie zmieniają tej nastawy. Dla kasety z filamentem na wejściu podawanie używa istniejącego trybu na żądanie, a cofanie trybu cofania kasety.

Jeśli filament był załadowany przed restartem, przed rozgrzaniem wybierz **Select T0** lub **Select T1** w karcie **Tool** i potwierdź wybór. W konsoli tę samą procedurę uruchamia np. `INVENTURE_PROCEDURE ACTION=SELECT TOOL=T1 SPEED_PROFILE=OEM`. Mechaniczny wybór ustawia również dyszę dla ręcznego ruchu w Fluidd. Pole **Extrude Length** korzysta z konfiguracji Klippera.

Po pobraniu aktualnego commita gałęzi R30 uruchom na Orange Pi `python3 trial/install.py --apply --fluidd-github`. Instalator pobierze przypięte archiwa karty Tool z GitHuba i sprawdzi ich SHA-256 przed aktywacją. Aktualizuj przy bezczynnej drukarce i wyłączonym grzaniu. Gdy na hoście jest kilka witryn Fluidd, podaj właściwy katalog przez `--fluidd-root`. Po komunikacie **Ready** odśwież Fluidd. Aktualizacja korzysta z MCU R30 zgodnego z PANEL2. [Build Fluidd](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/tree/b51d914967c2a99318ac7037c808dabef8092094)

## Opuszczenie stołu po restarcie lub po błędzie wydruku

Gdy Klipper pokazuje **Ready**, w Fluidd wybierz makro **INVENTURE_PLATFORM_DOWN** lub wpisz `INVENTURE_PLATFORM_DOWN DISTANCE=20 SPEED=3`. Potwierdź **Yes / Start**. Na OLED wybierz **Maintenance → Move the platform**. Przytrzymaj górny lub dolny przycisk. Jedno przytrzymanie uruchamia jeden ciągły przejazd. Po puszczeniu przycisku lub utracie świeżych odczytów host zatrzymuje wysyłanie kroków. MCU nadzoruje dolną krańcówkę PE12 lub kontakt dyszy PC14 przy podnoszeniu. Oba kierunki są dostępne przed bazowaniem. Środkowy przycisk zamyka ekran. Makro **INVENTURE_MOVE_PLATFORM** otwiera ekran na OLED i w Fluidd, gdzie kliknięcie Up lub Down wykonuje pojedynczy ruch 1 mm. Ikona ekranu ruchu pochodzi z deskryptora OEM 0x0802F668 wskazanego przez procedurę r0323 (0x08016434, rekord 0x08036AE8). Podczas wydruku i pauzy ruchem zarządza procedura wydruku.

Aby opuścić stół do dolnego położenia, na OLED przytrzymaj dolny przycisk, a w makrze INVENTURE_PLATFORM_DOWN podaj `DISTANCE=150 SPEED=3`. MCU obserwuje fizyczną krańcówkę **PE12** podczas ruchu. Gdy krańcówka jest już aktywna, ponowne potwierdzenie kończy się bez kroków. Przy zbazowanej osi Klipper dodatkowo respektuje skonfigurowane maksimum Z. Przy nieznanej pozycji przejazd do krańcówki ma limit 150 mm. Po takim ruchu Z zachowuje status niezbazowanej osi. W stanie **Shutdown** najpierw usuń przyczynę błędu i przywróć **Ready**.

## Pauza i wznowienie wydruku

1. Wybierz **Pause** w Fluidd lub na OLED. Klipper zapisze pozycję oraz stan G-code, cofnie 1 mm filamentu w rozgrzanej dyszy i opuści stół o co najmniej 5 mm, do Z co najmniej 20 mm, jeśli pozwala zakres osi. Potem użyje trasy serwisowej nad kosz. Jeśli Z nie daje wymaganego prześwitu, wydruk pozostanie w pauzie, a obsługa filamentu będzie niedostępna.
2. Po komunikacie **Parked over the waste bin** użyj przycisków **Tool** w Fluidd lub **Change material** na OLED. W **Change material** wybierz **Model** lub **Support**, następnie wyładunek lub ładowanie. Podczas ładowania wskaż kasetę albo szpulę. Szpulę obsługuj porcjami do 20 mm. Kaseta korzysta z sekwencji L1–L4 i U0–U3. Po załadowaniu potwierdź wypływ, a po wyładowaniu potwierdź wyjęcie filamentu. Klipper sprawdzi czujnik wejścia i po załadowaniu wyczyści dyszę.
3. Wybierz **Resume**. Klipper przywróci drukującą dyszę i temperaturę, sprawdzi wejście filamentu oraz tryb AUTO przy druku z kasety, wróci najpierw w XY i dopiero potem w Z. Kontynuuje z zapisanego miejsca w tym samym pliku. Jeśli tor używany w pliku został wyładowany, przed wznowieniem załaduj filament i potwierdź wypływ.

Podczas pauzy punkt odniesienia osi zostaje zachowany. Serwis wymaga osadzonej płyty i kosza. Drzwi i klapa są sprawdzane tylko przy **Door lock → Enabled**. Stan pauzy można odczytać poleceniem `INVENTURE_PAUSE_MATERIAL ACTION=STATUS`. `CANCEL_PRINT` kończy wydruk także w trakcie pauzy.

Gdy podczas drukowania skończy się filament na szpuli, Fluidd i OLED pokazują **T0 filament runout** lub **T1 filament runout**. Klipper zapisuje pozycję następnej niewykonanej komendy, opuszcza stół i parkuje drukującą dyszę nad koszem. Na ekranie tej dyszy można wybrać **Spool unload/load** albo **Cassette unload/load**. Po załadowaniu potwierdź **Filament is flowing** i wybierz **Resume**. Dla kasety z nieznanym stanem zapasu i pustym wejściem komunikat brzmi **filament missing**.

Odtwarzanie w Klipperze sprawdza pauzę bez wymiany, wymianę szpuli i kasety, obsługę drugiej dyszy, niewystarczający prześwit i anulowanie. Przy wznowieniu porównuje uchwyt pliku, pozycję w pliku, XYZ, dyszę oraz logiczne E. Ruch stołu, parkowanie i podawanie filamentu sprawdza następnie próba na drukarce.

## Ręczna obsługa szpuli

Przyciski **Load** i **Unload** kasety i szpuli używają temperatury, którą ustawisz dla T0 lub T1 w głównym oknie Fluidd. Zasada działa też podczas pauzy. Gdy nastawa wynosi 0°C lub pochodzi z pliku wydruku, menu korzysta z ustawień serwisu lub profilu materiału. Okno potwierdzenia pokazuje temperaturę operacji. Po zmianie nastawy przed startem menu pokazuje ją do ponownego potwierdzenia.

Wybierz **Material → Model/Support → Load the model/support material → Load from spool** na OLED. W Fluidd to samo menu otwiera `INVENTURE_MATERIAL_MENU`. Dla szpuli dowolnego materiału wybierz **External** dla T0 lub **External Support** dla T1. Gdy nie ustawisz temperatury w Fluidd, menu pokazuje temperaturę zapisaną dla danego toru albo domyślne 210°C dla tej opcji. **Set temperature** pozwala wtedy wskazać temperaturę filamentu. Makro konsoli przyjmuje własny parametr `TEMP`.

```gcode
INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210
```

Dla drugiego toru wykonaj `INVENTURE_LOAD_SPOOL TOOL=T1 TEMP=210` po zakończeniu T0. Gdy pojawi się **Loading material**, poprowadź filament przez prowadnicę do ekstrudera. Po zobaczeniu wypływu naciśnij środkowy przycisk OLED na **Filament is flowing** albo wybierz ten przycisk w Fluidd. Po zatrzymaniu E pojawia się **Hot nozzle**. Usuń wytłoczony materiał i potwierdź **Material removed**. Po powrocie głowicy nad kosz host zapamiętuje źródło `EXTERNAL` dla wybranego toru. `INVENTURE_SPOOL_LOAD ACTION=STATUS` pokazuje bieżącą fazę, identyfikator sesji i wysłane kroki E przeliczone na nominalną długość. Przycisk **Cancel** zatrzymuje procedurę i wyłącza grzanie.

Sekwencję oparto na r0323 `0x08014800` i `0x080149B0`. Po przygotowaniu pozycji, wyborze dyszy i nagrzaniu używa punktu przedniego 12 dla T0 lub 13 dla T1, przeliczonego do istniejącej ramy SERVICE. W trakcie podania pracuje tylko E z prędkością około 3 mm/s i limitem 250 mm. Wyczerpanie limitu bez potwierdzenia wypływu kończy sesję błędem. Trasa powrotna prowadzi przez punkt boczny 10 dla T0 lub 9 dla T1, a potem nad kosz. Przy włączonej globalnej blokadzie drzwi dostęp do usunięcia resztki następuje po potwierdzonym wyłączeniu grzania i napędów oraz zwolnieniu zamków. Po zamknięciu drukarka ponownie bazuje osie przed przejazdem nad kosz. [Instrukcja montażu szpuli](https://support.zortrax.com/spool-holder-installation/)

Wyładunek korzysta z tej samej trasy serwisowej. Osobna ścieżka r0323 zaczyna się pod `0x080148DC` i używa cofania E z limitem 100 mm. W karcie **Tool → Manual spool → Unload** albo na OLED pod **Material → Model/Support → Unload the model/support material** sprawdź temperaturę w potwierdzeniu. Gdy filament się cofnie, wybierz **Stop retracting** albo poczekaj na koniec odcinka. Następnie wyjmij filament i wybierz **Filament removed**. W konsoli polecenie `INVENTURE_UNLOAD_SPOOL TOOL=T0 TEMP=210` rozpoczyna tę samą sekwencję przy 210°C.

Przy **Door lock → Enabled** OLED i Fluidd proszą o zamknięcie przednich drzwi i górnej klapy przed potwierdzeniem **Material removed** lub **Filament removed**. Przy **Disabled** obie procedury szpuli pomijają ten warunek od startu do powrotu głowicy nad kosz. Oba ustawienia wymagają prawidłowo osadzonej płyty i kosza.

Model odpowiedzi MCU w `replay_spool.py` sprawdza oba tory przez zainstalowany Klipper. Odtwarza komendy z Fluidd i wybór na wyrenderowanym OLED, oba przyciski potwierdzenia, kierunek E, wyłączone podajniki kaset i zapis źródła po ukończeniu. Obejmuje pełny załadunek i wyładunek z otwartymi osłonami przy **Disabled**, a przy **Enabled** sprawdza odmowę ruchu i wznowienie po zamknięciu osłon. Wstrzyknięte scenariusze obejmują anulowanie, limit drogi, utratę grzania, upływ czasu oczekiwania i użycie przycisku ze starej sesji. Wypływ filamentu i dojazd do punktów z przodu wymagają próby na drukarce.

## Orange Pi

### Prędkości dojazdów w procedurach

Domyślne żądania w pliku `inventure_motion.cfg` są w mm/s.

```ini
[inventure_travel]
xy_travel_speed: 60
z_lift_speed: 20
```

Instalator podnosi wcześniejsze standardowe limity `[printer]`
z 30 na 60 mm/s w XY i z 8,3 na 20 mm/s w Z. Zachowuje indywidualnie
ustawione limity, przyspieszenie Z i własny plik ruchu. Podmienia też
nieedytowaną poprzednią wersję pliku z ustawieniem Z AUTO.
AUTO wyznacza nastawę Z jako mniejszą z prędkości bazowania
`[stepper_z] homing_speed` i zgrubnej `[inventure_native_z] coarse_speed`.
W konfiguracji referencyjnej jest to 8 mm/s. Po zmianie wpisów wykonaj
`RESTART` i odczytaj `INVENTURE_MOTION_STATUS`.

Szybkie odcinki XY obsługi materiału w trybie OEM używają limitu z tego
pliku i własnego toru ruchu MCU. Zjazd do ZMAX nadal kończy PE12.
Wolne odcinki mające kontakt z krańcówką XY, selektorem, szczotką lub
polem pomiarowym zachowują własne profile. Szczegóły i zakres prób są
w [raporcie przejazdów](../docs/INVENTURE_Z_TRAVEL_2026-12-05.md).

Po przerwanym serwisie głowicy sprawdź montaż dyszy i osłony. Jeśli menu Hotend maintenance oczekuje na „Nozzle and cover fitted”, potwierdź montaż na drukarce przed restartem. Po zakończeniu procedur wykonaj `FIRMWARE_RESTART` w Fluidd i poczekaj na `Ready`. Instalację uruchom przy bezczynnej drukarce, z wyłączonymi celami grzania. W pobranej wersji repozytorium wykonaj poniższe polecenie.

    python3 trial/install.py --apply

Instalator przyjmuje bazowy host R30 lub zainstalowaną próbę dual, w tym wersję `9f792c7caa09` z `PRINT_START`. Uruchamia walidację na kopii aktywnej konfiguracji. Używa osobnego katalogu Klippera, osobnego głównego pliku konfiguracji i tych samych plików stanu drukarki. W razie błędu aktywacji przywraca poprzednie ustawienia usługi. Oczekiwany komunikat końcowy zawiera `Ready` i `inventure_model_trial.cfg`. Do powrotu do bazowego hosta R30 użyj poniższego polecenia na bezczynnej drukarce.

    python3 trial/install.py --restore --apply

Podczas walidacji konsola podaje wyniki `PASS` dla konfiguracji, symulacji druku, ładowania ręcznego, OLED i oświetlenia komory. Ślady symulowanych awarii trafiają do `offline-validation.log` w katalogu danej próby pod `~/inventure-installations/`. Jeśli test zakończy się błędem, instalator wypisze `FAIL` i wynik tego testu, a następnie przerwie instalację przed aktywacją. Polecenie `python3 trial/install.py` wykonuje samą walidację. [Audyt OLED R30](../docs/INVENTURE_OLED_MENU_R30.md) · [Instrukcja R30-PANEL2](../docs/INVENTURE_PANEL_R30.md)

### Porządki po aktualizacjach R30

Jeśli Fluidd pokazuje `Supplied path (...) for (docs) is invalid`, uruchom na Orange Pi `python3 trial/install.py --cleanup`, aby zobaczyć wykryte kopie kodu i liczbę ostrzeżeń. Przy bezczynnej drukarce zastosuj porządki poniższym poleceniem.

    python3 trial/install.py --cleanup --apply

Polecenie uzupełnia katalog `docs` działającego Klippera, odświeża Moonrakera i potwierdza rejestrację właściwej ścieżki. Aktywna instalacja, wersja z zapisu powrotu, bazowy R30 oraz pliki ustawień i kalibracji pozostają dostępne. Zbędne kopie `model-runtime` są zastępowane sprawdzonymi archiwami `model-runtime.tar.gz` w ich dotychczasowych katalogach. Logi i kopie konfiguracji pozostają obok. Aby odtworzyć zarchiwizowany katalog, wykonaj w jego katalogu nadrzędnym `tar -xzf model-runtime.tar.gz`. Normalna instalacja tworzy `docs` przed uruchomieniem nowego Klippera.

Polecenie `python3 trial/install.py --cleanup --purge-archives` pokazuje ścieżki i rozmiary starych archiwów kodu R30 przewidzianych do usunięcia. Dodanie `--apply` usuwa je trwale. Instalator uwzględnia odwołania z konfiguracji i zapisów powrotu oraz sprawdza metadane archiwum. Logi, ustawienia i kopie konfiguracji nadal są w katalogach instalacji.

## Poprzednia próba dual w Fluidd

`Inventure_R30_PLA_Dual.gcode` zawiera próbkę 24 × 24 × 1,2 mm. Sześć warstw po 0,20 mm, trzy obrysy i 15 mm/s przy 210°C dla obu PLA. Kolejność warstw to T0, T0, T1, T1, T0, T0. Poniższa procedura dotyczy tego starszego pliku.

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

Host używa istniejącego generatora FactoryProgram dla pozycji kosza, dźwigni, purge, czyszczenia i powrotu. Ruch serwisowy jest ograniczony do 20 mm/s, purge i czyszczenie do 15 mm/s, a nacisk dźwigni do prędkości OEM. Przy przełączeniu silnik E jest odłączany po opróżnieniu kolejki, a odtworzenie ruchu z offsetem następuje po zakończeniu przejazdu dźwigni. Pozycja dźwigni jest wnioskowana z ukończenia trasy. Drukowy E i Z obsługuje Klipper. Nadzór źródła i obsługa sygnału doładowania aktywnej kasety korzystają z JamMonitor i MCU. Błąd monitora zatrzymuje próbę.

Offset zastosowany do ruchu karetki i stołu przy T1 wynosi X −10,950, Y +0,451562 i Z +1,635287 mm. Host sprawdza identyfikację pliku kalibracji. Rutynowa kalibracja przy uruchamianiu pliku nie jest wymagana.

## Wyniki przed próbą fizyczną

Na konfiguracji użytkownika sprawdzono odczyt obu grzałek i powiązania wszystkich trzech wentylatorów termicznych z T1. Klippy w trybie file-output wczytał słownik R30, skonfigurował MCU i doszedł do INVENTURE_UI_READY. Odtworzenie pliku przez interpreter R30 z modelowanymi czujnikami, temperaturami, odpowiedziami kaset i ruchem przeszło przez 72 odcinki odkładania materiału. Test stosował rzeczywisty kod wyboru kolejki E, zmiany polaryzacji, limitów kinematyki i przeliczania offsetu. Sprawdzono brak Home, przerwanie nacisku na T1 i utratę filamentu. Sprawdzono operacje instalatora na kopii plików, także przywrócenie po symulowanym błędzie startu i ręczny powrót do bazowego hosta. Rzeczywiste podanie filamentu, trafienie dźwigni i wysokość wydruku wymagają obserwacji na drukarce.

Powtórzony test pliku używa rzeczywistego monitora kaset i modelu odpowiedzi MCU. Wycieranie T0 przechodzi po utracie pojedynczej odpowiedzi, pełny plik wykonuje oba przełączenia i raportuje modelowane doładowanie T0 oraz T1. Brak wszystkich odpowiedzi w oknie oraz zgłoszenie zacięcia zatrzymują próbę przed pierwszą warstwą z osobnym komunikatem. Testy kodu C na modelu rejestrów MCU przeszły także dla warunków zapotrzebowania obu kaset. Instalator sprawdzono przy aktualizacji pierwszej próby i przywróceniu bazowego hosta.

`PRINT_START` sprawdzono od polecenia `SDCARD_PRINT_FILE` do ostatniej linii `PRINT_END` w przypiętym Klipperze z modelowanymi czujnikami, ładowaniem i ruchem. Scenariusze obejmują T0, start fizycznie z T1, obie kasety, przerwany start, brak filamentu, błąd procedury ładowania i zwykłe ruchy retrakcji z Orca. Limit pojedynczej retrakcji w profilu próbnym wynosi 5 mm. Ograniczenie E do 10 mm/s odpowiada 9600 impulsom na sekundę przy 960 krokach/mm. Ostatecznej oceny linii dokonuje operator na płycie.
