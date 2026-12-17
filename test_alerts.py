import unittest, datetime as dt, http.client, json, os, tempfile, urllib.error
from unittest import mock
from pathlib import Path
import alerts as A

NOW=dt.datetime(2026,11,27,3,0,tzinfo=dt.timezone.utc)
def iso(d): return d.isoformat().replace('+00:00','Z')
EPIC={'data':{'Catalog':{'searchStore':{'elements':[
    {'id':'a1','title':'Hollow Knight','offerType':'BASE_GAME','price':{'totalPrice':{'fmtPrice':{'originalPrice':'$14.99'}}},
     'catalogNs':{'mappings':[{'pageSlug':'hollow-knight'}]},'keyImages':[{'type':'Thumbnail','url':'https://img/hk.png'}],
     'promotions':{'promotionalOffers':[{'promotionalOffers':[{'startDate':iso(NOW-dt.timedelta(days=1)),'endDate':iso(NOW+dt.timedelta(days=6)),'discountSetting':{'discountPercentage':0}}]}]}},
    {'id':'a2','title':'Next Week Game','promotions':{'promotionalOffers':[],'upcomingPromotionalOffers':[{'promotionalOffers':[{'startDate':iso(NOW+dt.timedelta(days=6)),'endDate':iso(NOW+dt.timedelta(days=13)),'discountSetting':{'discountPercentage':0}}]}]}},
    {'id':'a3','title':'Half Off Game','promotions':{'promotionalOffers':[{'promotionalOffers':[{'startDate':iso(NOW-dt.timedelta(days=1)),'endDate':iso(NOW+dt.timedelta(days=6)),'discountSetting':{'discountPercentage':50}}]}]}},
    {'id':'a4','title':'Some DLC','offerType':'DLC','promotions':{'promotionalOffers':[{'promotionalOffers':[{'startDate':iso(NOW-dt.timedelta(days=1)),'endDate':iso(NOW+dt.timedelta(days=6)),'discountSetting':{'discountPercentage':0}}]}]}},
]}}}}
GP=[{'id':11,'title':'Portal 2 (Steam) Giveaway','type':'Game','status':'Active','platforms':'PC, Steam','worth':'$9.99','end_date':'2026-11-30 23:59:00','open_giveaway_url':'https://gp/open/11','image':'https://gp/11.jpg'},
    {'id':12,'title':'Loot Pack','type':'DLC','status':'Active','platforms':'PC, Steam','worth':'N/A','end_date':'N/A'},
    {'id':13,'title':'Old Game (GOG) Giveaway','type':'Game','status':'Expired','platforms':'PC, GOG'},
    {'id':14,'title':'Hollow Knight (Epic Games) Giveaway','type':'Game','status':'Active','platforms':'PC, Epic Games Store','end_date':'N/A'}]
def get(url):
    if 'epicgames' in url: return EPIC
    return GP if 'platform=steam' in url else []

class Sources(unittest.TestCase):
    def test_epic_only_live_free_full_games(self):
        g=A.epic_games(EPIC,NOW); self.assertEqual([x['title'] for x in g],['Hollow Knight'])
        self.assertEqual(g[0]['url'],'https://store.epicgames.com/en-US/p/hollow-knight'); self.assertEqual(g[0]['worth'],'$14.99')
    def test_gamerpower_steam_games_only(self):
        g=A.gamerpower_games(GP,NOW); self.assertEqual([(x['title'],x['store']) for x in g],[('Portal 2','Steam')])
    def test_collect_survives_a_dead_feed(self):
        def bad(url):
            if 'epicgames' in url: raise OSError('down')
            return get(url)
        games,errors=A.collect(NOW,bad); self.assertEqual([x['title'] for x in games],['Portal 2']); self.assertEqual(errors,['Epic: OSError'])
    def test_unreadable_items_are_errors_not_silence(self):
        epic={'data':{'Catalog':{'searchStore':{'elements':EPIC['data']['Catalog']['searchStore']['elements']+[{'id':'x','promotions':['odd']}]}}}}
        errors=[]; g=A.epic_games(epic,NOW,errors)
        self.assertEqual([x['title'] for x in g],['Hollow Knight']); self.assertEqual(errors,['Epic: could not read 1 item(s) (AttributeError)'])
        errors=[]; A.gamerpower_games(GP+['junk'],NOW,errors,'GamerPower steam'); self.assertEqual(errors,['GamerPower steam: could not read 1 item(s) (AttributeError)'])
    def test_epic_with_no_free_game_is_an_error(self):
        empty={'data':{'Catalog':{'searchStore':{'elements':[]}}}}
        games,errors=A.collect(NOW,lambda u: empty if 'epicgames' in u else get(u))
        self.assertEqual([x['title'] for x in games],['Portal 2']); self.assertTrue(errors[0].startswith('Epic: 0 free games found'))
    def test_gamerpower_none_available_is_fine_but_junk_is_not(self):
        errors=[]; self.assertEqual(A.gamerpower_games({'status':0,'status_message':'No active giveaways'},NOW,errors),[]); self.assertEqual(errors,[])
        A.gamerpower_games({'oops':1},NOW,errors); self.assertEqual(len(errors),1)

