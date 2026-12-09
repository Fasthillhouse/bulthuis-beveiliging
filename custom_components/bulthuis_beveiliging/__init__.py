"""Bulthuis Beveiliging: gebruikers verwijderen of herstellen met controle op de server.

- verwijderen: alleen met het wachtwoord van die gebruiker
- wachtwoord resetten: alleen met een tweestapscode van die gebruiker (geen tweestap ingesteld = mag zonder)
- tweestap resetten (telefoon kwijt): alleen met het wachtwoord van die gebruiker
Het tweestap-geheim verlaat de server nooit. Daarnaast: updater voor dashboard en integratie (update.py) en frame_check voor de Internetbrowser-add-on. Na MAX_FOUT foute pogingen gaat het account SLOT seconden op slot.
"""
from __future__ import annotations

import time

import voluptuous as vol

from homeassistant.auth.providers.homeassistant import InvalidAuth, async_get_provider
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import BEHEER, DOMAIN, MAX_FOUT, SLOT

FOUT: dict[str, list[float]] = {}  # user_id -> [aantal, slot_tot]
WALL_KEY = "wallpanel"  # in hass.data[DOMAIN + "_store"]: set met user_id's die alleen lokaal mogen en geen tweestap hoeven


def _naam(user) -> str | None:
    for cred in user.credentials:
        if cred.auth_provider_type == "homeassistant":
            return cred.data.get("username")
    return None


def _op_slot(uid: str) -> bool:
    f = FOUT.get(uid)
    return bool(f and f[1] > time.time())


def _fout(uid: str) -> None:
    f = FOUT.setdefault(uid, [0, 0])
    f[0] += 1
    if f[0] >= MAX_FOUT:
        FOUT[uid] = [0, time.time() + SLOT]


async def _doel(hass: HomeAssistant, connection, msg):
    """Zoek de gebruiker op en controleer of hij aangepast mag worden."""
    user = await hass.auth.async_get_user(msg["user_id"])
    if user is None or user.system_generated:
        connection.send_error(msg["id"], "not_found", "Gebruiker niet gevonden")
        return None
    if (_naam(user) == BEHEER or user.is_owner) and connection.user.id != user.id:
        connection.send_error(msg["id"], "protected", "Dit account kan niet aangepast worden")
        return None
    if _op_slot(user.id):
        connection.send_error(msg["id"], "locked", "Te veel foute pogingen, probeer het over een kwartier opnieuw")
        return None
    return user


async def _ww_ok(hass: HomeAssistant, user, password: str) -> bool:
    naam = _naam(user)
    if not naam:
        return False
    try:
        await async_get_provider(hass).async_validate_login(naam, password)
    except InvalidAuth:
        _fout(user.id)
        return False
    FOUT.pop(user.id, None)
    return True


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/status", vol.Required("user_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_status(hass, connection, msg):
    """Heeft deze gebruiker een wachtwoord en tweestap, en mag hij aangepast worden?"""
    user = await hass.auth.async_get_user(msg["user_id"])
    if user is None:
        connection.send_error(msg["id"], "not_found", "Gebruiker niet gevonden")
        return
    totp = hass.auth.get_auth_mfa_module("totp")
    wall = await _wall(hass)
    connection.send_result(msg["id"], {
        "wallpanel": user.id in wall and user.local_only,
        "password": _naam(user) is not None,
        "mfa": bool(totp and await totp.async_is_user_setup(user.id)),
        "protected": (_naam(user) == BEHEER or user.is_owner) and connection.user.id != user.id,
        "locked": _op_slot(user.id),
    })


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/delete_user", vol.Required("user_id"): str, vol.Required("password"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_user(hass, connection, msg):
    """Gebruiker verwijderen met zijn eigen wachtwoord."""
    if (user := await _doel(hass, connection, msg)) is None:
        return
    if user.id == connection.user.id:
        connection.send_error(msg["id"], "self", "Je kunt jezelf niet verwijderen")
        return
    if not await _ww_ok(hass, user, msg["password"]):
        connection.send_error(msg["id"], "invalid_password", "Wachtwoord klopt niet")
        return
    await hass.auth.async_remove_user(user)
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/reset_password", vol.Required("user_id"): str, vol.Optional("code", default=""): str, vol.Required("new_password"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reset_password(hass, connection, msg):
    """Nieuw wachtwoord, alleen met een tweestapscode van die gebruiker (geen tweestap = mag zonder)."""
    if (user := await _doel(hass, connection, msg)) is None:
        return
    naam = _naam(user)
    if not naam:
        connection.send_error(msg["id"], "no_password", "Deze gebruiker heeft geen wachtwoord")
        return
    totp = hass.auth.get_auth_mfa_module("totp")
    if totp and await totp.async_is_user_setup(user.id):
        if not await totp.async_validate(user.id, {"code": msg["code"]}):
            _fout(user.id)
            connection.send_error(msg["id"], "invalid_code", "Tweestapscode klopt niet")
            return
    if len(msg["new_password"]) < 14:
        connection.send_error(msg["id"], "weak", "Wachtwoord te kort")
        return
    FOUT.pop(user.id, None)
    await async_get_provider(hass).async_change_password(naam, msg["new_password"])
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/reset_mfa", vol.Required("user_id"): str, vol.Required("password"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reset_mfa(hass, connection, msg):
    """Tweestap uitzetten (telefoon kwijt), alleen met het wachtwoord van die gebruiker."""
    if (user := await _doel(hass, connection, msg)) is None:
        return
    if not await _ww_ok(hass, user, msg["password"]):
        connection.send_error(msg["id"], "invalid_password", "Wachtwoord klopt niet")
        return
    await hass.auth.async_disable_user_mfa(user, "totp")
    connection.send_result(msg["id"], {"ok": True})


