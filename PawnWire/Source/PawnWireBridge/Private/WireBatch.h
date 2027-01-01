// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "WireInspection.h"
#include "LiveCapture.h"
#include "LiveDelta.h"
#include "Traversal.h"
#include "WireVerification.h"
#include "LiveArt.h"
#include "LiveSurface.h"
#include "WirePose.h"
#include "StatePath.h"

namespace PawnWire
{
// One foreground owner. Only the parent occupies the idempotency cache.
struct FWireBatch
{
    TStrongObjectPtr<UPawnWireArtListener> Art;
    TUniquePtr<FSurfaceRead> Surface;
    TSharedPtr<FWirePose> Pose;
    TUniquePtr<FRunDiagnostics> Diagnostics;
    TArray<FAllowedError> Allow;    // From the case, until the diagnostics take it.
    FLiveDelta Previous;
    FLiveDelta::FDeforms Deformed;  // Meshes whose own shape changed after the plan acted.
    TWeakObjectPtr<UMeshComponent> FormFocus;
    FLiveReads::FForm BeforeForm;
    bool AmbiguousForm=false;
    bool Acted=false;
    TFunction<void()> OnClose;
    TFunction<void(const FString&,int32)> DeferClose;
    // The target of the last aim, which a later picture is judged against.
    TWeakObjectPtr<AActor> SeenActor;
    TWeakObjectPtr<UMeshComponent> SeenMesh;
    TOptional<FVector> SeenPoint;
    int32 SeenInstance=INDEX_NONE;
    bool AimBlocked=false;
    FValues During;
    int Suppressed=0;
    int DeltaLimit=0;
    double AdapterRevision=0;
    bool Adapter=false;
    bool Probe=false, InitialCursor=false;
    FVector LastPosition=FVector::ZeroVector;
    double NextSample=0;
    FObject Result;
    FValues Steps, Rows;
    TOptional<FRotator> SavedView;
    TMap<FString,FObject> Marks;
    TMap<FString,TArray<FVector>> Samples;
    FObject LastShape;
    TMap<FString,FObject> Observations;
    TOptional<bool> Changed;
    double HitTime=-1;      // Simulation time of the last awaited event, until the next input.

    static bool ValidObservation(const FObject& Q)
    {
        TArray<FString> Keys;
        Field(Q,TEXT("include")).ParseIntoArray(Keys,TEXT(","),false);
        if (Keys.IsEmpty() || Keys.Num()>9) return false;
        TSet<FString> Seen;
        for (const auto& K:Keys)
        {
            if (Seen.Contains(K)) return false;
            Seen.Add(K);
            if (K!=TEXT("pawn") && K!=TEXT("camera") && K!=TEXT("inputs") && K!=TEXT("hud") &&
                K!=TEXT("nearby") && K!=TEXT("focus") && !((K==TEXT("actor") || K==TEXT("properties") ||
                    K==TEXT("report")) && !Field(Q,TEXT("actor")).IsEmpty()))
                return false;
        }
        return Seen.Contains(TEXT("report")) ? HasReport(Field(Q,TEXT("report"))) : !Q->HasField(TEXT("report"));
    }
    double IdleMotion=0;
    TMap<FString,FObject> Bindings;
    FObject Stream;
    int32 StreamStep=INDEX_NONE;
    FValues Series;
    // A path sample waits here as read values, and becomes its row in Series when the series ends.
    struct FPathSample { int32 Row=0, Step=0; int64 Tick=0; double Sim=0; TArray<FStateValue> Values; };
    TArray<FPathSample> PathSamples;
    int Dropped=0;
    int64 StreamTick=-1;
    TMap<FString,TPair<FVector,FRotator>> Poses;
    double PredicateStart=-1;
    // Paths are parsed and resolved before the first input, by step index.
    TMap<int32,TSharedPtr<FStateCondition>> Conditions;
    TMap<int32,TArray<FStatePath>> Paths;
    // The value each waiting step had before the latest input ahead of it.
    TMap<int32,FStateValue> StateBefore;
    double InputSim=-1;         // Simulation time of the latest input step's start.
    bool StateLost=false;       // The current wait has read an unavailable value.
    TArray<double> StateMs;     // One entry per tick that read paths, with --profile only.
    double StateSeriesMs=0;     // Building the path samples' rows, once, with --profile only.
    bool Setup=false, Holds=false, Resumes=false;
    uint64 HoldGeneration=0;
    bool HasControl() const { return Holds || Resumes; }
    bool Branch=true;
    FString Id, Target, Watch;
    double Deadline=0, SimDeadline=0, Start=0, StartStep=0, QuietSince=0, NextSearch=0;
    bool Child=false, Sampled=false, Profile=false;
    FVector Center=FVector::ZeroVector, Extent=FVector::ZeroVector;
    TArray<double> ArtMs, SurfaceMs;    // One entry per tick, with --profile only.
    double ArtArmMs=0, SubmitMs=0, ObserveMs=0, ProjectionMs=0, First=0, Last=0, QueueMs=0;

