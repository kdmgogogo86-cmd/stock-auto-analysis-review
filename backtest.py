"""Offline paired signal replay; input CSV must contain point-in-time data.
Not a portfolio backtest. No live API calls or production writes."""
import ast, argparse, json, math
from pathlib import Path
import pandas as pd

def load_model(path):
    tree=ast.parse(Path(path).read_text())
    names={"tick","down","up","min_rr","trade_plan","net_rr","net_ceiling"}
    nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in {"BUY_COST","SELL_COST"} for t in n.targets)]
    ns={"pd":pd,"math":math}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),path,"exec"),ns)
    return ns

def replay(path, models):
    df=pd.read_csv(path,dtype={"ticker":str},parse_dates=["date"])
    required={"ticker","market","date","시가","고가","저가","종가","거래량","외국인합계","기관합계","시가총액","거래대금"}
    if not required.issubset(df.columns): raise ValueError("Missing input columns")
    if df.duplicated(["ticker","date"]).any() or df[list(required)].isna().any().any(): raise ValueError("Invalid input")
    out={k:{"evaluated":0,"plans":0,"in_zone":0} for k in models}
    for ticker,g in df.groupby("ticker"):
        g=g.sort_values("date").set_index("date")
        for j in range(119,len(g)):
            p=g.iloc[:j+1]; row=p.iloc[-1]
            if row["시가총액"]<1e12 or p["거래대금"].tail(20).mean()<3e9: continue
            a=p["외국인합계"].tail(20); b=p["기관합계"].tail(20)
            x=p["종가"]; ma={n:x.tail(n).mean() for n in (5,20,60,120)}
            last=float(x.iloc[-1])
            base=5*sum(map(bool,[last>ma[20],ma[20]>ma[60],ma[5]>ma[20],last>x.iloc[-21]]))
            h=p["고가"].to_numpy(); l=p["저가"].to_numpy(); v=p["거래량"].to_numpy(); n=len(p)
            lows=[i for i in range(n-65,n-2) if l[i]==min(l[i-2:i+3])]
            highs=[i for i in range(n-65,n-2) if h[i]==max(h[i-2:i+3])]
            patterns=[]
            def add(label,neck,end):
                if n-1-end>25 or end>=n-1 or min(l[end+1:])<l[end]*.97: return
                crosses=[k for k in range(end+1,n) if x.iloc[k]>neck and x.iloc[k-1]<=neck]
                if crosses and last>=neck and n-1-crosses[-1]<=10: patterns.append((25,label,"confirmed",crosses[-1],neck,end))
                elif last>=neck*.85 and last<neck and last>x.iloc[-2] and last>l[end]*1.02 and n-1-end<=12: patterns.append((20,label,"forming",n-1,neck,end))
            for i,k in zip(lows,lows[1:]):
                if 5<=k-i<=40 and abs(l[i]/l[k]-1)<=.04:
                    neck=max(h[i:k+1])
                    if neck>=max(l[i],l[k])*1.05 and x.iloc[max(0,i-15)]>l[i]*1.05: add("double_bottom",neck,k)
            for i,k,m in zip(lows,lows[1:],lows[2:]):
                if 5<=k-i<=30 and 5<=m-k<=30 and l[k]<min(l[i],l[m])*.97 and abs(l[i]/l[m]-1)<=.06:
                    left=max(h[i:k+1]); right=max(h[k:m+1])
                    if right>0 and abs(left/right-1)<=.06: add("inverse_head_shoulders",max(left,right),m)
            for i,k in zip(highs,highs[1:]):
                between=[z for z in lows if i<z<k]; after=[z for z in lows if k<z]
                if 5<=k-i<=40 and abs(h[i]/h[k]-1)<=.03 and between and after and l[after[-1]]>l[between[-1]]*1.02: add("ascending_triangle",max(h[i],h[k]),after[-1])
            if lows and highs and ma[20]>ma[60] and last>ma[20]:
                k=lows[-1]; prior=[z for z in highs if z<k]
                if prior and h[prior[-1]]>0 and n-1-k<=10 and .03<=1-l[k]/h[prior[-1]]<=.15 and last>l[k]*1.02 and l[k]>=ma[20]*.96: patterns.append((20,"uptrend_pullback","rebound",n-1,float(h[prior[-1]]),k))
            pattern=max(patterns,key=lambda z:(z[0],z[3]),default=(0,"none","none",n-1,None,None))
            k=pattern[3]; avg=float(v[max(0,k-20):k].mean()); ratio=float(v[k]/avg) if avg>0 else 0
            volume=(10 if ratio>=1.5 else 5 if ratio>=1.1 else 0)+5*int(last>x.iloc[-2] and last>row["시가"])
            score=base+pattern[0]+volume+15*int(a.sum()>0)+15*int(b.sum()>0)+5*int(a.tail(5).sum()>0)+5*int(b.tail(5).sum()>0)
            for name,model in models.items():
                stat=out[name]; stat["evaluated"]+=1
                plan=model["trade_plan"](p,pattern,row["market"],a,b,score)
                if plan:
                    stat["plans"]+=1
                    if score>=70 and plan["entry"]<=last<=plan["max_entry"] and plan["expert_checks"]["supply"]: stat["in_zone"]+=1
    return out

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("csv"); ap.add_argument("v1"); ap.add_argument("v2"); args=ap.parse_args()
    print(json.dumps({"kind":"signal_replay_only","results":replay(args.csv,{"V1":load_model(args.v1),"V2":load_model(args.v2)})},indent=2))
