# Przerwanie rozbiegu wydruku Dual, 14 grudnia 2026

## Drukarka przed poprawką

| Pozycja | Obserwacja |
|---|---|
| Zadanie Moonrakera | `00002D`, `klippy_shutdown`, plik `Inventure_R30_Kostka20_T0_T1_Inventure_1_0p10.gcode` |
| SHA-256 pliku | `4bac5309d407e0e0649b4621086c74dfa74ea3d53021449436546bc15354c670` |
| Host | `2f99947b993ca44817d1f0b6cbf300727b4bb860`, runtime `model-20261214T091118213907/model-runtime` |
| MCU | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c` |
| Etap | **FAIL** około 09:32:55 UTC. Zewnętrzne źródła T0 i T1. Linia T1 zakończona, linia T0 przerwana w `PRINT_START`, SD na bajcie 6618 kopii roboczej. |
| Odczyty UART | `161937.398209 status fault=0`, `161937.398319 inputs raw=1992`, `161937.648328 status fault=0`, `161937.648443 inputs raw=1992`, `161937.654416 emergency_stop` (wysłanie przez host). |
| Home | PC14 uzyskał referencję 139,442643 mm od dolnego wyłącznika. Home zakończył się na Z10. Czyszczenie T0 przed kontaktem PC14 i późniejsze przetarcie po podaniu filamentu pełnią odrębne funkcje. |

## Odtworzenie programowe

**PASS.** W symulacji użyto pliku operatora, załadowanych szpul, modelowanego Home z przekazaniem na Z10 i modelowanego MCU. Na poprzednim hoście wywołanie monitora z czasem rozpoczęcia przebiegu timera o 6 ms wcześniejszym od nowego odczytu odtworzyło `T0 prime line: Filament monitor T0 MONITOR_ERROR`. Poprawka oblicza wiek próbek według zegara monotonicznego po pobraniu znaczników czasu. Rozłączenie MCU, jego błąd oraz przekroczenie limitu świeżości nadal przerywają nadzór.

Po podaniu i przetarciu nad koszem głowica przechodzi prosto nad zweryfikowaną linię. Po pierwszej kresce w Dual następna dysza może być wybrana bez powrotu do punktu początkowego. Host oddaje plik na pierwotnym XY. Jeżeli pierwszym ruchem przestrzennym jest jednoznaczne absolutne Z do 3 mm, stół może pozostać na prześwicie 3 mm do wykonania tego polecenia. Przy ruchu względnym, pauzie, zmianie narzędzia lub nieznanym poleceniu obowiązuje oryginalny punkt przekazania.

| Pomiar programowy dla tego pliku | Poprzedni host | Poprawka |
|---|---:|---:|
| Niezerowe ruchy po Home do zakończenia PRINT_START | 55 | 50 |
| Droga XY po Home do zakończenia PRINT_START | 2144,97 mm | 2117,64 mm |
| Droga Z w tym samym oknie | 75,53 mm | 68,53 mm |
| Końcowe przekazanie i pierwszy ruch slicera | Z10 → Z0,7 | Z3 → Z0,7 |
| Warstwy odtworzone z pliku | 102 | 102 |
| Ruchy odkładające materiał modelu (T0/T1) | 3780 | 3780 |

Porównanie kolejnych numerów narzędzi, końców ruchów XYZ i przyrostów E w modelu, z dokładnością 0,000001 mm, dało identyczny wynik. Wliczając pierwsze polecenie Z slicera, droga stołu zmniejszyła się o 14 mm. Porównanie pomija ruchy wewnętrzne bazowania, które w tej próbie było modelowane. Obie kreski oraz mechaniczne procedury wybieraka i szczotki zostały zachowane. Akceptacja sprzętowa wymaga ponownego wydruku.

## Walidacja i wdrożenie na Orange Pi

Stan z 2026-12-14T10:10:12.649299+00:00. [Commit 81c3a8d34d198f7cc339278eccafc337cb47e3da](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/81c3a8d34d198f7cc339278eccafc337cb47e3da) · [GitHub Actions SUCCESS](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49258013257).

| Próba | Wynik | Dowód |
|---|---|---|
| Odtworzenie wyłączenia na poprzednim hoście | PASS | Dwie szpule zewnętrzne, druga linia rozbiegowa, czas timera 6 ms wcześniejszy od odbioru wejść. Poprzedni kod wysłał T0 MONITOR_ERROR. |
| Pełny plik w symulacji | PASS | 102 warstwy. W drugim przebiegu z wysokościami zapisanego mesha −37, 23, 0, −41, 21 kroków i wektorem PAD rewizji 2 wszystkie 3780 ruchów odkładających materiał pokryło się przed i po poprawce. |
| Walidacja lokalna i CI | PASS | 11 grup offline na Orange Pi i 1136 testów jednostkowych w CI. Wszystkie trzy zadania R30 na GitHubie zakończone sukcesem dla wskazanego SHA. |
| Instalacja oraz uruchomienie usług | PASS | Instalator projektu uruchomiony jako klipper. Klipper, Moonraker i nginx aktywne. Moonraker zgłosił Ready, MCU RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c, fault=0. |
| Tożsamość procesu | PASS | PID 179490, runtime `/home/klipper/inventure-installations/model-20261214T100311719410/model-runtime`, główna konfiguracja `/home/klipper/printer_data/config/inventure_model_trial.cfg`. 928 plików zgodnych z lokalnie zweryfikowanym runtime. |
| Kalibracje i ustawienia | PASS | Porównano 29 aktywnych plików konfiguracji, w tym zapis Klippera, PID, mesh, PAD i ustawienia narzędzi, a także zapisany stan, źródła obu szpul i preferencje Fluidd. Mesh `inventure_pads`. |
| Polecenia hosta po restarcie | PASS | INVENTURE_VERSION, INVENTURE_NOZZLE_OFFSETS, INVENTURE_OLED_STATUS. Partycja OLED `OEM-R0323-KLIPPER-20261211`. |
| Rozbieg i zmiany dysz | PASS | Zadanie 00002E przeszło obie kreski oraz obie zmiany narzędzia. Wynik wydruku poniżej. |

Poprzedni runtime jest dostępny na hoście. Kopia poprzedniego ustawienia systemd znajduje się w `/home/klipper/inventure-installations/model-20261214T100311719410/previous-service.conf`. Lokalna kopia konfiguracji i logów została wykonana przed zmianą. Pełny manifest CI różni się od lokalnego w pliku zależnym od architektury `klippy/chelper/c_helper.so`.

W dzienniku Moonrakera przy zatrzymaniu starego procesu o 10:09:57 UTC wystąpił pojedynczy `ConnectionResetError` podczas zamykania jego gniazda Unix. Moonraker ponownie połączył się z nowym Klipperem, odczytał stan Ready i obsłużył wszystkie trzy polecenia diagnostyczne. W nowej sesji Klippera po uruchomieniu nie wystąpiło przejście do shutdown.

## Próba fizyczna dwóch kolorów

| Etap | Wynik | Dowód |
|---|---|---|
| Rozbieg T1 i T0 | PASS | 14 grudnia 2026, zadanie Moonrakera 00002E, te same źródła i plik co w przerwanej próbie. Współrzędne dysz po uwzględnieniu PAD to X58 Y9 oraz X58 Y6. Monitor nie wywołał zatrzymania. |
| Zmiana na warstwie 33 | PASS dla wykonania polecenia | 2026-12-14T10:38:20+00:00, T0 → T1 w trybie P1. Klipper kontynuował SD na T1. |
| Powrót na warstwie 73 | PASS dla wykonania polecenia | 2026-12-14T10:51:57+00:00, T1 → T0 w trybie P1. W kontrolnym odczycie po zmianie `homing_origin` wynosił (0, 0, 0). |
| Geometria i jakość detalu | FAIL, obserwacja operatora | Podczas drukowania części kolorem T1 wystąpił boczny uskok i podniesienie względem T0. Po powrocie na T0 operator zaobserwował zerwanie warstwy T1 i zażądał anulowania. Kierunek i wielkość uskoku nie zostały zmierzone. |
| Zakończenie | Anulowano | 2026-12-14T10:55:42+00:00, warstwa 75 z 102, historia `cancelled`. Moonraker rozliczył 1004.15 mm filamentu. Po wykonaniu Cancel oba cele dysz wynosiły 0°C, pauza zakończona i SD nieaktywne. W 595 próbkach MCU zgłaszało fault=0. |

Zadanie wykonał host `81c3a8d34d198f7cc339278eccafc337cb47e3da`. FULL PAD z 2 grudnia (przebieg `1c79d86f255d4e05b5633983480c333f`) zmierzył zwolnienie PC14 dla T0/T1/T0 przy 139,332294 / 137,710723 / 139,362219 mm od PE12. Różnica po ponownym wyborze T0 wyniosła −0,009375 / −0,004688 / +0,029925 mm w XYZ. Przeliczenie z surowych centrów i wysokości odtworzyło korektę karetki T1 −10,954688 / +0,330469 / +1,636534 mm. Odczyt w czasie drukowania T1 potwierdził taki sam `homing_origin` oraz różnicę między pozycją karetki i pozycją G-code. Na MCU aktywna była rewizja 2, źródło PAD. Pole dodatkowej poprawki OEM XY było puste.

Polecenia zewnętrznych obrysów w tym pliku mają ten sam zakres X58,72–78,28 oraz Y55,22–74,78 mm na warstwach 32–34 i 72–74. Wysokości rosną na granicach kolorów odpowiednio z 6,70 do 6,90 i z 14,70 do 14,90 mm. Przyczyna rzeczywistej odchyłki wymaga porównania z aktualnym pomiarem dysz i wzorcem XY.

Podczas próby ostatnia kreska T0 zakończyła się przy pozycji maszyny X58 Y6 Z0,307. Komunikat podstawił do opisu kreski współrzędną Y67,9344 z pozycji powrotnej. [Poprawka komunikatu](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/615d14d8e00314a27d4a13c7c97a6f1a3f7c1883) przeszła test obu kolejności dysz. Przy odtworzeniu całego pliku operatora wszystkie 5214 ruchów zgadzały się przed i po zmianie. [Walidacja R30](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49264377227)

Na pauzie zmierzone Z wynosiło 15,800983637261014 mm, limit 139,35 mm. Sprawdzenie prześwitu odrzuciło pozycję 20,800983637261012 mm, ponieważ odejmowanie w arytmetyce zmiennoprzecinkowej dało 4,999999999999998 mm. [Poprawka parkowania](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/a6e90bbda16b90d8309ba4f83006ace694f5af3b) porównuje bezpośrednio bezwzględne pozycje Z. Test odtworzył odmowę na poprzedniej wersji i potwierdził parkowanie oraz wznowienie po poprawce. Oddzielny przypadek 134,350001 mm nadal odmawia parkowania przy limicie 139,35 mm.

## Ponowny gorący pomiar PAD na tym samym MCU

14 grudnia, po anulowaniu kostki, sprawdzono obecność tacki i kosza, oba wloty, stan wyłączników, brak aktywnego wydruku i brak oczekującego zapisu MCU. Przed każdym startem zapisano lokalną kopię aktywnego drzewa konfiguracji, sum kontrolnych i definicji usług. Oba przebiegi korzystają z dwóch zewnętrznych szpul oraz gorącego przygotowania 220°C z retrakcją po 5 mm. Skan odbywa się po schłodzeniu do temperatury pomiarowej 100°C.

| Przebieg sprzętowy | Wynik | Dowód |
|---|---|---|
| FULL z prześwitem 1 mm, 10:58:48–11:04:48 UTC | FAIL | Przebieg `b66d5e17ac144ee3b7a869efecbef09f`. Po przygotowaniu obu dysz pierwsze podejście T0 przerwało się wskutek zadziałania PC14 po 111071 krokach od PE12 (138,4925 mm) przy zadanej pozycji przejazdu 138,50 mm. Host zgłosił „Pad clearance Z move stopped unexpectedly”, `hit=8`. Oba cele grzania wróciły do zera, MCU zgłaszał `fault=0`, aktywna pozostała rewizja 2. |
| Zwolnienie styku po zatrzymaniu | PASS | Publiczne polecenie opuszczenia platformy o 5 mm z prędkością 3 mm/s przeszło przez rzeczywisty dialog potwierdzenia. Po ruchu MCU wskazał otwarty PC14. |
| FULL z prześwitem 2 mm, 11:07:53–11:17:35 UTC | FAIL | Przebieg `f563bfde6eea4a4090693e60e7c84cc5`. Przy zachowanych maksymalnych dojazdach T0=139,50 i T1=137,95 mm pierwsze podejście T0 przeszło. Po przejściu z SWEEP na pionowe dotknięcia automat zmierzył cięciwę X od 78,6141 do 85,2547 mm przy Y68,2. Następnie przy X81,934375 / Y73,2 oba dotknięcia wyzwoliły PC14 (110931 i 110925 kroków od PE12). Punkt miał potwierdzić wyjście poza pole po stronie Y+. Host zgłosił „PC14 remained closed at the end of the scan range”. |
| Odczyt po zakończeniu drugiej próby | PASS | PC14 otwarty po wycofaniu, MCU połączony, fault=0, oba cele 0°C. Zapisany wektor T1 to nadal X−10,954688 / Y+0,330469 / Z+1,636534 mm, rewizja 2, pending=false. Porównanie plików z kopią bezpośrednio przed drugą próbą wykazało zgodność wszystkich sum. |
| Nowa kalibracja obu głowic | BLOCKED | Sekwencja przygotowała obie dysze, lecz zatrzymała się na pomiarze pierwszej T0. Brak pomiaru T1, pomiaru powrotnego T0 i wyniku do zapisu. |
| Położenie dodatniej krawędzi Y pola względem T0 | PASS w późniejszym pomiarze | Zimny CENTER wykazał pary styków na Y73,2 i brak styków na Y74,45. Cztery krawędzie oraz punkt startowy powtórki podano poniżej. |

Szczegóły poprzednich prób siedmiu funkcji, w tym wyniki dla obu głowic i odrębne potwierdzenia panelu, zawiera [matryca odbioru Maintenance z 12 grudnia](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/b7045174fdc748f665fd712b24f6ee4a99b2edad/docs/validation/maintenance-field-20261212/README.md).

W odtworzeniu programowym podano procedurze z aktywnego runtime oba zarejestrowane przypadki. Dla wcześniejszego zwarcia odtworzono zatrzymanie na kroku 111071. Dla dodatniej granicy Y podano osobno oba zmierzone położenia zatrzaśnięcia PC14. Po dwóch wycofaniach i sprawdzeniach rozwarcia kod odrzucił tę granicę. Wynik symulacji ma status PASS dla działania obu zabezpieczeń.

## Wdrożenie po anulowanej kostce i przerwanym pomiarze

14 grudnia o 11:25:31 UTC Moonraker potwierdził Ready po wdrożeniu [a6e90bbda16b90d8309ba4f83006ace694f5af3b](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/a6e90bbda16b90d8309ba4f83006ace694f5af3b). Trzy zadania [GitHub Actions dla dokładnego SHA](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49270671195) zakończyły się SUCCESS. Instalator `python3 trial/install.py --apply`, uruchomiony jako klipper przy zatrzymanym pomiarze, bez czynnego zadania, oczekującego zapisu i grzania, przeszedł 11 grup walidacji.

| Kontrola | Wynik | Odczyt |
|---|---|---|
| Uruchomiony host | PASS | PID 187825 używa `/home/klipper/inventure-installations/model-20261214T111835599809/model-runtime` i `/home/klipper/printer_data/config/inventure_model_trial.cfg`. Wszystkie 928 plików runtime zgodne z lokalnym kandydatem. Różnica względem artefaktu CI ogranicza się do natywnego c_helper.so dla ARM64. Względem poprzedniego hosta zmieniły się moduły print_start i print_pause. |
| Usługi i MCU | PASS | Klipper, Moonraker i nginx aktywne. MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c` połączony, fault=0. Dwie odpowiedzi HTTP 503 na /printer/info podczas przeładowania. Potem Ready, bez błędu konfiguracji, wyjątku ani zatrzymania w nowej sesji Klippera. |
| Dane i interfejs | PASS | 61 z 61 plików i dowiązań w katalogu konfiguracji zgodnych z kopią bezpośrednio przed wdrożeniem, w tym 29 aktywnych plików konfiguracji. Sprawdzono SAVE_CONFIG, PID, PAD, poziomowanie, mesh, zapas, dane RFID, oba źródła EXTERNAL i preferencje Fluidd. Odczytano INVENTURE_VERSION, INVENTURE_NOZZLE_OFFSETS i INVENTURE_OLED_STATUS. Partycja menu `OEM-R0323-KLIPPER-20261211`, mesh `inventure_pads`, PAD rewizja 2. |
| Zabezpieczenie powrotu | PASS | Poprzedni runtime istnieje. Instalator zachował poprzedni override systemd w `/home/klipper/inventure-installations/model-20261214T111835599809/previous-service.conf` oraz manifest kopii konfiguracji. |
| Parkowanie przy odtworzonej wysokości | PASS w symulacji | Wydruk na poprawionym hoście i fizyczne parkowanie na tej wysokości pozostają do sprawdzenia po ustaleniu geometrii dysz. |

