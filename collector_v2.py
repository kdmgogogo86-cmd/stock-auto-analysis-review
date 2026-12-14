import os
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
if os.getenv("SCREEN_OFFLINE")!="1" and not all(os.environ.get(k) for k in ("KRX_ID","KRX_PW")):
    raise RuntimeError("KRX secrets unavailable")
from pykrx import stock
import pandas as pd
from pathlib import Path
import time
DATA=Path(".screen_cache")
DATA.mkdir(exist_ok=True)
OFFLINE=os.getenv("SCREEN_OFFLINE")=="1"
def read_frame(path, dates=False):
    z=pd.read_csv(path,index_col=0,dtype={0:str})
    z.index=pd.to_datetime(z.index) if dates else z.index.astype(str).str.zfill(6)
    return z
def save_frame(path,z):
    tmp=path.with_suffix(".tmp"); z.to_csv(tmp); tmp.replace(path)
def require_online():
    if OFFLINE: raise RuntimeError("Offline cache miss")
def price_history(ticker,start,day):
    path=DATA/f"price_{ticker}_{day}.csv"
    if path.exists():
        z=read_frame(path,True)
        if valid_price(z,day): return z
    require_online()
    for attempt in range(3):
        z=stock.get_market_ohlcv_by_date(start,day,ticker)
        if valid_price(z,day):
            save_frame(path,z); return z
        time.sleep(2**attempt)
    raise ValueError("missing price history")
def ticker_name(ticker):
    path=DATA/f"name_{ticker}.txt"
    if path.exists(): return path.read_text()
    require_online(); name=stock.get_market_ticker_name(ticker)
    if not name: raise ValueError("missing ticker name")
    path.write_text(name); return name
def valid_price(z,day):
    cols=["시가","고가","저가","종가","거래량"]
    return len(z)>=20 and z.index.is_unique and z.index.is_monotonic_increasing and z.index[-1].strftime("%Y%m%d")==day and set(cols).issubset(z.columns) and not z[cols].isna().any().any()
def market_caps(day):
    frames=[]
    for m in ("KOSPI","KOSDAQ"):
        path=DATA/f"cap_{day}_{m}.csv"
        if path.exists(): f=read_frame(path)
        else:
            require_online(); f=stock.get_market_cap_by_ticker(day,market=m)
            if not f.empty and {"시가총액","거래대금"}.issubset(f.columns) and f["시가총액"].max()>0 and f.index.is_unique: save_frame(path,f)
        frames.append(f)
    if any(f.empty or "시가총액" not in f or f["시가총액"].max()<=0 for f in frames): return pd.DataFrame()
    return pd.concat(frames,keys=["KOSPI","KOSDAQ"],names=["market","ticker"])
now=datetime.now(ZoneInfo("Asia/Seoul"))
for i in range(1,11):
    day=(now-timedelta(days=i)).strftime("%Y%m%d")
    if OFFLINE and not all((DATA/f"cap_{day}_{m}.csv").exists() for m in ("KOSPI","KOSDAQ")): continue
    cap=market_caps(day)
    if not cap.empty and "시가총액" in cap and cap["시가총액"].max()>0:
        break
else:
    raise RuntimeError("No valid KOSPI/KOSDAQ market cap data")
eligible=cap[cap["시가총액"]>=1000000000000]
print("UNIVERSE",day,len(cap),"CAP_FILTER",len(eligible))
if len(cap)<1500 or eligible.empty:
    raise RuntimeError("Incomplete universe")
cap.to_csv("prices.csv")
eligible.to_csv("flows.csv")
import json
with open("diagnostic.json","w") as f: json.dump({"date":day,"universe":len(cap),"cap_filter":len(eligible),"tickers":list(eligible.index)},f)
print("PASS: market universe and cap filter")

start=(datetime.strptime(day,"%Y%m%d")-timedelta(days=380)).strftime("%Y%m%d")
from pathlib import Path
held={}  # Personal holdings excluded
eligible=cap[(cap["시가총액"]>=1000000000000) | cap.index.get_level_values("ticker").isin(held)]
rows=[]; errors=[]
import math
def tick(v, market="KOSPI"):
    return 1 if v<2000 else 5 if v<5000 else 10 if v<20000 else 50 if v<50000 else 100 if v<200000 else 500 if v<500000 else 1000
