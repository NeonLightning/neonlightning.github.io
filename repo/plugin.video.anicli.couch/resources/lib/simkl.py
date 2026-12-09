"""Simkl AUTH V2 login and scrobble API client."""

import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs


ADDON = xbmcaddon.Addon()
APP_NAME = "ani-cli-couch"
APP_VERSION = ADDON.getAddonInfo("version")
USER_AGENT = f"{APP_NAME}/{APP_VERSION} Kodi/{xbmc.getInfoLabel('System.BuildVersion')}"
DEFAULT_CLIENT_ID = "84e2976d62b915ce6becdfcbccb78d5e3a2cab7e1de2314d1557bcee8ff06131"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
PROFILE = Path(xbmcvfs.translatePath(ADDON.getAddonInfo("profile")))
AUTH_FILE = PROFILE / "simkl-auth.json"


class SimklError(RuntimeError):
    pass


def client_id():
    return ADDON.getSetting("simkl_client_id").strip() or DEFAULT_CLIENT_ID


def _request(method, path, data=None, token=None, timeout=15, extra_params=None):
    params = {"client_id": client_id(), "app-name": APP_NAME, "app-version": APP_VERSION}
    if extra_params:
        params.update(extra_params)
    url = "https://api.simkl.com" + path + "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT, "simkl-api-key": client_id(), "Accept": "application/json"}
    body = None
    if data is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(data).encode("utf-8")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            status = response.status
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read()
    except (OSError, TimeoutError) as exc:
        raise SimklError(f"Could not connect to Simkl: {exc}") from exc
    try:
        result = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        result = {}
    return status, result


def read_auth():
    try:
        data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_auth(data):
    PROFILE.mkdir(parents=True, exist_ok=True)
    temp = AUTH_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(AUTH_FILE)


def linked_account():
    auth = read_auth()
    if not auth.get("refresh_token"):
        return ""
    return auth.get("username") or "Connected to Simkl"


def link_account():
    status, data = _request("POST", "/oauth2/device", {"client_id": client_id(), "scope": "media:read media:write"})
    if status >= 400 or not data.get("device_code"):
        raise SimklError(data.get("error_description") or data.get("error") or "Simkl could not start device authorization")

    expires = int(data.get("expires_in", 900))
    interval = max(5, int(data.get("interval", 5)))
    code = data.get("user_code", "")
    verify_url = data.get("verification_uri_complete") or data.get("verification_uri") or "https://simkl.com/pin"
    dialog = xbmcgui.DialogProgress()
    dialog.create("Connect Simkl", f"On another device, open {verify_url} and approve this code:\n\n{code}")
    deadline = time.monotonic() + expires
    try:
        while time.monotonic() < deadline and not dialog.iscanceled():
            xbmc.sleep(interval * 1000)
            if dialog.iscanceled():
                break
            status, result = _request("POST", "/oauth2/token", {
                "client_id": client_id(), "grant_type": DEVICE_GRANT, "device_code": data["device_code"]
            })
            if status < 400 and result.get("access_token"):
                result["expires_at"] = int(time.time()) + int(result.get("expires_in", 604800))
                try:
                    profile_status, profile = _request("GET", "/users/settings", token=result["access_token"])
                    if profile_status < 400:
                        result["username"] = (profile.get("user") or {}).get("name", "")
                except SimklError:
                    pass
                write_auth(result)
                return result.get("username") or "Simkl account connected"
            error = result.get("error", "")
            if error == "slow_down":
                interval += 5
            elif error not in ("authorization_pending", ""):
                raise SimklError(result.get("error_description") or error)
            progress = min(99, int(100 * (1 - (deadline - time.monotonic()) / expires)))
            dialog.update(progress, f"Waiting for approval…\n\n{verify_url}\nCode: {code}")
    finally:
        dialog.close()
    if dialog.iscanceled():
        raise SimklError("Simkl connection was cancelled")
    raise SimklError("Simkl authorization code expired. Please try again.")


def logout():
    auth = read_auth()
    token = auth.get("refresh_token") or auth.get("access_token")
    if token:
        try:
            _request("POST", "/oauth2/revoke", {"client_id": client_id(), "token": token})
        except SimklError:
            pass
    try:
        AUTH_FILE.unlink()
    except FileNotFoundError:
        pass


def access_token():
    auth = read_auth()
    if not auth.get("refresh_token"):
        return ""
    if int(auth.get("expires_at", 0)) > int(time.time()) + 3600 and auth.get("access_token"):
        return auth["access_token"]
    status, result = _request("POST", "/oauth2/token", {
        "client_id": client_id(), "grant_type": "refresh_token", "refresh_token": auth["refresh_token"]
    })
    if status >= 400 or not result.get("access_token"):
        xbmc.log("ani-cli Couch: Simkl token refresh failed", xbmc.LOGWARNING)
        return ""
    auth.update(result)
    auth["expires_at"] = int(time.time()) + int(result.get("expires_in", 604800))
    write_auth(auth)
    return auth["access_token"]


