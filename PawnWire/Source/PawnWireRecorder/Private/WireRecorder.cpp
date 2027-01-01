// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRecorder.h"
#include "WireHistory.h"
#include "Windows/WindowsHWrapper.h"
#include "WireRecovery.h"
#if WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"
#include "Components/BoxComponent.h"
#include "Editor.h"
#endif
#include "Interfaces/IPluginManager.h"
#if PW_TEST_HOST
#include "TestBlocker.h"
#include "SealProbe.h"
#include "KillTrial.h"
#include "InputKeyEventArgs.h"
#include "RenderTimer.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#endif
#include "WireAdapters.h"
#include "WireInspection.h"
#include "ErrorText.h"
#include "WireSchema.h"
#include "WireJson.h"
#include "PlayState.h"
#include "Algo/AllOf.h"
#include "Engine/World.h"
#include "Camera/PlayerCameraManager.h"
#include "Animation/AnimInstance.h"
#include "Animation/AnimMontage.h"
#include "Components/SkeletalMeshComponent.h"
#include "WireFX.h"
#include "WireScriptException.h"
#include "UObject/Stack.h"
#include "Misc/OutputDeviceRedirector.h"
#include "Misc/CoreDelegates.h"
#include "Misc/FileHelper.h"
#include "Misc/App.h"
#include "Serialization/JsonSerializer.h"
#include "HAL/FileManager.h"

using namespace PawnWire;

void UCaptureListener::Hit(AActor* Self, AActor* Other, FVector, const FHitResult& Info)
{
    if (!IsInGameThread()) return;
    if (!Owner) return;
    if (Self == Owner->Player.Get()) { Owner->Contact(Other,Info); return; }

}
void UCaptureListener::StartMontage(UAnimMontage* Montage)
{
    if (Owner) Owner->Montage(Montage, TEXT("montage_start"));
}
void UCaptureListener::EndMontage(UAnimMontage* Montage, bool Interrupted)
{
    if (Owner) Owner->Montage(Montage, Interrupted ? TEXT("montage_interrupted") : TEXT("montage_end"));
}
void UCaptureListener::FinishFX(UObject* Component)
{
    if (Owner) Owner->Effect(Cast<UActorComponent>(Component),TEXT("completed"));
}

static void CompletionHook(UActorComponent* System, UCaptureListener* Sink, bool Add)
{
    // Keep Niagara optional. Bind only the known one-object signature.
    if (!System->GetClass()->GetPathName().Equals(TEXT("/Script/Niagara.NiagaraComponent"))) return;
    auto* P = FindFProperty<FMulticastDelegateProperty>(System->GetClass(),TEXT("OnSystemFinished"));
    if (!P || !P->SignatureFunction || P->SignatureFunction->NumParms != 1 ||
        !CastField<FObjectProperty>(P->SignatureFunction->ChildProperties)) return;
    FScriptDelegate D;
    D.BindUFunction(Sink,GET_FUNCTION_NAME_CHECKED(UCaptureListener,FinishFX));
    void* Address = P->ContainerPtrToValuePtr<void>(System);
    if (Add) P->AddDelegate(D,System,Address);
    else P->RemoveDelegate(D,System,Address);
}

void UCaptureListener::ActivateFX(UActorComponent* Component, bool)
{
    if (Owner) Owner->Effect(Component,TEXT("activated"));
}
void UCaptureListener::DeactivateFX(UActorComponent* Component)
{
    if (Owner) Owner->Effect(Component,TEXT("deactivated"));
}

namespace PawnWire
{
static constexpr int32 DetailBudget = 1800*1024;
// Contacts and their snapshots may take this many of a block's rows, and four fifths of its detail budget.
static constexpr int32 IncidentRowLimit = 240;
static constexpr int32 IncidentByteLimit = DetailBudget*4/5;
static constexpr int32 MiB = 1024*1024;
static double Clock() { return FPlatformTime::Seconds(); }
static FString ModeName(EHistory Mode)
{
    if (Mode==EHistory::Custom) return TEXT("Custom");
    return Mode == EHistory::Full ? TEXT("Full") : Mode == EHistory::Lite ? TEXT("Lite") : TEXT("Manual");
}

FObservation FRecorder::Make(FName Track, FName Kind, FName Source) const
{
    FObservation Row;
    Row.Time = Clock();
    Row.Tick = Tick;
    Row.Sim = World.IsValid() ? World->GetTimeSeconds() : 0;
    Row.Track = Track;
    Row.Kind = Kind;
    Row.Source = Source;
    return Row;
}

void FRecorder::Drop(FName Track, int32 Count, FName Reason, ECaptureView View)
{
    if (Count<=0 || !Current || !Retains(Track)) return;
    const double At=SaveCutoff ? SaveCutoff : Clock();
    if (FullProbes && View!=ECaptureView::Rolling)
    {
        if (!Current->ManualLoss) Current->ManualLoss=MakeUnique<FTrackLosses>();
        Current->ManualLoss->Record(Track,Reason,At,Count);
    }
    if (View==ECaptureView::Manual) return;
    Drops+=Count;
    LastLoss=At;
    Current->Record(Track,Reason,At,Count);
}

int32 FRecorder::Add(FObservation E)
{
    if (!Current || !Enabled()) return INDEX_NONE;
    if (Mode==EHistory::Custom && E.Track==TEXT("adapters") && E.Kind==TEXT("probe") && !Detailed(E.Track)) return INDEX_NONE;
    if (E.Kind==TEXT("name_conflict") && (E.Track==TEXT("actions") || E.Track==TEXT("peer_input")))
    {
        if (Retains(E.Track))
        {
            (E.Track==TEXT("actions") ? Current->ActionsConflict : Current->PeerConflict).Observe(E.Action,E.Time);
            LastConflictName=E.Action;
            LastActionConflict=E.Time;
        }
        return INDEX_NONE;
    }
    // Bridge consumes callbacks independently of recorder eligibility or pressure.
    if (OnEvidence && (E.Track==TEXT("contacts") || E.Track==TEXT("anim") || E.Track==TEXT("fx")))
    {
        if (!E.Seq) E.Seq=++Sequence;
        OnEvidence(E);
    }
    return StoreObservation(MoveTemp(E));
}

int32 FRecorder::StoreObservation(FObservation E)
{
    if (!Retains(E.Track)) return INDEX_NONE;
    // Reserve capacity for markers and diagnostics even in a debris storm.
    const bool Critical = E.Track == TEXT("markers") || E.Track == TEXT("diagnostics");
    // A detailed row counts its real size, nested objects included.
    const int64 Extra=FChunk::DetailCost(E.Detail)+E.ReplicaGuid.GetAllocatedSize();
    if (Current->Rows.Num() >= (Critical ? 4096 : 3968) || Current->Bytes + Extra > (Critical ? 2*MiB : DetailBudget))
    {
        Drop(E.Track,1,Current->Rows.Num()>=(Critical ? 4096 : 3968) ? TEXT("block_rows") : TEXT("block_bytes"),E.View);
        return INDEX_NONE;
    }
    Current->Bytes += int32(Extra);
    if (!E.Seq) E.Seq = ++Sequence;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (Manual && Manual->ProbeSeals && E.View!=ECaptureView::Rolling)
    {
        SealProbe::Admission(E.Seq);
        if (ProbeErrors && E.Track==TEXT("diagnostics") &&
            (E.Kind==TEXT("blueprint") || E.Kind==TEXT("ensure") || E.Kind==TEXT("error")))
            ProbeUrgent=true;
    }
    if (KillTrial::On())
        KillTrial::Note(FString::Printf(TEXT("row %lld %d %s"),E.Seq,int32(E.View),*E.Track.ToString().ToLower()));
#endif
    return Current->Rows.Add(MoveTemp(E));
}

void FRecorder::Signal(FName Name, FName Source, FName Action, int64 FrameNumber, int64 Seq)
{
    if (!Enabled()) return;
    Tick = FrameNumber;
    auto E = Make(Source == TEXT("tick_end") ? TEXT("motion") : TEXT("input"), Name, Source);
    E.Action = Action;
    E.Seq = Seq;
    Add(MoveTemp(E));
}

// The window's time is the only limit here. Memory is limited where a block is admitted.
void FRecorder::Evict(double Now)
{
    while (History.Num() && History[0]->End < Now - HistorySeconds)
    {
        Begin = FMath::Max(Begin,History[0]->End);
        History.RemoveAt(0,1,EAllowShrinking::No);
    }
}

// Lowers the charge of blocks which the writer has packed. Only the game thread lends and takes back credit.
void FRecorder::Settle()
{
    for (int32 I=Packing.Num()-1; I>=0; --I)
        if (const int64 Bytes=Packing[I]->Settled.load())
        {
            Packing[I]->Charge.Shrink(Bytes);
            Packing.RemoveAtSwap(I,1,EAllowShrinking::No);
        }
}

void FRecorder::Seal(double Now,double CutClock)
{
    const double Started=Clock();
    Settle();
    bSealRejected = false;
    // What a block which gives way loses, for the next block to report.
    struct FGap { int32 Count=0; double From=DBL_MAX; };
    TMap<FName,FGap> Carried;
    if (Network && World.IsValid() && World->GetNetMode()!=NM_Standalone)
        if (auto Net=Network()) LastNetwork=Net;
    bool Submitted=false;
    if (Current && (Current->Rows.Num() || Current->Lost.Num() || Current->ManualLoss ||
                    Current->ActionsConflict.Count || Current->PeerConflict.Count))
    {
        Current->End = Now;
        if (FullProbes && Current->Lost.Num() && !Current->ManualLoss) Current->ManualLoss=MakeUnique<FTrackLosses>();
        Current->DropsThrough=Drops;
        Current->Charge.Pool = Writer.Budget;
        // Finish the loss records while the block is still this thread's.
        Current->CompactLedger();
        if (Current->ManualLoss) Current->ManualLoss->CompactLedger();
        const int64 Resident=Current->RawBound();
        const int64 IndexBytes=Mode==EHistory::Off ? 0 : Current->IndexCost();
        while (!Current->Charge.Grow(Resident+IndexBytes))
        {
            // A block which a pending save or the writer still holds would free nothing, so the new one gives way.
            if (History.IsEmpty() || !History[0].IsUnique())
            {
                // A manual recording keeps what it already wrote. A save which is taking its tail has its
                // marker, so it ends the tail at the last block which fit.
                bSealRejected = true;
                if (Manual) Writer.FailCapacity(Manual);
                for (const auto& C : Saving) C->TailEnd = FMath::Min(C->TailEnd,Current->Start);
                auto Lose=[&](FName Track,int32 Count) {
                    auto& Gap=Carried.FindOrAdd(Track);
                    Gap.Count+=Count;
                    // A loss carried into this block began before it.
                    const FLossWindow* Earlier=Current->LossWindows.Find(Track);
                    Gap.From=FMath::Min(Gap.From,Earlier ? FMath::Min(Earlier->First,Current->Start) : Current->Start);
                };
                for (const auto& Pair:Current->Lost) Lose(Pair.Key,Pair.Value);
                // Rows which only a manual recording has are no loss of history.
                for (const auto& Row:Current->Rows)
                    if (Row.View!=ECaptureView::Manual) { Lose(Row.Track,1); ++Drops; }
                LastLoss = Now;
                if (History.IsEmpty()) { Begin = Now; Carried.Reset(); }
                RefuseSave(TEXT("Capture budget full. Wait for pending saves."));
                break;
            }
            Begin = FMath::Max(Begin,History[0]->End);
            PressureFloor=Begin;
            Pressure=Pending ? TEXT("Pending saves") : TEXT("Memory cap");
            History.RemoveAt(0,1,EAllowShrinking::No);
        }
        if (!bSealRejected)
        {
            if (Mode != EHistory::Off)
            {
                // Split the already admitted charge without releasing its reservation.
                Current->IndexCredit=MakeShared<FCaptureCharge>();
                Current->IndexCredit->Pool=Writer.Budget;
                Current->Charge.Bytes-=IndexBytes;
                Current->IndexCredit->Bytes=IndexBytes;
            }
            if (Manual) Writer.Write(Manual, Current, Now);
            for (const auto& C : Saving) Writer.Write(C, Current, FMath::Min3(Now,C->Mark+C->Tail,C->TailEnd));
            if (Mode != EHistory::Off)
            {
                if (Copies()) { ProtectSeal(Now,false); Submitted=true; }
                // From here the rows belong to the writer's pipe.
                History.Add(Current);
                Packing.Add(Current);
                Writer.Pack(Current);
            }
        }
    }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    ProbeUrgent=false;
#endif
    if (Copies() && !Submitted && Current)
    {
        Current->End=Now;
        ProtectSeal(Now,bSealRejected);
    }
    ++ReportBlock; // Never extend a row after its chunk is sealed.
    Probes.TravelRows=0;
    if (FullProbes) FullProbes->TravelRows=0;
    RecentContacts.Reset();
    LastSample = 0;
    Current.Reset();
    if (Enabled())
    {
        Current = MakeShared<FChunk>();
        Current->Possession=Possession;
        Current->NoBody=!CapturedBody.IsValid();
        Current->Generic=CapturedBody.IsValid() && !Player.IsValid();
        Current->Rows.Reserve(Mode==EHistory::Custom && !Detailed(TEXT("motion")) && !TickReports ? 32 : 512);
        Current->Start = Now;
        for (const auto& Pair:Carried)
            Current->RecordSpan(Pair.Key,TEXT("recording_limit"),Pair.Value.From,Now,Pair.Value.Count);
        for (const auto& Action:Held)
            if (!Action.Value.IsNearlyZero()) Current->Held.Add(Action.Key,Action.Value);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (ProbeHeld) Current->Held.Add(TEXT("IA_Trial"),FVector::ForwardVector);
#endif
        Current->Keys = Probes.Held;
        for (const auto& Axis:Probes.Previous)
            if (Axis.Value!=0) Current->Pad.Add(Axis.Key,Axis.Value);
    }
    Evict(CutClock ? CutClock : Now);
    // Keep room for one more seal without discarding pinned saves. A block which something else still
    // holds would free nothing yet.
    while (!CutClock && !Pending && History.Num() && History[0].IsUnique() &&
        Writer.Budget->Used.load()>FCaptureBudget::Limit-4*MiB)
    {
        PressureFloor=Begin=FMath::Max(Begin,History[0]->End);
        Pressure=TEXT("Memory cap");
        History.RemoveAt(0,1,EAllowShrinking::No);
    }
    SealUs+=(Clock()-Started)*1e6;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (Manual && Manual->ProbeSeals)
        SealProbe::Game(FString::Printf(TEXT("seal %d %.9f %.3f %lld %lld"),++ProbeSeal,Now,
            (Clock()-Started)*1e6,Writer.Queued(),Writer.Budget->Used.load()));
    if (KillTrial::On()) KillTrial::Note(FString::Printf(TEXT("cut %.6f"),Now));
#endif
}

void FRecorder::Clear()
{
    // Forgetting RAM (including late shutdown) is not proof of a clean exit.
    if (Ring) Abandon(MoveTemp(Ring));
    Current.Reset();
    History.Reset();
    Packing.Reset();
    TagSamples.Reset();
    ReportSeats.Reset();
    Held.Reset();
    RecentContacts.Reset();
    Blocker.Reset();
    PressureFloor=0; Pressure.Reset(); LastNetwork.Reset(); CachedSamples=-1;
    Begin = Ended = LastSample = LastBind = 0;
    LastActionConflict=0;
    Peak = Samples = Drops = LastLoss = 0;
    SealUs = 0;
}

void FRecorder::Hooks(bool Enable)
{
    if (bHooks == Enable) return;
    if (!UObjectInitialized())
    {
        if (!Enable) DetachDiagnostics();
        return;
    }
    bHooks = Enable;
    DiagnosticsEnabled=Enable && Retains(TEXT("diagnostics"));
    if (Enable)
    {
        Listener.Reset(NewObject<UCaptureListener>());
        Listener->Owner = this;
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        LastEnsureCount=FDebug::GetNumEnsureFailures();
#else
        FCoreDelegates::OnEnsureFailed.AddRaw(this, &FRecorder::Ensure);
#endif
        FBlueprintCoreDelegates::OnScriptException.AddRaw(this, &FRecorder::Script);
        GLog->AddOutputDevice(this);
    }
    else
    {
        DetachDiagnostics();
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        CountEnsures();
#endif
        if (World.IsValid()) FlushProbes(TEXT("end"));
        Unbind();
        if (IsValid(Listener.Get())) Listener->Owner=nullptr;
        Listener.Reset();
        Drain();
    }
}

void FRecorder::DetachDiagnostics()
{
    bHooks=false;
    DiagnosticsEnabled=false;
    if (GLog) GLog->RemoveOutputDevice(this);
    FBlueprintCoreDelegates::OnScriptException.RemoveAll(this);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 8, 0)
    FCoreDelegates::OnEnsureFailed.RemoveAll(this);
#endif
}