async def _wall(hass: HomeAssistant) -> set:
    """Wallpanel-accounts (alleen Bulthuis Beheer zet deze aan)."""
    from homeassistant.helpers.storage import Store  # noqa: PLC0415

    d = hass.data.setdefault(DOMAIN + "_store", {})
    if "store" not in d:
        d["store"] = Store(hass, 1, DOMAIN)
        d[WALL_KEY] = set(((await d["store"].async_load()) or {}).get(WALL_KEY, []))
    return d[WALL_KEY]


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/wallpanel_set", vol.Required("user_id"): str, vol.Required("on"): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_wallpanel_set(hass, connection, msg):
    """Account als wallpanel markeren: alleen lokaal en geen verplichte tweestap. Mag alleen Bulthuis Beheer."""
    if _naam(connection.user) != BEHEER:
        connection.send_error(msg["id"], "protected", "Alleen Bulthuis Beheer mag wallpanel-accounts instellen")
        return
    user = await hass.auth.async_get_user(msg["user_id"])
    if user is None or user.system_generated or _naam(user) == BEHEER:
        connection.send_error(msg["id"], "not_found", "Gebruiker niet gevonden")
        return
    wall = await _wall(hass)
    (wall.add if msg["on"] else wall.discard)(user.id)
    await hass.auth.async_update_user(user, local_only=msg["on"])
    await hass.data[DOMAIN + "_store"]["store"].async_save({WALL_KEY: sorted(wall)})
    connection.send_result(msg["id"], {"wallpanel": msg["on"]})


def _publiek(host: str) -> bool:
    """Alleen openbare adressen controleren (geen thuisnetwerk of HA zelf opvragen via de server)."""
    import ipaddress
    import socket
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def _mag_inbedden(headers) -> bool:
    for xfo in headers.getall("X-Frame-Options", []):
        if xfo.strip().lower() in ("deny", "sameorigin"):
            return False
    for csp in headers.getall("Content-Security-Policy", []):
        for deel in csp.split(";"):
            woorden = deel.strip().split()
            if woorden and woorden[0].lower() == "frame-ancestors" and "*" not in woorden[1:]:
                return False
    return True


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/frame_check", vol.Required("url"): str})
@websocket_api.async_response
async def ws_frame_check(hass, connection, msg):
    """Internetbrowser: mag deze site binnen het dashboard (iframe) laden? Volgt max. 5 doorverwijzingen."""
    from urllib.parse import urljoin, urlparse

    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    url = msg["url"]
    sessie = async_get_clientsession(hass)
    for _ in range(6):
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            connection.send_result(msg["id"], {"ok": False, "url": url, "reden": "adres"})
            return
        if not await hass.async_add_executor_job(_publiek, u.hostname):
            connection.send_result(msg["id"], {"ok": False, "url": url, "reden": "lokaal"})
            return
        try:
            async with sessie.get(url, allow_redirects=False, timeout=8, headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}) as r:
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = urljoin(url, r.headers["Location"])
                    continue
                connection.send_result(msg["id"], {"ok": _mag_inbedden(r.headers), "url": url})
                return
        except Exception:  # noqa: BLE001 - site onbereikbaar: dashboard probeert het gewoon
            connection.send_result(msg["id"], {"ok": True, "url": url, "reden": "onbekend"})
            return
    connection.send_result(msg["id"], {"ok": False, "url": url, "reden": "doorverwijzingen"})


@callback
def _registreer(hass: HomeAssistant) -> None:
    for cmd in (ws_status, ws_delete_user, ws_reset_password, ws_reset_mfa, ws_wallpanel_set, ws_frame_check):
        websocket_api.async_register_command(hass, cmd)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Commando's registreren en de updater starten."""
    if not hass.data.get(DOMAIN):
        _registreer(hass)
        hass.data[DOMAIN] = True
    await hass.config_entries.async_forward_entry_setups(entry, ["update"])
    entry.async_on_unload(entry.add_update_listener(_opties_gewijzigd))
    return True


async def _opties_gewijzigd(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Updater stoppen (de websocket-commando's blijven tot een herstart)."""
    return await hass.config_entries.async_unload_platforms(entry, ["update"])
