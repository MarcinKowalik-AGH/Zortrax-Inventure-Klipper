# R30: dostęp do dyszy i rozdzielenie OEM / Klipper

Data: 11 grudnia 2026. Baza: `69b55fc1da94f15eb748d56f9192a80cbae1e94b`.
Gałąź: `fix/inventure-full-validation-oem-maintenance-20261211`.

## Przyczyna zgłoszenia

Poprzednie przygotowanie serwisu przyjmowało `max(20, current_z)`. Po Home,
które pozostawiało już prześwit 20 mm, taki cel nie wykonywał dalszego zjazdu.
Prześwit wystarczający do przełączenia głowicy nie zapewniał dostępu kluczem.
Dotychczasowe testy sprawdzały ten prześwit, więc ich pozytywny wynik nie
potwierdzał wymaganego dostępu serwisowego.

Odczyt oryginalnego r0323 wskazuje wywołanie opuszczenia platformy
`0x0801D6C0` z `0x0801657A`, przed grzaniem i przejazdem głowicy na przód.
Nowa procedura używa dolnego celu rzeczywistego natywnego zakresu Z.
W bezczynnym serwisie bez pozycji wykorzystuje istniejące bazowanie do
krańcówki PE12; nie rozpoczyna pomiaru kontaktu dyszy ze stołem. Referencja
otrzymana wyłącznie na potrzeby serwisu nie uprawnia do druku.

Drugi błąd dotyczył prezentacji: dodatkowe funkcje portu dodawano do
oryginalnego drzewa, a prefiks `INVENTURE_` służył do przypisywania makr do
grupy OEM. Aktualizator R30 nie stosował też zmienionego grupowania w bazie
Moonrakera podczas zwykłej aktualizacji istniejącej drukarki.

## Zachowanie po poprawce

| Obszar | Zortrax Inventure | Klipper |
|---|---|---|
| Konserwacja głowic | Oryginalny kreator dla lewej albo prawej głowicy | Dodatkowe Clean nozzle / Clean hotend / Replace nozzle i ręczne narzędzia |
| Ustawienie dysz | Oryginalna kalibracja z wydrukiem wzorca XY | PAD, odczyt i wybór źródła offsetów, przegląd i zapis nowego pomiaru |
| Platforma | Oryginalne Platform leveling oraz Move the platform | Dodatkowe skróty Home i Klipper Bed Mesh |
| Grzanie | Heat the extruder: wspólne grzanie obu dysz | Ręczny wybór kanału i dodatkowe narzędzia grzania |
| Wentylatory | Oryginalny automatyczny Fan Test, tylko przy dostępnej zdolności MCU | Ręczny test sześciu kanałów R30 |
| Information | Firmware version, Printer information, oryginalny Help | Wersje hosta/portu, katalog błędów i pomoc do projektu |
| Ustawienia dodatkowe | Oryginalne pozycje z manifestu r0323 | Ustawienia wyświetlacza i dodatki portu |

Obie powierzchnie używają tych samych właścicieli procedur. Po otwarciu
kreatora w Fluidd nie jest dodatkowo wypisywany pełny techniczny obiekt
`V9_ZORTRAX`. Jawne polecenia diagnostyczne nadal zwracają swoje dane.

Wymiana dyszy zaczyna się od pełnego dostępu serwisowego, następnie obejmuje
parkowanie, grzanie obu dysz, wybór narzędzia, punkt X87,5 / Y33 i oryginalne
instrukcje operatora. Pierwsze podawanie następuje dopiero po zdjęciu dyszy:
do 100 mm z możliwością wcześniejszego Stop, potem 5 mm retrakcji. Po montażu
jest drugie podawanie do 100 mm, również zatrzymywane przyciskiem. Zakończenie
przywraca wcześniejsze nastawy temperatur. Szczegóły, anulowanie, pauza i
potwierdzenie montażu opisano w
[dokumencie konserwacji](INVENTURE_HOTEND_MAINTENANCE_R30.md).

Zgodnie z osobnym wymaganiem operatora dodatnia temperatura ustawiona w głównej
kontrolce Fluidd ma pierwszeństwo. W jej braku stosowany jest właściwy profil
materiału lub istniejąca wartość zastępcza. Jest to świadome wymaganie portu,
odrębne od odtworzenia oryginalnych ekranów i kolejności serwisu.

## Zabezpieczenie aktualizacji

Nowe makro `INVENTURE_KLIPPER_CALIBRATION` otrzymuje osobny plik include.
Aktualizator nie zastępuje dostrojonego `inventure_nozzle_offsets.cfg`, aby
dodać sam przycisk. Świeża instalacja i aktualizacja korzystają z tego samego
mechanizmu dodawania tego pliku.

Po Ready i weryfikacji aktywnego procesu aktualizator stosuje podział grup
Fluidd, zachowując widoczność makr, dodatkowe metadane i niezwiązane grupy.
Niepowodzenie odczytu kontrolnego uruchamia istniejący rollback konfiguracji,
runtime, ustawień usługi i zapisanych kluczy bazy Moonrakera.