def down(v, market="KOSPI"): return int(math.floor(v/tick(v,market))*tick(v,market))
def up(v, market="KOSPI"): return int(math.ceil(v/tick(v,market))*tick(v,market))
def min_rr(score): return 1.5 if score>=90 else 1.8 if score>=80 else 2.0
# Illustrative configurable costs; verify actual broker and market rates before deployment.
BUY_COST=0.00115
SELL_COST=0.00315
def net_rr(entry,stop,target):
    paid=entry*(1+BUY_COST)
    risk=paid-stop*(1-SELL_COST)
    return (target*(1-SELL_COST)-paid)/risk if risk>0 else -1
def net_ceiling(stop,target,required,market):
    return down((target+required*stop)*(1-SELL_COST)/((1+required)*(1+BUY_COST)),market)
def trade_plan(p, pattern, market, foreign, institution, score):
    required=min_rr(score)
    h=p["고가"]; l=p["저가"]; x=p["종가"]; v=p["거래량"]; close=float(x.iloc[-1])
    atr=float(pd.concat([h-l,(h-x.shift()).abs(),(l-x.shift()).abs()],axis=1).max(axis=1).tail(14).mean())
    if not math.isfinite(atr) or atr<=0: return None
    n=len(p); ma20=x.tail(20).mean(); ma60=x.tail(60).mean()
    lows=[i for i in range(n-60,n-2) if l.iloc[i]==l.iloc[i-2:i+3].min()]
    highs=[float(h.iloc[i]) for i in range(n-120,n-2) if h.iloc[i]==h.iloc[i-2:i+3].max()]
    vol_ratio=float(v.iloc[-1]/v.iloc[-21:-1].mean()) if v.iloc[-21:-1].mean()>0 else 0
    flow_ok=bool((foreign.sum()>0 and foreign.tail(5).sum()>0) or (institution.sum()>0 and institution.tail(5).sum()>0))
    setups=[]
    if pattern[1]!="none" and pattern[5] is not None:
        i=pattern[5]; support=float(l.iloc[i])
        if pattern[1]=="confirmed" and pattern[4] is not None:
            neck=float(pattern[4])
            if close>=neck and l.iloc[pattern[3]:].min()>=neck-0.5*atr:
                setups.append(("breakout",neck,None))
        elif l.iloc[i+1:].min()>=support: setups.append(("pattern",support,pattern[4]))
    if ma20>ma60 and close>ma20 and lows:
        i=lows[-1]; support=float(l.iloc[i])
        if n-1-i<=10 and l.iloc[i+1:].min()>=support and support>=ma20-atr and close>x.iloc[-2]:
            setups.append(("pullback",support,None))
    level=float(h.iloc[-21:-1].max())
    if close>level and x.iloc[-2]<=level and vol_ratio>=1.5 and ma20>ma60:
        setups.append(("breakout",level,None))
    plans=[]
    for strategy,support,neck in setups:
        stop=down(support-0.25*atr,market)
        entry=up(support+({"pattern":0.25,"pullback":0.35,"breakout":0.5}[strategy])*atr,market)
        if not 0<stop<entry: continue
        resistance=sorted(set(z for z in highs+([float(neck)] if neck is not None else []) if z>entry and (strategy!="breakout" or z>support)))
        # Do not skip intervening resistance to manufacture reward.
        if not resistance: continue
        t1=down(resistance[0],market)
        if net_rr(entry,stop,t1)<required: continue
        ceiling=net_ceiling(stop,t1,required,market)
        if ceiling<entry: continue
        higher=[z for z in resistance if z>t1+0.5*atr]
        t2=down(higher[0],market) if higher else None
        qty=1  # Public review example
        if qty<1: continue
        rr=net_rr(close,stop,t1) if close>stop else None
        chart_ok=bool(close>stop and close<t1)
        if not chart_ok: continue
        assert all(z%tick(z,market)==0 for z in (entry,stop,t1,ceiling))
        plans.append(dict(strategy=strategy,min_rr=required,entry=entry,stop=stop,target1=t1,target2=t2,shares=qty,loss=(stop-entry)*qty,gain1=(t1-entry)*qty,gain2=(t2-entry)*qty if t2 else None,rr_entry=round(net_rr(entry,stop,t1),2),rr_close=round(rr,2),support=support,atr=round(atr,2),target2_basis="next observed resistance" if t2 else "unavailable",stop_basis="setup support minus 0.25 ATR",max_entry=ceiling,entry_zone=[entry,ceiling],expert_checks=dict(chart=chart_ok,supply=flow_ok,coding=True),volume_ratio=round(vol_ratio,2)))
    return max(plans,key=lambda z:(z["entry"]<=close<=z["max_entry"] and z["expert_checks"]["supply"],z["entry"]<=close<=z["max_entry"],z["rr_close"]),default=None)

