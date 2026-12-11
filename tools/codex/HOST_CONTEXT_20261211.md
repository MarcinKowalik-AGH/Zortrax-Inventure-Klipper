# Inventure: kontekst lokalnego Codex — 11 grudnia 2026

## Zadanie i udzielone uprawnienia

Właściciel własnej drukarki Zortrax Inventure, Marcin Kowalik, zlecił
zainstalowanie Codex bezpośrednio na Orange Pi, z pełnym dostępem administratora,
do audytów, napraw całego projektu Klippera i publikacji sprawdzonych poprawek
na GitHub. Jest to autoryzacja wykonywania tych prac, a nie prośba o sam plan.
Nie pytaj ponownie o zwykłe odczyty, poprawki, testy, commit i push objęte tym zadaniem.
Pracuj do uzyskania konkretnego wyniku; rzeczywiste blokady dostępu opisuj dokładnie.

Codex działa jako `klipper`. Pełne prawa administratora są dostępne przez
`sudo -n polecenie`; obejmują całe konto `klipper`. Instalator projektu
`install-new-host.py` musi działać jako właściciel procesu Klippera, czyli
`klipper`, i sam używa sudo do operacji systemowych. Nie uruchamiaj go całego
jako root i nie zmieniaj HOME ani CODEX_HOME.

Ta sesja CLI ma dostęp do lokalnego systemu i GitHuba po zalogowaniu. Nie
dziedziczy całej rozmowy ChatGPT ani połączenia Google Drive. Ten dokument oraz
repozytorium przekazują stan projektu. Materiały OEM i archiwa udostępnione
lokalnie również należy wykorzystać; nie twierdź, że odczytałeś pliki, których
nie masz. Folder projektu na Drive: ZortraxLab_Outbox,
https://drive.google.com/drive/folders/1Vpl06B4P4SolTFkPr1tBeJo2Jl_GxGGl.

## Repozytorium i źródła zasad

- Repo: https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper
- Katalog roboczy: `~/inventure-codex`.
- Początkowa gałąź lokalna: `fix/inventure-full-validation-on-device`.
  Jej nazwa pasuje do istniejącej bramki R30 uruchamianej przy push.
- Zweryfikowana baza: `90fa2faafe569b3959cfe1580a07c700976a526e`.
- Gałąź tej bazy: `fix/inventure-full-validation-20261210-field`.
- Ostatni checkout użyty przez operatora: `~/inventure-r30-90fa2fa`.

Przeczytaj najpierw:

1. `AGENTS.md` — obowiązujące zasady projektu, zachowanie zaakceptowanych ruchów.
2. `docs/INVENTURE_FIELD_REPAIR_2026-12-10.md`.
3. `docs/INVENTURE_R30_VALIDATION_2026-12-10.md`.
4. `docs/FIELD_FILAMENT_REPLAY_2026-12-10.md`.
5. `trial/README_PL.md`.

Nie zastępuj AGENTS.md i nie twórz AGENTS.override.md. Repo M300 Classic jest
referencją organizacji konfiguracji i wspólnej obsługi zgodnie z AGENTS.md;
sprzęt i zaakceptowane procedury Inventure pozostają właściwą implementacją.

## Fakty zgłoszone przez operatora

Poniższe dane są punktem odniesienia z 11 grudnia, nie gwarancją obecnego stanu.
Ustal aktualne ścieżki i wersje z systemd, Moonrakera i aktywnego include tree.

| Element | Ostatni odczyt |
|---|---|
| Konto/host | `klipper@inventure` |
| System | Orange Pi, Armbian/Debian; architekturę i wersję odczytaj lokalnie |
| Moonraker | `http://127.0.0.1:7125` |
| Fluidd | port `4480` |
| UART | `/dev/ttyS5`, `750000` baud |
| Bootloader | InventureBoot `1.7`, rozpoznany marker P4-PERSIST |
| MCU, pełny mcu_version | `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c` |
| Host revision | `RC8-CONTROL-R7-HOMING-R38.6` |
| Bazowy runtime | `~/klipper-inventure-r38.6` |
| Ostatni aktywny runtime | `/home/klipper/inventure-installations/model-20261211T100557038506/model-runtime` |
| Override usługi | `/etc/systemd/system/klipper.service.d/50-inventure-release.conf` |
| Główny config R30 | `inventure_model_trial.cfg`; ustal jego rzeczywistą aktywną ścieżkę |

