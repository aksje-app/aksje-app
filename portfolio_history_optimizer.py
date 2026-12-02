"""Read-only, checkpointed stop-loss/holding-period parameter research.

200 grid candidates per equity and per portfolio. It is not portfolio replay,
cannot alter trading rules, and uses isolated chronological splits.
"""
from __future__ import annotations
from datetime import datetime,timezone
from hashlib import sha256
from statistics import mean
from services.storage_service import get_storage_service
from strategy_history_worker import simulate

PREFIX="strategy_history/"
STOPS=tuple(2.0+0.5*i for i in range(20))
HOLDS=(5,7,10,14,20,30,40,60,90,120)
COST_PCT=0.3
GAP=120
METHOD_VERSION="2-entry-day-stop-nonoverlapping-capital"

def _score(returns, penalty):
    net=[r-COST_PCT for r in returns]
    if not net:return None
    peak=equity=1.0;drawdown=0.0
    for value in net:
        equity*=max(.00001,1+value/100)
        peak=max(peak,equity)
        drawdown=max(drawdown,100*(peak-equity)/peak)
    return {"trades":len(net),"avg_pct":round(mean(net),5),
            "total_pct":round(100*(equity-1),5),
            "max_drawdown_pct":round(drawdown,5),
            "objective":round(100*(equity-1)-penalty*drawdown,5)}

def optimize(bars, portfolio):
    if portfolio not in ("AUTONOMY","SUPER_PORTFOLIO"):
        raise ValueError("Unsupported portfolio")
    dates=[str(b.get("date") or "") for b in bars]
    if len(bars)<1000 or any(not d for d in dates) or dates!=sorted(set(dates)):
        return {"status":"INSUFFICIENT_HISTORY"}
    n=len(bars);end_train=int(n*.60);end_valid=int(n*.80)
    validation=(end_train+GAP,end_valid)
    holdout=(end_valid+GAP,n)
    if validation[1]-validation[0]<140 or holdout[1]-holdout[0]<140:
        return {"status":"INSUFFICIENT_PURGED_PERIODS"}
    penalty=1.5 if portfolio=="AUTONOMY" else 1.0
    candidates=[]
    for stop in STOPS:
        for hold in HOLDS:
            tr=_score(simulate(bars[:end_train],stop,hold,non_overlapping=True),penalty)
            va=_score(simulate(bars[validation[0]:validation[1]],stop,hold,non_overlapping=True),penalty)
            if tr and va and tr["trades"]>=3 and va["trades"]>=1:
                candidates.append({"stop_pct":stop,"hold_sessions":hold,"train":tr,"validation":va})
    # Lock finalists before evaluating untouched holdout.
    finalists=sorted(candidates,key=lambda t:(-t["train"]["objective"],-t["validation"]["objective"]))[:20]
    finalists=sorted(finalists,key=lambda t:-t["validation"]["objective"])[:5]
    for f in finalists:
        f["holdout"]=_score(simulate(bars[holdout[0]:],f["stop_pct"],f["hold_sessions"],non_overlapping=True),penalty)
    return {"status":"COMPLETE_RESEARCH","portfolio":portfolio,"budget":200,
            "evaluated":len(candidates),"finalists":finalists,
            "train_end":dates[end_train-1],"validation_start":dates[validation[0]],
            "holdout_start":dates[holdout[0]],"purge_sessions":GAP,
            "cost_round_trip_pct":COST_PCT,
            "scope":"UNCONDITIONAL_ENTRY_EXIT_GRID_NOT_PORTFOLIO_REPLAY",
            "method_version":METHOD_VERSION,"capital_model":"SINGLE_ASSET_NON_OVERLAPPING",
            "production_changed":False,"promotion_eligible":False}

