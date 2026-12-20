import re,unicodedata
apps={'Notepad':'نوٹ پیڈ|نوٹپیڈ|نوٹ پڈ|نوٹ پد|notepad|note pad','Calculator':'کیلکولیٹر|کیلکیولیٹر|calculator|calc','Chrome':'کروم|گوگل کروم|chrome|google chrome','Paint':'پینٹ|paint','File Explorer':'فائل ایکسپلورر|file explorer','Edge':'ایج|edge|microsoft edge','Firefox':'فائر فاکس|firefox'}
words='کھولو:kholo کھول:khol دو:do کریں:karein کرو:karo کر:kar دیں:dein کھولیں:kholein کھولنا:kholna چلا:chala چلاؤ:chalao کلک:click بند:band اوپر:upar نیچے:neeche سکرول:scroll اسکرول:scroll پر:par میں:mein فائل:file فائلیں:files نیا:naya نئی:nayi ٹیب:tab لکھو:likho لکھ:likh لکھیں:likhein تلاش:talaash سرچ:search اور:aur پھر:phir اب:ab یہ:yeh وہ:woh دکھاؤ:dikhao دکھا:dikha دائیں:daayein بائیں:baayein پلیز:please ذرا:zara مجھے:mujhe تم:tum کیا:kya ہے:hai ہیں:hain میرا:mera میری:meri آواز:awaaz سن:sun رہا:raha ہو:ho کیسے:kaise ٹھیک:theek السلام:assalam علیکم:alaikum سلام:salaam کمپیوٹر:computer سکرین:screen اسکرین:screen پہ:pe یوٹیوب:YouTube ویڈیو:video گوگل:Google چلائیں:chalayein واپس:wapas اگلا:agla ونڈو:window کریں:karein ایک:ek کو:ko اس:is یہاں:yahan دباؤ:dabao روک:rok رک:rukh جاؤ:jao نہیں:nahin مت:mat اوپن:open سٹارٹ:start'
roman=dict(s.split(':') for s in words.split())
for name,alts in apps.items():
    for a in alts.split('|'):
        if not a.isascii():roman[a]=name
reverse={v.lower():k for k,v in roman.items()}
chars=dict(zip('اآبپتٹثجچحخدڈذرڑزژسشصضطظعغفقکگلمنںوہھءیئےةؤ','a aa b p t t s j ch h kh d d z r r z zh s sh s z t z a gh f q k g l m n n o h h i i i e h o'.split()))
hindi=dict(zip('अआइईउऊएऐओऔकखगघचछजझटठडढणतथदधनपफबभमयरलवशषसहािीुूेैोौंँ़्','ا آ ا ای ا او اے اے او او ک کھ گ گھ چ چھ ج جھ ٹ ٹھ ڈ ڈھ ن ت تھ د دھ ن پ ف ب بھ م ی ر ل و ش ش س ہ ا ِ ی ُ و ے ے و و ں ں ~ ~'.split()))
def clean(t):
    return re.sub(r'\s+',' ',re.sub('[\u064b-\u065f\u200c\u200d]','',unicodedata.normalize('NFKC',t).translate(str.maketrans('كيى','کیی')))).strip(' .!?؟۔،,')
def display(t):
    replacements={"नोटपैड":"نوٹ پیڈ","नोट पैड":"نوٹ پیڈ","खोलो":"کھولو","खोल दो":"کھول دو","क्रोम":"کروم","कैलकुलेटर":"کیلکولیٹر","स्क्रॉल":"اسکرول","नीचे":"نیچے","ऊपर":"اوپر","करो":"کرو","बंद":"بند","कर दो":"کر دو"}
    for k,v in replacements.items():t=t.replace(k,v)
    u=''.join(hindi.get(c,'' if '\u0900'<=c<='\u097f' else c) for c in t).replace('~','')
    u=re.sub(r'[A-Za-z]+',lambda m:reverse.get(m[0].lower(),m[0]) if m[0].lower() in ('kholo','khol','karo','kar','do','neeche','upar','likho','mein','aur','par','dikhao','band') else m[0],u)
    for name,alts in apps.items():
        u=re.sub(r'(?i)(?<!\w)'+re.escape(name)+r'(?!\w)',alts.split('|')[0],u)
    r=clean(u)
    for k in sorted(roman,key=len,reverse=True):r=re.sub(r'(?<!\w)'+k+r'(?!\w)',roman[k],r)
    r=''.join(chars.get(c,c) for c in r)
    return r,u
def command(t):
    p=clean(t).casefold()
    if re.search(r"[\u0900-\u097f]",p):
        p=clean(display(p)[1]).casefold()
    p=re.sub(r"^(?:السلام علیکم|سلام علیکم|اسلام علیکم|ہیلو)[،, ]+","",p)
    p=re.sub(r"^نو[ٹت] ?پ[یي]?[ڈد] ?کولو$","نوٹ پیڈ کھولو",p)
    p=re.sub(r"^(notepad|calculator|chrome) (?:colo|kolo)$",r"\1 kholo",p)
    if p in ('رک جاؤ','روک دو','سننا بند کرو','رکو','ruk jao','stop listening','stop'):return 'stop listening'
    if re.search(r'\b(نہیں|مت|نہ|نہی|mat|nahi|nahin|not|never|don.t|اگر|if)\b',p):return ''
    p=re.sub(r'^(?:(?:please|پلیز|ذرا|اب|مجھے|آپ|یار|zara|براہ کرم|میرے لیے)[ ،,]+)+','',p)
    p=re.sub(r'\s+(please|پلیز)$','',p)
    action=r'(?:کھولو|کھولیں|کھول ?(?:دو|دیں|دینا|دیجیے)|اوپن ?(?:کرو|کریں|کر دو|کر دیں)|چلاؤ|چلا دو|kholo|khol do|open karo|open|launch|start)'
    for name,aliases in apps.items():
        if re.fullmatch(r'(?:'+aliases+r')(?: کو)? '+action,p) or re.fullmatch(action+r' (?:'+aliases+r')',p):return 'Open '+name
    if re.fullmatch(r'(?:نیچے|neeche|niche) (?:اسکرول|سکرول|scroll) (?:کریں|کرو|karo)|(?:اسکرول|سکرول) ڈاؤن(?: کرو)?|نیچے جاؤ',p):return 'Scroll down'
    if re.fullmatch(r'(?:اوپر|upar) (?:اسکرول|سکرول|scroll) (?:کریں|کرو|karo)|(?:اسکرول|سکرول) اپ(?: کرو)?|اوپر جاؤ',p):return 'Scroll up'
    if re.fullmatch(r'(?:اگلا ٹیب کھولو|اگلے ٹیب پر جاؤ|next tab|agla tab kholo)',p):return 'Switch to next tab'
    if re.fullmatch(r'(?:نیا ٹیب کھولو|نئی ٹیب کھولو|new tab|naya tab kholo)',p):return 'Open new tab'
    if re.search(r'(?:کھولو|کھول دو|کھولیں|چلاؤ|کرو|کریں|کر دو|کر دیں|لکھو|لکھیں|لکھ دو|دکھاؤ|دکھائیں|دکھا دو|جاؤ|دباؤ|بتاؤ|kholo|karo|likho|dikhao|khol do|kar do)$',p) or re.match(r'^(?:اسکائی ڈائیو|سکائی ڈائیو|skydive|اوپن سکائی ڈائیو) ',p):
        return 'OpenSkydive, carry out this Urdu request on Windows. Use English for status messages. Request: '+t
    return t
