# Inventure R30-PANEL2

Wspólne ustawienia ekranu i oświetlenia wzorują się na aktywnej wersji M300 Classic. Na Inventure ustawienia są dostępne pod **Klipper → Settings** oraz **Zortrax Inventure → Settings**. Fluidd używa tych samych akcji i zapisuje ten sam poziom. [M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload)

| Ustawienie | Zachowanie R30-PANEL2 |
| --- | --- |
| **Sleep mode**, **OLED dim time**, **OLED sleep time** | Domyślnie przygaszenie po 5 minutach, wygaszenie po 15 minutach i 10 sekund zapowiedzi z księżycem. Instalator przestawia dokładny, fabryczny szablon wcześniejszego R30. Własna konfiguracja i zapisane preferencje mają pierwszeństwo. |
| **OLED brightness**, **LED brightness** | Poziomy 1–16. Na panelu **Up** zwiększa wartość, **Down** zmniejsza, **OK** zapisuje, a krótki **Power** wraca do menu. Fluidd udostępnia suwak i **Save**. |
| **Light** | **Dynamic** dobiera RGB do stanu drukarki. **White** wybiera białe światło, **Disabled** gasi oświetlenie. Parametr `MASK` polecenia `INVENTURE_LIGHT` wybiera tryb ręczny. |
| **Błąd** | Czerwony → zielony → niebieski. Każdy kolor trwa 1 s. Błąd ma pierwszeństwo również przy **Disabled** i uśpionym OLED. Przy błędzie procedury obowiązuje ustawiona jasność LED. Zatrzaśnięty błąd STM32 włącza cykl z pełną jasnością aż do resetu MCU. |
| **Sleep lighting** | **Follow light mode** stosuje politykę **Light**. W **Dynamic** postój z wygaszonym OLED włącza niebieskie pulsowanie. **Breathing**, **White** i **Off** to jawne wybory dla uśpienia. |
| **Podgląd Fluidd** | Pozostaje aktywny przy przygaszonym i wyłączonym fizycznym OLED. Pierwsze OK po uśpieniu wybudza panel. |

Poprawka hosta ustawia zapisaną jasność przed pierwszym włączeniem obrazu przez Klippera. Obejmuje starszy przesył OLED i tryb DMA. Cykl RGB obejmuje również błąd kasety oraz awarię w trakcie ręcznie wywołanej wymiany. Dobrowolna wymiana oznacza pauzę, a zwykłe anulowanie procedury zamyka sygnał błędu.

## Kolory automatyczne

| Stan | RGB komory |
| --- | --- |
| Ready | Zielony |
| Nagrzewanie | Czerwony |
| Druk i ruch procedury | Biały |
| Pauza, parkowanie i menu pauzy | Fioletowy z połączenia czerwieni i niebieskiego |
| Zakończony wydruk, również podczas wybiegu komory F4 | Niebieski |
| Błąd | Czerwony → zielony → niebieski, po 1 s na kolor |
| Uśpienie na postoju | Niebieski, pełny cykl wygaszania i rozjaśniania trwa 5 s |

Rozpoczęcie następnej procedury usuwa z RGB poprzednie zakończenie lub błąd procedury. Historia i wyniki pozostają dostępne. Aktywny błąd kasety oraz zatrzaśnięty błąd MCU zachowują pierwszeństwo. Podczas normalnego druku i pauzy kolor obowiązuje również przy wygaszonym OLED.

Na płycie Inventure RGB używa PE3, PE2 i PE4. Host przesyła jeden pakiet `inventure_rgb_scene` przy zmianie koloru, poziomu lub efektu. STM32 odtwarza 100 Hz PWM, pięciosekundową krzywą wspólną z diodą PG13 oraz sekundowy cykl błędu. Polecenia RGB pozostają odroczone w krytycznym oknie pomiaru Z. Poprzedni IVB R30-PANEL2 obsługuje nowe kolory, lokalny cykl błędu i stałe, przyciemnione światło podczas snu. Nowe firmware zgłasza `INVENTURE_RGB_SCENE_ABI=1` i `INVENTURE_RGB_BREATH_PERIOD_MS=5000`.

Wybory OLED nadal zapisuje dotychczasowy plik ustawień menu. Wybory LED zapisuje osobny plik z końcówką `.lighting.json`, dzięki czemu wcześniejszy host odczytuje swój dotychczasowy format po powrocie. Piny i reakcję awaryjną obsługuje ta sama warstwa MCU.