Wersja prezentacji jest odczytywana przez
`INVENTURE_OLED_STATUS`: `oem_menu.partition_release` ma wartość
`OEM-R0323-KLIPPER-20261211`. Sam starszy, zachowany identyfikator silnika
`RC8-CONTROL-R7-HOMING-R38.6` nie identyfikuje nowych warstw interfejsu.

## GitHub i Codex na Orange Pi

Rozmowa ChatGPT i sesja Codex na Orange Pi nie synchronizują swoich katalogów.
Wspólnym punktem jest opublikowany commit GitHub. Codex pobiera ten commit,
sprawdza go i wykonuje instalację na urządzeniu, do którego ma bezpośredni dostęp.

Na istniejącym R30 właściwym instalatorem tej warstwy jest
`python3 trial/install.py --apply`. Instalator zachowuje już skonfigurowane
RFID. Instalacja od zera przez KIAUH używa `install-r30.py`; nie należy
zastępować aktualizatora warstwy R30 starszym instalatorem bazowym.

Przed aktualizacją lokalny Codex powinien zachować bieżące zmiany w swoim
repozytorium i utworzyć osobny checkout dokładnego opublikowanego SHA.
Należy zweryfikować wynik workflow **Validate current Inventure R30** dla tego
samego SHA, wykonać kopię aktywnego drzewa include i stanu usług oraz zapisać
wersję MCU i kalibrację. Dopiero wtedy uruchomić instalator i sprawdzić wynik.

Poprawka jest przeznaczona dla już zainstalowanego MCU:
`RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c`, połączenie
`/dev/ttyS5`, 750000 baud, InventureBoot 1.7. Nie zmienia aplikacji MCU,
bootloadera ani przyjętych silników Home i PAD.

Instalator respektuje oczekujące potwierdzenie montażu dyszy. Jeżeli dyszy nie
odkręcano i osłona pozostała prawidłowo zamontowana, **Nozzle and cover fitted**
potwierdza ten rzeczywisty stan; nie wymaga wcześniejszej wymiany dyszy.
Potwierdzenie musi pochodzić od operatora, który widzi drukarkę. Agent nie
powinien kasować blokady, wykonywać tego potwierdzenia za operatora ani
zastępować go restartem.

Po instalacji trzeba porównać PAD, pliki PID, SAVE_CONFIG, mesh oraz źródła i
zapas filamentu z kopią, sprawdzić nowy znacznik menu oraz oba interfejsy.
Fizyczne potwierdzenie pełnego zjazdu platformy i dostępu kluczem pozostaje
etapem wykonywanym przy drukarce.

## Weryfikacja i jej granice

Nowe regresje sprawdzają rzeczywiste makra i wybory OLED w zbudowanym runtime:
dwa narzędzia, oba sposoby wejścia, dostęp Z przed XY i instrukcją demontażu,
100/5/100 mm, wcześniejszy Stop, odtworzenie temperatur, przerwanie, utratę
referencji, błąd Z, pozostawiony montaż i blokadę po zdjęciu dyszy. Sprawdzają
także dokładne wiersze menu r0323, brak dodatków w OEM, kalibrację pod Klipper,
nieaktualne tokeny wyboru i migrację grup Fluidd.

`ci/check_inventure_r30.py` buduje runtime produkcyjną ścieżką i wykonuje
11 grup walidacji zarówno dla świeżej konfiguracji, jak i dla konfiguracji
z odtworzoną kalibracją. Raport zapisuje SHA, manifest źródeł i runtime oraz
wynik każdego etapu. Workflow GitHub dodatkowo wykonuje cały zestaw testów
jednostkowych, testy rejestrów MCU, produkcyjny Fluidd w Chromium i emulację ARM.
Wyniki należy czytać dla konkretnego commitu; wyniki poprzedniej gałęzi nie
stanowią walidacji tej poprawki.

Nie jest to stwierdzenie pełnej zgodności całego portu z OEM. W wydaniu z 11 grudnia automatyczny test wentylatorów był niedostępny. Aktualizacja hosta z 12 grudnia wykorzystuje cztery równoległe wyjścia SERVICE i okna tachometru istniejącego MCU R30. [Sekwencja i zgodność](validation/oem-maintenance-r0323/README.md#fan-test). Fizyczny czytnik SD MCU,
bezpośredni druk klasycznego `.zcode` z kontrolą OEM oraz trwałe wznowienie
**Save the print** po restarcie pozostają osobnymi brakami projektu.

## Źródła

- [Manifest 66 oryginalnych rekordów menu](validation/INVENTURE_OEM_MENU_R0323.json).
- [Audyt funkcji i tekstów Hotend maintenance](validation/oem-hotend-r0323/HOTEND_OEM_R0323_2026-12-11.md).
- [Oryginalne teksty Information](validation/oem-hotend-r0323/information_strings.json).
- [Instrukcja producenta dotycząca wymiany dyszy](https://support.zortrax.com/inventure-nozzle-replacement/).
- [Workflow walidacji](../.github/workflows/inventure-r30-validation.yml).
