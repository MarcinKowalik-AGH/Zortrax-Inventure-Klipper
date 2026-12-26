# Inventure R30, Zero 3W, wyrównanie dysz OEM od zera

Kreator **Nozzle alignment calibration** w OLED i `INVENTURE_NOZZLE_ALIGNMENT` we Fluidd zawsze zaczynają z nominalnym rozstawem dysz 10,8 mm i zerowymi korektami X i Y. Poprzednie wyniki OEM i PAD nie wpływają na pozycje pomiarów Z, linie wzoru ani obliczenie nowych korekt XY. Przed zapisem host sprawdza tożsamość płyty i rewizję danych. Uruchomienie, wydruk i anulowanie nie kasują zapisanej kalibracji.

To zmiana sposobu obliczania wyniku na W3. Zachowano wzór r0323, przygotowanie obu dysz, retrakcje i przetarcia, pomiary Z, menu i makra. Wybór 7 na obu osiach daje korekty 0 i 0. Dla każdej osi wynik w mm wynosi `(7 − numer linii) × 0,05`. Wybór Y9 i X6 daje X = +0,05 i Y = −0,10 mm, także przy powtórzeniu. Zapis XY zachowuje XYZ z pada. Pomiar FULL wymaga osobnego uruchomienia.

## Instalacja na W3 z aktywnym ABI 2

Wymagany jest host odzyskany przez `tools/w2-recovery/restore_w2.py` z poprawką gorącego przygotowania obu dysz, działający STM32 `261eadb32c53` (alignment ABI 2, interfejs kalibracji ABI 1), InventureBoot 1.7 i port `/dev/ttyS2` przy 750000. Jeżeli trwa wybór linii ze starego wydruku, wybierz **Stop / cancel → Yes / stop**. Poczekaj na Ready, wyłącz grzanie i poczekaj, aż obie dysze ostygną poniżej 50°C. Jako użytkownik klipper wykonaj na W3

```bash
cd ~/inventure-w2-recovery &&
git fetch origin refs/heads/fix/w3-oem-xy-zero &&
git switch --detach FETCH_HEAD &&
sudo -v &&
python3 tools/w2-recovery/alignment-abi2/install.py --apply
```

Bez `--apply` skrypt wykonuje kontrolę online bez zatrzymywania usługi. Przy aktualizacji tworzy kopię w `~/inventure-installations/w3-xy-zero-*`, zatrzymuje Klippera i porównuje odczyt P4 z tożsamością płyty z kopii W2 oraz bieżącą kalibracją. Zachowuje także późniejsze zatwierdzone pomiary. Podmienia wyłącznie `klippy/extras/inventure_mcu.py`. Po uruchomieniu sprawdza nowy proces, port, wersję, zapisane przesunięcia, pliki konfiguracyjne, siatkę i poziomowanie. W razie błędu startu próbuje przywrócić poprzedni moduł. Instalator nie programuje STM32, nie zapisuje offsetów, nie uruchamia grzania ani ruchu.

## 1. Nowy wydruk OEM

Po `PASS W3_XY_ZERO_READY` przygotuj czystą tackę i kosz. Sprawdź podawanie PLA z obu dysz. W konsoli Fluidd uruchom

```gcode
INVENTURE_NOZZLE_ALIGNMENT T0_TARGET=230 T1_TARGET=230
```

Wybierz **Yes / Start**. Po starcie można sprawdzić w konsoli

```gcode
INVENTURE_NOZZLE_XY ACTION=STATUS
```

Nowa sesja ma `xy_origin=NOMINAL_10_8` i oba pola `pattern_residual_mm` równe zero. Pole `stored_residual_mm` pokazuje osobno zapisane korekty. Kreator steruje temperaturą pomiarową. Nadzoruj druk. Jeśli kontakt jest nieprawidłowy, dochodzi do kolizji lub nie ma wypływu materiału, przerwij próbę.

Oceń wyłącznie nowy wydruk. Najpierw wybierz lewą linię Y, potem prawą X. Potwierdzenie X uruchamia zapis pary XY. Poczekaj na **Saved and verified on MCU**. Wzór r0323 ma stopniowanie Y w zakresie ±0,30 mm, a na prawym grzebieniu wszystkie pary mają takie samo nominalne przesunięcie w X. Jeżeli nie da się wiarygodnie wybrać linii, użyj **Stop / cancel → Yes / stop**. Nie zatwierdzaj przypadkowej pary.

## 2. Osobny pomiar PAD

Zakończ kreator OEM. Usuń wzór z ostudzonej tacki. Po ponownym osadzeniu czystej tacki w konsoli Fluidd uruchom

```gcode
INVENTURE_KLIPPER_CALIBRATION
```

Przy załadowanym materiale wybierz **FULL / hot retract**. Ustaw temperatury i długości retrakcji obu dysz. Wybierz **Review FULL calibration** i sprawdź geometrię tacki oraz limity Z przed **Checked / Start FULL**. FULL używa własnych współrzędnych tacki. W bezpośrednim poleceniu FULL bez podanych współrzędnych T1 przyjmuje rozstaw nominalny. Przebieg pomiaru pozostaje taki sam.

Do zatwierdzenia po ocenie wyniku służy **Review / save PAD → Reviewed / Save PAD**. Zapis aktywuje PAD i zachowuje osobny wynik XY OEM. Stan odczytasz przez `INVENTURE_NOZZLE_OFFSET_CONTROL ACTION=STATUS`. Przy aktywnym OEM normalny druk nadal używa wysokości Z z PAD.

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

Przy odtworzeniu liczników z trzech prób T0 stary MCU zgłaszał status 5 w cyklu 512. W symulacji stabilnej kontynuacji nowy kończył w 619, 551 i 677, a odrębny przypadek T1 w 645. Zdarzenia między odczytami i dalsze rozwarcia są modelowane. Test transportu przechodzi przez dwie retrakcje po 4800 kroków, przetarcia, oba narzędzia, 28+28 odcinków i powrót do PE12. Na urządzeniu potwierdzono identyfikację ABI 2 i zgodny odczyt kalibracji po zmianie aplikacji. Operator potwierdził fizyczny wydruk wzoru z wcześniejszym hostem `ad0e471d` i tym MCU. Wersja z `independent.patch` przeszła testy programowe i wymaga sprawdzenia na drukarce.

Testy wykorzystują zainstalowane makra i obsługę OLED na odtworzonej kopii. Porównują ruchy obu dysz z czterema historiami, w tym z odczytem W2, samym PAD i pustym rekordem. Sprawdzają powtórzenie tej samej pary linii, anulowanie, zmianę rewizji w trakcie sesji, niezależne pozycje FULL i zachowanie danych drugiej procedury. Test instalatora obejmuje aktualizację działającego ABI 2 i przywrócenie poprzedniego pliku przy błędzie.
