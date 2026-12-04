# Inventure R30-PANEL2

Wspólne ustawienia ekranu i oświetlenia wzorują się na aktywnej wersji M300 Classic. Na Inventure ustawienia są dostępne pod **Klipper → Settings** oraz **Zortrax Inventure → Settings**. Fluidd używa tych samych akcji i zapisuje ten sam poziom. [M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload)

| Ustawienie | Zachowanie R30-PANEL2 |
| --- | --- |
| **Sleep mode**, **OLED dim time**, **OLED sleep time** | Domyślnie przygaszenie po 5 minutach, wygaszenie po 15 minutach i 10 sekund zapowiedzi z księżycem. Instalator przestawia dokładny, fabryczny szablon wcześniejszego R30. Własna konfiguracja i zapisane preferencje mają pierwszeństwo. |
| **OLED brightness**, **LED brightness** | Poziomy 1–16. Na panelu **Up** zwiększa wartość, **Down** zmniejsza, **OK** zapisuje, a krótki **Power** wraca do menu. Fluidd udostępnia suwak i **Save**. |
| **Light** | **Dynamic** daje zielone w gotowości, czerwone przy nagrzewaniu i białe w trakcie ruchu, podawania materiału i druku. Pauza operatora daje magentę przy parkowaniu oraz białe światło po wejściu do menu pauzy. **White** wybiera białe światło, **Disabled** gasi oświetlenie. Parametr `MASK` polecenia `INVENTURE_LIGHT` wybiera tryb ręczny. |
| **Błąd** | Czerwony → zielony → niebieski. Każdy kolor trwa 1 s. Błąd ma pierwszeństwo również przy **Disabled** i uśpionym OLED. Przy błędzie procedury obowiązuje ustawiona jasność LED. Zatrzaśnięty błąd STM32 włącza cykl z pełną jasnością aż do resetu MCU. |
| **Sleep lighting** | **Keep current light** używa bieżącej polityki światła. Wybrane oświetlenie uśpienia przełącza MCU i po wybudzeniu przywraca bieżący kolor. Po zakończeniu błędu procedury MCU wraca do wybranego trybu światła. |
| **Podgląd Fluidd** | Pozostaje aktywny przy przygaszonym i wyłączonym fizycznym OLED. Pierwsze OK po uśpieniu wybudza panel. |

Poprawka hosta ustawia zapisaną jasność przed pierwszym włączeniem obrazu przez Klippera. Obejmuje starszy przesył OLED i tryb DMA. Cykl RGB obejmuje również błąd kasety oraz awarię w trakcie ręcznie wywołanej wymiany. Dobrowolna wymiana oznacza pauzę, a zwykłe anulowanie procedury zamyka sygnał błędu.

Poza drukiem tryb Dynamic uwzględnia etap grzania i pracy procedur Home, poziomowania oraz obsługi materiału. Wymiana filamentu na żądanie i oczekiwanie przy otwartych drzwiach mogą wybrać magentę. Zakleszczenie albo zgłoszony brak materiału podczas druku włącza sygnał błędu na czas odzyskiwania.

Na płycie Inventure RGB używa PE3, PE2 i PE4. Lokalny PWM 100 Hz obsługuje wszystkie trzy kanały. Nowy timer zmienia kolor błędu co sekundę i działa po zatrzymaniu Klippera. Host przekazuje rozpoczęcie lub zakończenie błędu procedury raz na zmianę stanu. Podczas ścisłego okna pomiaru Z odracza ruch opcjonalnych pakietów LED. Firmware zgłasza `INVENTURE_RGB_PWM_ABI=1` i `INVENTURE_RGB_ERROR_CYCLE_MS=1000`. PANEL1 pozwala wykonać cykl błędu procedury z hosta. Autonomiczny cykl i priorytet nad światłem uśpienia zapewnia PANEL2.

Wybory OLED nadal zapisuje dotychczasowy plik ustawień menu. Wybory LED zapisuje osobny plik z końcówką `.lighting.json`, dzięki czemu wcześniejszy host odczytuje swój dotychczasowy format po powrocie. Piny i reakcję awaryjną obsługuje ta sama warstwa MCU.

## Sekcje panelu w konfiguracji Klippera

Aktywny `inventure_model_trial.cfg` dołącza `inventure_panel.cfg`. W **Klipper → Settings** i **Zortrax Inventure → Settings** OLED i Fluidd używają tych samych akcji. [Audyt konfiguracji R30](INVENTURE_R30_CONFIG_AUDIT_PL.md)

