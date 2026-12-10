# Inventure R30 — naprawa na podstawie przesłanych logów i konfiguracji

## Wynik i zakres

Ta aktualizacja rozwija zweryfikowaną bazę `1302ea5` o poprawkę wspólnego
wyboru temperatury dla makr Load/Unload, przekazanie tych makr do istniejącej
obsługi serwisu podczas pauzy oraz zachowanie usług zapisanych
w przeniesionych plikach konfiguracji. Obejmuje także wcześniejsze poprawki
przekazywania grzania, chłodzenia F2, wyboru dyszy, błędów wydruku i zapisu
zużycia kaset. Do instalacji służy jedna paczka z pełnym kodem i dopasowanym
Fluidd; dokładny commit zapisano w jej `release.json`.

Ponowną analizę oparto na rzeczywistych załącznikach użytkownika z 4, 7 i 8
grudnia, czterech archiwach konfiguracji z 1–3 grudnia oraz pełnych przekazaniach
na Google Drive z 1 i 5 grudnia. Datowane podsumowanie z 5 grudnia nie opisuje
wszystkich późniejszych usterek. Same testy konfiguracji fabrycznej również nie
odtwarzają stanu drukarki po wcześniejszej nieudanej czynności.

Weryfikacja obejmuje kod i symulowane odpowiedzi sprzętu. Nie wykonano zdalnej
instalacji, ruchu, grzania ani wydruku na fizycznej drukarce. Logi zawierają
również rzeczywisty brak potwierdzenia transportu filamentu i dwa wcześniejsze
zatrzymania pomiaru Z, których fizycznej przyczyny nie da się jednoznacznie
ustalić z zachowanego zapisu. Nie oznaczono ich jako naprawionych przez samą
zmianę hosta.

## Odczytane materiały

Przejrzano dziewięć archiwów logów, w tym najnowszy `klippy-7.log.zip`, oraz:

- `20261201-181203.zip` — 42 pliki w archiwum;
- `20261202-111438.zip` — 50 plików;
- `20261203-094636.zip` — 52 pliki;
- `20261203-131420.zip` — 54 pliki.

Są to liczby wszystkich plików wejściowych, a nie liczby aktywnych plików cfg.
Poszczególne aktywne drzewa include zawierają odpowiednio 19, 24, 24 i 25 plików.
Osiem bloków efektywnej konfiguracji w najnowszym logu jest identycznych.
Sumy kontrolne wejść zapisano w
[indeksie dowodów](validation/field-20261210/source-evidence.json). Prywatnych
pełnych logów ani bieżących plików konfiguracji nie dołączono ponownie do repozytorium.

Dokumenty źródłowe:

- [Przekazanie po wątku 4, 5 grudnia](https://docs.google.com/document/d/1x-aoULUyhJiWZAVEJm-kfifmatqOcTlldFKQwdC9ijQ/edit).
- [Przekazanie po wątku 3, 1 grudnia](https://docs.google.com/document/d/1OhbEDckq0YPfSecQh13CtfUWxkdkJC-tZiZoF0xP25c/edit).

## Co rzeczywiście pokazały logi

Numery wierszy odnoszą się do rozpakowanego pliku `.log`, bez usuwania
powtarzających się bloków konfiguracji i statystyk.

| Zdarzenie | Dowód | Rozwiązanie lub granica ustaleń |
| --- | --- | --- |
| Rozgrzana T0 ma 250°C, ale wejście do serwisu jest odrzucane | `klippy-7.log`, 19968–20152; cztery odmowy `Set native heater targets to zero before starting SERVICE heating or motion` | Poprawki `46e1256`, `b298a51` i `4ebaace` są już częścią paczki. Testy wykonują rzeczywiste polecenia grzania, wybór dyszy i ręczne E przez złożony Klipper. |
| Zatrzymanie MCU podczas grzania: `cooling tach feedback guard` | `klippy-7.log`, 13301–13530 oraz 16956–17185; F2 ma duty=0, window_duty=0 i edges=0 | Poprawka `d797aea` odtwarza żądanie chłodzenia przez kolejkę PWM po świeżym potwierdzeniu NATIVE. Odtworzono dokładnie różnicę między zapamiętanym 100% a rzeczywistym 0%. |
| Różna temperatura tej samej operacji zależnie od przycisku | Odtworzenie na obecnym hoście: zadane T0=250°C; karta Tool wybiera 250°C, makro `INVENTURE_UNLOAD TOOL=T0` wybiera 230°C | Nowa poprawka w `trial/user-material-temperature.patch` obejmuje również bezpośrednie makra `INVENTURE_LOAD` i `INVENTURE_UNLOAD`, obie dysze i jawne nadpisanie parametrem. |
| Zwykłe makra Load/Unload nie działają podczas pauzy, chociaż serwis z menu działa | Odtworzenie przez makro na rzeczywistym kodzie zaparkowanego zadania: `Service transport requires an idle printer; finish the native print first` | Makra przechodzą teraz do istniejącego właściciela pauzy, z tym samym przeglądem i zatwierdzeniem co menu. Bez `TOOL` otwierają wybór T0/T1. Zachowano odmowę przy aktywnym druku. |
| Start wydruku jest blokowany przez zapas kasety `interrupted` | Przekazanie z 5 grudnia opisuje rzeczywisty odmówiony start; zapis jest trwały | Host zachowuje rejestr. Nie wolno uznać starej wartości z RFID za pewny bieżący zapas ani ponownie użyć historycznej korekty 106500 mm. W nowszym `klippy-7.log` start korzysta już z prawidłowych bilansów i osiąga Ready. |
| Pauza po utracie potwierdzenia podawania T0 | `klippy-7.log`, 2682: A=1, B=0, fault=0, pulses=650, starts=50, pulse_age≈6178 ms, unverified_e_steps=2904 | W tym zapisie rzeczywiście przekroczono okno 3 mm bez nowego potwierdzenia P. Nie jest to stara odmiana błędu oparta wyłącznie na ujemnym bilansie. Pozostawiono kontrolowaną pauzę i dostęp do serwisu. |
| Ładowanie T0 kończy się `l3_no_transport` | `klippy-7.log`, 9410 i 10456: L3 wykonuje 240000 kroków, a P nie potwierdza transportu | Test zachowuje odmowę sukcesu bez transportu. Poprawiona obsługa ręczna pozwala kontynuować diagnostykę przy temperaturze wybranej przez operatora. Log nie dowodzi drożności toru ani rzeczywistego wypływu. |
| Wyładunek kończy się `unload_sensor_still_present`; U2 ma jeden krok | `klippy-7.log`, 10775, 15118 i 15378; brak impulsów P, A pozostaje 1 | Zapis odpowiada istniejącej gałęzi r0323: U1 kończy się po ciszy, U2 zachowuje tę samą podstawę ciszy i wykonuje jeden krok, potem U3. Nie zastąpiono jej samowolnie wydłużonym cofaniem. Ręczne E po odmowie jest testowane osobno. |
| Wyjątek reaktora podczas shutdown po zacięciu | `klippy(38).log`, 39056–39090 i 39326–39348 | Już naprawione przez `fb9db00`: zapis RFID odłożono poza handler, w którym pauza jest zabroniona. Aktualne testy obejmują obie kasety i odczyt trwałego stanu po przerwaniu. |
| Dwa zatrzymania pomiaru Z: `guard dropped` | `klippy(38).log`, 31778/31998 i 33627/33844; 101 cykli bez poprawy, net=best, clearance=0 | Brak zapisu rozstrzygającego dokładną przyczynę fizyczną. UART i ADC odpowiadały do shutdown. Nie zmieniono przyjętego algorytmu ani zabezpieczeń. |
| Konflikt PG13 po zmianie MCU | `klippy(38).log`, wyjątki od 27678, 28917, 30144 | Ścieżka odzysku `cad0a53` jest w paczce. Nowsze logi konfigurują ten MCU i dochodzą do Ready. |

`BlockingIOError` z `gcode.py:_respond_raw` jest przechwytywanym błędem zapisu
do pseudoportu odpowiedzi. Po nim drukarka nadal obsługuje Moonrakera; nie jest
to nieobsłużony wyjątek zatrzymujący druk. Podobnie pojedynczego ponowienia
identyfikacji MCU nie klasyfikuje się jako trwałej awarii, jeżeli dalsza część
tego samego logu pokazuje udane połączenie.

Log identyfikuje także Python **3.13.5** na Orange Pi. Główne zadanie pełnej
walidacji GitHub Actions ustawiono na tę samą wersję, aby wynik nie opierał się
wyłącznie na poprzednim środowisku testowym Python 3.11/3.12.
Lokalne odtworzenie na dokładnie Python 3.13.5 również przeszło: 9 grup walidacji
rzeczywistej konfiguracji oraz 22 grupy serwisu filamentu, w tym 28 wariantów
temperatur i cztery odtworzenia stanów transportu.
[Środowisko](validation/field-20261210/python313-environment.json) i
[wynik](validation/field-20261210/python313-result.json) zapisują wersje i sumy
źródeł. Test lokalny działał na x86_64; fizyczny Orange Pi jest aarch64.

## Jedna zasada temperatury

Po zmianie makra Load/Unload oraz wspólny serwis przestrzegają kolejności:

1. Jawny parametr temperatury podany w poleceniu przez operatora.
2. Dodatnia temperatura ustawiona dla wskazanej dyszy w głównym oknie Fluidd.
3. Temperatura z profilu materiału, gdy cel tej dyszy wynosi 0.

Ręczne Retract/Extrude używa wybranej T0/T1 i nie przestawia samodzielnie celu
grzania. Gotowość wynika z rzeczywiście zmierzonej temperatury oraz ustawionego
minimum ekstruzji (w tej konfiguracji 180°C). Zachowano odrębne przyciski Select T0
i Select T1. Jawne polecenie z parametrem `TEMP` nadal ma pierwszeństwo.

Regresja rozdziela kontrolę wybieranej temperatury na granicy wywołania procedury
od symulacji całego przekazania grzania i ruchu. Modelowane odpowiedzi MCU nie są
pomiarem fizycznego wypływu filamentu.

## Załadunek i wyładunek podczas pauzy

Zwykłe `INVENTURE_LOAD` i `INVENTURE_UNLOAD` korzystają z tej samej istniejącej
obsługi pauzy co karta Tool i menu OLED. Polecenie z `TOOL=T0` lub `TOOL=T1`
otwiera przegląd wskazanej dyszy. Bez `TOOL` najpierw wyświetla wybór dyszy.
Wyładunek respektuje faktycznie zapisane źródło filamentu; kaseta i szpula
nie otrzymują zamiennie swojej procedury.

Jawne `TEMP` zachowuje pierwszeństwo także po ponownym potwierdzeniu nastawy
oraz po sprawdzeniu toru i ponowieniu wcześniej nieudanego ładowania.
Anulowanie serwisu pozostawia zadanie na pauzie. Wznowienie wykorzystuje
istniejącą procedurę przywrócenia pliku, dyszy, logicznego E i pozycji XYZ.
Zmiana dotyczy przekazania polecenia i danych wyboru temperatury; nie
przepisuje przyjętej sekwencji ruchów.

Zaawansowane polecenia z `SPEED`, `MATERIAL` lub `INTERACTIVE=0` zachowują
dotychczasową ścieżkę serwisu wymagającego bezczynnej drukarki. Ich parametry
nie są pomijane przy próbie uruchomienia podczas pauzy.

## Zachowanie konfiguracji

Cztery rzeczywiste archiwa przeszły przygotowanie aktualizacji i odczyt przez
złożony Klipper. Sprawdzono niezmienność wejściowych plików, PID, bloku SAVE_CONFIG
i plików kalibracji. W kopii służącej do uruchomienia testu zastąpiono wyłącznie
ścieżkę czujnika temperatury hosta i katalog G-code ścieżkami środowiska testowego.
[Wyniki porównania](validation/field-20261210/operator-config-validation.json).

Osobno odczytano ostatnią konfigurację z logu z 8 grudnia: wszystkie **145 sekcji**
przeszło rzeczywisty loader Klippera i `check_config()`, w tym rejestrację obiektów
Moonrakera/RFID, mapowanie chłodzenia, F1/F4, współdzielony ekstruder i Home.
Zachowano wszystkie cztery zestawy PID. Wynik:
[walidacja konfiguracji z najnowszego logu](validation/field-20261210/latest-logged-config-validation.json).

W starych archiwach instalator stosuje już istniejące migracje limitów 30→60 mm/s
oraz 8,3→20 mm/s i przejście LED Power na właściciela MCU. Te zmiany zostały
wprowadzone wcześniej w projekcie. Najnowszy log zawiera już te wartości;
nie są nową modyfikacją przyjętych ruchów w tej aktualizacji.

Nowa poprawka instalatora eliminuje osobny błąd: usługa lub makro przeniesione
do podkatalogu mogły otrzymać drugiego właściciela z domyślną konfiguracją.
Odtworzenie przed poprawką nadpisywało `max_bed_span: 0.42` wartością `0.8`.
Po poprawce o dodaniu ustawień decydują sekcje całego aktywnego drzewa include.
Ustawienia i treść istniejących makr pozostają zachowane. W czterech rzeczywistych
archiwach usługi są w plikach katalogu głównego, dlatego tego błędu nie przypisuje
się jako przyczyny opisanych awarii użytkownika.

## Tożsamość hosta i firmware

Ostatni runtime w najnowszym logu to `model-20261208T130943240211`, uruchomiony
8 grudnia o 13:15:25 według zegara logu. Wersja `inventure-homing-r38.6+klipper.ee2c6fb6b00b`
identyfikuje bazowy Klipper, a nie wszystkie późniejsze nakładki. Sam zgodny
napis wersji bazowej nie dowodzi zainstalowania ostatnich zmian hosta.

Log reklamuje MCU:

```text
RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c
```

Jest to obraz z poprawką DIR. Porównano jego reklamowany identyfikator ze
słownikiem ponownego buildu; plik opublikowanego IVB i ponownie zbudowane IVB są
bajt w bajt identyczne. SHA-256:

```text
d47b4b5ce5fbb46150d4b4df5c1ca2d41b34d838cea131dd9e10d99b9b6f9c88
```

Nie odczytywano w tej sesji całej pamięci Flash drukarki. Paczka aktualizuje host
i Fluidd; nie wgrywa MCU. Nowszy log potwierdza udany Home XYZ, prime T1/T0
i `PRINT_START | Ready T0 | Mesh inventure_pads` (1244–1797). To potwierdzenie
konkretnego przebiegu, nie fizyczny odbiór wszystkich wariantów po serwisie i meshu.

## Testy i instalacja

Pełna baza wcześniejszej aktualizacji `1302ea5` przeszła 1111 testów głównych,
9 etapów dla każdej z dwóch instalacji, testy produkcyjnego Fluidd w Chromium
oraz ponowną kompilację i emulację ARM. Szczegóły, surowe wyniki i trzy zakończone
zadania GitHub Actions są w
[raporcie pełnej walidacji](INVENTURE_R30_VALIDATION_2026-12-10.md).
Nowe zmiany są dodatkowo sprawdzane na rzeczywistych konfiguracjach, poleceniach
makr i zapisanych stanach filamentu; wyniki są zapisane obok tego raportu.

**Końcowy pełny przebieg po poprawce pauzy na Pythonie 3.13.5: PASS.**
Uruchomiono wszystkie 86 modułów `tests/test_*.py`, każdy w osobnym procesie,
maksymalnie cztery równolegle. Wynik wynosi **1113/1113 testów PASS**, zero
błędów, niepowodzeń i pominięć, czas 275,278 s. Pełne manifesty źródeł przed
i po teście są identyczne. [Podsumowanie i wersje zależności](validation/field-20261210/python313-full/summary.json),
[pełna lista modułów](validation/field-20261210/python313-full/test-inventory.json)
oraz 86 osobnych logów są zachowane w tym samym katalogu.

Równoległy przebieg rzeczywistego instalatora i złożonego hosta na tym samym
Pythonie zakończył **9/9 etapów świeżej konfiguracji i 9/9 etapów konfiguracji
z odtworzoną kalibracją**, również bez zmian w plikach wejściowych.
[Wynik końcowy](validation/field-20261210/python313-installed/report.json)
wiąże test z manifestami runtime i obu konfiguracji. Obejmuje nowe scenariusze
makr pauzy, stare scenariusze runout/jam i błędy SD.

Oba końcowe przebiegi sprawdzały czysty lokalny commit
`f8f16729db23f02e299683441539c56f1c92a319`. Późniejsze zmiany dotyczą wyłącznie
dołączenia wyników i opisu weryfikacji. Identyfikator instalowanej publikacji
znajduje się w `release.json` paczki; sumy plików pozwalają porównać jej kod
z dokładnym stanem użytym w testach.

Osobny, zakończony wcześniej [przebieg GitHub Actions dla `f64ffc7`](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/48600879427)
ma **trzy zadania SUCCESS**: pełny host, produkcyjny Fluidd w Chromium i ARM.
Sekwencyjne `unittest discover` na Pythonie 3.13.5 wykonało tam także 1113
testów bez błędów; następnie przeszły oba warianty instalacji. Ten przebieg
poprzedza ostatnią poprawkę przekierowania makr pauzy, którą obejmują końcowe
testy lokalne opisane powyżej. [Wynik CI i identyfikacja artefaktu](validation/field-20261210/github-f64-validation.json).

| Kontrola uzupełniająca | Wynik |
| --- | --- |
| Regresja temperatury na wcześniejszym runtime | Oczekiwana porażka: `INVENTURE_LOAD TOOL=T0` wybiera profil 213°C pomimo celu Fluidd 250°C. |
| Ten sam test po poprawce | PASS: 28 wariantów obu dysz, makr, Tool/OLED, jawnego TEMP i profilu przy celu 0. |
| Pełny `replay_spool.py` | Exit 0; 22 grupy PASS, w tym cztery odtworzenia braku impulsów P i ręczne E po nieudanym wyładunku. |
| Zwykłe makra podczas pauzy na poprzednim runtime | Oczekiwana porażka: `Service transport requires an idle printer; finish the native print first`. |
| Pełny `replay.py` po poprawce pauzy | Exit 0; 247 komunikatów PASS, w tym nowe makra T0/T1 oraz dotychczasowe runout/jam i pause/resume obu źródeł z zachowaniem pliku, E i XYZ. Komunikaty oznaczają grupy scenariuszy, nie liczbę testów jednostkowych. |
| Zachowanie konfiguracji instalatora | 9 testów zachowania ustawień, 16 istniejących kontroli instalatora i 5 kontroli KIAUH — PASS. |
| Rzeczywiste konfiguracje użytkownika | Cztery archiwa oraz 145 sekcji z najnowszego logu — PASS. |

[Dokładny zakres regresji filamentu](FIELD_FILAMENT_REPLAY_2026-12-10.md) oraz
[wynik przed poprawką](validation/field-20261210/field-filament-temperature-red.log),
[wynik serwisu po poprawce](validation/field-20261210/field-filament-spool-green.log)
i [wynik cyklu druku](validation/field-20261210/field-filament-native-replay.log)
pozwalają oddzielić nową naprawę od wcześniej działających kontroli.
Dodatkowo zachowano [odmowę makra podczas pauzy przed poprawką](validation/field-20261210/field-filament-paused-red.log)
oraz [pełny przebieg z poprawionymi makrami pauzy](validation/field-20261210/field-filament-paused-green.log).

Paczka `INVENTURE_R30_20261210.zip` zawiera kod z historią potrzebną do
sprawdzenia przypiętego runtime, kompletny dopasowany Fluidd, sumy kontrolne,
instrukcję oraz `UPDATE.py`. Po rozpakowaniu na Orange Pi:

```bash
python3 UPDATE.py
```

Przed aktualizacją należy zakończyć lub anulować bieżące zadanie, wyłączyć cele
grzania oraz wykonać `FIRMWARE_RESTART` i poczekać na Ready. Jest to stan wejściowy
istniejącego instalatora: pozostawione po ruchu uzbrojenie MCU nie pozwala mu
bezpiecznie zatrzymać usługi. Skrypt nie wymusza przejścia przez tę kontrolę.
Instalator zachowuje konfigurację, przygotowuje nowy runtime, sprawdza go przed
aktywacją i po zmianie wymaga rzeczywistego Ready. Awaria przełączenia uruchamia
istniejącą procedurę przywrócenia poprzednich plików i usługi.

Po zakończeniu należy odświeżyć Fluidd. `UPDATE.py --verify-only` sprawdza
integralność paczki bez komunikacji z drukarką, a `--prepare-only` dodatkowo
rozpakowuje kod do osobnego katalogu bez zmiany usługi. Czynności serwisowe
i test fizycznego transportu wykonuje się już z nowym hostem.
