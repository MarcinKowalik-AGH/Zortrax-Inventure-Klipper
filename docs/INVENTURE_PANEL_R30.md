# Inventure R30-PANEL2

Wspólne ustawienia ekranu i oświetlenia wzorują się na aktywnej wersji M300 Classic. Na Inventure ustawienia są dostępne pod **Klipper → Settings** oraz **Zortrax Inventure → Settings**. Fluidd używa tych samych akcji i zapisuje ten sam poziom. [M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload)

| Ustawienie | Zachowanie R30-PANEL2 |
| --- | --- |
| **Sleep mode**, **OLED dim time**, **OLED sleep time** | Domyślnie przygaszenie po 5 minutach, wygaszenie po 15 minutach i 10 sekund zapowiedzi z księżycem. Instalator przestawia dokładny, fabryczny szablon wcześniejszego R30. Własna konfiguracja i zapisane preferencje mają pierwszeństwo. |
| **OLED brightness**, **LED brightness** | Poziomy 1–16. Na panelu **Up** zwiększa wartość, **Down** zmniejsza, **OK** zapisuje, a krótki **Power** wraca do menu. Fluidd udostępnia suwak i **Save**. |
| **Light** | **Dynamic** daje zielone w gotowości, czerwone przy nagrzewaniu, białe w trakcie ruchu, podawania materiału i druku oraz magentę na pauzie. **White** utrzymuje białe światło, **Disabled** gasi oświetlenie. Parametr `MASK` polecenia `INVENTURE_LIGHT` wybiera tryb ręczny. |
| **Błąd** | Czerwony → zielony → niebieski. Każdy kolor trwa 1 s. Błąd ma pierwszeństwo również przy **Disabled** i uśpionym OLED. Przy błędzie procedury obowiązuje ustawiona jasność LED. Zatrzaśnięty błąd STM32 włącza cykl z pełną jasnością aż do resetu MCU. |
| **Sleep lighting** | **Keep current light** używa bieżącej polityki światła. Wybrane oświetlenie uśpienia przełącza MCU i po wybudzeniu przywraca bieżący kolor. Po zakończeniu błędu procedury MCU wraca do wybranego trybu światła. |
| **Podgląd Fluidd** | Pozostaje aktywny przy przygaszonym i wyłączonym fizycznym OLED. Pierwsze OK po uśpieniu wybudza panel. |

Poprawka hosta ustawia zapisaną jasność przed pierwszym włączeniem obrazu przez Klippera. Obejmuje starszy przesył OLED i tryb DMA. Cykl RGB obejmuje również błąd kasety oraz awarię w trakcie ręcznie wywołanej wymiany. Dobrowolna wymiana oznacza pauzę, a zwykłe anulowanie procedury zamyka sygnał błędu.

Poza drukiem tryb Dynamic uwzględnia etap grzania i pracy procedur Home, poziomowania oraz obsługi materiału. Pauza operatora, wymiana filamentu na żądanie i oczekiwanie przy otwartych drzwiach mogą wybrać magentę. Zakleszczenie albo zgłoszony brak materiału podczas druku włącza sygnał błędu na czas odzyskiwania.

Na płycie Inventure RGB używa PE3, PE2 i PE4. Lokalny PWM 100 Hz obsługuje wszystkie trzy kanały. Nowy timer zmienia kolor błędu co sekundę i działa po zatrzymaniu Klippera. Host przekazuje rozpoczęcie lub zakończenie błędu procedury raz na zmianę stanu. Podczas ścisłego okna pomiaru Z odracza ruch opcjonalnych pakietów LED. Firmware zgłasza `INVENTURE_RGB_PWM_ABI=1` i `INVENTURE_RGB_ERROR_CYCLE_MS=1000`. PANEL1 pozwala wykonać cykl błędu procedury z hosta. Autonomiczny cykl i priorytet nad światłem uśpienia zapewnia PANEL2.

Wybory OLED nadal zapisuje dotychczasowy plik ustawień menu. Wybory LED zapisuje osobny plik z końcówką `.lighting.json`, dzięki czemu wcześniejszy host odczytuje swój dotychczasowy format po powrocie. Piny i reakcję awaryjną obsługuje ta sama warstwa MCU.

## Instalacja i kontrola

Na bezczynnej drukarce z wyłączonym grzaniem wgraj aplikację `INVENTUR.IVB` z pakietu R30-PANEL2 przez InventureBoot 1.7 z karty FAT32. Uruchom Klippera, poczekaj na **Ready** i zainstaluj hosta przez `python3 trial/install.py --apply` z właściwego commita gałęzi `codex/inventure-r30-dual-bringup`. Odczyt `mcu_error_cycle: true` w `INVENTURE_LIGHT_STATUS` potwierdza aktywację cyklu w STM32.

```gcode
INVENTURE_VERSION
INVENTURE_OLED_STATUS
INVENTURE_LIGHT_STATUS
```

`applied_mask` i `applied_level` w odpowiedzi MCU pokazują zaprogramowany kolor i poziom. W `INVENTURE_OLED_STATUS` pole `display_sleep.panel_mode` podaje tryb potwierdzony przez MCU, a `display_sleep.applied_contrast` podaje kontrast zapisany w trybie widocznym. Przy jasności 16/16 domyślne wartości to 159 po wybudzeniu i 32 po przygaszeniu. W fazie księżyca kontrast stopniowo schodzi do 1. Po wygaszeniu `applied_contrast` ma wartość `null`. Polecenia statusu z konsoli Fluidd są pasywne i pozwalają odczytać również stan `off`.

Próbę na drukarce wykonaj na postoju. Sprawdź jasność białego LED na poziomach 4, 8 i 16. Zostaw podgląd Fluidd otwarty do zgaszenia OLED i naciśnij OK raz. Po udanej próbie wybudzenia sprawdź Home XYZ według przyjętej procedury R30.

## Walidacja programowa

- Dwie kompilacje GNU Arm 14.2.1 dały jednakowe pliki IVB i słowniki. Model rejestrów sprawdza 128 kombinacji RGB i PWM, priorytet błędu oraz cykl po resecie kolejki timerów. W 384 próbach na skompilowanym ARM sprawdzono okres sekundy, zmianę koloru podczas niskiej fazy PWM, przepełnienie zegara oraz spóźnione wywołanie.
- Odtwarzanie na przypiętym Klipperze sprawdza polecenia Fluidd, przyciski OLED, fazy grzania i podawania w realnej procedurze ładowania, zwykłą pauzę, błąd oraz odroczenie transmisji w oknie natywnego Z.
- Model panelu obejmuje 41 stron, 194 pozycje i 225 przejść, oba tryby timerów oraz podgląd Fluidd po zgaszeniu panelu. Instalator przeszedł aktualizację PANEL1 z zachowaniem własnych timerów i jasności oraz powrót po zasymulowanym błędzie uruchomienia.
- Odtworzenie na R30 potwierdza ustawienie każdego z 16 poziomów przed pierwszą komendą włączenia obrazu w obu trybach przesyłu. Test konsoli Fluidd sprawdza odczyt w stanie `off` i jawne wybudzenie. Test monitora materiału sprawdza osobno błąd kasety, błąd w trakcie wymiany oraz wymianę bez awarii.
- Model skompilowanego ARM przeszedł przebiegi STEP PA6/PA7. W 400 przypadkach natywnego Z oba obrazy MCU dostarczyły 800 z 800 bajtów UART, z zerem przepełnień. Terminy Z w modelu były identyczne. Potwierdzenie płynności panelu, jakości światła i współpracy PWM z ruchem na drukarce wymaga próby sprzętowej.
