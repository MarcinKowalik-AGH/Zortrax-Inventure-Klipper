# Inventure — osobne menu OEM i Klipper

OLED ma dwa wejścia: **Klipper** oraz **Zortrax Inventure**. Fluidd ma odpowiadające
im kategorie makr **Klipper** i **ZORTRAX INVENTURE**. Prefiks `INVENTURE_`
identyfikuje drukarkę; nie oznacza, że funkcja występowała w oryginalnym firmware.

## ZORTRAX INVENTURE

Ta kategoria zawiera wejścia do oryginalnych funkcji. Źródłem struktury menu są
[rekordy r0323](../docs/validation/INVENTURE_OEM_MENU_R0323.json).

| Gałąź OLED | Funkcje |
| --- | --- |
| Models | Przeglądanie modeli |
| Maintenance | Platform leveling; Nozzle alignment calibration; Hotend maintenance; Heat the extruder; Move the platform; Fan test |
| Material | Model / Support; unload; load from cartridge / spool |
| Settings | Language; Models sorting; Door lock; File checking; Ignore material endstops |
| Information | Firmware version; Printer information; Help |

`INVENTURE_MAIN_MENU`, `INVENTURE_MAINTENANCE`, `INVENTURE_MATERIAL_MENU`,
`INVENTURE_SETTINGS` i `INVENTURE_INFORMATION` otwierają te same strony oraz
te same przyciski w dialogu Fluidd i na OLED. `INVENTURE_LEVEL` uruchamia
istniejącą procedurę poziomowania. `INVENTURE_NOZZLE_ALIGNMENT` otwiera
oryginalną funkcję drukowanego wzorca wyrównania XY. Pomocnicze makra NEXT,
PROGRESS, SAVE i STOP są w Klipperze; obsługa kroków procedury pozostaje
w jej wspólnym kreatorze.

**Heat the extruder** ma oryginalny przebieg: grzanie obu dysz, komunikat o
zakończeniu i powrót po potwierdzeniu. **Automatyczny OEM Fan Test pozostaje
niedostępny w obecnym MCU R30**: ekran informuje o braku tej funkcji i nie
włącza wentylatorów. Oryginał mierzył cztery wentylatory przy dwóch
prędkościach; dotychczasowe ręczne testy sześciu kanałów są dostępne w
**Klipper → Fans**. [Dowody i zakres implementacji](../docs/validation/oem-maintenance-r0323/README.md).

## Klipper

Wszystkie dodatki projektu są w tej części, również wtedy, gdy ich nazwa
zaczyna się od `INVENTURE_`:

- Home X/Y/Z/XY/XYZ i podgląd bieżącej procedury;
- kompensacja Bed mesh, pomiary PAD, zapisane offsety dysz, test Z i PID;
- Hotend tools: dodatkowe czyszczenie, wybór dyszy, grzanie, purge oraz ręczny
  przesuw filamentu;
- diagnostyka, odczyty kaset, odzyskiwanie filamentu i ręczne testy;
- oświetlenie, jasność OLED/LED, przycisk Power, wygaszanie, timery i ikony;
- sterowanie zadaniem oraz pozostałe funkcje Klippera.

Na OLED wejście do offsetów i pomiarów to **Klipper → Control → Nozzle offsets / PAD**.
Dodatkowe funkcje głowic są w **Klipper → Hotend tools**. Oryginalny kreator
serwisowy pozostaje w **Zortrax Inventure → Maintenance → Hotend maintenance**.

Nazwy publicznych poleceń, ustawienia pomiarów i silniki zaakceptowanych procedur
nie zmieniają się przy porządkowaniu kategorii. Zgodność spisu funkcji z r0323
jest osobnym sprawdzeniem od fizycznej zgodności każdego kroku procedury.

## Instalacja i migracja istniejących kategorii

Instalator aktualizuje bazę makr Fluidd po sprawdzeniu nowego hosta. Można również
wykonać samo porządkowanie z katalogu projektu, jako użytkownik `klipper`:

```bash
python3 setup-fluidd.py --apply
```

Przed zapisem powstaje kopia poprzednich ustawień. Migracja zachowuje widoczność
przycisków, dodatkowe właściwości wierszy i kategorie niezwiązane z projektem.
Scala powtórzone nazwy obu zarządzanych kategorii, przenosi dawne przyciski
do właściwego miejsca i usuwa historyczną kategorię projektu tylko wtedy,
gdy nie został w niej żaden wiersz. Ponowne uruchomienie nie powiela kategorii.

Klasyfikacja używa jawnej listy oryginalnych funkcji z adresami rekordów firmware:
[inventure_menu_partition.py](../trial/inventure_menu_partition.py).
Nowa funkcja `INVENTURE_*`, której nie ma na tej liście, trafia do Klippera.