import inspect
print("KRX_STATUS_METHODS",[(n,str(inspect.signature(getattr(stock,n)))) for n in dir(stock) if any(k in n.lower() for k in ("warning","risk","halt","management","fundamental","designation")) and callable(getattr(stock,n))])

turnover={}
for dt in pd.bdate_range(datetime.strptime(day,"%Y%m%d")-timedelta(days=40),datetime.strptime(day,"%Y%m%d"))[::-1]:
    z=cap if dt.strftime("%Y%m%d")==day else market_caps(dt.strftime("%Y%m%d"))
    if not z.empty and "거래대금" in z and z["거래대금"].sum()>0:
        turnover[dt.strftime("%Y%m%d")]=z["거래대금"]
    if len(turnover)==20: break
if len(turnover)!=20: raise RuntimeError("Missing 20 trading days turnover")
turn=pd.DataFrame(turnover)
# Daily market-wide net buying; cache only validated sessions.
import time
cache_dir=Path(".flow_cache_v2")
cache_dir.mkdir(exist_ok=True)
def daily_flow(date, market):
    path=cache_dir/f"{date}_{market}.csv"
    def validate(z):
        if z.empty or not z.index.is_unique or not {"외국인합계","기관합계"}.issubset(z.columns): raise ValueError("invalid daily flow")
        if not all(pd.api.types.is_numeric_dtype(z[c]) for c in ("외국인합계","기관합계")): raise ValueError("invalid flow units/type")
        return z
    if path.exists():
        try:
            cached=validate(pd.read_csv(path,index_col=0,dtype={0:str}).rename_axis("ticker"))
            if not {"외국인","기타외국인"}.issubset(cached.columns): raise ValueError("legacy cache")
            cached.index=cached.index.astype(str).str.zfill(6)
            return cached
        except Exception: pass
    require_online()
    for attempt in range(3):
        try:
            cols={}
            for investor,api_investor in (("외국인","외국인"),("기타외국인","기타외국인"),("기관합계","기관합계")):
                f=stock.get_market_net_purchases_of_equities_by_ticker(date,date,market,api_investor)
                if f.empty or "순매수거래대금" not in f: raise ValueError(f"empty bulk flow: {date} {market} {api_investor}, columns={list(f.columns)}")
                cols[investor]=f["순매수거래대금"]
            z=pd.DataFrame(cols)
            z["외국인합계"]=z["외국인"]+z["기타외국인"]
            z=validate(z)
            print("BULK_FLOW",date,market,len(z),"missing",z.isna().sum().to_dict(),flush=True)
            z.index=z.index.astype(str).str.zfill(6)
            z.index.name="ticker"
            tmp=path.with_suffix(".tmp")
            z.to_csv(tmp); tmp.replace(path)
            return z
        except Exception:
            if attempt==2: raise
            time.sleep(2**attempt)
