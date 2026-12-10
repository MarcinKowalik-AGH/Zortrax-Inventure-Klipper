# Filament: odtworzenie zgłoszonych awarii i poprawka temperatury

## Potwierdzona poprawka

Wersja przed tą zmianą miała dwie różne ścieżki wyboru temperatury. Karta Tool
w Fluidd i menu OLED uwzględniały temperaturę ustawioną przez operatora na
głównym panelu. Dosłowne makra `INVENTURE_LOAD TOOL=T0` i
`INVENTURE_UNLOAD TOOL=T0`, także dla T1, pomijały ją i wybierały temperaturę
zapisanego profilu. Przy fabrycznym profilu oznaczało to np. 230°C mimo
ustawionych 250°C.

Patch `trial/user-material-temperature.patch` uzupełnia
`MaterialService.command` o tę samą funkcję `main_temperature`, której używają
karta Tool i OLED. Kolejność dla makr kasetowych Load/Unload wynosi teraz:

1. Jawne `TEMP=...` w poleceniu.
2. Dodatnia temperatura ustawiona przez operatora w głównym panelu Fluidd.
3. Temperatura z zapisanych ustawień filamentu lub profilu materiału.

Wyzerowanie celu Fluidd przywraca wybór profilu. Polecenia
`INVENTURE_LOAD_SPOOL ... TEMP=...` i `INVENTURE_UNLOAD_SPOOL ... TEMP=...`
nadal respektują jawny parametr `TEMP`. Zmiana dotyczy wyboru temperatury;
sekwencje ruchu, warunki czujników i budżety cofania pozostają dotychczasowe.

## Makra podczas pauzy

Końcowy przegląd integracji potwierdził drugi brak: zwykłe
`INVENTURE_LOAD`/`INVENTURE_UNLOAD` kierowały się także podczas pauzy do
serwisu drukarki bezczynnej. Przyciski Tool/OLED używały już właściciela
zaparkowanego wydruku, `PrintPause`. Odtworzenie literalnego makra przy
rzeczywiście zaparkowanym zadaniu w Klippy, przed zmianą, kończy się:

```text
Service transport requires an idle printer; finish the native print first
```

Zwykłe makra przekazują teraz tę czynność do tego samego `PrintPause`,
z jego dotychczasowym potwierdzeniem, kontrolą przepływu i osobnym Resume.
`TOOL=T0` i `TOOL=T1` otwierają przegląd wybranego narzędzia. Pominięcie
`TOOL` otwiera wybór T0/T1. Unload sprawdza zapamiętane źródło filamentu,
więc tor oznaczony jako szpula korzysta z istniejącego wyładunku szpuli.
Load nadal oznacza ładowanie kasety; ładowanie szpuli pozostaje pod
odpowiednim przyciskiem Tool/OLED.

Jawne `TEMP` zachowuje pierwszeństwo przed celem Fluidd również w pauzie,
po ponownym przeglądzie zmienionej nastawy i po wyborze **Filament reinserted**
przy nieudanym ładowaniu. Poprawka przenosi dane wyboru do istniejącej
procedury. Nie odtwarza Home ani nie przekazuje zaparkowanych osi do SERVICE.

Zakres wspólnego wejścia to `TOOL`, `TEMP` oraz standardowe `INTERACTIVE=1`.
Jawne zaawansowane opcje `SPEED`, `MATERIAL` lub `INTERACTIVE=0` zachowują
dotychczasową ścieżkę serwisową dla bezczynnej drukarki. Podczas pauzy nie
są po cichu pomijane. Zwykłe makra są nadal odrzucane podczas aktywnego
drukowania, przed jakimkolwiek ruchem lub zmianą grzania.

## Materiał źródłowy

Podstawą są rzeczywiste wpisy wykonania w przesłanym `klippy-7.log`.
Konfiguracji wypisanej przy starcie nie traktowano jako wykonanych poleceń.

