# 🎵 Tidal Album Downloader dla Home Assistant

[English](README.md) | **Polski**

Niestandardowa integracja Home Assistant, która pobiera albumy z Twojego konta Tidal do katalogu lokalnego lub na NAS. Albumy wybierasz samodzielnie albo włączasz automatyczne pobieranie wszystkich nowych ulubionych.

## ✨ Funkcje

- **Tryb ręczny lub automatyczny** - wybierz ulubiony album z listy, wklej link albo włącz **Automatyczne pobieranie**
- **Bezstratny dźwięk** - logowanie PKCE, FLAC w najwyższej jakości, jaką Tidal udostępnia dla Twojego konta i danego wydania
- **Wbudowany silnik pobierania** - korzysta bezpośrednio z `tidalapi`, a FFmpeg wyodrębnia FLAC i zapisuje tagi
- **Wysyłanie na SMB/NAS** - opcjonalne, z folderem tymczasowym na udziale
- **Odporność na błędy** - ponawianie zapytań, limit czasu na utwór, gotowe utwory zostają i są później pomijane
- **Limit pobrań** - konfigurowalna liczba albumów w danym okresie
- **Dowolna organizacja plików** - szablony nazw folderów i plików
- **Wyłącznik** - natychmiast zatrzymuje pobieranie, także w trakcie utworu
- **Tłumaczenia** - język polski i angielski

## 📋 Wymagania

- Home Assistant 2024.12 lub nowszy
- Aktywna subskrypcja Tidal
- FFmpeg (do wyodrębniania FLAC i tagów, w Home Assistant OS jest zainstalowany)

## 📥 Instalacja

### HACS (zalecane)

1. Otwórz HACS w Home Assistant
2. Menu z trzema kropkami → **Niestandardowe repozytoria**
3. Dodaj adres tego repozytorium i wybierz kategorię **Integracja**
4. Kliknij **Zainstaluj**
5. Zrestartuj Home Assistant

### Instalacja ręczna

1. Pobierz folder `custom_components/tidal_downloader`
2. Skopiuj go do katalogu `config/custom_components/`
3. Zrestartuj Home Assistant

### Aktualizacja z wersji 1.0.x

Usuń integrację, podmień wszystkie pliki, zrestartuj Home Assistant i dodaj integrację od nowa (zmienił się sposób logowania). Jeśli chcesz pobrać albumy ponownie, użyj **Wyczyść historię pobierania**.

## ⚙️ Konfiguracja

1. Wejdź w **Ustawienia** → **Urządzenia i usługi** → **Dodaj integrację**
2. Wyszukaj **Tidal Album Downloader**
3. Otwórz link logowania Tidal z okna dialogowego i zaloguj się
4. Trafisz na stronę „Oops”. Skopiuj jej **pełny adres** i wklej go w formularzu
5. Ustaw opcje pobierania

> Adres strony „Oops” daje dostęp do Twojego konta. Nikomu go nie udostępniaj.

### Opcje

| Opcja | Opis | Domyślnie |
|-------|------|-----------|
| **Lokalna ścieżka pobierania** | Katalog na pobrane albumy | `/config/media/tidal` |
| **Jakość dźwięku** | Low / High / Lossless / HiRes Lossless | Lossless |
| **Częstotliwość synchronizacji** | Co ile odświeżać ulubione (minuty) | 5 |
| **Maksymalna liczba albumów w okresie** | Limit pobrań, 1-100 | 5 |
| **Długość okresu limitu** | Od 1 do 24 godzin | 24 |
| **Szablon nazwy folderu** | Struktura folderów albumu | `{album_artist}/{album_title}` |
| **Szablon nazwy pliku** | Format nazwy utworu | `{track_volume_num}-{album_track_num} - {track_title}` |
| **Wyodrębniaj FLAC z MP4** | Zapisuje FLAC z kontenera MP4 | Włączone |
| **Pobieraj okładkę** | Zapisuje `cover.jpg` w folderze albumu | Włączone |

Wskazówka: ustaw ścieżkę w `/media` (np. `/media/tidal`), aby pliki były widoczne w przeglądarce mediów i nie trafiały do kopii zapasowych `/config`.

### Opcje SMB/NAS

| Opcja | Opis |
|-------|------|
| **Wysyłaj na SMB/NAS** | Włącza wysyłanie na udział sieciowy |
| **Serwer SMB** | Adres IP lub nazwa hosta NAS |
| **Nazwa udziału SMB** | Nazwa udziału |
| **Nazwa użytkownika SMB** | Login |
| **Hasło SMB** | Hasło |
| **Ścieżka SMB** | Podfolder w udziale |
| **Usuwaj pliki lokalne po wysłaniu** | Usuwa lokalny folder albumu po udanym wysłaniu |

