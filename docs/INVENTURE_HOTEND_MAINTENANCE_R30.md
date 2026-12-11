# Konserwacja głowic OEM i narzędzia Klipper w R30

## Konserwacja z menu Zortrax Inventure

Na OLED wybierz **Zortrax Inventure → Maintenance → Hotend maintenance**,
a następnie **Left hotend maintenance (model)** dla T0 albo
**Right hotend maintenance (support)** dla T1. W Fluidd te same pozycje są pod
makrem **INVENTURE_MAINTENANCE → Hotend maintenance**. W zaparkowanej pauzie
wejście **Hotend maintenance** otwiera tę samą procedurę.

Wybranie głowicy rozpoczyna jeden kreator odpowiadający r0323. Nie ma po nim
dodatkowego wyboru Clean nozzle / Clean hotend / Replace nozzle. Bezpośrednie
polecenie `INVENTURE_HOTEND_MAINTENANCE TOOL=T0` lub `TOOL=T1` ma to samo
działanie. Polecenie bez TOOL otwiera wybór głowicy.

Przygotowanie sprawdza zamknięcie przednich drzwi i górnej klapy, obecność
platformy i kosza oraz zwolnienie zamków. Wymaga **Door lock → Disabled**;
ustaw tę politykę przed uzbrojeniem MCU. Następnie:

1. Opuszcza platformę do dolnego celu wynikającego z bieżącego natywnego
   zakresu Z. To pełny dostęp serwisowy, a nie wcześniejszy prześwit 20 mm.
   Nie wpisuje uniwersalnej wysokości 135 lub 150 mm w miejsce geometrii drukarki.
2. Na bezczynnej drukarce bez referencji używa istniejącego bazowania do PE12
   oraz istniejącego bazowania Y/X ze zwolnieniem krańcówek. Nie uruchamia
   pomiaru kontaktu dyszy T0 ze stołem. Otrzymana referencja służy wyłącznie
   bieżącemu serwisowi; nie staje się pomiarem Z dopuszczającym druk.
3. Parkuje przez istniejącą trasę nad koszem, nagrzewa obie dysze, wybiera
   właściwą głowicę i dojeżdża do punktu serwisowego X87,5 / Y33.
4. Pokazuje oryginalną instrukcję założenia rękawic. Po potwierdzeniu pokazuje
   zdjęcie osłonki PTFE i odkręcenie dyszy kluczem. W tej ścieżce nie ma
   dodatkowego podania filamentu przed zdjęciem dyszy.
5. Po **Nozzle removed** podaje filament do limitu 100 mm. Środkowy przycisk
   OLED albo **Stop extrusion** w Fluidd kończy podawanie wcześniej. Następnie
   cofa filament o 5 mm i prosi o usunięcie wytłoczonego materiału.
6. Prosi o wkręcenie nowej dyszy i założenie osłonki. **Nozzle fitted** potwierdza
   montaż i uruchamia drugie podawanie do 100 mm, również zatrzymywane przyciskiem.
   Po nim nie ma dodatkowej retrakcji 5 mm.
7. Prosi o usunięcie materiału. Po zamknięciu drzwi i klapy **Material removed /
   Finish** odtwarza poprzednie nastawy obu dysz i wraca nad kosz.

Udane zakończenie wraca bez dodatkowego ekranu do wyboru lewej lub prawej
głowicy. Podczas pauzy wraca do strony zadania, która zachowuje blokadę
wznowienia po zdjęciu dyszy i udostępnia anulowanie wydruku.

Temperatura wpisana ręcznie w głównej kontrolce Fluidd ma pierwszeństwo, jeśli
pozostaje bieżącą dodatnią nastawą danego kanału. W innym przypadku używany jest
profil materiału, a podczas pauzy uwzględniana jest temperatura zadania. Procedura
przed startem sprawdza granice obu kanałów. Udane zakończenie odtwarza dokładnie
nastawy sprzed serwisu, także wartości zerowe. Anulowanie, timeout, utrata
referencji albo naruszenie interlocku przerywające procedurę wyłączają grzanie
serwisowe obu dysz. Odmowa końcowego przejazdu przy otwartych drzwiach pozostawia
bieżący ekran, aby operator mógł zamknąć osłony i potwierdzić zakończenie.

Podawanie i retrakcja używają istniejącego natywnego właściciela E oraz odcinków
po najwyżej 1 mm. Dla kasety zachowana jest kontrolowana rezerwacja transportu:
tryb 1 przy podawaniu i istniejący tryb 4 przy cofaniu. Brak potwierdzonego źródła
lub obecności filamentu nie uruchamia automatycznego ładowania. Przy braku
podania nie następuje również retrakcja. Limity 100/5/100 mm pochodzą z OEM;
czasowanie i szybkość wykonuje istniejący port R30. Nie oznacza to odtworzenia
przebiegu impulsów TIM10 co do mikrosekundy.