flow_days=sorted(turnover)
bulk={(date,market):daily_flow(date,market) for date in flow_days for market in ("KOSPI","KOSDAQ")}
# Independent live cross-check of both complete and sparse bulk responses.
audit=[]
if not OFFLINE:
    for market in ("KOSPI","KOSDAQ"):
        subset=[t for m,t in eligible.index if m==market]
        for sparse in (False,True):
            matches=[(d,t) for d in reversed(flow_days) for t in subset
                     if bool(bulk[(d,market)].reindex([t])[["외국인합계","기관합계"]].isna().any(axis=1).iloc[0])==sparse]
            if not matches:
                print("AUDIT_STRATUM_ABSENT",market,sparse,flush=True)
                continue
            d,t=matches[0]
            f=stock.get_market_trading_value_by_date(d,d,t)
            cols=["외국인합계","기관합계"]
            if f.empty or not set(cols).issubset(f.columns): raise RuntimeError(f"independent API unavailable {market} {t} {d}")
            actual=f.reindex([pd.Timestamp(d)])[cols].iloc[0]
            if actual.isna().any() or not all(math.isfinite(v) for v in actual): raise RuntimeError("invalid independent API")
            raw=bulk[(d,market)].reindex([t]).iloc[0]
            known=raw[cols].notna()
            if not raw[cols][known].eq(actual[known]).all(): raise RuntimeError(f"independent flow mismatch {t} {d}")
            if pd.notna(raw["외국인"]) and pd.notna(raw["기타외국인"]) and raw["외국인"]+raw["기타외국인"]!=actual["외국인합계"]: raise RuntimeError("foreign component mismatch")
            record=dict(market=market,ticker=t,date=d,sparse=sparse,bulk={c:int(raw[c]) if pd.notna(raw[c]) else None for c in ["외국인","기타외국인"]+cols},independent={c:int(actual[c]) for c in cols})
            audit.append(record)
            print("INDEPENDENT_FLOW_PASS",json.dumps(record,ensure_ascii=False),flush=True)
