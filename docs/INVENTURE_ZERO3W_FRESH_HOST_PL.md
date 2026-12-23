# Inventure R30 na nowym Orange Pi Zero 3W

Instrukcja dla działającego Armbiana Debian 13 Trixie na Zero 3W A733. Najpierw
instalujemy jedną instancję Klippera, Moonrakera i Fluidd przez KIAUH, następnie
pełny host Inventure z tego repozytorium. Instalator przełącza usługę na
przypięty runtime Inventure, instaluje konfigurację, OLED, RFID i build Fluidd.

## 1. Konto hosta

Wykonaj jako `root` na Orange Pi. `adduser` poprosi lokalnie o nowe hasło dla
konta `klipper`; to hasło będzie też używane przez `sudo`.

```bash
apt-get install -y git sudo python3 python3-venv
if ! id klipper >/dev/null 2>&1; then
    adduser --gecos 'Klipper' klipper
fi
usermod -aG sudo,dialout,tty klipper
su - klipper
```

## 2. Osobny UART2 na pinach 11/13

Używamy osobnego UART2 (`/dev/ttyS2`), tak jak w konfiguracji A733 Zero 4.
Na Zero 3W producent podaje następujące mapowanie. Połączenie wykonaj przy
wyłączonym zasilaniu płytek; sygnały mają poziomy TTL 3,3 V.

| Fizyczny pin Zero 3W | Sygnał | Połączenie z P4 Inventure |
| --- | --- | --- |
| 11 | PB0 / UART2 TX | RX |
| 13 | PB1 / UART2 RX | TX |
| 14 | GND | GND |

Piny 8/10 są UART0 konsoli rozruchowej. Skrypt poniżej dodaje nakładkę `uart2`,
zachowuje inne nakładki i ustawienia konsoli oraz zapisuje kopię pliku boot.
Wykonaj jako `klipper` po zmianie użytkownika w kroku 1:

```bash
git clone --single-branch --branch fix/zero3w-fresh-r30-20261224 https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper.git ~/inventure-r30
sudo python3 ~/inventure-r30/scripts/inventure_zero3w_uart2.py --apply
sudo reboot
```

Przy wyborze USB–UART przed pierwszą instalacją pomiń skrypt UART2 i podaj
w kroku 4 właściwy `/dev/serial/by-id/...` zamiast `/dev/ttyS2`.

## 3. Jedna instancja z KIAUH

Po restarcie połącz się z Maca jako nowy użytkownik; w potwierdzonej instalacji
Zero 3W ma adres `192.168.4.152`.

```bash
ssh klipper@192.168.4.152
ls -l /dev/ttyS2
git clone https://github.com/dw-0/kiauh.git ~/kiauh
~/kiauh/kiauh.sh
```

W menu **Install** zainstaluj **Klipper** (jedną instancję), **Moonraker**
i **Fluidd**. Wybierz Python 3 i standardowe ścieżki. Moonraker powinien
odpowiadać na porcie 7125. Dla Fluidd można pozostawić port 80. Zachowaj
startowy `printer.cfg` KIAUH do uruchomienia instalatora Inventure.

## 4. Pełny host Inventure

Wykonaj jako `klipper`, po zakończeniu KIAUH. Użyj gałęzi z poprawką świeżej
instalacji opisanej w komunikacie publikacji tej instrukcji. P4 w InventureBoot
1.7 ma być ustawiony na dotychczasowe 750000 baud. Drukarka powinna być bezczynna
z wyłączonymi celami grzania.

```bash
cd ~/inventure-r30
python3 install-r30.py --serial /dev/ttyS2 --baud 750000 --apply
```

Instalator sprawdza istniejący MCU przez P4, przygotowuje pełny runtime,
konfigurację i Fluidd, wykonuje walidację, a potem oczekuje na **Ready**.
Wyniki są w `~/inventure-installations/model-…/result.json`. Po udanej
instalacji otwórz `http://192.168.4.152/` i odczytaj w konsoli Fluidd:

```gcode
INVENTURE_VERSION
INVENTURE_OLED_STATUS
```

Przy przenoszeniu tej samej drukarki i tacki opcja
`--restore-field-calibration` przywraca opublikowane PAD, poziomowanie i mesh
po porównaniu ich z aktywnym PAD MCU. Zwykła instalacja pobiera przesunięcia
z MCU, ale nie przypisuje historycznego mesha do dowolnej drukarki.

## Zgodność i sprawdzenie poprawki

Podstawa hosta: wydanie `inventure-r30-oem-probe-20261217`, commit
`a1acdcc86b773a00e9519ea8534f1642339807ba`. Poprawka świeżego instalatora dodaje
dokładną wersję MCU `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-261eadb32c53`
z tego wydania. Wymaga dla niej `INVENTURE_ALIGNMENT_STAGES_ABI=2`, właściciela
Power LED oraz RGB scenes, wraz z istniejącymi kontrolami P4 i pozostałych ABI.
Starsze jawnie obsługiwane obrazy R30 zachowują dotychczasowe wymagania.

Testy używają słownika wyodrębnionego z opublikowanego `INVENTUR.IVB` po
weryfikacji sum ZIP i IVB. Sprawdzają przyjęcie zgodnego obrazu, odrzucenie
niezgodnych wersji i ABI oraz wyłącznie odczytowy preflight UART. Dotychczasowe
testy KIAUH obejmują konfigurację startową, ochronę istniejących plików,
kalibrację, odczyt P4 i wdrożenie Fluidd. To weryfikacja programowa; start
pełnego stosu na tym Zero 3W i stabilność jego UART wymagają sprawdzenia na
urządzeniu.

Nakładkę i numer portu sprawdzono w DTB oraz `sun60i-a733-uart2.dtbo` z obrazu
Armbian 26.11.3 / Linux 6.6.98: alias `serial2` wskazuje `uart@2502000`, pinctrl
używa PB0/PB1, a nakładka ustawia `uart2` na `okay`. Piny fizyczne potwierdza
instrukcja producenta, tabela UART w rozdziale 3.16.5.

Prędkości 1500000 i 2000000 są dostępne w argumentach instalatora, ale ustawienie
musi być takie samo w MCU, hoście i użytym interfejsie szeregowym. Obsługa
wyższej prędkości przez adapter USB nie potwierdza jeszcze stabilności połączenia.

[Procedura KIAUH R30](INVENTURE_R30_KIAUH_PL.md) ·
[Źródło KIAUH](https://github.com/dw-0/kiauh) ·
[Opis pinów UART0 i konsoli Zero 3W](https://github.com/PeterJBurke/installmavlinkrouterorangepizero3w)
