"""Offline tests. No network, microphone, credentials or real input."""
import asyncio, unittest, sys
from continuous import Continuous
from openskydive.decide.local import LocalDecider
from assistant_mode import Assistant

async def audio(blocks):
    for n in blocks:
        data=(b"\x00\x20" if n>0 else b"\x00\x00")*480
        for _ in range(abs(n)):
            yield data,16000
            await asyncio.sleep(0)

class Test(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.applied=[];self.err=[];self.events=[];self.stops=[];self.answers=[]
        self.ai=Assistant(None,self.events.append)
        async def execute(t):
            self.applied.append(t)
        self.c=Continuous(self,LocalDecider(),self.ai.route,execute,self.stops.append,self.err.append,self.events.append)
    async def transcribe(self,pcm,rate):
        result=self.answers.pop(0)
        if callable(result):return await result()
        return result

    async def test_pause_and_long_speech(self):
        self.answers=["کروم","کھول دو","نوٹ","پیڈ کھولو"]
        await self.c.run(audio([16,-23,18,-65,760,-70]))
        self.assertEqual(self.applied,["Open Chrome","Open Notepad"])
        self.assertFalse(self.answers)
    async def test_order(self):
        release=asyncio.Event()
        async def first():
            await asyncio.wait_for(release.wait(),1)
            return "Notepad kholo"
        async def second():
            release.set()
            return "Chrome kholo"
        self.answers=[first,second]
        await self.c.run(audio([20,-68,20,-70]))
        self.assertEqual(self.applied,["Open Notepad","Open Chrome"])
    async def test_overlap(self):
        release=asyncio.Event()
        async def execute(t):
            self.applied.append(t)
            if t=="Open Chrome":await asyncio.wait_for(release.wait(),1)
        async def followup():
            self.assertEqual(self.applied,["Open Chrome"])
            release.set()
            return "Notepad kholo"
        self.c.execute=execute
        self.answers=["Chrome kholo",followup]
        await self.c.run(audio([20,-70,20,-65]))
        self.assertEqual(self.applied,["Open Chrome","Open Notepad"])
        self.assertFalse(self.stops)
    async def test_cancel_discards_queue(self):
        async def execute(t):
            self.applied.append(t)
            await asyncio.sleep(3)
        self.c.execute=execute
        self.answers=["Chrome kholo","Notepad kholo","cancel"]
        await self.c.run(audio([20,-65,20,-65,15,-60]))
        self.assertEqual(self.applied,["Open Chrome"])
        self.assertEqual(self.stops,[False])
    async def test_stop_overtakes_delay(self):
        async def slow():
            await asyncio.sleep(5)
            return "Chrome kholo"
        self.answers=[slow,"رک جاؤ"]
        await asyncio.wait_for(self.c.run(audio([20,-60,20,-60])),1)
        self.assertEqual(self.stops,[True])
        self.assertFalse(self.applied)
    async def test_incomplete(self):
        self.answers=["Chrome kholo aur"]
        await self.c.run(audio([18,-100]))
        self.assertFalse(self.applied)
        self.assertTrue(self.err)
    async def test_failed_segment(self):
        async def fail():raise RuntimeError("HTTP 429")
        self.answers=[fail,"Chrome kholo"]
        await self.c.run(audio([20,-22,20,-60]))
        self.assertFalse(self.applied)
        self.assertTrue(self.err)
    async def test_silence(self):
        await self.c.run(audio([-100]))
        self.assertFalse(self.applied or self.err or self.events.count("speech 1"))
    async def test_correction(self):
        self.answers=["Chrome kholo","no instead Notepad kholo"]
        await self.c.run(audio([20,-20,18,-80]))
        self.assertEqual(self.applied,["Open Notepad"])
    async def test_assistant(self):
        self.answers=["میرا جی میل کھولو اور اس کا ریپلائی لکھو"]
        await self.c.run(audio([30,-60]))
        self.assertEqual(len(self.applied),1)
        self.assertIn("جی میل",self.applied[0])

    async def test_explicit_cancel_clears_slow_audio(self):
        async def slow():
            await asyncio.sleep(5)
            return "Chrome kholo"
        self.answers=[slow,"cancel","Notepad kholo"]
        await asyncio.wait_for(self.c.run(audio([20,-60,20,-60,20,-60])),1)
        self.assertEqual(self.stops,[False])
        self.assertEqual(self.applied,["Open Notepad"])

    @unittest.skipUnless(sys.platform == "win32", "Windows overlay integration")
    async def test_windows_loop(self):
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from openskydive.safety.killswitch import KillSwitch
        import mic_worker as m,voice_session as w
        kill=KillSwitch()
        async def check(cmd,context):
            self.events.append("gate "+cmd.verb)
            return NS(action='allow')
        class Executor:
            def release_all(self):pass
            async def execute(inner,cmd,*a,**k):
                self.applied.append(cmd.verb)
                return NS(error=None)
        def brain():
            return NS(provider=None,executor=Executor(),gate=NS(check=check),decider=LocalDecider(),
                      interrupted=asyncio.Event(),killswitch=kill,interrupt=lambda _:self.fail('unexpected interrupt'))
        async def planner(text):
            self.assertIn("Open Chrome",text)
            self.applied.append("planned")
            await asyncio.sleep(.07)
            return NS(status="done",summary="ok",error=None)
        self.name="Synthetic"
        self.answers=["Chrome kholo","میرا جی میل کھولو اور اس کا ریپلائی لکھو","Notepad kholo"]
        args=NS(voice_file=None,voice_loop=True,voice_model=None)
        with patch.object(w,"packaged_apps",lambda:[]), patch.object(m.v,"make_stt",lambda *a:self), \
             patch.object(m.v,"mic_chunks",lambda:audio([20,-75]*3)),patch.object(m,"listen_for_stop",lambda k:None), \
             patch.object(m,"log",self.events.append):
            status=await m.run(args,NS(stt="fake"),brain(),brain,planner,self.events.append)
        self.assertEqual(status,0,self.events)
        self.assertEqual(self.applied,['open','planned','open'],self.events)
        self.assertEqual(self.events.count('gate open'),2)


    async def test_negative_request_never_reaches_planner(self):
        for text in ("Chrome mat kholo", "کروم مت کھولو", "do not open Chrome"):
            with self.subTest(text=text):
                self.assertEqual(await self.ai.route(text), "")

    async def test_queue_full(self):
        for n in range(7):
            self.c.parts=["Open Notepad"]
            self.c.finish()
        self.assertEqual(self.c.jobs.qsize(),6)
        self.assertIn("Queue full",self.err[0])

    async def test_unaddressed(self):
        class Deny:
            async def decide(self,questions,text):
                from types import SimpleNamespace
                return [SimpleNamespace(probability=.1)]
        self.c.gate.decider=Deny()
        self.answers=["Chrome kholo"]
        await self.c.run(audio([20,-60]))
        self.assertFalse(self.applied)
        self.assertIn("ignored",self.events)

if __name__=="__main__":unittest.main()
