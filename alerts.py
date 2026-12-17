"""Free game alerts for Discord.

Checks Epic Games' own free-games feed and GamerPower's public giveaway feed (Steam, GOG), and posts each new
free game once to a Discord webhook. Only full games that are free to keep right now are posted: no DLC, loot,
betas, or "free weekend" trials. Posted games are remembered in state.json (saved between runs by the workflow
cache), so nothing is posted twice. If that memory is missing, the run remembers what is live without posting it.
"""
import datetime as dt, http.client, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

EPIC_URL='https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US'
GAMERPOWER_URL='https://www.gamerpower.com/api/giveaways'
GAMERPOWER_PLATFORMS=('steam','gog')          # Epic comes straight from Epic
STATE_PATH=Path(os.environ.get('STATE_PATH','.state/state.json'))
UA={'User-Agent':'free-game-alerts/1.0 (Discord bot; github.com/WhiskeyGinger/free-game-alerts)','Accept':'application/json'}
STORE_ICON={'Epic Games':'🟣','Steam':'🔵','GOG':'🟪'}
COLOR=5763719
CT_OFFSETS={True:-5,False:-6}


def _who(name=None):
    """House-style webhook identity (Odds & Ends cast avatar + name)."""
    import cardkit
    return cardkit.identity('gamer', name)

def get_json(url, opener=urllib.request.urlopen, attempts=3, sleep=time.sleep):
    for a in range(attempts):
        try:
            with opener(urllib.request.Request(url,headers=UA),timeout=30) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or a==attempts-1: raise
        except (urllib.error.URLError,TimeoutError):
            if a==attempts-1: raise
        sleep(2**(a+1))

def parse_time(s):
    if not s or s in ('N/A','n/a'): return None
    s=str(s).strip().replace('Z','+00:00')
    for fmt in (None,'%Y-%m-%d %H:%M:%S'):
        try:
            d=dt.datetime.fromisoformat(s) if fmt is None else dt.datetime.strptime(s,fmt)
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
        except ValueError: continue
    return None

def key(title):
    """Comparison key so the same game from two feeds is posted once."""
    return re.sub(r'[^a-z0-9]','',re.sub(r'\b(free|giveaway|steam|gog|epic games?|key|pc)\b','',str(title).lower()))

# --- sources --------------------------------------------------------------------------------------------------------
def unreadable(errors, source, bad):
    """Note items a feed sent that we could not read (usually a feed format change), so the run fails loudly."""
    if bad and errors is not None: errors.append('%s: could not read %d item(s) (%s)'%(source,len(bad),', '.join(sorted(set(bad)))))

def epic_games(data, now, errors=None):
    """Games Epic is giving away right now (100% off, promotion window open)."""
    out=[]; bad=[]
    for e in ((data or {}).get('data') or {}).get('Catalog',{}).get('searchStore',{}).get('elements',[]) or []:
        try:
            promos=(e.get('promotions') or {}).get('promotionalOffers') or []
            offers=[o for p in promos for o in (p.get('promotionalOffers') or [])]
            live=[o for o in offers if (o.get('discountSetting') or {}).get('discountPercentage')==0
                  and parse_time(o.get('startDate')) and parse_time(o.get('endDate')) and parse_time(o['startDate'])<=now<parse_time(o['endDate'])]
            if not live: continue
            if (e.get('offerType') or 'BASE_GAME') not in ('BASE_GAME','BUNDLE','OTHERS'): continue
            price=((e.get('price') or {}).get('totalPrice') or {})
            fmt=(price.get('fmtPrice') or {}).get('originalPrice')
            slug=None
            for m in (e.get('catalogNs') or {}).get('mappings') or []:
                if m.get('pageSlug'): slug=m['pageSlug']; break
            slug=slug or e.get('productSlug') or e.get('urlSlug')
            url='https://store.epicgames.com/en-US/p/'+slug.split('/')[0] if slug else 'https://store.epicgames.com/en-US/free-games'
            img=next((i.get('url') for i in e.get('keyImages') or [] if i.get('type') in ('OfferImageWide','DieselStoreFrontWide','Thumbnail')),None)
            out.append({'id':'epic:'+str(e.get('id')),'title':e.get('title'),'store':'Epic Games','worth':fmt if fmt and fmt!='0' else None,
                        'ends':parse_time(live[0]['endDate']),'url':url,'image':img})
        except (KeyError,TypeError,AttributeError,IndexError) as x: bad.append(type(x).__name__)
    unreadable(errors,'Epic',bad)
    return out