## Sekcje panelu w konfiguracji Klippera

Aktywny `inventure_model_trial.cfg` dołącza `inventure_panel.cfg`. W **Klipper → Settings** i **Zortrax Inventure → Settings** OLED i Fluidd używają tych samych akcji. [Audyt konfiguracji R30](INVENTURE_R30_CONFIG_AUDIT_PL.md)

| Plik | Odpowiedzialność |
| --- | --- |
| `inventure_oled.cfg` → `inventure_display.cfg` | Transport i ustawienia obrazu OLED, w tym jasność, kontrast i timery |
| `inventure_chamber_rgb.cfg` | Sterowanie listwami RGB w komorze i sygnalizacja błędu |
| `inventure_power_led.cfg` | Dioda Power na PG13. **Power button LED** pokazuje stan i udostępnia ręczne sterowanie. Firmware z obsługą diody dodaje tryb automatyczny i pulsowanie. |
| `inventure_panel_buttons.cfg` | **Panel buttons** obejmuje Up, Down, OK i Power oraz czasy przytrzymania i powtarzania. |

`INVENTURE_POWER_LED ACTION=STATUS` podaje tryb i stan wyjścia. `INVENTURE_PANEL_BUTTONS_STATUS` raportuje ostatnią świeżą próbkę czterech przycisków. Oba polecenia działają przy wygaszonym OLED.

### PG13 na płycie V9

Aplikacja fabryczna r0323 (`SHA-256 9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`) konfiguruje PG13 jako wyjście push-pull w `0x08012AC4`. Funkcja `0x08012AFC` ustawia PG13 w stan wysoki przy starcie (`0x08018DE0`) i wybudzeniu (`0x08018D0E`). Po instalacji hosta `28a54b3` operator potwierdził, że ten stan zapala niebieski symbol na fizycznej drukarce. Potwierdzony jest jeden kanał i kolor niebieski.

Aktualizacja zastępuje statyczne włączenie PG13 sekcją `[inventure_power_led]`. Na dotychczasowym IVB działają `INVENTURE_POWER_LED ACTION=ON` i `ACTION=OFF` przez kolejkę cyfrową Klippera. Po uruchomieniu dioda świeci stale.

| Polecenie `INVENTURE_POWER_LED` | Działanie na firmware z obsługą diody |
| --- | --- |
| `ACTION=AUTO` | Domyślnie światło stałe po wybudzeniu, pulsowanie po wygaszeniu OLED. |
| `ACTION=ON` | Ręczne światło stałe do zmiany trybu. |
| `ACTION=OFF` | Ręczne wygaszenie do zmiany trybu. |
| `ACTION=BREATHE` | Ręczne pulsowanie, także przy włączonym OLED. |
| `ACTION=STATUS` | Odczyt trybu sterowania i stanu potwierdzonego przez MCU. |

W trybie pulsowania STM32 wykonuje lokalnie PWM 100 Hz i pięciosekundowy cykl jasności. Orange Pi zleca zmianę trybu po wygaszeniu lub wybudzeniu panelu. Kolejne impulsy nie wymagają transmisji po UART. MCU wraca do światła stałego po resecie lub własnym zatrzymaniu awaryjnym. Na włączonym hoście ręczny wybór ma pierwszeństwo do ponownego wybrania **Automatic**.

Zaktualizuj i uruchom hosta na dotychczasowym IVB przed wgraniem [obrazu R30 z pulsowaniem](../mcu/r30-power-led/). Host sam dobierze sterowanie podłączonym MCU. Obraz `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bd8f7a7b09fd` jest przeznaczony dla V9 z InventureBoot 1.7. Wgraj `INVENTUR.IVB` z karty FAT32 po sprawdzeniu `SHA256SUMS`. Pozostawienie starego IVB daje ręczne On i Off. Włączanie, wygaszanie i pulsowanie nowego obrazu pozostają do sprawdzenia na drukarce.

`--power-led-probe off` wyłącza przypisanie projektowe przy aktualizacji hosta. Po wykryciu MCU, który rezerwuje PG13, instalator migruje przypisania projektowych sekcji Power LED na tym pinie. Zachowuje własne wyjścia skonfigurowane na innych pinach.

#### Odzyskanie po wcześniejszym wgraniu IVB

Przy błędzie `pin PG13 is reserved for inventure_power_led` uruchom na Orange Pi aktualny instalator z gałęzi R30 mimo stanu `Printer is halted`.

