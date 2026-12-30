"""Download manager for Tidal albums."""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Callable, Awaitable, TYPE_CHECKING

import requests
import tidalapi

from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    from .coordinator import TidalDownloaderCoordinator

from .const import (
    CONF_DOWNLOAD_PATH,
    CONF_AUDIO_QUALITY,
    CONF_FOLDER_TEMPLATE,
    CONF_FILE_TEMPLATE,
    CONF_EXTRACT_FLAC,
    CONF_DOWNLOAD_COVER,
    CONF_RATE_LIMIT_ALBUMS,
    CONF_RATE_LIMIT_HOURS,
    CONF_SMB_ENABLED,
    CONF_SMB_SERVER,
    CONF_SMB_SHARE,
    CONF_SMB_USERNAME,
    CONF_SMB_PASSWORD,
    CONF_SMB_PATH,
    CONF_SMB_DELETE_AFTER_UPLOAD,
    DEFAULT_DOWNLOAD_PATH,
    DEFAULT_FOLDER_TEMPLATE,
    DEFAULT_FILE_TEMPLATE,
    DEFAULT_RATE_LIMIT_ALBUMS,
    DEFAULT_RATE_LIMIT_HOURS,
    AudioQuality,
)

_LOGGER = logging.getLogger(__name__)


FFMPEG_PATHS = ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/config/bin/ffmpeg"]


def check_ffmpeg_available() -> tuple[bool, str | None]:
    """Check if FFmpeg is available. Returns (available, path)."""
    import shutil
    import os

    # Check common paths
    for path in FFMPEG_PATHS:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return True, path

    # Check if in PATH
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        return True, ffmpeg_path

    return False, None