def gamerpower_games(items, now, errors=None, source='GamerPower'):
    """Full games free to keep on Steam/GOG (GamerPower type 'game', status active). When there are none, GamerPower
    answers {"status": 0, "status_message": ...} instead of a list; anything else that isn't a list is an error."""
    out=[]; bad=[]
    if not isinstance(items,list):
        if not (isinstance(items,dict) and str(items.get('status'))=='0'): unreadable(errors,source,['not a list'])
        return out
    for g in items:
        try:
            if g.get('type')!='Game' or str(g.get('status','')).lower()!='active': continue
            plats=str(g.get('platforms',''))
            store='Steam' if 'Steam' in plats else 'GOG' if 'GOG' in plats else None
            if not store: continue
            ends=parse_time(g.get('end_date'))
            if ends and ends<=now: continue
            worth=g.get('worth') if g.get('worth') not in (None,'N/A','$0.00') else None
            title=re.sub(r'\s*\((Steam|GOG|PC)\)\s*Giveaway\s*$','',str(g.get('title','')),flags=re.I).strip()
            out.append({'id':'gp:'+str(g.get('id')),'title':title,'store':store,'worth':worth,'ends':ends,
                        'url':g.get('open_giveaway_url') or g.get('gamerpower_url'),'image':g.get('image') or g.get('thumbnail')})
        except (KeyError,TypeError,AttributeError) as x: bad.append(type(x).__name__)
    unreadable(errors,source,bad)
    return out

def collect(now, get=get_json):
    games=[]; errors=[]
    try:
        epic=epic_games(get(EPIC_URL),now,errors); games+=epic
        if not epic: errors.append('Epic: 0 free games found (Epic always has one, so its feed format may have changed)')
    except Exception as e: errors.append('Epic: %s'%type(e).__name__)
    for p in GAMERPOWER_PLATFORMS:
        try: games+=gamerpower_games(get(GAMERPOWER_URL+'?'+urllib.parse.urlencode({'platform':p,'type':'game'})),now,errors,'GamerPower %s'%p)
        except Exception as e: errors.append('GamerPower %s: %s'%(p,type(e).__name__))
    seen=set(); unique=[]
    for g in games:
        k=(key(g['title']),g['store'])
        if not g.get('title') or k in seen: continue
        seen.add(k); unique.append(g)
    return unique,errors

# --- state ----------------------------------------------------------------------------------------------------------
def load_state(path=STATE_PATH):
    """The saved memory, or None when there is none (first run, or the cache was cleared) or it can't be read."""
    try: d=json.loads(Path(path).read_text()); return d if isinstance(d,dict) else None
    except (OSError,ValueError): return None
def save_state(state, now, path=STATE_PATH, keep_days=60):
    cutoff=(now-dt.timedelta(days=keep_days)).isoformat()
    state={k:v for k,v in state.items() if v>=cutoff}
    Path(path).parent.mkdir(parents=True,exist_ok=True); Path(path).write_text(json.dumps(state,indent=1,sort_keys=True))
def state_keys(g):
    """Memory keys for a game: the feed's own id (epic:<id>, gp:<id>) and store|title. No end date, so a giveaway whose
    end date appears or changes (GamerPower N/A → a date, an Epic promo extended) is still the same giveaway."""
    ks=['%s|%s'%(g['store'],key(g['title']))]
    if g.get('id') and str(g['id']).split(':',1)[-1] not in ('','None'): ks.insert(0,str(g['id']))
    return ks
