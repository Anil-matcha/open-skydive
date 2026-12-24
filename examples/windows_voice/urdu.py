"""Cloudflare Whisper transcription for the optional Windows voice overlay."""
import sys, io, wave, base64, asyncio, re, time
import httpx

class Cloudflare:
    name = "Cloudflare Whisper Turbo (Urdu)"
    last_ms = 0
    def __init__(self, account, secret, transport=None):
        if not re.fullmatch("[0-9a-fA-F]{32}",account):
            raise ValueError("Cloudflare account ID invalid")
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/openai/whisper-large-v3-turbo"
        self.secret, self.transport = secret, transport
    async def transcribe(self, pcm, rate):
        if not pcm: return ""
        if len(pcm)>rate*2*60: raise ValueError("Command longer than 60 seconds")
        start=time.monotonic()
        buf=io.BytesIO()
        with wave.open(buf,"wb") as w:
            w.setparams((1,2,rate,0,"NONE","NONE"))
            w.writeframes(pcm)
        body=dict(audio=base64.b64encode(buf.getvalue()).decode(),language="ur",task="transcribe",initial_prompt="یہ کمپیوٹر کے لیے اردو ہدایات ہیں۔ ایپ کے نام انگریزی میں ہو سکتے ہیں۔ کھولو، بند کرو، تلاش کرو، لکھو۔")
        if not hasattr(self,'client'):
            self.client=httpx.AsyncClient(timeout=20,trust_env=False,transport=self.transport,limits=httpx.Limits(keepalive_expiry=90))
        try:
            r=await self.client.post(self.url,headers={"Authorization":"Bearer "+self.secret()},json=body,follow_redirects=False)
        except httpx.HTTPError:
            raise RuntimeError("Cloudflare connection failed") from None
        self.last_ms=(time.monotonic()-start)*1000
        if r.status_code!=200: raise RuntimeError(f"Cloudflare HTTP {r.status_code}")
        try:
            reply=r.json()
        except ValueError:
            raise RuntimeError("Invalid transcription response") from None
        if not isinstance(reply,dict) or not reply.get("success") or not isinstance(reply.get("result"),dict) or not isinstance(reply["result"].get("text"),str):
            raise RuntimeError("Cloudflare transcription rejected")
        return reply["result"]["text"].strip()

def selftest():
    import json
    def receive(req):
        assert req.url.host=="api.cloudflare.com"
        b=json.loads(req.content)
        assert b["language"]=="ur"
        with wave.open(io.BytesIO(base64.b64decode(b["audio"]))) as w:
            assert w.getframerate()==16000 and w.getnframes()==16000
        return httpx.Response(200,json={"success":True,"result":{"text":"ٹھیک"}})
    stub=Cloudflare("0"*32,lambda:"mock",httpx.MockTransport(receive))
    assert asyncio.run(stub.transcribe(bytes(32000),16000))=="ٹھیک"
    asyncio.run(stub.client.aclose())
    print("Offline mock OK")

if __name__=="__main__":
    if sys.argv[1:]==["--selftest"]:
        selftest()
        sys.exit(0)
