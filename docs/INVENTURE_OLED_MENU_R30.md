# Inventure R30 · czas reakcji OLED

Punktem odniesienia jest host `a33c941`, MCU R30-Z-UART-R2, P4 750 000 baud i OLED SPI 3,75 MHz. Sprawdzenie objęło nawigację, procedury Home, poziomowania, transportu kaset, ręcznego ładowania ze szpuli i powrót do ekranu Klippera. Wzorzec M300 to szybkie budzenie renderera po akcji, przekazywanie najnowszej klatki i uzupełnianie kolejki DMA po ACK. [M300 `3c578a9`](https://github.com/MarcinKowalik-AGH/Zortrax-m300-Klipper/tree/3c578a9/M300_HOST/payload) · [Inventure `a33c941`](https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/commit/a33c9414c7c126ec7925c2c759fc2d2c0b927fc5)

| Odcinek | Ustalenie i poprawka |
| --- | --- |
| Stan procedury → OLED | Menu sprawdzało stan co 250 ms. Zmiana etapu lub zaproszenia operatora budzi teraz menu zdarzeniem. Odczyt okresowy nadal obsługuje starsze ścieżki i wygaśnięcie widoku. |
| Ruch kursora | Wspólna strona OLED i Fluidd utrzymuje bieżący widok w trakcie przewijania. Każda zmiana pozycji odnawia token wyboru. Odświeżenie dialogu webowego odbywa się w jego cyklu. |
| Temperatura i liczniki | Zmiana tekstu pasywnego odświeża klatkę na obecnym widoku. Pozycję kursora i token zmieniają przejście etapu, zmiana akcji lub kolejny wybór. |
| Gotowa klatka → MCU | Dobór prostokątów uwzględnia koszt zakodowanych pakietów również przy pracy. Pilny widok może zastąpić niewysłany koniec poprzedniej klatki po odebraniu ACK i zakończeniu pełnego adresu RAM. Następna klatka aktualizuje także obszary, które mogły już otrzymać część poprzedniego obrazu. |
| Potwierdzenie OK | Sterowanie jest związane z potwierdzonym widokiem i pozycją. Kolejna klatka animacji lub odczytu pasywnego w tym samym widoku zachowuje dostęp do jego akcji. Nowe akcje czekają na ACK, a przy wymianie niedokończonej klatki na potwierdzoną naprawę całego dotkniętego obszaru. Czas odbioru ACK jest porównywany z bieżącym zegarem reaktora. |

Priorytet ruchu, grzania, monitorowania UART i zabezpieczeń pozostaje po stronie R30. Host nadal używa czterech miejsc DMA i limitu 15 000 modelowanych bajtów/s podczas pracy. Natywny pomiar Z nadal rezerwuje UART na sprzężenie PC14. Po pomiarze wraca pilne odświeżanie OLED. Obrazy są przesyłane przez dotychczasowy protokół R30, z aktualizacją prostokątów w widocznej pamięci panelu.

## Pomiar w modelu

Model SSD1322 wykonał 223 przejścia dla 41 stron i 192 pozycji. Uwzględnia ramki UART i SPI, koszty naliczane przez limit pracy oraz modelowe 1 ms dostarczenia ACK. Fizyczny czas MCU, kolejki systemu i opóźnienie przycisku wymagają pomiaru na drukarce.

| Przypadek | `a33c941` | Poprawka |
| --- | ---: | ---: |
| Przewinięcie o jedną pozycję, mediana | 20 ms | 20 ms |
| Przejście do podmenu podczas pracy, maksimum z 36 prób | 363 ms | 302 ms |
| Dziewięć przejść ładowania ze szpuli podczas pracy, mediana | 286 ms | 219 ms |
| Dziewięć przejść ładowania ze szpuli, modelowany ruch UART | 35 399 B | 29 596 B |
| Przejście do ekranu końcowego w trakcie przesyłania poprzedniej klatki | 776 ms | 324 ms |

Ostatni wiersz liczy od rozpoczęcia starej klatki. Nowy widok jest renderowany w 60. ms. Czasy nie obejmują poprzedniego oczekiwania do 250 ms na odczyt etapu procedury. Model potwierdza zgodność końcowych 8192 bajtów po wymianie klatki oraz limit UART i okno DMA. Na zainstalowanym Klipperze odtworzono także oba potwierdzenia ręcznego ładowania, blokadę drzwi, nieważny token, polecenie z Fluidd i fizyczną ścieżkę przycisków.

Po aktualizacji `INVENTURE_OLED_STATUS` pokazuje `procedure_event_refresh`, `work_window_optimization`, `superseded_frames`, `button_to_host_frame_ms` i `button_to_mcu_frame_ack_ms` w `ui_transport`. Dane przycisków obejmują ruch kursora z raportu MCU, a ACK potwierdza zakończenie transmisji SPI. `INVENTURE_TRANSPORT_STATUS` pokazuje liczniki UART, współpracę z DMA i stan rezerwacji magistrali w pomiarze Z.
