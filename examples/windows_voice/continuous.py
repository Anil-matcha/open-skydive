"""Concurrent speech segmentation, ordered transcription and serial dispatch."""
import asyncio
import re
import time
from collections import deque
from openskydive.audio.vad import EnergyVAD
from openskydive.audio.utterance import clean_transcript, is_stop
from openskydive.audio.voice import VoicePipeline, stt_failure_reason
from phrases import clean

CANCEL = {"cancel", "cancel it", "cancel that", "cancel all", "کینسل کرو", "منسوخ کرو", "رہنے دو"}
STOP = {"stop listening", "stop", "رک جاؤ", "روک دو", "سننا بند کرو", "رکو", "ruk jao"}
TAIL = re.compile(r"(?:^|\s)(?:and|then|and then|for|with|to|open|type|search for|please|اور|پھر|کے|کی|کا|میں|اگر|کہ|کو|پر|مجھے|کر کے|aur|phir|mujhe|mein|kar ke)$",re.I)
REPLACE = re.compile(r"^(?:cancel that and|no instead|نہیں اس کے بجائے|پچھلا کام روکو اور|cancel karo aur)[ ،,]+(.+)$",re.I)

def silence_needed(text):
    if TAIL.search(clean(text)) or text.endswith(("...", "…")):
        return 2.6
    if len(text.split()) <= 4 and re.search(r"(?:کھولو|کرو|کھول دو|kholo|karo|^open [\w ]+|^scroll (?:up|down))$",clean(text),re.I):
        return .82
    return 1.4

class Continuous:
    def __init__(self, engine, decider, route, execute, interrupt, report, log):
        self.engine=engine
        self.gate=VoicePipeline(engine,decider,partial_every_s=None)
        self.route,self.execute,self.interrupt=route,execute,interrupt
        self.report,self.log=report,log
        self.jobs=asyncio.Queue(6)
        self.limit=asyncio.Semaphore(2)
        self.pending=deque()
        self.clock=0.
        self.active=False
        self.parts=[]
        self.last_end=0.
        self.worker=None
        self.current=None
        self.closed=False
        self.bad=False
        self.count=0
        self.epoch=0

    async def recognize(self,pcm,rate):
        async with self.limit:
            self.count+=1
            self.log("decoding "+str(self.count))
            try:
                return clean_transcript(await self.engine.transcribe(pcm,rate))
            except Exception as exc:
                self.report(stt_failure_reason(exc))
                return None
            finally:
                self.count-=1
                self.log("decoding "+str(self.count))

    async def cancel(self,stop=False):
        self.epoch+=1
        self.parts.clear()
        self.bad=False
        while not self.jobs.empty():
            self.jobs.get_nowait()
            self.jobs.task_done()
        self.log("queued 0")
        old=list(self.pending)
        self.pending.clear()
        for _,_,future,_ in old:future.cancel()
        self.interrupt(stop)
        if old:await asyncio.gather(*(item[2] for item in old),return_exceptions=True)
        if self.current:
            self.current.cancel()
            await asyncio.gather(self.current,return_exceptions=True)
        self.closed=stop
        self.log("cancelled")

    async def consume(self):
        while True:
            text,start=await self.jobs.get()
            self.log("queued "+str(self.jobs.qsize()))
            try:
                if time.monotonic()-start>120:
                    self.report("Queued request expired. Please repeat it.")
                    continue
                self.current=asyncio.create_task(self.dispatch(text))
                await self.current
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():raise
            except Exception as exc:
                self.report(stt_failure_reason(exc))
            finally:
                self.current=None
                self.log("busy 0")
                self.jobs.task_done()

    async def dispatch(self,text):
        self.log("busy 1")
        task=await self.route(text)
        if task=="stop listening":
            self.closed=True
            self.interrupt(True)
            return
        if not task or self.closed:return
        prob,_=await self.gate._addressed(task)
        if prob is None or prob<.5:
            self.log("ignored")
            return
        await self.execute(task)

    def finish(self):
        text=" ".join(self.parts)
        self.parts.clear()
        bad,self.bad=self.bad,False
        if bad or not text:return
        if silence_needed(text)>2:
            self.report("Incomplete request. Please repeat the full instruction.")
            return
        if self.jobs.full():
            self.report("Queue full. Repeat the request after the current task.")
            return
        self.log("text "+text)
        self.jobs.put_nowait((text,time.monotonic()))
        self.log("queued "+str(self.jobs.qsize()))

    async def collect(self,final=False):
        # A stop must not wait behind a slower, earlier HTTP response.
        for item in list(self.pending):
            start,end,future,generation=item
            if not future.done() or generation!=self.epoch:continue
            raw=future.result() or ""
            word=clean(raw).casefold()
            if word in CANCEL or word in STOP or is_stop(raw):
                await self.cancel(word not in CANCEL)
                return
            replacement=REPLACE.fullmatch(clean(raw))
            if replacement:
                await self.cancel()
                self.parts=[replacement[1]]
                self.last_end=end
                return
        while self.pending and self.pending[0][2].done():
            start,end,future,generation=self.pending.popleft()
            if generation!=self.epoch:continue
            if (self.parts or self.bad) and start-self.last_end>=silence_needed(" ".join(self.parts)):
                self.finish()
            self.last_end=end
            raw=future.result()
            if not raw:
                self.bad=True
                if raw=="":self.report("No speech recognized. Please repeat.")
            elif len(self.parts)>=64:
                self.bad=True
                self.report("Request too long. Please pause and repeat.")
            else:
                self.parts.append(" ".join(raw.split()))
                self.log("preview "+" ".join(self.parts)[-180:])
        if (self.parts or self.bad) and not self.active and not self.pending:
            if final or self.clock-self.last_end>=silence_needed(" ".join(self.parts))+.10:
                self.finish()

    def send(self,pcm,rate,silence):
        if len(self.pending)>=10:
            raise RuntimeError("Transcription backlog. Session stopped to prevent stale actions.")
        start=max(0,self.clock-len(pcm)/(2*rate))
        future=asyncio.create_task(self.recognize(pcm,rate))
        self.pending.append((start,self.clock-silence,future,self.epoch))

    async def run(self,source):
        self.worker=asyncio.create_task(self.consume())
        vad=None
        try:
            async for pcm,rate in source:
                if self.closed:break
                if vad is None:vad=EnergyVAD(rate=rate,hangover_ms=420,max_utterance_s=16)
                self.clock+=len(pcm)/(2*rate)
                for ev in vad.feed(pcm):
                    if ev.kind=="start":
                        self.active=True
                        self.log("speech 1")
                    elif ev.kind=="end":
                        self.active=False
                        self.log("speech 0")
                        silence=0 if len(ev.pcm)>=rate*32 else .42
                        self.send(ev.pcm,rate,silence)
                await self.collect()
                if self.worker.done():self.worker.result()
            if self.closed:return
            if vad:
                for ev in vad.flush():self.send(ev.pcm,rate,0)
            self.active=False
            while self.pending and not self.closed:
                if not self.pending[0][2].done():
                    await asyncio.wait([r[2] for r in self.pending if not r[2].done()],return_when=asyncio.FIRST_COMPLETED)
                await self.collect(final=True)
            if not self.closed:
                await self.collect(final=True)
                await self.jobs.join()
        finally:
            self.closed=True
            tasks=[self.worker]+[item[2] for item in self.pending]
            if self.current:tasks.append(self.current)
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.log("speech 0")
            self.log("busy 0")
