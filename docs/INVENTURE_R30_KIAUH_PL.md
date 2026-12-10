# Inventure R30 Dual na świeżej instalacji KIAUH

Użyj jednej instancji Klippera, Moonrakera i Fluidd z KIAUH na Orange Pi z Armbianem. Uruchom Klippera i Moonrakera ze startowym `printer.cfg` z KIAUH. Przy tym pliku normalny jest stan Klippera `startup` lub `error` związany z brakiem skonfigurowanego MCU. Moonraker ma odpowiadać na lokalnym porcie 7125. Usługi dodatkowe, takie jak Crowsnest, KlipperScreen i Spoolman, mogą być już zainstalowane. Własne włączenia i makra w aktywnym `printer.cfg` wykraczają poza startowy profil KIAUH.

Wymagana jest płyta Inventure z InventureBoot 1.7 i jednym ze sprawdzanych obrazów R30. Instalator przyjmuje bazowy `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-710d47cd5819`, obraz z pulsowaniem Power `…-bd8f7a7b09fd` oraz obraz z efektami RGB komory `…-bea330f4a73c`. Jeśli płyta nadal pracuje na fabrycznym firmware, przygotuj MCU według instrukcji RC 1.0. Instalator hosta sprawdza obraz przez P4 w trybie odczytu. [Instrukcja RC 1.0](../releases/rc-1.0/README.md) · [Obraz z efektami RGB](../mcu/r30-rgb-scenes/)

## Instalacja

Wykonaj polecenia jako użytkownik uruchamiający `klipper.service`. Drukarka powinna być bezczynna po uruchomieniu, z wyłączonymi celami grzania. Instalator poprosi o hasło sudo przy wprowadzaniu zmian w usługach.

```bash
git clone --single-branch --branch codex/inventure-r30-rfid \
  https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper.git ~/inventure-r30-nvm &&
cd ~/inventure-r30-nvm &&
python3 install-r30.py --apply
```

Domyślna konfiguracja korzysta z P4 `/dev/ttyS5` przy `750000` baud. Jeśli dana płyta Orange Pi ma inny UART albo ustawienie InventureBoot, podaj je przez `--serial` i `--baud`. Gdy na hoście działa kilka witryn Fluidd, wskaż katalog odpowiedniej witryny przez `--fluidd-root`. Ścieżkę innego czujnika CPU można ustawić przez `--host-temperature-path`. Uruchomienie bez `--apply` przygotowuje pliki i wykonuje walidację offline.

Przy przenoszeniu **tej samej drukarki i tacki** na świeży host możesz odtworzyć opublikowane wyniki FULL PAD, poziomowania i mesha jednym parametrem.

```bash
python3 install-r30.py --apply --restore-field-calibration
```

Instalator porówna aktywne przesunięcie PAD na MCU z opublikowaną wartością `[-10.954688, 0.330469, 1.636534]` mm i sprawdzi odwołania SHA-256 mesha do poziomowania oraz PAD. Wyniki w pamięci MCU są odczytywane przy starcie. Na innym egzemplarzu wykonaj jego własną procedurę FULL, mechaniczne poziomowanie i osobny pomiar mesha. Obie ścieżki instalują zapisane nastawy PID z wydania.

## Wynik i aktualizacja

Po udanym zakończeniu pojawi się `Ready` i ścieżka do `result.json` w `~/inventure-installations/model-…/`. W tym samym katalogu są `offline-validation.log`, audyt plików konfiguracyjnych, wynik odczytu MCU i obserwacje startu. Po błędzie aktywacji instalator przywraca usługi KIAUH i zapisuje `rollback.json`.

Aktywnym plikiem jest `inventure_model_trial.cfg`. Usługa Klippera korzysta z dotychczasowego gniazda, logów i katalogu G-code KIAUH. W Fluidd są makra R30, Tune z animowanym pomiarem mesh, stan kaset RFID T0/T1 i przyciski filamentu. OLED korzysta z tych samych procedur. Instalator zastępuje stockowy build Fluidd przypiętym buildem Inventure i usuwa jego stockowy wpis aktualizacji z Moonrakera. Lokalny `config.json`, baza Moonrakera, nagrania, dodatki i stockowy `printer.cfg` są zachowane.

Kolejne aktualizacje działają przez dotychczasowy instalator R30 po wybraniu konkretnego commitu wydania.

```bash
python3 trial/install.py --apply --rfid --fluidd-github
```

[Dokumentacja i procedury R30](../trial/README_PL.md)

## Walidacja instalatora

- Dziewięć etapów offline R30 przeszło dla konfiguracji startowej i wersji z przywróconym PAD, poziomowaniem i meshem. [Pełna walidacja i poprawki z 10 grudnia 2026](INVENTURE_R30_VALIDATION_2026-12-10.md).
- Symulacja usług przeszła od startowych plików KIAUH do `Ready` w obu wariantach. Zachowała lokalne ustawienia Fluidd, pliki Moonrakera z dodatkami i istniejące pliki G-code.
- Sprawdzono odczyt na symulowanym UART 750000 ze słownikiem wydania MCU. Wymuszono także przywrócenie KIAUH po wykryciu obcej wersji MCU i po błędzie weryfikacji podmienionej witryny Fluidd.
- Test przeglądarkowy przypiętego Fluidd przeszedł dla Tune, temperatur, animacji pomiaru, FULL XYZ i stanów obu kaset.

Pierwsze uruchomienie tego instalatora na docelowym Orange Pi pozostaje do potwierdzenia na drukarce.
