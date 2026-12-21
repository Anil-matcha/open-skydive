"""Optional Windows microphone overlay. Start with python floating.py in a configured environment."""
import tkinter as tk
from tkinter import messagebox, simpledialog
from ctypes import wintypes
import subprocess as sp,sys,os,pathlib,queue,threading,re,ctypes
from phrases import display
from startup import live_requested

if sys.platform != "win32":
    sys.exit("The floating microphone requires Windows.")
live = live_requested(sys.argv[1:])
D=pathlib.Path(__file__).resolve().parent
e=os.environ
kernel=ctypes.WinDLL("kernel32",use_last_error=True)
kernel.CreateMutexW.restype=wintypes.HANDLE
mutex=kernel.CreateMutexW(None,False,"Local\\OpenSkydiveUrduFloating")
if not mutex or ctypes.get_last_error()==183:sys.exit("Cannot start a second microphone overlay.")
user32 = ctypes.windll.user32
user32.GetParent.restype=wintypes.HWND
user32.GetParent.argtypes=[wintypes.HWND]
user32.GetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int]
user32.SetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int,wintypes.LONG]
user32.SetProcessDPIAware()
w=tk.Tk(); w.title("OpenSkydive Urdu Mic")
key="#010203";bg="#142033";mint="#5de5bc";white="#f6f8fd"
def floatwin(h):
    h.overrideredirect(True);h.attributes("-topmost",True);h.config(bg=key);h.attributes("-transparentcolor",key)
floatwin(w)
c=tk.Canvas(w,width=250,height=50,bg=key,highlightthickness=0);c.pack()
x=(w.winfo_screenwidth()-250)//2;y=12
def place():
    w.geometry(f"+{x}+{y}")
    tip.geometry(f"+{max(0,min(x-55,w.winfo_screenwidth()-360))}+{y+54 if y< w.winfo_screenheight()-210 else y-150}")
tip=tk.Toplevel(w);floatwin(tip);tip.withdraw()
panel=tk.Frame(tip,bg=bg,padx=13,pady=7);panel.pack()
label=tk.Label(panel,bg=bg,fg=white,wraplength=330,font=("Segoe UI",11),justify="center");label.pack()
place()
timer=None
def note(t,ms=6500):
    global timer
    if timer:w.after_cancel(timer)
    label.config(text=t[:230]);tip.deiconify();tip.lift();timer=w.after(ms,tip.withdraw)
def point(a,b):
    p=tk.Toplevel(w);floatwin(p);p.geometry(f"68x68+{max(0,a-34)}+{max(0,b-34)}")
    cv=tk.Canvas(p,width=68,height=68,bg=key,highlightthickness=0);cv.pack()
    cv.create_oval(10,10,58,58,outline=bg,width=6);cv.create_oval(10,10,58,58,outline=mint,width=3)
    p.update_idletasks()
    h=wintypes.HWND(user32.GetParent(wintypes.HWND(p.winfo_id())))
    user32.SetWindowLongW(h,-20,user32.GetWindowLongW(h,-20)|0x20|0x08000000)
    p.after(720,p.destroy)