def test_ffmpeg_execution() -> tuple[bool, str]:
    """Test FFmpeg by actually executing it. Returns (success, output/error)."""
    import subprocess

    available, ffmpeg_path = check_ffmpeg_available()
    if not available:
        return False, "FFmpeg not found in any known location"

    try:
        result = subprocess.run(
            [ffmpeg_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            # Get first line of version info
            version_line = result.stdout.split('\n')[0] if result.stdout else "No version output"
            _LOGGER.warning("FFmpeg test SUCCESS: %s", version_line)
            return True, version_line
        else:
            error = result.stderr or "Unknown error"
            _LOGGER.error("FFmpeg test FAILED (exit code %d): %s", result.returncode, error)
            return False, f"Exit code {result.returncode}: {error}"
    except subprocess.TimeoutExpired:
        _LOGGER.error("FFmpeg test FAILED: Timeout after 10 seconds")
        return False, "Timeout after 10 seconds"
    except Exception as e:
        _LOGGER.error("FFmpeg test FAILED: %s", str(e))
        return False, str(e)


class DownloadStopped(Exception):
    """Downloads were disabled while an album was in progress."""


RETRY_AFTER = timedelta(hours=6)
TRACK_TIMEOUT = 600  # seconds for downloading one track


def _safe_name(value: Any) -> str:
    """Make a string usable as a single file or folder name."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(value)).strip(" .")
    return name[:150] or "_"


def _fill(template: str, values: dict[str, Any]) -> str:
    """Fill a path template, sanitising each path component."""
    parts = []
    for part in template.split("/"):
        if not part:
            continue
        for key, value in values.items():
            part = part.replace("{" + key + "}", str(value))
        parts.append(_safe_name(part))
    return "/".join(parts)


@dataclass
class DownloadTask:
    """Represents a pending album download."""

    album: tidalapi.Album
    queued_at: datetime = field(default_factory=datetime.now)
    status: str = "pending"  # pending, downloading, completed, failed
    error: str | None = None
    progress: int = 0  # Track count progress


class DownloadManager:
    """Manages download queue and execution."""

    def __init__(
        self,
        hass: HomeAssistant,
        session: tidalapi.Session,
        options: dict[str, Any],
        coordinator: TidalDownloaderCoordinator | None = None,
        on_download_complete: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        """Initialize download manager."""
        self.hass = hass
        self._session = session
        self._options = options
        self._coordinator = coordinator
        self._on_download_complete = on_download_complete

        # Download queue
        self._queue: deque[DownloadTask] = deque()
        self._current_task: DownloadTask | None = None
        self._is_processing = False
        self._download_lock = asyncio.Lock()

        # Rate limiting - track timestamps of completed downloads
        self._download_timestamps: list[datetime] = []

        # Track being downloaded: title plus position within the album
        self.current_track: str | None = None
        self.current_track_number: int | None = None
        self.total_tracks: int | None = None

        # Quality of the stream being downloaded
        self.audio_quality: str | None = None
        self.audio_quality_details: dict[str, Any] = {}

        # Called after every change of queue or download state
        self.on_change: Callable[[], None] | None = None

        # Albums that failed recently (album_id -> time of failure)
        self._failed: dict[int, datetime] = {}

        # Kill switch - initialize from coordinator if available
        self._downloads_enabled = coordinator.downloads_enabled if coordinator else True

    def update_session(self, session: tidalapi.Session) -> None:
        """Update the Tidal session reference."""
        self._session = session

    def update_options(self, options: dict[str, Any]) -> None:
        """Update options."""
        self._options = options

    def _get_rate_limit_albums(self) -> int:
        """Get the max albums per period setting."""
        return self._options.get(CONF_RATE_LIMIT_ALBUMS, DEFAULT_RATE_LIMIT_ALBUMS)

    def _get_rate_limit_hours(self) -> int:
        """Get the rate limit period in hours."""
        return self._options.get(CONF_RATE_LIMIT_HOURS, DEFAULT_RATE_LIMIT_HOURS)

    def _clean_old_timestamps(self) -> None:
        """Remove timestamps older than the rate limit period."""
        cutoff = datetime.now() - timedelta(hours=self._get_rate_limit_hours())
        self._download_timestamps = [
            ts for ts in self._download_timestamps if ts > cutoff
        ]

    def _can_download(self) -> bool:
        """Check if we can download based on rate limit."""
        self._clean_old_timestamps()
        return len(self._download_timestamps) < self._get_rate_limit_albums()

    def _get_rate_limit_remaining(self) -> int:
        """Get the number of downloads remaining in the current period."""
        self._clean_old_timestamps()
        return max(0, self._get_rate_limit_albums() - len(self._download_timestamps))

    def _get_rate_limit_reset_time(self) -> datetime | None:
        """Get when the rate limit will reset (oldest timestamp + period)."""
        self._clean_old_timestamps()
        if not self._download_timestamps:
            return None
        # The rate limit resets when the oldest download falls outside the window
        oldest = min(self._download_timestamps)
        return oldest + timedelta(hours=self._get_rate_limit_hours())

    def _record_download(self) -> None:
        """Record a download timestamp for rate limiting."""
        self._download_timestamps.append(datetime.now())

    def _changed(self) -> None:
        """Tell the entities to re-read the current state."""
        if self.on_change:
            self.on_change()

    def _set_track(self, name: str | None, number=None, total=None) -> None:
        """Store the current track; safe to call from the download thread."""
        self.current_track = name
        self.current_track_number = number
        self.total_tracks = total
        if self.on_change:
            self.hass.loop.call_soon_threadsafe(self._changed)

    def _set_quality(self, track, stream, codec: str) -> None:
        """Store what Tidal actually sent; safe to call from the download thread."""
        tidal_quality = str(stream.audio_quality)
        if tidal_quality in (AudioQuality.LOW.value, AudioQuality.HIGH.value):
            # Bit depth says nothing about lossy audio, so show the bitrate
            bitrate = 96 if tidal_quality == AudioQuality.LOW.value else 320
            text = f"AAC {bitrate} kbps"
        else:
            text = f"{stream.bit_depth}bit/{stream.sample_rate / 1000:g}kHz"
        self.audio_quality = text
        self.audio_quality_details = {
            "track": track.name,
            "codec": codec,
            "tidal_quality": tidal_quality,
            "bit_depth": stream.bit_depth,
            "sample_rate": stream.sample_rate,
        }
        if self.on_change:
            self.hass.loop.call_soon_threadsafe(self._changed)

    async def queue_download(self, album: tidalapi.Album) -> None:
        """Add an album to the download queue."""
        task = DownloadTask(album=album)
        self._queue.append(task)
        self._changed()

        artist_name = "Unknown Artist"
        try:
            if album.artist:
                artist_name = album.artist.name
        except Exception:
            pass

        _LOGGER.warning(
            "Queued album: %s - %s (queue size: %d, is_processing: %s)",
            artist_name,
            album.name,
            len(self._queue),
            self._is_processing,
        )

        # Start processing if not already running
        if not self._is_processing:
            _LOGGER.warning("Creating queue processing task")
            self.hass.async_create_background_task(
                self._process_queue(), "tidal_downloader_queue"
            )

    async def _process_queue(self) -> None:
        """Process download queue."""
        _LOGGER.warning("_process_queue called, attempting to acquire lock")
        async with self._download_lock:
            if self._is_processing:
                _LOGGER.warning("Already processing, exiting")
                return
            self._is_processing = True
            _LOGGER.warning("Lock acquired, starting processing")

        try:
            # Check kill switch before starting
            if not self._downloads_enabled:
                _LOGGER.warning("Downloads DISABLED - not starting queue processing")
                return

            _LOGGER.warning("Starting download queue processing, %d albums in queue", len(self._queue))

            while self._queue:
                # Check kill switch before each download
                if not self._downloads_enabled:
                    _LOGGER.warning(
                        "Downloads DISABLED - stopping queue processing. %d albums remain queued.",
                        len(self._queue),
                    )
                    break

                # Check rate limit before processing
                if not self._can_download():
                    reset_time = self._get_rate_limit_reset_time()
                    _LOGGER.warning(
                        "Rate limit reached (%d albums in %d hours). "
                        "Next download available at %s. %d albums queued.",
                        self._get_rate_limit_albums(),
                        self._get_rate_limit_hours(),
                        reset_time.isoformat() if reset_time else "unknown",
                        len(self._queue),
                    )
                    # Stop processing - will resume on next sync via resume_queue()
                    break

                task = self._queue.popleft()
                self._current_task = task
                task.status = "downloading"
                self._changed()

                artist_name = "Unknown Artist"
                try:
                    if task.album.artist:
                        artist_name = task.album.artist.name
                except Exception:
                    pass

                # Calculate paths before download (needed for both success and failure cleanup)
                album_folder = self._album_folder(task.album)
                local_album_path = f"{self._options.get(CONF_DOWNLOAD_PATH, DEFAULT_DOWNLOAD_PATH)}/{album_folder}"

                _LOGGER.warning(
                    "Starting download: %s - %s (album_id: %s) to %s",
                    artist_name,
                    task.album.name,
                    task.album.id,
                    local_album_path,
                )

                try:
                    await self._download_album(task)

                    _LOGGER.warning(
                        "Post-download processing: local_album_path=%s, album_folder=%s",
                        local_album_path,
                        album_folder,
                    )

                    # Set open permissions on downloaded files
                    await self.hass.async_add_executor_job(
                        self._set_open_permissions, local_album_path
                    )

                    # Upload to SMB if enabled
                    _LOGGER.warning("Checking SMB upload... calling _is_smb_enabled()")
                    smb_success = True  # Default to True if SMB not enabled
                    if self._is_smb_enabled():
                        _LOGGER.warning("SMB is enabled, calling _upload_to_smb")
                        smb_success = await self._upload_to_smb(local_album_path, album_folder)

                        if smb_success:
                            # Delete local files after successful SMB upload if option enabled
                            if self._options.get(CONF_SMB_DELETE_AFTER_UPLOAD, False):
                                _LOGGER.warning("SMB upload successful, deleting local files: %s", local_album_path)
                                await self.hass.async_add_executor_job(
                                    self._delete_local_album, local_album_path
                                )
                        else:
                            # SMB upload failed - keep local files for retry on next sync
                            # Do NOT mark as downloaded, do NOT count against rate limit
                            _LOGGER.warning(
                                "SMB upload FAILED for %s - %s. Keeping local files for retry on next sync.",
                                artist_name,
                                task.album.name,
                            )
                            task.status = "smb_failed"
                            task.error = "SMB upload failed - will retry on next sync"
                            # Skip marking as downloaded - will re-attempt on next sync
                            self._current_task = None
                            continue
                    else:
                        _LOGGER.warning("SMB upload NOT enabled, skipping")

                    # Only mark as complete if SMB succeeded (or wasn't needed)
                    task.status = "completed"

                    # Record download for rate limiting
                    self._record_download()

                    # Notify coordinator (marks as downloaded)
                    if self._on_download_complete:
                        await self._on_download_complete(task.album.id)

                    _LOGGER.warning(
                        "Downloaded album: %s - %s (Rate limit: %d/%d remaining)",
                        artist_name,
                        task.album.name,
                        self._get_rate_limit_remaining(),
                        self._get_rate_limit_albums(),
                    )

                except Exception as e:
                    task.status = "failed"
                    task.error = str(e)
                    _LOGGER.error(
                        "Failed to download %s - %s: %s",
                        artist_name,
                        task.album.name,
                        e,
                    )

                self._current_task = None
                self._changed()

        finally:
            self._is_processing = False
            self._changed()
            _LOGGER.warning("Download queue processing finished")

            # Clean up empty folders if delete after SMB upload is enabled
            if self._options.get(CONF_SMB_DELETE_AFTER_UPLOAD, False):
                download_path = self._options.get(CONF_DOWNLOAD_PATH, DEFAULT_DOWNLOAD_PATH)
                _LOGGER.warning("Cleaning up empty folders in: %s", download_path)
                await self.hass.async_add_executor_job(
                    self._cleanup_empty_folders, download_path
                )

    def _album_folder(self, album: tidalapi.Album) -> str:
        """Return the album folder, relative to the download path."""
        return _fill(
            self._options.get(CONF_FOLDER_TEMPLATE, DEFAULT_FOLDER_TEMPLATE),
            {
                "album_artist": album.artist.name if album.artist else "Unknown Artist",
                "album_title": album.name,
                "album_year": album.year or "",
                "album_id": album.id,
            },
        )

    async def _download_album(self, task: DownloadTask) -> None:
        """Download a single album using tidalapi."""
        try:
            await self.hass.async_add_executor_job(self._download_album_sync, task)
        except DownloadStopped:
            raise
        except Exception:
            self._failed[task.album.id] = datetime.now()
            raise
        finally:
            self.audio_quality = None
            self.audio_quality_details = {}
            self._set_track(None)
        self._failed.pop(task.album.id, None)

    def _download_album_sync(self, task: DownloadTask) -> None:
        """Download all tracks of an album (blocking)."""
        album = task.album
        base = self._options.get(CONF_DOWNLOAD_PATH, DEFAULT_DOWNLOAD_PATH)
        folder = Path(base) / self._album_folder(album)
        folder.mkdir(parents=True, exist_ok=True)

        saved = 0
        errors: list[str] = []
        tracks = album.tracks()
        for number, track in enumerate(tracks, 1):
            if not self._downloads_enabled:
                raise DownloadStopped("Downloads disabled")
            if not getattr(track, "available", True):
                _LOGGER.warning("Track not available, skipping: %s", track.name)
                continue
            artist = track.artist.name if track.artist else "Unknown Artist"
            self._set_track(f"{artist} - {track.name}"[:255], number, len(tracks))
            try:
                self._download_track(album, track, folder)
                saved += 1
                task.progress = saved
            except DownloadStopped:
                raise
            except Exception as err:  # keep going with the other tracks
                _LOGGER.error("Track %s failed: %s", track.name, err)
                errors.append(f"{track.name}: {err}")

        if errors or not saved:
            raise RuntimeError(
                f"{len(errors)} track(s) failed, {saved} saved. "
                f"{errors[0] if errors else 'No available tracks'}"
            )

        if self._options.get(CONF_DOWNLOAD_COVER, True):
            try:
                response = requests.get(album.image(1280), timeout=30)
                response.raise_for_status()
                (folder / "cover.jpg").write_bytes(response.content)
            except Exception as err:
                _LOGGER.warning("Could not save cover: %s", err)

    def _download_track(self, album, track, folder: Path) -> None:
        """Download, remux and tag one track (blocking)."""
        artist = track.artist.name if track.artist else "Unknown Artist"
        stem = _fill(
            self._options.get(CONF_FILE_TEMPLATE, DEFAULT_FILE_TEMPLATE).replace("/", "_"),
            {
                "track_volume_num": track.volume_num,
                "album_track_num": f"{track.track_num:02d}",
                "track_num": f"{track.track_num:02d}",
                "track_title": track.name,
                "artist_name": artist,
                "track_id": track.id,
            },
        )
        extract = self._options.get(CONF_EXTRACT_FLAC, True)
        found, ffmpeg = check_ffmpeg_available()
        quality = self._options.get(CONF_AUDIO_QUALITY, AudioQuality.LOSSLESS.value)
        lossless = quality in (AudioQuality.LOSSLESS.value, AudioQuality.HI_RES.value)
        old_m4a = folder / f"{stem}.m4a"
        # An .m4a left from a lossy download is replaced when FLAC is wanted
        if (folder / f"{stem}.flac").exists() or (
            old_m4a.exists() and not (lossless and extract and found)
        ):
            return

        stream = track.get_stream()
        manifest = stream.get_stream_manifest()
        _LOGGER.warning(
            "Stream for %s: asked %s, got %s (%s, %s bit, %s Hz)",
            track.name, quality, stream.audio_quality, manifest.codecs,
            stream.bit_depth, stream.sample_rate,
        )
        self._set_quality(track, stream, str(manifest.codecs))
        if manifest.is_encrypted:
            raise RuntimeError("Tidal returned an encrypted stream - not supported")

        raw = folder / f"{stem}.raw.part"
        out = folder / f"{stem}.out.part"
        try:
            _LOGGER.warning("Downloading %s. %s", track.track_num, track.name)
            self._fetch(manifest.get_urls(), raw, track.name)

            native_flac = manifest.file_extension == ".flac"
            is_flac = native_flac or "FLAC" in str(manifest.codecs).upper()
            ext = ".flac" if native_flac or (is_flac and extract and found) else ".m4a"

            if not found:
                raw.replace(folder / f"{stem}{ext}")
                return

            tags = {
                "title": track.name,
                "artist": artist,
                "album": album.name,
                "album_artist": album.artist.name if album.artist else artist,
                "track": track.track_num,
                "disc": track.volume_num,
                "date": album.year or "",
            }
            command = [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(raw),
                       "-map", "0:a", "-c", "copy"]
            for key, value in tags.items():
                command += ["-metadata", f"{key}={value}"]
            command += ["-f", "flac" if ext == ".flac" else "mp4", str(out)]
            result = subprocess.run(
                command, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=300,
            )
            if result.returncode:
                raise RuntimeError(f"ffmpeg: {result.stderr.strip()[-300:]}")
            out.replace(folder / f"{stem}{ext}")
            _LOGGER.warning(
                "Saved %s: %.1f MB, %s s", track.name,
                (folder / f"{stem}{ext}").stat().st_size / 1e6,
                getattr(track, "duration", "?"),
            )
            if ext == ".flac":
                old_m4a.unlink(missing_ok=True)
        finally:
            raw.unlink(missing_ok=True)
            out.unlink(missing_ok=True)

    def _fetch(self, urls: list[str], target: Path, name: str) -> None:
        """Download all segments into target, retrying stalled requests."""
        deadline = time.monotonic() + TRACK_TIMEOUT
        with target.open("wb") as handle:
            for url in urls:
                start = handle.tell()
                for attempt in range(1, 4):
                    try:
                        with requests.get(url, stream=True, timeout=(15, 30)) as response:
                            response.raise_for_status()
                            for chunk in response.iter_content(1 << 14):
                                if not self._downloads_enabled:
                                    raise DownloadStopped("Downloads disabled")
                                if time.monotonic() > deadline:
                                    raise TimeoutError("Track download took too long")
                                handle.write(chunk)
                        break
                    except requests.RequestException as err:
                        # The exception text holds a signed URL, so log the type only
                        _LOGGER.warning(
                            "%s: attempt %d/3 failed (%s)", name, attempt, type(err).__name__
                        )
                        if attempt == 3:
                            raise RuntimeError(
                                f"Download failed: {type(err).__name__}"
                            ) from None
                        handle.seek(start)
                        handle.truncate()
                        time.sleep(5 * attempt)

    async def resume_queue(self) -> None:
        """Resume processing the queue if items are waiting and not already processing.

        This should be called after each sync to ensure queued items (e.g., from
        rate limiting) get processed once the rate limit resets.
        """
        if self._queue and not self._is_processing:
            _LOGGER.warning(
                "Resuming queue processing: %d albums waiting", len(self._queue)
            )
            self.hass.async_create_background_task(
                self._process_queue(), "tidal_downloader_queue"
            )

    async def force_download(self, album_id: int) -> None:
        """Force download a specific album (even if already downloaded)."""
        waiting = {task.album.id for task in self._queue}
        if self._current_task:
            waiting.add(self._current_task.album.id)
        if album_id in waiting:
            await self.resume_queue()
            return

        # Get album info from Tidal
        album = await self.hass.async_add_executor_job(self._session.album, album_id)

        if album:
            await self.queue_download(album)
        else:
            raise ValueError(f"Album {album_id} not found")

    @property
    def queue_size(self) -> int:
        """Return number of items in queue."""
        return len(self._queue)

    @property
    def queued_album_ids(self) -> set[int]:
        """Return set of album IDs currently in queue (including current download)."""
        ids = {task.album.id for task in self._queue}
        # Do not let every sync retry an album that has just failed
        ids |= {
            album_id for album_id, when in self._failed.items()
            if datetime.now() - when < RETRY_AFTER
        }
        if self._current_task:
            ids.add(self._current_task.album.id)
        return ids

    def clear_queue(self) -> int:
        """Clear the download queue. Returns number of items cleared."""
        count = len(self._queue)
        self._queue.clear()
        self._changed()
        _LOGGER.warning("Download queue cleared (%d items removed)", count)
        return count

    @property
    def current_download(self) -> str | None:
        """Return currently downloading album name."""
        if self._current_task:
            album = self._current_task.album
            artist_name = "Unknown Artist"
            try:
                if album.artist:
                    artist_name = album.artist.name
            except Exception:
                pass
            return f"{artist_name} - {album.name}"
        return None

    @property
    def is_downloading(self) -> bool:
        """Return whether downloads are in progress."""
        return self._is_processing

    @property
    def rate_limit_remaining(self) -> int:
        """Return remaining downloads, counting the album being downloaded."""
        remaining = self._get_rate_limit_remaining()
        # Show the slot as taken at once; it comes back if the download fails
        if self._current_task:
            remaining -= 1
        return max(remaining, 0)

    @property
    def rate_limit_reset_time(self) -> datetime | None:
        """Return when the rate limit will reset."""
        return self._get_rate_limit_reset_time()

    @property
    def is_rate_limited(self) -> bool:
        """Return whether rate limit has been reached."""
        return not self._can_download()

    @property
    def ffmpeg_available(self) -> bool:
        """Return whether FFmpeg is available for FLAC extraction."""
        available, _ = check_ffmpeg_available()
        return available

    @property
    def ffmpeg_path(self) -> str | None:
        """Return the path to FFmpeg if available."""
        _, path = check_ffmpeg_available()
        return path

    _ffmpeg_test_cache: tuple[bool, str] | None = None

    @property
    def ffmpeg_test_result(self) -> tuple[bool, str]:
        """Test FFmpeg execution and return cached (success, message)."""
        if DownloadManager._ffmpeg_test_cache is None:
            DownloadManager._ffmpeg_test_cache = test_ffmpeg_execution()
        return DownloadManager._ffmpeg_test_cache

    @property
    def downloads_enabled(self) -> bool:
        """Return whether downloads are enabled (kill switch)."""
        return self._downloads_enabled

    @downloads_enabled.setter
    def downloads_enabled(self, value: bool) -> None:
        """Set whether downloads are enabled (local state only, use async_set_downloads_enabled for persistence)."""
        self._downloads_enabled = value
        if not value:
            _LOGGER.warning("Downloads DISABLED via kill switch")
        else:
            _LOGGER.warning("Downloads ENABLED")

    async def async_set_downloads_enabled(self, value: bool) -> None:
        """Set whether downloads are enabled and persist to storage."""
        self._downloads_enabled = value
        if self._coordinator:
            await self._coordinator.set_downloads_enabled(value)
        if not value:
            _LOGGER.warning("Downloads DISABLED via kill switch (persisted)")
        else:
            _LOGGER.warning("Downloads ENABLED (persisted)")

    def get_queue_status(self) -> list[dict[str, Any]]:
        """Return status of all queued items."""
        items = []

        if self._current_task:
            album = self._current_task.album
            artist_name = "Unknown Artist"
            try:
                if album.artist:
                    artist_name = album.artist.name
            except Exception:
                pass

            items.append(
                {
                    "album_id": album.id,
                    "name": f"{artist_name} - {album.name}",
                    "status": self._current_task.status,
                    "queued_at": self._current_task.queued_at.isoformat(),
                }
            )

        for task in self._queue:
            album = task.album
            artist_name = "Unknown Artist"
            try:
                if album.artist:
                    artist_name = album.artist.name
            except Exception:
                pass

            items.append(
                {
                    "album_id": album.id,
                    "name": f"{artist_name} - {album.name}",
                    "status": task.status,
                    "queued_at": task.queued_at.isoformat(),
                }
            )

        return items

    def _is_smb_enabled(self) -> bool:
        """Check if SMB upload is enabled."""
        enabled = self._options.get(CONF_SMB_ENABLED, False)
        _LOGGER.warning("SMB enabled check: %s (from options: %s)", enabled, CONF_SMB_ENABLED in self._options)
        return enabled

    def _get_smb_config(self) -> dict[str, str]:
        """Get SMB configuration."""
        return {
            "server": self._options.get(CONF_SMB_SERVER, ""),
            "share": self._options.get(CONF_SMB_SHARE, ""),
            "username": self._options.get(CONF_SMB_USERNAME, ""),
            "password": self._options.get(CONF_SMB_PASSWORD, ""),
            "path": self._options.get(CONF_SMB_PATH, ""),
        }

    async def _upload_to_smb(self, local_path: str, album_folder: str) -> bool:
        """Upload downloaded album to SMB share using staging folder. Returns True if successful.

        Upload flow:
        1. Upload to .staging/{album_folder}/ on SMB
        2. When complete, move from .staging/{album_folder} to {album_folder}
        3. If any step fails, return False (local files kept for retry)
        """
        import os

        _LOGGER.warning("_upload_to_smb called with local_path=%s, album_folder=%s", local_path, album_folder)

        if not self._is_smb_enabled():
            _LOGGER.warning("SMB upload skipped - not enabled")
            return False

        smb_config = self._get_smb_config()
        _LOGGER.warning(
            "SMB config: server=%s, share=%s, path=%s, username=%s",
            smb_config["server"],
            smb_config["share"],
            smb_config["path"],
            smb_config["username"],
        )

        if not smb_config["server"] or not smb_config["share"]:
            _LOGGER.warning("SMB enabled but server/share not configured")
            return False

        # Check if local path exists and has files
        if not os.path.exists(local_path):
            _LOGGER.error("SMB upload failed - local path does not exist: %s", local_path)
            return False

        local_files = []
        for root, dirs, files in os.walk(local_path):
            local_files.extend(files)
        _LOGGER.warning("Local path contains %d files to upload: %s", len(local_files), local_files[:5])

        _LOGGER.warning(
            "Starting SMB upload (staging): %s -> //%s/%s/%s/.staging/%s",
            local_path,
            smb_config["server"],
            smb_config["share"],
            smb_config["path"],
            album_folder,
        )

        # Step 1: Upload to staging folder
        staging_success = await self.hass.async_add_executor_job(
            self._smb_upload_directory_to_staging,
            local_path,
            album_folder,
            smb_config,
        )

        if not staging_success:
            _LOGGER.error("SMB staging upload failed - keeping local files for retry")
            return False

        # Step 2: Move from staging to final location
        move_success = await self.hass.async_add_executor_job(
            self._smb_move_from_staging,
            album_folder,
            smb_config,
        )

        if not move_success:
            _LOGGER.error("SMB move from staging failed - will retry on next sync")
            # Try to clean up the staging folder
            await self.hass.async_add_executor_job(
                self._smb_delete_staging_folder,
                album_folder,
                smb_config,
            )
            return False

        _LOGGER.warning("SMB upload complete: %s", album_folder)
        return True

    def _smb_upload_directory_to_staging(
        self, local_path: str, album_folder: str, smb_config: dict[str, str]
    ) -> bool:
        """Upload a directory to SMB staging folder (blocking). Returns True if successful."""
        import os
        from pathlib import Path

        _LOGGER.warning("_smb_upload_directory_to_staging called (blocking) - local_path=%s", local_path)

        try:
            from smbclient import register_session, makedirs, open_file
            _LOGGER.warning("smbclient imported successfully")

            # Register SMB session
            _LOGGER.warning("Registering SMB session to server: %s", smb_config["server"])
            register_session(
                smb_config["server"],
                username=smb_config["username"],
                password=smb_config["password"],
            )
            _LOGGER.warning("SMB session registered successfully")

            # Build remote path to STAGING folder
            base_path = smb_config["path"].strip("/") if smb_config["path"] else ""
            # Convert album_folder from forward slashes to backslashes for SMB path
            album_folder_smb = album_folder.replace("/", "\\")
            if base_path:
                remote_base = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\.staging\\{album_folder_smb}"
            else:
                remote_base = f"\\\\{smb_config['server']}\\{smb_config['share']}\\.staging\\{album_folder_smb}"

            _LOGGER.warning("SMB staging path: %s", remote_base)

            # Walk local directory and upload files
            local_base = Path(local_path)
            files_uploaded = 0
            files_failed = 0

            _LOGGER.warning("Walking local directory: %s", local_path)
            for root, dirs, files in os.walk(local_path):
                _LOGGER.warning("Processing dir: %s (files: %s)", root, files)
                root_path = Path(root)
                relative_path = root_path.relative_to(local_base)

                # Create remote directory in staging
                remote_dir = f"{remote_base}\\{str(relative_path).replace('/', '\\')}"
                _LOGGER.warning("Creating remote staging directory: %s", remote_dir)
                try:
                    makedirs(remote_dir, exist_ok=True)
                    _LOGGER.warning("Remote staging directory created/verified: %s", remote_dir)
                except Exception as e:
                    _LOGGER.warning("Directory creation issue (may already exist): %s - %s", remote_dir, e)

                # Upload files
                for filename in files:
                    local_file = root_path / filename
                    remote_file = f"{remote_dir}\\{filename}"

                    _LOGGER.warning("Uploading file to staging: %s -> %s", local_file, remote_file)
                    try:
                        with open(local_file, "rb") as src:
                            file_data = src.read()
                            _LOGGER.warning("Read %d bytes from local file", len(file_data))
                            with open_file(remote_file, mode="wb") as dst:
                                dst.write(file_data)
                        files_uploaded += 1
                        _LOGGER.warning("Successfully uploaded to staging: %s", remote_file)
                    except Exception as e:
                        files_failed += 1
                        _LOGGER.error("Failed to upload %s to staging: %s", filename, e, exc_info=True)

            _LOGGER.warning("SMB staging upload complete: %d files uploaded, %d failed", files_uploaded, files_failed)
            # Consider success if at least some files uploaded and no failures
            return files_uploaded > 0 and files_failed == 0

        except ImportError:
            _LOGGER.error("smbprotocol not installed - cannot upload to SMB")
            return False
        except Exception as e:
            _LOGGER.error("SMB staging upload failed: %s", e, exc_info=True)
            return False

    def _smb_move_from_staging(
        self, album_folder: str, smb_config: dict[str, str]
    ) -> bool:
        """Move album from staging to final location on SMB (blocking). Returns True if successful."""
        try:
            from smbclient import register_session, rename, makedirs, listdir, stat as smb_stat
            import smbclient
            import stat

            _LOGGER.warning("Moving album from staging to final location: %s", album_folder)

            # Register SMB session
            register_session(
                smb_config["server"],
                username=smb_config["username"],
                password=smb_config["password"],
            )

            base_path = smb_config["path"].strip("/") if smb_config["path"] else ""
            album_folder_smb = album_folder.replace("/", "\\")

            if base_path:
                staging_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\.staging\\{album_folder_smb}"
                final_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\{album_folder_smb}"
                # For nested album folders (artist/album), ensure parent directory exists
                final_parent = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\{album_folder_smb.rsplit(chr(92), 1)[0]}" if "\\" in album_folder_smb else None
            else:
                staging_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\.staging\\{album_folder_smb}"
                final_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{album_folder_smb}"
                final_parent = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{album_folder_smb.rsplit(chr(92), 1)[0]}" if "\\" in album_folder_smb else None

            _LOGGER.warning("Staging path: %s", staging_path)
            _LOGGER.warning("Final path: %s", final_path)

            # Ensure parent directory exists for final location
            if final_parent:
                try:
                    makedirs(final_parent, exist_ok=True)
                    _LOGGER.warning("Created parent directory: %s", final_parent)
                except Exception as e:
                    _LOGGER.warning("Parent directory may already exist: %s - %s", final_parent, e)

            # Rename (move) from staging to final
            try:
                rename(staging_path, final_path)
                _LOGGER.warning("Successfully moved from staging to final: %s", final_path)
                self._smb_remove_empty_staging(staging_path)
                return True
            except Exception as e:
                _LOGGER.error("Failed to move from staging to final: %s", e, exc_info=True)
                return False

        except ImportError:
            _LOGGER.error("smbprotocol not installed - cannot move from staging")
            return False
        except Exception as e:
            _LOGGER.error("SMB move from staging failed: %s", e, exc_info=True)
            return False

    def _smb_remove_empty_staging(self, path: str) -> None:
        """Remove empty folders left in .staging, including .staging itself."""
        from smbclient import rmdir

        marker = "\\.staging"
        root = path[: path.index(marker) + len(marker)]
        current = path.rsplit("\\", 1)[0]
        while len(current) >= len(root):
            try:
                rmdir(current)  # fails on a non-empty folder, which ends the walk
            except Exception as err:
                _LOGGER.debug("Staging folder kept: %s (%s)", current, err)
                return
            current = current.rsplit("\\", 1)[0]

    def _smb_delete_staging_folder(
        self, album_folder: str, smb_config: dict[str, str]
    ) -> bool:
        """Delete a specific album folder from staging (blocking). Returns True if successful."""
        try:
            from smbclient import register_session, rmtree

            _LOGGER.warning("Deleting staging folder for: %s", album_folder)

            register_session(
                smb_config["server"],
                username=smb_config["username"],
                password=smb_config["password"],
            )

            base_path = smb_config["path"].strip("/") if smb_config["path"] else ""
            album_folder_smb = album_folder.replace("/", "\\")

            if base_path:
                staging_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\.staging\\{album_folder_smb}"
            else:
                staging_path = f"\\\\{smb_config['server']}\\{smb_config['share']}\\.staging\\{album_folder_smb}"

            try:
                rmtree(staging_path)
                _LOGGER.warning("Deleted staging folder: %s", staging_path)
                self._smb_remove_empty_staging(staging_path)
                return True
            except Exception as e:
                _LOGGER.warning("Could not delete staging folder (may not exist): %s - %s", staging_path, e)
                return False

        except ImportError:
            _LOGGER.error("smbprotocol not installed")
            return False
        except Exception as e:
            _LOGGER.error("Failed to delete staging folder: %s", e)
            return False

    def cleanup_smb_staging(self) -> int:
        """Clean up entire SMB staging folder (for startup cleanup). Returns count deleted."""
        if not self._is_smb_enabled():
            return 0

        smb_config = self._get_smb_config()
        if not smb_config["server"] or not smb_config["share"]:
            return 0

        try:
            from smbclient import register_session, rmdir, rmtree, listdir

            _LOGGER.warning("Cleaning up SMB staging folder")

            register_session(
                smb_config["server"],
                username=smb_config["username"],
                password=smb_config["password"],
            )

            base_path = smb_config["path"].strip("/") if smb_config["path"] else ""

            if base_path:
                staging_base = f"\\\\{smb_config['server']}\\{smb_config['share']}\\{base_path}\\.staging"
            else:
                staging_base = f"\\\\{smb_config['server']}\\{smb_config['share']}\\.staging"

            # List contents of staging folder and delete each item
            count = 0
            try:
                items = listdir(staging_base)
                for item in items:
                    item_path = f"{staging_base}\\{item}"
                    try:
                        rmtree(item_path)
                        count += 1
                        _LOGGER.warning("Deleted from staging: %s", item_path)
                    except Exception as e:
                        _LOGGER.error("Failed to delete %s from staging: %s", item_path, e)
            except Exception as e:
                # Staging folder may not exist, which is fine
                _LOGGER.debug("Staging folder may not exist: %s - %s", staging_base, e)

            try:
                rmdir(staging_base)
            except Exception as e:
                _LOGGER.debug("Staging folder kept: %s - %s", staging_base, e)

            return count

        except ImportError:
            _LOGGER.error("smbprotocol not installed - cannot clean up staging")
            return 0
        except Exception as e:
            _LOGGER.error("Failed to clean up SMB staging: %s", e)
            return 0

    def _delete_local_album(self, path: str) -> None:
        """Delete local album folder after successful SMB upload (blocking)."""
        import os
        import shutil
        import stat

        try:
            if not os.path.exists(path):
                _LOGGER.warning("Local album path does not exist, nothing to delete: %s", path)
                return

            # First set open permissions to ensure we can delete everything
            for root, dirs, files in os.walk(path):
                for d in dirs:
                    dir_path = os.path.join(root, d)
                    try:
                        os.chmod(dir_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                    except Exception as e:
                        _LOGGER.debug("Could not chmod dir %s: %s", dir_path, e)

                for f in files:
                    file_path = os.path.join(root, f)
                    try:
                        os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                    except Exception as e:
                        _LOGGER.debug("Could not chmod file %s: %s", file_path, e)

            # Now delete the directory
            shutil.rmtree(path)
            _LOGGER.warning("Deleted local album folder: %s", path)

        except Exception as e:
            _LOGGER.error("Failed to delete local album folder %s: %s", path, e)

    def _cleanup_empty_folders(self, path: str) -> int:
        """Remove empty folders recursively from bottom up (blocking). Returns count removed."""
        import os

        removed_count = 0
        try:
            if not os.path.exists(path):
                return 0

            # Walk bottom-up so we can remove empty child dirs before checking parent
            for root, dirs, files in os.walk(path, topdown=False):
                # Don't delete the root download path itself
                if root == path:
                    continue

                # Check if directory is empty (no files and no subdirs)
                try:
                    if not os.listdir(root):
                        os.rmdir(root)
                        removed_count += 1
                        _LOGGER.debug("Removed empty folder: %s", root)
                except Exception as e:
                    _LOGGER.debug("Could not remove folder %s: %s", root, e)

            if removed_count > 0:
                _LOGGER.warning("Cleaned up %d empty folders", removed_count)

        except Exception as e:
            _LOGGER.error("Failed to cleanup empty folders: %s", e)

        return removed_count

    def _set_open_permissions(self, path: str) -> None:
        """Set open permissions (777) on all files and directories recursively."""
        import os
        import stat

        try:
            # Set permissions: rwxrwxrwx (777) for dirs, rw-rw-rw- (666) for files
            for root, dirs, files in os.walk(path):
                # Set directory permissions to 777
                try:
                    os.chmod(root, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                except Exception as e:
                    _LOGGER.debug("Could not chmod dir %s: %s", root, e)

                # Set file permissions to 666
                for filename in files:
                    filepath = os.path.join(root, filename)
                    try:
                        os.chmod(filepath, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                    except Exception as e:
                        _LOGGER.debug("Could not chmod file %s: %s", filepath, e)

            _LOGGER.debug("Set open permissions on: %s", path)
        except Exception as e:
            _LOGGER.error("Failed to set permissions on %s: %s", path, e)

    async def fix_permissions(self) -> int:
        """Fix permissions on all files in download directory. Returns count of files fixed."""
        download_path = self._options.get(CONF_DOWNLOAD_PATH, DEFAULT_DOWNLOAD_PATH)
        _LOGGER.warning("Fixing permissions on: %s", download_path)

        count = await self.hass.async_add_executor_job(
            self._fix_all_permissions, download_path
        )
        _LOGGER.warning("Fixed permissions on %d files/directories", count)
        return count

    def _fix_all_permissions(self, path: str) -> int:
        """Fix permissions on all files (blocking). Returns count."""
        import os
        import stat

        count = 0
        try:
            for root, dirs, files in os.walk(path):
                # Fix directory permissions
                try:
                    os.chmod(root, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                    count += 1
                except Exception as e:
                    _LOGGER.debug("Could not chmod dir %s: %s", root, e)

                # Fix file permissions
                for filename in files:
                    filepath = os.path.join(root, filename)
                    try:
                        os.chmod(filepath, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                        count += 1
                    except Exception as e:
                        _LOGGER.debug("Could not chmod file %s: %s", filepath, e)
        except Exception as e:
            _LOGGER.error("Failed to fix permissions: %s", e)

        return count

    async def clear_local_files(self) -> int:
        """Delete all files in the local download directory. Returns count of items deleted."""
        download_path = self._options.get(CONF_DOWNLOAD_PATH, DEFAULT_DOWNLOAD_PATH)
        _LOGGER.warning("Clearing all files in local download folder: %s", download_path)

        count = await self.hass.async_add_executor_job(
            self._clear_directory_contents, download_path
        )
        _LOGGER.warning("Deleted %d files/directories from local folder", count)
        return count

    def _clear_directory_contents(self, path: str) -> int:
        """Delete all contents of a directory (blocking). Returns count of items deleted."""
        import os
        import shutil
        import stat

        count = 0
        try:
            if not os.path.exists(path):
                _LOGGER.warning("Download path does not exist: %s", path)
                return 0

            # First pass: set open permissions on everything recursively
            for root, dirs, files in os.walk(path):
                # Set directory permissions to 777
                for d in dirs:
                    dir_path = os.path.join(root, d)
                    try:
                        os.chmod(dir_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                    except Exception as e:
                        _LOGGER.debug("Could not chmod dir %s: %s", dir_path, e)

                # Set file permissions to 666
                for f in files:
                    file_path = os.path.join(root, f)
                    try:
                        os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                    except Exception as e:
                        _LOGGER.debug("Could not chmod file %s: %s", file_path, e)

            # Second pass: delete everything
            for item in os.listdir(path):
                item_path = os.path.join(path, item)
                try:
                    if os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                        _LOGGER.debug("Deleted directory: %s", item_path)
                    else:
                        os.remove(item_path)
                        _LOGGER.debug("Deleted file: %s", item_path)
                    count += 1
                except Exception as e:
                    _LOGGER.error("Failed to delete %s: %s", item_path, e)
        except Exception as e:
            _LOGGER.error("Failed to clear directory contents: %s", e)

        return count
