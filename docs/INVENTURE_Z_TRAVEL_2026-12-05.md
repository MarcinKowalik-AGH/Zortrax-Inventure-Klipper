# Inventure procedural Z travel — 5 December 2026

The operator reported that Home Z traversed quickly from the bottom and slowed
for contact correctly, while filament loading lowered the platform to ZMAX at
an unnecessarily low speed. The authorized change is shared configurable travel
speed, preserving the accepted Home/contact engine and the existing procedures.

## Cause and resulting behavior

The material factory generator used `z_speed=2` mm/s with a 5 mm/s validation
ceiling. Home Z uses a separate native coarse/contact profile. Native tool
changes, pause/resume and hotend preparation also contained literal 4 mm/s Z
travels. These independent defaults caused different platform behavior.

`[inventure_travel] z_lift_speed` is now the shared travel setting, following
M300's motion configuration role and option name. `auto` selects the slower
of configured `stepper_z.homing_speed` and native Z `coarse_speed`, capped by
the Klipper Z velocity limit and 20 mm/s. A numeric setting overrides AUTO,
subject to those limits. The reference field configuration resolves to 8 mm/s.
It does not raise an existing printer limit.

The file is `inventure_motion.cfg`, while the section/module is
`inventure_travel`. Inventure already reserves `inventure_motion` for its
older motion engine and some capability checks depend on that object's
presence. Keeping the settings under a separate object preserves that API
and the native manual-platform route; the old engine file is retained.

Material service still uses the original factory generator and MCU motion
endpoint: same Z direction, maximum distance, PE12 stop mask, XY release,
selector, temperature and extrusion actions. The service protocol supports
20,000 master events/s; 20 mm/s at 802 steps/mm remains within that endpoint.
The separate 3,200 Hz **direct-axis** endpoint is not used for these factory
seeks. Existing MCU ramp generation is retained. Native toolhead travel uses
Klipper's kinematic velocity and acceleration limits; the factory MCU ramp is
not replaced by Klipper's acceleration planner in this change. Step-rate
conversion retains the existing rounding to whole MCU events/s.

The setting is used by T0/T1 cassette and external-spool service, ordinary
tool-change Z clearance/return, pause/resume clearance/return and front-door
hotend preparation. Manual platform jogs retain their existing separate limits.
Explicit `Z_SPEED` command/profile values remain supported and are capped by
the Z travel limit. Existing common and tool-specific profile values take
precedence over the new default, so deliberately tuned slower service profiles
are preserved. The contact/calibration parameter path is excluded.

## Installation and ownership

Use the normal idle-printer `python3 trial/install.py --apply` update on
`codex/inventure-r30-rfid`. The installer stages and validates the new host,
adds `inventure_motion.cfg` before `SAVE_CONFIG`, and activates it through the
existing installation path. Existing inline or included motion settings and
operator-edited files are preserved. `INVENTURE_MOTION_STATUS` exposes the
effective travel speed. Both OLED and Fluidd retain their public entry points.

No MCU image is changed. The host retains the existing matched R30 requirements,
including `INVENTURE_NATIVE_Z_UART_WINDOW_ABI=1`, nozzle factory-bank storage
and NVM timing recovery. This is not a host for the M300 Dual A33/F207 project.

## Validation and physical scope

The candidate is based on Inventure RFID branch commit
`c2931fafb7f95bde5fa8fa2f55552e4b62bce2fa`. The M300 reference was the active
`orange-pi` branch at `3c578a9a7ca3f5f76ea6efc5617955be41d89fa8`:
`m300_classic_base.cfg`, services, operations, native motion and procedures.

Verification stages the pinned `operator-home-r24` host with the `r30` step
timer profile, then applies the actual trial installer overlay. The new
`replay_motion.py` uses installed Klippy, literal Tool/Material commands and
modeled MCU responses. It checks T0/T1 cassette and spool paths, PE12 masks,
direction and rate, UI confirmation, cancellation and interlocks; it also
checks numeric speed, the kinematic cap and explicit/profile precedence.
Installer tests cover fresh include insertion, an existing custom file, inline
ownership and preservation of the save block. The normal installer validation
also runs configuration, print/pause/tool-change, mesh, offsets, material,
OLED, manual-platform and panel replays.