| Plik | Odpowiedzialność |
| --- | --- |
| `inventure_oled.cfg` → `inventure_display.cfg` | Transport i ustawienia obrazu OLED, w tym jasność, kontrast i timery |
| `inventure_chamber_rgb.cfg` | Sterowanie listwami RGB w komorze i sygnalizacja błędu |
| `inventure_power_led.cfg` | Fabryczny stan PG13 HIGH przy starcie R30. **Power button LED** pokazuje aktywną konfigurację. Własne potwierdzone wyjście `output_pin` udostępnia On i Off. |
| `inventure_panel_buttons.cfg` | **Panel buttons** obejmuje Up, Down, OK i Power oraz czasy przytrzymania i powtarzania. |

`INVENTURE_POWER_LED ACTION=STATUS` pokazuje stan konfiguracji i żądany stan wyjścia. `INVENTURE_PANEL_BUTTONS_STATUS` raportuje ostatnią świeżą próbkę czterech przycisków. Oba polecenia działają przy wygaszonym OLED. Po potwierdzeniu połączenia i polaryzacji LED można użyć `[output_pin inventure_power_led]` w pliku diody. `value: 1` wtedy żąda jej włączenia po starcie, a `shutdown_value: 0` wyłączenia przy błędzie MCU.

### PG13 na płycie V9

Aplikacja fabryczna r0323 (`SHA-256 9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`) konfiguruje PG13 jako wyjście push-pull w `0x08012AC4`. Funkcja `0x08012AFC` zapisuje maskę `0x2000` do dolnej połowy `GPIOG_BSRR` (`0x40021818`), co ustawia stan wysoki. Wołają ją start (`0x08018DE0`) i ścieżka wybudzania (`0x08018D0E`). Weryfikacji na płycie wymaga połączenie PG13 z diodą przycisku.

Aktualizacja istniejącego R30 i instalacja z KIAUH domyślnie konfigurują `[static_digital_output inventure_power_led_probe]` z `pins: PG13`. Po **Ready** odczyt `INVENTURE_POWER_LED ACTION=STATUS` oraz **Settings → Power button LED** pokazują `PG13 HIGH at startup`. Świecenie niebieskiego symbolu weryfikuje się na drukarce. Natywny Klipper ustawia PG13 podczas konfiguracji STM32 z obecnym IVB R30.

`python3 trial/install.py --apply --power-led-probe off` usuwa konfigurację PG13 i zapisuje wybór dla następnych aktualizacji. `--power-led-probe on` przywraca HIGH przy starcie. Instalator zachowuje osobno skonfigurowane wyjście `[output_pin inventure_power_led]`.

## Przedni przycisk Power

Przycisk korzysta z raportów PA15 i progu 300 ms. Pauza wywołuje wspólne `PAUSE`, używane również przez Fluidd i OLED. R30 obniża stół i parkuje nad koszem zgodnie z przyjętą procedurą. Wznowienie, zatrzymanie i wymiana materiału są dostępne w menu pauzy.

| Stan | Gest | Działanie R30 |
| --- | --- | --- |
| Widoczne menu | Krótko | Wstecz |
| Druk | Przytrzymanie | Pauza. **Dynamic** daje magentę podczas parkowania i biel po otwarciu menu pauzy. |
| Trwa ładowanie albo wyładowanie | Przytrzymanie | Anulowanie bieżącej obsługi kasety lub szpuli. Jeśli trwała na pauzie, zadanie pozostaje zaparkowane. |
| Postój z wyłączonymi celami grzania | Przytrzymanie | Uśpienie OLED i wygaszenie RGB również w trybie **White**. |
| Wygaszony OLED | Przytrzymanie | Wybudzenie. Przy postoju **Dynamic** daje biel. **White** i **Disabled** zachowują swój wybór. Jeden gest wykonuje samo wybudzenie. |

Ręczne uśpienie w R30 obejmuje panel i światło komory. Chłodzenie i napędy nadal obsługują dotychczasowe procedury. Automatyczny sen używa własnego czasu i ustawienia **Sleep lighting**. Błąd ma pierwszeństwo i sygnalizuje się co sekundę. W Fluidd te same akcje panelu można wywołać jako `INVENTURE_OLED_SLEEP` i `INVENTURE_OLED_WAKE`.

