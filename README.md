# 🎵 Tidal Album Downloader for Home Assistant

**English** | [Polski](README.pl.md)

A Home Assistant custom integration that downloads albums from your Tidal account to a local directory or NAS. You pick the albums yourself, or let it download every new favourite automatically.

## ✨ Features

- **Manual or automatic mode** - Pick a favourite album from a list, paste an album link, or enable **Auto Download**
- **Lossless audio** - PKCE login, FLAC up to the quality Tidal serves for your account and the release
- **Built-in download engine** - Uses `tidalapi` directly, with FFmpeg for FLAC extraction and tagging
- **SMB/NAS Upload** - Optional upload to network shares with atomic staging
- **Resilient transfers** - Request retries, per-track time limit, finished tracks are kept and skipped next time
- **Rate Limiting** - Configurable album limit per time period
- **Flexible Organization** - Customizable folder and filename templates
- **Kill Switch** - Stop downloads instantly, even in the middle of a track
- **Translations** - English and Polish

## 📋 Requirements

- Home Assistant 2024.12 or newer
- An active Tidal subscription
- FFmpeg (for FLAC extraction and tags, pre-installed on Home Assistant OS)

## 📥 Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu → **Custom repositories**
3. Add this repository URL and select **Integration** as the category
4. Click **Install**
5. Restart Home Assistant

### Manual Installation

1. Download the `custom_components/tidal_downloader` folder
2. Copy it to your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant

### Upgrading from 1.0.x

Remove the integration, replace all files, restart Home Assistant and add the integration again (the login method has changed). Use **Clear Download History** if you want to download albums again.

## ⚙️ Configuration

1. Go to **Settings** → **Devices & Services** → **Add Integration**
2. Search for **Tidal Album Downloader**
3. Open the Tidal login link shown in the dialog and sign in
4. You will land on an "Oops" page. Copy its **full address** and paste it into the dialog
5. Configure your download settings

> The address of the "Oops" page grants access to your account. Do not share it.

### Configuration Options

| Option | Description | Default |
|--------|-------------|---------|
| **Local Download Path** | Directory for downloaded albums | `/config/media/tidal` |
| **Audio Quality** | Low / High / Lossless / HiRes Lossless | Lossless |
| **Polling Interval** | How often favourites are refreshed (minutes) | 5 |
| **Max Albums per Period** | Rate limit, 1-100 | 5 |
| **Rate Limit Period** | Rate limit window, 1-24 hours | 24 |
| **Folder Template** | Album folder structure | `{album_artist}/{album_title}` |
| **File Template** | Track filename format | `{track_volume_num}-{album_track_num} - {track_title}` |
| **Extract FLAC** | Extract FLAC from MP4 containers | Enabled |
| **Download Cover Art** | Save `cover.jpg` in the album folder | Enabled |

Tip: use a path under `/media` (for example `/media/tidal`) to see the files in the Media Browser and keep them out of `/config` backups.

### SMB/NAS Options

| Option | Description |
|--------|-------------|
| **Upload to SMB/NAS** | Enable network upload |
| **SMB Server** | NAS IP or hostname |
| **SMB Share** | Share name |
| **SMB Username** | Login username |
| **SMB Password** | Login password |
| **SMB Path** | Subfolder within share |
| **Delete Local After Upload** | Remove the local album folder after a successful upload |

### Template Variables

**Folder templates:**
- `{album_artist}` - Album artist name
- `{album_title}` - Album title
- `{album_year}` - Release year
- `{album_id}` - Tidal album ID

**File templates:**
- `{track_volume_num}` - Disc number
- `{album_track_num}` or `{track_num}` - Track number
- `{track_title}` - Track title
- `{artist_name}` - Track artist
- `{track_id}` - Tidal track ID

Characters not allowed in file names are replaced with `_`.

## ▶️ Downloading

**Auto Download is off by default.** Make sure **Download Enabled** is on, then use one of these:

- **From favourites:** select an album in **Favorite Album** and press **Download Selected Album**
- **Any album:** call the action below with an album ID or link
- **Everything new:** turn on **Auto Download** (this queues every favourite not downloaded yet)

```yaml
action: tidal_downloader.force_download
data:
  album_id: "https://tidal.com/album/123456789"
```

The rate limit applies to manual downloads too. Tracks that already exist on disk are skipped. An `.m4a` file is replaced when Lossless or HiRes is selected and a FLAC version is downloaded.

## 🎛️ Entities

Entity names follow the Home Assistant system language. Sensor states are in English.

### Sensors