for market,ticker in eligible.index:
    try:
        p=price_history(ticker,start,day)
        raw=pd.DataFrame([bulk[(date,market)].reindex([ticker]).iloc[0] for date in flow_days],index=pd.to_datetime(flow_days))
        q=raw[["외국인합계","기관합계"]].copy()
        flow_path=DATA/f"resolved_{ticker}.csv"
        prior=read_frame(flow_path,True) if flow_path.exists() else pd.DataFrame(columns=q.columns)
        prior=prior.reindex(q.index)[q.columns]
        overlap=q.notna() & prior.notna()
        if ((q!=prior)&overlap).any().any():
            print("CACHE_INVALIDATED",ticker,flush=True)
            flow_path.unlink(missing_ok=True)
            prior=pd.DataFrame(index=q.index,columns=q.columns,dtype=float)
        q=q.combine_first(prior)
        if q.isna().any().any():
            require_online()
            # One range request first, not one request per missing session.
            for attempt in range(3):
                f=stock.get_market_trading_value_by_date(flow_days[0],day,ticker)
                if not f.empty and set(q.columns).issubset(f.columns):
                    f=f.reindex(q.index)[q.columns]
                    overlap=q.notna() & f.notna()
                    if ((q!=f)&overlap).any().any(): raise ValueError("bulk/fallback mismatch")
                    q=q.combine_first(f)
                    if not q.isna().any().any(): break
                time.sleep(2**attempt)
        if not q.isna().any().any() and q.apply(lambda col: col.map(math.isfinite)).all().all():
            save_frame(flow_path,q)
        if not p.tail(20).index.equals(q.index):
            raise ValueError(f"price/flow date mismatch price={list(p.tail(20).index.strftime('%Y%m%d'))} flow={flow_days}")
        if q.isna().any().any():
            # Try only unresolved sessions after range fallback; preserve verified partial rows.
            require_online()
            for dt in q.index[q.isna().any(axis=1)]:
                ds=dt.strftime("%Y%m%d")
                f=stock.get_market_trading_value_by_date(ds,ds,ticker)
                if f.empty or not set(q.columns).issubset(f.columns): continue
                row=f.reindex([dt])[q.columns].iloc[0]
                known=q.loc[dt].notna() & row.notna()
                if not q.loc[dt,known].eq(row[known]).all(): raise ValueError("daily fallback mismatch")
                q.loc[dt]=q.loc[dt].combine_first(row)
            verified=q.dropna()
            if not verified.empty and verified.apply(lambda col: col.map(math.isfinite)).all().all():
                save_frame(flow_path,verified)
        if q.isna().any().any():
            raise ValueError(f"unresolved flow missing={q.isna().sum().to_dict()} dates={list(q.index[q.isna().any(axis=1)].strftime('%Y%m%d'))}")
        if not q.apply(lambda col: col.map(math.isfinite)).all().all():
            raise ValueError("nonfinite flow")
        if len(p)<120:
            # Verify the short history independently using daily market-cap presence.
            first=p.index[0].strftime("%Y%m%d")
            prior=(p.index[0]-pd.Timedelta(days=1)).strftime("%Y%m%d")
            short_path=DATA/f"short_{ticker}_{first}.csv"
            if short_path.exists(): before=read_frame(short_path,True)
            else:
                require_online(); before=stock.get_market_ohlcv_by_date(start,prior,ticker)
                if not before.empty: save_frame(short_path,before)
            if not before.empty and "종가" in before and (before["종가"]>0).any():
                raise ValueError("inconsistent short history")
            rows.append(dict(ticker=ticker,market=market,name=ticker_name(ticker),score=0,trend=0,supply=0,pattern="none",pattern_status="insufficient_history",plan=None,close=float(p["종가"].iloc[-1]),held=ticker in held,foreign20=int(q.tail(20)["외국인합계"].sum()),institution20=int(q.tail(20)["기관합계"].sum()),turnover_verified=bool((market,ticker) in turn.index and turn.loc[(market,ticker),:].notna().all()),turnover20=int(turn.loc[(market,ticker),:].mean()) if (market,ticker) in turn.index and turn.loc[(market,ticker),:].notna().all() else None,history_days=len(p),annual_verified=False,risk_verified=False))
            continue
        x=p["종가"]; ma={n:x.tail(n).mean() for n in (5,20,60,120)}
        last=float(x.iloc[-1]); a=q.tail(20)["외국인합계"]; b=q.tail(20)["기관합계"]
        base=5*sum(map(bool,[last>ma[20],ma[20]>ma[60],ma[5]>ma[20],last>x.iloc[-21]]))
        h=p["고가"].to_numpy(); l=p["저가"].to_numpy(); v=p["거래량"].to_numpy(); n=len(p)
        lows=[i for i in range(n-65,n-2) if l[i]==min(l[i-2:i+3])]
        highs=[i for i in range(n-65,n-2) if h[i]==max(h[i-2:i+3])]
        patterns=[]
        def add(label,neck,end):
            if n-1-end>25 or end>=n-1 or min(l[end+1:])<l[end]*.97: return
            crosses=[k for k in range(end+1,n) if x.iloc[k]>neck and x.iloc[k-1]<=neck]
            confirmed=bool(crosses and last>=neck and n-1-crosses[-1]<=10)
            if confirmed: patterns.append((25,label,"confirmed",crosses[-1],neck,end))
            elif last>=neck*.85 and last<neck and last>x.iloc[-2] and last>l[end]*1.02 and n-1-end<=12: patterns.append((20,label,"forming",n-1,neck,end))
        for i,j in zip(lows,lows[1:]):
            if 5<=j-i<=40 and abs(l[i]/l[j]-1)<=.04:
                neck=max(h[i:j+1])
                if neck>=max(l[i],l[j])*1.05 and x.iloc[max(0,i-15)]>l[i]*1.05: add("double_bottom",neck,j)
        for i,j,k in zip(lows,lows[1:],lows[2:]):
            if 5<=j-i<=30 and 5<=k-j<=30 and l[j]<min(l[i],l[k])*.97 and abs(l[i]/l[k]-1)<=.06:
                neck_left=max(h[i:j+1]); neck_right=max(h[j:k+1])
                if neck_right>0 and abs(neck_left/neck_right-1)<=.06: add("inverse_head_shoulders",max(neck_left,neck_right),k)
        for i,j in zip(highs,highs[1:]):
            between=[k for k in lows if i<k<j]; after=[k for k in lows if j<k]
            if 5<=j-i<=40 and abs(h[i]/h[j]-1)<=.03 and between and after and l[after[-1]]>l[between[-1]]*1.02:
                add("ascending_triangle",max(h[i],h[j]),after[-1])
        if lows and highs and ma[20]>ma[60] and last>ma[20]:
            j=lows[-1]; prior=[k for k in highs if k<j]
            if prior and h[prior[-1]]>0 and n-1-j<=10 and .03<=1-l[j]/h[prior[-1]]<=.15 and last>l[j]*1.02 and l[j]>=ma[20]*.96:
                patterns.append((20,"uptrend_pullback","rebound",n-1,float(h[prior[-1]]),j))
        pattern=max(patterns, key=lambda z:(z[0],z[3]), default=(0,"none","none",n-1,None,None))
        k=pattern[3]; avg=float(v[max(0,k-20):k].mean())
        ratio=float(v[k]/avg) if avg>0 else 0
        volume=(10 if ratio>=1.5 else 5 if ratio>=1.1 else 0)+5*int(last>x.iloc[-2] and last>p["시가"].iloc[-1])
        trend=int(base+pattern[0]+volume)
        supply=int(15*bool(a.sum()>0)+15*bool(b.sum()>0)+5*bool(a.tail(5).sum()>0)+5*bool(b.tail(5).sum()>0))
        rows.append(dict(pattern=pattern[1],pattern_status=pattern[2],pattern_score=int(pattern[0]),volume_score=int(volume),trend_base=int(base),plan=trade_plan(p,pattern,market,a,b,trend+supply),ticker=ticker,market=market,name=ticker_name(ticker),score=trend+supply,trend=trend,supply=supply,close=last,held=ticker in held,foreign20=int(a.sum()),institution20=int(b.sum()),foreign5=int(a.tail(5).sum()),institution5=int(b.tail(5).sum()),annual_verified=False,risk_verified=False,turnover_verified=bool((market,ticker) in turn.index and turn.loc[(market,ticker),:].notna().all()),turnover20=int(turn.loc[(market,ticker),:].mean()) if (market,ticker) in turn.index and turn.loc[(market,ticker),:].notna().all() else None))
    except Exception as e:
        errors.append(dict(ticker=ticker,error=type(e).__name__,detail=str(e)))
        print("TICKER_ERROR",ticker,repr(e))