void FRecorder::Enter(UWorld* W, const FString& Id, ACharacter* Pawn, int64 FrameNumber)
{
    EnterBody(W,Id,Pawn,FrameNumber,false);
}

void FRecorder::EnterBody(UWorld* W,const FString& Id,APawn* Body,int64 FrameNumber,bool Changed)
{
    if (W != World.Get() || World.IsStale())
    {
        Leave();
        if (!W) return;
        // Travel. The seconds before it stay protected until they are older than the window.
        if (Ring && Play && Ring->Play==Play && !PlayOver) CloseRing();
        Clear();
        World = W;
        Generation = Id;
        Possession=0;
        Map = W->GetMapName();
        bPaused = false;
    }
    Tick = FrameNumber;
    if (!W || !Enabled()) return;
    if (!Current)
    {
        Writer.BeginSession();
        Begin = Clock();
        Seal(Begin);
        Hooks(true);
        Mark(TEXT("begin"));
    }
    auto* Walker=Cast<ACharacter>(Body);
    if (Walker && !Walker->GetCharacterMovement()) Walker=nullptr;
    if ((!Possession && W->GetNetMode()==NM_Standalone) || CapturedBody.Get()!=Body ||
        CapturedBody.IsStale() || Player.Get()!=Walker || Player.IsStale())
    {
        FlushProbes(TEXT("possession"));
        Seal(Clock());
        Bind(Walker);
        CapturedBody=Body;
        Current->Possession=++Possession;
        Current->NoBody=!Body;
        Current->Generic=Body && !Walker;
        Current->Held.Reset();
        Current->Keys.Reset();
        Current->Pad.Reset();
        if (!Body) Add(Make(TEXT("motion"),TEXT("unpossessed"),TEXT("possession")));
    }
    else if (Changed && Possession)
    {
        Held.Reset();
        Probes.Held.Reset();
        Probes.Previous.Reset();
        Probes.Axes.Reset();
        if (FullProbes) FullProbes->Axes.Reset();
        if (bKeys) Add(Make(TEXT("keys"),TEXT("reset"),TEXT("mapping")));
        Add(Make(TEXT("actions"),TEXT("reset"),TEXT("mapping")));
    }
    if (!Body && Possession) InputFocus(PrivateInput());
}

// A note only. Keys stay held, and ObserveActions ends the actions which are gone.
void FRecorder::Remapped()
{
    if (Possession) Add(Make(TEXT("actions"),TEXT("mapping_changed"),TEXT("mapping")));
}

void FRecorder::Leave()
{
    if (!UObjectInitialized() || (!World.IsValid() && !World.IsStale())) return;
    Hooks(false);
    if (Current)
    {
        Mark(TEXT("world_end"));
        Ended = Clock();
        Close(Ended);
        if (Mode == EHistory::Off) Clear();
    }
    World.Reset();
}

bool FRecorder::Retains(FName Track) const
{
    if (!Enabled()) return false;
    if (Mode!=EHistory::Custom || Track==TEXT("markers") || Track==TEXT("keys")) return true;
    const FString* Choice=Profile.Values.Find(Track);
    if (!Choice || *Choice==TEXT("off")) return false;
    if (Track==TEXT("visuals") && World.IsValid() && World->GetNetMode()!=NM_Standalone) return false;
    return true;
}

bool FRecorder::Detailed(FName Track) const
{
    if (Mode!=EHistory::Custom) return FullCapture();
    const auto* V=Profile.Values.Find(Track);
    return V && (*V==TEXT("detailed") || *V==TEXT("follow") || *V==TEXT("samples") ||
        *V==TEXT("tick") || *V==TEXT("overlaps") || (Track==TEXT("visuals") && *V==TEXT("on")));
}

void FRecorder::ApplyProfile(const FHistoryProfile& New)
{
    if (Locked() || !New.Valid() ||
        (Mode==EHistory::Custom && Profile.Values.OrderIndependentCompareEqual(New.Values))) return;
    if (Mode==EHistory::Custom) SetMode(EHistory::Off);
    Profile=New;
    SetMode(EHistory::Custom);
}

void FRecorder::SetMode(EHistory New)
{
    if (Locked() || New == Mode) return;
    ReportActive=false;
    if (Current && World.IsValid())
    {
        Hooks(false);
        Close(Clock());
    }
    ResetProtection();
    Clear();
    Mode = New;
    ++InputEpoch;
    ++CaptureEpoch;
    DiagnosticsEnabled=false;
    ResetReportSession();
}

void FRecorder::ResetProtection()
{
    // What a map change closed was made under the same choices.
    for (auto& Old:Retiring)
        if (!Old->Revoked.exchange(true)) Writer.Expire(Old);
    if (!Ring) return;
    Ring->Revoked=true;
    Writer.Expire(Ring);
    CloseRing();
}

void FRecorder::CloseRing()
{
    Ring->ClosedAt=Ended ? Ended : Clock();
    Ring->Retry=Ring->ClosedAt+2;
    Retiring.Add(MoveTemp(Ring));
}

// Leaves the files as an interrupted recording.
void FRecorder::Abandon(TSharedPtr<Recent::FRing> Old)
{
    Old->Stopped=true;
    Writer.Expire(MoveTemp(Old));
}

bool FRecorder::Critical() const
{
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (ProbeCritical) return true;
#endif
    return GIsCriticalError;
}

bool FRecorder::CanProtect() const
{
    return Mode!=EHistory::Off && HistorySeconds>=Recent::MinSeconds;
}

bool FRecorder::SetProtection(bool Enable)
{
    if (Enable==ProtectHistory) return true;
    if (Enable)
    {
        if (!CanProtect()) return false;
        // Close the block from before this choice first. Nothing of it may reach the disk.
        if (Current && InPlay())
        {
            Drain();
            FlushProbes(TEXT("boundary"));
        }
        if (Current && !Ended) Seal(Clock());
        ProtectHistory=true;
        return true;
    }
    ProtectHistory=false;
    ResetProtection();
    return true;
}

// Facts from the editor. EndPIE alone also follows a start which was cancelled, and a crash while Play ends never
// reaches the last event.
void FRecorder::ReportPlay(EPlayEvent Event)
{
    if (Event==EPlayEvent::Starting)
    {
        ++Play;
        PlayEnding=PlayOver=false;
        return;
    }
    if (Event==EPlayEvent::Ending)
    {
        PlayEnding=Play!=0;
        return;
    }
    if (!PlayEnding) return;
    PlayEnding=false;
    PlayOver=true;
    if (Ring && Ring->Play==Play) CloseRing();
    for (auto& Old:Retiring) Old->Ended|=Old->Play==Play;
}

// Decides what becomes of history which is no longer written. The writer only carries it out.
void FRecorder::TickClosing(double Now)
{
    for (int32 I=Retiring.Num()-1; I>=0; --I)
    {
        auto& Old=*Retiring[I];
        if (Old.Gone)
        {
            Retiring.RemoveAt(I);
            continue;
        }
        if (!Old.Revoked)
        {
            const bool Same=Old.Play==Play && !PlayOver;
            if (Critical() || (!Old.Ended && !Same))
            {
                Abandon(Retiring[I]);
                Retiring.RemoveAt(I);
                continue;
            }
            if (Old.Ended)
            {
                if (!Old.Asked) Writer.Settle(Retiring[I]);
                Old.Asked=true;
                // Asked once more here, after its last work has run and just before the deletion is ordered.
                if (!Old.Settled) continue;
                Old.Revoked=true;
                Old.Retry=Now;
            }
            else if (Now-Old.ClosedAt>=Old.Window)
            {
                Old.Revoked=true;
                Old.Retry=Now;
            }
            else if (Now>=Old.Retry)
            {
                Old.Retry=Now+2;
                Writer.Protect(Retiring[I],nullptr,Now,Old.Window,false);
            }
        }
        if (Old.Revoked && Now>=Old.Retry)
        {
            Old.Retry=Now+2;
            ++Old.Tries;
            Writer.Expire(Retiring[I]);
        }
    }
}

// Closing the editor is no proof by itself. Only history whose Play has ended, or which was turned off, goes.
void FRecorder::FinishClosing()
{
    if (Ring) Abandon(MoveTemp(Ring));
    if (Retiring.IsEmpty()) return;
    Writer.Flush();
    for (auto& Old:Retiring)
    {
        if (!Old->Revoked)
        {
            if (Old->Ended && !Critical()) Old->Revoked=true;
            else Old->Stopped=true;
        }
        Writer.Expire(Old);
    }
    Writer.Flush();
    for (auto& Old:Retiring)
    {
        if (Old->Stopped || Old->Gone) continue;
        FPlatformProcess::Sleep(.05f);
        Writer.Expire(Old);
        Writer.Flush();
        if (!Old->Gone)
            UE_LOG(LogTemp,Warning,TEXT("PawnWire: recent history %s could not be deleted. Discard it under interrupted recordings."),
                *Old->Identity->Id);
    }
    Retiring.Reset();
}

#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
FString FRecorder::TrialCopy() const { return Ring && Ring->Through>0 ? Ring->Identity->Root : FString(); }

// One frame of the cost trial. BlockTrial.inl names the columns.
FString FRecorder::TrialSafety() const
{
    if (!Ring) return TEXT(",0,0,0,0,0,0,0,0,0,0,0,0,0");
    return FString::Printf(TEXT(",%d,%lld,%lld,%lld,%lld,%lld,%d,%d,%d,%.3f,%.3f,%lld,%d"),Writer.HistoryJobs,
        Journal::Micros(Clock()-Ring->Identity->Start),Ring->Through.load(),Writer.Queued(),Drops,Ring->Rejected.load(),
        Ring->Made.load(),Ring->Retired.load(),Ring->Conflicts.load(),Ring->WriteMs.load(),Ring->RetireMs.load(),
        Ring->Stored.load(),int32(Ring->Failed));
}
#endif

FString FRecorder::ProtectionNote() const
{
    if (!CanProtect())
        return Mode==EHistory::Off ? TEXT("Needs Lite, Full or Custom history.") : TEXT("Needs at least 3 s of history.");
    return FString(TEXT("Up to 30 s and 32 MiB, unencrypted. Deleted when Play ends normally or you turn this off. "))+
        (bKeys ? TEXT("Includes physical keys.") : TEXT("Turning Keys on adds physical keys to it."));
}

// Seconds since the end of what the copy holds.
double FRecorder::DiskAge() const
{
    return FMath::Max(0.,(Ended ? Ended : Clock())-Ring->Identity->Start-Ring->Through.load()/1e6);
}