def old_state_key(g):
    """The key used before Dec 2026 (store|title|end date), still read so games posted then aren't posted again."""
    return '%s|%s|%s'%(g['store'],key(g['title']),g['ends'].date().isoformat() if g.get('ends') else '')
def posted(g, state): return any(k in state for k in state_keys(g)+[old_state_key(g)])
def remember(g, state, now):
    for k in state_keys(g): state[k]=now.isoformat()

# --- messages -------------------------------------------------------------------------------------------------------
def central(t):
    """US Central time label (CST/CDT by the US rule: 2nd Sunday of March to 1st Sunday of November, 2 am local)."""
    y=t.year
    def nth_sunday(month,n):
        d=dt.date(y,month,1); d+=dt.timedelta(days=(6-d.weekday())%7); return d+dt.timedelta(weeks=n-1)
    start=dt.datetime.combine(nth_sunday(3,2),dt.time(8),tzinfo=dt.timezone.utc)
    end=dt.datetime.combine(nth_sunday(11,1),dt.time(7),tzinfo=dt.timezone.utc)
    dst=start<=t<end; local=t+dt.timedelta(hours=CT_OFFSETS[dst])
    return local.strftime('%a %b ')+str(local.day)+local.strftime(', %I:%M %p ').replace(' 0',' ')+('CDT' if dst else 'CST')

def web_url(u):
    """A link Discord accepts in an embed, or None. Store feeds sometimes send image/claim links with spaces or other
    unescaped characters (Epic's art file names), and Discord refuses the whole message (400) for one bad URL."""
    u=str(u or '').strip()
    if not u.startswith(('http://','https://')): return None
    u=urllib.parse.quote(u,safe=":/?#[]@!$&'()*+,;=%~")
    return u if len(u)<=2000 else None

def refusal(e):
    """Discord's HTTP code and short error text for the log (never the webhook URL)."""
    try: body=e.read().decode('utf-8','replace')[:300]
    except Exception: body=''
    return 'Discord refused the post: HTTP %s %s'%(getattr(e,'code','?'),re.sub(r'https?://\S+','<url>',body).replace('\n',' '))

def embed(g):
    g=dict(g,url=web_url(g.get('url')),image=web_url(g.get('image')))
    lines=[]
    lines.append('💰 Normally **%s**'%g['worth'] if g.get('worth') else '💰 Free to keep')
    lines.append('⏰ Free until **%s**'%central(g['ends']) if g.get('ends') else '⏰ Free for a limited time')
    lines.append('%s %s'%(STORE_ICON.get(g['store'],'🎮'),g['store']))
    lines.append('👉 **[Claim it here](%s)**'%g['url'] if g.get('url') else '')
    e={'title':'🎮 FREE: %s'%g['title'][:200],'description':'\n'.join(l for l in lines if l),'color':COLOR}
    if g.get('url'): e['url']=g['url']
    if g.get('image'): e['thumbnail']={'url':g['image']}
    return e

def message(games, now):
    """One Discord message, up to 10 games (Discord's limit of embeds per message)."""
    es=[embed(g) for g in games[:10]]
    es[-1]['footer']={'text':'Free Game Alerts · claim before the time runs out · '+central(now)}
    return {**_who(),'allowed_mentions':{'parse':[]},'embeds':es}


PING_ROLE_ID=os.environ.get('PING_ROLE_ID','').strip()   # 🔔 role members pick in onboarding; pinged on each post

def with_ping(payload):
    if PING_ROLE_ID.isdigit() and '<@&' not in (payload.get('content') or ''):
        payload=dict(payload,content=('<@&%s> '%PING_ROLE_ID)+(payload.get('content') or ''),allowed_mentions={'parse':[],'roles':[PING_ROLE_ID]})
    return payload

