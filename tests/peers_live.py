# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run against PlayTwice in a disposable generic multiplayer host."""
import sys
import json
import time
from cli.pw import WireError
from cli import peers, scenarios, pw, clips
import os
from pathlib import Path
from .live import session, check, token
from .match_live import command, probe, start


def refused(call, request):
    try:
        reply=pw.execute(call,pw.parse(request))
    except WireError as error:
        assert "single_player_only" in str(error),error
    else:
        check(reply,"single_player_only")


def peer_faults(call):
    case=scenarios.load_case(Path("docs/examples/pvp.pw.json"))
    for lane,axis in zip(case["phases"][0]["parallel"],(1,-1)):
        lane["steps"]=[f"do IA_Move --value=0,{axis} --ticks 18"]
    case["observe"].append(dict(id="owner",peer="@c1",event="demo.result_applied",actor="@c1"))
    case["checks"].append(dict(id="owner_applied",event="owner",after="hit",
                          match=["attempt_id","result"],within_ms=500,count=1))
    for mode in ("reject","omit"):
        time.sleep(.6)
        state=call("describe")
        armed=check(call("fixture",command=mode,target=state["target"]),"ok")["fixtures"]
        case["checks"][0]["where"]={"result":"predicted_hit" if mode=="reject" else "started"}
        case["checks"][2]["where"]={"result":"rejected" if mode=="reject" else "blocked"}
        report=peers.run(call,case,True)
        witness=call("describe")["fixtures"]["witness"]
        print(mode,report["verdict"],report.get("checks"),witness)
        assert report["cleanup"] and not report["event_gap"] and not report["clean_pass"], report
        assert witness["attempt_id"]==armed["attempt_id"]
        assert witness["predicted_by"]==witness["actor_id"]
        score=armed["attempt_id"]*10+(4 if mode=="reject" else 1)
        assert witness["authority_score"]==witness["owner_score"]==witness["observer_score"]==score
        assert witness["owner_applied"] and witness["observer_applied"]==(mode=="reject")
        assert witness["owner_display"]==score
        assert all(e["fields"]["attempt_id"]==armed["attempt_id"] for e in report["events"])
        if mode=="reject":
            assert witness["predicted_score"]==score-2 and witness["observer_display"]==score
            assert report["verdict"]=="PASS",report
            # The same evidence must refute a claim of server acceptance.
            case["checks"][2]["where"]={"result":"hit"}
            observers={o["id"]:o for o in case["observe"]}
            assert peers.judge_events(dict(report),observers,case["checks"])=="FAIL"
        else:
            assert witness["observer_display"]==0
            assert report["verdict"]=="FAIL" and report["first_failure"]=="receipt",report
            assert report["checks"]["owner_applied"]=="PASS"


def restore_conflict(call,params):
    baseline=call("describe")["network"]
    check(call("submit",**params),"running")
    assert check(call("input_probe",command="edit_lag"),"ok")["connection_lag"]==37
    stopped=check(call("control",id=params["id"],command="cancel"),"restore_failed")
    assert stopped["input_released"] and not stopped["cleanup"]
    reset=check(call("input_probe",command="reset_lag"),"ok")
    assert reset["connection_lag"]==baseline["@c2"]["NetPktLag"]
    state=call("describe")
    assert state["network"]==baseline and state["modified"]
    print("connection edit preserved and fixture reset")