## Zimna lokalizacja pola po zatrzymaniu na granicy Y+

Na wdrożonym hoście `a6e90bbda16b90d8309ba4f83006ace694f5af3b` użyto istniejącego polecenia `INVENTURE_PAD_CALIBRATE ACTION=CENTER SCAN=TAP`, przy wyłączonych grzałkach i obu dyszach poniżej 40°C. Ta procedura mechanicznie wybiera dyszę i bada obrys pola pionowymi, podwójnymi dotknięciami. Dla każdej strony wymaga potwierdzonego kontaktu wewnątrz i jego braku na zewnątrz.

| Próba na urządzeniu (UTC, 14 grudnia) | Wynik | Odczyt |
|---|---|---|
| T0, 11:30:39–11:36:52 | PASS | Przebieg `c9c67ee17b444901b3f81a02baca9505`. Start na X81,93438 / Y70,70 pomiędzy wcześniejszymi punktami styku, dojazd ograniczony do 138,50 mm od PE12. Wszystkie cztery przedziały miały szerokość 0,078125 mm. Środek X81,89531 / Y69,91875, szerokość X7,34375 / Y7,42188 mm. Powtórne dotknięcia potwierdziły styk na Y73,2 i brak styku na Y74,45. Dodatnia krawędź Y mieściła się pomiędzy 73,590625 i 73,66875 mm. Wyjaśnia to zatrzymanie wcześniejszego skanu kończącego się na Y73,2. |
| T1 z obniżonym limitem, 11:37:02–11:39:43 | FAIL | Przebieg `287bf2a2e27f4dffbab42cee70f3ccf6`. Początek X70,94062 / Y70,24922 z nowego środka T0 i dotychczasowego przesunięcia karetki. Do 136,949 mm od PE12 każde z pięciu położeń X dało po dwie próby bez kontaktu. Brak wyniku do zapisu. |
| T1 z uprzednio sprawdzonym limitem 137,95 mm, 11:40:03–11:49:06 | FAIL przy Y− | Przebieg `3acd4c75487648fdb82ad3718bd9f8a3`. Zwiększenie prześwitu do 2 mm zachowało poziom przejazdu 135,95 mm. Dwa kontakty w punkcie początkowym wypadły po 110545 krokach od PE12. Badanie potwierdziło obie strony X oraz dodatnią krawędź Y pomiędzy 72,59375 i 72,671875 mm. Na dolnej granicy zakresu, Y65,25, oba dojazdy wykryły styk po 110526 krokach. Do powtórki przyjęto X70,784375 z obu pomiarów X i Y68,921875 z górnej krawędzi oraz zmierzonej szerokości tego samego pola dla T0. |
| Zimny pomiar czterech krawędzi T1, 11:49:23–11:55:49 | PASS | Przebieg `71229c95e08242b5b9f766189aca8538`. Przy zachowanym limicie 137,95 mm i prześwicie 1 mm wszystkie cztery przedziały miały szerokość 0,078125 mm. Środek X70,82344 / Y68,88281 mm, elektryczna szerokość pola w X i Y po 7,50000 mm. |

