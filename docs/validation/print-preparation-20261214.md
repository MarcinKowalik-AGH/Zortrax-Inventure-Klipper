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