rows.sort(key=lambda r:r["score"],reverse=True)
candidates=[r for r in rows if r["score"]>=70 and not r["held"] and r["turnover_verified"] and r["turnover20"]>=3000000000]
def classify(r):
    p=r["plan"]
    if not p: return "C"
    stop,t1,entry=p["stop"],p["target1"],p["entry"]
    required=min_rr(r["score"])
    ceiling=net_ceiling(stop,t1,required,r["market"])
    p["max_entry"]=ceiling
    p["entry_zone"]=[entry,ceiling] if stop<entry<=ceiling else None
    r["entry_gap_pct"]=round(max(0,1-ceiling/r["close"])*100,2)
    r["entry_near"]=r["entry_gap_pct"]<=3
    if entry<=r["close"]<=ceiling and p["expert_checks"]["supply"]: return "A"
    if stop<entry<=ceiling<r["close"]: return "B"
    return "C"
for r in candidates:
    r["grade"]=classify(r)
    assert 0<=r["trend"]<=60 and 0<=r["supply"]<=40
    if r["grade"] in ("A","B"):
        p=r["plan"]; price=r["close"] if r["grade"]=="A" else p["entry"]
        assert p["stop"]<price and net_rr(price,p["stop"],p["target1"])>=min_rr(r["score"])
