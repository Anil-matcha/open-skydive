"""Windows speech worker. Live input requires explicit consent at startup."""
import sys,pathlib,threading,time,ctypes,os
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import urdu
from assistant_mode import Assistant
from openskydive import cli
from openskydive.audio import windows_voice as v
assistant=None
old_plan=v.local_plan
def plan(t):
    fast={'Scroll down':['press pagedown'],'Scroll up':['press pageup'],'Switch to next tab':['press ctrl+tab'],'Open new tab':['press ctrl+t']}
    if t in fast:return fast[t]
    return old_plan(t)
v.local_plan=plan
from openskydive.audio.vad import rms_dbfs
from openskydive.brain.loop import Printer
import win32gui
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
Printer.__call__=show
def listen_for_stop(kill):
    sys.stdin.readline()
    closing.set()
    kill.trigger("Floating mic stopped")
async def run(args,cfg,brain,new_brain,voice_plan,out):
    if not sys.stdin.isatty():threading.Thread(target=listen_for_stop,args=(brain.killswitch,),daemon=True).start()
    global assistant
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
            x,y=win32gui.GetCursorPos()
            log(f"point {x} {y}")
        return result
    cls.execute=execute
    from voice_session import listen as continuous_listen
    try:
        return await continuous_listen(args,cfg,brain,new_brain,intelligent,out,assistant.route,log)
    finally:
        cls.execute=orig
        if "engine" in globals() and hasattr(engine,"client"):
            await engine.client.aclose()
v.listen=run
v.mic_chunks=stream

if __name__=="__main__":
    account=os.environ.pop("CLOUDFLARE_ACCOUNT_ID","")
    credential=os.environ.pop("CLOUDFLARE_API_TOKEN","")
    if not account or not credential:
        sys.exit("Configuration error: missing Cloudflare environment variables")
    engine=urdu.Cloudflare(account,lambda:credential)
    v.make_stt=lambda spec,cfg:engine
    sys.exit(cli.main(["run","--voice","--voice-loop","--live","--provider","chatgpt:","--stt","cloudflare:whisper","--stt-language","ur"]))