q=queue.Queue();proc=None;state="Mic off";last="Click to start live control." if live else "Offline preview. No microphone or desktop control.";bars=[3]*7
streaming=speaking=busy=False
queued=decoding=0
def draw():
    c.delete("all")
    c.create_oval(1,1,49,49,fill=bg,outline=bg);c.create_oval(201,1,249,49,fill=bg,outline=bg);c.create_rectangle(25,1,225,49,fill=bg,outline=bg)
    color="#ff887a" if state in ("Error","Stopping","Blocked") else "#ffc568" if state in ("Transcribing","Working","Starting","Confirm") else mint if proc else "#afc4df"
    c.create_oval(7,7,43,43,fill=color,outline="")
    if proc:c.create_rectangle(19,19,31,31,fill=bg,outline="")
    else:
        c.create_line(25,17,25,24,fill=bg,width=7,capstyle="round")
        c.create_arc(17,14,33,31,start=180,extent=180,style="arc",width=2,outline=bg)
        c.create_line(25,30,25,35,fill=bg,width=2)
    if proc and streaming and state!="Stopping":
        title="Hearing you" if speaking else "Listening"
        sub=state if state in ("Paused","Error","Confirm","Blocked","Thinking") else ("Working" if busy else "Ready")
        if decoding:sub="Working + STT" if busy else "Transcribing"
        if queued:sub+=f"  +{queued}"
        c.create_text(52,16,text=title,anchor="w",fill=mint,font=("Segoe UI",9,"bold"))
        c.create_text(52,33,text=sub,anchor="w",fill=white,font=("Segoe UI",8))
    else:
        c.create_text(53,24,text=state,anchor="w",fill=white,font=("Segoe UI",9,"bold"))
    for i,h in enumerate(bars):c.create_line(171+i*6,25-h,171+i*6,25+h,width=3,fill=color,capstyle="round")
    c.create_text(229,24,text="×",font=("Segoe UI",16),fill="#b3c8dd")
def reader(p):
    for line in p.stdout:q.put(line.strip())
    q.put(("end",p.wait()))
def close_overlay():
    if proc:
        toggle()
        w.after(150, close_overlay)
    else:
        w.destroy()

def toggle():
    global proc,state,last
    if proc:
        if state!="Stopping":
            state="Stopping";draw()
            try:proc.stdin.write("stop\n");proc.stdin.flush()
            except OSError:pass
        return
    if not live:
        event("::preview ٹیسٹ")
        return
    if not all(e.get(key) for key in ("CLOUDFLARE_ACCOUNT_ID","CLOUDFLARE_API_TOKEN")):
        messagebox.showerror("Speech settings","Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN before starting the overlay.",parent=w)
        return
    answer=simpledialog.askstring("Live voice control","Microphone clips go to Cloudflare, including nearby speech.\nCodex may receive transcripts and screen images.\nMouse and keyboard actions are real. Press Esc twice to stop.\n\nType live to start or cancel to stay offline.",parent=w)
    if answer!="live":return
    info=sp.STARTUPINFO();info.dwFlags=sp.STARTF_USESHOWWINDOW;info.wShowWindow=0
    proc=sp.Popen([str(pathlib.Path(sys.executable).with_name("python.exe")),"-I","-B","-u","-X","utf8",str(D/"mic_worker.py"),"--cloudflare","--live"],stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.STDOUT,text=True,encoding="utf-8",errors="replace",creationflags=sp.CREATE_NEW_CONSOLE,startupinfo=info)
    state="Starting";last="Starting microphone";note(last,1700);draw()
    threading.Thread(target=reader,args=(proc,),daemon=True).start()
    proc.stdin.write(answer+"\n");proc.stdin.flush()
