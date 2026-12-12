# PROTOTYPE (not wired into update.py). Usage: python3 ms_range.py 202612121800
# Pull 8 points x 48 h out of MeteoSwiss local-forecast CSVs (~33 MB each) via HTTP multi-range bisection.
import requests, re, sys, datetime as dt
S=requests.Session(); ST={"bytes":0,"req":0}
M="https://data.geo.admin.ch/ch.meteoschweiz.ogd-local-forecasting"
def multi(url, ranges):
    out=[]
    for i in range(0,len(ranges),150):
        ch=ranges[i:i+150]
        r=S.get(url,headers={"Range":"bytes="+",".join(f"{a}-{b}" for a,b in ch)},timeout=60)
        assert r.status_code==206,r.status_code
        ST["req"]+=1; ST["bytes"]+=len(r.content)
        if len(ch)==1: out.append((ch[0][0],r.content)); continue
        bd=r.headers["content-type"].split("boundary=")[1].encode()
        for part in r.content.split(b"--"+bd)[1:-1]:
            h,_,body=part.partition(b"\r\n\r\n")
            out.append((int(re.search(rb"bytes (\d+)-",h).group(1)),body.rstrip(b"\r\n")))
    return sorted(out)
def first_row(buf):
    for l in buf.split(b"\n")[1:-1]:
        f=l.split(b";")
        if len(f)==4: return int(f[1]),f[0].decode(),int(f[2])
ORD={"pid":lambda t,p,d:(int(p),d),"type_pid":lambda t,p,d:(t,int(p),d),"type_str":lambda t,p,d:(t,p,d),
     "time_pid":lambda t,p,d:(d,int(p)),"time_type":lambda t,p,d:(d,t,int(p)),"time_str":lambda t,p,d:(d,t,p)}
def merge(w):
    w=sorted(w); m=[]
    for a,b in w:
        if m and a<=m[-1][1]+1: m[-1]=(m[-1][0],max(m[-1][1],b))
        else: m.append((a,b))
    return m
def extract(url,targets,hours,W=100,MAXW=6000):
    size=int(S.head(url).headers["content-length"])
    n=400; P=[(o,k) for o,x in multi(url,[(size*i//n,size*i//n+W) for i in range(n)]) if (k:=first_row(x))]
    order=next(nm for nm,f in ORD.items() if all(f(*P[i][1])<=f(*P[i+1][1]) for i in range(len(P)-1)))
    f=ORD[order]
    if order.startswith("time"): want=[(f(t,str(p),h),)*2 for h in hours for t,p in targets]
    else: want=[(f(t,str(p),hours[0]),f(t,str(p),hours[-1])) for t,p in targets]
    known=[(0,(-1,))]+[(o,f(*k)) for o,k in P]+[(size,(float("inf"),))]
    while True:
        known.sort()
        wins=merge([(max(o for o,k in known if k<kl),min(o for o,k in known if k>kh)) for kl,kh in want])
        big=[(a,b) for a,b in wins if b-a>MAXW]
        if not big: break
        rng=merge([(a+(b-a)*i//16,a+(b-a)*i//16+W) for a,b in big for i in range(1,16)])
        known+=[(o,f(*k)) for o,x in multi(url,rng) if (k:=first_row(x))]
    rows={}
    for o,buf in multi(url,merge([(a,min(b+120,size-1)) for a,b in wins])):
        for l in buf.split(b"\n"):
            x=l.split(b";")
            if len(x)==4 and x[0].isdigit() and (int(x[1]),int(x[0])) in targets and x[2].isdigit() and hours[0]<=int(x[2])<=hours[-1]:
                rows[(int(x[0]),int(x[2]))]=x[3]
    return order,size,rows
run=sys.argv[1]
meta=S.get(f"{M}/ogd-local-forecasting_meta_point.csv").content.decode("latin-1").splitlines()
want={233,1028,4270,4271,4824,381800,382300,382302}
T={(int(l.split(";")[1]),int(l.split(";")[0])) for l in meta[1:] if int(l.split(";")[0]) in want}
t0=dt.datetime.strptime(run[:8],"%Y%m%d")
hours=[int((t0+dt.timedelta(hours=i)).strftime("%Y%m%d%H%M")) for i in range(48)]
tot=0
for prm in ["tre200h0","jww003i0","fu3010h0","fu3010h1","rre150h0"]:
    url=f"{M}/{run[:8]}-ch/vnut12.lssw.{run}.{prm}.csv"; ST.update(bytes=0,req=0)
    order,size,rows=extract(url,T,hours)
    print(f"{prm:9} order={order:9} file {size/1e6:.1f} MB -> fetched {ST['bytes']/1e3:5.0f} KB in {ST['req']:2} requests, rows {len(rows)}/{8*48}",flush=True)
    tot+=ST["bytes"]
print(f"total {tot/1e6:.2f} MB")