def scrobble(event, item, progress):
    if ADDON.getSetting("simkl_enabled").lower() == "false":
        return False
    token = access_token()
    if not token:
        return False
    payload = dict(item)
    if event != "checkin":
        payload["progress"] = round(max(0.0, min(100.0, float(progress))), 2)
    extra = None
    if event in ("start", "stop"):
        try:
            threshold = int(ADDON.getSetting("simkl_min_progress") or 80)
        except ValueError:
            threshold = 80
        extra = {"min_progress": str(max(50, min(100, threshold)))}
    status, result = _request("POST", "/scrobble/" + event, payload, token=token,
                              extra_params=extra)
    if status >= 400:
        xbmc.log(f"ani-cli Couch: Simkl scrobble {event} failed (HTTP {status}): {result}", xbmc.LOGWARNING)
        return False
    xbmc.log(f"ani-cli Couch: Simkl scrobble {event} accepted: {json.dumps(result, ensure_ascii=False)[:1000]}", xbmc.LOGINFO)
    if ADDON.getSetting("simkl_notifications").lower() == "true":
        labels = {"start": "Watching", "pause": "Progress saved", "stop": "Playback saved"}
        xbmcgui.Dialog().notification("Simkl", labels.get(event, "Playback updated"))
    return True


def add_to_watching_list(item):
    anime = item.get("anime") or {}
    ids = anime.get("ids") or {}
    if not ids:
        raise SimklError("ani-cli did not provide an anime ID for the Simkl Watching list.")
    token = _manual_access_token()
    payload = {"anime": [{
        "to": "watching",
        "title": anime.get("title", ""),
        "ids": ids,
    }]}
    status, result = _request("POST", "/sync/add-to-list", payload, token=token)
    if status >= 400:
        raise SimklError(f"Simkl could not add this anime to Watching (HTTP {status}): {result}")
    not_found = result.get("not_found") or {} if isinstance(result, dict) else {}
    if not_found.get("shows") or not_found.get("anime"):
        raise SimklError("Simkl could not match this anime for its Watching list.")
    xbmc.log("ani-cli Couch: Simkl Watching list update accepted: " + json.dumps(result, ensure_ascii=False)[:1000], xbmc.LOGINFO)
    return True


def _manual_access_token():
    token = access_token()
    if not token:
        raise SimklError("Connect your Simkl account in Playback and Simkl settings first.")
    return token


def _episode_number(value):
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError) as exc:
        raise SimklError("This episode does not have a valid Simkl episode number.") from exc
    if number < 1:
        raise SimklError("This episode does not have a valid Simkl episode number.")
    return number


def _episode_history_payload(title, anime_ids, episode):
    ids = {str(key): str(value) for key, value in anime_ids.items() if value}
    if not ids:
        raise SimklError("ani-cli did not provide an AniList or MyAnimeList ID for this anime.")
    return {"anime": [{
        "title": title,
        "ids": ids,
        "episodes": [{"number": _episode_number(episode)}],
    }]}


def mark_episode_watched(title, anime_ids, episode):
    token = _manual_access_token()
    number = _episode_number(episode)
    xbmc.log(f"ani-cli Couch: Simkl mark-watched request: {title} episode {number}", xbmc.LOGINFO)
    payload = _episode_history_payload(title, anime_ids, number)
    status, result = _request("POST", "/sync/history", payload, token=token)
    if status >= 400:
        raise SimklError(f"Simkl could not mark this episode watched (HTTP {status}): {result}")
    if isinstance(result, dict) and (result.get("not_found") or {}).get("shows"):
        raise SimklError("Simkl could not match this anime or episode. Check the anime ID mapping.")
    xbmc.log("ani-cli Couch: Simkl episode history response: " + json.dumps(result, ensure_ascii=False)[:1000], xbmc.LOGINFO)
    progress_result = reset_episode_progress(title, anime_ids, number)
    if progress_result.startswith("Saved "):
        return "Episode marked watched on Simkl; its saved resume position was cleared."
    return "Episode marked watched on Simkl."


def _episode_remove_payload(title, anime_ids, episode):
    ids = {str(key): str(value) for key, value in anime_ids.items() if value}
    if not ids:
        raise SimklError("ani-cli did not provide an AniList or MyAnimeList ID for this anime.")
    return {"anime": [{
        "ids": ids,
        "episodes": [{"number": _episode_number(episode)}],
    }]}


