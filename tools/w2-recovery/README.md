# Odtworzenie rzeczywistej instalacji Inventure z karty Zero 2W

Źródłem konfiguracji i runtime’u jest prywatny odczyt oryginalnej karty W2
przekazany przez właściciela 25.12.2026. ZIP ma poprawne CRC wszystkich
19 591 wpisów, mimo że narzędzie odczytu zakończyło się błędem przed utworzeniem
końcowego manifestu eksportu. Aktywny runtime i konfiguracja są kompletne.

Odtwarzany runtime:
`/home/klipper/inventure-installations/model-20261216T135930833622/model-runtime`.
Jego bazą projektu był commit `c75beb0effa178dae4359543496e78ee5589e2dc`.
Instalator uruchamia **pliki odczytane z karty**, a nie konfigurację domyślną
z dawnego pakietu wydania. Nie modyfikuje przyjętych procedur.

## Zawartość

- 929 plików rzeczywistego runtime’u, z manifestem SHA-256 każdego pliku.
- 29 plików aktywnego drzewa konfiguracji, w tym oryginalny `SAVE_CONFIG` i PID.
- 12 plików stanów drukarki: kalibracja PAD/OEM, poziomowanie, mesh,
  kasety/szpule, preferencje operatora i księgowanie czasu drukarki.
- 7 kluczy przestrzeni `fluidd` z oryginalnej bazy Moonrakera: układ, makra,
  preferencje, wykresy, czujniki, konsola i kamery.
- Oryginalny złożony build Fluidd odpowiadający wydaniu c75, sprawdzony
  względem opublikowanego manifestu wszystkich 635 plików tego builda.

Nazwa `inventure_model_trial.cfg` jest **historyczną nazwą faktycznie używanego
głównego pliku Klippera z W2**. Jest zachowana razem z układem katalogów
wymaganym przez ówczesny aktualizator. Nie oznacza wyboru nowej konfiguracji
próbnej. Aktywny plik wskazuje systemd; startowy plik KIAUH `printer.cfg`
pozostaje dostępny do powrotu.

Prywatny surowy ZIP, konta/hasła/tokeny Moonrakera, dane logowania Codexa/GitHuba,
klucze SSH i hasła sieciowe nie są publikowane. Pakiet nie jest obrazem całej
karty ani kopią wszystkich dawnych plików G-code. System Armbian, jego jądro,
sterowniki i Moonraker pozostają właściwe dla modelu Orange Pi.

## Zgodność i kalibracja MCU

Wymagany jest **istniejący MCU tej drukarki**:
`RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf`,
`INVENTURE_ALIGNMENT_STAGES_ABI=1`.
Instalator nie flashuje MCU, nie zmienia protokołu, nie uruchamia Home,
grzania, ruchu ani ponownej kalibracji.

Przed startem hosta odczytuje kalibrację MCU i wymaga poprawnego zapisu
o rewizji większej od zera, zgodnego z rekordami tej karty:

- PAD XYZ: `[-11.030469, -0.990625, 0.476621]` mm.
- Reszty OEM XY: `[0.230469, 0.790625]` mm.

Zachowuje aktualny wybór PAD/OEM oraz rewizję. Po starcie porównuje je ponownie
wraz z efektywnym przesunięciem T1. Przy aktywnym OEM przesunięcie wynosi
`[-11.030469, -0.790625, 0.476621]` mm. Brak zapisu, błąd lub inne wartości
przerywają odtwarzanie; instalator nie zastępuje ich plikami hosta.

## Uruchomienie na W3

Wymagania: działający Armbian dla W3, aktywne UART2, istniejące KIAUH
(Klipper, Moonraker, Fluidd), użytkownik `klipper` i standardowe
`/home/klipper/printer_data`. Klipper może wyświetlać błąd startowego
`/dev/serial/by-id/<your-mcu-id>` — jest to oczekiwany stan przed wdrożeniem.
Uruchamiaj przez SSH na Orange Pi, jako `klipper`, bez `sudo` przed Pythonem.
Instalator sam wywoła sudo do obsługi systemd.

```bash
python3 tools/w2-recovery/restore_w2.py --serial /dev/ttyS2 --baud 750000 --apply
```

W3 ma otrzymać wyłącznie swój właściwy UART; **wszystkie pozostałe bajty
konfiguracji i stanów pochodzą z karty W2**. Generowany `c_helper.so` jest
kompilowany z odczytanych oryginalnych źródeł na docelowym hoście.

## Odtworzenie na świeżym W2

Zachowaj starą kartę W2, dopóki odtworzony host nie osiągnie `READY` i nie
zostanie sprawdzone działanie na drukarce. Do świeżego Armbiana użyj drugiej
karty. Po instalacji KIAUH dla tego samego użytkownika i włączeniu UART5:

```bash
python3 tools/w2-recovery/restore_w2.py --serial /dev/ttyS5 --baud 750000 --apply
```

W2 i W3 mogą mieć tę samą aplikację, procedury oraz zapisane ustawienia tej
drukarki. **Do tego samego MCU podłączaj tylko jeden host naraz.** Nie jest to
kalibracja przeznaczona do przeniesienia na inną fizyczną drukarkę.
Liczniki, stan materiału i pliki hosta będą się później zmieniały na każdym
hoście zgodnie z jego rzeczywistym użyciem.

## Weryfikacja i powrót

```bash
python3 tools/w2-recovery/restore_w2.py --verify
python3 tools/w2-recovery/test_restore_w2.py
```

Wdrożenie wykonuje również pełne 11 grup historycznych symulacji na odzyskanym
runtime. Najpierw ładuje rzeczywistą konfigurację ze wszystkimi stanami;
w oddzielnym katalogu scenariuszy pomija zapisaną preferencję drzwi, ponieważ
historyczny emulator scenariuszy przełącza drzwi sam i nie obsługuje jej
odtwarzania. Plik wdrażany na drukarkę pozostaje bajt w bajt oryginalny.

Przed zmianami instalator tworzy kopie zastępowanych plików, systemd,
wszystkich siedmiu kluczy Fluidd i aplikacji webowej. Błąd aktywacji uruchamia
powrót do poprzedniego KIAUH. Logi i `result.json` są w nowym katalogu
`~/inventure-installations/model-...`. Sukces na urządzeniu to końcowe
`READY` z potwierdzonym zachowaniem kalibracji. Wynik symulacji nie jest
potwierdzeniem wydruku na fizycznej drukarce.
