# Tidal Album Downloader - Home Assistant Integration

## Project Overview
A Home Assistant custom integration that downloads Tidal albums to a configurable location, with optional upload to SMB/NAS shares. The user picks albums manually (default) or enables automatic download of new favourites.

## Tech Stack
- **Python** - Home Assistant integration (HA 2024.12+)
- **tidalapi** (>=0.8.8) - Tidal API access, PKCE authentication, stream manifests
- **requests** - Stream download (installed with tidalapi)
- **FFmpeg** - Remux to FLAC and tagging (stream copy, no re-encoding)
- **smbprotocol** (>=1.10.0) - SMB/NAS upload support

`tidal-dl-ng` is no longer used (removed from PyPI). Do not add it back.

## Directory Structure
```
custom_components/
└── tidal_downloader/
    ├── __init__.py           # Integration setup, service registration
    ├── manifest.json         # Metadata and dependencies
    ├── config_flow.py        # PKCE login flow + options UI
    ├── const.py              # Constants and configuration keys
    ├── strings.json          # UI strings
    ├── translations/
    │   ├── en.json           # English translations
    │   └── pl.json           # Polish translations
    ├── coordinator.py        # DataUpdateCoordinator, favourites, stored state
    ├── sensor.py             # Status sensors
    ├── switch.py             # Download Enabled and Auto Download
    ├── select.py             # Favourite album list
    ├── button.py             # Action buttons
    ├── download_manager.py   # Download queue, download engine, SMB upload
    └── services.yaml         # Service definitions
```

## Key Features

### Authentication
- PKCE flow: the user opens the login link, then pastes the address of the "Oops" page
- PKCE is required: the device code login returned AAC even when lossless was requested
- Config entry data stores `is_pkce: true`; it must be passed to `load_oauth_session()`
- The same `tidalapi.Session` object must be kept between showing the form and exchanging the code (it holds the code verifier)
- `token_refresh()` requires the refresh token as an argument

### Download Modes
- **Auto Download off (default)**: favourites are only listed; download with the select + button, or `force_download`
- **Auto Download on**: every favourite not yet downloaded is queued
- Favourites are fetched in pages of 50

### Download Engine (`download_manager.py`)
1. `track.get_stream().get_stream_manifest()`
2. Segments are written to `<name>.raw.part` (3 attempts per URL, connect timeout 15 s, read timeout 30 s, 10 minutes per track)
3. FFmpeg copies the audio into `<name>.out.part` and adds tags
4. The file is renamed to `.flac` or `.m4a`

- Existing files are skipped; an `.m4a` is replaced when a FLAC is wanted
- Encrypted streams are rejected. Do not add decryption
- Failed tracks do not stop the album; the album is then not marked as downloaded
- A failed album is not queued automatically again for 6 hours (`RETRY_AFTER`); `force_download` ignores this
- The log shows requested and received quality for each track

### Other
- **Rate limiting**: max albums (X) per period (Y hours), also applies to manual downloads; kept in memory
- **Kill switch**: stops downloads, also in the middle of a track (`DownloadStopped`)
- Cover art is saved as `cover.jpg`, not embedded

### File Organization
- Folder variables: `{album_artist}`, `{album_title}`, `{album_year}`, `{album_id}`
- Track variables: `{album_track_num}`, `{track_num}`, `{track_title}`, `{artist_name}`, `{track_volume_num}`, `{track_id}`
- Each path component is sanitised

### SMB/NAS Support
- Downloads locally first, then uploads to `.staging/`, then moves to the final location
- On upload failure local files are kept and the album is not marked as downloaded

### Resilience & Recovery
- **Startup cleanup**: removes only `*.part` files locally and clears the SMB `.staging/` folder
- Never delete the whole download folder automatically; it may contain the user's own music

| Failure Scenario | Behavior |
|------------------|----------|
| HA restart mid-download | `.part` files removed, finished tracks kept |
| HA restart mid-upload | Staging folder cleared |
| Tidal fails mid-download | Finished tracks kept; retry after 6 h (auto) or manually |
| NAS offline during upload | Local files kept; retried on next sync (auto) or manually |

## Services
| Service | Description |
|---------|-------------|
| `tidal_downloader.sync_now` | Refresh favourites |
| `tidal_downloader.force_download` | Download an album by ID or link |
| `tidal_downloader.clear_history` | Reset download history |
| `tidal_downloader.clear_queue` | Clear pending downloads |
| `tidal_downloader.clear_local_files` | Delete all files in local download folder |
| `tidal_downloader.fix_permissions` | Set open permissions on all downloaded files |

## Entities
- **Sensors**: Sync Status, Download Queue, Downloaded Albums, Last Sync, Current Download, Current Track, Audio Quality, Rate Limit Remaining, FFmpeg Status
- **Switches**: Download Enabled, Auto Download
- **Select**: Favorite Album
- **Buttons**: Sync Now, Download Selected Album, Clear Download History, Clear Download Queue, Clear Local Files, Fix File Permissions

## Configuration Options
| Option | Default |
|--------|---------|
| Download Path | `/config/media/tidal` |
| Audio Quality | Lossless |
| Polling Interval (minutes) | 5 |
| Rate Limit Albums | 5 |
| Rate Limit Hours | 24 |
| Folder Template | `{album_artist}/{album_title}` |
| File Template | `{track_volume_num}-{album_track_num} - {track_title}` |
| Extract FLAC | true |
| Download Cover | true |
| SMB Enabled | false |
| SMB Delete After Upload | false |

Other SMB options: server, share, username, password, path.

## Development Notes
- All blocking I/O must use `hass.async_add_executor_job()`
- Start the queue with `hass.async_create_background_task()` so it does not block startup
- Downloaded album IDs and switch states are stored in `.storage/`
- OAuth tokens are stored in config entry data (plain JSON in `.storage/`, not encrypted)
- Never log stream URLs, redirect URLs or tokens
- Action names and descriptions live in translations under `services`; `services.yaml` holds only fields and selectors
- Entity names use `translation_key`; add every new key to `strings.json`, `en.json` and `pl.json`
- Placeholders must be identical in all languages
- Counter sensors have no unit, because Polish plural forms cannot be expressed as a fixed unit
- Sensor state values are raw English strings

### SMB Staging Implementation
- `_smb_upload_directory_to_staging()` - uploads to `.staging/{album_folder}/`
- `_smb_move_from_staging()` - moves to final location
- `_smb_delete_staging_folder()` - cleanup on failure
- `cleanup_smb_staging()` - clears entire staging folder (startup cleanup)

### Initialization Order
1. Coordinator created
2. `coordinator.async_initialize()` - loads storage, removes `.part` files, connects to Tidal
3. Download manager created
4. `coordinator.set_download_manager()` called
5. `coordinator.async_cleanup_smb_staging()` - cleans SMB staging (requires download_manager)
6. First sync runs