```bash
cd ~/inventure-r30-nvm &&
git fetch origin refs/heads/codex/inventure-r30-rfid &&
git switch --detach FETCH_HEAD &&
python3 trial/install.py --apply --rfid
```

Instalator odczytuje identyfikację MCU, migruje konfigurację diody i sprawdza start Klippera z tym samym IVB. Po `Ready` sprawdza stan spoczynku, zabezpieczenia MCU i dostępność sterowania diodą. Błąd weryfikacji przywraca poprzednią konfigurację i usługę. Po pomyślnym starcie stan diody pokaże `INVENTURE_POWER_LED ACTION=STATUS` w Fluidd.

## Przedni przycisk Power

Przycisk korzysta z raportów PA15 i progu 300 ms. Pauza wywołuje wspólne `PAUSE`, używane również przez Fluidd i OLED. R30 obniża stół i parkuje nad koszem zgodnie z przyjętą procedurą. Wznowienie, zatrzymanie i wymiana materiału są dostępne w menu pauzy.

| Stan | Gest | Działanie R30 |
| --- | --- | --- |
| Widoczne menu | Krótko | Wstecz |
| Druk | Przytrzymanie | Pauza. **Dynamic** utrzymuje fiolet także po otwarciu menu pauzy. |
| Trwa ładowanie albo wyładowanie | Przytrzymanie | Anulowanie bieżącej obsługi kasety lub szpuli. Jeśli trwała na pauzie, zadanie pozostaje zaparkowane. |
| Postój z wyłączonymi celami grzania | Przytrzymanie | Uśpienie OLED. Tryb **Dynamic** z automatycznym oświetleniem snu uruchamia niebieskie pulsowanie. |
| Wygaszony OLED | Przytrzymanie | Wybudzenie. **Dynamic** przywraca kolor aktualnego stanu, w gotowości zielony. Jeden gest wykonuje samo wybudzenie. |

Ręczne uśpienie w R30 obejmuje panel i światło komory. Chłodzenie i napędy nadal obsługują dotychczasowe procedury. Automatyczny sen używa własnego czasu i ustawienia **Sleep lighting**. Błąd ma pierwszeństwo i sygnalizuje się co sekundę. W Fluidd te same akcje panelu można wywołać jako `INVENTURE_OLED_SLEEP` i `INVENTURE_OLED_WAKE`.