FString FRecorder::ProtectionStatus() const
{
    FString Result;
    if (Copies())
    {
        if (HistorySeconds<Recent::MinSeconds) Result=TEXT("Disk history needs at least 3 s");
        else if (!Ring) Result=PlayOver ? TEXT("Play has ended, no new disk history") : TEXT("Disk history waiting");
        else if (Ring->Failed || Ring->CleanupPending) Result=TEXT("Disk history paused. Check storage and interrupted recordings.");
        else
        {
            Result=FString::Printf(TEXT("Disk %.1f s"),Ring->Span.load()/1e6);
            if (Ring->Through) Result+=FString::Printf(TEXT(", last checkpoint %.1f s ago"),DiskAge());
            if (Ring->Requested>Ring->Acknowledged.load()) Result+=TEXT(" (expiry pending)");
            if (Ring->Through<Ring->Clock.load() || Ring->Skipped) Result+=TEXT(" (behind or skipped)");
        }
    }
    for (const auto& Old:Retiring)
        if (Old->Revoked && !Old->Gone && Old->Tries>1)
        {
            if (!Result.IsEmpty()) Result+=TEXT(" | ");
            Result+=TEXT("An earlier disk copy could not be deleted yet. Trying again. ");
            Result+=Old->Marked ? TEXT("It can no longer be recovered.") : TEXT("Until then it could still be recovered.");
            break;
        }
    return Result;
}

void FRecorder::ProtectSeal(double Now,bool Skip)
{
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (ProbeHold) return;
#endif
    if (Mode==EHistory::Off || HistorySeconds<Recent::MinSeconds || !Current || Now<Current->Start) return;
    if (!Ring)
    {
        // The world may be left only after its Play has ended.
        if (Skip || PlayOver || Current->Rows.IsEmpty()) return;
        Ring=MakeShared<Recent::FRing>();
        Ring->Play=Play;
        Ring->Identity=SnapshotClip(Current->Start);
    }
    Writer.Protect(Ring,Current,Now,HistorySeconds,Skip);
}

TSharedPtr<FClip> FRecorder::NewClip(double Start)
{
    auto C=SnapshotClip(Start);
    LastId=C->Id;
    ++Pending;
    return C;
}

TSharedPtr<FClip> FRecorder::SnapshotClip(double Start)
{
    auto C = MakeShared<FClip>();
    C->Metadata.Pool = Writer.Budget;
    C->Id = Token().Left(16).ToLower();
    C->Root = FClipWriter::Directory() / C->Id;
    C->Project = FApp::GetProjectName();
    C->CapturedUtc=FDateTime::UtcNow().ToIso8601();
    C->PluginVersion = IPluginManager::Get().FindPlugin(TEXT("PawnWire"))->GetDescriptor().VersionName;
    C->Build = FApp::GetBuildVersion();
    C->Revision = TEXT("unknown");
    C->Mode = ModeName(Mode);
    C->Detail = C->Mode;
    C->bKeys = bKeys;
    C->bEveryTickRequested = TickReports;
    C->Map = Map;
    C->World = Generation;
    if(Network) C->Network=Network();
    if (!C->Network && Ended) C->Network=LastNetwork;
    if (C->Network)
    {
        FData Copy=MakeShared<FJsonObject>();
        FJsonObject::Duplicate(C->Network,Copy);
        C->Network=MoveTemp(Copy);
    }
    if (Mode==EHistory::Custom)
    {
        // Keep multiplayer identity without retaining disabled peer settings.
        if (C->Network && !Retains(TEXT("peers"))) C->Network=MakeShared<FJsonObject>();
        C->Policy=MakeShared<FJsonObject>();
        for (const auto& O:HistoryOptions)
        {
            FString Value=Profile.Values.FindChecked(O.Track);
            const FName Track(O.Track);
            if (Value!=TEXT("off") && (C->Network ? Track==TEXT("visuals") :
                (Track==TEXT("peers") || Track==TEXT("peer_input")))) Value=TEXT("unavailable");
            C->Policy->SetStringField(O.Track,Value);
        }
        C->Policy->SetStringField(TEXT("markers"),TEXT("on"));
        C->Policy->SetStringField(TEXT("keys"),bKeys ? TEXT("on") : TEXT("off"));
    }
    C->Start = Start;
    C->InitialLoss = Drops;
    return C;
}

void FRecorder::Complete(TSharedPtr<FClip> C, double End)
{
    TArray<double> Times;
    Times.Append(Cost, int32(FMath::Min<int64>(Samples,256)));
    Times.Sort();
    const double P95 = Times.Num() ? Times[(Times.Num()-1)*95/100] : 0;
    Writer.Finish(C, End, C->Mark ? Drops : Drops-C->InitialLoss, P95, Peak);
}

void FRecorder::Close(double Now)
{
    Seal(Now);
    if (Manual) { Complete(Manual,Now); StopFullView(); Manual.Reset(); }
    for (auto& C : Saving) Complete(C,FMath::Min3(Now,C->Mark+C->Tail,C->TailEnd));
    Saving.Reset();
}

int64 FRecorder::Mark(FName Name)
{
    return Add(Make(TEXT("markers"), Name, TEXT("recorder"))) == INDEX_NONE ? 0 : Sequence;
}

bool FRecorder::Bookmark()
{
    if (!Current || !InPlay()) return false;
    const int64 Marker = Mark(TEXT("bookmark"));
    if (!Marker) return false;
    Snapshot(Blocker.Get(), TEXT("bookmark"), Marker);
    return true;
}

void FRecorder::Toggle()
{
    if (!InPlay()) return;
    if (Manual)
    {
        if (FullProbes) FullProbes->Flush(*this,TEXT("record_stop"));
        else Probes.Flush(*this,TEXT("record_stop"));
        Manual->Press = Clock();
        Manual->MarkerSeq = Mark(TEXT("stop"));
        Snapshot(Blocker.Get(), TEXT("stop"),Manual->MarkerSeq);
        Snapshot(Player.Get(), TEXT("stop"),Manual->MarkerSeq);
        if (Mode == EHistory::Off) Hooks(false);
        else Drain();
        const double Now = Clock();
        Seal(Now);
        Complete(Manual,Now);
        StopFullView();
        Manual.Reset();
        if (Mode == EHistory::Off) Clear();
    }
    else if (Pending < 4)
    {
        if (Current)
        {
            if (Mode!=EHistory::Lite) Probes.Flush(*this,TEXT("boundary"));
            Seal(Clock());
        }
        Manual = NewClip(Clock());
        Manual->Mode = TEXT("Manual");
        Manual->Detail = Mode==EHistory::Custom ? TEXT("Custom") : TEXT("Full");
        ++CaptureEpoch;
        TagSamples.Reset();
        ReportSeats.Reset();
        // Lite keeps its own continuous intervals. Its manual observer starts fresh.
        if (Mode!=EHistory::Lite) for (auto& T:Probes.Travel) T.Time=-1;
        if (!Current)
        {
            Writer.BeginSession();
            Begin = Manual->Start;
            Seal(Begin);
            Hooks(true);
        }
        if (Mode==EHistory::Lite) StartFullView();
        else { Probes.Baseline=0; Probes.Visuals.Reset(); }
        Mark(TEXT("record"));
    }
}

// The writer cannot go on with the manual recording. End it as Stop does, without the stop marker.
void FRecorder::EndManual()
{
    Complete(Manual,Clock());
    StopFullView();
    Manual.Reset();
    if (Mode == EHistory::Off) { Hooks(false); Clear(); }
}

void FRecorder::RefuseSave(const FString& Reason)
{
    Refusals=Refusal==Reason ? Refusals+1 : 1;
    Refusal=Reason;
    Failure=Message=Refusals==1 ? Reason : FString::Printf(TEXT("%s (%d)"),*Reason,Refusals);
    ++AlertRevision;
}

void FRecorder::Warn(const FString& Warning)
{
    Refusal.Reset();
    Refusals=0;
    if (Alerts.Num()==8)
    {
        Alerts.RemoveAt(0,1,EAllowShrinking::No);
        ++OlderAlerts;
    }
    Alerts.Add(Warning);
    Failure=Message=Warning;
    ++AlertRevision;
}

void FRecorder::DismissWarning()
{
    if (Refusals) { Refusal.Reset(); Refusals=0; }
    else if (!Alerts.IsEmpty()) Alerts.Pop(EAllowShrinking::No);
    Failure=Alerts.IsEmpty() ? FString() : Alerts.Last();
    if (Alerts.IsEmpty()) OlderAlerts=0;
}

void FRecorder::Save()
{
    PW_SPAN(SavePrep);
    PW_RECORDER_MEMORY();
    if (!CanSave())
    {
        if (Pending>=4) RefuseSave(TEXT("Four saves pending. Wait for a receipt before saving again."));
        return;
    }
    Settle();
    if (Pending)
    {
        int64 Need=4*MiB;
        for (const auto& B:History)
            if (B->IndexCredit && !B->IndexCredit.IsUnique()) Need+=B->IndexCredit->Bytes;
        if (Need>FCaptureBudget::Limit-Writer.Budget->Used.load())
        {
            RefuseSave(TEXT("Capture budget busy. Wait for pending saves."));
            return;
        }
    }
    const double Press = Ended ? Ended : Clock();
    int64 Marker = 0;
    if (InPlay())
    {
        // A rejected save snapshot belongs to the same window as its marker.
        TGuardValue<double> Cutoff(SaveCutoff,Press);
        Drain();
        const int32 First=Current->Rows.Num();
        FlushProbes(TEXT("save"));
        Marker = Mark(TEXT("save"));
        if (!Marker)
        {
            RefuseSave(TEXT("Clip not saved. Marker capacity exhausted."));
            return;
        }
        Snapshot(Blocker.Get(),TEXT("save"),Marker);
        Snapshot(Player.Get(),TEXT("save"),Marker);
        for (int32 I=First; I<Current->Rows.Num(); ++I) Current->Rows[I].Time=Press;
    }
    const double Now = Ended ? Ended : Clock();
    Seal(Now,Press);
    if (bSealRejected || History.IsEmpty()) { LastId.Reset(); return; }
    auto C = NewClip(FMath::Max(Begin,Press-HistorySeconds));
    C->RequestedSeconds=HistorySeconds;
    C->HistoryReason=Reason();
    C->Press = Press;
    C->bAfterPlay = !InPlay();
    C->MarkerSeq = Marker;
    C->Mark = Press;
    C->Tail = bTail && !Ended ? 3 : 0;
    if (!Writer.WriteHistory(C,History,FMath::Min(Now,Press+C->Tail)))
    {
        --Pending;
        LastId.Reset();
        RefuseSave(TEXT("Clip not saved. Capture budget busy. Wait for pending saves."));
        return;
    }
    if (C->Tail) Saving.Add(C);
    else Complete(C,Press);
}

void FRecorder::SetSeconds(int32 Value)
{
    if (Locked() || Value<1 || Value>600 || Value==HistorySeconds) return;
    const double Now=Ended ? Ended : Clock();
    if (Begin) Begin=FMath::Max(Begin,Now-FMath::Min(HistorySeconds,Value));
    if (Copies() && HistorySeconds<Recent::MinSeconds && Value>=Recent::MinSeconds && Current && InPlay()) Seal(Now);
    if (Value<Recent::MinSeconds) ResetProtection();
    else
    {
        if (Ring) Writer.Protect(Ring,nullptr,Now,FMath::Min(HistorySeconds,Value),false);
        for (auto& Old:Retiring)
            if (!Old->Revoked) Writer.Protect(Old,nullptr,Clock(),FMath::Min<int32>(Old->Window,Value),false);
    }
    HistorySeconds=Value;
    if (Begin) Evict(Now);
}

double FRecorder::Kept() const
{
    return Begin ? FMath::Clamp((Ended ? Ended : Clock())-Begin,0.,double(HistorySeconds)) : 0;
}

FString FRecorder::Reason() const
{
    if (!Begin) return TEXT("Waiting for Play");
    if (Kept()>=HistorySeconds) return {};
    if (PressureFloor && PressureFloor>=Begin) return Pressure;
    return Ended ? TEXT("Play ended") : TEXT("Filling");
}

// AtMost is set when the window's start divides a slot of added-up losses, which then counts whole.
int64 FRecorder::WindowDrops(bool* AtMost) const
{
    const double Start=FMath::Max(Begin,(Ended ? Ended : Clock())-HistorySeconds);
    int64 Count=0;
    auto AddBlock=[&](const FChunk& B){
        if (B.Start>=Start && !B.Lost.IsEmpty())
        {
            for (const auto& Pair:B.Lost) Count+=Pair.Value;
            return;
        }
        B.VisitLosses(Start,DBL_MAX,[&](FName,int32 N,FName,double,double,bool Bound){
            Count+=N;
            if (Bound && AtMost) *AtMost=true;
        });
    };
    // Only the oldest surviving seal and the open block can straddle the cut.
    int32 Low=0, High=History.Num();
    while (Low<High)
    {
        const int32 Mid=Low+(High-Low)/2;
        if (History[Mid]->End<Start) Low=Mid+1;
        else High=Mid;
    }
    if (Low<History.Num())
    {
        Count=History.Last()->DropsThrough-History[Low]->DropsThrough;
        AddBlock(*History[Low]);
    }
    if (Current) AddBlock(*Current);
    return Count;
}