Oryginalny r0323 obsługuje krótkie puszczenie w `0x08015B48`, a przytrzymanie w `0x08015BAC`. Próg odpowiada 300 taktom SysTick skonfigurowanego na 1 kHz. Ścieżka pauzy ustawia magentę przez `0x0801AC60`, wejście do menu przywraca biel przez `0x0801AC3C`, a właściwy sen gasi RGB przez `0x0801AC88`. Analiza potwierdza wyjścia PE3/PE2/PE4 dla oświetlenia komory. Zdjęcie Zortraxa pokazuje niebieską diodę symbolu Power. Przypisanie tej diody do wyjścia płyty V9 wymaga potwierdzenia połączenia. Warunkowa gałąź resetu OEM jest związana z wewnętrznym stanem 8, którego wejście z normalnego menu nadal wymaga potwierdzenia. [Audyt OLED, Power i RGB](https://docs.google.com/document/d/1BD4Gxa2wBT-RkAxm1g2zZN8KKvB3RmWT/edit) · [Zdjęcie producenta, strona 2](https://zortrax.com/wp-content/uploads/2018/08/Zortrax_Inventure_Product_Brochure_14.08.18-1.pdf#page=2) · [Audyt pauzy, materiału i snu](https://docs.google.com/document/d/15-eMOJ9YpZTnF0kWe-_DXJNCMjnTLDrQ/edit)

## Instalacja i kontrola

Aktualizacja Power używa dotychczasowego IVB R30 z obsługą PA15 i PANEL2 oraz poprawką czasu po zapisie Flash. Na bezczynnej drukarce z wyłączonymi celami grzania poczekaj na **Ready** i zainstaluj hosta przez `python3 trial/install.py --apply` z właściwego commita gałęzi `codex/inventure-r30-rfid`. Odczyt `mcu_error_cycle: true` w `INVENTURE_LIGHT_STATUS` potwierdza aktywację cyklu w STM32.

```gcode
INVENTURE_VERSION
INVENTURE_POWER_LED ACTION=STATUS
INVENTURE_OLED_STATUS
INVENTURE_LIGHT_STATUS
```

`applied_mask` i `applied_level` w odpowiedzi MCU pokazują zaprogramowany kolor i poziom. W `INVENTURE_OLED_STATUS` pole `front_power` pokazuje stan przycisku, ręczne uśpienie i ostatnią akcję. `display_sleep.panel_mode` podaje tryb potwierdzony przez MCU, a `display_sleep.applied_contrast` podaje kontrast zapisany w trybie widocznym. Przy jasności 16/16 domyślne wartości to 159 po wybudzeniu i 32 po przygaszeniu. W fazie księżyca kontrast stopniowo schodzi do 1. Po wygaszeniu `applied_contrast` ma wartość `null`. Polecenia statusu z konsoli Fluidd są pasywne i pozwalają odczytać również stan `off`.

Próbę Power na drukarce zacznij na postoju w trybie **Dynamic**. Otwórz menu i sprawdź krótki Powrót. Przytrzymaj Power, sprawdź zgaszenie OLED i RGB, puść i przytrzymaj ponownie. OLED powinien się wybudzić, a RGB zapalić na biało. Następną pauzę sprawdź podczas kontrolnego wydruku.

## Walidacja programowa

- Dwie kompilacje GNU Arm 14.2.1 dały jednakowe pliki IVB i słowniki. Model rejestrów sprawdza 128 kombinacji RGB i PWM, priorytet błędu oraz cykl po resecie kolejki timerów. W 384 próbach na skompilowanym ARM sprawdzono okres sekundy, zmianę koloru podczas niskiej fazy PWM, przepełnienie zegara oraz spóźnione wywołanie.
- Odtwarzanie na przypiętym Klipperze sprawdza polecenia Fluidd, przyciski OLED, fazy grzania i podawania w realnej procedurze ładowania, zwykłą pauzę, błąd oraz odroczenie transmisji w oknie natywnego Z.
- Model panelu obejmuje 41 stron, 194 pozycje i 225 przejść, oba tryby timerów oraz podgląd Fluidd po zgaszeniu panelu. Instalator przeszedł aktualizację PANEL1 z zachowaniem własnych timerów i jasności oraz powrót po zasymulowanym błędzie uruchomienia.
- Odtworzenie na R30 potwierdza ustawienie każdego z 16 poziomów przed pierwszą komendą włączenia obrazu w obu trybach przesyłu. Test konsoli Fluidd sprawdza odczyt w stanie `off` i jawne wybudzenie. Test monitora materiału sprawdza osobno błąd kasety, błąd w trakcie wymiany oraz wymianę bez awarii.
- Odtworzenie PA15 sprawdza Powrót, przytrzymanie, spóźniony lub niepełny raport, uśpienie i wybudzenie oraz anulowanie kasety i szpuli. Odtworzenie pauzy sprawdza przejście RGB od magenty do bieli, menu zaparkowanego zadania i wznowienie z zachowaniem pliku, dyszy i współrzędnych.
- Model skompilowanego ARM przeszedł przebiegi STEP PA6/PA7. W 400 przypadkach natywnego Z oba obrazy MCU dostarczyły 800 z 800 bajtów UART, z zerem przepełnień. Terminy Z w modelu były identyczne. Potwierdzenie płynności panelu, jakości światła i współpracy PWM z ruchem na drukarce wymaga próby sprzętowej.