Oryginalny r0323 obsługuje krótkie puszczenie w `0x08015B48`, a przytrzymanie w `0x08015BAC`. Próg odpowiada 300 taktom SysTick skonfigurowanego na 1 kHz. Ścieżka pauzy ustawia magentę przez `0x0801AC60`, wejście do menu przywraca biel przez `0x0801AC3C`, a właściwy sen gasi RGB przez `0x0801AC88`. Analiza potwierdza wyjścia PE3/PE2/PE4 dla oświetlenia komory. Warunkowa gałąź resetu OEM jest związana z wewnętrznym stanem 8, którego wejście z normalnego menu nadal wymaga potwierdzenia. [Audyt OLED, Power i RGB](https://docs.google.com/document/d/1BD4Gxa2wBT-RkAxm1g2zZN8KKvB3RmWT/edit) · [Audyt pauzy, materiału i snu](https://docs.google.com/document/d/15-eMOJ9YpZTnF0kWe-_DXJNCMjnTLDrQ/edit)

## Instalacja i kontrola

Na bezczynnej drukarce z wyłączonymi celami grzania i stanem **Ready** zainstaluj najpierw hosta z gałęzi `codex/inventure-r30-rfid` przez `python3 trial/install.py --apply --rfid`. Do pulsowania komory użyj potem obrazu `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c` dla InventureBoot 1.7. Sprawdź SHA-256 i wgraj `INVENTUR.IVB` z karty FAT32. [INVENTUR.IVB](../mcu/r30-rgb-scenes/INVENTUR.IVB) · [SHA256SUMS](../mcu/r30-rgb-scenes/SHA256SUMS)

```gcode
INVENTURE_VERSION
INVENTURE_POWER_LED ACTION=STATUS
INVENTURE_OLED_STATUS
INVENTURE_LIGHT_STATUS
```

`mcu_rgb_scenes: true` w `INVENTURE_LIGHT_STATUS` potwierdza aktywację interfejsu RGB STM32. `requested_effect` pokazuje wysłany efekt, a `applied_mask` i `applied_level` pokazują kolor i chwilową jasność w odpowiedzi MCU. W `INVENTURE_OLED_STATUS` pole `front_power` pokazuje stan przycisku, ręczne uśpienie i ostatnią akcję. `display_sleep.panel_mode` podaje tryb potwierdzony przez MCU, a `display_sleep.applied_contrast` podaje kontrast zapisany w trybie widocznym. Przy jasności 16/16 domyślne wartości to 159 po wybudzeniu i 32 po przygaszeniu. W fazie księżyca kontrast stopniowo schodzi do 1. Po wygaszeniu `applied_contrast` ma wartość `null`. Polecenia statusu z konsoli Fluidd są pasywne i pozwalają odczytać również stan `off`.

Próbę Power na drukarce zacznij na postoju w trybie **Dynamic**. Otwórz menu i sprawdź krótki Powrót. Przytrzymaj Power, sprawdź zgaszenie OLED i niebieskie pulsowanie RGB, puść i przytrzymaj ponownie. OLED powinien się wybudzić, a RGB wrócić do koloru aktualnego stanu. Następną pauzę sprawdź podczas kontrolnego wydruku.

## Walidacja programowa

- Obraz PG13 zbudowano dwa razy z tym samym SHA-256. Test rejestrów sprawdza pięciosekundowy cykl, przepełnienie zegara, spóźnioną krawędź PWM i powrót do światła stałego po zatrzymaniu STM32.
- Test przypiętego Klippera sprawdza ręczne On i Off z dotychczasowym IVB, a z podmienionym słownikiem MCU potwierdza wyłączną obsługę PG13 przez nowe firmware. Symulacja panelu obejmuje uśpienie, wybudzenie oraz ręczne przejęcie i ponowne włączenie automatyki.
- Dwie kompilacje GNU Arm 14.2.1 dały jednakowe pliki IVB i słowniki. Model rejestrów sprawdza 128 kombinacji RGB i PWM, priorytet błędu oraz cykl po resecie kolejki timerów. W 384 próbach na skompilowanym ARM sprawdzono okres sekundy, zmianę koloru podczas niskiej fazy PWM, przepełnienie zegara oraz spóźnione wywołanie.
- Odtwarzanie na przypiętym Klipperze sprawdza polecenia Fluidd, przyciski OLED, fazy grzania i podawania w realnej procedurze ładowania, zwykłą pauzę, błąd oraz odroczenie transmisji w oknie natywnego Z.
- Model panelu obejmuje 41 stron, 194 pozycje i 225 przejść, oba tryby timerów oraz podgląd Fluidd po zgaszeniu panelu. Instalator przeszedł aktualizację PANEL1 z zachowaniem własnych timerów i jasności oraz powrót po zasymulowanym błędzie uruchomienia.
- Odtworzenie na R30 potwierdza ustawienie każdego z 16 poziomów przed pierwszą komendą włączenia obrazu w obu trybach przesyłu. Test konsoli Fluidd sprawdza odczyt w stanie `off` i jawne wybudzenie. Test monitora materiału sprawdza osobno błąd kasety, błąd w trakcie wymiany oraz wymianę bez awarii.
- Odtworzenie PA15 sprawdza Powrót, przytrzymanie, spóźniony lub niepełny raport, uśpienie i wybudzenie oraz anulowanie kasety i szpuli. Odtworzenie pauzy sprawdza fiolet bez zmiany po otwarciu menu zadania oraz wznowienie z zachowaniem pliku, dyszy i współrzędnych.
- Test nowego IVB sprawdza pełny przebieg 500 ramek PWM na skompilowanym ARM, zawinięcie zegara i spóźnioną krawędź. Test rejestrów sprawdza zmianę sceny w trakcie błędu, zatrzymanie pulsowania i pierwszeństwo lokalnej sygnalizacji awarii. Odtwarzanie hosta sprawdza pojedynczą komendę przy zmianie sceny i brak dalszych pakietów RGB podczas pulsowania i cyklu błędu.
- Model skompilowanego ARM przeszedł przebiegi STEP PA6/PA7. W 400 przypadkach natywnego Z oba obrazy MCU dostarczyły 800 z 800 bajtów UART, z zerem przepełnień. Terminy Z w modelu były identyczne. Potwierdzenie płynności panelu, jakości światła i współpracy PWM z ruchem na drukarce wymaga próby sprzętowej.
