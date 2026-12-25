# Pełny odczyt oryginalnej karty Inventure W2

Narzędzie identyfikuje kartę przez UUID ext4 `d991d2d5-bbdb-4743-8eee-a8ff50db1bce`,
sprawdza, że jest to zewnętrzne urządzenie, i czyta całe urządzenie fizyczne
wyłącznie przez `O_RDONLY`. Nie formatuje, nie montuje, nie naprawia ext4,
nie odtwarza dziennika na karcie i nie wykonuje kodu z karty.

Wersja zastępuje wcześniejszy ograniczony eksport, który zakończył się przed
odczytaniem Fluidd i logów. Najpierw wykonuje pełny obraz, potem czyta jego
partycje. Wymaga wolnego miejsca w Pobranych co najmniej rozmiaru karty + 512 MiB.
Na Macu uruchom `bash START.command` z rozpakowanego folderu.

W nowym folderze `~/Downloads/INVENTURE_W2_PELNY_<czas>` znajdują się:

- `INVENTURE_W2_CALY_DYSK.img`: wszystkie sektory karty (również tablica
  partycji, bootloader i obszary nienależące do ext4).
- `IMAGE_VERIFIED.json`: rozmiar i SHA-256 z odczytu źródła, porównany
  z ponownym odczytem zapisanego obrazu.
- `INVENTURE_W2_PELNY_EKSPORT_PRYWATNY.zip`: aktywne pliki runtime i config,
  rzeczywiste pliki Fluidd wskazane przez nginx, prywatna baza Moonrakera,
  ustawienia startu, wykryte trwałe overlaye i wybrane logi/receipts.
  Pliki wymagane nie podlegają limitowi danych diagnostycznych. Dodatkowe
  logi mają budżet 128 MiB nieskompresowanych danych; manifest wskazuje
  pominięte pliki, które zawsze pozostają w pełnym obrazie.
- `EXPORT_VERIFIED.json`: wynik odczytu wszystkich plików ZIP i weryfikacji
  ich rozmiarów i SHA-256.

**Do ChatGPT dołącz tylko ZIP wskazany przez Finder po zakończeniu.** Obraz
całej karty zawiera prywatne klucze, dane logowania i wszystko inne; przechowuj
go lokalnie i nie publikuj. ZIP także jest prywatny. Dopiero po jego audycie
można opublikować niezbędną część projektu bez danych uwierzytelniających.

Przy błędzie narzędzie nie wytwarza fałszywego potwierdzenia. Częściowy obraz
ma rozszerzenie `.img.partial`. Jeżeli obraz został zweryfikowany, ale eksport
się przerwał, można wznowić sam eksport bez ponownego odczytu karty:

```bash
bash START.command --image /pełna/ścieżka/INVENTURE_W2_CALY_DYSK.img
```

Jeżeli karta używa sektorów 4096 B, przy wznowieniu dodaj `--sector-size 4096`
(patrz `IMAGE_VERIFIED.json`). Manifest zapisuje stan ext4 i informację o
potrzebie odtworzenia dziennika. Pełny obraz jest gwarancją danych sektorowych,
nie automatycznym dowodem, że ulotna nakładka read-only została zachowana na
karcie podczas pracy. To wymaga porównania z logami. Nie zapisujemy MCU.

Testy Linux korzystają z rzeczywistej partycji ext4 umieszczonej w obrazie
MBR i sprawdzają integralność obrazu, rzeczywiste pliki Fluidd, brak promocji
niepełnego odczytu, brak limitu dla wymaganych plików oraz odmowę sukcesu
przy brakującym Fluidd. Fizycznego odczytu macOS nie wykonano w środowisku testów.