def deliver(hook, payload, opener=urllib.request.urlopen, sleep=time.sleep, attempts=3):
    """True: posted. False: Discord refused it or never got it (safe to try again next run). cardkit.UNSURE: it was sent
    but Discord's answer was lost (timeout/dropped connection), so it may be posted; not retried, to avoid doubles."""
    payload=with_ping(payload)
    url=hook+('&' if '?' in hook else '?')+'wait=true'
    for a in range(attempts):
        try:
            req=urllib.request.Request(url,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','User-Agent':UA['User-Agent']},method='POST')
            with opener(req,timeout=30) as r: return 200<=r.status<300
        except urllib.error.HTTPError as e:
            if e.code==429:
                try: sleep(min(30,float(e.headers.get('Retry-After','2'))))
                except (TypeError,ValueError): sleep(2)
                continue
            if e.code<500: print(refusal(e)); return False
        except urllib.error.URLError: pass                          # failed before Discord got it: safe to retry
        except (OSError,http.client.HTTPException): return cardkit.UNSURE   # sent, answer lost: don't resend
        if a<attempts-1: sleep(2**(a+1))
    return False

# --- picture cards --------------------------------------------------------------------------------------------------
import cardkit

def card_html(g):
    """Odds & Ends picture card for one free game: the store's own promo art as the background (darkened so text reads),
    FREE badge, store, end time, title and normal price. No art: the brand gradient."""
    e=cardkit.esc
    img=re.sub(r'["\\<>\s]','',str(g.get('image') or ''))
    bg=None
    if img.startswith(('http://','https://','file://')):     # the art fills the card, darkened on the text side
        bg=('linear-gradient(90deg,rgba(6,9,5,.94) 0%%,rgba(6,9,5,.78) 50%%,rgba(6,9,5,.30) 100%%),'
            'linear-gradient(0deg,rgba(6,9,5,.92) 0%%,rgba(6,9,5,0) 50%%),url("%s") center/cover no-repeat,#0a0d08')%img
    ends=('Ends '+central(g['ends']).replace(', ',' · ',1)) if g.get('ends') else 'Limited time'
    worth=('NORMALLY %s'%g['worth']) if g.get('worth') else 'FREE TO KEEP'
    body=('<div class="row"><div class="badge m">FREE</div><div class="kind">%s</div><div class="when">%s</div></div>'
          '<div style="font-weight:800;font-size:56px;line-height:1.1;margin:22px 0 26px;max-width:860px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">%s</div>'
          '<div class="box" style="max-width:720px"><div><div class="big">%s</div><div class="src m">KEEP IT FOREVER · CLAIM BEFORE IT ENDS</div></div>'
          '<div><div class="num grn m">$0</div></div></div>')%(e(g['store']),e(ends),e(g['title']),e(worth))
    return cardkit.page(body,'FREE GAMES','FREE TO KEEP',bg=bg,foot_left='%s · full game, no strings'%g['store'],foot_right='Claim link below')

def card_message(games, now, render=None):
    """(payload, files): the normal message with each game's card as its embed image (thumbnail dropped), or files=[]."""
    render=render or cardkit.render
    m=message(games,now); files=[]
    for i,(g,em) in enumerate(zip(games,m['embeds'])):
        name='free-game-%d.png'%(i+1)
        try: path=render(card_html(g),name)
        except Exception: path=None
        if not path: continue
        em.pop('thumbnail',None); em['image']={'url':'attachment://'+name}; files.append((name,path))
    return m,files

def send_batch(hook, games, now, send=deliver, render=None, post=None, env=None):
    """Picture cards when DISCORD_PICK_IMAGES=on; otherwise, or if the cards can't be made or were clearly refused, the
    text message. Returns True, False, or cardkit.UNSURE (sent but unconfirmed: no text fallback, so no double post)."""
    if cardkit.enabled(env):
        m,files=card_message(games,now,render)
        ok=files and (post or cardkit.post_files)(hook,with_ping(m),files)
        if ok: return ok
    return send(hook,message(games,now))

# --- run ------------------------------------------------------------------------------------------------------------
def run(hook, now=None, get=get_json, send=deliver, state_path=STATE_PATH, first_run_posts=False):
    """Post new games. With no saved memory (first run, or the cache was cleared) it only remembers what is live now,
    so old giveaways aren't posted again, unless first_run_posts is set."""
    now=now or dt.datetime.now(dt.timezone.utc); state=load_state(state_path)
    games,errors=collect(now,get)
    rep={'found':len(games),'new':0,'posted':0,'failed':0,'unsure':0,'seeded':0,'errors':errors}
    if state is None and not first_run_posts:
        if errors:      # don't save a half memory: the games of a feed that was down would all be posted next run
            print('No saved memory and a feed had a problem: nothing posted or remembered; the next run tries again.')
            return rep
        state={}
        for g in games: remember(g,state,now)
        rep['seeded']=len(games); save_state(state,now,state_path)
        print('No saved memory (first run, or the cache was cleared): remembered %d live game(s) without posting them. '
              'Run the workflow with "first_run_posts" ticked to post them instead.'%len(games))
        return rep
    state=state or {}
    new=[g for g in games if not posted(g,state)]
    new.sort(key=lambda g:(g['ends'] or now+dt.timedelta(days=365)))
    rep['new']=len(new)
    try:
        for i in range(0,len(new),10):
            batch=new[i:i+10]; ok=send_batch(hook,batch,now,send)
            if not ok: rep['failed']+=len(batch); continue
            for g in batch: remember(g,state,now)
            rep['posted']+=len(batch)
            if ok==cardkit.UNSURE:
                rep['unsure']+=len(batch)
                print('Discord did not confirm this post in time (it probably went through); counting it as posted so it '
                      'is not sent twice: '+', '.join(g['title'] for g in batch))
    finally: save_state(state,now,state_path)     # what was posted is always remembered, even if a later post fails
    return rep

def SAMPLE_GAMES(now):
    return [{'id':'s1','title':'Example Adventure','store':'Epic Games','worth':'$19.99','ends':now+dt.timedelta(days=6),'url':'https://store.epicgames.com/en-US/free-games','image':None},
            {'id':'s2','title':'Example Racer','store':'Steam','worth':'$9.99','ends':now+dt.timedelta(days=2),'url':'https://store.steampowered.com','image':None}]

def sample(now):
    """A clearly labelled SAMPLE message with made-up games, to check the layout. Records nothing."""
    m=message(SAMPLE_GAMES(now),now)
    for e in m['embeds']: e['title']='🧪 SAMPLE — '+e['title']
    m['content']='🧪 **Sample message with made-up games** — this is what real alerts look like.'
    return m

def main():
    hook=os.environ.get('DISCORD_WEBHOOK_URL')
    if not hook: sys.exit('DISCORD_WEBHOOK_URL is not set (add it under Settings → Secrets and variables → Actions)')
    if os.environ.get('MODE')=='sample':
        now=dt.datetime.now(dt.timezone.utc); m=sample(now); ok=False
        if cardkit.enabled():
            cm,files=card_message(SAMPLE_GAMES(now),now)
            for e,s in zip(cm['embeds'],m['embeds']): e['title']=s['title']
            cm['content']=m['content']; ok=bool(files) and cardkit.post_files(hook,with_ping(cm),files)
            print('sample cards:',len(files))
        ok=ok or deliver(hook,m); print('sample delivered' if ok else 'sample failed'); sys.exit(0 if ok else 1)
    rep=run(hook,first_run_posts=os.environ.get('FIRST_RUN_POSTS','off').lower() in ('on','true','1')); print(json.dumps(rep))
    why=failure(rep)
    if why: sys.exit('Run failed: '+why)

def failure(rep):
    """One plain-English line saying why the run should be marked failed, or '' when all went well."""
    why=[]
    if rep.get('failed'): why.append('%d new game(s) could not be posted to Discord (webhook deleted or refused?); they will be tried again next run'%rep['failed'])
    if rep.get('errors'): why.append('feed problem: '+'; '.join(rep['errors']))
    return ' | '.join(why)

if __name__=='__main__': main()