def unwatch_episode(title, anime_ids, episode):
    token = _manual_access_token()
    number = _episode_number(episode)
    xbmc.log(f"ani-cli Couch: Simkl unwatch request: {title} episode {number}", xbmc.LOGINFO)
    payload = _episode_remove_payload(title, anime_ids, number)
    status, result = _request("POST", "/sync/history/remove", payload, token=token)
    if status >= 400:
        xbmc.log("ani-cli Couch: Simkl episode history removal failed: " + json.dumps(result, ensure_ascii=False)[:1000], xbmc.LOGWARNING)
        raise SimklError(f"Simkl could not remove this episode from watched history (HTTP {status}).")
    xbmc.log("ani-cli Couch: Simkl episode history removal response: " + json.dumps(result, ensure_ascii=False)[:1000], xbmc.LOGINFO)
    deleted = result.get("deleted") or {}
    count = int(deleted.get("episodes", 0) or 0)
    not_found = result.get("not_found") or {}
    progress_result = reset_episode_progress(title, anime_ids, number)
    if count and progress_result.startswith("Saved "):
        return "Episode removed from Simkl watched history and its saved resume position was cleared."
    if count:
        return "Episode removed from Simkl watched history."
    if progress_result.startswith("Saved "):
        return "No watched entry existed on Simkl; its saved playback progress was cleared."
    if not_found.get("anime") or not_found.get("episodes"):
        return "Simkl has no watched record for this episode."
    return "This episode was already unwatched on Simkl and has no saved progress."


def _playback_rows(result):
    if isinstance(result, list):
        return result
    if not isinstance(result, dict):
        return []
    for key in ("playbacks", "episodes", "items", "anime", "shows"):
        rows = result.get(key)
        if isinstance(rows, list):
            return rows
    return []


def _same_anime(session, anime_ids, title):
    media = session.get("anime") or session.get("show") or session.get("movie") or {}
    found_ids = media.get("ids") or {}
    shared = set(anime_ids) & set(found_ids)
    if shared:
        return all(str(anime_ids[key]) == str(found_ids[key]) for key in shared)
    return bool(title and media.get("title", "").casefold() == title.casefold())


def episode_progress_map(title, anime_ids):
    token = access_token()
    if not token:
        return {}
    status, result = _request(
        "GET", "/sync/playback/episodes", token=token, timeout=8,
        extra_params={"limit": "10000", "hide_watched": "false"},
    )
    if status >= 400:
        raise SimklError(f"Simkl could not load saved playback progress (HTTP {status}): {result}")
    progress_by_episode = {}
    for session in _playback_rows(result):
        if not isinstance(session, dict) or not _same_anime(session, anime_ids, title):
            continue
        episode_info = session.get("episode") or {}
        try:
            number = _episode_number(episode_info.get("number"))
            progress = float(session.get("progress", 0))
        except (SimklError, TypeError, ValueError):
            continue
        progress_by_episode[number] = max(0.0, min(100.0, progress))
    return progress_by_episode


def episode_progress(title, anime_ids, episode):
    number = _episode_number(episode)
    return episode_progress_map(title, anime_ids).get(number)


def reset_episode_progress(title, anime_ids, episode):
    token = _manual_access_token()
    number = _episode_number(episode)
    xbmc.log(f"ani-cli Couch: Simkl reset-progress request: {title} episode {number}", xbmc.LOGINFO)
    status, result = _request(
        "GET", "/sync/playback/episodes", token=token,
        extra_params={"limit": "10000", "hide_watched": "false"},
    )
    if status >= 400:
        raise SimklError(f"Simkl could not load saved playback progress (HTTP {status}): {result}")

    matches = []
    for session in _playback_rows(result):
        if not isinstance(session, dict):
            continue
        episode_info = session.get("episode") or {}
        if int(episode_info.get("number") or 0) != number:
            continue
        if _same_anime(session, anime_ids, title):
            matches.append(session)

    if not matches:
        return "No saved Simkl progress was found for this episode."

    deleted = 0
    for session in matches:
        playback_id = session.get("id")
        if not str(playback_id or "").isdigit() or int(playback_id) < 1:
            continue
        delete_status, delete_result = _request(
            "DELETE", f"/sync/playback/{int(playback_id)}", token=token
        )
        if delete_status == 404:
            continue
        if delete_status >= 400:
            raise SimklError(
                f"Simkl could not reset episode progress (HTTP {delete_status}): {delete_result}"
            )
        deleted += 1

    if deleted:
        return "Saved Simkl progress reset for this episode."
    return "No saved Simkl progress was found for this episode."
