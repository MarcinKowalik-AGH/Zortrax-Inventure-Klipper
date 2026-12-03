# Zortrax Inventure R30 — RC 1.0

Pierwsze zintegrowane wydanie dla **Zortrax Inventure Dual V9** ze STM32F207 256 KiB i InventureBoot 1.7. Host działa na Orange Pi z UART P4 `/dev/ttyS5` przy 750000 baud. Pakiet odtwarza profil z konfiguracji z 3 grudnia 2026 i zawiera poprawkę kierunku ruchu przy powrocie z `SERVICE` do `NATIVE`.

## Zakres

- Bazowanie X/Y według zmierzonego zwolnienia krańcówek, niezależne kontaktowe Home Z przez T0, mechaniczne poziomowanie platformy i osobny zapis pięciopunktowego mesha.
- Tune z pozycją karetki, pięcioma punktami, rzeczywistymi temperaturami i celami grzania oraz procedurą FULL XYZ. Wspólne polecenia w OLED i Fluidd.
- FULL z przygotowaniem dysz na gorąco, retrakcją i czyszczeniem. Weryfikowany zapis offsetów w bankach fabrycznych A/B z odzyskiwaniem kolejki i wznowieniem timera ADC po zapisie Flash.
- Start Orca dla T0 i T1, wybór dyszy ze wspólnym silnikiem E, ładowanie kaset i szpul, parkowanie, pauza, obsługa braku materiału i wznowienie. W repozytorium są próby pierwszej warstwy i kostki PLA dla obu dysz.
- Przedni przycisk Power, uśpienie OLED i podgląd w Fluidd, oświetlenie RGB, nadzór chłodzenia, temperatury Host i MCU. Stan konfiguracji diody przycisku Power to `Output unassigned`.

## Pliki i instalacja

| Składnik | Wersja |
| --- | --- |
| Kod hosta, źródła MCU i procedury | Tag `v1.0.0-rc.1` |
| `INVENTUR.IVB` | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-710d47cd5819` · [źródłowy commit artefaktu](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/7335a55a39871057c6e16a2a9344939e8022d22e) |
| `INVENTURE_FLUIDD_WEB_R30_TOOL.zip` | Pełny pakiet Fluidd 1.37.7 z nałożonymi przypiętymi aktualizacjami R30 · [ostatni build](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/e393212d10320249d6c9e9212848bb8ebd1e2f57) |
| `INVENTURE_RC_1.0_FIELD_CONFIG.zip` | Kopia 24 aktywnych plików `.cfg` i czterech plików danych z konfiguracji z 3 grudnia, do porównania i odtwarzania na tej maszynie |

Sprawdź `SHA256SUMS`, wgraj `INVENTUR.IVB` z karty FAT32 przez InventureBoot 1.7 i poczekaj na `Ready`. Na instalacji z działającą bazą R30 wykonaj poniższe polecenia jako użytkownik Klippera, przy bezczynnej drukarce z celami grzania ustawionymi na zero.

```bash
cd ~/inventure-r30-nvm &&
git fetch origin tag v1.0.0-rc.1 &&
git switch --detach v1.0.0-rc.1 &&
python3 trial/install.py --apply --temperatures --fluidd-github
```

Instalator zachowuje lokalną konfigurację, PID, `SAVE_CONFIG`, kalibracje i logi. Opcja `--fluidd-zip /ścieżka/INVENTURE_FLUIDD_WEB_R30_TOOL.zip` z `SHA256SUMS` w tym samym katalogu umożliwia użycie pobranego pakietu. Jeśli przygotowujesz bazowy host R30 z obsługiwanego wcześniejszego hosta, przełącz repozytorium na `v1.0.0-rc.1` i uruchom `python3 install-new-host.py --repair-home-procedures --with-xy-step-timers --serial /dev/ttyS5 --baud 750000 --apply`. Potem użyj instalatora wersji Dual. Kopia polowa zawiera dane jednej drukarki i tacki. Na innym egzemplarzu zastosuj własną kalibrację. [Bazowy host R30](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/v1.0.0-rc.1/docs/INVENTURE_XY_STEP_R30.md) · [Instalator Dual](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/blob/v1.0.0-rc.1/trial/README_PL.md)

## Stan pomiarów i walidacja

Zachowany PAD odpowiada potwierdzonej rewizji 2. Przesunięcie karetki T1 w osiach X/Y/Z wynosi `[-10.954688, 0.330469, 1.636534]` mm. Wybrany `inventure_pads` ma rozstęp pięciu odczytów `0.0823 mm`. Suma SHA-256 pliku PAD i pliku poziomowania zgadza się z odwołaniami w meshu. Kopia zawiera cztery strojenia PID w bloku `SAVE_CONFIG`.

Na kopii konfiguracji instalator przeszedł osiem etapów offline z zachowaniem bajtów aktywnych plików `.cfg`. Testy MCU odtworzyły błąd kierunku i potwierdziły jego usunięcie. Kompilacja ARM, testy rejestrów i zgodność protokołu oraz formatu NVM z dotychczasowym obrazem V9 przeszły. Na drukarce wcześniej potwierdzono zapis PAD 2, zapis mesha, działanie przycisku Power i jazdę XY na sucho przy 280 mm/s oraz 900 mm/s². Do odbioru na tej parze pozostają fizyczne Home po meshu, pierwsza warstwa, obie kostki, wznowienie po braku materiału i doładowanie kaset w druku.
