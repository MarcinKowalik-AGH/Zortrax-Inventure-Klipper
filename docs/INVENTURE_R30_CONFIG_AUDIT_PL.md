# Audyt konfiguracji Inventure R30

Audyt obejmuje drzewo wczytywane od `inventure_model_trial.cfg`, pliku przekazywanego procesowi Klippera. Punktem odniesienia była przesłana konfiguracja z 1 grudnia 2026 oraz host Power `d12b265`. Podział odpowiada rolom przyjętym w M300 Classic i czterem osobnym funkcjom panelu Inventure. [Konfiguracja M300 Classic](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload)

| Rola | Aktywne pliki |
| --- | --- |
| Wejście R30 i sprzęt | `inventure_model_trial.cfg`, `inventure_model_base.cfg`. Root spina wspólny ekstruder `shared_e`, obsługę T0/T1 i sekcje zapisu PID. |
| Pomiar temperatury | `inventure_temperature_sensors.cfg`, `inventure_host_temperature.cfg`, `inventure_mcu_temperature.cfg` |
| Grzanie i chłodzenie | `inventure_heater_control.cfg`, `inventure_model_heaters.cfg`, `inventure_heater_monitors.cfg`, `inventure_model_cooling.cfg`, `inventure_chamber.cfg` |
| Usługi i procedury | `inventure_services.cfg`, `inventure_operations.cfg`, `inventure_model_start.cfg`, `inventure_spool_load.cfg`, `inventure_platform_keys.cfg` |
| Kalibracja | `klipper_calibration.cfg`, `inventure_pad_mesh.cfg`, `inventure_nozzle_offsets.cfg` |
| Panel | `inventure_panel.cfg` dołącza transport OLED `inventure_oled.cfg` z preferencjami `inventure_display.cfg`, `inventure_chamber_rgb.cfg`, `inventure_power_led.cfg` i `inventure_panel_buttons.cfg`. |

Wersja po podziale wczytuje **24 pliki i 138 sekcji**. Parser Klippera potwierdził pojedyncze dołączenie każdego pliku i zero opcji z więcej niż jednym właścicielem w drzewie. Sekcje takie jak `[inventure_mcu]` składają się z różnych opcji z bazy, czujników i sterowania grzałkami. W każdym miejscu dana opcja ma jednego właściciela.

Przed migracją `max_extrude_only_distance` miało dwa wpisy dla każdej dyszy. Start R30 nadpisywał bazowe `0` wartością `100`. Instalator usunął bazowe zera z aktywnego drzewa R30. Efektywny limit to 100 mm dla T0 i T1. Porównanie efektywnych opcji przed i po wykazało zgodność istniejących ustawień. `SAVE_CONFIG` czterech PID zachowano bajt w bajt. Utworzona kopia `inventure_model_base.cfg` pozwala rozdzielić panel bez nadpisywania bazy używanej przez instalację przywracaną z `printer.cfg`.

### Walidacja

- Klipper załadował całe nowe drzewo. Testy panelu przeszły przez literalne akcje **Power button LED** i **Panel buttons** z OLED i Fluidd. Zasymulowane wyjście diody wykonało `SET_PIN` niezależnie od OLED i RGB komory. Przed przypisaniem wyjścia menu pokazuje `Awaiting verified V9 pin`.
- Odtworzenie czterech wejść użyło tego samego raportu MCU i tego samego handlera. Testy sprawdziły wybór, cofanie, przytrzymanie, uśpienie, wybudzenie, pauzę, wznowienie i anulowanie filamentu. Test transportu OLED objął 41 stron, 219 pozycji oraz 250 przejść.
- Próba instalacji na kopii konfiguracji sprawdziła kontrolę wersji MCU, wycofanie po zasymulowanym błędzie startu i ponowną instalację z własnymi ustawieniami klawiszy i wyjścia. Kalibracja dysz, mesh, licznik pracy i PID pozostały dostępne.
- Pierwsza wersja podziału panelu `a727dc5` zatrzymywała Klippera podczas subskrypcji Moonrakera na Orange Pi. Wywołanie `get_status(eventtime)` sekcji RGB jest poprawione i objęte próbą subskrypcji wszystkich obiektów przed połączeniem z MCU. Po osiągnięciu **Ready** instalator odczytuje też rzeczywiste stany RGB, OLED i klawiszy przez Moonrakera.

Instalator zapisuje pełne drzewo i wynik kontroli jako `klipper-config-audit.json` obok `offline-validation.log` w katalogu aktualizacji. Próba na płycie V9 pozostaje potrzebna do potwierdzenia pinu i polaryzacji niebieskiej diody Power. [Obsługa panelu, przycisku i RGB](INVENTURE_PANEL_R30.md)