    FObject Step() const { return Steps[Rows.Num()]->AsObject(); }

    // Errors the case expects: at most eight, each a category and a text of 8 to 256 characters.
    static bool Duration(const FObject& Q,const TCHAR* Name,double Max)
    {
        double V;
        return Q->HasTypedField<EJson::Number>(Name) && Q->TryGetNumberField(Name,V) && V>=.01 && V<=Max;
    }

    static bool ValidChecks(const FObject& Q)
    {
        const FValues* Checks;
        if (!Q->TryGetArrayField(TEXT("checks"),Checks) || Checks->Num()>16) return false;
        for (const auto& V:*Checks)
        {
            if (V->Type!=EJson::Object) return false;
            auto C=V->AsObject();
            auto Key=Field(C,TEXT("field")), Op=Field(C,TEXT("cmp"));
            static const TSet<FString> Allowed={TEXT("width"),TEXT("height"),TEXT("bow"),TEXT("shift"),
                TEXT("distance"),TEXT("yaw"),TEXT("pitch"),TEXT("world_change"),TEXT("change"),
                TEXT("dw"),TEXT("dh"),TEXT("db"),TEXT("mid"),TEXT("aspect"),TEXT("bow_ratio"),
                TEXT("tip0"),TEXT("tip1"),TEXT("asymmetry"),TEXT("symmetry"),TEXT("roughness"),
                TEXT("holes"),TEXT("regions"),TEXT("end0_angle"),TEXT("end1_angle"),TEXT("end0_cap"),TEXT("end1_cap"),
                TEXT("concavity"),TEXT("taper"),TEXT("fill")};
            if (!Allowed.Contains(Key)) return false;
            if (Op!=TEXT("<") && Op!=TEXT(">") && Op!=TEXT("<=") && Op!=TEXT(">=")) return false;
            if (!C->HasTypedField<EJson::Number>(TEXT("threshold"))) return false;
        }
        return true;
    }

    static void Check(const FObject& Q,const FObject& R)
    {
        if (Field(R,TEXT("status"))!=TEXT("ok")) return;
        for (const auto& V:Q->GetArrayField(TEXT("checks")))
        {
            auto C=V->AsObject();
            auto Op=Field(C,TEXT("cmp"));
            double N=C->GetNumberField(TEXT("threshold")), X;
            if (!R->TryGetNumberField(Field(C,TEXT("field")),X))
                R->SetStringField(TEXT("status"),TEXT("unavailable_measure"));
            else if (Op==TEXT("<") ? X<N : Op==TEXT(">") ? X>N : Op==TEXT("<=") ? X<=N : X>=N) continue;
            else R->SetStringField(TEXT("status"),TEXT("condition_failed"));
            R->SetStringField(TEXT("check"),Field(C,TEXT("expr")));
            return;
        }
    }

