#!/usr/bin/env python3
"""Native Kodi menu and player for ani-cli's Miruro extractor."""

import os
import json
from pathlib import Path
import subprocess
import sqlite3
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs


ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1])
BASE = sys.argv[0]
BACKEND = Path(ADDON.getAddonInfo("path")) / "resources" / "lib" / "backend.sh"
PROFILE = Path(xbmcvfs.translatePath(ADDON.getAddonInfo("profile")))
SAVED_SEARCHES = PROFILE / "saved-search-results.json"
HISTORY = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "ani-cli" / "ani-hsts"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def setting(name, default=""):
    value = ADDON.getSetting(name)
    return value if value != "" else default


def setting_enabled(name, default=True):
    value = ADDON.getSetting(name)
    return default if value == "" else value.lower() == "true"


def url(**params):
    return BASE + "?" + urllib.parse.urlencode(params)


def folder(label, **params):
    item = xbmcgui.ListItem(label=label)
    item.setArt({"icon": "DefaultFolder.png"})
    xbmcplugin.addDirectoryItem(HANDLE, url(**params), item, isFolder=True)


OVERLAY_WATCHED = getattr(xbmcgui, "ICON_OVERLAY_WATCHED", 5)
OVERLAY_IN_PROGRESS = getattr(xbmcgui, "ICON_OVERLAY_IN_PROGRESS", 8)


def episode_path(anime_id, title, mode, episode, legacy=False):
    params = {"action": "play", "anime_id": anime_id, "title": title,
              "mode": mode, "ep": episode}
    if not legacy:
        params["state_version"] = "2"
    return url(**params)


def playable(label, simkl_context=None, playcount=0,
             resume=(0.0, 0.0), **params):
    item = xbmcgui.ListItem(label=label)
    item.setProperty("IsPlayable", "true")
    item.setProperty("OverrideInfotag", "true")
    playcount = int(playcount)
    resume_time, resume_total = float(resume[0]), float(resume[1])

    # Kodi's video window forces OverlayUnwatched onto video-tagged plugin
    # items without a library match. Leave plain unwatched episodes untagged.
    if playcount > 0 or resume_time > 0:
        info = item.getVideoInfoTag()
        info.setMediaType("episode")
        if playcount > 0:
            info.setPlaycount(playcount)
        if resume_time > 0:
            info.setResumePoint(resume_time, resume_total)
            item.setInfo("video", {"overlay": OVERLAY_IN_PROGRESS})
        elif playcount > 0:
            item.setInfo("video", {"overlay": OVERLAY_WATCHED})
    item.setArt({"icon": "DefaultVideo.png"})
    if simkl_context:
        add_simkl_episode_menu(item, *simkl_context)
    xbmcplugin.addDirectoryItem(HANDLE, url(**params), item, isFolder=False)
    return item


def simkl_anime_ids(anime_id):
    parts = anime_id.split(":")
    ids = {}
    if parts and parts[0].isdigit():
        ids["anilist"] = parts[0]
    if len(parts) > 2 and parts[2].isdigit():
        ids["mal"] = parts[2]
    return ids


def kodi_reset_progress(anime_id, title, mode, episode, unwatch=False):
    episode_urls = (
        episode_path(anime_id, title, mode, episode),
        episode_path(anime_id, title, mode, episode, legacy=True),
    )
    database_dir = Path(xbmcvfs.translatePath("special://database/"))
    databases = sorted(database_dir.glob("MyVideos*.db"), reverse=True)
    if not databases:
        raise RuntimeError("Kodi video database was not found.")
    for database in databases:
        try:
            connection = sqlite3.connect(str(database), timeout=5)
            with connection:
                placeholders = ",".join("?" for _ in episode_urls)
                rows = connection.execute(
                    "SELECT idFile FROM files WHERE strFilename IN (" + placeholders + ")",
                    episode_urls,
                ).fetchall()
                for (file_id,) in rows:
                    connection.execute("DELETE FROM bookmark WHERE idFile = ? AND type = 1", (file_id,))
                    # Drop legacy and current plugin-URL records and their Kodi state.
                    connection.execute("DELETE FROM files WHERE idFile = ?", (file_id,))
            connection.close()
            if rows:
                return "Kodi progress and watched marker cleared."
        except sqlite3.Error as exc:
            xbmc.log("ani-cli Couch: Kodi bookmark reset failed: " + str(exc), xbmc.LOGWARNING)
    return "Kodi progress and watched marker cleared."