Dwa osobne zimne pomiary dały różnicę położeń karetki T1 względem T0 równą X−11,071875 / Y−1,035938 mm. Przy aktualnych zimnych punktach startowych T0 zarejestrowała parę 110926 / 110925 kroków od PE12, a T1 110545 / 110545 kroków w pierwszej próbie z limitem 137,95 mm. Różnica wysokości załączenia wynosi około 0,47 mm. Procedura FULL wyznacza osobny wynik z rozwarcia styku na gorąco i powtórnego wyboru T0. Zimne próby pozostawiły aktywną rewizję 2.

## Zapis pełnej kalibracji T0 → T1 → T0 na Orange Pi

14 grudnia 2026, 11:55:56–12:30:28 UTC. Na zimno ustalono położenie czterech krawędzi pola dla każdej dyszy. Te pomiary pozwoliły dobrać punkty początkowe pełnej procedury. Przebieg sprzętowy `3347e1e3efc5440381b6ab11fbe4c23e` zakończył wszystkie trzy pomiary. W 490 próbkach MCU zgłaszał `fault=0`. Cele przygotowania wynosiły po 220°C, a retrakcja po 5 mm. [Pomiary, wyniki i polecenie](print-preparation-20261214-pad.json).

| Pomiar na drukarce | X pola [mm] | Y pola [mm] | Z zwolnienia styku od PE12 [mm] |
|---|---:|---:|---:|
| T0 | 81,846875 | 69,879688 | 138,281796 |
| T1 | 70,812500 | 68,882813 | 137,807357 |
| T0 po ponownym wyborze | 81,839063 | 69,867188 | 138,286160 |

| Sprawdzenie | Wynik | Dowód |
|---|---|---|
| Powtarzalność po przełączeniu głowicy | PASS | Różnica T0 w XYZ wyniosła −0,007813 / −0,012500 / +0,004364 mm przy limitach 0,08 / 0,08 / 0,05 mm. |
| Zapis i odczyt MCU | PASS | Po niezależnym przeliczeniu wyniku zapisano przebieg poleceniem `INVENTURE_PAD_CALIBRATE ACTION=SAVE` z jego identyfikatorem i potwierdzeniem przeglądu. Odczyt MCU zwrócił źródło PAD, rewizję 3, `pending=false`, `storage_status=0` i wektor T1 **X−11,030469 / Y−0,990625 / Z+0,476621 mm**. Zmiana względem rewizji 2 wynosi −0,075781 / −1,321094 / −1,159913 mm. |
| Porównanie konfiguracji bezpośrednio po zapisie | PASS | Zmienił się wyłącznie `inventure_nozzle_pad.json`, SHA-256 `34a6c4f80001dddd4d36e719632e1234d7be9b40355ea5b51829a96c92e178d4`. Zachowano kopię konfiguracji bezpośrednio sprzed zapisu. |

| Dalsze sprawdzenie z rewizją 3 | Wynik | Dowód |
|---|---|---|
| Pomiar siatki na drukarce | PASS | 12:31:35–12:41:49 UTC, `BED_MESH_CALIBRATE PROFILE=inventure_pads`. Pięć punktów względem środka X81,846875 / Y69,879688 mm dało −0,047382 / +0,074813 / 0 / −0,014963 / +0,079800 mm. Spośród plików konfiguracji zmienił się tylko `inventure_pad_mesh.json`. Referencje siatki odpowiadają zapisanej rewizji PAD i wcześniejszemu poziomowaniu platformy. |
| Odczyt po restarcie firmware | PASS | Przy bezczynnej drukarce i obu celach 0°C wykonano `FIRMWARE_RESTART`. Nowa sesja Klippera osiągnęła Ready. MCU zwrócił tę samą rewizję 3 i wektor XYZ, stan zapisu 0, bez oczekującej operacji. Po restarcie pliki PAD i siatki zgadzały się bajt w bajt z tymi przed restartem, a wybranym profilem pozostał `inventure_pads`. |
| Odtworzenie pliku kostki | PASS w symulacji | Ten sam plik 102-warstwowej kostki przeszedł od startu przez T0/T1 do zakończenia na zainstalowanym kodzie, z pomiarami rewizji 3 i nową siatką. Ślad obejmuje 5285 ruchów. Przy dodatnim E zarejestrowano zerowy początek G-code w 2986 ruchach T0 oraz nowy wektor w 1082 ruchach T1. Przyczepność i nakładanie się kolorów wymagają obserwacji wydruku. |