    void Measure(const FObject& Q,const FObject& R,TArray<FVector>& Points)
    {
        if (Field(R,TEXT("status"))!=TEXT("ok")) return;
        const FString Mark=Field(Q,TEXT("mark")), Compare=Field(Q,TEXT("compare"));
        if (!Compare.IsEmpty())
        {
            auto Base=Marks.FindRef(Compare);
            if (!Base || Field(Base,TEXT("watch"))!=Watch || Field(Base,TEXT("basis"))!=Field(R,TEXT("basis"))
                || !R->HasField(TEXT("width")) || !Base->HasField(TEXT("width")))
            { R->SetStringField(TEXT("status"),TEXT("incompatible_baseline")); return; }
            const FString Role=Field(Q,TEXT("trial_role"));
            const bool Trial=Role==TEXT("edit") || Role==TEXT("ambient") || Role==TEXT("recovery");
            double Max=0;
            for (auto Key:{TEXT("width"),TEXT("height"),TEXT("bow"),TEXT("mid"),TEXT("tip0"),TEXT("tip1")})
            {
                double X=0,Y=0;
                if (Trial && (!Base->HasField(Key) || !R->HasField(Key))) continue;
                if (Base->TryGetNumberField(Key,X)!=R->TryGetNumberField(Key,Y))
                { R->SetStringField(TEXT("status"),TEXT("incompatible_baseline")); return; }
                if (!Base->HasTypedField<EJson::Number>(Key)) continue;
                Max=FMath::Max(Max,FMath::Abs(X-Y));
                if (!FString(Key).StartsWith(TEXT("tip"))) R->SetNumberField(FString(TEXT("d"))+FString(Key).Left(1),Y-X);
            }
            for (auto Key:{TEXT("center"),TEXT("size_cm"),TEXT("profile"),TEXT("thickness")})
            {
                const FValues *A=nullptr,*B=nullptr;
                if (Trial && (!Base->HasField(Key) || !R->HasField(Key))) continue;
                if (Base->TryGetArrayField(Key,A)!=R->TryGetArrayField(Key,B) || (A && A->Num()!=B->Num()))
                { R->SetStringField(TEXT("status"),TEXT("incompatible_baseline")); return; }
                if (!A) continue;
                for (int I=0; I<A->Num(); ++I)
                {
                    if (Trial && (*A)[I]->Type!=(*B)[I]->Type) continue;
                    if ((*A)[I]->Type!=(*B)[I]->Type)
                    { R->SetStringField(TEXT("status"),TEXT("incompatible_baseline")); return; }
                    if ((*A)[I]->Type==EJson::Number)
                        Max=FMath::Max(Max,FMath::Abs((*A)[I]->AsNumber()-(*B)[I]->AsNumber()));
                }
            }
            const auto* Before=Samples.Find(Compare);
            if (!Before || Before->Num()!=Points.Num())
            { R->SetStringField(TEXT("status"),TEXT("sample_changed")); return; }
            double WorldChange=0;
            for (int I=0; I<Points.Num(); ++I)
                WorldChange=FMath::Max(WorldChange,FVector::Distance((*Before)[I],Points[I]));
            R->SetNumberField(TEXT("world_change"),WorldChange);
            // The sampled envelope can jump a bin even when vertices barely move.
            // Only explicitly tagged experiment steps participate in calibration.
            if (Role==TEXT("ambient")) IdleMotion=FMath::Max(IdleMotion,WorldChange);
            if (Role==TEXT("edit"))
            {
                const double NoiseFloor=2.*IdleMotion;
                R->SetNumberField(TEXT("idle_motion"),IdleMotion);
                if (WorldChange<=NoiseFloor)
                {
                    R->SetStringField(TEXT("status"),TEXT("condition_failed"));
                    R->SetStringField(TEXT("check"),TEXT("above_idle_noise"));
                }
            }
            R->SetNumberField(TEXT("change"),FMath::Max(Max,WorldChange));
        }
        if (!Mark.IsEmpty()) { Marks.Add(Mark,R); Samples.Add(Mark,MoveTemp(Points)); }
        LastShape=R;
        Check(Q,R);
    }

