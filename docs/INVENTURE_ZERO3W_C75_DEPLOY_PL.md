# Wdrożenie oryginalnego R30 c75 na Zero 3W

| Składnik | Przypięta wersja |
| --- | --- |
| Kod aplikacji | `c75beb0effa178dae4359543496e78ee5589e2dc` |
| Wydanie | `inventure-r30-oem-alignment-20261216` |
| MCU | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf` |
| Alignment ABI | 1 |
| UART nowego hosta | `/dev/ttyS2`, 750000 baud |

Skrypt wdrożeniowy pobiera oddzielny, czysty checkout oryginalnego wydania.
Nie zmienia żadnego pliku aplikacji, oryginalnego instalatora ani listy jego
wersji MCU. Przed przygotowaniem i po aktywacji porównuje HEAD i stan Git.
Korzysta z funkcji oryginalnego wydania do zbudowania runtime, konfiguracji,
sprawdzenia include, obsługi Moonrakera, wdrożenia Fluidd i rollbacku.

Ta ścieżka jest przeznaczona dla jednej istniejącej, startowej instancji KIAUH
z działającymi usługami Klipper, Moonraker i Fluidd. Rozpoznaje szablon
`serial: /dev/serial/by-id/<your-mcu-id>` / `kinematics: none`.
Nie zastępuje procedury aktualizacji już działającego R30.

## Uruchomienie na Orange Pi

Wykonaj w SSH jako użytkownik `klipper`:

```bash
cd ~ &&
curl -fL https://raw.githubusercontent.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/tools/zero3w-c75-deploy-20261225/scripts/deploy_zero3w_c75.py -o deploy_zero3w_c75.py &&
python3 deploy_zero3w_c75.py --serial /dev/ttyS2 --baud 750000 --apply
```

Kod aplikacji zostaje pobrany do `~/inventure-original-c75beb0`.
Oryginalny `printer.cfg` KIAUH pozostaje punktem powrotu. Usługa jest
przełączana na pełną konfigurację `inventure_model_trial.cfg` i osobny runtime.

Weryfikacja P4 używa oryginalnego, odczytowego `trial/r30_mcu_probe.py`.
Wymaga dokładnej wersji z tabeli, ABI 1, oryginalnych kontroli sprzętu oraz
nieaktywnego MCU bez błędów. Po starcie sprawdza aktualny proces, UART, wersję
MCU, menu, RFID, grzanie, chłodzenie i rejestrację poleceń. Przy błędzie
przywraca konfigurację i usługę KIAUH przez oryginalny `InstallTransaction`.
Nie wydaje poleceń ruchu, grzania ani aktualizacji firmware.

Skrypt pozostawia zapisane w MCU offsety i dane kalibracji. Nie narzuca
historycznego mesha lub PAD z innej kopii konfiguracji hosta. Zwykła ścieżka
wydania odczytuje geometrię dysz z MCU podczas uruchomienia.

Wyniki są w `~/inventure-installations/model-…/result.json`. Powodzenie oznacza
`status: READY`, `application_commit: c75beb0effa178dae4359543496e78ee5589e2dc`
oraz `source_files_unchanged: true`. Weryfikacja programowa nie zastępuje
potwierdzenia Ready na fizycznym Zero 3W i podłączonej drukarce.