| Entity | Description |
|--------|-------------|
| **Sync Status** | Current state (idle/syncing/error) |
| **Download Queue** | Number of albums pending download |
| **Downloaded Albums** | Total albums downloaded |
| **Last Sync** | Timestamp of last sync |
| **Current Download** | Album currently downloading |
| **Current Track** | Track currently downloading (attribute `progress`, e.g. 3/12) |
| **Audio Quality** | Quality of the stream being downloaded, e.g. 24bit/96kHz |
| **Rate Limit Remaining** | Downloads left in current period |
| **FFmpeg Status** | FFmpeg availability check |

### Switches

| Entity | Description |
|--------|-------------|
| **Download Enabled** | Kill switch for all downloads |
| **Auto Download** | Download new favourites automatically |

### Select

| Entity | Description |
|--------|-------------|
| **Favorite Album** | List of your favourite albums (selecting does not download) |

### Buttons

| Entity | Description |
|--------|-------------|
| **Sync Now** | Refresh favourites |
| **Download Selected Album** | Download the album chosen in the list |
| **Clear Download History** | Forget which albums were downloaded |
| **Clear Download Queue** | Remove pending downloads |
| **Clear Local Files** | ⚠️ Delete **everything** in the download folder |
| **Fix File Permissions** | Set open permissions on downloaded files |

## 🔌 Services

| Service | Description |
|---------|-------------|
| `tidal_downloader.sync_now` | Refresh favourites now |
| `tidal_downloader.force_download` | Download an album by ID or link |
| `tidal_downloader.clear_history` | Reset download history |
| `tidal_downloader.clear_queue` | Clear pending downloads |
| `tidal_downloader.clear_local_files` | ⚠️ Delete everything in the download folder |
| `tidal_downloader.fix_permissions` | Fix file permissions |

## 🛡️ Reliability & Recovery

| Scenario | Behavior |
|----------|----------|
| Network stall | The request is retried, up to 3 attempts |
| Track takes over 10 minutes | The track fails, the remaining tracks continue |
| Some tracks fail | Finished tracks are kept, the album is not marked as downloaded |
| Failed album, Auto Download on | Retried automatically after 6 hours |
| Failed album, manual mode | Start the download again |
| HA restart mid-download | Unfinished `.part` files are removed, finished tracks are kept |
| HA restart mid-upload | The SMB `.staging` folder is cleared |
| NAS offline during upload | Local files are kept; Auto Download retries on the next sync, in manual mode start it again |

The queue and the rate limit counter are kept in memory, so a restart or a change of options resets them.

### SMB Staging Folder

Files are uploaded to a `.staging` folder on the NAS first and moved to their final location only when the upload is complete.

## 🎧 Audio Quality Notes

| Setting | Format |
|---------|--------|
| Low | 96 kbps AAC (`.m4a`) |
| High | 320 kbps AAC (`.m4a`) |
| Lossless | 16-bit/44.1 kHz FLAC |
| HiRes Lossless | Up to 24-bit/192 kHz FLAC, when available |

The actual quality depends on your subscription and the release. The log shows what was requested and what Tidal returned for each track. Encrypted streams are not supported.

## 🔧 Troubleshooting

To see the integration's log in the Terminal add-on:

```bash
ha core logs -n 3000 | grep -i tidal
```

- **`got HIGH` / files are M4A:** remove the integration and add it again (PKCE login), and check your subscription
- **`got LOSSLESS` but the file is M4A:** check **Extract FLAC** and the FFmpeg Status sensor
- **FLAC files seem small:** FLAC size depends on the music; quiet recordings compress very well
- **Album incomplete:** look for `ERROR` entries, then start the same album again
- **Rate limit reached:** wait, or raise the limit in the options
- **SMB upload fails:** check the server, share and credentials; look for "SMB upload FAILED"

## 📦 Dependencies

- [tidalapi](https://github.com/tamland/python-tidal) (>=0.8.8) - Tidal API access and streams
- [smbprotocol](https://github.com/jborean93/smbprotocol) (>=1.10.0) - SMB/NAS support

## ⚠️ Disclaimer

**This project is not affiliated with, endorsed by, or connected to Tidal or its parent companies in any way.** This is an independent, unofficial integration created for personal use.

### Legal Notice

- This software is provided for **personal, non-commercial use only**
- Users are solely responsible for ensuring their use complies with Tidal's [Terms of Service](https://tidal.com/terms)
- Downloading outside the official apps may break those terms and put your account at risk
- Downloaded content remains subject to Tidal's licensing agreements and copyright protections
- This tool is intended for users with valid, paid Tidal subscriptions to access content they are entitled to
- The authors do not condone or support piracy or unauthorized distribution of copyrighted material

### No Warranty

THIS SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### DMCA / Takedown

If you are a rights holder and believe this project infringes on your intellectual property, please open an issue to discuss.

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgements

- [tidalapi](https://github.com/tamland/python-tidal) - Python API for Tidal

## ☕ Support

If you find this project useful and want to support its development, consider buying me a coffee!

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/w3dave)