    // Optional is a permission to continue on absence. Check the actual
    // operation here and again when consuming a row, even for raw clients.
    static bool CanSkip(const FObject& S)
    {
        const auto Cmd=Field(S,TEXT("cmd"));
        if (S->HasField(TEXT("test")) || S->HasField(TEXT("expect")) || S->HasField(TEXT("compare")) ||
            S->HasField(TEXT("check")) || S->HasField(TEXT("bind")) || S->HasField(TEXT("sample")) ||
            S->HasField(TEXT("fact_condition")) || S->HasField(TEXT("condition"))) return false;
        if (Cmd==TEXT("shape"))
        {
            const FValues* Checks=nullptr;
            return S->TryGetArrayField(TEXT("checks"),Checks) && Checks->IsEmpty();
        }
        if (S->HasField(TEXT("checks"))) return false;
        if (Cmd==TEXT("adapter")) return Field(S,TEXT("mode"))==TEXT("read") || Field(S,TEXT("mode"))==TEXT("wait");
        return Cmd==TEXT("track") || Cmd==TEXT("read") || Cmd==TEXT("state") ||
            Cmd==TEXT("await_event") || Cmd==TEXT("stable") ||
            (Cmd==TEXT("motion") && Field(S,TEXT("op"))==TEXT("await") && !S->HasField(TEXT("metric")));
    }

