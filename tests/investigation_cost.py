# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""PawnWire-only paired workflows on the disposable door host. Run via tests.warm."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from contextlib import contextmanager
from unittest.mock import patch

from .match_live import start, command
from .live import session

ROOT=Path(__file__).resolve().parents[1]
DOOR="actor(BP_Door_C):Opened"
JUMP=["pawn:JumpCurrentCount","ps:Score"]


def measure(pid, folder, trial, group):
    record=dict(route="trial" if trial else "plan",group=group,calls=[])
    def invoke(*words):
        begin=time.perf_counter()
        result=subprocess.run([sys.executable,str(ROOT/"cli/pw.py"),"--pid",str(pid),*words],
                              capture_output=True,encoding="utf8",timeout=30)
        record["calls"].append(dict(args=list(words),out=result.stdout,err=result.stderr,
                                    code=result.returncode,ms=1000*(time.perf_counter()-begin)))
        result.check_returncode()
        return result.stdout

    def receipt(name):
        return json.loads((folder/name).read_text(encoding="utf8"))

    def compare(expected):
        answer=json.loads(invoke("compare",DOOR))
        row=answer["paths"][0]
        assert row["values"]=={"@s":expected,"@c2":expected},row

    try:
        if group=="door":
            start(pid,2,"listen")
            log=Path(os.environ["PW_HOST_LOG"])
            with session(pid) as call:
                paths=[m+"/"+DOOR for m in ("@s","@c2")]
                def truth(expected):
                    values=call("read",query="peer_state",paths=paths)["values"]
                    assert [v.get("value") for v in values]==[expected,expected],values
                truth(False)
            for seat in ("@c2","@c1"):
                name=seat[1:]+".json"
                action="do IA_Move --value=0,1 --seconds 1.5"
                offset=log.stat().st_size
                if trial:
                    shown=invoke("plan","parallel { "+seat+" ["+action+"] }","--state",DOOR,
                                 "--compare-peers","--settle",".5","--brief","--save",name)
                    assert all(p in shown for p in paths)
                    assert shown.count("false->"+("false" if seat=="@c2" else "true"))==2
                    assert ("Server_Open" in shown)==(seat=="@c2") and "@s/"+seat in shown
                else:
                    compare(False)
                    invoke("plan","parallel { "+seat+" ["+action+"; wait .5] }","--save",name)
                    compare(seat=="@c1")
                result=receipt(name)
                assert result["status"]=="completed" and result["cleanup"] and result["input_released"]
                assert not result.get("truncated") and not result.get("trace_paged")
                assert not any(l.get("cut") or l.get("stopped") for l in result["lanes"])
                assert result["lanes"][0]["simulation_s"]>=1.5
                with log.open("rb") as stream:
                    stream.seek(offset)
                    warnings=[s.decode("utf8",errors="replace").strip() for s in stream
                              if b"LogNet: Warning:" in s and b"No owning connection for actor BP_Door" in s
                              and b"Function Server_Open will not be processed" in s]
                record.setdefault("warnings",[]).append(warnings)
                assert len(warnings)==int(seat=="@c2"),warnings
                trace=result["trace"]
                track="@s/"+seat
                assert trace[-1][track][0]-trace[0][track][0]>400
                if seat=="@c2":
                    assert all(r["@s/@c1"]==trace[0]["@s/@c1"] for r in trace)
                drops=result["diagnostics"].get("dropped_calls",[])
                assert [(c["function"],c["count"]) for c in drops]==([("Server_Open",1)] if seat=="@c2" else [])
                if drops:
                    assert "BP_Door" in drops[0]["actor"]
                if trial:
                    assert "incomplete" not in shown
                    assert all("value" in p for s in result["state"] for p in s["points"])
                    assert all(not s.get("truncated") and s["last_sample_ms"]>=result["join_ms"]+500
                               for s in result["state"])
                    points={s["path"]:s["points"] for s in result["state"]}
                    assert set(points)==set(paths)
                    assert all(p[0]["value"] is False and p[-1]["value"] is (seat=="@c1") for p in points.values())
                with session(pid) as call:
                    truth(seat=="@c1")
        else:
            assert command(pid,"play","restart","--any","--single")["status"]=="ok"
            key="SpaceBar" if group=="jump" else "F"
            if trial:
                shown=invoke("observe","--trial","key "+key,"--state",JUMP[0],"--state",JUMP[1],"--settle",".1")
                assert all(shown.count(p)>=2 for p in JUMP) and "grounded" in shown
                files=list(folder.glob("*.json"))
                assert len(files)==1,files
                result=receipt(files[0].name)
            else:
                state="state "+" ".join(JUMP)
                invoke("plan",f"observe --include pawn; {state}; key {key}; wait .1; {state}; observe --include pawn",
                       "--save","jump.json")
                result=receipt("jump.json")
            states=[[v["value"] for v in r["values"]] for r in result["rows"] if r["cmd"]=="state"]
            if trial:
                states.insert(0,[r["value"] for r in result["rows"] if r["cmd"]=="bind"])
            assert result["status"]=="completed" and result["cleanup"]
            keys=[r for r in result["rows"] if r["cmd"]=="key"]
            assert len(keys)==1 and keys[0].get("release_tick") and keys[0]["status"]=="delivered"
            pawns=[r["values"]["pawn"] for r in result["rows"] if r["cmd"]=="observe"]
            assert states==[[0,0],[int(group=="jump"),0]],states
            assert pawns[0]["grounded"] and pawns[-1]["grounded"] is (group!="jump"),pawns
            assert (pawns[-1]["pos"][2]-pawns[0]["pos"][2]>10)==(group=="jump")
        record["passed"]=True
    except Exception as e:
        record.update(passed=False,error=repr(e))
    finally:
        (folder/"record.json").write_text(json.dumps(record),encoding="utf8")
        print(folder.name,record["passed"],record.get("error",""),flush=True)
    return record["passed"]


def verify(pid):
    root=Path(os.environ["PW_TRIAL_RUN"]).resolve()
    root.mkdir(parents=True,exist_ok=False)
    scores=[]
    with patch("tests.art_recheck_live.Stock",side_effect=AssertionError("unexpected stock call")) as stock:
        for group in ("jump","wrong","door"):
            for index,trial in enumerate((False,True,True,False)):
                folder=root/(group+str(index))
                folder.mkdir()
                with patch.dict(os.environ,{"PAWNWIRE_OUTPUT_DIR":str(folder)}), working(folder):
                    scores.append(measure(pid,folder,trial,group))
        stock.assert_not_called()
    assert all(scores),scores


@contextmanager
def working(folder):
    old=Path.cwd()
    try:
        os.chdir(folder)
        yield
    finally:
        os.chdir(old)