| Właściwość | Wartość |
|---|---|
| SHA-256 źródła | `4f1738d675d2d91d4342a71f8f4577f3595667bcdd5578191dcccadf54ddcc75` |
| Rozmiar | 8 276 784 bajty |
| Liczba linii | 20 353 |
| Mały wyciąg do regresji | `tests/fixtures/field_filament_20261208.json` |
| Punkt odniesienia kodu | `1302ea5ff666311537341cabc34b33c8054e9f03` |

Fixture zawiera tylko stany potrzebne do odtworzenia warunków, ich numery
linii i sumę źródła. Nie zawiera pełnego logu ani identyfikatorów kaset.

## Co rzeczywiście pokazują logi

| Linie źródła | Obserwacja | Wniosek i sprawdzenie |
|---|---|---|
| 9409, 10455 | T0: `l3_no_transport`; A=1, B=0, zero impulsów; L1=19 693 kroki, L3=240 000 kroków | Po wykorzystaniu drogi L3 brak potwierdzenia transportu. Model z tymi warunkami nadal kończy operację błędem i wyłącza ruch/grzanie. |
| 10774, 15117, 15377 | T0: `unload_sensor_still_present`; A=1, zero impulsów; U1 około −4 mm, U2=−1 krok, U3 około −6 mm | Sygnał A nie zwolnił po ograniczonym cofnięciu. Nie ma podstaw, aby raportować pusty tor. Odtworzenie zachowuje tę odmowę. |
| 20131–20132, 20149–20152 | Cel T0=250°C, odczyt 251,1°C; odmowa `Set native heater targets to zero before starting SERVICE heating or motion` | Rzeczywista blokada przejścia z grzania natywnego do SERVICE w ówcześnie uruchomionym runtime. Obecny test uruchamia serwis z dodatnim celem i sprawdza poprawne przekazanie sterowania. |

Jednokrokowe U2 po ciszy impulsów w U1 jest opisanym zachowaniem OEM dla obu
narzędzi, a nie samodzielnym dowodem błędu długości cofania. Opis znajduje
się w `docs/FACTORY_LOAD_2026-11-10.md`, w części dotyczącej
`UNLOAD_QUIET` i `UNLOAD_A_TIMEOUT`. Z tego powodu nie wydłużono ślepo ruchu
i nie pominięto kontroli A.

