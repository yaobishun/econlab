"""Acceptance tests for docs/multi-model-review.md §A (official agy CLI wrapper), with a stand-in executable."""
import base64,json,os,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import gemini_cli as g
FAKE=str(Path(__file__).with_name('fake_agy.py'))
SCHEMA={'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}
PNG='data:image/png;base64,'+base64.b64encode(b'\x89PNG fake').decode()


def alive(pid):
    if os.name=='nt':
        import subprocess
        return str(pid) in subprocess.run(['tasklist','/FI',f'PID eq {pid}','/NH'],capture_output=True,text=True,errors='replace').stdout
    try:os.kill(pid,0);return True
    except OSError:return False


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(ignore_cleanup_errors=True);self.addCleanup(self.tmp.cleanup);self.log=Path(self.tmp.name)/'log.json'

    def env(self,mode='ok',**extra):return patch.dict(os.environ,{'ECONLAB_AGY_BIN':FAKE,'FAKE_AGY':mode,'FAKE_AGY_LOG':str(self.log),**extra})

    def call(self,mode='ok',**k):
        with self.env(mode):return g.ask(k.pop('prompt','审核 $x$'),SCHEMA,**k)

    def logged(self):return json.loads(self.log.read_text(encoding='utf-8'))

    def fails(self,kind,mode,**k):
        with self.assertRaises(g.GeminiError) as e:self.call(mode,**k)
        self.assertEqual(e.exception.kind,kind,str(e.exception));self.assertRegex(str(e.exception),'[一-鿿]');return str(e.exception)

    def test_answer_prompt_and_command(self):
        seen=[];long='长'*60000
        with patch.dict(os.environ,{'MY_API_KEY':'x','HTTPS_PROXY':'http://127.0.0.1:1'}):
            r=self.call(prompt=long,model='gemini-4-carbon-high',on_text=seen.append,deny_roots=[str(Path(self.tmp.name))],images=[{'page':3,'url':PNG}])
        self.assertEqual(r['answer'],{'text':'复算 $\\alpha$','n':1});self.assertEqual(r['model'],'gemini-4-carbon-high');self.assertEqual(r['usage'],{'total_tokens':9})
        self.assertEqual(seen[-1],'第一第二')
        l=self.logged();a=l['argv'];self.assertTrue(l['prompt'].startswith(long));self.assertEqual(l['event'],'user');self.assertEqual(l['rest'].strip(),'')
        self.assertIn('page-3.png',l['prompt'][len(long):]);self.assertIn('page-3.png',l['files']);self.assertEqual(l['secret_env'],[])
        self.assertFalse(any(len(x)>8000 for x in a));self.assertEqual(a[a.index('--model')+1],'gemini-4-carbon-high')
        for flag in ('--input-format','--output-format','--json-schema','--disable-slash-commands','--settings'):self.assertIn(flag,a)
        self.assertNotIn('--dangerously-skip-permissions',a)
        deny=json.loads(a[a.index('--settings')+1])['permissions']['deny'];root='read_file('+Path(self.tmp.name).resolve().as_posix()+')'
        for rule in ('command(*)','write_file(*)','read_url(*)','execute_url(*)','mcp(*)',root):self.assertIn(rule,deny)
        self.assertFalse(Path(l['cwd']).exists())

    def test_no_images_leaves_prompt_unchanged(self):
        self.call(prompt='只有文字');self.assertEqual(self.logged()['prompt'],'只有文字')

    def test_failures_are_classified(self):
        self.assertIn('RESOURCE_EXHAUSTED',self.fails('quota','quota'));self.fails('login','login')
        self.assertLess(len(self.fails('protocol','crash')),700);self.fails('protocol','nostruct')
        self.assertFalse(Path(self.logged()['cwd']).exists())

    def test_non_json_lines_are_ignored(self):self.assertEqual(self.call('garbage')['answer'],{'x':1})

    def test_isolation_audit(self):
        self.assertEqual([t for t in self.call('inside',images=[{'page':3,'url':PNG}])['tools'] if t=='read_file'],['read_file']*2)
        self.assertEqual(self.call('inside',images=[{'page':3,'url':PNG},{'page':4,'url':PNG}])['pages_opened'],[3]);self.assertEqual(self.call(images=[{'page':3,'url':PNG}])['pages_opened'],[])
        self.call('outside_failed')
        t=time.time();self.assertIn('read_file',self.fails('isolation','outside'));self.assertIn('search_web',self.fails('isolation','web'));self.assertLess(time.time()-t,20)

    def test_cancel_and_timeout_kill_the_process_tree(self):
        class Stop(Exception):pass
        start=time.time();marker=Path(str(self.log)+'.child')
        def check():
            if marker.exists() and marker.read_text():raise Stop('cancelled')
        with self.assertRaises(Stop):self.call('sleep',check=check)
        self.assertLess(time.time()-start,20);time.sleep(1)
        self.assertFalse(alive(int(marker.read_text())));self.assertFalse(alive(self.logged()['pid']))
        self.assertFalse(Path(self.logged()['cwd']).exists())
        self.fails('timeout','sleep',timeout=3)

    def test_bad_input(self):
        for images in ([{'page':0,'url':PNG}],[{'page':True,'url':PNG}],[{'page':1,'url':'http://x/a.png'}],[{'page':1,'url':PNG},{'page':1,'url':PNG}],[{'page':1,'url':'data:image/png;base64,%%%'}]):
            with self.subTest(images=images),self.assertRaises(ValueError):self.call(images=images)
        with self.assertRaises(ValueError):self.call(deny_roots=[tempfile.gettempdir()])

    def test_callback_errors_do_not_break_the_call(self):
        def bad(t):raise RuntimeError('ui')
        self.assertTrue(self.call(on_text=bad)['answer'])

    def test_status_models_limits(self):
        with self.env():
            s=g.status(force=True);self.assertEqual((s['available'],s['connected'],s['error']),(True,True,''));self.assertIn('1.5.27',s['version'])
            self.assertEqual([(x['id'],x['remaining_percent'],x['reset_time']) for x in s['limits']],[('gemini-weekly',69.3,'2026-12-13T02:06:41Z'),('gemini-5h',86.0,None)])
            self.assertEqual([m['model'] for m in g.models()],['gemini-4-neon-high','gemini-4-carbon-high']);self.assertEqual(g.models()[0]['name'],'Gemini 4 Neon (High)')
        with self.env('login'):
            self.assertTrue(g.status()['connected'])                         # cached
            s=g.status(force=True);self.assertEqual((s['available'],s['connected']),(True,False));self.assertTrue(s['error'])
        with patch.dict(os.environ,{'ECONLAB_AGY_BIN':str(self.log)+'.none'}):
            s=g.status(force=True);self.assertEqual((s['available'],s['connected']),(False,False))
            with self.assertRaises(g.GeminiError) as e:g.executable()
            self.assertEqual(e.exception.kind,'missing')

    def test_concurrent_calls(self):
        got=[]
        with self.env():
            ts=[threading.Thread(target=lambda:got.append(g.ask('x',SCHEMA)['answer']['n'])) for _ in range(4)]
            for t in ts:t.start()
            for t in ts:t.join(60)
        self.assertEqual(got,[1]*4)


if __name__=='__main__':unittest.main()
