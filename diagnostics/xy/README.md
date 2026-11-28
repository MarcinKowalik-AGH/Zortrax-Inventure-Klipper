# Zortrax Inventure R30 — test XY

Trzy pliki G-code wykonują przejazdy w osiach X i Y oraz po obu przekątnych w obu kierunkach. Układ ruchów jest wzorowany na teście XY M300. Pliki są przeznaczone dla konfiguracji Inventure z zakresem X i Y 0–138 mm, po prawidłowym Home XYZ. Stół musi być pusty. Test nie grzeje i nie steruje ekstruzją. Z=10 mm i podejście do X10 Y10 są wspólne dla wszystkich etapów.

| Plik | Zadana prędkość | Zadane przyspieszenie |
| --- | ---: | ---: |
| `Inventure_XY_1_80.gcode` | 80 mm/s | 500 mm/s² |
| `Inventure_XY_2_180.gcode` | 180 mm/s | 900 mm/s² |
| `Inventure_XY_3_296.gcode` | 296 mm/s | 1500 mm/s² |

1. Wykonaj Home XYZ. W Fluidd wgraj pliki do zakładki Jobs i uruchom etap 1.
2. Porównaj raporty `GET_POSITION`, `INVENTURE_XY_STEP_STATUS` i `INVENTURE_TRANSPORT_STATUS` z początku i końca pliku. Głowica powinna wrócić fizycznie do tego samego punktu X10 Y10. Pozycja raportowana przez Klipera jest pozycją obliczaną z kroków. Fizyczną pozycję sprawdź względem stałego punktu odniesienia.
3. Przejdź do następnego etapu po poprawnym zakończeniu i sprawdzeniu poprzedniego. Przerwij po utracie pozycji, błędzie kroków lub uderzeniu mechanicznym.

Każdy ukończony plik przywraca bazowe limity 30 mm/s i 200 mm/s² z konfiguracji użytej w teście R30. Po przerwaniu pliku przywróć je w stanie Ready poleceniem `SET_VELOCITY_LIMIT VELOCITY=30 ACCEL=200`. Planer może ograniczyć zadaną prędkość. Dla trzeciego etapu limit przekątnej na badanym R30 wynosi około 295,94 mm/s.