### Zmienne w szablonach

**Folder:**
- `{album_artist}` - wykonawca albumu
- `{album_title}` - tytuł albumu
- `{album_year}` - rok wydania
- `{album_id}` - identyfikator albumu w Tidal

**Plik:**
- `{track_volume_num}` - numer płyty
- `{album_track_num}` lub `{track_num}` - numer utworu
- `{track_title}` - tytuł utworu
- `{artist_name}` - wykonawca utworu
- `{track_id}` - identyfikator utworu w Tidal

Znaki niedozwolone w nazwach plików są zamieniane na `_`.

## ▶️ Pobieranie

**Automatyczne pobieranie jest domyślnie wyłączone.** Upewnij się, że **Pobieranie włączone** jest aktywne, i wybierz jeden ze sposobów:

- **Z ulubionych:** wybierz album na liście **Ulubiony album** i naciśnij **Pobierz wybrany album**
- **Dowolny album:** wywołaj poniższą akcję z numerem albumu lub linkiem
- **Wszystko nowe:** włącz **Automatyczne pobieranie** (zakolejkuje wszystkie niepobrane ulubione)

```yaml
action: tidal_downloader.force_download
data:
  album_id: "https://tidal.com/album/123456789"
```

Limit pobrań dotyczy też ręcznego pobierania. Utwory, które już są na dysku, są pomijane. Plik `.m4a` zostaje zastąpiony, gdy wybrana jest jakość Lossless lub HiRes i uda się pobrać wersję FLAC.

## 🎛️ Encje

Nazwy encji zależą od języka systemu Home Assistant. Stany czujników są po angielsku.

### Czujniki

| Encja | Opis |
|-------|------|
| **Status synchronizacji** | Bieżący stan (idle/syncing/error) |
| **Kolejka pobierania** | Liczba albumów w kolejce |
| **Pobrane albumy** | Łączna liczba pobranych albumów |
| **Ostatnia synchronizacja** | Czas ostatniej synchronizacji |
| **Obecnie pobierany** | Album pobierany w tej chwili |
| **Obecnie pobierany utwór** | Utwór pobierany w tej chwili (atrybut `progress`, np. 3/12) |
| **Jakość dźwięku** | Jakość pobieranego w tej chwili strumienia, np. 24bit/96kHz |
| **Pozostały limit pobrań** | Ile albumów można jeszcze pobrać w okresie |
| **Status FFmpeg** | Sprawdzenie dostępności FFmpeg |

### Przełączniki

| Encja | Opis |
|-------|------|
| **Pobieranie włączone** | Wyłącznik wszystkich pobrań |
| **Automatyczne pobieranie** | Pobiera nowe ulubione automatycznie |

### Lista wyboru

| Encja | Opis |
|-------|------|
| **Ulubiony album** | Lista ulubionych albumów (sam wybór nie pobiera) |

### Przyciski

| Encja | Opis |
|-------|------|
| **Synchronizuj teraz** | Odświeża ulubione |
| **Pobierz wybrany album** | Pobiera album wybrany na liście |
| **Wyczyść historię pobierania** | Zapomina, które albumy pobrano |
| **Wyczyść kolejkę pobierania** | Usuwa oczekujące pobrania |
| **Usuń pliki lokalne** | ⚠️ Usuwa **wszystko** z folderu pobierania |
| **Napraw uprawnienia plików** | Nadaje otwarte uprawnienia pobranym plikom |

## 🔌 Usługi

| Usługa | Opis |
|--------|------|
| `tidal_downloader.sync_now` | Natychmiastowe odświeżenie ulubionych |
| `tidal_downloader.force_download` | Pobranie albumu po numerze lub linku |
| `tidal_downloader.clear_history` | Czyści historię pobierania |
| `tidal_downloader.clear_queue` | Czyści kolejkę |
| `tidal_downloader.clear_local_files` | ⚠️ Usuwa wszystko z folderu pobierania |
| `tidal_downloader.fix_permissions` | Naprawia uprawnienia plików |

## 🛡️ Niezawodność i odzyskiwanie po błędach