FString FRecorder::Statistics(bool Detailed,FString* CompactLine) const
{
    const int32 N=int32(FMath::Min<int64>(Samples,256));
    double Total=0;
    for (int32 I=0;I<N;++I) Total+=Cost[I];
    FString Result=FString::Printf(TEXT("Budget %.1f / 64 MiB | Sampling "),BudgetMiB());
    const FString Mean=N ? FString::Printf(TEXT("%.3f ms"),Total/N/1000) : FString(TEXT("--"));
    Result+=Mean;
    if (CompactLine) *CompactLine=FString::Printf(TEXT("%d/%ds  %.1f MiB  %s"),
        int32(Kept()),Seconds(),BudgetMiB(),*Mean);
    if (CompactLine && Copies() && HistorySeconds>=Recent::MinSeconds && (Ring || !PlayOver))
    {
        if (!Ring) *CompactLine+=TEXT("  Disk waiting");
        else if (Ring->Failed || Ring->CleanupPending) *CompactLine+=TEXT("  Disk paused");
        else if (Ring->Through<=0) *CompactLine+=TEXT("  Disk waiting");
        else *CompactLine+=FString::Printf(TEXT("  Disk %ds, %.1fs ago"),int32(Ring->Span.load()/1000000),DiskAge());
    }
    if (Detailed)
    {
        if (N)
        {
            if (CachedSamples!=Samples)
            {
                TArray<double> Times;
                Times.Append(Cost,N);
                Times.Sort();
                CachedP95=Times[(N-1)*95/100]/1000;
                CachedSamples=Samples;
            }
            Result+=FString::Printf(TEXT(" | p95 %.3f ms (%d samples)"),CachedP95,N);
        }
        Result+=TEXT("\nIncludes 20 MiB reserved. ");
        if (!Copies()) Result+=TEXT("History in RAM only. No crash recovery.");
        else if (Ring && (Ring->Failed || Ring->CleanupPending)) Result+=TEXT("The disk copy is paused. Do not rely on it for crash recovery.");
        else if (Ring && Ring->Through>0) Result+=TEXT("Recent history is also kept on disk for crash recovery.");
        else Result+=TEXT("No current disk copy yet. History in RAM only.");
        const int64 Bytes=Writer.StorageBytes();
        Result+=Bytes<0 ? FString(TEXT("\nClip storage unchecked / 2 GiB")) :
            FString::Printf(TEXT("\nClip storage at last save %.1f MiB / 2 GiB"),double(Bytes)/MiB);
        Result+=TEXT(" | Last saved  ");
        Result+=LastSuccess.IsEmpty() ? TEXT("None this session") : LastSuccess;
        if (!Failure.IsEmpty()) Result+=TEXT("\n")+Failure;
    }
    return Result;
}

FString FRecorder::Summary(int64 Lost,bool AtMost) const
{
    if (!Enabled()) return Pending ? TEXT("Off | saving") : TEXT("Off");
    FString Result=Manual ? FString::Printf(TEXT("REC %.1fs | "),Clock()-Manual->Start) : FString();
    if (Mode!=EHistory::Off)
        Result+=FString::Printf(TEXT("%s %.1f / %d s kept  %s"),*ModeName(Mode),Kept(),HistorySeconds,*Reason());
    if (const FString Disk=ProtectionStatus(); !Disk.IsEmpty()) Result+=TEXT(" | ")+Disk;
    Result+=FString::Printf(TEXT(" | %s%lld drops"),AtMost ? TEXT("at most ") : TEXT(""),Lost);
    if (LastActionConflict && LastActionConflict>=FMath::Max(Begin,(Ended ? Ended : Clock())-HistorySeconds))
        Result+=TEXT(" | Duplicate action names skipped: ")+LastConflictName.ToString().Left(64);
    if (Ended) Result+=FString::Printf(TEXT(" | Save within %.0f s"),FMath::Max(0.,60.-(Clock()-Ended)));
    if (!Saving.IsEmpty()) Result+=TEXT(" | Capturing tail");
    else if (Pending>int32(Manual.IsValid())) Result+=TEXT(" | saving");
    return Result;
}

void FRecorder::RemoveClips(const TSet<FString>& Ids)
{
    if (!Removing.IsEmpty()) return;
    for (const auto& Item : Library) if (Ids.Contains(Item.Id)) Removing.Add(Item.Id);
    if (!Removing.IsEmpty()) Writer.Remove(Removing.Array());
}

// Update reads the writer's answers while it runs. Closing is the last read, which also logs what failed.
void FRecorder::TakeNotices(bool Closing)
{
    FString Notice;
    while (Writer.Notice(Notice))
    {
        Warn(Notice);
        // Nothing can be retried once the editor closes. The clip's receipt names why it was not published, and a
        // last cleanup which failed reports itself.
        if (Closing && !Notice.Contains(TEXT("Retry"))) UE_LOG(LogTemp,Warning,TEXT("PawnWire: %s"),*Notice);
    }
}

void FRecorder::TakeReceipts(bool Closing)
{
    FReceipt R;
    while (Writer.Receive(R))
    {
        --Pending;
        if (R.bPrivatePrefix && Reopening) Reopening->Rescan();
        if (R.bProtectionFailed) Warn(R.Id+TEXT("  Interrupted recording protection was incomplete."));
        if (R.Error.IsEmpty() && !R.EndedEarly.IsEmpty())
            Warn(R.Id+TEXT("  Recording stopped early: ")+R.EndedEarly+TEXT(". The clip keeps what fit."));
        if (R.Error.IsEmpty()) LastSuccess=FText::AsDateTime(R.SavedUtc,TEXT("HH:mm:ss")).ToString();
        else
        {
            FString Hint;
            if (R.Error==TEXT("quota")) Hint=TEXT("  Free clip storage and retry.");
            else if (R.Error==TEXT("capture_budget") || R.Error==TEXT("metadata_budget"))
                Hint=TEXT("  Wait for pending saves or shorten the window.");
            else if (R.Error==TEXT("index_limit")) Hint=TEXT("  Shorten the recording.");
            else if (R.Error.Contains(TEXT("write_failed"))) Hint=TEXT("  Check free space and permissions.");
            if (R.bPrivatePrefix) Hint+=TEXT("  Private checkpoints retained. The clip was not published.");
            Warn(R.Id+TEXT("  ")+R.Error+Hint);
        }
        Message = R.Error.IsEmpty() ? TEXT("Saved ") + FText::AsDateTime(R.SavedUtc,TEXT("HH:mm:ss")).ToString() + TEXT("  ") + R.Id : R.Error;
        if (R.Error.IsEmpty())
        {
            Library.RemoveAll([&](const FReceipt& Item){return Item.Id == R.Id;});
            ++LibraryRevision;
            Library.Insert(R,0);
        }
        if (Closing && !R.Error.IsEmpty())
            UE_LOG(LogTemp,Warning,TEXT("PawnWire: clip %s was not published before the editor closed (%s). %s"),*R.Id,*R.Error,
                R.bPrivatePrefix ? TEXT("Its private checkpoints were kept.") : TEXT("It has no recoverable copy."));
    }
}

void FRecorder::Update()
{
    PW_RECORDER_MEMORY();
    Writer.Pump();
    TakeNotices(false);
    TArray<FString> Done;
    if (Writer.ReceiveRemoved(Done))
    {
        ++LibraryRevision;
        Library.RemoveAll([&](const FReceipt& Item){return Done.Contains(Item.Id);});
        Message = FString::Printf(TEXT("Removed %d of %d clips"),Done.Num(),Removing.Num());
        if (Done.Num()!=Removing.Num()) Message += TEXT(". Some files could not be removed.");
        Removing.Reset();
    }
    if (Manual && Manual->Stopped.load()!=EClipStop::None) EndManual();
    TakeReceipts(false);
    // A choice which has run may have added a clip to the library or changed one.
    if (Reopening && Reopening->Pump(LibraryRevision))
    {
        ++LibraryRevision;
        Message=Reopening->Message;
    }
    Settle();
    const double Now = Clock();
    // Between two maps of one Play nothing is recorded, however long the load takes, but the copy still grows old.
    if (Ended && Ring && Play && Ring->Play==Play && !PlayOver) CloseRing();
    TickClosing(Now);
    if (Ended && Now-Ended > 60) Clear();
    if (!Current || Ended) return;
    ManualFrameBudget=FrameBudget = 0;
    Drain();
    if (World.IsValid() && World->IsPaused() != bPaused)
    {
        bPaused = World->IsPaused();
        ReportSeats.Reset();
        Mark(bPaused ? TEXT("pause") : TEXT("resume"));
    }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (Manual && Manual->ProbeSeals)
    {
        const double Cut=Clock();
        const double Age=Cut-Current->Start;
        ProbeExtras.RemoveAll([Cut](double T){return Cut-T>=10;});
        if (Age>=ProbeInterval) Seal(Cut);
        else if (ProbeUrgent && Age>=.25 && ProbeExtras.Num()<4)
        {
            ProbeExtras.Add(Cut);
            SealProbe::Game(FString::Printf(TEXT("extra %.9f %.6f"),Cut,Age));
            Seal(Cut);
        }
    }
    else
#endif
    if (Now-Current->Start >= 2) Seal(Now);
    for (int32 I = Saving.Num()-1; I>=0; --I)
    {
        auto C = Saving[I];
        if (Now >= C->Mark+C->Tail)
        {
            Seal(Now);
            Complete(C,FMath::Min(C->Mark+C->Tail,C->TailEnd));
            Saving.RemoveAt(I);
        }
    }
}

void FRecorder::Shutdown()
{
    StopCapture(UObjectInitialized());
}

void FRecorder::StopCapture(bool Objects)
{
    if (Objects)
    {
        Leave();
        Hooks(false);
        // An explicit save can outlive its world. Leave may have had nothing to detach.
        if (Manual || !Saving.IsEmpty()) Close(Clock());
    }
    else
    {
        // OnExit may already have purged every UObject. Do not sample, mark,
        // run game callbacks or publish an incomplete capture as a normal save.
        if (bHooks) DetachDiagnostics();
        Listener.Reset();
        HooksLive.History={};
        HooksLive.Manual={};
        HooksLive.Listener.Reset();
        FullProbes.Reset();
        World.Reset();
    }
    if (Reopening) Reopening->CancelWork();
    if (Objects) FinishClosing();
    else
    {
        // Nothing can be decided any more. What was already ordered still runs.
        if (Ring) Abandon(MoveTemp(Ring));
        for (auto& Old:Retiring)
            if (!Old->Revoked) Abandon(Old);
        Retiring.Reset();
    }
    Writer.Shutdown();
    if (Reopening) Reopening->Shutdown();
    // Nothing updates after this.
    TakeNotices(true);
    TakeReceipts(true);
    if (!Objects)
    {
        // Closing queued every open recording above. Without objects they stay unfinished.
        TArray<TSharedPtr<FClip>> Unfinished=Saving;
        if (Manual) Unfinished.Add(Manual);
        Writer.WarnUnfinished(Unfinished);
        Pending-=int32(Manual.IsValid())+Saving.Num();
        Manual.Reset();
        Saving.Reset();
        Clear();
    }
}

void FRecorder::Unbind()
{
    if (!UObjectInitialized()) return;
    if (FullProbes) { FullProbes->Stop(*this); FullProbes->Manual=true; }
    Probes.Stop(*this);
    if (!IsValid(Listener.Get()))
    {
        Systems.Reset();
        Anim.Reset();
        Player.Reset();
        CapturedBody.Reset();
        Held.Reset();
        Blocker.Reset();
        RecentContacts.Reset();
        return;
    }
    if (Player.IsValid()) Player->OnActorHit.RemoveAll(Listener.Get());
    if (Anim.IsValid())
    {
        Anim->OnMontageStarted.RemoveAll(Listener.Get());
        Anim->OnMontageEnded.RemoveAll(Listener.Get());
    }
    for (auto& System : Systems) if (System.IsValid())
    {
        CompletionHook(System.Get(),Listener.Get(),false);
        System->OnComponentActivated.RemoveAll(Listener.Get());
        System->OnComponentDeactivated.RemoveAll(Listener.Get());
    }
    Systems.Reset();
    Anim.Reset();
    Player.Reset();
    CapturedBody.Reset();
    Held.Reset();
    Blocker.Reset();
    RecentContacts.Reset();
}

void FRecorder::Bind(ACharacter* Pawn)
{
    Unbind();
    if (!Pawn) return;
    Player = Pawn;
    Probes.Start(*this);
    if (FullProbes) FullProbes->Start(*this);
    // A live Bridge goal can start after binding.
    Pawn->OnActorHit.AddUniqueDynamic(Listener.Get(), &UCaptureListener::Hit);
    Snapshot(Pawn, TEXT("possession"));
    LastBind = 0;
}

// Compare the bounded inspection output before paying for a JSON writer and UTF-8 conversion.
// Preserve scalar types, member order and array order. Never use approximate float equality.
static bool SameFields(const FData& A,const FData& B);
static bool SameValue(const TSharedPtr<FJsonValue>& A,const TSharedPtr<FJsonValue>& B)
{
    if (A->Type!=B->Type) return false;
    if (A->Type==EJson::Object) return SameFields(A->AsObject(),B->AsObject());
    if (A->Type==EJson::Array)
    {
        const auto& X=A->AsArray();
        const auto& Y=B->AsArray();
        if (X.Num()!=Y.Num()) return false;
        for (int32 I=0; I<X.Num(); ++I) if (!SameValue(X[I],Y[I])) return false;
        return true;
    }
    if (A->Type==EJson::Number)
    {
        const double X=A->AsNumber(), Y=B->AsNumber();
        return FMemory::Memcmp(&X,&Y,sizeof(double))==0;
    }
    if (A->Type==EJson::String) return A->AsString().Equals(B->AsString(),ESearchCase::CaseSensitive);
    return FJsonValue::CompareEqual(*A,*B);
}

static bool SameFields(const FData& A,const FData& B)
{
    if (!A || !B) return A==B;
    if (A->Values.Num()!=B->Values.Num()) return false;
    auto It=B->Values.CreateConstIterator();
    for (const auto& Pair:A->Values)
    {
        if (!FStringView(*It.Key()).Equals(FStringView(*Pair.Key),ESearchCase::CaseSensitive) || !SameValue(It.Value(),Pair.Value)) return false;
        ++It;
    }
    return true;
}

void FRecorder::ResetReportSession()
{
    // Keep user choices across PIE runs, never carry observations into the next world.
    ReportGap=ReportActive=false;
    ReportSeats.Reset();
    ReportFrame=MAX_uint64;
}

