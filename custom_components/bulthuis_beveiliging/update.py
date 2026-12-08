"""Bulthuis-updater: haalt nieuwe versies uit de privé GitHub-repo's en installeert ze.

Twee update-entiteiten:
- Bulthuis Dashboard  → kaarten en bestanden in /config/www/claude (zip uit release van bulthuis-dashboard)
- Bulthuis Beveiliging → deze integratie zelf (zip uit release van bulthuis-beveiliging; daarna herstarten)

Toegang met een GitHub-sleutel die alleen mag lezen (in de opties van de integratie).
Vorige versies blijven staan in /config/.bulthuis/vorige/ zodat je terug kunt.
"""
from __future__ import annotations

from datetime import timedelta
import json
import logging
from pathlib import Path
import shutil
import zipfile

from homeassistant.components import persistent_notification
from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change

from .const import AUTO, DOMAIN, OWNER, TOKEN

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(hours=6)
API = "https://api.github.com/repos"


def _ver(v: str | None) -> tuple:
    try:
        return tuple(int(x) for x in str(v or "0").lstrip("v").split("."))
    except ValueError:
        return (0,)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    """Updaters toevoegen."""
    ents = [DashboardUpdate(hass, entry), IntegrationUpdate(hass, entry)]
    add(ents, update_before_add=True)

    async def _nacht(_now) -> None:
        if not entry.options.get(AUTO):
            return
        for e in ents:
            await e.async_update()
            if e.installed_version and e.latest_version and _ver(e.latest_version) > _ver(e.installed_version):
                try:
                    await e.async_install(None, True)
                except HomeAssistantError as err:
                    _LOGGER.warning("Automatisch bijwerken van %s mislukt: %s", e.name, err)

    entry.async_on_unload(async_track_time_change(hass, _nacht, hour=3, minute=30, second=0))


class _Base(UpdateEntity):
    _attr_has_entity_name = False
    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.BACKUP | UpdateEntityFeature.RELEASE_NOTES | UpdateEntityFeature.PROGRESS
    repo = ""
    asset = ""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._entry = entry
        self._release: dict | None = None
        self._attr_unique_id = f"{DOMAIN}_{self.repo}"
        self._attr_in_progress = False

    @property
    def _token(self) -> str:
        return (self._entry.options.get(TOKEN) or self._entry.data.get(TOKEN) or "").strip()

    def _headers(self, accept: str = "application/vnd.github+json") -> dict:
        h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Bulthuis-updater"}
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
        return h

    def _read_installed(self) -> str:
        raise NotImplementedError

    async def async_update(self) -> None:
        """Geïnstalleerde versie lezen en nieuwste release opvragen."""
        self._attr_installed_version = await self.hass.async_add_executor_job(self._read_installed)
        if not self._token:
            self._attr_latest_version = self.installed_version
            return
        try:
            async with async_get_clientsession(self.hass).get(f"{API}/{OWNER}/{self.repo}/releases/latest", headers=self._headers(), timeout=30) as r:
                if r.status != 200:
                    _LOGGER.warning("GitHub gaf %s voor %s (klopt de sleutel?)", r.status, self.repo)
                    return
                self._release = await r.json()
        except Exception as err:  # noqa: BLE001 - netwerkfout: volgende keer opnieuw
            _LOGGER.debug("Updates zoeken mislukt: %s", err)
            return
        self._attr_latest_version = str(self._release.get("tag_name", "")).lstrip("v") or None
        self._attr_release_url = self._release.get("html_url")
        self._attr_release_summary = (self._release.get("body") or "")[:255] or None

    async def async_release_notes(self) -> str | None:
        return (self._release or {}).get("body") or None

    async def _download(self, dest: Path) -> None:
        """Zip uit de release downloaden (privé: via de API, daarna de doorverwijzing zonder sleutel)."""
        a = next((x for x in (self._release or {}).get("assets", []) if x.get("name") == self.asset), None)
        if not a:
            raise HomeAssistantError(f"In de nieuwste versie van {self.repo} staat geen {self.asset}")
        s = async_get_clientsession(self.hass)
        async with s.get(a["url"], headers=self._headers("application/octet-stream"), allow_redirects=False, timeout=60) as r:
            if r.status in (301, 302, 303, 307, 308):
                url, hdr = r.headers["Location"], {"User-Agent": "Bulthuis-updater"}
            elif r.status == 200:
                url, hdr = a["url"], self._headers("application/octet-stream")
            else:
                raise HomeAssistantError(f"Downloaden mislukt ({r.status})")
        await self.hass.async_add_executor_job(lambda: dest.parent.mkdir(parents=True, exist_ok=True))
        async with s.get(url, headers=hdr, timeout=600) as r:
            if r.status != 200:
                raise HomeAssistantError(f"Downloaden mislukt ({r.status})")
            f = await self.hass.async_add_executor_job(dest.open, "wb")
            try:
                async for chunk in r.content.iter_chunked(1 << 16):
                    await self.hass.async_add_executor_job(f.write, chunk)
            finally:
                await self.hass.async_add_executor_job(f.close)

    async def _backup(self) -> None:
        try:
            await self.hass.services.async_call("backup", "create_automatic", blocking=True)
            return
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("backup.create_automatic lukte niet: %s", err)
        try:
            await self.hass.services.async_call("hassio", "backup_full", {"name": f"Voor update {self.name}"}, blocking=True)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(f"Back-up maken lukte niet: {err}") from err

    async def async_install(self, version: str | None, backup: bool, **kwargs) -> None:
        if not self._release:
            await self.async_update()
        if not self._release:
            raise HomeAssistantError("Geen nieuwe versie gevonden (klopt de GitHub-sleutel?)")
        self._attr_in_progress = True
        self.async_write_ha_state()
        try:
            if backup:
                await self._backup()
            tmp = Path(self.hass.config.path(".bulthuis", "download", self.asset))
            await self._download(tmp)
            await self._apply(tmp, self.latest_version)
            self._attr_installed_version = self.latest_version
        finally:
            self._attr_in_progress = False
            self.async_write_ha_state()

    async def _apply(self, zip_path: Path, version: str) -> None:
        raise NotImplementedError