| Sytuacja | Zachowanie |
|----------|------------|
| Zawieszone połączenie | Zapytanie jest ponawiane, maksymalnie 3 próby |
| Utwór trwa ponad 10 minut | Utwór kończy się błędem, pozostałe są pobierane dalej |
| Część utworów się nie pobrała | Gotowe zostają, album nie jest oznaczany jako pobrany |
| Nieudany album, tryb automatyczny | Ponowna próba po 6 godzinach |
| Nieudany album, tryb ręczny | Uruchom pobieranie jeszcze raz |
| Restart HA w trakcie pobierania | Niedokończone pliki `.part` są usuwane, gotowe zostają |
| Restart HA w trakcie wysyłania | Folder `.staging` na SMB jest czyszczony |
| NAS niedostępny | Pliki lokalne zostają; tryb automatyczny ponawia przy kolejnej synchronizacji, w ręcznym uruchom ponownie |

Kolejka i licznik limitu są przechowywane w pamięci, więc restart lub zmiana opcji je zeruje.

### Folder tymczasowy SMB

Pliki trafiają najpierw do folderu `.staging` na NAS i są przenoszone w docelowe miejsce dopiero po pełnym wysłaniu.

## 🎧 Jakość dźwięku

| Ustawienie | Format |
|------------|--------|
| Low | 96 kbps AAC (`.m4a`) |
| High | 320 kbps AAC (`.m4a`) |
| Lossless | FLAC 16 bit / 44,1 kHz |
| HiRes Lossless | FLAC do 24 bit / 192 kHz, jeśli jest dostępny |

Faktyczna jakość zależy od subskrypcji i wydania. Log pokazuje dla każdego utworu, o co poprosiła integracja i co zwrócił Tidal. Zaszyfrowane strumienie nie są obsługiwane.

## 🔧 Rozwiązywanie problemów

Log integracji w dodatku Terminal:

```bash
ha core logs -n 3000 | grep -i tidal
```

- **`got HIGH` / pliki M4A:** usuń integrację i dodaj ją ponownie (logowanie PKCE), sprawdź też subskrypcję
- **`got LOSSLESS`, a plik to M4A:** sprawdź opcję **Wyodrębniaj FLAC z MP4** i czujnik **Status FFmpeg**
- **Pliki FLAC wydają się małe:** rozmiar FLAC zależy od muzyki; spokojne nagrania bardzo dobrze się kompresują
- **Album niekompletny:** poszukaj wpisów `ERROR` i uruchom ten sam album ponownie
- **Osiągnięto limit pobrań:** poczekaj lub zwiększ limit w opcjach
- **Błąd wysyłania SMB:** sprawdź serwer, udział i dane logowania; szukaj „SMB upload FAILED”

## 📦 Zależności

- [tidalapi](https://github.com/tamland/python-tidal) (>=0.8.8) - dostęp do API i strumieni Tidal
- [smbprotocol](https://github.com/jborean93/smbprotocol) (>=1.10.0) - obsługa SMB/NAS

## ⚠️ Zastrzeżenia

**Projekt nie jest powiązany z firmą Tidal ani jej spółkami, nie jest przez nie wspierany ani zatwierdzony.** To niezależna, nieoficjalna integracja do użytku osobistego.

### Informacje prawne

- Oprogramowanie służy wyłącznie do **użytku osobistego i niekomercyjnego**
- Użytkownik sam odpowiada za zgodność z [regulaminem Tidal](https://tidal.com/terms)
- Pobieranie poza oficjalnymi aplikacjami może naruszać ten regulamin i narażać konto
- Pobrane treści nadal podlegają licencjom Tidal i ochronie praw autorskich
- Narzędzie jest przeznaczone dla osób z ważną, płatną subskrypcją, w zakresie treści, do których mają prawo
- Autorzy nie popierają piractwa ani nieuprawnionego rozpowszechniania materiałów chronionych

### Brak gwarancji

Oprogramowanie jest dostarczane „tak jak jest”, bez jakiejkolwiek gwarancji. Autorzy i właściciele praw nie ponoszą odpowiedzialności za roszczenia i szkody związane z jego używaniem. Wiążące brzmienie zawiera plik [LICENSE](LICENSE).

### Zgłoszenia praw autorskich

Jeśli jesteś właścicielem praw i uważasz, że projekt je narusza, otwórz zgłoszenie (issue).

## 📄 Licencja

Projekt jest udostępniany na licencji MIT - szczegóły w pliku [LICENSE](LICENSE).

## 🙏 Podziękowania

- [tidalapi](https://github.com/tamland/python-tidal) - API Tidal dla Pythona

## ☕ Wsparcie

Jeśli projekt Ci się przydaje i chcesz wesprzeć jego rozwój, możesz postawić autorowi kawę!

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/w3dave)