def adoption(call):
    case=scenarios.load_case(Path("docs/examples/pvp.pw.json"))
    phase=case["phases"][0]
    # The template has no combat controls. The disposable fixture interprets
    # forward and backward movement as a strike and a guard.
    for lane,axis in zip(phase["parallel"],(1,-1)):
        lane["steps"]=[f"do IA_Move --value=0,{axis} --ticks 18"]
    time.sleep(.6)
    state=pw.execute(call,pw.parse(["describe","--peers"]))
    catalog=pw.execute(call,pw.parse(["adapters"]))
    assert state["adapters"]==catalog["adapters"]
    assert state["fixtures"]["active"] is None
    assert set(state["fixtures"]["available"])=={"duel","race"}
    events={a["name"] for a in catalog["adapters"] if a["kind"]=="event" and a["watch"]
            and a["status"]=="ok" and "attempt_id:number" in a["fields"] and a["meaning"]}
    assert {o["event"] for o in case["observe"]} <= events
    check(call("fixture",command="duel",target="stale"),"stale_target")
    armed=check(pw.execute(call,pw.parse(["fixture","duel","--allow-setup"])),"ok")["fixtures"]
    assert armed["active"]=="duel" and not armed["decided"]
    report=peers.run(call,case,True)
    print("duel",report["status"],report["verdict"],report.get("checks"),report.get("events"))
    assert report["modified"] and not report["clean_pass"], report
    assert report["verdict"]=="PASS"
    time.sleep(.6)
    race=check(pw.execute(call,pw.parse(["fixture","race","--allow-setup"])),"ok")["fixtures"]
    assert race["active"]=="race" and race["attempt_id"]>armed["attempt_id"]
    del case["setup"]
    case["observe"]=[dict(id="winner",peer="@s",event="demo.resolved")]
    case["checks"]=[dict(id="winner",event="winner",after_input="@c1",where={"result":"claimed"},within_ms=500,count=1)]
    for peer in ("@c1","@c2"):
        case["observe"].append(dict(id=peer,peer=peer,event="demo.result_applied"))
        case["checks"].append(dict(id=peer,event=peer,after="winner",match=["attempt_id","actor","result"],within_ms=500,count=1))
    report=peers.run(call,case)
    print("race",report["status"],report["verdict"],report.get("checks"),report.get("events"))
    assert report["verdict"]=="PASS"


def raw_inputs(call, recording):
    def run(steps):
        return peers.run(call,peers.parallel("parallel skew_ms=50 { "+steps+" }",6))
    if recording:
        check(call("recorder_test",command="keys"),"ok")
    check(call("input_probe",command="start"),"ok")
    check(run("@c2 [key W; do IA_Move --value=0,1 --ticks 2]"),"input_conflict")
    seat=next(n for n in call("describe")["peers"] if n["seat"]=="@c2")
    look=next(a for a in seat["actions"] if {"MouseX","MouseY","Mouse2D"}.intersection(a["keys"]))
    check(run(f"@c2 [do {look['name']} --value=1,0 --tap; mouse 1 1]"),"input_conflict")
    result=run("@c1 [key Q --seconds .9] | @c2 [key Q --seconds .9; key F; "
               "key RightMouseButton --ticks 3; key MiddleMouseButton; key MouseScrollUp; "
               "key MouseScrollDown; stroke 2,1,5/1,-2,4 --hold LeftMouseButton]")
    observed=call("input_probe",command="read")
    print("raw",result["status"],observed)
    assert result["status"]=="completed" and result["cleanup"],result.get("lanes")
    a,b=observed["@c1"],observed["@c2"]
    assert a["focused"] and not a.get("background") and b["background"] and not b.get("focused")
    for seat in (a,b):
        assert seat["Q_press"]==seat["Q_release"]==1 and seat["Q_held"]>3 and seat["Q_ms"]>=870
    for key in ("F","RightMouseButton","MiddleMouseButton","LeftMouseButton","MouseScrollUp","MouseScrollDown"):
        assert b[key+"_press"]==b[key+"_release"]==1 and b[key+"_held"]>=1 and key+"_press" not in a
    for metric in ("wheel_up","wheel_down","dx","dy","axis_x","axis_y","yaw","pitch"):
        assert b[metric]>0 and not a.get(metric),metric
    assert b["dx"]==b["axis_x"] and b["dy"]==b["axis_y"]
    assert result["lanes"][1]["held_ms"]>=900
    # The same mapping is safe across different players. Exercise a neutral wait and free mouse motion.
    mixed=check(run("@c1 [do IA_Move --value=0,1 --ticks 3] | @c2 [key W --ticks 3; wait .05; mouse -1 1 --ticks 4]"),"completed")
    assert mixed["route"]=="mixed" and mixed["lanes"][-1]["observed_ticks"]==4
    # Cancel while both players still hold the same button.
    check(call("input_probe",command="start"),"ok")
    params=dict(id=token(),target=call("describe")["target"],test="parallel",timeout_ms=5000,
                max_late_ms=100,max_skew_ms=50,observe_ms=0,
                lanes=[peers.raw_step(p,"key RightMouseButton --seconds 3",0) for p in ("@c1","@c2")])
    check(call("submit",**params),"running")
    time.sleep(.2)
    assert check(call("control",command="cancel",id=params["id"]),"cancelled")["cleanup"]
    time.sleep(.15)
    released=call("input_probe",command="read")
    for p in ("@c1","@c2"):
        assert released[p]["RightMouseButton_press"]==released[p]["RightMouseButton_release"]==1
    check(call("input_probe",command="start"),"ok")
    params.update(id=token(),lanes=[peers.raw_step(p,"key Q --seconds 2",0) for p in ("@c1","@c2")])
    check(call("submit",**params),"running")
    time.sleep(.2)
    check(call("input_probe",command="flush"),"ok")
    stopped=check(call("collect",id=params["id"],block=True),"hold_interrupted")
    assert stopped["cleanup"]
    time.sleep(.15)
    flushed=call("input_probe",command="read")
    for p in ("@c1","@c2"):
        assert flushed[p]["Q_press"]==1 and flushed[p]["Q_release"]==1,flushed
    check(call("input_probe",command="private"),"ok")
    time.sleep(.15)
    private=check(call("input_probe",command="resume"),"ok")
    assert private["@c2"]["Z_press"]==1
    time.sleep(.1)


