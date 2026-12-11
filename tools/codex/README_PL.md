# Codex bezpośrednio na Orange Pi Inventure

Ten instalator przygotowuje Codex CLI do pracy na koncie `klipper`,
z pełnym bezhasłowym sudo, dostępem do konfiguracji i usług drukarki
oraz możliwością publikacji poprawek na GitHub. Takie uprawnienia
zostały wyraźnie zlecone przez właściciela drukarki.

Codex wykonuje polecenia lokalnie na Orange Pi. Model jest dostępny przez
konto OpenAI i połączenie internetowe; nie instalujemy dużego modelu lokalnego.
Nowa sesja terminalowa otrzymuje kontekst projektu z dołączonego dokumentu.

## Instalacja z pobranego checkoutu tej gałęzi

Zaloguj się przez SSH jako `klipper` i uruchom w katalogu repozytorium
zawierającym te pliki:

```bash
python3 tools/codex/setup.py --apply
```

Bez `--apply` program pokazuje plan i nie wprowadza zmian. Nie dodawaj sudo
przed całym poleceniem. Pierwsze użycie sudo w instalatorze może poprosić
o dotychczasowe hasło konta `klipper`.

Instalator obsługuje 64-bitowy Armbian/Debian Linux ARM64 oraz x86_64.
Instaluje `curl`, `git`, `gh`, `tmux`, `ripgrep` i certyfikaty. Pobiera
oficjalny instalator OpenAI i wybiera wersję Codex CLI `0.177.1`.
Oficjalny instalator weryfikuje sumę dystrybucji i instaluje kompletny
pakiet CLI wraz z pomocniczym środowiskiem code mode.

Następnie tworzy pełny klon repozytorium w `~/inventure-codex`,
zaczynając od zweryfikowanego `90fa2faafe569b3959cfe1580a07c700976a526e`
na lokalnej gałęzi `fix/inventure-full-validation-on-device`.
Ten prefiks uruchamia istniejącą walidację R30 po opublikowaniu poprawek.
Istniejąca poprawna kopia robocza jest zachowana wraz z jej gałęzią
i lokalnymi zmianami. Niekompletna, płytka albo obca kopia powoduje
czytelne zatrzymanie bez jej resetowania. Instalator nie zastępuje
AGENTS.md ani ustawień modelu Codex.

Reguła `/etc/sudoers.d/99-inventure-codex` ma treść:

```sudoers
klipper ALL=(ALL:ALL) NOPASSWD: ALL
```

To są pełne uprawnienia administratora dla **całego konta klipper**.
Plik jest sprawdzany przez visudo, instalowany atomowo jako root:root
z trybem 0440, po czym sprawdzana jest pełna konfiguracja sudo i dostęp
bez zapamiętanego hasła. Obcy plik pod tą nazwą nie jest nadpisywany.

## Logowanie — jako klipper

### Codex

```bash
~/.local/bin/codex login --device-auth
```

Otwórz pokazany adres na telefonie lub komputerze, zaloguj się do swojego
konta ChatGPT i wpisz kod. Gdy konto wymaga włączenia logowania kodem
urządzenia, zrób to w ustawieniach bezpieczeństwa ChatGPT i ponów komendę.
Instalator nie potrzebuje wpisywania hasła ChatGPT ani klucza API w skrypcie.

### GitHub

```bash
gh auth login --hostname github.com --git-protocol https --web --scopes workflow
gh auth setup-git --hostname github.com
```

Zaloguj konto z prawem zapisu do
`MarcinKowalik-AGH/Zortrax-Inventure-Klipper`. Adres i kod otwierasz na
telefonie lub komputerze; Orange Pi nie musi mieć przeglądarki.
Zakres workflow umożliwia również publikację zmian testów GitHub Actions.
Token pozostaje w mechanizmie poświadczeń gh; nie dodajemy go do URL repo.

### Sprawdzenie

```bash
~/.local/bin/inventure-codex --check
```

Oczekiwany ostatni wiersz:

```text
PASS: root via sudo, Codex login, GitHub push permission and Git identity.
```

Sprawdzenie odczytuje logowanie Codex, logowanie i prawo push GitHub oraz
bezhasłowe sudo. Uzupełnia brakujące lokalne git user.name/user.email
z zalogowanego konta GitHub (adres noreply), zachowując istniejące wartości.
Nie wykonuje próbnego push i nie uruchamia ruchu ani grzania drukarki.
Ochrona gałęzi GitHub nadal obowiązuje; używana jest gałąź zadania.