void FRecorder::EveryTick(bool Enable)
{
    if (Copies() && TickReports!=Enable)
    {
        if (Current && InPlay()) Seal(Clock());
        ResetProtection();
    }
    TickReports=Enable;
    ResetReportSession();
    // Keep the seat and source selection until the editor exits.
}

void FRecorder::SelectReport(const FString& Key,bool Seat,bool Enable)
{
    ReportActive=false;
    auto& Excluded=Seat ? SparseSeats : SparseNames;
    if (Enable) Excluded.Remove(Key); else Excluded.Add(Key);
    ReportSeats.Reset();
}

FString FRecorder::ReportLabel() const
{
    if (!TickReports) return {};
    if (!Detailed(TEXT("adapters")) || !InPlay() || CaptureReports().IsEmpty() || (!ReportActive && !ReportGap)) return TEXT(" [Tick: armed]");
    return ReportGap ? TEXT(" [Tick: gaps]") : TEXT(" [Tick: active]");
}

void FRecorder::ObserveReports(APawn& Pawn,const FString& Id,const FString& Seat,int64 TickNumber,bool Blocked)
{
    PW_SPAN(Reports);
    const auto& Sources=CaptureReports();
    if (!Current || Ended || !Detailed(TEXT("adapters")) || Sources.IsEmpty()) return;
    if (Blocked)
    {
        ReportSeats.Remove(Seat);
        ReportGap|=TickReports;
        return;
    }
    auto& State=ReportSeats.FindOrAdd(Seat);
    if (State.WorldId!=Id) { State=FReportSeat(); State.WorldId=Id; }
    if (State.Tick==TickNumber) return;
    State.Tick=TickNumber;
    const bool Dense=TickReports && Selected(Seat,true);
    const int32 N=Sources.Num();
    const double Now=Clock();
    if (!Dense && (Now<State.Next || ReportFrame==GFrameCounter)) return;

    // Resolver identity is explicit. Never cache targets across ticks or infer sharing from class names.
    TArray<FResolvedReport,TInlineAllocator<16>> Targets;
    auto Read=[&](const FCaptureReport& Source,bool PerTick)
    {
        auto* Target=Targets.FindByPredicate([&](const FResolvedReport& V){return V.Resolver==Source.Target.Get();});
        if (!Target)
        {
            Target=&Targets.AddDefaulted_GetRef();
            Target->Resolver=Source.Target.Get();
            Target->Actor=(*Source.Target)(*Pawn.GetWorld(),Target->Ambiguous);
        }
        SampleReport(Source,*Target,State,Pawn,Seat,TickNumber,PerTick);
    };
    if (Dense)
    {
        State.First=(State.First+1)%N;
        for (int32 I=0; I<N; ++I)
        {
            const auto& Source=Sources[(State.First+I)%N];
            if (Selected(Source.Name,false))
            {
                ReportActive=true;
                Read(Source,true);
            }
        }
    }

    // Keep the ordinary sparse rate even when a subset runs every tick.
    if (Now<State.Next || ReportFrame==GFrameCounter) return;
    State.Next=Now+FMath::Max(.125,.5/N);
    State.Cursor%=N;
    const auto& Source=Sources[State.Cursor++];
    if (Dense && Selected(Source.Name,false)) return;
    ReportFrame=GFrameCounter;
    Read(Source,false);
}

void FRecorder::SampleReport(const FCaptureReport& Source,const FResolvedReport& Target,FReportSeat& State,APawn& Pawn,
                             const FString& Seat,int64 TickNumber,bool Dense)
{
    const double Now=Clock();
    UWorld* W=Pawn.GetWorld();
    if (State.Samples.Num()>=16 && !State.Samples.Contains(Source.Name)) State.Samples.Reset();
    auto& Prev=State.Samples.FindOrAdd(Source.Name);
    const bool Ambiguous=Target.Ambiguous;
    const AActor* Actor=Target.Actor;
    if (Ambiguous || !IsValid(Actor) || Actor->GetWorld()!=W || Actor->IsActorBeingDestroyed()) Actor=nullptr;
    const bool Reset=Prev.Token!=Source.Token || Prev.Pawn.Get()!=&Pawn ||
        !Prev.Actor.HasSameIndexAndSerialNumber(TWeakObjectPtr<const AActor>(Actor));
    auto Data=Actor ? InspectActor(*Actor,Source.Name) : Status(Ambiguous ? TEXT("ambiguous") : TEXT("missing"));
    Data->SetStringField(TEXT("name"),Source.Name);
    Data->SetStringField(TEXT("quality"),TEXT("exploratory"));
    const FString StatusCode=Field(Data,TEXT("status"));
    const bool Partial=StatusCode==TEXT("ok") && Data->GetBoolField(TEXT("truncated"));
    const FData Fields=StatusCode==TEXT("ok") ? Data->GetObjectField(TEXT("fields")) : FData();
    const bool Gap=Dense && Prev.Token && TickNumber!=Prev.LastTick+1;
    const bool Incomplete=Partial || !Fields;
    if (Dense && (Gap || Incomplete)) ReportGap=true;
    const bool Restart=Reset || Gap || (Prev.Token && (Prev.Partial || !Prev.Fields) && !Incomplete);
    const bool Baseline=Restart || Now-Prev.Written>=5. || (Dense && Prev.Block!=ReportBlock);
    if (!Baseline && Prev.Status==StatusCode && Prev.Partial==Partial && SameFields(Prev.Fields,Fields))
    {
        if (Dense)
        {
            auto& Row=Current->Rows[Prev.Index];
            Row.Last=Now;
            Row.Detail->SetNumberField(TEXT("through_tick"),TickNumber);
            Prev.LastTick=TickNumber;
        }
        return;
    }
    ReportScratch.Reset();
    if (!FJsonSerializer::Serialize(Data.ToSharedRef(),TJsonWriterFactory<>::Create(&ReportScratch)) ||
        FTCHARToUTF8(*ReportScratch).Length()>4096)
    {
        Drop(TEXT("adapters"),1,TEXT("track_limit"),FullProbes ? ECaptureView::Manual : ECaptureView::Both);
        ReportGap|=Dense;
        State.Samples.Remove(Source.Name);
        return;
    }
    if (Dense) Data->SetNumberField(TEXT("through_tick"),TickNumber);
    if (Restart) Prev.Generation=++ReportGeneration;
    Data->SetNumberField(TEXT("generation"),Prev.Generation);
    Data->SetBoolField(TEXT("baseline"),Baseline);
    Data->SetStringField(TEXT("peer"),Seat);
    Data->SetStringField(TEXT("world"),State.WorldId);
    auto E=Make(TEXT("adapters"),TEXT("snapshot"),TEXT("adapter"));
    if (FullProbes) E.View=ECaptureView::Manual;
    E.Tick=TickNumber;
    E.Sim=W->GetTimeSeconds();
    E.Detail=MoveTemp(Data);
    Prev.Index=Add(MoveTemp(E));
    if (Prev.Index==INDEX_NONE) { ReportGap|=Dense; State.Samples.Remove(Source.Name); return; }
    Prev.Block=ReportBlock;
    Prev.LastTick=TickNumber;
    Prev.Token=Source.Token;
    Prev.Actor=Actor;
    Prev.Pawn=&Pawn;
    Prev.Written=Now;
    Prev.Fields=Fields;
    Prev.Status=StatusCode;
    Prev.Partial=Partial;
}

// Peer sampling requires explicit opt-in. Never poll arbitrary adapter queries.
void FRecorder::SampleLocalFacts(APawn& Pawn,const FString& Id,const FString& Seat,int64 TickNumber)
{
    if (!Detailed(TEXT("adapters")) || FAdapters::Capabilities().IsEmpty()) return;
    for (const auto& Pair:FAdapters::Capabilities())
    {
        const auto& C=Pair.Value;
        const bool Poll=C.bRecordLocal && C.Query && C.Kind==TEXT("fact") && C.Args.IsEmpty() &&
            (Seat==TEXT("standalone") || C.bMultiplayer);
        if ((!Poll && C.CaptureTags.IsEmpty()) || C.CaptureTags.Num()>7 || FAdapters::ResolveCapability(C.Name)!=&C) continue;
        auto E=Make(TEXT("adapters"),TEXT("fact"),TEXT("adapter"));
        if (FullProbes) E.View=ECaptureView::Manual;
        auto& Prev=TagSamples.FindOrAdd(Seat+TEXT("/")+C.Name);
        int32 Bits=0;
        for (const auto& Tag:C.CaptureTags) Bits=(Bits<<1) | int32(Pawn.ActorHasTag(Tag.Value));
        const bool Baseline=Prev.Token!=Pair.Key || Prev.Pawn.Get()!=&Pawn || E.Time-Prev.Time>=5.;
        FString Value;
        FObject Fields;
        if (Poll)
        {
            auto Result=C.Query(*Pawn.GetWorld(),MakeShared<FJsonObject>());
            if (!Result) { Prev.Token=0; continue; }
            if (!Schema::Matches(C.Fields,Result) ||
                !FJsonSerializer::Serialize(Result.ToSharedRef(),TJsonWriterFactory<>::Create(&Value)) ||
                FTCHARToUTF8(*Value).Length()>1024)
            {
                Drop(TEXT("adapters"),1,TEXT("track_limit"),FullProbes ? ECaptureView::Manual : ECaptureView::Both);
                continue;
            }
            if (!Baseline && Prev.Value==Value) continue;
            if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Value),Fields)) continue;
        }
        else
        {
            if (!Baseline && Prev.Bits==Bits) continue;
            Fields=MakeShared<FJsonObject>();
            Fields->SetStringField(TEXT("pawn"),Pawn.GetName());
            for (const auto& Tag:C.CaptureTags) Fields->SetBoolField(Tag.Key,Pawn.ActorHasTag(Tag.Value));
        }
        E.Tick=TickNumber;
        E.Sim=Pawn.GetWorld()->GetTimeSeconds();
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("name"),C.Name);
        E.Detail->SetStringField(TEXT("world"),Id);
        E.Detail->SetStringField(TEXT("peer"),Seat);
        E.Detail->SetStringField(TEXT("pawn"),Pawn.GetName());
        E.Detail->SetStringField(TEXT("schema"),C.Fields);
        E.Detail->SetStringField(TEXT("meaning"),C.Meaning);
        E.Detail->SetNumberField(TEXT("version"),C.Version);
        E.Detail->SetBoolField(TEXT("baseline"),Baseline);
        E.Detail->SetObjectField(TEXT("fields"),Fields);
        const double Now=E.Time;
        if (Add(MoveTemp(E))!=INDEX_NONE) Prev={&Pawn,Pair.Key,Bits,Now,MoveTemp(Value)};
    }
}

void FRecorder::Frame(ACharacter* Pawn, APlayerController* PC, const FCatalog& Catalog, int64 FrameNumber)
{
    if (Pawn) BodyFrame(*Pawn,PC,Catalog,FrameNumber);
}

void FRecorder::BodyFrame(APawn& Body,APlayerController* PC,const FCatalog& Catalog,int64 FrameNumber)
{
    if (!Current || Ended || !Listener.IsValid() || CapturedBody.Get()!=&Body) return;
    auto* Pawn=Player.Get();
    if (Pawn && !Pawn->GetCharacterMovement()) return;
    const double Now = Clock();
    Tick = FrameNumber;
    Probes.Sample(*this,PC,Now);
    if (FullProbes) FullProbes->Sample(*this,PC,Now);
    if (Detailed(TEXT("adapters")) && !CaptureReports().IsEmpty())
        ObserveReports(Body,Generation,TEXT("standalone"),Tick,Probes.bPrivate);
    SampleLocalFacts(Body,Generation,TEXT("standalone"),Tick);
    if (Pawn && Now - LastBind > .25)
    {
        LastBind = Now;
        Probes.Components(*this);
        if (FullProbes) FullProbes->Components(*this);
        auto* Instance = Pawn->GetMesh() ? Pawn->GetMesh()->GetAnimInstance() : nullptr;
        if (Instance != Anim.Get())
        {
            if (Anim.IsValid())
            {
                Anim->OnMontageStarted.RemoveAll(Listener.Get());
                Anim->OnMontageEnded.RemoveAll(Listener.Get());
            }
            Anim = Instance;
            if (Instance)
            {
                Instance->OnMontageStarted.AddUniqueDynamic(Listener.Get(),&UCaptureListener::StartMontage);
                Instance->OnMontageEnded.AddUniqueDynamic(Listener.Get(),&UCaptureListener::EndMontage);
                Add(Make(TEXT("anim"), TEXT("bound"), TEXT("first_observed")));
                if (auto* M = Instance->GetCurrentActiveMontage()) Montage(M,TEXT("already_active"));
            }
        }
        Systems.RemoveAll([](const auto& S){ return !S.IsValid(); });
        ScanEffects(Probes,Pawn);
        if (FullProbes) ScanEffects(*FullProbes,Pawn);
    }
    if (!Retains(TEXT("actions"))) Held.Reset();
    else if (PC->PlayerInput!=Catalog.Owner.Get() && (Catalog.Owner.IsValid() || !Held.IsEmpty()))
    {
        Held.Reset();
        Add(Make(TEXT("actions"),TEXT("reset"),TEXT("owner_changed")));
        Drop(TEXT("actions"));
    }
    else if (!Probes.bPrivate && Catalog.Owner.IsValid())
    {
        ObserveActions(Catalog);
    }
    FVector Eye;
    FRotator Rotation;
    PC->GetPlayerViewPoint(Eye, Rotation);
    const FVector Pos = Body.GetActorLocation(), Look = Rotation.Vector();
    const bool Sampled=!LastSample || Now-LastSample>=.2 || !Pos.Equals(LastPos,.5) || !Look.Equals(LastLook,.002);
    if (Retains(TEXT("motion")) && (Detailed(TEXT("motion")) || Sampled))
    {
        auto E = Make(TEXT("motion"), TEXT("sample"), TEXT("tick_end"));
        E.Position=Pos;
        E.Look=Look;
        if (FullProbes && !Sampled) E.View=ECaptureView::Manual;
        else { LastPos=Pos; LastLook=Look; LastSample=Now; }
        E.Eye = Eye;
        E.Fov = PC->PlayerCameraManager ? PC->PlayerCameraManager->GetFOVAngle() : 0;
        E.HasVelocity=ReadPawnVelocity(Body,E.Velocity);
        E.HasGround=Pawn!=nullptr;
        if (Pawn) E.Grounded = Pawn->GetCharacterMovement()->IsMovingOnGround();
        Add(MoveTemp(E));
    }
    Sample((Clock()-Now)*1e6);
}