class Run(unittest.TestCase):
    def setUp(self): self.d=tempfile.TemporaryDirectory(); self.state=Path(self.d.name,'s.json'); self.state.write_text('{}'); self.sent=[]
    def tearDown(self): self.d.cleanup()
    def send(self,hook,p): self.sent.append(p); return True
    def test_posts_once(self):
        r=A.run('H',NOW,get,self.send,self.state); self.assertEqual((r['found'],r['posted']),(2,2))
        titles=[e['title'] for e in self.sent[0]['embeds']]; self.assertEqual(titles,['🎮 FREE: Portal 2','🎮 FREE: Hollow Knight'])
        self.assertEqual(A.run('H',NOW+dt.timedelta(hours=3),get,self.send,self.state)['posted'],0); self.assertEqual(len(self.sent),1)
    def test_failed_delivery_retried_next_run(self):
        r=A.run('H',NOW,get,lambda h,p:False,self.state); self.assertEqual((r['posted'],r['failed']),(0,2))
        self.assertIn('2 new game(s) could not be posted',A.failure(r))
        self.assertEqual(A.run('H',NOW,get,self.send,self.state)['posted'],2)
    def test_posted_games_saved_even_when_a_later_post_fails(self):
        many=[dict(GP[0],id=100+i,title='Game %d (Steam) Giveaway'%i) for i in range(11)]
        g2=lambda u: EPIC if 'epicgames' in u else many if 'platform=steam' in u else []
        calls=[]
        def flaky(h,p): calls.append(p); return len(calls)==1      # first batch of 10 posts, the second is refused
        r=A.run('H',NOW,g2,flaky,self.state); self.assertEqual((r['posted'],r['failed']),(10,2))
        self.assertEqual(A.run('H',NOW,g2,self.send,self.state)['posted'],2)
    def test_failure_reasons(self):
        self.assertEqual(A.failure({'found':2,'failed':0,'errors':[]}),'')
        self.assertIn('feed problem: Epic: OSError',A.failure({'found':5,'failed':0,'errors':['Epic: OSError']}))
    def test_main_exits_non_zero_with_reason(self):
        env={'DISCORD_WEBHOOK_URL':'H','MODE':'run'}
        with mock.patch.dict(os.environ,env), mock.patch.object(A,'run',return_value={'found':3,'failed':1,'errors':[]}), mock.patch('builtins.print'):
            with self.assertRaises(SystemExit) as c: A.main()
        self.assertTrue(str(c.exception.code).startswith('Run failed: 1 new game(s) could not be posted'))
        with mock.patch.dict(os.environ,env), mock.patch.object(A,'run',return_value={'found':3,'failed':0,'errors':[]}), mock.patch('builtins.print'):
            A.main()                                                  # all good: no exit
    def test_end_date_change_does_not_repost(self):
        na=[dict(GP[0],end_date='N/A')]; dated=[dict(GP[0],end_date='2026-12-05 23:59:00')]
        A.run('H',NOW,lambda u: na if 'platform=steam' in u else EPIC if 'epicgames' in u else [],self.send,self.state)
        r=A.run('H',NOW,lambda u: dated if 'platform=steam' in u else EPIC if 'epicgames' in u else [],self.send,self.state)
        self.assertEqual((r['new'],len(self.sent)),(0,1))
        st=json.loads(self.state.read_text()); self.assertIn('gp:11',st); self.assertIn('Steam|portal2',st); self.assertIn('epic:a1',st)
    def test_old_memory_keys_still_count(self):
        self.state.write_text(json.dumps({'Steam|portal2|2026-11-30':NOW.isoformat(),'Epic Games|hollowknight|2026-12-03':NOW.isoformat()}))
        self.assertEqual(A.run('H',NOW,get,self.send,self.state)['new'],0); self.assertEqual(self.sent,[])
    def test_missing_memory_remembers_without_posting(self):
        self.state.unlink()
        with mock.patch('builtins.print'): r=A.run('H',NOW,get,self.send,self.state)
        self.assertEqual((r['seeded'],r['posted'],self.sent),(2,0,[]))
        self.assertEqual(A.run('H',NOW+dt.timedelta(hours=2),get,self.send,self.state)['posted'],0); self.assertEqual(self.sent,[])
    def test_missing_memory_override_posts(self):
        self.state.unlink(); self.assertEqual(A.run('H',NOW,get,self.send,self.state,first_run_posts=True)['posted'],2)
    def test_missing_memory_and_a_dead_feed_saves_nothing(self):
        def bad(url):
            if 'epicgames' in url: raise OSError('down')
            return get(url)
        self.state.unlink()
        with mock.patch('builtins.print'): r=A.run('H',NOW,bad,self.send,self.state)
        self.assertFalse(self.state.exists()); self.assertEqual((r['seeded'],self.sent),(0,[])); self.assertTrue(A.failure(r))
    def test_unconfirmed_post_counts_as_posted(self):
        with mock.patch('builtins.print') as pr: r=A.run('H',NOW,get,lambda h,p:A.cardkit.UNSURE,self.state)
        self.assertEqual((r['posted'],r['unsure'],r['failed']),(2,2,0)); self.assertIn('did not confirm',pr.call_args[0][0])
        self.assertEqual(A.run('H',NOW,get,self.send,self.state)['posted'],0); self.assertEqual(self.sent,[])
    def test_message_reads_well(self):
        A.run('H',NOW,get,self.send,self.state); d=self.sent[0]['embeds'][1]['description']
        self.assertIn('💰 Normally **$14.99**',d); self.assertIn('⏰ Free until **Wed Dec 2, 9:00 PM CST**',d)
        self.assertIn('👉 **[Claim it here](https://store.epicgames.com/en-US/p/hollow-knight)**',d); self.assertEqual(self.sent[0]['allowed_mentions'],{'parse':[]})
    def test_central_time(self):
        self.assertEqual(A.central(dt.datetime(2026,12,3,16,0,tzinfo=dt.timezone.utc)),'Thu Dec 3, 10:00 AM CST')
        self.assertEqual(A.central(dt.datetime(2026,7,3,16,0,tzinfo=dt.timezone.utc)),'Fri Jul 3, 11:00 AM CDT')
    def test_sample_is_labelled(self):
        m=A.sample(NOW); self.assertTrue(all(e['title'].startswith('🧪 SAMPLE') for e in m['embeds']))

