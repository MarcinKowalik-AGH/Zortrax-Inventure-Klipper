# Inventure R30-PANEL1

Wspólne ustawienia ekranu i oświetlenia wzorują się na aktywnej wersji M300 Classic. Na Inventure ustawienia są dostępne pod **Klipper → Settings** oraz **Zortrax Inventure → Settings**. Fluidd używa tych samych akcji i zapisuje ten sam poziom. [M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload)

| Ustawienie | Zachowanie R30-PANEL1 |
| --- | --- |
| **Sleep mode**, **OLED dim time**, **OLED sleep time** | Domyślnie przygaszenie po 5 minutach, wygaszenie po 15 minutach i 10 sekund zapowiedzi z księżycem. Instalator przestawia dokładny, fabryczny szablon wcześniejszego R30. Własna konfiguracja i zapisane preferencje mają pierwszeństwo. |
| **OLED brightness**, **LED brightness** | Poziomy 1–16. Na panelu **Up** zwiększa wartość, **Down** zmniejsza, **OK** zapisuje, a krótki **Power** wraca do menu. Fluidd udostępnia suwak i **Save**. |
| **Light** | **Dynamic** daje zielone światło na postoju, czerwone przy nagrzewaniu, białe podczas pracy i fioletowe na pauzie. **White** utrzymuje białe światło, **Disabled** gasi oświetlenie. **INVENTURE_LIGHT MASK=0..7** wybiera tryb ręczny. |
| **Sleep lighting** | Własna opcja Inventure. **Keep current light** używa bieżącej polityki światła. Wybrane tymczasowe oświetlenie uśpienia przełącza MCU i po wybudzeniu przywraca bieżący kolor pracy. Błąd sprzętowy MCU włącza czerwone światło z pełną jasnością. |
| **Podgląd Fluidd** | Pozostaje aktywny przy przygaszonym i wyłączonym fizycznym OLED. Pierwsze OK po uśpieniu wybudza panel. |

Na płycie Inventure RGB używa PE3, PE2 i PE4. Jeden lokalny timer PWM pracuje z częstotliwością 100 Hz dla wszystkich kanałów. Przy wyłączonym świetle lub jasności 16 GPIO mają stały stan. Host wysyła zmianę maski i poziomu z priorytetem tła. Podczas ścisłego okna pomiaru Z odracza komendę i odczyt statusu. Firmware zachowuje identyfikator R30 ruchu oraz zgłasza `INVENTURE_RGB_PWM_ABI=1`. Host może działać ze starszym R30-Z-UART-R2 ze sterowaniem maską RGB.

Wybory OLED nadal zapisuje dotychczasowy plik ustawień menu. Wybory LED zapisuje osobny plik z końcówką `.lighting.json`, dzięki czemu wcześniejszy host odczytuje swój dotychczasowy format po powrocie. Piny i reakcję awaryjną obsługuje ta sama warstwa MCU.

## Instalacja i kontrola

Na bezczynnej drukarce z wyłączonym grzaniem wgraj aplikację `INVENTUR.IVB` z pakietu R30-PANEL1 przez InventureBoot 1.7 z karty FAT32. Uruchom Klippera, poczekaj na **Ready** i zainstaluj hosta przez `python3 trial/install.py --apply` z właściwego commita gałęzi `codex/inventure-r30-dual-bringup`. Host akceptuje też instalację przed wgraniem MCU. Zapis `rgb_pwm_abi: 1` w `INVENTURE_VERSION` identyfikuje aktywną parę.

```gcode
INVENTURE_VERSION
INVENTURE_OLED_STATUS
INVENTURE_LIGHT_STATUS
```

`applied_mask` i `applied_level` w odpowiedzi MCU pokazują zaprogramowany kolor i poziom. Próbę na drukarce wykonaj na postoju. Sprawdź jasność białego LED na poziomach 4, 8 i 16. Zostaw podgląd Fluidd otwarty do zgaszenia OLED i naciśnij OK raz. Po udanej próbie wybudzenia sprawdź Home XYZ według przyjętej procedury R30.

## Walidacja programowa

- Dwie kompilacje GNU Arm 14.2.1 dały jednakowe pliki IVB i słowniki. Test produkcyjnego sterownika RGB sprawdza 128 kombinacji koloru i poziomu, uśpienie, wybudzenie, spóźniony termin timera oraz nadrzędny czerwony sygnał błędu. W 840 emulowanych przebiegach z ELF zbocze PWM wymagało jednego zapisu GPIO i maksymalnie 25 instrukcji funkcji, wliczając przepełnienie zegara i spóźnione wywołania.
- Odtwarzanie na przypiętym Klipperze sprawdza polecenia Fluidd, przyciski OLED, suwak, zapis poziomu, odmowę starego potwierdzenia, kontrolę zakresu oraz odroczenie zmian i odczytu w oknie natywnego Z.
- Model panelu obejmuje 41 stron, 194 pozycje i 225 przejść, oba tryby timerów oraz podgląd Fluidd po zgaszeniu panelu. Instalator przeszedł uruchomienie na kopii R30, aktualizację poprzedniego hosta z własnymi timerami i wycofanie symulowanego błędu startu.
- Model skompilowanego ARM przeszedł przebiegi STEP PA6/PA7. W 400 przypadkach natywnego Z oba obrazy MCU dostarczyły 800 z 800 bajtów UART, z zerem przepełnień. Terminy Z w modelu były identyczne. Potwierdzenie płynności panelu, jakości światła i współpracy PWM z ruchem na drukarce wymaga próby sprzętowej.
