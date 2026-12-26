# Inventure R30, Zero 3W, wyrównanie dysz OEM

Ten instalator jest przeznaczony dla hosta odtworzonego przez `tools/w2-recovery/restore_w2.py`, z poprawką gorącego przygotowania obu dysz. Wymaga działającego MCU `261eadb32c53` (alignment ABI 2, interfejs kalibracji ABI 1), InventureBoot 1.7 i portu `/dev/ttyS2` przy 750000. Odczytuje istniejącą kopię P4 z katalogu aktywnej instalacji. Nie programuje STM32. Nie uruchamia grzania, ruchu ani zapisu offsetów.

## Po wgraniu ABI 2

Przy stanie Ready, zatrzymanym druku, wyłączonym grzaniu i obu dyszach poniżej 50°C wykonaj w katalogu repozytorium na W3 jako użytkownik klipper.

```bash
python3 tools/w2-recovery/alignment-abi2/install.py --apply
```

Bez `--apply` wykonywane są kontrole online bez zatrzymywania usługi. Przy zastosowaniu aktualizacji skrypt tworzy prywatną kopię w `~/inventure-installations/w3-abi2-*`, zatrzymuje usługę Klipper, odczytuje identyfikator płyty i rekord P4, porównuje pola z kopią odzyskiwania W2 i podmienia wyłącznie `klippy/extras/inventure_mcu.py`. Po uruchomieniu sprawdza nowy proces, port, wersję, zapisane przesunięcia, pliki konfiguracyjne, siatkę i poziomowanie. Przy błędzie startu próbuje przywrócić poprzedni moduł. Starszy host nie uruchomi kreatora z ABI 2. Kontrola odczytu nie jest kopią całej pamięci flash.

Po `PASS W3_ABI2_READY` przygotuj czystą tackę i kosz. Sprawdź podawanie PLA z obu dysz po wcześniejszych przerwanych retrakcjach. W konsoli Fluidd uruchom jeden raz

```gcode
INVENTURE_NOZZLE_ALIGNMENT T0_TARGET=230 T1_TARGET=230
```

Wybierz **Yes / Start**. To temperatura druku wzoru. Kreator steruje temperaturą pomiarową. Pozostaw go pod nadzorem. Gdy nie ma prawidłowego kontaktu, dochodzi do kolizji lub nie ma wypływu materiału, przerwij próbę. Nie zatwierdzaj niepełnego wzoru. Najpierw wybierz lewą linię Y, potem prawą X. Potwierdzenie prawej linii uruchamia zapis nowej pary XY. Samo wdrożenie i wydruk bez wyboru linii nie zapisują wyniku.

## Źródła i testy

Wydanie [ABI 2](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/releases/tag/inventure-r30-oem-probe-20261217) pochodzi z `a1acdcc86b773a00e9519ea8534f1642339807ba`. SHA-256 pliku INVENTUR.IVB wynosi `721db334202b62daddb83df1a5308f0d85ce8e3161b5c6c6b708019635bc4648`. W archiwalnym [ABI 1](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/releases/tag/inventure-r30-oem-alignment-20261216) obraz ma sumę `ba9a3becf74327b1aaff86a9a6409ca27166ba7ee79283eac27da4fb01bfe144`. Pliki mają tę samą nazwę.

`mcu.patch` to różnica źródeł C między tymi wersjami po nałożeniu nakładki OEM. Służy do odtwarzania testów. Wgranym obrazem pozostaje plik z wydania. `host.patch` przenosi zmianę z wydania na poprawioną wersję W3 `1ce081f7` bez zastępowania późniejszych zmian retrakcji, przetarcia, przejścia SERVICE lub zegara ADC. Dla próbek OEM T0 i T1 koniec wynika z 201 kolejnych rozwarć bez nowego minimum. Pozostają ograniczenia czasu i drogi oraz kontrola czujników. Pozostałe tryby nie otrzymują tego wyjątku.

Testy programowe w katalogu głównym repozytorium z zależnościami Klippera i GCC

```bash
python3 tools/w2-recovery/alignment-abi2/test_counter.py
python3 tools/w2-recovery/alignment-abi2/test_install.py
python3 tools/w2-recovery/alignment-preparation/test_hot_transport.py --abi2
python3 tools/w2-recovery/alignment-preparation/check_offline.py --abi2 --destination "$(mktemp -d)/abi2"
```

Przy odtworzeniu liczników z trzech prób T0 stary MCU zgłaszał status 5 w cyklu 512. W symulacji stabilnej kontynuacji nowy kończył w 619, 551 i 677, a odrębny przypadek T1 w 645. Zdarzenia między odczytami i dalsze rozwarcia są modelowane. Test transportu przechodzi przez dwie retrakcje po 4800 kroków, przetarcia, oba narzędzia, 28+28 odcinków i powrót do PE12. Na urządzeniu potwierdzono identyfikację ABI 2 i zgodny odczyt kalibracji po zmianie aplikacji. Fizyczny wydruk wzoru z tą parą hosta i MCU wymaga potwierdzenia.
