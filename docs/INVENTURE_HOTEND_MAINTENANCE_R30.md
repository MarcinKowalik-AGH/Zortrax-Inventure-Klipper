# Serwis hotendu T0 i T1 w R30

W Fluidd wybierz makro **INVENTURE_MAINTENANCE**, potem **Hotend maintenance**. `INVENTURE_HOTEND_MAINTENANCE` otwiera tę samą procedurę bezpośrednio, również podczas pauzy. Na OLED wejdź przez **Zortrax Inventure → Maintenance → Hotend maintenance** albo **Print: paused → Hotend maintenance** po zaparkowaniu.

| Tryb | Czynność operatora |
|---|---|
| **Clean nozzle** | Oczyść zewnętrzną część dyszy, pozostawiając ją w hotendzie. W pauzie można wznowić ten sam wydruk po potwierdzeniu przepływu. |
| **Clean hotend** | Odkręć dyszę, przepłucz otwarty hotend, usuń odpad i zamontuj ponownie dyszę. |
| **Replace nozzle** | Przejdź przez przepłukanie hotendu i zamontuj nową dyszę oraz osłonę PTFE. |

1. Wybierz T0 albo T1. Zamknij przednie drzwi i górną klapę. Potwierdź temperaturę z nastawy materiału lub wybierz ją ręcznie. Bez wydruku host wykonuje przyjęte Home XYZ. W pauzie wykorzystuje trzymane napędy i zapisany punkt przerwania.
2. Drukarka opuszcza platformę dla prześwitu, wybiera dyszę i dojeżdża do punktu serwisowego z przodu. Po nagrzaniu kreator prosi o rękawice odporne na ciepło. Otwórz przednie drzwi i przygotuj miejsce na gorący odpad. Przed podaniem filamentu odsuń ręce i narzędzia od głowicy.
3. Po pierwszym krótkim podaniu wybierz następny krok na ekranie. Po zdjęciu dyszy możesz przerwać przepłukanie przyciskiem **Stop extrusion**. Potwierdź usunięcie odpadu i montaż dyszy z osłoną przed testem przepływu.
4. Potwierdź widoczny wypływ. Jeśli filamentu nie ma lub dysza nadal nie podaje, wybierz **Finish without flow**. Usuń narzędzia i odpad, zamknij obie osłony i potwierdź powrót nad kosz. Grzanie serwisowe kończy się po powrocie lub przy anulowaniu.

Na R30 DIR dojście ręką do hotendu wymaga ustawienia **Door lock → Disabled** przed uruchomieniem druku lub serwisu. Uzbrojony MCU odrzuca zmianę tej polityki. Kreator sprawdza zamknięcie obu osłon przed przejazdami oraz zamknięcie klapy podczas ręcznego dostępu od przodu. [Polityka drzwi R30](OEM_DOOR_POLICY.md)

**Po odkręceniu dyszy w pauzie** plik pozostaje zaparkowany, a wznowienie jest zablokowane. Wysokość osadzenia dyszy może się zmienić, więc zapisane Z i offsety nie wystarczą do bezpiecznego powrotu do warstwy. Anuluj wydruk i sprawdź ustawienie dysz przed kolejnym zadaniem. **Clean nozzle** zachowuje referencję, a po udanym teście wypływu odtwarza retrakcję pauzy dla drukującej dyszy.

`INVENTURE_HOTEND_MAINTENANCE ACTION=STATUS` pokazuje etap, narzędzie, temperaturę zadaną i wynik testu przepływu. **Cancel maintenance** kończy sam serwis. Jeżeli procedura zdążyła poprosić o zdjęcie dyszy, kreator żąda potwierdzenia jej ponownego montażu przed kolejnym ruchem.

## Odniesienie do OEM

W aplikacji r0323 o SHA-256 `9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268` wpisy T0 i T1 prowadzą przez `0x08016818` oraz `0x0801681E` do wspólnego kreatora `0x08016554`. Pod adresem `0x08016600` wybiera on punkt 11. Builder z `0x0801EAC8` dla tego punktu zapisuje 56 000 kroków X i 21 120 kroków Y bez zmiany między dyszami. Przy 640 krokach/mm daje to X87,5 i Y33 w układzie serwisowym. R30 używa tego punktu w swoim mierzonym układzie od zwolnienia krańcówek, po opuszczeniu stołu do wysokości serwisowej.

Kolejność instrukcji odpowiada kreatorowi OEM. R30 stosuje swoje ograniczenia E i dotychczasowe sterowanie wspólnym napędem. Wstępne podanie i próba po montażu mają po 5 mm. Przepłukanie otwartego hotendu ma limit 20 mm, podawanie odbywa się w odcinkach 1 mm, a potwierdzona kaseta jest rozliczana przez istniejący licznik. Każdy etap ręczny ma ograniczony czas oczekiwania. [Instrukcja producenta, str. 24](https://support.zortrax.com/wp-content/uploads/2022/01/user_guide_zortrax_inventure_2021.03.12.pdf#page=24) · [Wymiana dyszy Inventure](https://support.zortrax.com/inventure-nozzle-replacement/)