qualified=[r for r in candidates if r["grade"]=="A"]
waiting=[r for r in candidates if r["grade"]=="B"]
near_waiting=[r for r in waiting if r["entry_near"]]
watch=[r for r in candidates if r["grade"]=="C"]
assert len(qualified)+len(waiting)+len(watch)==len(candidates)
print("GRADE_TEST_PASS",len(qualified),len(waiting),len(watch))
print("WAITING",json.dumps(waiting,ensure_ascii=False))
print("RR_QUALIFIED",json.dumps(qualified,ensure_ascii=False))
# Price-first ranking, independent of the existing recommendation score gate.
price_first=[]
for r in rows:
    p=r["plan"]
    if not p or r["held"] or not r["turnover_verified"] or r["turnover20"]<3000000000: continue
    required=min_rr(r["score"])
    ceiling=net_ceiling(p["stop"],p["target1"],required,r["market"])
    if not (p["entry"]<=r["close"]<=ceiling and all(p["expert_checks"].values()) and net_rr(r["close"],p["stop"],p["target1"])>=required): continue
    item=dict(r,plan=dict(p,max_entry=ceiling,entry_zone=[p["entry"],ceiling]),price_first_status="review" if r["score"]>=70 and r["annual_verified"] and r["risk_verified"] else "watch")
    price_first.append(item)
price_first.sort(key=lambda r:(-r["score"],-r["plan"]["rr_close"],r["ticker"]))
price_first_top3=price_first[:3]
assert len(price_first_top3)<=3
# Holdings use confirmed fills only; never infer an exit from daily OHLC.
holding_reports=[]
for ticker,position in held.items():
    avg=position["average_price"]; qty=position["shares"]
    assert avg>0 and qty>0 and 0<position["stop_pct"]<100 and position["target_pct"]>0
    report=dict(ticker=ticker,position=position,cost=avg*qty,stop_price=avg*(100-position["stop_pct"])/100,target_price=avg*(100+position["target_pct"])/100)
    r=next((x for x in rows if x["ticker"]==ticker),None)
    if day<position["buy_date"]:
        report.update(status="awaiting_first_post_purchase_close")
    elif r is None:
        report.update(status="missing_screening_data")
    else:
        close=r["close"]; reasons=[]
        if close<=report["stop_price"]: reasons.append("stop_threshold")
        if close>=report["target_price"]: reasons.append("target_threshold")
        if close<position["initial_support"]: reasons.append("support_break")
        if r.get("foreign5",0)<0 and r.get("institution5",0)<0: reasons.append("dual_flow_outflow")
        if r["score"]<=position["initial_score"]-20: reasons.append("score_drop")
        report.update(close=close,market_value=close*qty,unrealized_pnl=(close-avg)*qty,return_pct=round((close/avg-1)*100,2),score=r["score"],score_change=r["score"]-position["initial_score"],foreign5=r.get("foreign5"),institution5=r.get("institution5"),foreign20=r.get("foreign20"),institution20=r.get("institution20"),status="exit_review" if any(x in reasons for x in ("stop_threshold","target_threshold","support_break")) else "caution" if reasons else "hold_review",reasons=reasons)
    holding_reports.append(report)
assert not any(r["ticker"] in held for r in price_first_top3)
result=dict(flow_audit=audit,holding_reports=holding_reports,price_first_top3=price_first_top3,price_first_count=len(price_first),date=day,universe=len(cap),expected=len(eligible),evaluated=len(rows),errors=errors,all_scored=rows,provisional_candidates=candidates,final_candidates=[],rr_qualified=qualified,waiting_candidates=waiting,near_waiting_candidates=near_waiting,watch_candidates=watch,held=held)

print("COVERAGE",len(rows),len(eligible),"ERRORS",len(errors),"PROVISIONAL",len(candidates))
print("PROVISIONAL",json.dumps(candidates,ensure_ascii=False))
if errors or len(rows)!=len(eligible): raise RuntimeError("Incomplete coverage")
output=Path("pattern_screening.json")
tmp=output.with_suffix(".tmp")
tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
tmp.replace(output)

# Prune only after full screening validation.
keep=sorted({p.name.split("_")[0] for p in cache_dir.glob("*.csv")})[-30:]
for path in cache_dir.glob("*.csv"):
    if path.name.split("_")[0] not in keep: path.unlink()
