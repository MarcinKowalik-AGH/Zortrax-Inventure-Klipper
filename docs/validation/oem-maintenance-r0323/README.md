# Heat the extruder i Fan Test — dowody r0323

Źródło: przekazana aplikacja OEM `application_r0323.bin`, początek obrazu
`0x08010000`, SHA-256
`9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`.
Wyciągi `.asm` pochodzą z przekazanego `full_linear_thumb_r0323.txt`.
Adres callbacku w tabeli menu zawiera bit Thumb; poniżej podano adres kodu.

## Heat the extruder

Rekord menu `0x20000a04`, callback `0x080163C4`.

1. Wyświetla komunikat z deskryptora `0x08036AF4`: `Please wait`.
2. Wywołuje `0x08014B9C` dla dyszy 0 i 1. Ta funkcja pobiera pole `+0x14`
   z tabeli temperatur ładowania/wyładowania materiału; wartość zastępcza
   wynosi 230°C.
3. Przekazuje obie temperatury do wspólnego oczekiwania `0x0802130C`.
   W menu nie występuje wybór T0/T1 dla tej czynności.
4. Po osiągnięciu temperatur pokazuje komunikat z `0x08036890`:
   `WARNING: Hot extruder.` / `Extruder heating is done.` i czeka na
   potwierdzenie użytkownika.
5. Przywraca obie temperatury z pól `0x200024F0` i `0x200024F4`, następnie
   wraca do Maintenance (`0x20000A8C`).

Port hosta w `trial/inventure_oem_maintenance.py` używa istniejącej kontroli
NATIVE oraz dwóch istniejących kontrolerów temperatury Klippera. Nie wykonuje
Home, wyboru dyszy ani ruchu osi. Zachowuje uzgodnioną z użytkownikiem regułę:
dodatnia temperatura ustawiona na głównej karcie Fluidd ma pierwszeństwo,
następnie profil materiału i temperatura domyślna. Po udanym potwierdzeniu
przywraca wcześniejsze cele; anulowanie, błąd lub przekroczenie czasu zerują
cele obu dysz. Nie przywraca grzania po przerwaniu połączenia.

Samo grzanie akceptuje także dodatnie nastawy poniżej temperatury ekstruzji,
np. 100°C, w granicach `min_temp`/`max_temp` grzejnika oraz górnego limitu
serwisowego. Nie wymaga `min_extrude_temp`, ponieważ nie przesuwa filamentu.

OLED i jego podgląd we Fluidd wyświetlają pomiary i cele T0/T1 w °C,
animację grzania dyszy oraz pasek postępu wspólny z Fan test. Postęp jest
liczony względem temperatur początkowych każdej dyszy. Wskazanie zależy od
dyszy dalszej od swojego celu i dochodzi do 99% podczas stabilizacji. Oba
dotychczasowe warunki gotowości sterowników PID muszą być spełnione, aby
pojawiły się ostrzeżenie OEM, komunikat o zakończeniu i przycisk OK.
W czasie nagrzewania działa Cancel. Aktualizacja pomiarów zachowuje aktywny
przycisk i jego token. Wykres postępu i odczyty T0/T1 to adaptacja portu;
teksty oczekiwania i zakończenia pochodzą z r0323.

## Fan Test

Rekord menu `0x200009c4`, callback `0x08015E28`.

- Cztery kanały z tachometrem: Extruder Front, Extruder Bottom, Chamber Left,
  Chamber Right. Nie ma wyboru sześciu kanałów ani ręcznego PASS/FAIL.
- Jednoczesne pełne sterowanie 255, 2 s ustalenia, 20 okien pomiarowych.
- Wyłączenie na 2 s, następnie minimalne sterowanie każdego kanału (96),
  kolejne 2 s ustalenia i 20 okien pomiarowych.
- Próbki przechodzą przez istniejący algorytm średniej z obcięciem według
  odchylenia standardowego i progi fabryczne; wynik kanału wymaga poprawnego
  pomiaru dla obu prędkości. Interfejs pokazuje Functional albo Faulty.
- Oryginalny komunikat podczas pomiaru brzmi `Fan test running.` / `Please wait.`.

