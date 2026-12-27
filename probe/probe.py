import gzip, os, re, time, urllib.request, urllib.error
EMAIL=os.environ["SEC_CONTACT_EMAIL"].strip()
def get(u):
    t=time.time()
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":f"insider filings script {EMAIL}","Accept-Encoding":"gzip"}),timeout=40); b=r.read()
        b=gzip.decompress(b) if r.headers.get("Content-Encoding")=="gzip" else b; time.sleep(.3); return r.status,b.decode("utf-8","replace"),round(time.time()-t,2)
    except urllib.error.HTTPError as e: return e.code,"",0
F="https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4&owner=only&count=100&output=atom&start="
allacc=[]
for s in (0,100,200,1000,2000,4000):
    c,b,t=get(F+str(s)); ids=re.findall(r"accession-number=([\d-]+)",b); up=re.findall(r"<updated>([^<]+)</updated>",b); forms=re.findall(r'term="([^"]+)"',b)
    print("start",s,c,len(b),t,"s entries",len(ids),"unique",len(set(ids)),"forms",sorted(set(forms)),"newest",up[1:2],"oldest",up[-1:])
    if s==0: print(b[:1900])
