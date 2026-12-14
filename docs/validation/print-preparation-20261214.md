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