## Praca

Uruchomienie z przekazanym zadaniem audytu i naprawy:

```bash
~/.local/bin/inventure-codex
```

Własne zadanie zamiast domyślnego:

```bash
~/.local/bin/inventure-codex "Sprawdź błędy ładowania T1 w bieżącym klippy.log, popraw przyczynę i opublikuj zweryfikowaną poprawkę."
```

Powrót do ostatniej sesji tego katalogu:

```bash
~/.local/bin/inventure-codex --resume
```

Praca z podtrzymaniem sesji po zerwaniu SSH:

```bash
tmux new-session -A -s inventure-codex
~/.local/bin/inventure-codex
```

Odłączenie od tmux: Ctrl+B, następnie D. Powrót: ta sama komenda
`tmux new-session -A -s inventure-codex`. Jeśli Codex nadal pracuje
w tej sesji, nie uruchamiaj w niej drugiego egzemplarza.

Launcher stosuje `--sandbox danger-full-access --ask-for-approval never`.
Codex ma dostęp do plików poza repozytorium i wykonuje administracyjne
polecenia przez sudo bez pytania o zatwierdzenie każdego z nich.
Ustawienia konta/organizacji Codex i ochrona gałęzi GitHub mogą nadal
ograniczać dostęp; launcher nie obchodzi takich ograniczeń.

Nie wybieramy na stałe modelu. Codex używa dostępnego modelu z własnej
konfiguracji/logowania. Dostępność i limity wynikają z konta użytkownika.

## Zainstalowane pliki i rozdzielenie źródeł od aktywnej usługi

| Element | Miejsce |
|---|---|
| CLI | `~/.local/bin/codex` |
| Launcher | `~/.local/bin/inventure-codex` |
| Robocze źródła projektu | `~/inventure-codex` |
| Kontekst projektu | `~/.local/share/inventure-codex/HOST_CONTEXT_20261211.md` |
| Raport instalacji | `~/.local/share/inventure-codex/setup-receipt.json` |
| Pełne sudo konta klipper | `/etc/sudoers.d/99-inventure-codex` |

Instalacja Codex przygotowuje narzędzia. Aktywny runtime Klippera jest
osobnym katalogiem wskazanym przez systemd. Instrukcja dla agenta każe
odczytać aktualny runtime, include tree, logi i konfigurację, przygotować
kopię stanu, odtworzyć błędy i dopiero wdrażać sprawdzone poprawki
przez właściwy instalator projektu. Zachowuje kalibrację PAD, PID,
SAVE_CONFIG i przyjęte procedury ruchu.

Stan MCU, kalibracji, OLED, walidacji i znanych braków znajduje się
w [HOST_CONTEXT_20261211.md](HOST_CONTEXT_20261211.md). Ten dokument
jest lokalnym przekazaniem kontekstu. Sesja CLI nie ma automatycznie
historii tej rozmowy ChatGPT ani połączenia z Google Drive.

## Walidacja narzędzi

```bash
python3 -m unittest discover -s tools/codex -p 'test_*.py' -v
bash -n tools/codex/inventure-codex
```

Dedykowany workflow `inventure-codex-setup.yml` wykonuje testy instalatora
i sprawdza oficjalną dystrybucję Codex na x86_64 i ARM64. Testy repozytorium
używają tymczasowych lokalnych repo; testy administracji nie modyfikują sudo
maszyny testowej. Smoke test uruchamia CLI bez logowania do konta OpenAI.
Pełna instalacja i uwierzytelnienie na Orange Pi są potwierdzone dopiero
po wykonaniu `--check` na drukarce.

## Oficjalne źródła

- [Codex CLI](https://developers.openai.com/codex/cli)
- [Logowanie Codex](https://developers.openai.com/codex/auth)
- [Opcje CLI](https://developers.openai.com/codex/cli/reference)
- [Wydanie 0.177.1](https://github.com/openai/codex/releases/tag/rust-v0.177.1)
- [GitHub CLI login](https://cli.github.com/manual/gh_auth_login)
- [GitHub CLI credential helper](https://cli.github.com/manual/gh_auth_setup-git)
