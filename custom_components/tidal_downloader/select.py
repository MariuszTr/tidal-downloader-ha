"""Select platform: pick a favourite album to download."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

# First entry of the list; its visible text comes from the translations
PLACEHOLDER = "choose_album"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the favourite album list."""
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([TidalFavoriteAlbumSelect(coordinator, entry)])


def _label(album) -> str:
    artist = album.artist.name if album.artist else "Unknown Artist"
    suffix = f" [{album.id}]"
    return f"{artist} - {album.name}"[: 250 - len(suffix)] + suffix


class TidalFavoriteAlbumSelect(CoordinatorEntity, SelectEntity):
    """List of favourite albums."""

    _attr_has_entity_name = True
    _attr_translation_key = "favorite_album"
    _attr_icon = "mdi:album"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        """Initialize the list."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_favorite_album"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    def _albums(self) -> dict[str, int]:
        albums = {_label(album): album.id for album in self.coordinator.favorites}
        return dict(sorted(albums.items(), key=lambda item: item[0].casefold()))

    @property
    def options(self) -> list[str]:
        """Return the album names."""
        return [PLACEHOLDER, *self._albums()]

    @property
    def current_option(self) -> str:
        """Return the picked album."""
        selected = self.coordinator.selected_album_id
        return next(
            (name for name, album_id in self._albums().items() if album_id == selected),
            PLACEHOLDER,
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Forget the choice if the album is no longer a favourite."""
        if self.coordinator.selected_album_id not in self._albums().values():
            self.coordinator.selected_album_id = None
        super()._handle_coordinator_update()

    async def async_select_option(self, option: str) -> None:
        """Remember the picked album (nothing is downloaded yet)."""
        self.coordinator.selected_album_id = self._albums().get(option)
        self.async_write_ha_state()