## Przygotowanie obu materiałów do wzorca OEM

Po gorącym przygotowaniu PAD materiał pozostał cofnięty. 14 grudnia, pomiędzy 12:42 i 12:46 UTC, uruchomiono kolejno rzeczywiste przyciski Fluidd `INVENTURE_NOZZLE_PURGE TOOL=T0 TARGET=220` i `INVENTURE_NOZZLE_PURGE TOOL=T1 TARGET=220` wraz z potwierdzeniami z ich dialogów. Dla każdej dyszy automat zgłosił `done`, `success=true` i zakończenie czyszczenia. W obu przypadkach źródłem była zewnętrzna szpula, a napęd kasety był wyłączony. Szczegóły zapisano w [danych próby](print-preparation-20261214-pad.json).

| Etap wzorca | Wynik | Dowód |
|---|---|---|
| Podawanie T0 i T1 nad koszem | PASS | Dwa zakończone przebiegi sprzętowe. Odczyt MCU obejmuje wykonanie procedury i kroki ekstrudera dla każdej dyszy. |
| Widoczny wypływ materiału po retrakcji | PASS | Operator potwierdził wypływ obu kolorów z T0 i T1 po podaniu nad koszem. |
| Dialog startu wzorca w Fluidd | PASS | Przy obu zadanych temperaturach 220°C aktywny host wystawił dialog `Print XY test pattern?` z przyciskami `No / Back` i `Yes / Start`. Przed potwierdzeniem stan przebiegu wynosił `idle`. |
| Logika wzorca na hoście | PASS w symulacji | Ponowiono osiem testów geometrii oraz wykonania, zatrzymania i zapisu wzorca z modułów `test_orange_pi_nozzle_xy_core` oraz `test_orange_pi_nozzle_xy_host`. |

## Fizyczny wydruk wzorca OEM po kalibracji PAD

