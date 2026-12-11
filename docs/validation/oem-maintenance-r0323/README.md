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

Obecna aplikacja MCU R30 udostępnia test ręczny: jeden kanał 255/OFF oraz
obserwację jego pracy. Nie zapewnia automatycznego testu czterech kanałów przy
dwóch prędkościach. Z tego powodu **automatyczny OEM Fan Test pozostaje
niedostępny w aktywnym profilu R30**; ekran mówi o tym wprost i niczego nie
włącza. Dotychczasowy ręczny test F0–F5 działa w Klipper → Fans.

Jeśli host otrzyma istniejący, zgodny interfejs automatycznego testu oraz
diagnostyczny profil z `allow_actuators: False`, adapter korzysta z jego
oryginalnej kontroli temperatur, wyników 20+20 próbek i anulowania. Samo
istnienie nazwy polecenia w profilu NATIVE nie usuwa ograniczenia. Ta zmiana
nie modyfikuje MCU i nie uzasadnia wgrywania innego firmware wyłącznie w celu
zmiany układu menu.

## Walidacja

`trial/replay_oem_maintenance.py` ładuje rzeczywiście złożony Klippy i
konfigurację instalacyjną. Sprawdza oba grzejniki, oczekiwanie na oba pomiary
i kontrolery, zachowanie wcześniejszych temperatur, jednorazowe potwierdzenie,
anulowanie, timeout, utratę czujnika/kontroli, częściową odmowę rozpoczęcia,
blokadę podczas druku/pauzy oraz brak komend wykonawczych przy niedostępnym
teście wentylatorów. Osobna symulacja zgodnego interfejsu weryfikuje cztery
wyniki z wszystkich próbek obu prędkości. To testy programu i modeli
interfejsów, nie pomiar rzeczywistej temperatury ani obrotów drukarki.