Najnowsza zapisana sesja używała runtime `model-20261208T130943240211` oraz
MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`. Sam zapis
runtime nie potwierdza konkretnego SHA hosta. Nazwa i czas sesji poprzedzają
jednak kolejne poprawki z 8 grudnia: przekazanie grzania (`46e1256`),
ręczne E wybranego narzędzia (`b298a51`) i wybór celu Fluidd (`4ebaace`).
Te poprawki są już zawarte w sprawdzanym kodzie. Nowa poprawka opisana wyżej
usuwa dodatkową niespójność makr, która nadal występowała w `1302ea5`.

## Sprawdzenie przed poprawką i po niej

Nowa regresja uruchomiona przeciw niezmienionemu runtime zakończyła się
oczekiwanym błędem:

```text
AssertionError: ('INVENTURE_LOAD TOOL=T0', 250.0, 213.0, 250.0)
```

213°C to cel celowo odróżnionego profilu testowego: operator ustawił 250°C,
a poprzedni kod wybrał profil. Ten sam test po zastosowaniu poprawki
przechodzi. Test wykonuje zarejestrowane polecenia przez zainstalowany
Klippy, a nie samą pomocniczą funkcję rozstrzygającą temperaturę.

`trial/replay_spool.py` obejmuje teraz następujące nowe przypadki:

| Przypadki | Zakres |
|---|---|
| 16 | T0/T1 × Load/Unload × cel Fluidd 250°C, jawne TEMP przy 250°C, cel Fluidd 0°C z profilem, jawne TEMP przy 0°C |
| 8 | T0/T1 × Load/Unload z karty Tool/OLED, dodatni cel i profil po wyzerowaniu celu |
| 4 | T0/T1 × Load/Unload ze szpuli z jawnym TEMP=240 przy Fluidd 250°C |
| 4 | Brak impulsów w L3 oraz A=1 po unload, odtworzone z zapisanych warunków dla T0 i sprawdzone także dla T1 |

Log źródłowy w fixture dokumentuje T0. Odtworzenie T1 jest regresją drugiego
toru, nie twierdzeniem, że te konkretne wpisy pochodziły z T1.

Istniejący test ręcznego sterowania został wykonany razem z nowymi
przypadkami. Sprawdza oddzielne Select T0/T1, odmowę poniżej progu
ekstruzji, odblokowanie przy zmierzonej temperaturze 180°C oraz literalne
polecenia Fluidd `SAVE_GCODE_STATE`, `M83`, `G1 E...` i
`RESTORE_GCODE_STATE`. Po nieudanym unload z zajętym A odtwarza ponowne
ustawienie 250°C oraz ruch +2/−2 mm. Dodatkowe asercje potwierdzają
zachowanie celu 250°C i pozycji XYZ.

Test gorącego serwisu sprawdza również oczekiwanie na wyłączenie PWM,
ponowienie zajętego przejścia sterowania, chłodzenie z 262°C, anulowanie
oraz zmianę celu pomiędzy wyświetleniem i zatwierdzeniem dialogu. Wszystkie
te przypadki zakończyły się powodzeniem.

## Wyniki wykonania

| Uruchomienie | Wynik |
|---|---|
| Nowa regresja makr, runtime bez nowego fragmentu patcha | RED: exit 1, wybór 213°C zamiast 250°C |
| Pełny `trial/replay_spool.py`, runtime z poprawką | PASS: exit 0; 22 komunikaty grup PASS, w tym 28 przypadków temperatur i 4 odtworzenia z fixture |
| Pełny `trial/replay.py`, po pierwszej poprawce temperatury | PASS: exit 0; 235 komunikatów PASS |
| Literalne makro w zaparkowanej pauzie, runtime bez wspólnego przekazania | RED: exit 1, odmowa wymagająca bezczynnej drukarki |
| Pełny `trial/replay.py`, po poprawce przekazania makr w pauzie | PASS: exit 0; 247 komunikatów PASS |

Komunikaty PASS są grupami scenariuszy, nie liczbą pojedynczych asercji.
`replay.py` obejmował także ręczne E T0/T1 podczas pauzy, obsługę szpuli
i kasety podczas pauzy oraz wznowienie z zachowaniem pliku, logicznego E
i pozycji XYZ. Końcowy przebieg zawiera cztery dodatkowe scenariusze:
makra T0/T1 z kasetą oraz wyładunek zapamiętanej szpuli przez makro T0/T1.
Każdy sprawdza przegląd celu jawnego/dodatniego/zerowego, wybór dyszy,
anulowanie, ponowienie, wznowienie i odmowę makr po wznowieniu aktywnego
druku. Zachowano wszystkie dotychczasowe asercje runout/jam i porównania
3586 ruchów drukujących kostki po odzyskaniu z pauzy.

Powtórzenie używa istniejących punktów wejścia:

```bash
python trial/replay_spool.py /path/to/staged-runtime /path/to/inventure_model_trial.cfg
python trial/replay.py /path/to/staged-runtime /path/to/inventure_model_trial.cfg
```

`trial/install.py` już wywołuje oba skrypty podczas walidacji przygotowanej
instalacji. Nowe regresje wchodzą więc do tego samego sprawdzenia; nie
potrzeba osobnego polecenia instalatora.

## Granice potwierdzenia

To testy rzeczywistego kodu hosta ze sterowaniem MCU i czujnikami zastąpionymi
modelem. Potwierdzają wybór temperatury, obsługę poleceń, przejście grzania,
warunki przerwania i zachowanie stanu przy pauzie. Nie potwierdzają
fizycznego przepływu filamentu, działania enkodera ani siły napędu.

W szczególności A=1 i zero impulsów z logu nie rozstrzygają samodzielnie,
czy przyczyną jest filament, prowadzenie, mechanika, czujnik czy jego
połączenie. Nie usunięto zabezpieczenia tylko po to, aby taki stan został
oznaczony jako sukces. Odtworzenie pozwala natomiast oddzielić zachowany
warunek braku transportu od naprawionej odmowy grzania i od naprawionego
wyboru temperatury makr.