14 grudnia 2026, 15:30:56–15:43:50 UTC. Na wdrożonym hoście `a6e90bbda16b90d8309ba4f83006ace694f5af3b` i MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c` wykonano jeden przebieg `5f57395cfc83456e938fa6f8fb05fac3`. Poprzedni dialog wygasł w czasie oczekiwania na odpowiedź operatora. Po sprawdzeniu stanu `idle` otwarto świeży dialog `INVENTURE_NOZZLE_ALIGNMENT T0_TARGET=220 T1_TARGET=220` i użyto wystawionego przycisku `Yes / Start`. Aktywny tryb wzorca to `OEM_R0323`.

| Etap | Wynik | Dowód |
|---|---|---|
| T0, pomiar i druk obu grzebieni | PASS | Dwa pomiary zwolnienia styku od PE12 wyniosły 138,077307 i 138,083541 mm. Automat wykonał 28 odcinków. Etap Y zarejestrowano o 15:34:16, a X o 15:36:17 UTC. |
| Odjazd stołu, przełączenie i T1 | PASS | Po etapie `Z_TOOL_CLEARANCE` automat wybrał T1. Trzy pomiary wyniosły 137,625935 / 137,629676 / 137,632170 mm. Wykonano dalsze 28 odcinków, najpierw Y, następnie X. |
| Zakończenie, grzałki i zachowanie ustawień | PASS | Sterownik zwrócił `done`, `success=true`, po 28 odcinków na dyszę i końcową pozycję nad koszem. W 148 próbkach MCU zgłaszał `fault=0`. Cele obu grzałek wynosiły po zakończeniu 0°C. Odczyt MCU nadal zwracał PAD rewizję 3. Sumy wszystkich plików konfiguracji były zgodne z kopią wykonaną przed wyborem linii. |
| Odczyt tacki i zapis korekty XY | PASS (15 grudnia) | Operator zatwierdził lewą linię Y11 i prawą X7. Po zakończonym wydruku na hoście `a6e90bb` pozostał tryb SERVICE. Usunięcie tej blokady przez `INVENTURE_CONTROL MODE=OFF` przy bezczynnej, zimnej drukarce pozwoliło dokończyć oczekujący zapis. Sprawdzono numer przebiegu, `verified_on_MCU`, `pending=false`, rewizję 4 oraz źródło OEM. Wektor karetki T1 wynosi X−11,030469 / Y−0,790625 / Z+0,476621 mm. Oryginalny zapis PAD nadal jest dostępny. |

[Pomiary, przebieg temperatur, wynik i odczyt MCU](print-preparation-20261214-pad.json)


## Dostęp do tacki po wydruku wzorca

Operator zgłosił, że po wydruku tacka pozostała za wysoko, a po wyborze linii została wyjęta i włożona pusta. W zarejestrowanym przebiegu końcowa wysokość wynosiła 126,5324 mm **nad dolną referencją PE12**. Etap T1 odsunął stół o 10 mm i zakończył ruch nad koszem. To wynik wcześniejszej wersji hosta.

W aplikacji r0323 po zakończeniu wzorca T1 pod `0x08018920` wywołanie `0x080189C6` prowadzi do parkowania XY, a `0x080189D8` do funkcji dolnej pozycji Z `0x0801D6C0`. Ekran wyboru lewej linii pojawia się później (`0x08018A36`). Sprawdzono 164784 bajty początku pliku `RESTORE.BIN` z zestawu fabrycznego V1.7. SHA-256 aplikacji wynosi `9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`. [Obraz źródłowy w zestawie serwisowym](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Boot-Loader/tree/main/firmware/v1.7) · [Instrukcja producenta](https://support.zortrax.com/nozzle-alignment-calibration/).

### Wdrożenie poprawki końcowego zjazdu na Orange Pi, 15 grudnia

| Sprawdzenie | Wynik | Dowód |
|---|---|---|
| Odtworzenie procedury ze zbudowanego runtime | PASS w symulacji | W trybie OEM oba narzędzia ukończyły po 28 odcinków. Po parkowaniu następował zjazd do PE12. Symulacja braku zadziałania PE12 oraz potwierdzenia nieprawidłowego trybu sterowania kończyła się błędem przed akceptacją wyniku. Oba dodatkowe tryby zachowały poprzednią pozycję końcową. |
| Walidacja opublikowanego kodu | PASS | [Commit 98111e3461ee4493d2bd1e8b596989d743b28146](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/98111e3461ee4493d2bd1e8b596989d743b28146) przeszedł trzy zadania, w tym 1136 testów jednostkowych, rejestry MCU, instalację i odtworzenie konfiguracji, testy obrazu R30 oraz testy Fluidd. [GitHub Actions](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49490034358). |
| Instalacja i dane operatora | PASS | Instalator uruchomiony jako klipper przy zimnej, bezczynnej drukarce zaliczył 11 grup walidacji. Proces 247552 działa z `/home/klipper/inventure-installations/model-20261215T075602857292/model-runtime`. Względem poprzedniego hosta zmieniły się dwa moduły. Wszystkie 62 pliki i dowiązania konfiguracji zgadzały się z kopią, w tym dane PAD, mesh, zapas i RFID. Sprawdzono także nastawy Fluidd i 29 aktywnych plików konfiguracji. |
| Usługi i odczyt MCU | PASS | Klipper, Moonraker i nginx aktywne. Przy starcie siedem prób identyfikacji szeregowej dostało timeout. Ten sam proces ponowił połączenie, rozpoznał dotychczasowe MCU R30 DIR i uzyskał Ready o 08:03:34 UTC. MCU zgłaszał `fault=0`. Z pamięci odczytano OEM rewizję 4 oraz X−11,030469 / Y−0,790625 / Z+0,476621 mm. Stary runtime i jego override systemd pozostały dostępne do powrotu. |
| Fizyczny zjazd po pełnym wzorcu na nowej wersji | WAITING_FOR_OPERATOR | Potwierdzony fizyczny wydruk i odczyt linii dotyczą poprzedniej wersji. Na nowym hoście sprawdzono uruchomienie i trwałość kalibracji. |

## Kostka dwukolorowa po zapisie korekty OEM, 15 grudnia 2026

**PASS — przebieg wydruku na drukarce.** Moonraker ukończył zadanie `00002F` o 10:01:51 UTC. Od polecenia startu o 09:10:12, łącznie z bazowaniem, minęło 51 min 39 s. Historia zadania obejmuje 47 min 30 s. Operator potwierdził, że kostka się wydrukowała. Wykonano jeden wydruk pliku `Inventure_R30_Kostka20_T0_T1_Inventure_1_0p10.gcode`. Host działał z commita `98111e3461ee4493d2bd1e8b596989d743b28146`, MCU z wersji `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`. Automat odczytał korektę OEM nr 4 z MCU i wczytał mesh `inventure_pads`.

| Warstwy | Dysza | Pierwsza próbka druku danej części (UTC) | Aktywna korekta X / Y / Z w mm |
|---|---|---|---|
| 1–32 | T0 | 09:19:00 | 0 / 0 / 0 |
| 33–72 | T1 | 09:36:33 | −11,030469 / −0,790625 / +0,476621 |
| 73–102 | T0 | 09:50:17 | 0 / 0 / 0 |

Numer warstwy pochodzi z pozycji odczytu w kopii G-code przygotowanej przez zainstalowany Klipper. W każdym z trzech odcinków potwierdzono wybór dyszy, korektę, postęp pliku i wzrost licznika podawania filamentu. Próby na sprzęcie i wcześniejsze odtworzenie w symulacji mają osobne zapisy. W 579 próbkach od bazowania do zakończenia MCU utrzymał połączenie z `fault=0`. Monitor filamentu nie wykazał zacięcia, a Klipper nie zarejestrował pauzy. Log potwierdza koniec pliku na bajcie 250829. Po zakończeniu Klipper zgłaszał `ready`, obie dysze miały cel 0°C, a odczyt kalibracji nadal zwracał OEM nr 4, `pending=false`.

Podczas bazowania Klipper raz zgłosił `BlockingIOError: [Errno 11]` przy zapisie odpowiedzi do pseudoterminala G-code. Błąd dotyczył wyjścia tekstowego. Komunikacja Moonrakera i wykonywanie zadania trwały do końca.

**FAIL — wyrównanie kolorów w osi Y.** Operator potwierdził, że środkowy pas T1 wystaje w stronę przednich drzwi względem T0. Operator oszacował uskok na około 0,5 mm. Przyczepność na górnej granicy pasa pozostaje do oceny.

Sprawdzono linie odkładania zewnętrznego obrysu w kopii G-code przygotowanej do wydruku. Na warstwach 31–34 i 71–74 skrajne współrzędne były jednakowe, X 58,72–78,28 mm i Y 55,22–74,78 mm. Przy zmianach koloru plik prowadził obie dysze po tym samym obrysie. Wybór Y11 podczas poprzedniej kalibracji przesunął karetkę T1 o +0,20 mm w osi Y względem wyniku PAD. Współrzędne punktów poziomowania określają przód jako Y13, a tył jako Y118. Dla potwierdzonego przesunięcia całego pasa ku przodowi kierunkiem korekty karetki T1 jest +Y. [Pomiary i identyfikacja pliku dla zadania 00002F](print-preparation-20261214-pad.json)

## Szerszy wzorzec po zgłoszeniu przesunięcia Y, 15 grudnia 2026

**PASS w symulacji.** Przy aktywnej rewizji OEM nr 4 krok 0,10 mm daje zakres od −0,60 do +0,60 mm. Odtworzenie programu z wdrożonej wersji zakończyło po 28 odcinków na dyszę, parkowanie i powrót platformy do PE12.

**FAIL na drukarce.** Po potwierdzeniu pustej tacki operatora o 10:38:58 UTC wystartował przebieg `81eeee89c8544e11ab0f81908a16b31d` z temperaturą 220°C dla obu dysz. O 10:41:36 UTC wynik pierwszego pomiaru Z dyszą T0 zawierał `z_contact_mcu_guard`. MCU zgłosił 1625 kroków podejścia, zero kroków powrotnych i zero zakończonych cykli. Automat zatrzymał się przed pierwszą linią. Ekstruder wykonał zero kroków. Cele i moc obydwu grzałek po zatrzymaniu wynosiły zero. MCU nadal zwracał zapisaną rewizję 4.

Operator zaobserwował miganie kolorami. Na łączu host–MCU w dziewięciu sekundach licznik retransmitowanych bajtów wzrósł z 687 do 7833. Ostatnie potwierdzenie OLED dotarło po 204 ms, a kolejne przekroczyło limit jednej sekundy. Panel odzyskał łączność. Kolejny odczyt MCU zwrócił dla oświetlenia maskę 2 i `fault=0`. Klipper i Moonraker działały od swoich wcześniejszych uruchomień. Kod 4 silnika Z obejmuje wiele warunków zabezpieczeń. Dane tej sesji nie rozstrzygają, który z nich przerwał pomiar.

W teście dotychczasowy host zezwalał na kolejną transmisję pikseli po rozpoczęciu serwisowego pomiaru PC14. Poprawka wstrzymuje te transmisje do końca pomiaru. Próbę regresyjną wykonano przeciwko staremu i poprawionemu modułowi. W zbudowanym lokalnie runtime jedynym zmienionym modułem Klippera był `inventure_communication_guard.py`.

**PASS — wdrożenie poprawki hosta.** Wszystkie trzy zadania walidacji commita `532e5955a8cea31a05f7d8ac878c1c4581ee3385` zakończyły się powodzeniem, w tym 1136 testów jednostkowych. Instalator projektu uruchomiony jako użytkownik klipper ukończył walidację na Orange Pi. Nowy proces 260524 działa z `/home/klipper/inventure-installations/model-20261215T110452630907/model-runtime`. Klipper jest Ready, OLED potwierdził łączność, a MCU R30 DIR `bea330f4a73c` zgłasza `fault=0`. Sprawdzono aktywny runtime względem lokalnie zbudowanej wersji i manifestu CI. W manifeście CI różni się skompilowana biblioteka właściwa dla architektury hosta. Porównano 62 pliki konfiguracji i dowiązania. Różnice dotyczyły wyłącznie dwóch plików synchronizacji liczników. PID, SAVE_CONFIG, PAD, OEM nr 4, mesh, zapas, RFID i ustawienia Fluidd zachowały wartości. Poprzedni runtime i override systemd są dostępne do powrotu. [GitHub Actions dla wdrożonego commita](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49522518843).

## Powtórzenie szerszego wzorca na poprawionym hoście

Po potwierdzeniu przez operatora uruchomiono wzorzec z krokiem 0,10 mm i nastawami 220°C dla obu dysz. Przebieg `47c3b49388fe4ac39de27d75f019ffe6` trwał od 11:45:12 do 11:53:13 UTC.

| Etap | Wynik | Odczyt z drukarki |
|---|---|---|
| Pomiar T0 i obydwa grzebienie T0 | PASS | Dwa pomiary kontaktu umożliwiły przejście do druku. MCU potwierdził po 185760 kroków podawania w etapach Y i X, po czym automat przełączył głowicę na T1. |
| OLED podczas pomiarów | PASS w tej próbie | Monitor wykazał wstrzymanie transmisji obrazu podczas próbkowania. Znacznik ostatniego błędu OLED nie zmienił się od startu do zakończenia testu. Na łączu nadal występowały retransmisje. |
| Pierwszy pomiar T1 | FAIL | MCU zgłosił `z_contact_cycle_limit` po 512 cyklach. Od ostatniego nowego minimum naliczył 170 z wymaganych 201 kolejnych rozwarć. Przyczyna zmienności fizycznego styku pozostaje nieustalona. |
| Wybór linii i zapis | BLOCKED | Etap nanoszenia T1 nie rozpoczął się. Brak wyniku do zapisu. MCU nadal zwraca OEM nr 4 z Y −0,790625 mm. Po przerwaniu moc i cele obu grzałek wynosiły zero. |
| Dostęp do tacki | PASS | Oddzielne polecenie opuszczenia platformy potwierdziło zjazd o 137,67 mm do fizycznej krańcówki PE12. |
| Oględziny końcówki T1 i pola kontaktowego | WAITING_FOR_OPERATOR | Potrzebne jest oczyszczenie tacki z grzebieni T0 oraz sprawdzenie obu powierzchni. |

Dodatkowo na Orange Pi zaliczono 11 programowych testów regresji modułu pomiaru Z. [Pomiary i dane o zakończeniu procedury](print-preparation-20261214-pad.json)

## Wydruk szerokiego wzorca po oczyszczeniu tacki i głowic

**PASS na drukarce — komplet obu kolorów.** Po potwierdzeniu operatora przebieg `6afa7587f7864f0a9901275cc8c0ccc1` trwał od 12:25:54 do 12:38:15 UTC. Na tym samym hoście `532e5955a8cea31a05f7d8ac878c1c4581ee3385` obie dysze ukończyły po 28 odcinków wzorca przy nastawie 220°C i kroku 0,10 mm.

| Dysza | Liczba cykli pierwszego i kolejnych pomiarów | Wysokości rozwarcia od dolnej krańcówki, mm |
|---|---|---|
| T0 | 340, 202 | 138,113466; 138,118454 |
| T1 | 439, 244, 241 | 137,654613; 137,658354; 137,659601 |

Każdy z pięciu pomiarów osiągnął wymagane 201 kolejnych rozwarć bez nowego minimum. OLED utrzymał łączność przez cały monitorowany przebieg. Automat zaparkował głowicę i opuścił stół. Odczyt po zakończeniu potwierdził PE12=1, otwarty styk PC14, tryb OFF oraz moc i cele obu grzałek równe zero. Ukończenie tej próby po czyszczeniu nie rozstrzyga przyczyny wcześniejszego przekroczenia limitu T1.

**WAITING_FOR_OPERATOR — odczyt linii Y.** Po wydruku automat wszedł w stan `select`. Z pamięci MCU odczytano nadal rewizję 4. Sumy plików kalibracji PAD i OEM były zgodne z kopiami sprzed tej próby. [Pomiary tej sesji](print-preparation-20261214-pad.json)

## Rozbiegówki T0 i T1, 15 grudnia 2026

W poprzedniej próbie operator zobaczył bardzo mało ścieżek drugiego koloru.
Sesję wyboru linii zakończono bez zapisu. Na pustą tackę przygotowano wariant
serwisowy z osobną kreską dla każdej dyszy. Każda kreska ma 35 mm i drukuje
się przy odstępie pierwszego przejścia, odniesionym do pomiaru danej dyszy.
T1 następnie przejeżdża nad grzebień z odstępem właściwym dla nadruku.
Wariant wywołuje parametr `PRIME_LINES=1`. Standardowy start w Maintenance
drukuje dotychczasowe grzebienie.

| Sprawdzenie | Wynik | Dowód |
|---|---|---|
| Oryginalny r0323 | PASS | Test emulowanych instrukcji obrazu o SHA-256 `9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268` zaliczył 2168 przypadków i trzy rekordy profili. Porównano polecenia E na wszystkich 28 odcinkach każdej dyszy. Suma T0 to 371520 kroków, T1 to 123840 kroków. Zgadza się również z licznikami poprzedniej próby. Prędkości cofania i powrotu filamentu w porcie ogranicza nastawa 10 mm/s. W firmware temperatura drukowania pochodzi z materiału. W próbie podano ręcznie 220°C dla obu narzędzi. |
| Program i instalacja | PASS | Commit `2e0889d837fe5ff1a330bc39432ee74ef85dd18e`, 1136 testów jednostkowych, kompilacja Fluidd w Chromium, próby MCU, konfiguracja świeża i odtworzona. W symulacji sprawdzono wysokości obu rozbiegówek i wszystkich 56 odcinków, prześwit, budżet ekstrudera, odmowę przy braku materiału oraz powrót stołu. [Walidacja GitHub](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49544955873) |
| Wdrożenie | PASS | Instalator uruchomiony jako klipper. Aktywny runtime `model-20261215T131650593265/model-runtime`, konfiguracja `inventure_model_trial.cfg`. Skrót modułu XY zgodny z artefaktem CI. 29 plików w aktywnym drzewie konfiguracji, zgodna treść konfiguracji i ustawień, aktywny mesh `inventure_pads`, oba źródła EXTERNAL. MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`. |
| Wykonanie rozbiegówki T0 i obu grzebieni | PASS dla ruchu i podawania | Próba sprzętowa 13:23:59–13:32:14 UTC, sesja `4b191ac0311c4bb584c21ea4eb4e3d2a`. Kontroler zarejestrował początek i koniec rozbiegówki T0, potem po 185760 kroków podawania na obu grzebieniach T0. Operator potwierdził obecność wydrukowanej rozbiegówki T0. |
| Pierwszy pomiar wysokości T1 | FAIL | Po przełączeniu T1 i dojeździe nad pole pomiarowe MCU zgłosił `z_contact_cycle_limit`. Na granicy 512 cykli osiągnął 196 kolejnych rozwarć bez nowego minimum, przy wymaganych 201. W starszej nieudanej próbie tego samego pomiaru osiągnął 170. Przyczyna zmienności rzeczywistego kontaktu pozostaje otwarta. |
| Rozbiegówka T1, nadruk, odczyt linii | BLOCKED | Automat zatrzymał się na pomiarze poprzedzającym podanie T1. Operator potwierdził brak kreski T1 na tacce. W poprzedniej ukończonej próbie trzy pomiary T1 uzyskały wymagane 201 kolejnych rozwarć po 439, 244 i 241 cyklach. Ustawienia pomiaru Z oraz pliki obsługi pomiaru i MCU były identyczne w obu wdrożeniach. |
| Dostęp do tacki i odczyt po próbie | PASS | Polecenie opuszczenia platformy zakończyło się po 137,66 mm na PE12. Otwarcie styku PC14, oba cele grzania równe zero, MCU połączony, fault=0, Klipper Ready. Odczyt MCU potwierdził dotychczasowe offsety i rewizję 4. |
| Oględziny tacki, końcówki T1 i pola kontaktowego | WAITING_FOR_OPERATOR | Do ustalenia pozostaje stan końcówki T1 oraz metalowego pola kontaktowego po ostygnięciu. |