    bool Begin(const FObject& Q,const FString& RunId,double Sim)
    {
        *this=FWireBatch{};
        const FValues* Program;
        if (!Duration(Q,TEXT("timeout"),120) || !Q->TryGetArrayField(TEXT("steps"),Program) ||
            Program->IsEmpty() || Program->Num()>48) return false;
        const auto Mode=Field(Q,TEXT("delta"));
        if (Mode==TEXT("compact")) DeltaLimit=6;
        else if (Mode==TEXT("gameplay")) DeltaLimit=12;
        else if (Mode==TEXT("full")) DeltaLimit=32;
        else if (!Mode.IsEmpty() && Mode!=TEXT("off")) return false;
        Q->TryGetBoolField(TEXT("probe"),Probe);
        Watch=Field(Q,TEXT("watch"));
        TMap<FString,FString> Profiles;
        bool Conditional=false;
        bool Compared=false;
        bool Bound=!Watch.IsEmpty();
        bool ArtOn=false;
        Q->TryGetBoolField(TEXT("art"),ArtOn);
        if (Q->HasField(TEXT("watch")) && !Bound) return false;
        for (const auto& V:*Program)
        {
            if (V->Type!=EJson::Object) return false;
            auto S=V->AsObject();
            const auto Cmd=Field(S,TEXT("cmd")), Test=Field(S,TEXT("test")), Query=Field(S,TEXT("query"));
            if ((Cmd==TEXT("inputs"))!=(Test==TEXT("inputs")) ||
                (S->HasField(TEXT("controls")) && Test!=TEXT("inputs"))) return false;
            Conditional |= Cmd==TEXT("if") || Cmd==TEXT("else") || Cmd==TEXT("end");
            if (S->HasField(TEXT("optional")) && (!S->HasTypedField<EJson::Boolean>(TEXT("optional")) ||
                (S->GetBoolField(TEXT("optional")) && !CanSkip(S)))) return false;
            if (S->HasField(TEXT("watch")) || S->HasField(TEXT("target")) || S->HasField(TEXT("id"))) return false;
            if (Cmd==TEXT("adapter")) { Adapter=true; if (S->HasField(TEXT("test"))) return false; }
            else if (Cmd==TEXT("state") || Cmd==TEXT("bind") || Cmd==TEXT("sample"))
            {
                const FValues* List=nullptr;
                if (S->HasField(TEXT("test")) || !S->TryGetArrayField(TEXT("paths"),List) || List->IsEmpty() ||
                    List->Num()>16 || (Cmd==TEXT("bind") && (List->Num()!=1 || Field(S,TEXT("bind")).IsEmpty()))) return false;
                for (const auto& Path:*List) if (Path->Type!=EJson::String) return false;
            }
            else if (Cmd==TEXT("expect"))
            {
                double Seconds=0;
                const FObject* State=nullptr;
                if (S->HasField(TEXT("test")) || !S->TryGetObjectField(TEXT("state"),State) ||
                    !S->TryGetNumberField(TEXT("within"),Seconds) || !(Seconds>=0 && Seconds<=10)) return false;
            }
            else if (Cmd==TEXT("guard"))
            {
                if (V!=(*Program)[0] || S->Values.Num()!=2 || !S->HasTypedField<EJson::Object>(TEXT("args"))) return false;
            }
            else if (Cmd==TEXT("setup") || Cmd==TEXT("finish_series"))
            {
                if (S->HasField(TEXT("test"))) return false;
                if (Cmd==TEXT("setup"))
                {
                    const auto Op=Field(S,TEXT("operation"));
                    if (S->HasField(TEXT("query"))) return false;
                    if (Op==TEXT("hold") || Op==TEXT("resume"))
                    {
                        const FObject* Args=nullptr;
                        if (S->Values.Num()!=3 || !S->TryGetObjectField(TEXT("args"),Args) ||
                            !Args || !*Args || !(*Args)->Values.IsEmpty()) return false;
                        if (Op==TEXT("hold"))
                        {
                            if (V!=Program->Last()) return false;
                            Holds=true;
                        }
                        else
                        {
                            if (V!=(*Program)[0]) return false;
                            Resumes=true;
                        }
                    }
                    else Setup=true;
                }
            }
            else if (Cmd==TEXT("motion")) { if (S->HasField(TEXT("test"))) return false; }
            else if (Cmd==TEXT("observe"))
            {
                if (S->HasField(TEXT("test")) || !ValidObservation(S)) return false;
                const FString Mark=Field(S,TEXT("mark")), Compare=Field(S,TEXT("compare"));
                const FString Signature=Field(S,TEXT("include"))+TEXT(":")+Field(S,TEXT("actor"))+TEXT(":")+Field(S,TEXT("report"));
                if (!Compare.IsEmpty() && Profiles.FindRef(Compare)!=Signature) return false;
                Compared=!Compare.IsEmpty() && !Field(S,TEXT("include")).Contains(TEXT("properties")) && !S->HasField(TEXT("report"));
                if (!Mark.IsEmpty()) Profiles.Add(Mark,Signature);
            }
            else if (Cmd==TEXT("if") && S->HasField(TEXT("changed")))
            {
                if (!Compared || S->HasField(TEXT("test")) || S->HasField(TEXT("fact_condition"))) return false;
                Compared=false;
            }
            else if (Cmd==TEXT("if") && S->HasField(TEXT("fact_condition")))
            {
                if(!S->HasField(TEXT("expect")) || S->HasField(TEXT("test")))return false;
                Adapter=true;
            }
            else if (Cmd==TEXT("if")) { if (!Bound || !ValidChecks(S)) return false; }
            else if (Cmd==TEXT("else") || Cmd==TEXT("end")) {}
            else if (Cmd==TEXT("track"))
            {
                if (Query!=Cmd || (S->HasField(TEXT("await_s")) && !Duration(S,TEXT("await_s"),10))) return false;
                Bound=true;
            }
            else if (Cmd==TEXT("shape"))
            {
                const bool Own=S->HasField(TEXT("mesh"));     // A mesh handle: the step watches that mesh itself.
                if ((!Bound && !Own) || Query!=Cmd || !ValidChecks(S)) return false;
                Bound=true;
            }
            else if (Cmd==TEXT("shot")) { if (!FLiveCapture::Valid(S)) return false; }
            else if (Cmd==TEXT("await_event"))
            {
                const auto Kind=Field(S,TEXT("kind")), Name=Field(S,TEXT("name"));
                if (!ArtOn || S->HasField(TEXT("test")) || (Kind!=TEXT("fx") && Kind!=TEXT("montage")) ||
                    Name.Len()>128 || (Name.IsEmpty() && (Kind==TEXT("fx") || S->HasField(TEXT("name")))) ||
                    !Duration(S,TEXT("timeout"),10)) return false;
            }
            else if (Cmd==TEXT("read")) { if (S->HasField(TEXT("query")) && Query!=TEXT("hud")) return false; }
            else if (Cmd==TEXT("wait")) { if (!Duration(S,TEXT("seconds"),4) || (S->HasField(TEXT("settle")) && !Duration(S,TEXT("settle"),4))) return false; }
            else if (Cmd==TEXT("stable"))
            {
                if (!Bound || !Duration(S,TEXT("seconds"),4) || !Duration(S,TEXT("timeout"),10)) return false;
            }
            else if (Cmd==TEXT("mouse") || Cmd==TEXT("stroke") || Cmd==TEXT("key"))
            {
                if (Test!=TEXT("key")) return false;
            }
            else if (Cmd==TEXT("click") || Cmd==TEXT("inputs")) { if (Test!=Cmd) return false; }
            else if (Cmd==TEXT("do") ? Test!=TEXT("action") :
                (Cmd!=TEXT("until") && Cmd!=TEXT("traverse")) || Test!=Cmd) return false;
        }
        if (HasControl() && (Conditional || Probe || Q->HasField(TEXT("allow_errors")))) return false;
        Steps=*Program;
        Id=RunId;
        Target=Field(Q,TEXT("target"));
        Result=Status(TEXT("running"));
        Result->SetStringField(TEXT("id"),Id);
        Start=StartStep=QuietSince=FPlatformTime::Seconds();
        Deadline=Start+Q->GetNumberField(TEXT("timeout"));
        SimDeadline=Sim+Q->GetNumberField(TEXT("timeout"));
        double Sent;
        if (Q->TryGetNumberField(TEXT("sent_s"),Sent))
        {
            Profile=true;
            QueueMs=(FPlatformTime::ToSeconds64(FPlatformTime::Cycles64())-Sent)*1000;
        }
        return true;
    }

