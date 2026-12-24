"""Windows speech worker. Live input requires explicit consent at startup."""
import sys,pathlib,threading,time,ctypes,os
from ctypes import wintypes
from functools import partial
if __name__ == "__main__":
    # -I excludes the script directory. Only add this example's own directory.
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import urdu  # noqa: E402
from startup import live_requested  # noqa: E402
from assistant_mode import prompt  # noqa: E402
from openskydive.brain import loop  # noqa: E402
from assistant_mode import Assistant  # noqa: E402
from openskydive import cli  # noqa: E402
from openskydive.audio import windows_voice as v  # noqa: E402
from openskydive.audio.vad import rms_dbfs  # noqa: E402
from openskydive.brain.loop import Printer  # noqa: E402

mic,printer=v.mic_chunks,Printer.__call__
closing=threading.Event()
def log(s): print("::"+s,flush=True)
async def stream():
    import sounddevice as sd
    if os.getenv("SKY_MIC"):sd.default.device=(int(os.environ["SKY_MIC"]),None)
    then=0
    async for pcm,rate in mic():
        if time.monotonic()-then>.075:
            then=time.monotonic()
            log("level "+str(int(rms_dbfs(pcm))))
        yield pcm,rate
def show(self,msg):
    printer(self,msg)
    if "Press Y to allow" in msg:
        with open("CONOUT$","w",encoding="utf-8") as console:
            print(msg,file=console,flush=True)
        ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(),5)

def listen_for_stop(kill):
    sys.stdin.readline()
    closing.set()
    kill.trigger("Floating mic stopped")
async def run(args,cfg,brain,new_brain,voice_plan,out):
    if not sys.stdin.isatty():threading.Thread(target=listen_for_stop,args=(brain.killswitch,),daemon=True).start()
    assistant=Assistant(brain.provider,log)
    async def intelligent(text):
        return await assistant.perform(voice_plan,text)
    cls=type(brain.executor)
    orig=cls.execute
    async def execute(self,cmd,*a,**kw):
        result=await orig(self,cmd,*a,**kw)
        if result.error:log("failed "+str(result.error))
        else:log("action "+cmd.verb)
        if cmd.verb in {"move","click","double","drag","scroll","right"}:
            pos=wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pos)):
                log(f"point {pos.x} {pos.y}")
        return result
    cls.execute=execute
    from voice_session import listen as continuous_listen
    try:
        return await continuous_listen(args,cfg,brain,new_brain,intelligent,out,assistant.route,log)
    finally:
        cls.execute=orig
        if "engine" in globals() and hasattr(engine,"client"):
            await engine.client.aclose()


if __name__=="__main__":
    if sys.platform!="win32" or not live_requested(sys.argv[1:]):
        sys.exit("Use floating.py for offline preview.")
    v.listen=run
    v.mic_chunks=stream
    Printer.__call__=show
    loop.system_prompt=partial(prompt,loop.system_prompt)
    account=os.environ.pop("CLOUDFLARE_ACCOUNT_ID","")
    credential=os.environ.pop("CLOUDFLARE_API_TOKEN","")
    if not account or not credential:
        sys.exit("Configuration error: missing Cloudflare environment variables")
    engine=urdu.Cloudflare(account,lambda:credential)
    def cloud_stt(spec,cfg):
        return engine
    v.make_stt=cloud_stt
    sys.exit(cli.main(["run","--voice","--voice-loop","--live","--provider","chatgpt:","--stt","cloudflare:whisper","--stt-language","ur"]))