import cardkit
class Cards(unittest.TestCase):
    G={'title':'Hollow <Knight> & Co','store':'Epic Games','worth':'$14.99','ends':NOW+dt.timedelta(days=6),'url':'https://e/hk','image':'https://img/hk.png'}
    def setUp(self): self.posts=[]; self.sent=[]
    def fake_render(self, page, name):
        p=Path(tempfile.mkdtemp(),name); p.write_bytes(b'\x89PNG'+b'0'*2000); self.pages.append(page); return str(p)
    pages=[]
    def post(self, hook, payload, files): self.posts.append((payload,files)); return True
    def send(self, hook, p): self.sent.append(p); return True

    def test_card_content_and_escaping(self):
        h=A.card_html(self.G)
        for s in ('FREE GAMES','FREE TO KEEP','Epic Games','NORMALLY $14.99','Ends Wed Dec 2 · 9:00 PM CST','Hollow &lt;Knight&gt; &amp; Co','url("https://img/hk.png")'): self.assertIn(s,h)
        self.assertNotIn('<Knight>',h)
    def test_no_art_uses_brand_background(self):
        h=A.card_html(dict(self.G,image=None)); self.assertNotIn('url(',h)
        self.assertNotIn('url(',A.card_html(dict(self.G,image='javascript:alert(1)')))
    def test_cards_on_attach_images(self):
        ok=A.send_batch('H',[self.G,dict(self.G,title='Portal 2')],NOW,self.send,self.fake_render,self.post,{'DISCORD_PICK_IMAGES':'on'})
        self.assertTrue(ok); self.assertEqual(self.sent,[]); payload,files=self.posts[0]
        self.assertEqual([n for n,_ in files],['free-game-1.png','free-game-2.png'])
        self.assertEqual(payload['embeds'][1]['image'],{'url':'attachment://free-game-2.png'}); self.assertNotIn('thumbnail',payload['embeds'][0])
    def test_falls_back_to_text(self):
        on={'DISCORD_PICK_IMAGES':'on'}
        self.assertTrue(A.send_batch('H',[self.G],NOW,self.send,lambda p,n:None,self.post,on))            # render failed
        self.assertTrue(A.send_batch('H',[self.G],NOW,self.send,self.fake_render,lambda h,p,f:False,on))  # upload refused
        self.assertEqual(len(self.sent),2); self.assertEqual(self.sent[0]['embeds'][0]['thumbnail'],{'url':'https://img/hk.png'})
        A.send_batch('H',[self.G],NOW,self.send,self.fake_render,self.post,{}); self.assertEqual((len(self.sent),len(self.posts)),(3,0))  # off by default
    def test_unconfirmed_card_gets_no_text_fallback(self):
        ok=A.send_batch('H',[self.G],NOW,self.send,self.fake_render,lambda h,p,f:cardkit.UNSURE,{'DISCORD_PICK_IMAGES':'on'})
        self.assertEqual(ok,cardkit.UNSURE); self.assertEqual(self.sent,[])
    def test_multipart_body(self):
        p=Path(tempfile.mkdtemp(),'a.png'); p.write_bytes(b'PNGDATA')
        body,ctype=cardkit.multipart({'embeds':[]},[('a.png',str(p))])
        self.assertTrue(ctype.startswith('multipart/form-data; boundary=')); self.assertIn(b'name="files[0]"; filename="a.png"',body); self.assertIn(b'PNGDATA',body)
    @unittest.skipUnless(cardkit.chrome(),'needs Chrome (present on GitHub runners)')
    def test_real_render(self):
        out=cardkit.render(A.card_html(dict(self.G,image=None)),'r.png'); self.assertTrue(out); self.assertEqual(Path(out).read_bytes()[:4],b'\x89PNG')