def event(t):
    global state,proc,last,bars,streaming,speaking,busy,queued,decoding
    if isinstance(t,tuple):
        streaming=speaking=busy=False;queued=decoding=0
        proc=None;bars=[3]*7;state="Error" if t[1] else "Mic off"
        if t[1]:note(last)
        draw();return
    if state=="Stopping":return

    if t.startswith("::level "):
        streaming=True
        db=int(t.split()[1]);bars=bars[1:]+[max(2,min(15,int((db+63)/3)))]
        if state=="Starting":state="Listening";note("Mic on • Speak now",2200)
    elif t.startswith("::speech "):speaking=t.endswith("1")
    elif t.startswith("::decoding "):decoding=int(t.split()[1])
    elif t.startswith("::busy "):
        busy=t.endswith("1")
        if state not in ("Error","Blocked"):state="Working" if busy else "Listening"
    elif t.startswith("::queued "):queued=int(t.split()[1])
    elif t=="::cancelled":state="Listening";note("Cancelled • queue cleared",2000)
    elif t.startswith("::preview "):
        r,u=display(t[10:]);last=r[-95:]+"\n"+u[-95:];note(last,4500)
    elif t=="::text":state="Listening";note("No speech recognized. Try again.")
    elif t.startswith("::text "):
        r,u=display(t[7:])
        last=r[-95:]+"\n"+u[-95:];note(last,7000);state="Checking"
    elif t=="::checking":state="Thinking"
    elif t=="::ignored":state="Listening";note(last[:145]+"\nNot recognized as a command",5500)
    elif t.startswith("::action "):
        state="Listening";note(last[:145]+"\nAction: "+t[9:].title(),4500)
    elif t.startswith("::failed ") or "Command stopped:" in t:
        state="Blocked";note(t.replace("::failed ","Action failed: "),8500)
    elif "Heard (" in t:state="Working"
    elif "interrupted: waiting" in t:state="Paused";note("Manual input detected. Waiting for idle.")
    elif re.search(r"\] turn \d+: frame",t):state="Working"
    elif "REFUSED " in t:state="Blocked";note("Action blocked by the safety check.")
    elif "Verified text in" in t:note("Text verified in Notepad.")
    elif "Interrupted by user" in t:state="Paused";note("Paused by mouse or keyboard input",3500)
    elif "unfinished request" in t:state="Listening";note("Please finish the command")
    elif t.startswith("::point "):point(*map(int,t.split()[1:]))
    elif "Planning:" in t:state="Working"
    elif "Press Y to allow" in t:state="Confirm";note(t,15000)
    elif "say: " in t or "Result:" in t:
        answer=t.split("say: ")[-1].split("Result:")[-1].strip();note(answer if not re.search("[\u0900-\u097f]",answer) else "Response received");state="Listening"
    elif "Listening..." in t:state="Listening"
    elif re.search("failed:|error:|unavailable:|refusing|refused|no approval|incomplete command",t,re.I):
        last=t[:175];state="Error";note(last,9500)
    draw()
def poll():
    try:
        while not q.empty():event(q.get_nowait())
    finally:w.after(60,poll)
def down(ev):
    global orig
    orig=ev.x_root,ev.y_root,x,y
def drag(ev):
    global x,y
    if 44<orig[0]-orig[2]<211:
        x=max(0,min(w.winfo_screenwidth()-250,orig[2]+ev.x_root-orig[0]))
        y=max(0,min(w.winfo_screenheight()-54,orig[3]+ev.y_root-orig[1]));place()
def up(ev):
    if abs(ev.x_root-orig[0])+abs(ev.y_root-orig[1])>5:return
    if ev.x<46:toggle()
    elif ev.x>213:
        if proc:toggle()
        else:w.destroy()
    else:note(last)
c.bind("<Button-1>",down);c.bind("<B1-Motion>",drag);c.bind("<ButtonRelease-1>",up)
def choose(ev):
    if not live:return
    if proc:
        note("Stop the microphone first.");return
    import sounddevice as sd
    menu=tk.Menu(w,tearoff=False)
    def pick(i,name):
        if i is None:e.pop("SKY_MIC",None)
        else:e["SKY_MIC"]=str(i)
        note("Mic: "+name)
    menu.add_command(label="Windows default",command=lambda:pick(None,"Default"))
    for i,d in enumerate(sd.query_devices()):
        if d["hostapi"]==0 and d["max_input_channels"]:
            menu.add_command(label=d["name"],command=lambda i=i,n=d["name"]:pick(i,n))
    menu.tk_popup(ev.x_root,ev.y_root)
c.bind("<Button-3>",choose)
c.config(cursor="hand2");draw();poll()
if not live:state="Offline preview"
draw()
note("Click mic to start  •  Drag to move" if live else last,4000)
w.protocol("WM_DELETE_WINDOW", close_overlay)
w.mainloop()