[Odczyty drukarki, temperatur i liczników](xy-prime-lines-20261215.json)

## Zatrzymanie przez zabezpieczenie temperatury, odczyt 16 grudnia 2026

15 grudnia o 14:39:27 UTC Moonraker zarejestrował zatrzymanie Klippera.
Próba XY zakończyła się błędem pomiaru T1 o 13:32:14 UTC. Późniejsze
zatrzymanie nastąpiło podczas bezczynności drukarki. Klipper zanotował
`Inventure V9 thermal sensor guard`. Uruchomiony host pochodził z commita
`2e0889d837fe5ff1a330bc39432ee74ef85dd18e`, MCU z kompilacji
`RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`.

| Etap | Wynik | Odczyt |
|---|---|---|
| Odczyt pamięci pierwszego alarmu przed resetem | PASS | STM32 zwrócił przyczynę 4, tryb NATIVE, maskę włączonych grzałek 0, PE12 aktywny i PC14 otwarty. Późniejszy odczyt stanu potwierdził OFF i zatrzaśnięty błąd 4. Rejestr pierwszego alarmu w tej wersji nie podaje indeksu czujnika. |
| Odczyt ADC po zatrzymaniu | PASS dla transmisji | Zarejestrowano po 100 nowych raportów każdego z ośmiu wejść w ciągu 10 s. Sygnały dysz odpowiadały 0,32–0,64°C dla T0 i 0,32–0,48°C dla T1. Kanał płytki głowicy wskazywał 150–151°C, a środek komory 19°C. Dane po zatrzymaniu nie identyfikują wadliwego elementu ani fizycznej temperatury głowicy. |
| Normalna praca i próba grzania | BLOCKED | MCU pozostawał rozbrojony, bez zadania druku. Uruchomienie usługi hosta po odczycie UART zachowało blokadę MCU. Kalibracja przed alarmem miała rewizję 4. |
| Główne zasilanie drukarki | PASS dla ustalenia stanu | Operator potwierdził 16 grudnia, że drukarka była włączona bez przerwy od wydruku T0. |