class Resp:
    status=200
    def __enter__(self): return self
    def __exit__(self,*a): return False
def opener(*outcomes):
    """Fake urlopen: each call raises the next exception or returns a 200 response. Records calls."""
    calls=[]
    def o(req,timeout):
        calls.append(req); x=outcomes[len(calls)-1]
        if isinstance(x,BaseException): raise x
        return Resp()
    o.calls=calls; return o
def http_error(code): return urllib.error.HTTPError('H',code,'x',{},None)

class NoDoublePosts(unittest.TestCase):
    def check(self, post):
        for lost in (TimeoutError(), ConnectionResetError(), http.client.RemoteDisconnected('x')):   # sent, answer lost
            o=opener(lost,Resp()); self.assertEqual(post(o),cardkit.UNSURE); self.assertEqual(len(o.calls),1)
        o=opener(urllib.error.URLError(ConnectionRefusedError()),Resp()); self.assertIs(post(o),True); self.assertEqual(len(o.calls),2)
        o=opener(http_error(502),Resp()); self.assertIs(post(o),True); self.assertEqual(len(o.calls),2)   # clear rejection: retried
        o=opener(http_error(404)); self.assertIs(post(o),False); self.assertEqual(len(o.calls),1)
    def test_deliver(self):
        self.check(lambda o: A.deliver('https://hook.invalid/x',{'embeds':[]},opener=o,sleep=lambda s:None))
    def test_post_files(self):
        p=Path(tempfile.mkdtemp(),'a.png'); p.write_bytes(b'PNG')
        self.check(lambda o: cardkit.post_files('https://hook.invalid/x',{'embeds':[]},[('a.png',str(p))],opener=o,sleep=lambda s:None))

if __name__=='__main__': unittest.main()


class DiscordSafeLinks(unittest.TestCase):
    def test_spaces_in_art_and_claim_links_are_escaped(self):
        import alerts
        e=alerts.embed({'title':'X','store':'Epic Games','url':'https://store.epicgames.com/en-US/p/x y',
                        'image':'https://cdn1.epicgames.com/offer/EGS_Some Game_2560x1440.jpg'})
        self.assertEqual(e['thumbnail']['url'],'https://cdn1.epicgames.com/offer/EGS_Some%20Game_2560x1440.jpg')
        self.assertEqual(e['url'],'https://store.epicgames.com/en-US/p/x%20y')
        self.assertNotIn(' ',e['description'].split('](')[1])

    def test_non_web_links_dropped_and_good_ones_untouched(self):
        import alerts
        self.assertIsNone(alerts.web_url('javascript:alert(1)'))
        self.assertIsNone(alerts.web_url(None))
        u='https://www.gamerpower.com/open/x?a=1&b=%20'
        self.assertEqual(alerts.web_url(u),u)

    def test_refusal_logs_code_and_reason_never_the_webhook(self):
        import alerts, io, urllib.error, contextlib
        def opener(req,timeout=30):
            raise urllib.error.HTTPError(req.full_url,400,'Bad',{},io.BytesIO(b'{"message":"Invalid Form Body","code":50035}'))
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertFalse(alerts.deliver('https://discord.com/api/webhooks/1/secret',{'embeds':[]},opener=opener,sleep=lambda s:None))
        self.assertIn('HTTP 400',out.getvalue()); self.assertIn('Invalid Form Body',out.getvalue())
        self.assertNotIn('secret',out.getvalue())