## Anulowanie i potwierdzenie montażu

**Cancel maintenance** kończy serwis bez dodatkowego przejazdu głowicy.
Blokada montażu jest zapisywana już przed pokazaniem instrukcji odkręcenia
dyszy: po wyświetleniu tego ekranu program nie wie, czy operator zdążył ją zdjąć.
Anulowanie nie usuwa tej blokady.

`INVENTURE_HOTEND_MAINTENANCE ACTION=STATUS` odczytuje aktualny etap i
`refit_needed`. Podczas przygotowanego serwisu pokazuje również `access_z_mm`,
nastawy serwisowe i nastawy przeznaczone do odtworzenia. Są to dane hosta,
nie niezależne potwierdzenie mechanicznego położenia głowicy lub montażu dyszy.

Jeżeli dysza nie została odkręcona, nie trzeba jej zdejmować, aby wyjść z
anulowanej procedury. Po sprawdzeniu, że dysza i osłona pozostały prawidłowo
zamontowane, otwórz `INVENTURE_HOTEND_MAINTENANCE` i wybierz **Nozzle and cover
fitted**. Ten przycisk tylko potwierdza rzeczywisty stan montażu; nie grzeje,
nie podaje filamentu i nie przemieszcza osi. Zamknięcie drzwi i klapy pozostaje
osobnym warunkiem przed kolejnym ruchem.

Jeżeli dysza lub osłona zostały zdjęte, potwierdzenie należy wykonać dopiero po
ich ponownym zamontowaniu. Restart, ręczne skasowanie stanu albo automatyczne
kliknięcie przez agenta nie są potwierdzeniem montażu. Instalator sprawdza ten
stan przed zmianą runtime.

Nie należy mylić **Nozzle and cover fitted** po anulowaniu z **Nozzle fitted**
w działającym kreatorze: ten drugi przycisk rozpoczyna opisane wyżej podawanie.

W pauzie serwis wykorzystuje istniejącą referencję wydruku i zachowuje jego
zapisany punkt. Po pokazaniu instrukcji zdjęcia dyszy wznowienie pozostaje
zablokowane również po potwierdzeniu montażu. Położenie końcówki dyszy mogło się
zmienić; anuluj zadanie i sprawdź ustawienie dysz przed kolejnym drukiem.

## Dodatkowe narzędzia wyłącznie pod Klipper

**Klipper → Hotend tools** oraz `INVENTURE_HOTEND_TOOLS` zawierają rozszerzenia
portu: **Clean nozzle**, **Clean hotend**, **Replace nozzle**, ręczny wybór
temperatury i dodatkowe operacje select / heat / purge / wipe / feed / retract.
Nie są przedstawiane jako oryginalny katalog Hotend maintenance r0323.

Te dodatkowe kreatory zachowują własne wcześniejsze limity 5/20/5 mm. Zewnętrzne
czyszczenie bez odkręcania dyszy może pozostawić możliwość wznowienia wydruku
po potwierdzeniu przepływu. Korzystają z pełnego dolnego celu serwisowego i tych
samych zabezpieczeń dostępu.

## Dowody i zakres weryfikacji

[Odczyt r0323, adresy funkcji, kolejność i teksty](validation/oem-hotend-r0323/HOTEND_OEM_R0323_2026-12-11.md)
identyfikuje aplikację SHA-256
`9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268`.
Wywołanie dolnego Z `0x0801D6C0` występuje pod `0x0801657A`, przed grzaniem,
wyborem narzędzia i punktem 11. Referencję PE12 opisuje także
[audyt bazowania](Z_CONTACT_AND_HOMING_R0323.md). Ikony zdjęcia i montażu dyszy
pochodzą z oryginalnych deskryptorów `0x0802DA74` oraz `0x0802D8E0`; ostrzeżenie
i oczekiwanie używają już dostępnych oryginalnych zasobów.

Replay z zainstalowanymi modułami wykonuje rzeczywiste polecenia przycisków
Fluidd i OLED przy modelowanych silnikach Home, wejściach i grzałkach. Sprawdza
pełny dolny cel przed XY, brak kontaktowego Home w bezczynnym serwisie OEM,
brak E przed zdjęciem dyszy, obie pętle i retrakcję, Stop, anulowanie przed i po
instrukcji zdjęcia, prawdziwe potwierdzenie pozostawionego montażu, stare tokeny,
utratę referencji, błąd zjazdu Z, odtworzenie temperatur, bezpośredni powrót do
menu głowic i pauzę z oboma kierunkami zmiany T0/T1 oraz powrotem do strony
zadania. Zabezpieczenia drukowania nie uznają referencji serwisowej za
kalibrację Z. Odbiór rzeczywistego dostępu ręką, położenia platformy i działania
mechanicznego na drukarce pozostaje odrębnym etapem od tych testów oprogramowania.