def add_simkl_episode_menu(item, anime_id, title, episode, mode):
    local_context = {"anime_id": anime_id, "title": title, "mode": mode, "ep": episode}
    actions = []
    for label, action in (
        ("Kodi: Reset progress", "kodi_reset_progress"),
        ("Kodi: Unwatch", "kodi_unwatch"),
    ):
        command_url = url(action=action, **local_context)
        actions.append((label, "RunPlugin(" + command_url + ")"))
    ids = simkl_anime_ids(anime_id)
    if not ids:
        item.addContextMenuItems(actions)
        return
    from resources.lib import simkl
    if not simkl.linked_account():
        item.addContextMenuItems(actions)
        return
    for label, action in (
        ("Simkl: Mark watched", "simkl_mark_watched"),
        ("Simkl: Reset progress", "simkl_reset_progress"),
        ("Simkl: Unwatch", "simkl_unwatch"),
    ):
        command_url = url(action=action, **local_context)
        actions.append((label, "RunPlugin(" + command_url + ")"))
    item.addContextMenuItems(actions)


def backend(*args):
    progress = xbmcgui.DialogProgressBG()
    progress.create("ani-cli Couch", "Fetching from ani-cli…")
    try:
        result = subprocess.run(["bash", str(BACKEND), *args], text=True, capture_output=True,
                                timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(str(exc)) from exc
    finally:
        progress.close()
    if result.returncode:
        raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "ani-cli failed")
    return result.stdout.splitlines()


def fail(message, playback=False):
    xbmc.log("ani-cli Couch: " + message, xbmc.LOGERROR)
    xbmcgui.Dialog().ok("ani-cli Couch", message)
    if playback:
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    else:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


def load_history():
    if not HISTORY.exists():
        return []
    entries = []
    for line in HISTORY.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t", 2)
        if len(fields) == 3:
            entries.append(tuple(fields))
    return entries


def save_history(ep, anime_id, title):
    if not setting_enabled("save_history"):
        return
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    al_id = anime_id.split(":")[0]
    previous = [row for row in load_history() if row[1] != "al:" + al_id]
    previous.append((ep, "al:" + al_id, title.replace("\t", " ").replace("\n", " ")))
    HISTORY.write_text("".join("\t".join(row) + "\n" for row in previous), encoding="utf-8")


def find_history_id(history_id, title):
    target = history_id.split(":")[1] if history_id.startswith("al:") else history_id
    for line in backend("search", title):
        anime_id, _, _name = line.partition("\t")
        if anime_id.split(":")[0] == target:
            return anime_id
    raise RuntimeError("This history entry could not be found in ani-cli's current catalog")


def root():
    folder("Search anime", action="search")
    folder("Saved search results", action="saved_searches")
    if setting_enabled("save_history"):
        folder("Continue watching", action="history")
    folder("Playback and Simkl settings", action="settings")
    xbmcplugin.endOfDirectory(HANDLE)


def search():
    query = xbmcgui.Dialog().input("Search anime", type=xbmcgui.INPUT_ALPHANUM)
    if not query.strip():
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    results = backend("search", query.strip())
    entries = []
    for line in results:
        anime_id, sep, title = line.partition("\t")
        if sep and title:
            entries.append({"anime_id": anime_id, "title": title})
            folder(title, action="series", anime_id=anime_id, title=title)
    save_search(query.strip(), entries)
    if not results:
        xbmcgui.Dialog().notification("ani-cli Couch", "No results found")
    xbmcplugin.endOfDirectory(HANDLE)