void FRecorder::Snapshot(UObject* O, FName Reason, int64 Related)
{
    if (!Retains(TEXT("objects")) || !IsValid(O)) return;
    auto E = Make(TEXT("objects"), Reason, TEXT("game_thread"));
    auto D = E.Detail = InspectObject(O);
    if (Related) D->SetNumberField(TEXT("related"), Related);
    auto* C = Cast<UPrimitiveComponent>(O);
    Add(MoveTemp(E));
    if (C && C->GetOwner()) Snapshot(C->GetOwner(), Reason, Related);
}

void FRecorder::ObserveActions(const FCatalog& Catalog)
{
    const auto& Duplicates=Catalog.AmbiguousNames;
    // A held action which the mappings no longer have, or whose name is now shared, ends by name.
    for (auto It=Held.CreateIterator(); It; ++It)
    {
        const FName Name=It->Key;
        if (!Duplicates.Contains(Name) && Catalog.Actions.ContainsByPredicate([Name](const FBinding& B){
            return B.Asset.IsValid() && B.Asset->GetFName()==Name; })) continue;
        if (!It->Value.IsNearlyZero())
        {
            auto Gone=Make(TEXT("actions"),TEXT("reset"),TEXT("mapping"));
            Gone.Action=Name;
            Add(MoveTemp(Gone));
        }
        It.RemoveCurrent();
    }
    if (!Duplicates.IsEmpty())
    {
        for (FName Name:Duplicates)
        {
            auto Conflict=Make(TEXT("actions"),TEXT("name_conflict"),TEXT("mapping"));
            Conflict.Action=Name;
            Add(MoveTemp(Conflict));
        }
    }
    const bool Lost=!Held.IsEmpty() && Catalog.Actions.ContainsByPredicate([&](const FBinding& B){
        return B.Asset.IsValid() && !Held.FindRef(B.Asset->GetFName()).IsNearlyZero() &&
            !Catalog.Owner->FindActionInstanceData(B.Asset.Get());
    });
    if (Lost)
    {
        Held.Reset();
        Add(Make(TEXT("actions"),TEXT("reset"),TEXT("instance_lost")));
        Drop(TEXT("actions"));
    }
    for (const auto& B : Catalog.Actions)
    {
        if (!B.Asset.IsValid()) continue;
        const FName Name = B.Asset->GetFName();
        if (Duplicates.Contains(Name) || !Catalog.Owner->FindActionInstanceData(B.Asset.Get())) continue;
        const FVector Value = Catalog.Owner->GetActionValue(B.Asset.Get()).Get<FVector>();
        if (Held.FindRef(Name).Equals(Value, .0001)) continue;
        if (Held.Num() >= 64 && !Held.Contains(Name)) { Drop(TEXT("actions")); continue; }
        if (Held.FindRef(Name).IsNearlyZero() != Value.IsNearlyZero() && B.Type == EInputActionValueType::Boolean)
        {
            Probes.bEdge=true;
            if (FullProbes) FullProbes->bEdge=true;
        }
        Held.Add(Name, Value);
        auto E = Make(TEXT("actions"),TEXT("value"),TEXT("tick_end"));
        E.Action = Name;
        E.Position = Value;
        Add(MoveTemp(E));
    }
}

void FRecorder::Contact(AActor* Other, const FHitResult& Hit)
{
    ContactAt(Other,Hit,Clock());
}

void FRecorder::ContactAt(AActor* Other, const FHitResult& Hit,double Now)
{
    auto* Part = Hit.GetComponent();
    if (!Current || !Part || !Other || !Hit.bBlockingHit) return;
    // Keep the most recent contact per surface, including individual mesh instances.
    // The cache contains only indices in the current unsealed chunk.
    auto* Recent = RecentContacts.FindByPredicate([&](const FRecentContact& Entry){
        return Entry.Part.Get() == Part && Entry.Item == Hit.Item && Entry.Normal.Equals(Hit.ImpactNormal, .05);
    });
    AActor* Owner = Part->GetOwner();
    FData ComponentState, OwnerState;
    const bool Inspect=Retains(TEXT("objects")) && Retains(TEXT("contacts"));
    int64 LiveSeq=0;
    if (OnEvidence)
    {
        auto Live=Make(TEXT("contacts"),TEXT("block"),TEXT("actor_hit"));
        Live.Detail=Identity(Part);
        Live.Detail->SetStringField(TEXT("owner"),Other->GetName().Left(128));
        Live.Seq=LiveSeq=++Sequence;
        OnEvidence(Live);
    }
    if (!Retains(TEXT("contacts"))) return;
    if (Recent && Now - Current->Rows[Recent->Index].Last < .08)
    {
        const int32 Index = Recent->Index;
        auto& Prev = Current->Rows[Index];
        auto Same = [&](UObject* Object, int32 Offset, FData& State){
            State = InspectObject(Object);
            State->SetNumberField(TEXT("related"), Prev.Seq);
            return FJsonValueObject(State) == FJsonValueObject(Current->Rows[Index + Offset].Detail);
        };
        if (!Inspect || (Owner && Current->Rows.IsValidIndex(Index+2) &&
            Same(Part, 1, ComponentState) && Same(Owner, 2, OwnerState)))
        {
            ++Prev.Count;
            Prev.Last = Now;
            Blocker = Part;
            return;
        }
    }
    if (++FrameBudget > 6) { Drop(TEXT("contacts"), 1, TEXT("frame_limit")); return; }

    // Admit the contact and both linked snapshots together, and keep incidents to their share of the block
    // even with moving surfaces.
    const int32 Needed = Inspect ? (Owner ? 3 : 2) : 1;
    if (Current->IncidentRows + Needed > IncidentRowLimit)
    {
        Drop(TEXT("contacts"), 1, TEXT("incident_limit"));
        return;
    }
    if (Current->Bytes >= DetailBudget || Current->Rows.Num()+Needed > 3968)
    {
        Drop(TEXT("contacts"), 1, Current->Rows.Num()+Needed > 3968 ? TEXT("block_rows") : TEXT("block_bytes"));
        return;
    }
    Blocker = Part;
    auto E = Make(TEXT("contacts"), TEXT("block"), TEXT("actor_hit"));
    E.Detail = Identity(Part);
    E.Detail->SetStringField(TEXT("owner"), Other->GetName().Left(128));
    if (Hit.Item != INDEX_NONE) E.Detail->SetNumberField(TEXT("item"), Hit.Item);
    FSample::Vector(E.Detail,TEXT("normal"), Hit.ImpactNormal);
    E.Last = E.Time = Now;
    E.Seq=LiveSeq ? LiveSeq : ++Sequence;
    int64 Required=FChunk::DetailCost(E.Detail);
    if (Inspect)
    {
        if (!ComponentState) ComponentState=InspectObject(Part);
        if (Owner && !OwnerState) OwnerState=InspectObject(Owner);
        for (const auto& State:{ComponentState,OwnerState}) if (State)
        {
            State->SetNumberField(TEXT("related"),E.Seq);
            Required+=FChunk::DetailCost(State);
        }
    }
    if (Current->IncidentBytes+Required > IncidentByteLimit)
    {
        Drop(TEXT("contacts"), 1, TEXT("incident_limit"));
        return;
    }
    if (Current->Bytes+Required > DetailBudget)
    {
        Drop(TEXT("contacts"),1,TEXT("block_bytes"));
        return;
    }
    const int32 Index = StoreObservation(MoveTemp(E));
    if (Index == INDEX_NONE) return;
    Current->IncidentBytes += int32(Required);
    for (const auto& State:{ComponentState,OwnerState}) if (State)
    {
        auto Row = Make(TEXT("objects"), TEXT("incident"), TEXT("game_thread"));
        Row.Detail=State;
        Add(MoveTemp(Row));
    }
    Current->IncidentRows += Needed;
    if (Inspect && !Owner) return;
    if (!Recent)
    {
        if (RecentContacts.Num() == 16)
        {
            Recent = &RecentContacts[0];
            for (auto& Candidate : RecentContacts)
                if (Current->Rows[Candidate.Index].Last < Current->Rows[Recent->Index].Last) Recent = &Candidate;
        }
        else Recent = &RecentContacts.AddDefaulted_GetRef();
    }
    *Recent = {Part, Hit.ImpactNormal, Hit.Item, Index};
}

#if WITH_DEV_AUTOMATION_TESTS
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FAlternatingContactsTest, "PawnWire.Recorder.AlternatingContacts",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FAlternatingContactsTest::RunTest(const FString&)
{
    auto Recorder = MakeUnique<FRecorder>();
    auto& R = *Recorder;
    R.Mode = EHistory::Lite;
    R.Current = MakeShared<FChunk>();
    auto* Owner = NewObject<AActor>();
    auto* Floor = NewObject<UBoxComponent>(Owner);
    auto* Wall = NewObject<UBoxComponent>(Owner);
    Wall->SetCollisionResponseToChannel(ECC_Pawn, ECR_Block);
    FHitResult Hit;
    Hit.bBlockingHit = true;
    for (int32 I=0; I<160; ++I)
    {
        R.FrameBudget = 0;
        if (I == 100) Wall->SetCollisionResponseToChannel(ECC_Pawn, ECR_Overlap);
        Hit.Component = Floor;
        Hit.ImpactNormal = FVector::UpVector;
        R.Contact(Owner, Hit);
        Hit.Component = Wall;
        Hit.ImpactNormal = FVector::ForwardVector;
        R.Contact(Owner, Hit);
    }
    const auto& Rows = R.Current->Rows;
    TestEqual(TEXT("No lost observations"), R.Drops, int64(0));
    if (!TestEqual(TEXT("Three linked contact groups"), Rows.Num(), 9)) return false;
    TestEqual(TEXT("Floor hits"), int32(Rows[0].Count), 160);
    TestEqual(TEXT("Before response change"), int32(Rows[3].Count), 100);
    TestEqual(TEXT("After response change"), int32(Rows[6].Count), 60);
    TestEqual(TEXT("Original retained"), Rows[4].Detail->GetStringField(TEXT("Pawn")), UEnum::GetValueAsString(ECR_Block));
    TestEqual(TEXT("Change retained"), Rows[7].Detail->GetStringField(TEXT("Pawn")), UEnum::GetValueAsString(ECR_Overlap));
    for (int32 I : {0,3,6})
        for (int32 J : {1,2})
            TestEqual(TEXT("Linked snapshot"), int64(Rows[I+J].Detail->GetNumberField(TEXT("related"))), Rows[I].Seq);
    int32 LiveHits=0;
    R.OnEvidence=[&LiveHits](const FObservation& E){ if (E.Track==TEXT("contacts")) ++LiveHits; };
    R.Current->IncidentRows = IncidentRowLimit;
    Hit.Item = 1;
    R.Contact(Owner, Hit);
    TestEqual(TEXT("live callback survives recorder veto"),LiveHits,1);
    TestEqual(TEXT("No partial group"), Rows.Num(), 9);
    TestTrue(TEXT("Incident limit identified"), R.Current->LossWindows.FindRef(TEXT("contacts")).Reason == TEXT("incident_limit"));
    auto Aim = R.Make(TEXT("aim"), TEXT("camera_candidate"), TEXT("edge"));
    Aim.Detail = Identity(Wall);
    TestTrue(TEXT("Aim still admitted"), R.Add(MoveTemp(Aim)) != INDEX_NONE);

    FHistoryProfile Policy;
    Policy.Values.FindChecked(TEXT("objects"))=TEXT("off");
    R.ApplyProfile(Policy);
    R.Current=MakeShared<FChunk>();
    const double Start=Clock();
    R.Current->Start=Start;
    LiveHits=0;
    int32 Groups=0,Hits=0;
    for (int32 Block=0; Block<5; ++Block)
    {
        for (int32 I=0; I<300; ++I)
        {
            R.FrameBudget=0;
            R.ContactAt(Owner,Hit,Start+2*Block+I/150.);
        }
        Groups+=R.Current->Rows.Num();
        for (const auto& E:R.Current->Rows) if (E.Track==TEXT("contacts")) Hits+=E.Count;
        R.Seal(Start+2*(Block+1));
    }
    TestEqual(TEXT("one wall group per seal without snapshots"),Groups,5);
    TestEqual(TEXT("all wall hits accounted for"),Hits,1500);
    TestEqual(TEXT("live hits stay ungrouped"),LiveHits,1500);
    TestEqual(TEXT("no false contact losses"),R.Drops,int64(0));
    Hit.Item=2;
    R.ContactAt(Owner,Hit,Start+10.);
    Hit.ImpactNormal=FVector::UpVector;
    R.ContactAt(Owner,Hit,Start+10.01);
    TestEqual(TEXT("different normals stay separate"),R.Current->IncidentRows,2);
    R.Current->IncidentRows=IncidentRowLimit;
    Hit.Item=3;
    R.ContactAt(Owner,Hit,Start+10.02);
    TestEqual(TEXT("new instance still subject to limit"),R.Drops,int64(1));
    R.Shutdown();

    auto Actions=MakeUnique<FRecorder>();
    Actions->SetMode(EHistory::Lite);
    Actions->Current=MakeShared<FChunk>();
    Actions->Current->Start=Clock();
    FCatalog Catalog;
    auto* PC=NewObject<APlayerController>(GEditor->GetEditorWorldContext().World()->GetCurrentLevel());
    auto* Input=NewObject<UEnhancedPlayerInput>(PC);
    Catalog.Owner=Input;
    for (FName Name:{FName("IA_Shared"),FName("IA_Shared"),FName("IA_Unique")})
    {
        auto* Action=NewObject<UInputAction>(NewObject<UBoxComponent>(),Name);
        Catalog.Actions.Add(FBinding{Action,Name.ToString(),{},EInputActionValueType::Boolean});
        Input->InjectInputForAction(Action,FInputActionValue(true));
    }
    Input->ProcessInputStack({},1.f/60,false);
    Catalog.AmbiguousNames.Add(TEXT("IA_Shared"));
    Actions->Held.Add(TEXT("IA_Shared"),FVector::ForwardVector);
    for (int32 I=0; I<120; ++I) Actions->ObserveActions(Catalog);
    TestFalse(TEXT("no stale ambiguous value"),Actions->Held.Contains(TEXT("IA_Shared")));
    // The held name ends with one named reset, however often the actions are read. Only the unique action has a value.
    if (!TestEqual(TEXT("one reset and one value"),Actions->Current->Rows.Num(),2)) return false;
    TestTrue(TEXT("held ambiguous action ends by name"),Actions->Current->Rows[0].Kind==TEXT("reset") &&
        Actions->Current->Rows[0].Action==FName("IA_Shared"));
    TestEqual(TEXT("unique action survives"),Actions->Current->Rows[1].Action,FName("IA_Unique"));
    TestEqual(TEXT("ambiguous actions are not drops"),Actions->WindowDrops(),int64(0));
    return true;
}
#endif