[Odczyt rejestrów i wszystkie zakresy czujników](thermal-shutdown-20261216.json)

### Porównanie pomiarów sprzed alarmu i po zatrzymaniu

W ostatnich pakietach UART przed alarmem obie dysze wskazywały około 33°C,
a płytka głowicy 35°C. Dwa końcowe raporty prawej strefy komory (PC2)
odpowiadały 40°C i 26°C, w odstępie 100 ms. Okno ostatniego raportu
rozpoczęło się 2,38 ms przed zapisem alarmu w pamięci MCU. Host otrzymuje
sumę trzech konwersji ADC. Z tej sumy oraz numeru alarmu 4 nie można
ustalić wartości pojedynczej konwersji, która wyzwoliła zabezpieczenie.

16 grudnia o 07:45 UTC powtórzono odczyt bez kasowania błędu. STM32
pozostawał rozbrojony, a cyfrowe poziomy na wyjściach obu grzałek dysz,
obu grzałek komory i napędów odpowiadały wyłączeniu. Na wspólnym wyjściu
PG4 zmierzono stan niski, zgodny z obsługą zatrzymania w firmware.
Pomiar dotyczy pinu sterownika. Napięcie na złączu głowicy
i faktyczna temperatura jej płytki pozostają niezweryfikowane.
Kolejna seria 10 s ponownie wykazała 0,32–0,64°C na obu dyszach
i 150–151°C na kanale płytki głowicy. Druk i grzanie pozostają zablokowane.

[Próbki z obu okresów i poziomy sygnałów na MCU](thermal-shutdown-cold-followup-20261216.json)

## Maintenance po restarcie drukarki, 16 grudnia 2026

**PASS — aktywna wersja.** O 09:48 UTC Klipper zgłaszał Ready, obie usługi
działały, a MCU odpowiadał. Proces Klippera (PID 782) uruchomił się z
`/home/klipper/inventure-installations/model-20261215T131650593265/model-runtime`.
Główna konfiguracja to `/home/klipper/printer_data/config/inventure_model_trial.cfg`
z 29 aktywnymi plikami łącznie. Wszystkie 928 plików sprawdzanych w manifeście
są zgodne z lokalnym runtime przygotowanym z commita
`2e0889d837fe5ff1a330bc39432ee74ef85dd18e`. Spośród nich 927 ma także
identyczny skrót w artefakcie GitHub Actions. Jedyna różnica to natywna
biblioteka `klippy/chelper/c_helper.so`, zgodna z lokalną bazą dla AArch64.
Ten commit zawiera wskazaną wcześniej poprawkę `5744162a5894d908f9af45ee542892db891f91da`.
MCU zgłosił `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`,
a OLED `oem_menu.partition_release = OEM-R0323-KLIPPER-20261211`.
[Walidacja trzech zadań CI dla aktywnego SHA](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49544955873)

**PASS — kontrola po alarmie termicznym, przy wyłączonych grzałkach.**
Sterownik zwrócił OFF, `armed=0`, `latched=0` i `fault=0`. W historii
1200 próbek Moonrakera T0 miała 27,30–27,75°C, T1 27,18–27,63°C, a prawa
strefa komory 34,54–35,00°C. W kolejnej serii 133 odczytów płytka głowicy
zgłaszała 28–29°C. Wszystkie osiem kanałów dostarczało świeże pomiary.
Przyczyna alarmu z 15 grudnia pozostaje otwarta.

| Próba | Program | Polecenia przycisków Fluidd | OLED | Rzeczywista drukarka po resecie |
|---|---|---|---|---|
| Platform leveling | PASS w replay menu, pięć punktów i zapis | Poprzedni cykl w raporcie odbioru | PASS model, WAITING_FOR_OPERATOR oględziny | Bez nowego pomiaru i regulacji. Wcześniejszy cykl pięciu punktów opisano w raporcie odbioru |
| Nozzle alignment | PASS, wysokość i kolejność rozbiegówek, grzebienie, powrót i kontrola zapisu | Odczyt stanu, bez nowego startu | PASS model wyboru wyniku, WAITING_FOR_OPERATOR odczyt fizyczny | WAITING_FOR_OPERATOR czysta tacka, końcówka T1 i pole pomiarowe. Ostatni pomiar T1 zakończył się wynikiem FAIL przy 196 z wymaganych 201 kolejnych rozwarć w limicie 512 cykli |
| Hotend maintenance T0 | PASS, model sekwencji i blokad | Wcześniejszy przebieg w raporcie odbioru | WAITING_FOR_OPERATOR oględziny | WAITING_FOR_OPERATOR dostęp kluczem, ręczny demontaż i montaż |
| Hotend maintenance T1 | PASS, model sekwencji i blokad | Wcześniejszy przebieg w raporcie odbioru | WAITING_FOR_OPERATOR oględziny | WAITING_FOR_OPERATOR dostęp kluczem, ręczny demontaż i montaż |
| Heat the extruder | PASS koniec, anulowanie, odtworzenie i utrata pomiaru | Wcześniejsze próby na obu dyszach w raporcie odbioru | PASS model, WAITING_FOR_OPERATOR oględziny | Po alarmie sprawdzono zimne czujniki. Nowej próby grzania tego dnia nie wykonano |
| Move the platform | PASS ruch, PE12, przerwanie i odmowy | PASS Down na PE12, OK / Back i powrót do Maintenance | PASS zwolnienie w modelu, WAITING_FOR_OPERATOR fizyczny klawisz | PASS blokada przy aktywnej PE12. Komunikat „Platform at Z max (PE12)”, pozycja bez zmiany |
| Fan Test | PASS automat, odmowy i anulowanie | PASS Fan test, dwa biegi, cztery wyniki i OK | PASS MCU potwierdził odbiór klatki wyniku, WAITING_FOR_OPERATOR oględziny | PASS cztery kanały Functional. Odczyty pełnego biegu 133/98/48/46, niskiego 52/41/41/41 w jednostkach okna OEM. Każdy kanał dawał impulsy w czterech ćwiartkach niskiego biegu. Po zakończeniu PWM wynosiło zero |

W dodatkowej próbie symulacyjnej z kopią całego katalogu konfiguracji
`replay_motion.py` zgłosił błąd przywracania blokady drzwi. Model odpowiedzi
MCU traktuje tę komendę jako odczyt, a ten scenariusz sam zmienia stan
modelowanej blokady. Po uruchomieniu zgodnie z instalatorem, na izolowanym
drzewie 29 plików konfiguracji, replay ruchu przeszedł dla obu ustawień.
Osobny replay panelu sprawdził zapis, potwierdzenie i odtworzenie ustawienia
po restarcie. Rzeczywisty MCU przyjął testy wentylatorów i krańcówki.

Kopia lokalna obejmuje konfigurację sprzed prób i stan usług. Po próbach
porównano pliki oraz konfigurację efektywną, w tym PID, SAVE_CONFIG, PAD,
mesh, obie składowe kalibracji XY/Z, źródła filamentu, zapis zapasu i
ustawienia Fluidd. Wszystkie były zgodne. Odczyt MCU zwrócił rewizję 4,
bez oczekującej korekty. Po resecie nie wdrażano ponownie hosta ani MCU.

[Odczyty po restarcie](maintenance-postreset-20261216.json) ·
[Wcześniejsza matryca i obserwacje sprzętowe](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/b7045174fdc748f665fd712b24f6ee4a99b2edad/docs/validation/maintenance-field-20261212/README.md)

## Ponowna próba wzorca po resecie i oczyszczeniu, 16 grudnia 2026

