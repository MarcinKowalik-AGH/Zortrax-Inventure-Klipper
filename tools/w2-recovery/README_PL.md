# Odczyt oryginalnej karty Orange Pi Zero 2W Inventure

Rozpakuj ZIP w Pobranych na Macu, do którego podłączona jest karta W2.
W Terminalu uruchom:

```bash
bash "$HOME/Downloads/INVENTURE_W2_ODCZYT_MAC/START.command"
```

Mac poprosi lokalnie o hasło konta do odczytu urządzenia. Hasło nie jest
zapisywane ani przesyłane. Czytnik sam wybiera zewnętrzną kartę z katalogiem
`/home/klipper/printer_data/config`. Jeśli pasuje kilka kart, pozostaw
podłączoną tylko kartę W2. Wewnętrzny dysk Maca jest pomijany.

Program używa Python 3.9 lub nowszego na Macu Intel lub Apple Silicon.
Biblioteki są w paczce. Nie instaluje Homebrew, sterownika ext4 ani pakietów
Pythona. Nie wymaga połączenia z internetem. Nie montuje karty, nie przełącza
jej w rw, nie wykonuje fsck ani odtwarzania dziennika. Urządzenie otwiera
wyłącznie O_RDONLY. Zamontowaną partycję Linux należy najpierw odmontować,
żeby w czasie eksportu żaden sterownik nie zmieniał jej zawartości.

Powstanie nowy katalog `INVENTURE_W2_<czas_UTC>_...` w Pobranych, zawierający:

- `INVENTURE_W2_ODCZYT_PRYWATNY.zip` — kopię plików odczytanych z karty;
- `SHA256SUMS.txt` — sumę kontrolną archiwum.

ZIP obejmuje konfigurację i zapisane dane kalibracji hosta, aktywny runtime
wskazany przez jednostkę systemd, kopie instalacji, źródła robocze, ustawienia
Moonrakera, informacje o read-only i ostatnie logi projektu. Zachowuje treść,
metadane plików i cele dowiązań w manifeście. Odczytuje także partycję `/home`
z tej samej karty, jeżeli jest wskazana UUID lub LABEL w fstab. Nie wybiera
z góry wersji programu ani nie odtwarza brakujących plików z szablonów.

Dołącz wynikowy ZIP do rozmowy, aby można było ustalić ostatni stan W2
i przygotować jego wdrożenie na W3. Wynik może zawierać prywatną bazę
Moonrakera i historię prac, więc surowe archiwum nie jest automatycznie
publikowane na GitHub. Pliki logowania Codexa/GitHuba i klucze SSH są pomijane.

Odczyt karty nie obejmuje pamięci MCU. Jej aktualna kalibracja pozostaje
na płycie drukarki. Ten program nie komunikuje się z MCU ani nie jest
instalatorem drukarki.

## Weryfikacja programu

`test_read_w2.py` sprawdza eksport rzeczywistego obrazu ext4, niezmienność
obrazu źródłowego, zgodność bajtów plików i sum, zachowanie symlinków,
odrzucanie zapisu, wyrównanie odczytów, pomijanie wewnętrznych dysków oraz
osobną partycję home. Testy wykonano na Linux; odczyt fizycznej karty na Macu
nastąpi dopiero po uruchomieniu programu przez użytkownika.

Biblioteki Dissect pochodzą z PyPI. Wersje i sumy pobranych wheel są
w `DEPENDENCIES.json`; licencje i metadane dystrybucji są w katalogu vendor.
