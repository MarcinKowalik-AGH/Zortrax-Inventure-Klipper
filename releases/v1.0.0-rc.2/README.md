# Zortrax Inventure R30 Dual 1.0.0 RC 2

Wydanie dla Zortrax Inventure Dual V9 z STM32F207 256 KiB i InventureBoot 1.7. Instalator nakłada R30 na jedną świeżą instancję Klippera, Moonrakera i Fluidd z KIAUH. Zawiera obsługę obu kaset RFID, wspólne procedury OLED i Fluidd oraz start, pauzę, wymianę i zakończenie druku z ostatniej walidacji.

| Składnik | Wersja |
| --- | --- |
| Zweryfikowany kod drukowania i instalatora | `62276d745bf50fa5529d8a71d9d6af08a508b4de` |
| Aplikacja MCU `INVENTUR.IVB` | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-710d47cd5819` |
| Fluidd Inventure R30 | `7bb1f52a46d330b1b7747a778fc8e6a8435ffd0b` |
| Domyślne połączenie P4 | `/dev/ttyS5`, 750000 baud |

## Nowa drukarka

1. Pobierz `INVENTURE_R30_RC2_KIAUH.zip` i `SHA256SUMS` z tego wydania. Uruchom `sha256sum --check SHA256SUMS` w katalogu pobrania. Po rozpakowaniu można w ten sam sposób sprawdzić pliki wewnątrz archiwum. Pakiet zawiera aplikację MCU, odpowiadający jej słownik, raport kompilacji, build Fluidd i tę instrukcję.
2. Na egzemplarzu z fabrycznym bootloaderem przygotuj najpierw InventureBoot 1.7. Jeśli aplikacja MCU jest inna niż podana w tabeli, skopiuj `INVENTUR.IVB` do głównego katalogu karty FAT32. W InventureBoot sprawdź nazwę pliku, zapisz aplikację i wykonaj **Verify Flash**. Do domyślnej instalacji hosta ustaw P4 na 750000 baud w `Diagnostics → UART → P4 baud rate`. Świeżo wgrany InventureBoot zaczyna od 250000 baud. [InventureBoot 1.7 i instrukcja dla fabrycznej V9](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Boot-Loader/releases/tag/v1.7)
3. Na Orange Pi uruchom Klippera, Moonrakera i Fluidd z KIAUH z ich startowym `printer.cfg`. Podłącz P4. Poniższe polecenia wykonaj jako użytkownik uruchamiający `klipper.service`. Instalacja pobierze przypięte pliki hosta i Fluidd z GitHuba.

```bash
git clone --single-branch --branch v1.0.0-rc.2 \
  https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper.git ~/inventure-r30-nvm &&
cd ~/inventure-r30-nvm &&
python3 install-r30.py --apply
```

Przy innym UART podaj `--serial` i wartość `--baud` ustawioną w InventureBoot. Instalator odczytuje tożsamość MCU przez P4 i zapisuje wyniki w `~/inventure-installations/model-…/`. Po `Ready` wykonaj na tym egzemplarzu własny FULL XYZ, mechaniczne poziomowanie i osobny pomiar pięciu punktów mesha. Zwykła instalacja stosuje nastawy początkowe R30 i pobiera wartości offsetów zapisane na danej płycie. Opcja przywrócenia pomiarów polowych służy wyłącznie przeniesieniu tej samej maszyny i tacki na inny host. [Pełna instrukcja KIAUH](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/v1.0.0-rc.2/docs/INVENTURE_R30_KIAUH_PL.md)

## Aktualizacja istniejącego R30

Przy bezczynnej drukarce z wyłączonymi celami grzania wybierz tag wydania. Aktualizacja zachowuje lokalną konfigurację, PID, `SAVE_CONFIG`, kalibracje i logi.

```bash
cd ~/inventure-r30-nvm &&
git fetch origin tag v1.0.0-rc.2 &&
git switch --detach v1.0.0-rc.2 &&
python3 trial/install.py --apply --rfid --fluidd-github
```

## Wyniki walidacji

- 8/8 grup walidacji offline R30 i 41/41 testów konfiguracji, instalatora, układu XY oraz cykli operatora.
- Świeża instalacja KIAUH oraz aktualizacja istniejącego R30 osiągnęły `Ready` w symulacji. Sprawdzono stronę Fluidd i odczyt zgodnego MCU na symulowanym P4.
- Start sprawdzono dla T0, T1 i Dual, w tym dla pliku z numerowanymi ruchami i zmianą toru kreski. Po wymianie filamentu obie kostki odtworzyły po 100 warstw i 3 586 ruchów odkładania. Próby objęły Cancel i Stop, a także pominięcie parkowania po Cancel przy aktywnej blokadzie i otwartych drzwiach lub małym prześwicie Z.

Do prób na drukarce pozostają przyczepność nowych kresek, parkowanie i doładowanie kaset pod obciążeniem. [Procedury i wyniki symulacji druku](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/v1.0.0-rc.2/docs/INVENTURE_R30_PRINT_LIFECYCLE_PL.md)