def run_once(limit=1):
    storage=get_storage_service()
    progress=storage.read_json(PREFIX+"progress.json",{}) or {}
    tickers=sorted(progress.get("completed_tickers") or [])
    key=PREFIX+"optimization_progress.json"
    state=storage.read_json(key,{}) or {}
    # Leave historical result documents intact; invalidate progress so the
    # corrected method recomputes them. Readers reject old method versions.
    if state.get("method_version") != METHOD_VERSION:
        state={}
    per_engine=dict(state.get("engine_totals") or {})
    for engine in ("AUTONOMY","SUPER_PORTFOLIO"):
        per_engine.setdefault(engine,{"valid_trials":0,"finalists":0,"complete_symbols":0,"insufficient_symbols":0})
    done=set(state.get("completed_tickers") or [])
    reconciled=set(state.get("aggregated_tickers") or [])
    failed=set(state.get("rejected_tickers") or [])
    if (state.get("status") == "COMPLETE_RESEARCH_PASS" and reconciled == done
            and not done.intersection(failed) and done.union(failed) == set(tickers)
            and state.get("total") == len(tickers) and state.get("processed") == len(done)
            and state.get("failed") == len(failed)):
        return {k: v for k, v in state.items() if not k.endswith("_tickers")}
    # Legacy snapshots have no per-ticker aggregation ledger. Rebuild their
    # totals from stored evidence rather than adding to untraceable counters.
    if done and "aggregated_tickers" not in state:
        per_engine={p:{"valid_trials":0,"finalists":0,"complete_symbols":0,"insufficient_symbols":0}
                    for p in ("AUTONOMY","SUPER_PORTFOLIO")}
    for old_ticker in sorted(done-reconciled)[:20]:
        digest=sha256(old_ticker.encode()).hexdigest()
        records={p:storage.read_json(PREFIX+"optimized/"+p+"/"+digest+".json",{}) or {} for p in ("AUTONOMY","SUPER_PORTFOLIO")}
        if not all(records.values()):continue
        for p,result in records.items():
            stats=per_engine[p]
            if result.get("status")=="COMPLETE_RESEARCH":
                stats["complete_symbols"]+=1
                stats["valid_trials"]+=int(result.get("evaluated") or 0)
                stats["finalists"]+=len(result.get("finalists") or [])
            else:stats["insufficient_symbols"]+=1
        reconciled.add(old_ticker)
    queue=[x for x in tickers if x not in done and x not in failed]
    from services.learning_price_archive import read_price, ArchivedPriceRequired
    archive_required = None
    for ticker in queue[:max(1,min(3,int(limit)))]:
        digest=sha256(ticker.encode()).hexdigest()
        try:
            record=read_price(storage, PREFIX+"prices/"+digest+".json")
        except ArchivedPriceRequired as exc:
            archive_required = exc.detail
            break
        try:
            results={}
            for portfolio in ("AUTONOMY","SUPER_PORTFOLIO"):
                result=optimize(record.get("bars") or [],portfolio)
                storage.write_json(PREFIX+"optimized/"+portfolio+"/"+digest+".json",
                                   {"ticker":ticker,**result})
                results[portfolio]=result["status"]
                if result["status"]=="COMPLETE_RESEARCH":
                    per_engine[portfolio]["complete_symbols"]+=1
                    per_engine[portfolio]["valid_trials"]+=int(result.get("evaluated") or 0)
                    per_engine[portfolio]["finalists"]+=len(result.get("finalists") or [])
                else:
                    per_engine[portfolio]["insufficient_symbols"]+=1
            done.add(ticker)
            reconciled.add(ticker)
        except Exception:
            failed.add(ticker)
    now=datetime.now(timezone.utc)
    started_at=state.get("started_at") or now.isoformat()
    try:
        started=datetime.fromisoformat(started_at.replace("Z","+00:00"))
        elapsed=max(0.,(now-started).total_seconds())
    except (ValueError,TypeError):
        elapsed=0.
    rate=len(done)/elapsed if elapsed>=1800 and len(done)>=5 else 0.
    eta_hours=round((len(tickers)-len(done)-len(failed))/rate/3600,1) if rate>0 else None
    new={"method_version":METHOD_VERSION,"started_at":started_at,"eta_hours":eta_hours,"status":"WAITING_ARCHIVE" if archive_required else ("COMPLETE_RESEARCH_PASS" if len(done)+len(failed)>=len(tickers) else "RUNNING"),
         "total":len(tickers),"processed":len(done),"failed":len(failed),
         "candidate_budget_per_symbol_per_portfolio":200,
         "engine_totals":per_engine,"aggregated_tickers":sorted(reconciled),
         "completed_tickers":sorted(done),"rejected_tickers":sorted(failed),
         "updated_at":datetime.now(timezone.utc).isoformat(),
         "scope":"HISTORICAL_EXIT_RESEARCH_ONLY","production_changed":False}
    if archive_required:
        new['archive_required'] = archive_required
    storage.write_json(key,new)
    return {k:v for k,v in new.items() if not k.endswith("_tickers")}