Final software results: **9/9 installer validation stages PASS**, **16 installer
unit tests PASS**, and **7 configuration cases PASS** (6.25 mm/s, 12 mm/s capped
at 4.5, AUTO capped at 4.5, and rejection of NaN, infinity, zero and 21 mm/s).
The staged field configuration includes the normal R30 `respond`, RFID and
information owners. The three valid configuration cases reached the modeled
MCU Z request at 5,013 / 3,609 / 3,609 events/s respectively, then cancelled
through the existing material interface.

The following installed engines are byte-identical before and after the
candidate overlay (comparison against the current branch, not a new assertion
of physical acceptance):

| Engine | SHA256 |
| --- | --- |
| `inventure_native_z.py` | `97c8b04fc72f0e68f9b2c2ef067e85ff8be192cae2629c42168e28b950741414` |
| `inventure_operator_home.py` | `04efa77ba979581c4d8a356355e2b4d85f36411606236d742e9119ffe70f3364` |
| `inventure_z_home.py` | `d5f7cf8d2475408cda171f67c81f71f324aaaf6330dc4fa8ca9e16697269caee` |
| Legacy `inventure_motion.py` | `4010499994cfa3b5df66596c4c0acec591b0f604a107f50a9fe23f41fa97ca99` |

Software verification does not establish physical acceptance of the faster
material-service descent. No printer connection or physical test was performed
while preparing this change. After installation, check the reported effective
speed and observe the next intended material operation and its ZMAX stop;
there is no need to repeat full Home or calibration acceptance runs.

## Profil 60/20 po odczycie M300 i poprawka instalacji KIAUH

M300 Classic `orange-pi` w commicie `3c578a9a7ca3f5f76ea6efc5617955be41d89fa8`
czyta `home_travel_speed` i `z_lift_speed` z `m300_classic_services.cfg`.
W Inventure wspólny plik `inventure_motion.cfg` definiuje żądane
`xy_travel_speed: 60` i `z_lift_speed: 20`. Instalator KIAUH dołącza ten
sam plik co instalator aktualizacji. Dotychczasowy plik operatora ma
pierwszeństwo. Wartość Z `auto` pozostaje obsługiwana.

W natywnym trybie Klippera wspólny XY obejmuje dojazd nad kosz przy próbie
modelu, powrót po zmianie dyszy, wznowienie XYZ oraz dojazd serwisu hotendu
do przodu. Proceduralny Z obejmuje też prześwit parkowania po zakończeniu.
Odcinki krótkiego i pełnego czyszczenia używają dotychczasowych nastaw.

W kasetach i szpulach T0/T1 limit XY jest stosowany tylko do oznaczonych
odcinków przejazdowych obsługi materiału po uzyskaniu referencji, w sesji
OEM. Obejmuje dojazd i parkowanie przy koszu oraz przejazdy do przodu
i powrót szpuli. Natywny ruch podlega `max_velocity` i `max_z_velocity`.
W trybie serwisowym MCU stosuje osobny limit zdarzeń i łagodzenie ruchu.
Wczesne zakończenie szukania dolnej krańcówki pozostaje obsługiwane przez PE12.

Instalacja i aktualizacja migracją podnoszą domyślne `[printer]`
`max_velocity` z 30 na 60 mm/s i `max_z_velocity` z 8,3 na 20 mm/s w
plikach będących właścicielami tych opcji. Indywidualne wartości i
przyspieszenia zostają zachowane. Niemodyfikowany wcześniejszy plik
ruchu jest rozpoznawany po sumie kontrolnej i przechodzi z AUTO na 20.
Można ustawić niższe prędkości ścieżek modelu w Orca niezależnie od
dojazdów procedur. `INVENTURE_MOTION_STATUS` pokazuje nastawy i ich
wartości skuteczne. Przełączanie narzędzia, przecieranie i pomiar Home Z
są obsługiwane osobnymi prędkościami. Próba mechaniki z Z=20 mm/s
pozostaje otwarta.

Weryfikacja na zainstalowanych modułach Klippy objęła 9 etapów offline,
21 testów instalatora, przygotowanie konfiguracji KIAUH oraz dodatkowe
odtworzenie żądań MCU z limitami testowymi 60/20. Sprawdzono kierunek Z,
maskę PE12, prędkości przejazdowe oraz prędkości selektora dla obu torów.
Wyniki odnoszą się do symulacji. Aktualizacja korzysta z istniejącego IVB R30.