void FRecorder::FlushProbes(FName Reason)
{
    if (!UObjectInitialized()) return;
    Probes.Flush(*this,Reason);
    if (FullProbes) FullProbes->Flush(*this,Reason);
}

void FRecorder::StartFullView()
{
    FullProbes=MakeUnique<FProbes>();
    FullProbes->Manual=true;
    FullProbes->bPrivate=Probes.bPrivate;
    ManualFrameBudget=0;
    if (!Player.IsValid()) return;
    FullProbes->Start(*this);
    // Re-observe existing interests at the cut, never copy old deltas or travel history.
    for (const auto& Tracked:Probes.Actors)
        if (auto* Actor=Tracked.Actor.Get()) FullProbes->Track(*this,Actor,TEXT("already_active"));
    for (const auto& Point:Probes.Travel)
        if (auto* Part=Point.Part.Get()) FullProbes->Consider(*this,Part,Point.bRoot);
    for (const auto& System:Probes.Effects)
        if (auto* FX=Cast<UFXSystemComponent>(System.Get()))
        {
            FullProbes->Effects.Add(FX);
            Effect(FX,FX->IsActive() ? TEXT("already_active") : TEXT("bound"),ECaptureView::Manual);
        }
}

void FRecorder::StopFullView()
{
    if (!FullProbes) return;
    FullProbes->Stop(*this);
    FullProbes.Reset();
    // One delegate per component. Leave the Lite observer's bindings in place.
    for (int I=Systems.Num()-1;I>=0;--I)
    {
        auto* FX=Systems[I].Get();
        if (FX && Probes.Effects.Contains(FX)) continue;
        if (FX)
        {
            CompletionHook(FX,Listener.Get(),false);
            FX->OnComponentActivated.RemoveAll(Listener.Get());
            FX->OnComponentDeactivated.RemoveAll(Listener.Get());
        }
        Systems.RemoveAtSwap(I);
    }
}

void FRecorder::PrepareEvidence()
{
    // A pawn component can appear between periodic scans, even when recording FX.
    if (!Current || !Listener.IsValid() || !Player.IsValid()) return;
    ScanEffects(Probes,Player.Get());
    if (FullProbes) ScanEffects(*FullProbes,Player.Get());
}

void FRecorder::ScanEffects(FProbes& Observer,ACharacter* Pawn)
{
    TArray<UFXSystemComponent*> WorldFX;
    Observer.Presentation(*this,WorldFX);
    if (!Retains(TEXT("fx")) && !OnEvidence) return;
    TInlineComponentArray<UFXSystemComponent*> Components;
    Pawn->GetComponents(Components);
    for (const auto& T:Observer.Actors)
    {
        if (!T.Actor.IsValid()) continue;
        TInlineComponentArray<UFXSystemComponent*> Extra;
        T.Actor->GetComponents(Extra);
        Components.Append(Extra);
    }
    Components.Append(WorldFX);
    for (auto It=Observer.Effects.CreateIterator();It;++It) if (!It->IsValid()) It.RemoveCurrent();
    for (auto* FX:Components)
    {
        if (Observer.Effects.Num()>=16) break;
        if (!FX || Observer.Effects.Contains(FX)) continue;
        Observer.Effects.Add(FX);
        if (!Systems.Contains(FX))
        {
            Systems.Add(FX);
            CompletionHook(FX,Listener.Get(),true);
            FX->OnComponentActivated.AddUniqueDynamic(Listener.Get(),&UCaptureListener::ActivateFX);
            FX->OnComponentDeactivated.AddUniqueDynamic(Listener.Get(),&UCaptureListener::DeactivateFX);
        }
        Effect(FX,FX->IsActive() ? TEXT("already_active") : TEXT("bound"),Observer.View(*this));
    }
}

void FRecorder::Effect(UActorComponent* C, FName Kind, ECaptureView View)
{
    if (!IsInGameThread() || !IsValid(C)) return;
    if (!Retains(TEXT("fx")) && !OnEvidence) return;
    if (FullProbes && View==ECaptureView::Both)
    {
        if (!Probes.Effects.Contains(C)) View=ECaptureView::Manual;
        else if (!FullProbes->Effects.Contains(C)) View=ECaptureView::Rolling;
    }
    const bool Limited=Retains(TEXT("fx")) && ++(View==ECaptureView::Manual ? ManualFrameBudget : FrameBudget)>24;
    if (Limited)
    {
        Drop(TEXT("fx"),1,TEXT("frame_limit"),View);
        if (!OnEvidence) return;
    }
    auto* FX = Cast<UFXSystemComponent>(C);
    if (!FX) return;
    auto E = Make(TEXT("fx"),Kind,Kind == TEXT("bound") || Kind == TEXT("already_active") ? TEXT("first_observed") : TEXT("callback"));
    E.View=View;
    E.Detail = Identity(C);
    if (auto* Asset = FX->GetFXSystemAsset()) E.Detail->SetStringField(TEXT("system"),Asset->GetPathName().Left(256));
    E.Detail->SetStringField(TEXT("owner"),GetNameSafe(FX->GetOwner()));
    if (Limited) { E.Seq=++Sequence; OnEvidence(E); return; }
    FSample::Vector(E.Detail,TEXT("pos"),FX->GetComponentLocation());
    E.Detail->SetStringField(TEXT("parent"), GetNameSafe(FX->GetAttachParent()));
    E.Detail->SetStringField(TEXT("socket"), FX->GetAttachSocketName().ToString());
    FSample::Vector(E.Detail,TEXT("scale"),FX->GetComponentScale());
    Add(MoveTemp(E));
}

void FRecorder::Montage(UAnimMontage* M, FName Kind)
{
    if (!IsInGameThread() || !IsValid(M) || (!Retains(TEXT("anim")) && !OnEvidence)) return;
    auto E = Make(TEXT("anim"), Kind, Kind == TEXT("already_active") ? TEXT("first_observed") : TEXT("callback"));
    E.Detail = Identity(M);
    E.Detail->SetStringField(TEXT("asset"),M->GetPathName().Left(256));
    if (Anim.IsValid())
    {
        E.Detail->SetNumberField(TEXT("rate"),Anim->Montage_GetPlayRate(M));
        E.Detail->SetNumberField(TEXT("position"),Anim->Montage_GetPosition(M));
        E.Detail->SetStringField(TEXT("section"),Anim->Montage_GetCurrentSection(M).ToString());
    }
    TArray<FString> Sources;
    for (const auto& Slot : M->SlotAnimTracks)
    {
        for (const auto& Segment : Slot.AnimTrack.AnimSegments)
        {
            if (auto* Ref = Segment.GetAnimReference().Get())
                Sources.AddUnique(Slot.SlotName.ToString()+TEXT(":")+Ref->GetName());
            if (Sources.Num() >= 6) break;
        }
        if (Sources.Num() >= 6) break;
    }
    E.Detail->SetStringField(TEXT("sequences"),FString::Join(Sources,TEXT(",")).Left(384));
    E.Detail->SetBoolField(TEXT("root_motion"),M->HasRootMotion());
    Add(MoveTemp(E));
}

void FRecorder::Serialize(const TCHAR* V, ELogVerbosity::Type Verbosity, const FName& Category)
{
    if (!DiagnosticsEnabled.load()) return;
    if (Verbosity != ELogVerbosity::Warning && Verbosity != ELogVerbosity::Error) return;
    if (!Mutex.TryLock()) { ++Overflow; return; }
    if (!DiagnosticsEnabled.load()) {Mutex.Unlock(); return;}
    const bool Error = Verbosity == ELogVerbosity::Error;
    FDiagnostic* Slot = nullptr;
    for (int32 I = 0; I < NumDiagnostics; ++I)
    {
        auto& D = Diagnostics[I];
        if (D.Category == Category && D.Error == Error && !FCString::Strncmp(D.Message,V,256))
        {
            Slot = &D;
            break;
        }
    }
    if (!Slot && NumDiagnostics < (Error ? 64 : 48))
    {
        Slot = &Diagnostics[NumDiagnostics++];
        Slot->Count = 0;
        Slot->Error = Error;
        Slot->First = Clock();
        Slot->Category = Category;
        FCString::Strncpy(Slot->Message,FCString::Strlen(V)>256 ? TEXT("[redacted]") : V,257);
    }
    if (Slot) { Slot->Last = Clock(); ++Slot->Count; }
    else ++Overflow;
    Mutex.Unlock();
}

void FRecorder::Ensure(const ANSICHAR*,const ANSICHAR*,int32,const TCHAR*,const TCHAR*) { if (DiagnosticsEnabled.load()) ++Ensures; }

#if UE_VERSION_OLDER_THAN(5, 8, 0)
// Count once per process failure even when the dump is suppressed or repeated.
void FRecorder::CountEnsures()
{
    const SIZE_T Now=FDebug::GetNumEnsureFailures();
    Ensures+=int32(Now-LastEnsureCount);
    LastEnsureCount=Now;
}
#endif

void FRecorder::Drain()
{
    if (!UObjectInitialized()) return;
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    if (bHooks) CountEnsures();
#endif
    Drop(TEXT("diagnostics"),Overflow.exchange(0));
    const int32 Count = Ensures.exchange(0);
    if (Count)
    {
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        auto E = Make(TEXT("diagnostics"),TEXT("ensure"),TEXT("process_counter"));
#else
        auto E = Make(TEXT("diagnostics"),TEXT("ensure"),TEXT("process_delegate"));
#endif
        E.Count = Count;
        E.Last = E.Time;
        Add(MoveTemp(E));
    }
    if (!Mutex.TryLock()) return;
    const int32 N = NumDiagnostics;
    if (!N) { Mutex.Unlock(); return; }
    FDiagnostic Local[64];
    for (int32 I=0; I<N; ++I) Local[I] = Diagnostics[I];
    NumDiagnostics = 0;
    Mutex.Unlock();
    for (int32 I=0; I<N; ++I)
    {
        const auto& D = Local[I];
        auto E = Make(TEXT("diagnostics"), D.Error ? TEXT("error") : TEXT("warning"), TEXT("process_log"));
        E.Time = D.First;
        E.Last = D.Last;
        E.Count = D.Count;
        E.Detail = MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("category"),D.Category.ToString());
        E.Detail->SetStringField(TEXT("message"),SanitizedError(D.Message));
        E.Detail->SetStringField(TEXT("tick_quality"),TEXT("drain_time"));
        Add(MoveTemp(E));
    }
}

void FRecorder::Script(const UObject* Context, const FFrame& Stack, const FBlueprintExceptionInfo& Info)
{
    if (!DiagnosticsEnabled.load()) return;
    const TCHAR* Type = PawnWireScriptFault(Info.GetType());
    if (!Type || !IsInGameThread() || !IsValid(Context)) return;
    auto* Origin=Context->GetWorld();
    FString PeerWorld;
    if(World.IsValid() && World->GetNetMode()!=NM_Standalone && PeerId) PeerWorld=PeerId(Origin);
    if(Origin!=World.Get() && PeerWorld.IsEmpty()) return;
    if (++FrameBudget > 32) { Drop(TEXT("diagnostics")); return; }
    auto E = Make(TEXT("diagnostics"),TEXT("blueprint"),TEXT("script_exception"));
    E.Detail = Identity(Context);
    if(!PeerWorld.IsEmpty()) E.Detail->SetStringField(TEXT("WorldId"),PeerWorld);
    E.Detail->SetStringField(TEXT("scope"),TEXT("world"));
    E.Detail->SetStringField(TEXT("type"),Type);
    E.Detail->SetStringField(TEXT("message"),SanitizedError(Info.GetDescription().ToString()));
    FValues Calls;
    for (const FFrame* F = &Stack; F && Calls.Num() < 5; F = F->PreviousFrame)
        Calls.Add(MakeShared<FJsonValueString>(GetNameSafe(F->Node).Left(96)));
    E.Detail->SetArrayField(TEXT("calls"), Calls);
    Add(MoveTemp(E));
}

