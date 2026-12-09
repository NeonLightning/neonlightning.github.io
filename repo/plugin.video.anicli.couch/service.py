#!/usr/bin/env python3
import json,time
from pathlib import Path
import xbmc,xbmcaddon,xbmcvfs
from resources.lib import simkl
ADDON=xbmcaddon.Addon(); PROFILE=Path(xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))); FILE=PROFILE/'active-playback.json'
def ctx():
 try:
  v=json.loads(FILE.read_text(encoding='utf-8')); return v if isinstance(v,dict) and v.get('anime') and v.get('episode') else None
 except (OSError,ValueError,TypeError): return None
def sec(v):
 return float(v.get('hours',0))*3600+float(v.get('minutes',0))*60+float(v.get('seconds',0)) if isinstance(v,dict) else 0.0
def player():
 try:
  q={'jsonrpc':'2.0','id':1,'method':'Player.GetActivePlayers'}; ps=json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result',[])
  p=next((x for x in ps if x.get('type')=='video'),None)
  if p is None:return None
  q={'jsonrpc':'2.0','id':2,'method':'Player.GetProperties','params':{'playerid':p['playerid'],'properties':['time','totaltime','speed']}}
  x=json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result',{}); total,pos=sec(x.get('totaltime')),sec(x.get('time'))
  return {'pos':pos,'pct':max(0,min(100,pos*100/total)) if total else 0,'paused':x.get('speed',1)==0}
 except (ValueError,TypeError,KeyError) as e: xbmc.log('ani-cli Couch: player state lookup failed: '+str(e),xbmc.LOGDEBUG); return None
def send(ev,item,pct):
 try:
  if not simkl.scrobble(ev,item,pct): xbmc.log('ani-cli Couch: Simkl '+ev+' update not accepted (check login and setting)',xbmc.LOGWARNING)
 except Exception as e: xbmc.log('ani-cli Couch: Simkl '+ev+' update failed: '+str(e),xbmc.LOGWARNING)
def main():
 mon=xbmc.Monitor(); active=None; paused=False; lastpos=sentpos=pct=0.0
 xbmc.log('ani-cli Couch: Simkl playback poller started',xbmc.LOGINFO)
 while not mon.abortRequested():
  item,s=ctx(),player()
  if s and item:
   if item!=active:
    if active:send('stop',active,100 if pct>=98 else pct)
    active=item;paused=False;lastpos=sentpos=s['pos'];pct=s['pct']
    xbmc.log('ani-cli Couch: Simkl context attached to Kodi player',xbmc.LOGINFO)
    if ADDON.getSetting('simkl_add_to_watching').lower() != 'false':
     try:
      simkl.add_to_watching_list(active)
     except Exception as e:
      xbmc.log('ani-cli Couch: could not add anime to Simkl Watching list: '+str(e),xbmc.LOGWARNING)
    send('start',active,pct)
   else:
    pct=s['pct'];delta=s['pos']-lastpos
    if s['paused'] and not paused:send('pause',active,pct);paused=True;sentpos=s['pos']
    elif not s['paused'] and paused:send('start',active,pct);paused=False;sentpos=s['pos']
    elif not s['paused']:
     interval=max(5,int(ADDON.getSetting('simkl_update_interval') or 5))*60
     rewind=max(1,int(ADDON.getSetting('simkl_rewind_threshold') or 5))*60
     if s['pos']-sentpos>=interval or delta<=-rewind:send('start',active,pct);sentpos=s['pos']
    lastpos=s['pos']
  elif active:
   send('stop',active,100 if pct>=98 else pct);active=None;paused=False
   try:FILE.unlink()
   except FileNotFoundError:pass
   except OSError as e:xbmc.log('ani-cli Couch: context cleanup failed: '+str(e),xbmc.LOGWARNING)
  mon.waitForAbort(1.0)
if __name__=='__main__':main()