    void Mark(const FObject& R,const TCHAR* Name) const
    {
        R->SetNumberField(Name,(FPlatformTime::Seconds()-Start)*1000);
    }

    void Dispatch(int64 Tick)
    {
        if (!Result) return;
        if (Profile) Input(FPlatformTime::Seconds());
        if (Result->HasField(TEXT("first_input")) || Result->HasField(TEXT("input_unknown"))) return;
        auto At=MakeShared<FJsonObject>();
        At->SetNumberField(TEXT("step"),Rows.Num()+1);
        At->SetNumberField(TEXT("tick"),Tick);
        At->SetStringField(TEXT("cmd"),Field(Step(),TEXT("cmd")));
        Result->SetObjectField(TEXT("first_input"),At);
    }

    void Intervene(const FString& Operation,int64 Tick)
    {
        auto At=MakeShared<FJsonObject>();
        At->SetNumberField(TEXT("step"),Rows.Num()+1);
        At->SetNumberField(TEXT("tick"),Tick);
        At->SetStringField(TEXT("operation"),Operation);
        Result->SetObjectField(TEXT("last_intervention"),At);
        if (Result->HasField(TEXT("first_input"))) Result->SetBoolField(TEXT("after_input"),true);
        else if (Result->HasField(TEXT("input_unknown"))) Result->RemoveField(TEXT("after_input"));
    }

    void Input(double Now)
    {
        if (!First) First=Now;
        Last=Now;
    }

