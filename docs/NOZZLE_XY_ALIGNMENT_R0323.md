# Zortrax Inventure — kalibracja położenia dysz w XY

W menu OLED wybierz **Zortrax Inventure → Maintenance → Nozzle alignment calibration**.
W Fluidd tę samą procedurę otwiera przycisk **INVENTURE_NOZZLE_ALIGNMENT** lub
pozycja **Nozzle alignment calibration** w **INVENTURE_MAINTENANCE**.
Opis polecenia serwisowego poniżej używa podpisanych indeksów linii od −6 do +6.

Kreator drukuje dwa grzebienie na tacce. T0 drukuje linie bazowe,
a T1 nakłada na nie linie w drugim kolorze lub z materiału podporowego.
Po lewej stronie wybiera się parę dla Y, a po prawej parę dla X.
Na lewym grzebieniu porównaj pokrycie kolorów. Na prawym grzebieniu w r0323 wszystkie pary mają tę samą nominalną odległość w X. Sam numer najlepiej wyglądającej pary na zdjęciu nie pozwala obliczyć rzeczywistego błędu X.
Przed kalibracją wypoziomuj stół i załóż czystą, prawidłowo osadzoną
tackę. Załaduj oba materiały i dobierz do nich temperatury.
[Instrukcja Zortraxa, strony 33–36](https://support.zortrax.com/wp-content/uploads/2022/01/user_guide_zortrax_inventure_2021.03.12.pdf#page=33).

## OLED

Potwierdź czystą i wypoziomowaną tackę, załadowanie obu materiałów oraz
sprawdzoną wysokość obu dysz. W pozycji OEM obie dysze drukują prawy grzebień na siatce r0323. Po starcie ekran pokazuje etap przygotowania,
pomiaru i wydruku. Po ostygnięciu platformy i tacki obejrzyj wzorzec.
Wybierz linię w **Choose Left Y**, potem w **Choose Right X**, w zakresie
od 1 do 13. Środkowa linia na obu grzebieniach ma numer 7. API zapisuje tę samą linię jako 0.
Oba wybory zaczynają się od linii 7. Na ilustracji Y linia 1 jest na dole, a na ilustracji X po lewej. Panel podświetla wybraną linię. Zatwierdzenie prawej linii kończy wybór i przekazuje parę XY do zapisu. Komunikat o zapisaniu wyniku pojawia się po odczycie kontrolnym MCU. Fluidd udostępnia te same liczby i informuje o zapisie przed wyborem X.
Kreator OLED pokazuje także sesję uruchomioną z Fluidd.

Po potwierdzeniu startu kreator Maintenance odczytuje z MCU stan obu wlotów, zanim rozpocznie ruch lub grzanie. Dla źródła EXTERNAL obowiązuje zapisana opcja ignorowania czujników druku. Przy źródle CASSETTE wymagany jest sygnał obecności materiału. Brak odczytu wlotu zatrzymuje start. Czystość tacki i wysokości dysz sprawdza operator.

## Fluidd

W zainstalowanej konfiguracji wybierz **INVENTURE_NOZZLE_ALIGNMENT**.
Kreator używa tych samych opcji startu i wyboru co panel. Na R30 wymaga
`alignment_stages_abi=2` w odpowiedzi `INVENTURE_VERSION`.

### Osobny test diagnostyczny Klippera

Poniższe polecenia dotyczą wcześniejszego interfejsu serwisowego.

Skopiuj `config/INVENTURE_NOZZLE_XY.cfg` do katalogu konfiguracji drukarki
i dodaj `[include INVENTURE_NOZZLE_XY.cfg]` w `printer.cfg`. Możesz też
używać `INVENTURE_NOZZLE_XY_TEST` bez dołączania makra.
W `INVENTURE_VERSION` sprawdź, czy MCU zgłasza
`RC8-CONTROL-R7-NOZZLE-XY` i `nozzle_xy_abi: 1`.

Uruchom wydruk wzorców przy bezczynnej drukarce. Podane temperatury są
przykładem dla Z-PLA i Z-SUPPORT.

```gcode
INVENTURE_CONTROL MODE=SERVICE
ZORTRAX_NOZZLE_XY_TEST ACTION=START ACK=XY_PATTERN_SURFACE_READY T0_TARGET=210 T1_TARGET=215
ZORTRAX_NOZZLE_XY_TEST ACTION=STATUS
```

Gdy `STATUS` pokaże `phase: select`, odczytaj identyfikator sesji z pola
`run_id`. Poczekaj, aż platforma i tacka ostygną przed wyjęciem tacki do
odczytu. Wybierz najpierw pozycję z lewego grzebienia (Y), później z
prawego (X). Linie biegną od −6 po stronie mniejszej współrzędnej do +6 po
stronie większej. Linia 0 leży w środku. W przykładzie wybrano Y−1 i X+1.
Zastąp `<run_id>` wartością z własnego raportu.

```gcode
ZORTRAX_NOZZLE_XY_TEST ACTION=LINE AXIS=Y LINE=-1 RUN_ID=<run_id>
ZORTRAX_NOZZLE_XY_TEST ACTION=LINE AXIS=X LINE=+1 RUN_ID=<run_id>
ZORTRAX_NOZZLE_XY_TEST ACTION=STATUS
```

Po sprawdzeniu kandydata zatwierdź zapis tej samej sesji.

```gcode
ZORTRAX_NOZZLE_XY_TEST ACTION=APPLY ACK=XY_PATTERN_READ RUN_ID=<run_id>
```

`ACTION=STOP RUN_ID=<run_id>` przerywa wskazaną sesję. Jeśli najlepsza para
ma wartość −6 albo +6, zatwierdź jej poprawkę, oczyść tackę i powtórz wydruk.
Brzeg wzorca nie rozstrzyga, czy większa poprawka wyrówna dysze dokładniej.

## Przebieg ruchu

Kreator wykorzystuje wspólne bazowanie, mechaniczne przełączenie dysz i
pomiar rozwarcia PC14 na padzie. Dwie próbki T0 i trzy T1 ustalają lokalny
poziom Z dla drukowania każdego wzorca. Każda dysza drukuje 28 odcinków,
czyli po 13 linii i jednej poprzeczce na grzebień. Po ostatnim odcinku T0
stół opuszcza się o 10 mm przed zmianą dyszy. Po ostatnim odcinku T1 stół
opuszcza się o kolejne 10 mm względem wysokości wydruku T1. Głowica
parkuje nad koszem z wybraną T1. W Maintenance, w trybie OEM, stół następnie
wraca do dolnej pozycji przed wyborem linii. R30 wykorzystuje dolną referencję
ustaloną na początku tej samej sesji. Zjazd wymaga potwierdzenia PE12 i otwartego
styku dyszy PC14. Po zatrzymaniu wyjść i zwolnieniu SERVICE można wyjąć ostygłą
tackę. Zatwierdzony później wybór XY trafia do pamięci MCU.
Wyniki pomiaru Z służą temu wydrukowi. Zatwierdzanie XY zapisuje
wyłącznie poprawki XY.

## Nastawy

Domyślne temperatury OLED i Fluidd można zmienić opcjami
`nozzle_xy_t0_target` i `nozzle_xy_t1_target` w `[inventure_mcu]`.
Parametry `T0_TARGET` i `T1_TARGET` ustawiają temperaturę pojedynczej
sesji uruchamianej z Fluidd. W kreatorze OEM kolejność wyboru celu wydruku dla każdej dyszy to jawna nastawa sesji, bieżąca nastawa operatora z Fluidd, jawna wartość konfiguracji i temperatura z katalogu rozpoznanego materiału. Przy braku danych firmware używa 230°C. Nastawy przygotowania to 200°C dla T0 i 160°C dla T1. T1 przechodzi na 200°C między lewym i prawym grzebieniem T0. Dodatnia nastawa głównego regulatora ma pierwszeństwo również w przygotowaniu. Po pomiarze danej dyszy następuje oczekiwanie na jej temperaturę wydruku. Obowiązuje zakres kalibracji 200–230°C.

| Parametr | Domyślnie | Znaczenie |
|---|---:|---|
| `T0_TARGET`, `T1_TARGET` | 210 / 215°C | Cele oddzielnych regulatorów, 200–230°C |
| `MAX_POWER` | 40% | Limit mocy każdej z grzałek |
| `X_MODE` | OEM_R0323 w Maintenance, DIFFERENTIAL_X w bezpośrednim poleceniu serwisowym | Stopniowana pozycja T1 w X. W `STOCK_REFERENCE` wzorzec X dopuszcza wybór neutralnej linii 0 |
| `XY_STEP_MM` | 0,05 mm | Przyrost poprawki między wariantami, 0,025–0,15 mm |
| `PATTERN_SHIFT_X`, `PATTERN_SHIFT_Y` | 0 mm | Przesunięcie obu grzebieni sprawdzane dla całej trajektorii |
| `T0_PROFILE` | `STANDARD` | Profil T0 lub `MATERIAL14` z fabrycznej ścieżki ID 14 |
| `T0_GAP_MM`, `T1_GAP_MM` | 0,8 / 1,1 mm | Odległości drukowania od zmierzonego poziomu dyszy |
| `PATTERN_LIFT_MM` | 0,2 mm | Dodatkowy prześwit na przejazd do początku linii |
| `PATTERN_TRAVEL_SPEED`, `PATTERN_Z_SPEED`, `PATTERN_E_SPEED` | 30 / 2 / 10 mm/s | Prędkość przejazdu, Z i ograniczenie prędkości retrakcji |
| `T0_FLOW`, `T1_FLOW` | 100% | Mnożniki podania materiału dla linii |
| `Z_MAX_SPREAD_MM` | 0,15 mm | Dopuszczalny rozrzut punktów odniesienia danej dyszy |

Limit 960 000 kroków E obejmuje łączny ruch ekstrudera w sesji.
Przy domyślnych nastawach plan `STANDARD` obejmuje 714 240 kroków,
a `MATERIAL14` 851 040. Wartości te dotyczą samych grzebieni. Pełny kreator z przygotowaniem materiału zużywa 902390 kroków dla STANDARD. MATERIAL14 z pełnym przygotowaniem przekracza budżet R30. Plan przekraczający limit jest odrzucany
podczas sprawdzania nastaw.

### Próba z rozbiegówką dla każdej dyszy

Do sprawdzenia słabo widocznego nadruku T1 można włączyć dwie dodatkowe linie
parametrem serwisowym `PRIME_LINES=1`. Zwykły start z Maintenance zachowuje
fabryczną geometrię. Po pomiarze danej dyszy powstaje osobna linia na pustej
części tacki, od X=15 do X=50 mm. T0 drukuje przy Y=17 mm, T1 przy Y=26 mm.
Obie używają odstępu T0 od **własnego** pomiaru styku i profilu drukowania
pierwszej warstwy T0. Przy domyślnym przepływie każda podaje nominalnie 10,5 mm
filamentu. Przed przejazdem z rozbiegówki T1 nad grzebień stół zwiększa odstęp.
Grzebienie zachowują własne profile T0/T1 i dotychczasowe 28 odcinków na dyszę.
Plan sprawdza dodatkowe ruchy XY i uwzględnia całe podanie oraz retrakcje w limicie MCU.

Przykład powtórzenia próby z 15 grudnia z zachowaniem temperatur i rozstawu tej próbki:

```gcode
INVENTURE_NOZZLE_XY ACTION=START X_MODE=OEM_R0323 PRIME_LINES=1 XY_STEP_MM=0.10 T0_TARGET=220 T1_TARGET=220 ACK=XY_PATTERN_SURFACE_READY
```

W próbie bez rozbiegówek z 15 grudnia 2026 r. (12:25–12:38 UTC, host
`532e5955a8cea31a05f7d8ac878c1c4581ee3385`, sesja `6afa7587f7864f0a9901275cc8c0ccc1`)
podczas drukowania przez T1 zakres próbek temperatury tej dyszy wynosił
217,48–220,36°C przy nastawie 220°C. Operator zgłosił, że na tacce widać
bardzo mało linii T1. Licznik zakończonych ruchów potwierdził 28 odcinków
każdej dyszy. Odczyt po tej próbie zachował rewizję 4 kalibracji.
Przy ocenie następnej próbki obejrzyj najpierw obie rozbiegówki.
Jeżeli linia T1 na pustej tacce jest ciągła, a nadruk na T0 zanika,
zapisz tę różnicę. Wybór Y wymaga czytelnych linii obu kolorów.

Kalibracja wyznacza poprawki XY położenia T1 względem T0.
Argument `LINE` podaje pozycję względem środka bezpośrednio, od −6 do +6.
Korekta jest przyrostowa według wzoru `nowy offset = poprzedni offset − LINE × krok`.
Standardowe 0,05 mm daje do ±0,30 mm na przebieg w każdej osi.
Domyślny geometryczny odstęp dysz w X wynosi 10,8 mm. Zapisane X/Y są
poprawkami względem tej geometrii. W układzie serwisowym dodanie
dodatniej poprawki do logicznego położenia dyszy oznacza odsunięcie
karetki w ujemnym kierunku na tej osi.

`APPLY` atomowo zapisuje wynik w `inventure_nozzle_xy.json` obok
`printer.cfg`. `STATUS` pokazuje ostatnio zapisane poprawki w polu
`stored_residual_mm`. Kolejny wzorzec używa tych poprawek.
Późniejsze użycie tego pliku podczas zwykłego druku wymaga integracji
z natywną zmianą narzędzia. Osobna próba
[wysokości Z dysz](NOZZLE_Z_TEST_R0323.md) podaje wynik w osi Z.

## Weryfikacja z firmware 1.6.1 r0323

| Etap | Ustalenie z aplikacji OEM | Adres |
|---|---|---|
| Start | Kreator sprawdza tackę i kosz, odczytuje dostępne dane materiałów | `0x08018584–0x08018638` |
| Temperatura przy przygotowaniu | T0 200°C i T1 160°C. T1 zaczyna dogrzewanie do 200°C jeszcze podczas drukowania T0 | `0x08018654–0x08018660`, `0x080187D8–0x080187DC` |
| Temperatura wzorca | Faktyczne nastawy zależą od katalogu materiałów. Brak rozpoznanej pozycji zwraca 230°C. Przykłady z katalogu to Z-PLA 210°C, Z-PLA Pro 200°C, Z-SUPPORT 215°C i Z-SUPPORT Premium 220°C | `0x08014B18`, `0x08014B50`, `0x08018796`, `0x080188DE`, `0x08029DB8` |
| Lewy wzorzec Y | Poprzeczka od (10; 95,5) do (10; 35,5). Linie X od 10 do 55 mm dla Y równych 65,5 + 5 × indeks. W T1 firmware dodaje do Y także 0,05 × indeks | `0x08018390–0x0801841F` |
| Prawy wzorzec X | Poprzeczka od (132,5; 43) do (72,5; 43). Linie Y od 43 do 88 mm dla X równych 102,5 + 5 × indeks. Oba narzędzia wywołują ten sam generator z tą samą siatką XY. Na oryginalnym ekranie linie X liczy się od lewej. Sam numer pionowej pary o najlepszym pokryciu nie potwierdza wielkości przesunięcia X, ponieważ w tym grzebieniu brak stopniowanego przesunięcia | `0x08018420–0x0801848B`, wywołania `0x080187E6` i `0x08018920` |
| Ruch jednej linii | Uniesienie o 0,2 mm, przejazd, opuszczenie, podanie E, druk, retrakcja i 2 mm wyjazdu w kierunku linii. Rekordy profili dotyczą kolejno T0 standard, T0 materiał 14 i T1 | `0x08017F40`, `0x08036BA8`, `0x08036BC4`, `0x08036BE0` |
| Po wydruku T1 | Po ostatnim grzebieniu X firmware wywołuje parkowanie XY, a następnie dolną pozycję Z przed pokazaniem lewych linii Y. Po wyborze prawej linii X zapisuje wynik i pokazuje zakończenie. | wywołania `0x08018920`, `0x080189C6`, `0x080189D8`, `0x08018A36`, `0x08018ABE` |
| Ocena | Wewnętrzny wybór od −6 do +6, na fabrycznym ekranie 1–13 ze środkiem 7. Najpierw Y i rekord 8, następnie X i rekord 7. Nowa poprawka to stara minus wybór × 0,05 mm | `0x0801821C`, `0x080182D8`, `0x08018A4E–0x08018A6E`, `0x08018AA0–0x08018ABE` |

Dla osi ze znaną referencją oryginalny pomocnik `0x0801D6C0` korzysta z zapisanej
głębokości platformy lub domyślnych 135 mm. Przy braku referencji potrafi szukać
dolnego wyłącznika. W R30 ruch SERVICE kończy się na fizycznym PE12 z limitem
wyliczonym z wykonanych kroków Z. [Analiza dolnej pozycji OEM](validation/oem-hotend-r0323/HOTEND_OEM_R0323_2026-12-11.md#opuszczenie-platformy-przed-dostępem-do-dyszy).
[Instrukcja producenta dotycząca wyjęcia tacki](https://support.zortrax.com/nozzle-alignment-calibration/).

W trybie `DIFFERENTIAL_X` Klipper dodaje w prawym grzebieniu
stopniowany przyrost X dla T1, analogicznie do fabrycznego grzebienia Y.
Dzięki temu wybór prawej pary wynika z widocznej zmiany pokrycia.
W tym dodatkowym trybie OLED i Fluidd pokazują pozycje −6 do +6 z neutralnym 0 w środku. W Maintenance oba interfejsy pokazują fabryczną numerację 1–13.
W pozostałych wymiarach wzór zachowuje fabryczne położenia, długości i
rozstaw. Zakres temperatur ogranicza się do 200–230°C. Fabryczny profil
ruchu `MATERIAL14` dotyczy Z-SEMIFLEX, którego katalogowa temperatura
235°C wykracza poza ten zakres.

Podstawą jest `application_r0323.bin` (SHA-256
`9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`)
i listing Thumb z archiwum projektu
`ZORTRAX_INVENTURE_KOMPLET_2026-10-02_CZESC_1_z_2.zip`. Archiwum źródeł
RC7.2 zawiera test `test_alignment_binary_oracle.py`, który porównuje
oba oryginalne generatory, ruch E i końce odcinków z odtworzoną geometrią.

## Próba serwisowa nadruku T1 na zachowanym wzorze

`INVENTURE_NOZZLE_XY ACTION=OVERLAY_T1` służy do sprawdzenia drugiego
koloru, gdy oba grzebienie T0 ukończyły się przed błędem pomiaru T1.
Operator potwierdza przez `ACK=T0_PATTERN_FIXED` tę samą, nieporuszoną
tackę, przyleganie wzorca T0, czystą dyszę i odsłonięte pole. Odtwórz
parametry poprzedniego wzorca, w tym `X_MODE=OEM_R0323`, nastawy
temperatury, przesunięcie, szczeliny, rozstaw i opcję rozbiegówek.
`T0_REFERENCE_MM` oznacza zmierzoną od PE12 wysokość ostatniego
ukończonego rozwarcia T0 z tego wydruku.

Program ponownie bazuje osie i mierzy dwa rozwarcia referencyjne T0 oraz
trzy T1. Porównuje ostatnią wysokość T0 z zachowaną, z tolerancją
`Z_MAX_SPREAD_MM`. T0 pozostaje bez podawania filamentu. Po zaliczeniu
obu pomiarów program drukuje rozbiegówkę T1 (jeżeli włączona) i oba
grzebienie, parkuje i opuszcza stół. Wynik `overlay_done` raportuje
28 odcinków T1. Ta próba diagnostyczna zachowuje dotychczasowe offsety.
Wybór linii i zapis kalibracji należą do ukończonej procedury dwukolorowej.

## Odbiór kreatora na R30, 16 grudnia 2026

Poprzedni host `c21aecb1c214f0b777f49ef115f0d0dc6da28fdb` wygaszał okno Fluidd po rozpoczęciu pomiaru, pokazywał na panelu listę zamiast fabrycznego rysunku i prowadził oba regulatory do temperatury druku już od początku. W próbie z tego dnia użyto dodatkowo serwisowego kroku 0,10 mm i rozbiegówek. Wartości z tej próbki nie zostały zapisane w trakcie tej naprawy.

| Sprawdzenie | Wynik | Dowód |
|---|---|---|
| Geometria i podanie na grzebieniach | PASS, program | Porównanie trajektorii przygotowanego runtime z wykonaniem ARM. 84 odcinki dla T0 standard, T0 materiał 14 i T1. Początek, koniec, wyjazd i kroki E dla każdego odcinka. |
| Ilustracje wyboru | PASS, program | Funkcje Thumb `0x0801821C` i `0x080182D8` wygenerowały 26 stanów bufora SSD1322. Reprodukcja poprzez `ci/extract_alignment_selectors.py application_r0323.bin selectors.zlib`. SHA-256 spakowanych ilustracji `995526a8bcebe7e7f577a10dc80d844ee9d8ed7594b80554d69dbd29ba3cc4c8`. |
| Wybór i zapis | PASS, symulacja | Makro Fluidd, start, klawisze panelu od pozycji 7, lewa linia 9, przycisk Fluidd dla prawej linii 6, kolejka i odczyt nowej rewizji MCU po wznowieniu. |
| Przygotowanie cieplne | PASS, program | Przebieg generatora na R30, pomiary T0 i T1, 5 mm odstępu po pomiarze przed zmianą temperatury, dogrzewanie T1 podczas drugiego grzebienia T0 i przejęcie regulatora przy zmianie dyszy. |
| Przygotowanie obu dysz nad koszem | PASS, program | `0x08012318`, `0x0801206C`, `0x08012168`. Punkty 5/10/0 lub 6/9/0, retrakcja 25 mm, wybór dyszy, podanie T0 18 mm lub T1 21 mm. Nad koszem 24 odcinki ruchu X z podaniem materiału. Pierwszy podaje 1036 kroków, kolejne 23 po 2073. Po trzech przejazdach szczotki następuje retrakcja 1,5 mm dla T0 lub 4 mm dla T1. |
| Nowy wydruk, oględziny OLED i dopasowanie na fizycznej tacce | WAITING_FOR_OPERATOR | Potrzebna jest czysta tacka z odsłoniętym polem i dwa załadowane filamenty. |

Port wykorzystuje zaakceptowane mechaniczne bazowanie, wybór dyszy i nadzorowany ruch R30. Nadal obowiązują odstęp 10 mm przy zmianie narzędzia, serwisowy limit szybkości retrakcji 10 mm/s i dopuszczona temperatura wydruku 200–230°C. Port wykonuje przygotowanie materiału z `0x08012318` przed każdym kolorem. Oczekiwanie przy koszu obejmuje pierwszą retrakcję, objętą na R30 kontrolą temperatury E. Weryfikacja rzeczywistego wypływu materiału pozostaje próbą sprzętową. Oryginalny zapis rekordu Z podczas pomiaru i oddzielne zapisy rekordów Y/X różnią się od zasad integracji R30: pomiar służy wyznaczeniu płaszczyzn tego wzorca, a po wyborze X właściciel kalibracji zapisuje atomowo zaakceptowaną parę XY z zachowaniem wcześniej skalibrowanego Z i PAD.

### MCU i próba na drukarce

Poprzedni R30 DIR wymaga temperatury roboczej obu dysz podczas pomiaru Z.
Oryginał r0323 mierzy T0 przy nastawach 200°C i 160°C. Host wymaga do tej
procedury możliwości `INVENTURE_ALIGNMENT_STAGES_ABI=2` i odmawia startu na
starszym obrazie jeszcze przed przejęciem grzania lub ruchu. Oddzielny tryb
MCU zachowuje kontrolę temperatury ekstruzji i mechaniczne blokady R30.
Przy pomiarze T1 dopuszcza stygnięcie T0 po potwierdzonym przełączeniu.
Instrukcja, pełne SHA hosta, identyfikator MCU i suma obrazu są w paczce
`INVENTURE_R30_OEM_ALIGNMENT.zip` z walidacji tego commitu. Na drukarce ze
starszym MCU nowy wydruk ma stan BLOCKED. Po aktualizacji wymaga obecności
operatora, czystej tacki i obu filamentów. Ocena wcześniejszych zdjęć nie
potwierdza nowego wzorca ani korekty X.

### Pomiar T1 po wydruku T0, 16 grudnia 2026

Przy 230/230°C obraz MCU zakończony `1c63bad76aaf` wykonał oba grzebienie T0
i przełączył głowicę. T1 dotarła na pad. Przy cyklu 512 jej odczyt wciąż się
stabilizował. T1 nie rozpoczęła ekstruzji. Rewizja offsetów pozostała równa 4.
[Raport fizycznej próby](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/releases/download/inventure-r30-oem-alignment-20261216/RAPORT_PROBY_OEM_230_T1_20261216.md).

Wersja ABI 2 kończy każdy pomiar wzorca po 201 kolejnych rozwarciach PC14
bez nowego minimum, tak jak funkcja r0323 pod adresem `0x0801DC70` z argumentem
200. Dotyczy to obu dysz. Okno ruchu, czas, nadzór MCU i sprawdzenie
końcowej pozycji rozwarcia pozostają aktywne. Procedura poziomowania, Home,
PAD i osobny test diagnostyczny mają własne zasady.

Test sprzętowych rejestrów odtwarza trzy zarejestrowane punkty T1. Pomiędzy
odczytami i po ostatnim odczycie czujnik jest symulowany. Przy stabilnym
dalszym odczycie zarówno r0323, jak i nowy kod kończą na cyklu 645 przy
534 krokach. Osobno sprawdzono wyłączenie po przekroczeniu czasu i odmowę
przy niepełnym pomiarze. Pełny wydruk obiema dyszami wymaga odbioru
na fizycznej drukarce z nowym MCU.
