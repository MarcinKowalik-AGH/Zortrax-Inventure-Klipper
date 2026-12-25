# Inventure W2 – native macOS repair
Narzędzie służy wyłącznie do naprawy istniejącej partycji ext4 W2 o UUID
`d991d2d5-bbdb-4743-8eee-a8ff50db1bce`, bez przekładania SD do innego hosta.
Nie wgrywa firmware, nie zmienia konfiguracji Klippera, nie formatuje karty.
START_MAC.command buduje jak zwykły użytkownik e2fsprogs 1.47.4 z przypiętego
commitu i weryfikowanej paczki źródłowej; nie korzysta z Homebrew.
Dopiero następnie używa sudo, wyszukuje wyłącznie właściwy zewnętrzny nośnik,
odmontowuje go bez force i wykonuje e2fsck -f -p z lokalnym plikiem undo.
Po naprawie powtórnie sprawdza ext4 oraz fstab i pozostawia kartę odmontowaną
w czytniku. Nie wyłącza errors=remount-ro. Nie omija fizycznej blokady zapisu
ani błędów I/O. Zmieniony znacznik lastcheck dowodzi zapisu metadanych.
macOS nie montuje natywnie ext4; ostateczne potwierdzenie montowania Linux RW
na W2 wymaga startu W2. W razie wykrycia jawnego ro/overlayroot skrypt
zatrzymuje się i nie zmienia nieoczekiwanej konfiguracji.
Log oraz undo zapisywane lokalnie w ~/Downloads/INVENTURE_W2_NAPRAWA_MAC.
Test: bash START_MAC.command --self-test, bez dostępu do karty.