    void Close(const FString& Code,int32 Failed=0)
    {
        if (!Result) return;
        if (DeferClose) { DeferClose(Code,Failed); return; }
        // CloseValues can retain the interrupted step as a row during OnClose.
        // Capture its index before that row changes the count.
        const int32 ClosingStep=Failed ? Failed : Rows.Num()+1;
        if (OnClose) { const auto Once=MoveTemp(OnClose); OnClose=nullptr; Once(); }
        if (Pose)
        {
            if (Code==TEXT("completed")) Result->SetObjectField(TEXT("pose"),Pose->Result());
            Pose.Reset();
        }
        if (Surface)
        {
            if (Code==TEXT("completed")) Result->SetObjectField(TEXT("surface"),Surface->Finish());
            Surface.Reset();
        }
        if (UObjectInitialized() && IsValid(Art.Get()))
        {
            // A wait that timed out needs its timeline most.
            Art->Close(Code==TEXT("completed") || Code==TEXT("event_timeout") ? Result : FObject());
            Art.Reset();
        }
        if (Diagnostics) { Diagnostics->Finish(Result); Diagnostics.Reset(); }
        if (!Result->HasField(TEXT("cleanup"))) Result->SetBoolField(TEXT("cleanup"),true);
        Result->SetStringField(TEXT("status"),Code);
        Result->SetArrayField(TEXT("rows"),Rows);
        // Managed disposal is outside the body and has no case instruction.
        if (Code!=TEXT("completed") && Code!=TEXT("cleanup_unconfirmed"))
            Result->SetNumberField(TEXT("step"),ClosingStep);
        if (Profile)
        {
            auto T=MakeShared<FJsonObject>();
            T->SetNumberField(TEXT("queue_ms"),QueueMs);
            T->SetNumberField(TEXT("submit_ms"),SubmitMs);
            T->SetNumberField(TEXT("observe_ms"),ObserveMs);
            T->SetNumberField(TEXT("projection_ms"),ProjectionMs);
            auto Tail=[&T](const TCHAR* Name,TArray<double>& All)
            {
                if (All.IsEmpty()) return;
                All.Sort();
                auto Row=MakeShared<FJsonObject>();
                Row->SetNumberField(TEXT("ticks"),All.Num());
                Row->SetNumberField(TEXT("p50"),All[All.Num()/2]);
                Row->SetNumberField(TEXT("p95"),All[FMath::Max(0,FMath::CeilToInt(All.Num()*.95)-1)]);
                Row->SetNumberField(TEXT("max"),All.Last());
                T->SetObjectField(Name,Row);
            };
            if (!ArtMs.IsEmpty()) T->SetNumberField(TEXT("art_arm_ms"),ArtArmMs);
            Tail(TEXT("art_tick_ms"),ArtMs);
            Tail(TEXT("surface_tick_ms"),SurfaceMs);
            Tail(TEXT("state_tick_ms"),StateMs);
            if (StateSeriesMs>0) T->SetNumberField(TEXT("state_series_ms"),StateSeriesMs);
            if (First)
            {
                T->SetNumberField(TEXT("first_input_ms"),(First-Start)*1000);
                T->SetNumberField(TEXT("last_input_ms"),(Last-Start)*1000);
            }
            Mark(T,TEXT("completion_ms"));
            Result->SetObjectField(TEXT("timing"),T);
        }
        Previous={};
        During.Reset();
        ArtMs.Reset();
        SurfaceMs.Reset();
        StateMs.Reset();
        PathSamples.Reset();
        StateSeriesMs=0;
        Conditions.Reset();
        Paths.Reset();
        StateBefore.Reset();
        Profile=false;
        Result.Reset();
        Steps.Reset();
        Rows.Reset();
    }

