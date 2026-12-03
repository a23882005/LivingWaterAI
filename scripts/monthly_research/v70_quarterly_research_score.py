"""Frozen quarterly research score port, not the formal daily V70 score.

Historical source: 2026-10-19 handoff calc_macro_safety_neutral_na.py,
SHA-256 3df7d7ea135fd211eaa7896ec81e449e7325a5393d59494c28d31db519b894d5.
PIT, evidence and approval checks are performed by the caller.
"""
import math

METHOD = "quarterly-neutral5-20261019"

def num(value):
    if value is None or value in ("", "NA"):
        return None
    n = float(value)
    if not math.isfinite(n):
        raise ValueError("Nonfinite quarterly input")
    return n

T={
'm07':(14,20,35,.9),'m01':(.5,.2,-.5,1),'m08':(1,1.8,2.5,.9),
'm03_qqq':(18,30,45,1),'m03_spy':(14,22,32,1),'m03_vt':(12,18,28,1),
'm02':(3,4.5,6,.9),'m04':(55,50,45,1),'m05':(2,3,4,1),
'm09':(98,103,108,.9),'m10':(75,90,110,1),'s05':(70,50,30,.9),
'm12':(80,110,140,.9),'m13':(2,2.5,3,.9),'m17':(0,.15,.30,None),
'm14':(300,0,-300,.9),'m15':(55,50,45,1),'m16':(2,0,-4,1),
'm18':(.2,.4,.6,None),'m19':(3.5,4.5,5.5,None),'m20':(200,50,0,None)}
ITEMS=['m07','m01','m06','m08','m03_qqq','m03_spy','m03_vt','m02','m04','m05','m09','m10','s05','m12','m13','m17','m14','m15','m16','m18','m19','m20']
GROUPS={'panic_vol':['m07','m12'],'credit':['m02'],'inflation':['m05','m13'],'rates_curve':['m08','m01','m06'],'liquidity_fc':['m14','m09','m10'],'growth':['m04','m15','m16'],'valuation':['m03_qqq','m03_spy','m03_vt'],'breadth':['s05']}
WEIGHTS={'panic_vol':16.2,'credit':14.4,'inflation':12.6,'rates_curve':10.8,'liquidity_fc':14.4,'growth':12.6,'valuation':9.0,'breadth':10.0}

def jsround1(x): return math.floor(x*10+0.5)/10
def score(v,t0,t5,t10,gamma):
    if t10>t0:
        if v<=t0:s=0
        elif v>=t10:s=10
        elif v<=t5:s=5*(v-t0)/(t5-t0)
        else:s=5+5*(v-t5)/(t10-t5)
    else:
        if v>=t0:s=0
        elif v<=t10:s=10
        elif v>=t5:s=5*(t0-v)/(t0-t5)
        else:s=5+5*(t5-v)/(t5-t10)
    if gamma is not None: s=5*(s/5)**gamma if s<=5 else 5+5*((s-5)/5)**gamma
    return jsround1(s)
def m06_score(dev):
    if dev<=-2.5:return 10
    if dev<=-2:return 7
    if dev<=-1.5:return 4
    if dev<=-1:return 2
    if dev<1:return 0
    if dev<1.5:return 2
    if dev<2:return 4
    if dev<2.5:return 7
    return 10

def calculate(row, formal_missing=()):
    """Return the original research composite and list of neutral substitutions."""
    if set(row) != set(ITEMS):
        raise ValueError("Expected original 22 quarterly indicator slots")
    formal_missing = set(formal_missing)
    if not formal_missing <= set(ITEMS):
        raise ValueError("Unrecognized missing indicator")
    scores={}
    imputed=[]
    for k in ITEMS:
        if k in formal_missing or k=='m06':
            s=5.0; imputed.append(k)
        else:
            v=num(row.get(k))
            if v is None: s=5.0; imputed.append(k)
            else: s=score(v,*T[k])
        if k in ('m03_qqq','m03_spy','m03_vt') and k not in imputed:
            s=jsround1(5+.7*(s-5))
        scores[k]=s
    group_scores={g:sum(scores[k] for k in members)/len(members) for g,members in GROUPS.items()}
    base=sum(group_scores[g]*WEIGHTS[g] for g in GROUPS)/100
    m14,m09,m10,m13=[num(row.get(k)) for k in ('m14','m09','m10','m13')]
    accel=(1.2 if m14 is not None and m14<=-500 else .7 if m14 is not None and m14<=-300 else 0)
    accel+=(.8 if m09 is not None and m09>=112 else .4 if m09 is not None and m09>=108 else 0)
    accel+=(1 if m10 is not None and m13 is not None and m10>=125 and m13>=2.7 else .6 if m10 is not None and m13 is not None and m10>=110 and m13>=2.6 else 0)
    adjusted=max(0,min(10,base+accel)); raw_safety=(10-adjusted)*10
    vix,move=num(row.get('m07')),num(row.get('m12'))
    panic=60 if vix is not None and (vix>=35 or (vix>=28 and move is not None and move>=140)) else 70 if vix is not None and vix>=28 else 100
    hy=num(row.get('m02')); hybps=hy*100 if hy is not None and hy<50 else hy
    crisis_count=sum([hybps is not None and hybps>=600, m13 is not None and num(row.get('m17')) is not None and m13>=2.6 and num(row.get('m17'))>=.25, move is not None and move>=160, m14 is not None and m14<=-500, num(row.get('m08')) is not None and num(row.get('m08'))>=2.5])
    crisis=45 if crisis_count>=3 else 55 if crisis_count>=2 else 100
    sahm,u3,nfp,lei=[num(row.get(k)) for k in ('m18','m19','m20','m16')]
    rec_black=(sahm is not None and sahm>=.5) or (nfp is not None and nfp<=0) or (lei is not None and u3 is not None and lei<=-4 and u3>=4.5)
    # m21 (three consecutive negative LEI release rule) is unavailable; use only independently testable recession triggers.
    recession=45 if rec_black else (55 if sahm is not None and sahm>=.4 else 100)
    final=min(raw_safety,panic,crisis,recession)
    return final, tuple(imputed)