def load_saved_searches():
    try:
        data = json.loads(SAVED_SEARCHES.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as exc:
        xbmc.log("ani-cli Couch: could not read saved searches: " + str(exc), xbmc.LOGWARNING)
        return []


def write_saved_searches(entries):
    PROFILE.mkdir(parents=True, exist_ok=True)
    temporary = SAVED_SEARCHES.with_suffix(".tmp")
    temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(SAVED_SEARCHES)


def save_search(query, results):
    entries = load_saved_searches()
    normalized = query.casefold()
    entries = [entry for entry in entries if entry.get("query", "").casefold() != normalized]
    entries.append({"query": query, "saved_at": datetime.now(timezone.utc).isoformat(), "results": results})
    write_saved_searches(entries[-50:])


def saved_searches():
    entries = list(reversed(load_saved_searches()))
    for index, entry in enumerate(entries):
        folder(f"{entry.get('query', 'Search')} · {len(entry.get('results', []))} results",
               action="saved_results", search_index=index)
    if entries:
        folder("Clear saved search results", action="clear_searches")
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def show_saved_results(index):
    entries = list(reversed(load_saved_searches()))
    if index < 0 or index >= len(entries):
        raise RuntimeError("Saved search results were not found")
    for result in entries[index].get("results", []):
        anime_id = result.get("anime_id")
        title = result.get("title")
        if anime_id and title:
            folder(title, action="series", anime_id=anime_id, title=title)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def clear_searches():
    if not load_saved_searches():
        xbmcgui.Dialog().notification("ani-cli Couch", "There are no saved search results")
    elif xbmcgui.Dialog().yesno("Clear saved search results", "Remove all saved anime searches and their results?"):
        write_saved_searches([])
        xbmcgui.Dialog().notification("ani-cli Couch", "Saved search results cleared")
        xbmc.executebuiltin("Container.Refresh")
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def history():
    for ep, anime_id, title in reversed(load_history()):
        folder(f"{title} · last played {ep}", action="history_series", anime_id=anime_id, title=title)
    xbmcplugin.endOfDirectory(HANDLE)


def series(anime_id, title):
    for mode in ("sub", "dub"):
        folder("Subbed episodes" if mode == "sub" else "Dubbed episodes",
               action="episodes", anime_id=anime_id, title=title, mode=mode)
    xbmcplugin.endOfDirectory(HANDLE)


def kodi_episode_states(anime_id, title, mode, episodes):
    urls = {}
    for ep in episodes:
        urls[episode_path(anime_id, title, mode, ep)] = str(ep)
        # Preserve progress recorded under the pre-overlay-fix plugin URLs.
        urls[episode_path(anime_id, title, mode, ep, legacy=True)] = str(ep)
    states = {str(ep): (0, 0.0, 0.0) for ep in episodes}
    if not urls:
        return states
    database_dir = Path(xbmcvfs.translatePath("special://database/"))
    placeholders = ",".join("?" for _ in urls)
    query = (
        "SELECT strFilename, playCount, "
        "(SELECT timeInSeconds FROM bookmark WHERE bookmark.idFile=files.idFile "
        "AND type=1 ORDER BY idBookmark DESC LIMIT 1), "
        "(SELECT totalTimeInSeconds FROM bookmark WHERE bookmark.idFile=files.idFile "
        "AND type=1 ORDER BY idBookmark DESC LIMIT 1) "
        "FROM files WHERE strFilename IN (" + placeholders + ")"
    )
    for database in sorted(database_dir.glob("MyVideos*.db"), reverse=True):
        try:
            connection = sqlite3.connect("file:" + str(database) + "?mode=ro", uri=True, timeout=2)
            try:
                rows = connection.execute(query, tuple(urls)).fetchall()
            finally:
                connection.close()
            for filename, playcount, resume, duration in rows:
                episode = urls.get(filename)
                if episode is not None:
                    candidate = (
                        int(playcount or 0), float(resume or 0.0), float(duration or 0.0)
                    )
                    current = states[episode]
                    if (candidate[0] > current[0] or
                            (candidate[0] == current[0] and candidate[1] > current[1])):
                        states[episode] = candidate
        except sqlite3.Error as exc:
            xbmc.log("ani-cli Couch: local episode state lookup failed: " + str(exc), xbmc.LOGDEBUG)
    return states


def episodes(anime_id, title, mode):
    numbers = backend("episodes", anime_id)
    local_states = kodi_episode_states(anime_id, title, mode, numbers)
    progress_by_episode = {}
    anime_ids = simkl_anime_ids(anime_id)
    if anime_ids:
        try:
            from resources.lib import simkl
            if simkl.linked_account():
                progress_by_episode = simkl.episode_progress_map(title, anime_ids)
        except RuntimeError as exc:
            xbmc.log("ani-cli Couch: could not load Simkl episode progress: " + str(exc), xbmc.LOGWARNING)
    for ep in numbers:
        try:
            episode_number = int(float(ep))
            simkl_progress = progress_by_episode.get(episode_number)
        except (TypeError, ValueError):
            episode_number = None
            simkl_progress = None
        playcount, resume_time, resume_total = local_states.get(str(ep), (0, 0.0, 0.0))
        label = f"Episode {ep}"
        if simkl_progress is not None and 0 < simkl_progress < 100:
            label += f" [Simkl {simkl_progress:.0f}%]"
        playable(
            label,
            simkl_context=(anime_id, title, ep, mode),
            playcount=playcount,
            resume=(resume_time, resume_total),
            action="play", anime_id=anime_id, title=title, mode=mode, ep=ep,
            state_version="2",
        )
    xbmcplugin.setContent(HANDLE, "episodes")
    # Episode state comes from Kodi and Simkl; never reuse a stale directory listing.
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def stream_headers(referer, origin):
    values = {"User-Agent": USER_AGENT}
    if referer:
        values["Referer"] = referer
    if origin:
        values["Origin"] = origin
    return urllib.parse.urlencode(values)


def make_master(video, audio, ep):
    PROFILE.mkdir(parents=True, exist_ok=True)
    path = PROFILE / "current.m3u8"
    contents = ("#EXTM3U\n#EXT-X-VERSION:3\n"
                "#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID=\"audio\",NAME=\"Original\",DEFAULT=YES,AUTOSELECT=YES,URI=\"%s\"\n"
                "#EXT-X-STREAM-INF:BANDWIDTH=5000000,AUDIO=\"audio\"\n%s\n") % (audio, video)
    path.write_text(contents, encoding="utf-8")
    return str(path)


def download_subtitle(link, referer, origin):
    if not link:
        return None
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin
    try:
        req = urllib.request.Request(link, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as response:
            data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            return None
        PROFILE.mkdir(parents=True, exist_ok=True)
        path = PROFILE / "current.vtt"
        path.write_bytes(data)
        return str(path)
    except Exception as exc:
        xbmc.log("ani-cli Couch subtitle: " + str(exc), xbmc.LOGWARNING)
        return None


def play(anime_id, title, mode, ep):
    quality = setting("quality", "best")
    fields = backend("stream", anime_id, ep, mode, quality)
    if len(fields) < 6:
        raise RuntimeError("ani-cli returned an incomplete stream")
    video, referer, origin, hls, audio, subtitle = fields[:6]
    path = make_master(video, audio, ep) if hls == "1" and audio else video
    item = xbmcgui.ListItem(label=f"{title} · Episode {ep}", path=path)
    item.setProperty("IsPlayable", "true")
    simkl_ids = simkl_anime_ids(anime_id)
    if simkl_ids:
        simkl_payload = {"anime": {"title": title, "ids": simkl_ids},
                         "episode": {"number": int(float(ep))}}
        playback_context = json.dumps(simkl_payload, separators=(",", ":"))
        item.setProperty("ani-cli-couch.playback", playback_context)
        xbmcgui.Window(10000).setProperty("ani-cli-couch.playback", playback_context)
        PROFILE.mkdir(parents=True, exist_ok=True)
        (PROFILE / "active-playback.json").write_text(playback_context, encoding="utf-8")
        if setting_enabled("simkl_enabled") and setting_enabled("simkl_resume"):
            try:
                from resources.lib import simkl
                resume_progress = simkl.episode_progress(title, simkl_ids, ep)
                if resume_progress is not None and 0 < resume_progress < 100:
                    item.setProperty("StartPercent", str(resume_progress))
                    xbmc.log(f"ani-cli Couch: resuming from Simkl at {resume_progress:.2f}%", xbmc.LOGINFO)
            except RuntimeError as exc:
                xbmc.log("ani-cli Couch: Simkl resume lookup failed: " + str(exc), xbmc.LOGWARNING)
    try:
        episode_number = int(float(ep))
    except (TypeError, ValueError):
        xbmc.log(f"ani-cli Couch: could not map episode {ep!r} for Simkl", xbmc.LOGWARNING)
    if hls == "1":
        item.setMimeType("application/vnd.apple.mpegurl")
        item.setContentLookup(False)
        item.setProperty("inputstream", "inputstream.adaptive")
        headers = stream_headers(referer, origin)
        item.setProperty("inputstream.adaptive.manifest_headers", headers)
        item.setProperty("inputstream.adaptive.stream_headers", headers)
    elif referer or origin:
        item.setPath(video + "|" + stream_headers(referer, origin))
    subtitle_path = download_subtitle(subtitle, referer, origin) if setting_enabled("download_subtitles") else None
    if subtitle_path:
        item.setSubtitles([subtitle_path])
    save_history(ep, anime_id, title)
    xbmcplugin.setResolvedUrl(HANDLE, True, item)


def main():
    params = dict(urllib.parse.parse_qsl(sys.argv[2].lstrip("?"), keep_blank_values=True))
    action = params.get("action", "root")
    try:
        if action == "root":
            root()
        elif action == "search":
            search()
        elif action == "saved_searches":
            saved_searches()
        elif action == "saved_results":
            show_saved_results(int(params["search_index"]))
        elif action == "clear_searches":
            clear_searches()
        elif action == "history":
            history()
        elif action == "simkl_login":
            from resources.lib import simkl
            message = simkl.link_account()
            xbmcgui.Dialog().ok("Simkl", message)
            xbmc.executebuiltin("Container.Refresh")
            xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        elif action == "simkl_logout":
            from resources.lib import simkl
            if xbmcgui.Dialog().yesno("Disconnect Simkl", "Revoke ani-cli Couch's Simkl access?"):
                simkl.logout()
            xbmc.executebuiltin("Container.Refresh")
            xbmcplugin.endOfDirectory(HANDLE)
        elif action in ("kodi_reset_progress", "kodi_unwatch"):
            message = kodi_reset_progress(
                params.get("anime_id", ""),
                params.get("title", ""),
                params.get("mode", ""),
                params.get("ep", ""),
                unwatch=action == "kodi_unwatch",
            )
            xbmcgui.Dialog().notification("Kodi", message)
            xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
            xbmc.executebuiltin("Container.Refresh")
        elif action in ("simkl_mark_watched", "simkl_reset_progress", "simkl_unwatch"):
            from resources.lib import simkl
            anime_ids = simkl_anime_ids(params.get("anime_id", ""))
            title = params.get("title", "")
            episode = params.get("ep", "")
            if not anime_ids:
                raise RuntimeError("This anime has no AniList or MyAnimeList ID for Simkl.")
            if action == "simkl_mark_watched":
                message = simkl.mark_episode_watched(title, anime_ids, episode)
            elif action == "simkl_reset_progress":
                if not xbmcgui.Dialog().yesno("Reset Simkl progress", f"Remove saved progress for {title}, episode {episode}?"):
                    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
                    return
                message = simkl.reset_episode_progress(title, anime_ids, episode)
            else:
                if not xbmcgui.Dialog().yesno("Unwatch on Simkl", f"Remove {title}, episode {episode} from watched history?"):
                    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
                    return
                message = simkl.unwatch_episode(title, anime_ids, episode)
            xbmcgui.Dialog().notification("Simkl", message)
            xbmc.executebuiltin("Container.Refresh")
            xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        elif action == "settings":
            xbmc.executebuiltin("Addon.OpenSettings(plugin.video.anicli.couch)")
            xbmcplugin.endOfDirectory(HANDLE)
        elif action == "history_series":
            series(find_history_id(params["anime_id"], params["title"]), params["title"])
        elif action == "series":
            series(params["anime_id"], params["title"])
        elif action == "episodes":
            episodes(params["anime_id"], params["title"], params["mode"])
        elif action == "play":
            play(params["anime_id"], params["title"], params["mode"], params["ep"])
        else:
            fail("Unknown action")
    except (RuntimeError, KeyError, ValueError) as exc:
        fail(str(exc), playback=action == "play")


if __name__ == "__main__":
    main()