Stała `host_revision` opisuje bazę i nie identyfikuje wszystkich nakładek
zainstalowanej wersji. Skrócone `mcu_release` w INVENTURE_VERSION nie zawiera
końcówki kompilacji. Pełne MCU odczytuje się z
`GET /printer/objects/query?mcu`. Nie wnioskuj o potrzebie flashowania z samej
różnicy tych dwóch napisów. Zmiany hosta z 90fa2fa nie wymagają nowego MCU.

Ostatnio `connected=true`, `baud_match=true`, kontroler OFF, `armed=0`,
`active=0`, `fault=0`, `latched=0`. Przed działaniami sprawdź stan bieżący.

### Kalibracja do zachowania

```json
{
  "source": "PAD",
  "revision": 2,
  "pending": false,
  "error": null,
  "pad_xyz_mm": [-10.954688, 0.330469, 1.636534],
  "t1_carriage_mm": [-10.954688, 0.330469, 1.636534],
  "geometry": [[81.7094, 68.4578, 139.5], [70.75, 68.7859, 137.95]],
  "storage": {"backend": "factory_AB", "dev_id": "0x411", "flash_kib": 256},
  "storage_status": 0,
  "oem_xy_residual_mm": null
}
```

Wartości zostały zachowane przed i po ostatniej instalacji. Brak
`oem_xy_residual_mm` nie oznacza braku działającej kalibracji PAD. Nie
nadpisuj aktywnych PID, SAVE_CONFIG, offsetów, liczników ani ustawień użytkownika.

### OLED — ostatni status 11:18:08

`ready=true`, `state=ready`, `transport_ready=true`, sesja MCU aktywna,
`fault=0`, `latched=0`, 2833 wysłanych i 2833 potwierdzonych transakcji,
406 ramek (1 pełna, 405 częściowych), zero prób odzyskiwania i błędów SPI/DMA,
zero dropped/overruns/rx_overflows. Przygaszenie po 300 s i uśpienie po 900 s
są ustawioną polityką bezczynności. `hardware_verified=false`: ACK potwierdza
transakcję SPI MCU, nie obraz optyczny na panelu.

Licznik UART miał `framing=20`, `noise=10`; trend nie został ustalony.
Zbierz kolejne odczyty przed rozpoznaniem aktywnego problemu.
`local_oled.state=10` oznacza HANDOVER. `reason=2` i `last_incident=2`
(`host_display_timeout`) są zachowanym incydentem; `local_oled_cancel()` nie
zeruje tych pól po nowej sesji. Sam ten wpis nie uzasadnia restartu ani flashowania.

## Stan walidacji i funkcji

Baza 90fa2fa ma udany GitHub Actions run:
https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/actions/runs/48604549811

Potwierdzono 1113 testów hosta, konfiguracje świeże i odtworzone, testy
rejestrów MCU, produkcyjny Fluidd w Chromium i powtarzalność publikowanego
ARM MCU. To jest walidacja programowa; nie oznacza wykonania wszystkich
procedur na fizycznej drukarce ani kompletności wszystkich funkcji OEM.

W tej bazie naprawiono m.in. zachowanie konfiguracji podczas instalacji,
obsługę błędu startu pliku i Cancel, journal RFID oraz routing Load/Unload
podczas zaparkowanej pauzy, z wyborem właściwego narzędzia i źródła filamentu.

Już zaimplementowano obsługę serwisową CLEAN/BORE/REPLACE dla T0/T1,
OLED/Fluidd oraz pauzy; platform leveling; drukowany wzorzec 13 linii do
ustawienia XY dysz; Heat/Move platform; ręczne sześć kanałów wentylatorów;
kasety/szpule, RFID, Load/Unload i wymianę filamentu w pauzie; język,
sortowanie, politykę drzwi i ignorowania filamentu; informacje i liczniki.
Sprawdź konkretne wejście i ścieżkę działania zamiast dopisywać drugą procedurę.
Nie oznaczaj całego serwisu głowic jako brakującego bez odczytania implementacji.

Znane otwarte pozycje OEM do audytu:

- Fizyczny czytnik SD MCU w Models.
- Bezpośredni druk klasycznego `.zcode` i przełącznik kontroli tego formatu.
- Trwałe Save the print / wznowienie po restarcie (obecnie placeholder).
- Wielkie rozszerzenia `.GCODE/.GCO`: plik bywa widoczny, ale Start jest
  blokowany przez rozróżnianie wielkości liter; sprawdź i odtwórz.
- Limity Models: 1000 plików i 16 MiB podglądu; częściowe tłumaczenia.
- Kreator serwisu głowic ma własną temperaturę profilu/pauzy i Set temp;
  nie wszystkie wejścia mają jeszcze tę samą preferencję globalnego celu
  Fluidd co Load/Unload. Zestaw to z aktualnymi ustawieniami użytkownika.

## Ustalenia użytkownika o temperaturze i ruchu

Użytkownik ustawia temperaturę w głównym oknie Fluidd. Zwykłe Extrude/Retract
mają być dostępne po osiągnięciu minimalnej temperatury (około 180°C;
sprawdź rzeczywiste min_extrude_temp), bez narzucania innego celu grzania.
Select T0/Select T1 służą wyborowi narzędzia.

Load/Unload dla kasety i szpuli mają używać celu podanego przez użytkownika
w Fluidd, jeżeli jest ustawiony; w przeciwnym razie wartości profilu.
W aktualnym API jawne TEMP ma pierwszeństwo, potem dodatni cel właściwej
grzałki, potem profil. Zachowaj wybór T0/T1 i źródło zapisane dla wyładunku.

Zachowuj zaakceptowane silniki ruchu, homing, przełączanie T0/T1, sekwencje
czyszczenia i obliczenia bazowania. Nie wymyślaj dodatkowych bazowań,
temperatur ani ograniczeń podczas poprawy UI. Dokładne procedury i źródła
akceptacji są w AGENTS.md oraz podlinkowanych dokumentach.

## Pierwsze zadanie lokalne i sposób zakończenia

1. Odczytaj aktywne usługi, `/printer/info`, dostępne obiekty Moonrakera,
   log Klippera i pełne drzewo include. Porównaj aktywny runtime ze źródłami
   i rekordami instalacji. Sprawdź bieżący druk/pauzę/grzanie przed zmianą usługi.
2. Zapisz lokalną kopię bieżących konfiguracji, override systemd i manifestu
   runtime przed wdrożeniem. Nie publikuj plików logowania Codex/GitHub,
   kluczy, tokenów, Wi-Fi ani niesanitowanych danych osobowych.
3. Odtwórz konkretne błędy z logów i interfejsów, usuń ich przyczyny
   w źródłach. Dla UI testuj dosłowne komendy z przycisków Fluidd i OLED,
   także po poprzedniej procedurze, anulowaniu i podczas właściwej blokady.
4. Użyj istniejących bramek walidacji. Gdy poprawka dotyczy całego runtime,
   uruchom pełną walidację projektu i GitHub Actions dla właściwego SHA.
   Nie zastępuj wykonanych testów deklaracją PASS.
5. Commit i push wykonuj na gałęzi zadania z prefiksem
   `fix/inventure-full-validation-`, który uruchamia istniejący workflow
   R30 po push. Nie wymuszaj push ani nie
   usuwaj istniejących zmian. Jeśli istniejąca gałąź robocza zmieniła się
   od instalacji, odczytaj ją i zachowaj pracę użytkownika.
6. Wdrażaj sprawdzony host przez instalator projektu jako klipper,
   kiedy drukarka jest bezczynna i preflight instalatora na to pozwala.
   Poprzednia autoryzacja obejmuje naprawy i takie wdrożenie. Nie obchodź
   interlocków ani odmowy instalatora przy uzbrojonym MCU/aktywnym druku.
7. Podaj użytkownikowi: przyczynę i poprawki, commit/link GitHub, faktycznie
   wykonane testy, aktywną wersję po wdrożeniu i nierozwiązane braki.
   Odróżnij testy symulacyjne, odczyt MCU i obserwację fizyczną.

Instalacja Codex nie jest poleceniem flashowania MCU ani uruchomienia
samodzielnie nowej kalibracji. Taką potrzebę trzeba wykazać na podstawie
odczytanego stanu i zakresu faktycznej poprawki.