// Enumeration checks the envelope only. It cannot establish payload integrity or ownership.
static bool LibraryFormat(const FData& M,double Seconds,FDateTime& Saved)
{
    const double Schema=M->GetNumberField(TEXT("schema"));
    if (Schema==1 || Schema==2 || Schema==3 || Schema==NormalClipSchema)
        return !M->HasField(TEXT("recovery"));
    auto Number=[](const FData& Object,const TCHAR* Name,double& Value) {
        return Object->HasTypedField<EJson::Number>(Name) && Object->TryGetNumberField(Name,Value) &&
            FMath::IsFinite(Value) && Value>=0 && Value<=4503599627370495.;
    };
    const FData* Recovery=nullptr;
    double Drops=0;
    if (Schema!=RecoveredClipSchema || !Number(M,TEXT("duration"),Seconds) || !Number(M,TEXT("drops"),Drops) ||
        Drops!=double(int64(Drops)) || !M->TryGetObjectField(TEXT("recovery"),Recovery) || !*Recovery ||
        Field(M,TEXT("ended_early"))!=TEXT("interrupted") || M->HasField(TEXT("saved_utc")) ||
        !FDateTime::ParseIso8601(*Field(M,TEXT("recovered_utc")),Saved)) return false;
    const auto& R=*Recovery;
    const FString Source=Field(R,TEXT("source"));
    const bool Manual=Source==TEXT("manual"), Save=Source==TEXT("f9");
    const FString Mode=Field(M,TEXT("mode"));
    if (Mode!=TEXT("Manual") && Mode!=TEXT("Full") && Mode!=TEXT("Lite") && Mode!=TEXT("Custom")) return false;
    const FValues* Rejected=nullptr;
    double Origin=0,Through=0;
    bool Missing=false;
    if ((!Manual && !Save && Source!=TEXT("history")) || Manual!=(Mode==TEXT("Manual")) ||
        !R->HasTypedField<EJson::Boolean>(TEXT("missing_end")) || !R->TryGetBoolField(TEXT("missing_end"),Missing) ||
        !Missing || !R->HasTypedField<EJson::Null>(TEXT("missing_duration_s")) ||
        Field(R,TEXT("termination"))!=TEXT("unknown") ||
        !Number(R,TEXT("verified_through_s"),Through) || Through!=Seconds ||
        !Number(R,TEXT("retained_from_s"),Origin) || Origin<0 || ((Save || Manual) && Origin!=0) ||
        (Origin+Through)*1e6>4503599627370495. || !R->TryGetArrayField(TEXT("rejected"),Rejected) ||
        Rejected->Num()>4 || M->GetArrayField(TEXT("blocks")).IsEmpty() ||
        M->GetArrayField(TEXT("blocks")).Num()>12000) return false;
    const FData* Evidence=nullptr;
    const FValues *Recent=nullptr,*Changes=nullptr;
    if (!R->TryGetObjectField(TEXT("evidence"),Evidence) || (*Evidence)->Values.Num()!=2 ||
        !(*Evidence)->TryGetArrayField(TEXT("recent"),Recent) || Recent->Num()>64 ||
        !(*Evidence)->TryGetArrayField(TEXT("changes"),Changes) || Changes->Num()>16) return false;
    bool HasRows=false;
    for (const auto& Value:M->GetArrayField(TEXT("blocks")))
    {
        const FData* Block=nullptr;
        double From=0,To=0,Count=0;
        if (!Value->TryGetObject(Block) || !*Block || !Number(*Block,TEXT("from"),From) ||
            !Number(*Block,TEXT("to"),To) || From>To || To>Through ||
            !Number(*Block,TEXT("n"),Count) || Count!=double(int64(Count))) return false;
        HasRows|=Count>0;
    }
    if (!HasRows) return false;
    for (const auto& Entry:*Rejected)
    {
        const FData* Region=nullptr;
        if (!Entry->TryGetObject(Region) || !*Region || (*Region)->Values.Num()!=2) return false;
        const FString State=Field(*Region,TEXT("state")), Reason=Field(*Region,TEXT("reason"));
        if (State==TEXT("damaged"))
        {
            if (Reason!=TEXT("checksum") && Reason!=TEXT("length") && Reason!=TEXT("compression") &&
                Reason!=TEXT("schema") && Reason!=TEXT("semantic") && Reason!=TEXT("header")) return false;
        }
        else if (State!=TEXT("uncommitted") || (Reason!=TEXT("no_checkpoint") &&
                 Reason!=TEXT("torn_checkpoint") && Reason!=TEXT("after_damage"))) return false;
    }
    if (Save)
    {
        const FString Press=Field(R,TEXT("press"));
        if (Press==TEXT("verified"))
        {
            double At=0,Marker=0,Requested=0,Actual=0;
            return Number(M,TEXT("save"),At) && At<=Through &&
                Number(M,TEXT("marker_seq"),Marker) && Marker>0 && Marker==double(int64(Marker)) &&
                Number(M,TEXT("tail_requested"),Requested) && Number(M,TEXT("tail_actual"),Actual) &&
                Actual<=Requested && Actual<=Through &&
                FMath::RoundToInt64(At*1e6)+FMath::RoundToInt64(Actual*1e6)==FMath::RoundToInt64(Through*1e6);
        }
        if (Press!=TEXT("before_press") && Press!=TEXT("unverified") && Press!=TEXT("post_play")) return false;
    }
    else
    {
        const FValues* Ends=nullptr;
        if (!R->TryGetArrayField(TEXT("checkpoint_ends_us"),Ends) || Ends->IsEmpty() || Ends->Num()>5) return false;
        double Previous=0;
        for (const auto& End:*Ends)
        {
            double Value=0;
            if (End->Type!=EJson::Number || !End->TryGetNumber(Value) || Value<Previous ||
                Value>4503599627370495. || Value!=double(int64(Value))) return false;
            Previous=Value;
        }
        if (Journal::InSeconds(int64(Previous))!=Through) return false;
    }
    return M->HasTypedField<EJson::Null>(TEXT("save")) && !M->HasField(TEXT("marker_seq")) &&
        (!M->HasField(TEXT("tail_requested")) || M->HasTypedField<EJson::Null>(TEXT("tail_requested"))) &&
        (!M->HasField(TEXT("tail_actual")) || M->HasTypedField<EJson::Null>(TEXT("tail_actual")));
}

TArray<FReceipt> FRecorder::ReadLibrary()
{
    TArray<FReceipt> Items;
    TArray<FString> Dirs;
    const FString Root = FClipWriter::Directory();
    IFileManager::Get().FindFiles(Dirs, *(Root/TEXT("*")),false,true);
    for (const FString& Id : Dirs)
    {
        if (Id.Len()!=16 || !Algo::AllOf(Id, [](TCHAR C){return FChar::IsHexDigit(C);})) continue;
        FString Text;
        const FString Path = Root / Id / TEXT("manifest.json");
        if (IFileManager::Get().FileSize(*Path)>8*1024*1024 || !FFileHelper::LoadFileToString(Text,*Path)) continue;
        FData Data;
        double Seconds = 0, Loss = 0;
        FDateTime Saved;
        if (ReadJson(Text,Data) && Field(Data,TEXT("project")) == FApp::GetProjectName() &&
            Field(Data,TEXT("id"))==Id && Data->HasTypedField<EJson::Array>(TEXT("blocks")) &&
            Data->HasTypedField<EJson::Number>(TEXT("schema")) &&
            Data->TryGetNumberField(TEXT("duration"),Seconds) && Data->TryGetNumberField(TEXT("drops"),Loss) &&
            LibraryFormat(Data,Seconds,Saved))
        {
            const bool Recovered=Data->HasField(TEXT("recovery"));
            if (!Recovered && !FDateTime::ParseIso8601(*Field(Data,TEXT("saved_utc")),Saved))
                Saved = IFileManager::Get().GetTimeStamp(*Path);
            FReceipt Item{Id, {}, {}, Saved, Data->HasTypedField<EJson::Object>(TEXT("network"))};
            Item.bRecovered=Recovered;
            Item.Describe(Data);
            auto& Files = IFileManager::Get();
            const FString Shared = Root / Id / TEXT("shared.json");
            const FString Withdrawn = Root / Id / TEXT("withdrawn.json");
            if (Files.FileExists(*Shared)) Item.Access = EClipAccess::Shared;
            else if (Files.FileExists(*Withdrawn)) Item.Access = EClipAccess::Withdrawn;
            if (Item.Access != EClipAccess::Private)
            {
                const FString& PolicyPath = Item.Access == EClipAccess::Shared ? Shared : Withdrawn;
                FString PolicyText;
                FData Policy;
                Item.bPolicyReadable = Files.FileSize(*PolicyPath) <= 16*1024 &&
                    FFileHelper::LoadFileToString(PolicyText, *PolicyPath) &&
                    ReadJson(PolicyText, Policy) &&
                    Policy->TryGetStringField(TEXT("note"), Item.Note) &&
                    Policy->TryGetStringField(TEXT("exclude"), Item.Exclusions) &&
                    Item.Note.Len() <= 512 && Item.Exclusions.Len() <= 256;
            }
            Items.Add(MoveTemp(Item));
        }
    }
    Items.Sort([](const FReceipt& A, const FReceipt& B){
        return A.SavedUtc == B.SavedUtc ? A.Id < B.Id : A.SavedUtc > B.SavedUtc;
    });
    return Items;
}

void FRecorder::FindInterrupted()
{
    if (!Reopening)
        Reopening=MakeShared<Recovery::FReview>(FClipWriter::Directory(),Journal::ProjectIdentity());
}

// A recovered clip is granted as the published pair only: no work file is left beside it, its manifest still passes
// and the data is as long as the manifest says. The caller holds the store and has seen that the journal is gone.
static bool RecoveredPair(const FString& Dir,const FString& Id)
{
    const FString Folder=FPaths::ConvertRelativePathToFull(Dir);
    Storage::Inventory Files;
    if (!Storage::Plain(*Folder) || Storage::List(*Folder,Files)!=Storage::Result::Ok) return false;
    for (const auto& Pair:Files)
        if (Pair.Key!=TEXT("manifest.json") && Pair.Key!=TEXT("blocks.bin") && Pair.Key!=TEXT("shared.json") &&
            Pair.Key!=TEXT("shared.json.part") && Pair.Key!=TEXT("withdrawn.json")) return false;
    const FString Manifest=Folder/TEXT("manifest.json");
    FString Text;
    FData Data;
    double Seconds=0,Bytes=-1;
    FDateTime Saved;
    return IFileManager::Get().FileSize(*Manifest)<=8*1024*1024 && FFileHelper::LoadFileToString(Text,*Manifest) &&
        ReadJson(Text,Data) && Field(Data,TEXT("id"))==Id && Field(Data,TEXT("project"))==FApp::GetProjectName() &&
        Data->HasTypedField<EJson::Array>(TEXT("blocks")) && Data->HasTypedField<EJson::Number>(TEXT("schema")) &&
        Data->TryGetNumberField(TEXT("duration"),Seconds) && Data->HasField(TEXT("recovery")) &&
        LibraryFormat(Data,Seconds,Saved) && Data->TryGetNumberField(TEXT("data_bytes"),Bytes) &&
        Bytes==double(IFileManager::Get().FileSize(*(Folder/TEXT("blocks.bin"))));
}

bool FRecorder::Share(const FString& Id, bool Grant, const FString& Note, const FString& Exclude)
{
    auto* Item = Library.FindByPredicate([&](const FReceipt& R){return R.Id == Id;});
    if (Removing.Contains(Id) || !Item) return false;
    const FString Dir = FClipWriter::Directory()/Id;
    Storage::Guard Lock(*FPaths::ConvertRelativePathToFull(FClipWriter::Directory()));
    if (!Lock.Locked || !Storage::Missing(*(Dir/TEXT("journal.bin")))) return false;
    const FString Path = Dir/TEXT("shared.json");
    const FString Withdrawn = Dir/TEXT("withdrawn.json");
    auto& Files = IFileManager::Get();
    if (!Grant)
    {
        // Only shared.json authorizes reads. Keep the policy locally for explicit restoration.
        if (!Files.Move(*Withdrawn, *Path, true)) return false;
        ++LibraryRevision;
        Item->Access = EClipAccess::Withdrawn;
        return true;
    }
    // A catalog entry alone cannot authorize a recovered grant.
    if (Item->bRecovered && !RecoveredPair(Dir,Id)) return false;
    TArray<FString> Names;
    Exclude.ParseIntoArray(Names,TEXT(","),true);
    const TArray<FString> Known = {TEXT("diagnostics"),TEXT("objects"),TEXT("anim"),TEXT("fx"),TEXT("markers"),TEXT("contacts"),TEXT("input"),TEXT("actions"),TEXT("motion"),TEXT("keys"),TEXT("state"),TEXT("actors"),TEXT("aim"),TEXT("environment"),TEXT("gas"),TEXT("visuals"),TEXT("adapters"),TEXT("peers"),TEXT("peer_input")};
    for (const auto& Name : Names) if (!Known.Contains(Name.TrimStartAndEnd().ToLower())) return false;
    if (Exclude.Len()>256 || Note.Len()>512) return false;
    auto Policy = MakeShared<FJsonObject>();
    Policy->SetStringField(TEXT("note"),Note);
    Policy->SetStringField(TEXT("exclude"),Exclude);
    Policy->SetStringField(TEXT("revision"),Token());
    FString Out;
    auto W = TJsonWriterFactory<>::Create(&Out);
    const FString Temp = Path + TEXT(".part");
    if (!FJsonSerializer::Serialize(Policy,W) ||
        !FFileHelper::SaveStringToFile(Out,*Temp,FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM) ||
        !Files.Move(*Path,*Temp)) return false;
    Files.Delete(*Withdrawn,false);
    ++LibraryRevision;
    Item->Access = EClipAccess::Shared;
    Item->Note = Note;
    Item->Exclusions = Exclude;
    Item->bPolicyReadable = true;
    return true;
}

#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
#include "RecorderSmoke.inl"
#include "RecoveryTrial.inl"
#include "KillRecord.inl"
#endif
}