Na R30 DIR menu **Maintenance → Fan test** i makro Fluidd
`INVENTURE_FAN_TEST_START` rozpoczynają tę samą próbę. Orange Pi zleca czterem
wyjściom SERVICE F0–F3 pełny bieg, przerwę i bieg minimalny. MCU odmierza
PWM 400 Hz i jednosekundowe okna tachometru. Dwie pary raportów UART muszą
należeć do tego samego okna MCU. Host pomija rozruch i powtórki, a do oceny
potrzebuje dwudziestu kolejnych pełnych okien na każdym biegu. Wspólna funkcja
`fan_test_result` oblicza wartość z tych okien. Wyniki
**Functional** i **Faulty** odpowiadają dwóm pomiarom każdego kanału.
Na pełnym biegu R30 przyjmuje co najmniej 90% niższego wskazania z dwóch
prób odniesienia z 12 grudnia 2026 r. Dolny próg zaokrągla się w górę
do całej jednostki. Górne granice pochodzą z r0323.

| Kanał OEM | Pełny bieg, próby 1 / 2 | Akceptowany zakres pełnego biegu |
|---|---:|---:|
| Extruder Front | 131 / 133 | 118–260 |
| Extruder Bottom | 99 / 99 | 90–205 |
| Chamber Left | 48 / 48 | 44–105 |
| Chamber Right | 47 / 47 | 43–105 |

Na wolnym biegu kryterium operatora jest wspólne dla czterech kanałów.
Przy każdym z 20 kolejnych okien MCU host odczytuje świeże liczniki
zboczy narastających p0–p3, również poza aktywną częścią PWM. Sprawdza
przyrost w każdej z czterech części pomiaru (5, 5, 5 i 4 odstępy między
odczytami). Do zaliczenia wystarcza co najmniej jeden impuls w każdej części.
Odczyt zastany po rozruchu, pojedynczy impuls i zatrzymanie na całą część
pomiaru nie potwierdzają ciągłych obrotów. Brak świeżej telemetrii lub cofnięcie
licznika przerywa pomiar. Licznik może przejść przez zero po 2³² impulsach.

W historii procedury i w `klippy.log` pola `full` i `low` oznaczają nadal
znormalizowane wartości z okien PWM. Wynik wolnego biegu określają
`low_raw_edges` (łączna liczba impulsów między pierwszym i ostatnim
odczytem) i `low_active_quarters` (ile z czterech części wykazało obrót).
Reguła dotyczy oceny testu serwisowego R30. MCU nadzoruje chłodzenie
podczas pracy drukarki własnym mechanizmem.
Nazwy ekranowe pochodzą z menu OEM. W mapie okablowania R30 F2 jest fizycznie
po prawej stronie komory, F3 po lewej.

Próba wymaga bezczynnej drukarki, wyłączonych grzałek, świeżych pomiarów
dwóch dysz i trzech temperatur komory do 40°C oraz zakończonego chłodzenia
ochronnego. Każde żądanie PWM ma własny limit czasu w MCU. Anulowanie
wycofuje żądania czterech wyjść. Sprzętowe chłodzenie ochronne zachowuje
pierwszeństwo. Wynik wymaga prawidłowej telemetrii z obu etapów.
Ręczny test sześciu kanałów pozostaje w **Klipper → Fans**. Dwa wyjścia
bez tachometrów nie należą do oryginalnego automatycznego testu.

Profil diagnostyczny ze starszym dedykowanym interfejsem MCU zachowuje
dotychczasową ścieżkę. Profil bez obsługiwanego interfejsu nadal pokazuje
informację o niedostępności. R30 korzysta z istniejącego firmware
`RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`.

## Walidacja

`trial/replay_oem_maintenance.py` ładuje rzeczywiście złożony Klippy i
konfigurację instalacyjną. Sprawdza oba grzejniki, oczekiwanie na oba pomiary
i kontrolery, zachowanie wcześniejszych temperatur, jednorazowe potwierdzenie,
anulowanie, timeout, utratę czujnika/kontroli, częściową odmowę rozpoczęcia,
blokadę podczas druku/pauzy oraz brak komend wykonawczych przy niedostępnym
teście wentylatorów. Osobna symulacja zgodnego interfejsu weryfikuje cztery
wyniki z wszystkich próbek obu prędkości. Regresja R30 uruchamia również przyciski Fluidd i OLED, sprawdza poprawny i zatrzymany kanał, odmowę przy gorącej dyszy oraz anulowanie. Test rejestrów sprawdza cztery jednoczesne wyjścia i dwie prędkości na kodzie MCU. To testy programu i modeli
interfejsów, nie pomiar rzeczywistej temperatury ani obrotów drukarki.