Operator potwierdził czystą tackę, końcówkę T1 i pole pomiarowe. Pełny wzorzec
z rozbiegówkami uruchomiono o 10:45:47 UTC na hoście
`2e0889d837fe5ff1a330bc39432ee74ef85dd18e`, MCU
`RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`, z celami 220°C
dla obu dysz. O 10:53:38 UTC automat zgłosił błąd pierwszej próbki Z prawej
dyszy. Klipper pozostał Ready. Poprzedni alarm termiczny nie powrócił
w zarejestrowanych próbkach.

| Etap | Wynik | Dowód |
|---|---|---|
| T0, pomiar i ruchy wzorca | PASS dla wykonania przez sterownik | Dwa pomiary Z, początek i koniec rozbiegówki oraz po 185760 kroków podawania w każdym z grzebieni Y i X. Operator potwierdził obecność wydruku T0 na tacce. |
| T1, wybór i dojazd do pola | PASS dla kroków ruchu | MCU ukończył docisk selektora, powrót i dojazd do X71,769531 / Y67,209375. Zapisany środek pola dla T1 to X70,812500 / Y68,882813. Punkt próby leży wewnątrz zakresu zmierzonych krawędzi w obu osiach, w odległości 1,93 mm od zapisanego środka. Fizyczne położenie końcówki w tej próbie pozostaje do sprawdzenia. |
| T1, pierwsza próbka PC14 | FAIL | `z_contact_cycle_limit` po 512 cyklach. Od ostatniego nowego minimum nastąpiło 177 kolejnych rozwarć przy wymaganych 201. MCU zliczył 2126 kroków w górę i 1616 w dół. Identyczny etap poprzednich nieudanych prób kończył się z licznikami 170 i 196. W ukończonej wcześniej próbie pierwszy pomiar T1 spełnił warunek po 439 cyklach. Fizyczna przyczyna zmienności pozostaje otwarta. |
| Rozbiegówka T1, nadruk, odczyt linii | BLOCKED | Stan terminalny `failed`. Sterownik zakończył proces przed uruchomieniem `prime_t1`. |
| Opuszczenie stołu i zachowanie ustawień | PASS | Po zatrzymaniu wyłączono oba cele grzania. Oddzielne polecenie opuszczenia platformy doszło do PE12. Klipper Ready, MCU fault=0, PC14 otwarty. Odczyt potwierdził offsety w rewizji 4 i brak oczekującej korekty. Konfiguracja, w tym PID, PAD, mesh, zapas filamentu i ustawienia Fluidd, zgodna z kopią. |
| Regresja programu | PASS | Ponownie uruchomiono 11 testów modułu Z. Obejmują m.in. porażkę pierwszego pomiaru T1 na limicie 512, wyłączenie grzałek i zachowanie rzeczywistej przyczyny po zwolnieniu sesji ruchu. |
| Oględziny po pomiarze | WAITING_FOR_OPERATOR | Potrzebny jest stan T1 i metalowego pola po ostygnięciu, przed kolejnym czyszczeniem. |

W dwóch zakończonych próbkach T0 licznik osiągnął 201 po 452 i 323 cyklach.
Dla T1 log zawiera pięć meldunków z jednej próbki. Najniższe dotąd
rozwarcie wypadało na krokach 615, 513, 509, 508 i 508 względem pozycji
startowej pomiaru. W cyklu 446 licznik stabilności miał wartość 111,
a w cyklu 512 wartość 177. Ostatnie nowe minimum przypadło zatem na
cykl 335. Sterownik przesyłał wyniki aż do osiągnięcia limitu.
Z tych danych nie da się ustalić, czy po limicie pojawiłoby się kolejne minimum.

O 11:00:06 UTC T0 miała 39,62°C, T1 38,84°C, cele po 0°C. Sterowanie chłodzeniem wyłączyło wentylator głowicy. Odczyt MCU zwrócił ponownie rewizję 4 oraz przesunięcie T1 [−11,030469, −0,790625, +0,476621] mm.

Po potwierdzeniu wydruku T0 sprawdzono możliwość dokończenia wzorca samą T1. Na drukarce sesja miała stan `failed`, a pole `homed_axes` było puste. Symulacja rzeczywistego makra na zainstalowanym runtime wykazała, że `ACTION=RESUME` jest odrzucane, a `ACTION=START TOOL=T1` wybiera T0 jako pierwszą i planuje obie dysze. W symulacji przechwycono wywołanie startu przed wykonaniem ruchów. Drukarka pozostała bezczynna.

[Odczyty sterownika, porównanie cykli i stan po opuszczeniu stołu](alignment-retry-20261216.json)

## Nadruk samej T1 na zachowanym wzorze T0, 16 grudnia 2026

**PASS dla przebiegu na drukarce.** Operator potwierdził obecność wzoru T0,
osadzenie tacki i stan metalowego pola przed próbą. Sesja
`3e3a4747993449e88577251256713d73` trwała od 11:51:47 do 12:00:12 UTC.
Sterownik zakończył rozbiegówkę T1 i 28 odcinków na dwóch grzebieniach.
Po ostygnięciu tacki do oceny operatora pozostają widoczność drugiego koloru,
ciągłość kresek i pokrycie z pierwszym kolorem.

| Etap | Wynik | Dowód |
|---|---|---|
| Program i instalacja | PASS | Host `c21aecb1c214f0b777f49ef115f0d0dc6da28fdb`. Trzy zadania CI, 1136 testów jednostkowych, siedem testów planu ruchu i test zainstalowanego makra. Instalator przeszedł próbę lokalną i wdrożenie. 928 plików zgodnych z lokalnie zwalidowanym runtime; 927 zgodnych bezpośrednio z artefaktem CI, lokalny `c_helper.so` dla AArch64. Aktywny proces używa `model-20261216T114231123799/model-runtime` i 29 plików konfiguracji. MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`. |
| Pierwsze zgłoszenie startu po instalacji | BLOCKED, usunięto przyczynę | Przed instalacją jawne OFF z NATIVE zatrzymało napędy i ustawiło w MCU `latched=1, fault=0`. Zmiana hosta zachowała to zabezpieczenie. Próba wejścia do SERVICE zwróciła `FIRMWARE_RESTART_required_after_native_stop`. Wykonano jeden FIRMWARE_RESTART na zimnej, bezczynnej drukarce. Kontrola wykazała OFF, brak zatrzasku i błędu, tę samą wersję MCU i kalibrację. Dopiero kolejny start został przyjęty. |
| Bazowanie i odniesienie do istniejącego wzoru | PASS | XY bazowało przy stole na dole. Wysokość mierzono na metalowym polu PC14 między grzebieniami. Nominalny punkt T0 (X82,8 / Y68,0) jest oddalony od osi najbliższej drukowanej linii o 5,0 mm. Ostatnie rozwarcie T0 z wydruku źródłowego wynosiło 138,096010 mm od PE12; przed nadrukiem zmierzono 138,109726 mm, różnica +0,013716 mm. Brak podania T0 w nowej próbie. |
| Pomiar T1 | PASS | Trzy pomiary osiągnęły po 201 rozwarć bez nowego minimum po 487, 243 i 229 cyklach. Wysokości rozwarcia od PE12 wyniosły 137,649626, 137,650873 i 137,654613 mm. |
| Rozbiegówka i grzebienie T1 | PASS dla ruchu i poleceń ekstruzji | Początek i koniec modułu `prime_t1`, następnie po 61920 kroków podawania w każdym z grzebieni. W próbkach z obu grzebieni T1 osiągała 217,02–219,63°C przy celu serwisowym 220°C. |
| Powrót i ustawienia | PASS | Stan `overlay_done`, PE12 aktywny, PC14 otwarty, cele obu grzałek 0°C, MCU fault=0, Klipper Ready. Odczyt offsetów OEM wykazał rewizję 4, bez oczekującej korekty. PID, SAVE_CONFIG, PAD, mesh, źródła i zapas filamentu oraz ustawienia Fluidd zgodne z kopią. |
| Oględziny tacki | WAITING_FOR_OPERATOR | Potrzebne jest potwierdzenie rozbiegówki T1 i widocznych linii drugiego koloru na obu grzebieniach. |

[Walidacja GitHub dla dokładnego SHA](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/49784711058) · [Dane próby sprzętowej](alignment-t1-overlay-20261216.json)