class DashboardUpdate(_Base):
    """Kaarten en bestanden in /config/www/claude."""

    _attr_name = "Bulthuis Dashboard"
    _attr_title = "Bulthuis Dashboard"
    _attr_icon = "mdi:view-dashboard-variant"
    repo = "bulthuis-dashboard"
    asset = "bulthuis-dashboard.zip"

    @property
    def _dir(self) -> Path:
        return Path(self.hass.config.path("www", "claude"))

    def _read_installed(self) -> str:
        try:
            return json.loads((self._dir / "versie.json").read_text()).get("versie", "0").lstrip("v")
        except (OSError, ValueError):
            return "0"

    async def _apply(self, zip_path: Path, version: str) -> None:
        d, prev = self._dir, Path(self.hass.config.path(".bulthuis", "vorige", "www-claude"))

        def _work() -> None:
            with zipfile.ZipFile(zip_path) as z:
                if z.testzip() is not None or not any(n.endswith("apple-glass-cards.js") for n in z.namelist()):
                    raise HomeAssistantError("Het gedownloade pakket is niet in orde")
                if d.exists():
                    shutil.rmtree(prev, ignore_errors=True)
                    shutil.copytree(d, prev, ignore=shutil.ignore_patterns("download"))
                d.mkdir(parents=True, exist_ok=True)
                z.extractall(d)  # overschrijft; eigen extra bestanden blijven staan
            (d / "versie.json").write_text(json.dumps({"versie": version}))
            zip_path.unlink(missing_ok=True)

        await self.hass.async_add_executor_job(_work)
        await self._bump_resources(version)
        persistent_notification.async_create(self.hass, f"Het dashboard is bijgewerkt naar versie {version}. Ververs de pagina op tablets en telefoons (of wacht tot ze dat zelf doen).", "Bulthuis Dashboard bijgewerkt", f"{DOMAIN}_dashboard")

    async def _bump_resources(self, version: str) -> None:
        """?v= van de dashboard-resources aanpassen, zodat browsers de nieuwe bestanden laden."""
        try:
            from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415

            res = self.hass.data[LOVELACE_DATA].resources
            if not getattr(res, "loaded", True):
                await res.async_load()
                res.loaded = True
            for item in list(res.async_items()):
                url = item.get("url", "")
                if url.startswith("/local/claude/"):
                    await res.async_update_item(item["id"], {"res_type": item.get("type", "module"), "url": url.split("?")[0] + f"?v={version}"})
        except Exception as err:  # noqa: BLE001 - niet erg: de cache verloopt vanzelf
            _LOGGER.warning("Dashboard-resources bijwerken lukte niet: %s", err)


class IntegrationUpdate(_Base):
    """Deze integratie zelf."""

    _attr_name = "Bulthuis Beveiliging"
    _attr_title = "Bulthuis Beveiliging"
    _attr_icon = "mdi:shield-home"
    repo = "bulthuis-beveiliging"
    asset = "bulthuis_beveiliging.zip"

    @property
    def _dir(self) -> Path:
        return Path(__file__).parent

    def _read_installed(self) -> str:
        try:
            return json.loads((self._dir / "manifest.json").read_text()).get("version", "0")
        except (OSError, ValueError):
            return "0"

    async def _apply(self, zip_path: Path, version: str) -> None:
        d, prev = self._dir, Path(self.hass.config.path(".bulthuis", "vorige", "bulthuis_beveiliging"))

        def _work() -> None:
            with zipfile.ZipFile(zip_path) as z:
                if z.testzip() is not None or "manifest.json" not in z.namelist():
                    raise HomeAssistantError("Het gedownloade pakket is niet in orde")
                shutil.rmtree(prev, ignore_errors=True)
                shutil.copytree(d, prev, ignore=shutil.ignore_patterns("__pycache__"))
                z.extractall(d)
            zip_path.unlink(missing_ok=True)

        await self.hass.async_add_executor_job(_work)
        persistent_notification.async_create(self.hass, f"Bulthuis Beveiliging is bijgewerkt naar versie {version}. Herstart Home Assistant om de nieuwe versie te gebruiken.", "Herstart nodig", f"{DOMAIN}_integratie")