    // A step marked optional whose subject is not there, or whose event did not come, says none or gone and the plan
    // goes on. Any other failure stops it as before, and a check can never be marked.
    bool Skip(const FObject& Program,const FObject& Row,FString& Code)
    {
        bool Optional=false;
        if (!Program->HasTypedField<EJson::Boolean>(TEXT("optional")) ||
            !Program->TryGetBoolField(TEXT("optional"),Optional) || !Optional || !CanSkip(Program)) return false;
        static const TCHAR* Gone[]={TEXT("stale_watch"),TEXT("stale_mesh"),TEXT("stale_actor"),TEXT("stale_handle"),
            TEXT("stale_instance"),TEXT("mesh_gone"),TEXT("mesh_hidden")};
        static const TCHAR* None[]={TEXT("probe_unavailable"),TEXT("unknown_state"),TEXT("event_timeout"),
            TEXT("wait_timeout"),TEXT("mesh_unavailable"),TEXT("unstable"),TEXT("state_unavailable")};
        const TCHAR* Word=nullptr;
        for (const TCHAR* Known:Gone) if (Code==Known) Word=TEXT("gone");
        for (const TCHAR* Known:None) if (Code==Known) Word=TEXT("none");
        if (!Word) return false;
        Row->SetStringField(TEXT("reason"),Code);
        Row->SetStringField(TEXT("status"),Word);
        Code=Word;
        FString Name;
        if (Program->TryGetStringField(TEXT("name"),Name)) Row->SetStringField(TEXT("name"),Name);
        // Nothing later may take an earlier measurement or watch for the one that was not there.
        const FString Cmd=Field(Row,TEXT("cmd"));
        if (Cmd==TEXT("track") || Cmd==TEXT("shape")) LastShape.Reset();
        if (Cmd==TEXT("track")) Watch.Reset();
        return true;
    }

    bool Append(const FObject& Row)
    {
        Child=false;
        const FObject Current=Step();     // Step() is the next one once the row is added.
        if (Result->HasField(TEXT("start_guard")) || Result->HasField(TEXT("suite_case")))
        {
            Row->SetStringField(TEXT("id"),Id);
            if (Current->HasField(TEXT("bind"))) Row->SetStringField(TEXT("bind"),Field(Current,TEXT("bind")));
        }
        Row->SetStringField(TEXT("cmd"),Field(Current,TEXT("cmd")));
        Row->SetNumberField(TEXT("step"),Rows.Num()+1);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
        auto Code=Field(Row,TEXT("status"));
        const FString Command=Field(Current,TEXT("cmd"));
        if (!Row->HasField(TEXT("skipped")) && (Command==TEXT("traverse") || Command==TEXT("mouse")))
        {
            bool Guard=false;
            AimBlocked=Current->TryGetBoolField(TEXT("guard_aim"),Guard) && Guard &&
                Field(Row,TEXT("visibility_reason"))==TEXT("in_way");
        }
        const bool Missed=Skip(Current,Row,Code);
        bool Clean=false, Skipped=false;
        Row->TryGetBoolField(TEXT("skipped"),Skipped);
        if (Command==TEXT("inputs") && !Skipped && (Row->HasField(TEXT("controls")) || Code==TEXT("delivered")) &&
            (!Row->TryGetBoolField(TEXT("cleanup"),Clean) || !Clean))
        {
            Result->SetBoolField(TEXT("cleanup"),false);
            if (Code==TEXT("delivered")) Code=TEXT("release_unconfirmed");
        }
        bool Unreleased=false;
        bool Released=true;
        if((Row->TryGetBoolField(TEXT("release_unavailable"),Unreleased) && Unreleased) ||
           (Row->TryGetBoolField(TEXT("viewport_up"),Released) && !Released) ||
           (Row->TryGetBoolField(TEXT("jump_up"),Released) && !Released) ||
           Code==TEXT("release_unobserved"))
        {
            Result->SetBoolField(TEXT("cleanup"),false);
            Code=TEXT("release_unavailable");
        }
        if (!Missed && Code!=TEXT("ok") && Code!=TEXT("matched") && Code!=TEXT("completed") &&
            Code!=TEXT("delivered") && Code!=TEXT("aimed"))
        {
            Close(Code,Rows.Num());
            return false;
        }
        if (Rows.Num()==Steps.Num()) { Close(TEXT("completed")); return false; }
        StartStep=QuietSince=FPlatformTime::Seconds();
        Sampled=false;
        PredicateStart=-1;
        StateLost=false;
        NextSearch=NextSample=0;
        During.Reset();
        Suppressed=0;
        return true;
    }
};
}