def run_errors(call, expected):
    """A multiplayer receipt that holds errors: a bounded list, counts, overflow and no PASS."""
    check(call("fixture",command="errors",target=call("describe")["target"]),"ok")
    result=peers.run(call,scenarios.load_case(Path("docs/examples/replica-motion.pw.json")))
    check(result,expected)
    assert (result["verdict"],result["verdict_reason"])==("INCONCLUSIVE","unscoped_error"),result
    found=result["diagnostics"]
    size=len(json.dumps(found,separators=(",",":")))
    print("peer errors",result["verdict"],"diagnostics bytes",size,[e["count"] for e in found["errors"]])
    assert found["overflow"] and found["unscoped_error"] and size<4096,(size,found)
    assert [e["count"] for e in found["errors"]]==[5,1,1,1,1,1,1,1],found


def play(pid, expected, count, shared=False):
    until = time.monotonic() + 100
    state = {}
    while time.monotonic() < until:
        try:
            with session(pid) as call:
                state = call("describe")
                if state.get("server") == expected and state.get("ready") and sum(bool(n["seat"]) for n in state["peers"])==count:
                    break
        except (OSError, WireError):
            pass
        time.sleep(.3)
    else:
        raise AssertionError(state)
    with session(pid) as call:
        try:
            time.sleep(.5)
            state=call("describe")
            assert not state.get("modified"), "cleanup failure carried into a fresh PIE world"
            print(expected, [(n["seat"],n.get("NetGUID"),n["NetRole"]) for n in state["peers"]])
            assert {n["seat"] for n in state["peers"] if n["seat"]}=={f"@c{i+1}" for i in range(count)}
            recording=state["recorder"]
            check(call("recorder_test",command="lite"),"ok" if recording else "unavailable")
            lite=time.monotonic()
            # State paths are single-player only, and each way of asking says so.
            if state["drive"]:    # A read-only editor refuses a click before it looks at the players.
                refused(call,["ui","click","anything"])
            for request in (["state","ps:Score"],["inspect","pawn","--match","health"],
                            ["until","ps:Score>1"],["plan","expect ps:Score=1","--no-save"]):
                refused(call,request)
            scan=pw.execute(call,pw.parse(["motion","scan","--peer","@c2","--actor","pawn(@c1)","--seconds",".25"]))
            check(scan,"completed")
            assert scan["trace"][0]["NetRole"]=="SimulatedProxy"
            lanes = []
            for node in state["peers"]:
                if not node["seat"]:
                    continue
                move = next(a for a in node["actions"] if a["name"] == "IA_Move")
                lanes.append(dict(peer=node["seat"],action=move["handle"],ticks=18,
                                  value=[0,1 if node["seat"]=="@c1" else -1],offset_ms=0))
            params = dict(test="parallel",target=state["target"],id=token(),lanes=lanes,
                          max_skew_ms=60,max_late_ms=100,timeout_ms=5000,observe_ms=900)
            if not state["drive"]:
                assert not state["fixtures"]["available"]
                check(call("fixture",command="duel",target=state["target"]),"denied")
                check(call("submit",**params),"drive_disabled")
                raw=dict(params,id=token(),lanes=[peers.raw_step("@c2","key Q --seconds .9",0)])
                check(call("submit",**raw),"drive_disabled")
                check(call("input_probe",command="start"),"single_player_only")
                return
            check(call("submit",**dict(params,target="stale")),"target_changed")
            check(call("submit",**params),"running")
            check(call("submit",**params),"running")
            while True:
                time.sleep(.1)
                result=call("collect",id=params["id"])
                if result["status"]!="running":
                    break
            result=peers.complete(call,result)
            print(result["status"],result.get("lanes"),len(result.get("trace",[])))
            check(result,"completed")
            # The error list is bounded, so it cannot swell a peer receipt.
            found=result["diagnostics"]
            size=len(json.dumps(found))
            print("diagnostics bytes",size,found.get("errors",[]))
            assert len(found.get("errors",[]))<=8 and size<4096,found
            assert len(lanes)==count and result["cleanup"] and len(result["trace"])>10
            if expected=="dedicated" and count==2:
                ids=result["identities"]
                assert len(ids)==6
                for owner in ("@c1","@c2"):
                    rows=[r for r in ids if r["seat"]==owner]
                    guid=next(n["NetGUID"] for n in state["peers"] if n["seat"]==owner)
                    assert {r["WorldId"] for r in rows}=={n["WorldId"] for n in state["peers"]}
                    assert all(r["verified"] and r["NetGUID"]==guid for r in rows)
            if count==3:
                if expected=="dedicated":
                    for _ in range(16):
                        other=dict(params,id=token())
                        check(call("submit",**other),"running")
                        assert check(call("control",command="cancel",id=other["id"]),"cancelled")["cleanup"]
                    check(call("submit",**params),"id_expired")
                assert not state["fixtures"]["available"]
                combo=peers.parallel("parallel skew_ms=50 { @c1 [do IA_Move --value=1,0 --ticks 5; do IA_Move --value=-1,0 --ticks 4] | @c2 [do IA_Move --value=0,1 --ticks 8] }",4)
                steps=check(peers.run(call,combo),"completed")["lanes"]
                assert steps[1]["index"]==1 and steps[1]["injected_ms"]>steps[0]["last_ms"]
                return
            if recording:
                first=check(call("recorder_test",command="save"),"ok")
                time.sleep(.4)
                print(call("recorder_test",command="status"))
            if expected=="dedicated":
                motion=peers.run(call,scenarios.load_case(Path("docs/examples/replica-motion.pw.json")))
                print("motion",motion["status"],motion["verdict"],motion.get("checks"))
                assert motion["clean_pass"], motion
                run_errors(call, motion["status"])
                adoption(call)
                peer_faults(call)
            params.update(id=token(),setup=dict(peer="@c2",outbound=dict(NetPktLag=80,NetPktLoss=0,NetPktOrder=False,NetPktDup=0)))
            check(call("submit",**params),"running")
            stopped=check(call("control",id=params["id"],command="cancel"),"cancelled")
            assert stopped["network"]["@c2"]["NetPktLag"]==80 and stopped["cleanup"] and stopped["restored"]==stopped["baseline"]
            assert call("describe")["network"]==stopped["baseline"]
            restore_conflict(call,dict(params,id=token()))
            for field in ("NetPktLoss","NetPktDup","NetPktOrder"):
                profile=dict(NetPktLag=0,NetPktLoss=0,NetPktDup=0,NetPktOrder=False)
                profile[field]=True if field=="NetPktOrder" else 5
                params.update(id=token(),setup=dict(peer="@c2",outbound=profile))
                check(call("submit",**params),"running")
                receipt=check(call("control",id=params["id"],command="cancel"),"cancelled")
                assert receipt["network"]["@c2"][field]==profile[field]
                assert call("describe")["network"]==receipt["baseline"]
            if recording and expected=="dedicated":
                # A saved clip holds at least 30 s once that much has passed since Lite was switched on.
                while time.monotonic() < lite+30:
                    time.sleep(.5)
                    call("describe")
            raw_inputs(call, recording)
            if not recording:
                return
            save=call("recorder_test",command="f9")
            print("F9",save)
            check(save,"ok")
            assert save["id"] and save["id"]!=first["id"]
            for _ in range(50):
                time.sleep(.1)
                report=call("recorder_test",command="status")
                if not report["pending"]:
                    break
            check(call("recorder_test",command="share"),"ok")
            try:
                clip=clips.Clip(Path(os.environ["LOCALAPPDATA"])/"PawnWire/Clips",save["id"])
                print(report["summary"],clip.show(True),clip.show()["tracks"])
                assert clip.info["drops"]==0 and clip.info["counts"]["peer_input"]>=4
                keys=pw.parse(["clip","read",save["id"],"--tracks","keys"])
                edges={(r["source"],r.get("key"),r["event"]) for _,r in clip.rows(keys)}
                assert ("@c2","Q","up") in edges and ("@c2","MouseX","axis") in edges
                assert not any(k=="Z" for _,k,_ in edges)
                assert ("@c1","Q","down") in edges and ("@c1","F","down") not in edges
                profile=clip.show()["network"]
                assert profile["@s"]["transport"]==("local" if expected=="listen" else "server")
                assert all("NetPktLoss" in driver and "PIEInstance" in driver for driver in profile.values())
                query=pw.parse(["clip","read",save["id"],"--tracks","peers"])
                replicas={}
                for _,row in clip.rows(query):
                    if row.get("action")!="@c1" or not row.get("NetGUID"):
                        continue
                    assert row["WorldId"]==profile[row["source"]]["WorldId"]
                    replicas[row["source"]]=(row["NetGUID"],row["NetRole"])
                assert replicas["@s"][1]=="Authority" and replicas["@c2"][1]=="SimulatedProxy"
                assert len({v[0] for v in replicas.values()})==1 and set(replicas)==set(profile)
                if expected=="dedicated":
                    assert clip.info["duration"]>=29.9
                summary=clips.execute(pw.parse(["clip","summarize",save["id"],"--peers","@s,@c1,@c2"]))
                assert any("@s" in r.get("views",{}) for r in summary["rows"])
            finally:
                check(call("recorder_test",command="withdraw"),"ok")
        finally:
            if not shared:    # It would end the editor which other tests use.
                print(call("fixture",command="done"))


SETUPS = (("dedicated",2),("listen",2),("dedicated",3),("listen",3))


def each_setup(run):
    errors=[]
    for mode,count in SETUPS:
        try:
            run(mode,count)
        except Exception as e:
            import traceback
            traceback.print_exc()
            errors.append(e)
    assert not errors,errors


def verify(pid):
    """The same four matches in the shared test editor, each after its own play restart."""
    def run(mode,count):
        start(pid,count,mode)
        with session(pid) as call:
            probe(call,"peer_game")
        play(pid,mode,count,shared=True)
    try:
        each_setup(run)
    finally:
        with session(pid) as call:
            probe(call,"peer_game_off")
            call("recorder_test",command="off")
        # One player again, so that tests.warm finds this editor next time.
        command(pid,"play","restart","--any","--single")


if __name__=="__main__":
    each_setup(lambda mode,count: play(int(sys.argv[1]),mode,count))
