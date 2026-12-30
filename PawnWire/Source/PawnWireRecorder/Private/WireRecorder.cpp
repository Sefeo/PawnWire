// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRecorder.h"
#if WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"
#include "Components/BoxComponent.h"
#endif
#include "Interfaces/IPluginManager.h"
#if PW_TEST_HOST
#include "TestBlocker.h"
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
    if (++Owner->FrameBudget > 20) { Owner->Drop(TEXT("actors")); return; }
    auto E = Owner->Make(TEXT("actors"),TEXT("hit"),TEXT("callback"));
    E.Detail = MakeShared<FJsonObject>();
    E.Detail->SetStringField(TEXT("object"),GetNameSafe(Self));
    E.Detail->SetStringField(TEXT("other"),GetNameSafe(Other));
    FSample::Vector(E.Detail,TEXT("impact"),Info.ImpactPoint);
    Owner->Add(MoveTemp(E));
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
static constexpr int32 DetailBytes = 6144;
static constexpr int32 DetailBudget = 1800*1024;
static constexpr int32 MiB = 1024*1024;
static double Clock() { return FPlatformTime::Seconds(); }
static FString ModeName(EHistory Mode)
{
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

void FRecorder::Drop(FName Track, int32 Count, FName Reason)
{
    if (Count <= 0 || !Current) return;
    Drops += Count;
    LastLoss = Clock();
    Current->Lost.FindOrAdd(Track) += Count;
    Current->LossWindows.FindOrAdd(Track).Include(Reason, LastLoss, LastLoss);
}

int32 FRecorder::Add(FObservation E)
{
    if (!Current || !Enabled()) return INDEX_NONE;
    // Reserve capacity for markers and diagnostics even in a debris storm.
    const bool Critical = E.Track == TEXT("markers") || E.Track == TEXT("diagnostics");
    // Process log rows have three short strings. Retain the conservative estimate for arbitrary objects.
    const int32 Extra = !E.Detail ? 0 : E.Source==TEXT("process_log") ?
        1024 + 2*(Field(E.Detail,TEXT("category")).Len()+Field(E.Detail,TEXT("message")).Len()) : DetailBytes;
    if (Current->Rows.Num() >= (Critical ? 4096 : 3968) || Current->Bytes + Extra > (Critical ? 2*MiB : DetailBudget))
    {
        Drop(E.Track, 1, Current->Rows.Num() >= (Critical ? 4096 : 3968) ? TEXT("block_rows") : TEXT("block_bytes"));
        return INDEX_NONE;
    }
    Current->Bytes += Extra;
    if (!E.Seq) E.Seq = ++Sequence;
    if (OnEvidence && (E.Track==TEXT("contacts") || E.Track==TEXT("anim") || E.Track==TEXT("fx")))
        OnEvidence(E);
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

void FRecorder::Evict(double Now)
{
    int64 Mem = 0;
    for (const auto& B : History) Mem += B->Cost();
    while (History.Num() && (History[0]->End <= Now - 30 || Mem > (World.IsValid() && World->GetNetMode()!=NM_Standalone ? 36 : 60) * MiB))
    {
        Mem -= History[0]->Cost();
        Begin = History[0]->End;
        History.RemoveAt(0,1,EAllowShrinking::No);
    }
}

void FRecorder::Seal(double Now)
{
    bSealRejected = false;
    if (Current && (Current->Rows.Num() || Current->Lost.Num()))
    {
        Current->End = Now;
        Current->Charge.Pool = Writer.Budget;
        while (!Current->Charge.Grow(Current->Cost()))
        {
            if (History.IsEmpty())
            {
                // All remaining blocks are pinned. Never publish a truncated
                // manual clip or a rolling save with its marker missing.
                bSealRejected = true;
                if (Manual) Writer.FailCapacity(Manual);
                for (const auto& C : Saving) Writer.FailCapacity(C);
                Drops += Current->Rows.Num();
                LastLoss = Begin = Now;
                Message=TEXT("Capture budget full. Wait for pending saves.");
                break;
            }
            Begin = History[0]->End;
            History.RemoveAt(0,1,EAllowShrinking::No);
        }
        if (!bSealRejected)
        {
            if (Mode != EHistory::Off) History.Add(Current);
            if (Manual) Writer.Write(Manual, Current, Now);
            for (const auto& C : Saving) Writer.Write(C, Current, FMath::Min(Now,C->Mark+C->Tail));
        }
    }
    ++ReportBlock; // Never extend a row after its chunk is sealed.
    Probes.TravelRows=0;
    RecentContacts.Reset();
    LastSample = 0;
    Current.Reset();
    if (Enabled())
    {
        Current = MakeShared<FChunk>();
        Current->Possession=Possession;
        Current->NoBody=!CapturedBody.IsValid();
        Current->Generic=CapturedBody.IsValid() && !Player.IsValid();
        Current->Rows.Reserve(512);
        Current->Start = Now;
        Current->Held = Held;
        Current->Keys = Probes.Held;
        for (const auto& Axis:Probes.Previous)
            if (Axis.Value!=0) Current->Pad.Add(Axis.Key,Axis.Value);
    }
    Evict(Now);
}

void FRecorder::Clear()
{
    Current.Reset();
    History.Reset();
    TagSamples.Reset();
    ReportSeats.Reset();
    Held.Reset();
    RecentContacts.Reset();
    Blocker.Reset();
    Begin = Ended = LastSample = LastBind = 0;
    Peak = Samples = Drops = LastLoss = 0;
}

void FRecorder::Hooks(bool Enable)
{
    if (bHooks == Enable) return;
    bHooks = Enable;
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
        GLog->RemoveOutputDevice(this);
        FBlueprintCoreDelegates::OnScriptException.RemoveAll(this);
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        CountEnsures();
#else
        FCoreDelegates::OnEnsureFailed.RemoveAll(this);
#endif
        Probes.Flush(*this,TEXT("end"));
        Unbind();
        Listener->Owner = nullptr;
        Listener.Reset();
        Drain();
    }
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
        Probes.Flush(*this,TEXT("possession"));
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
        if (bKeys) Add(Make(TEXT("keys"),TEXT("reset"),TEXT("mapping")));
        Add(Make(TEXT("actions"),TEXT("reset"),TEXT("mapping")));
    }
    if (!Body && Possession) InputFocus(PrivateInput());
}

void FRecorder::Leave()
{
    if (!World.IsValid() && !World.IsStale()) return;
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

void FRecorder::SetMode(EHistory New)
{
    if (Manual || New == Mode) return;
    ReportActive=false;
    if (Current && World.IsValid())
    {
        Hooks(false);
        Close(Clock());
    }
    Clear();
    Mode = New;
    Message.Reset();
}

TSharedPtr<FClip> FRecorder::NewClip(double Start)
{
    auto C = MakeShared<FClip>();
    C->Metadata.Pool = Writer.Budget;
    C->Id = Token().Left(16).ToLower();
    LastId = C->Id;
    C->Root = FClipWriter::Directory() / C->Id;
    C->Project = FApp::GetProjectName();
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
    C->Start = Start;
    C->InitialLoss = Drops;
    ++Pending;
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
    if (Manual) { Complete(Manual,Now); Manual.Reset(); }
    for (auto& C : Saving) Complete(C,FMath::Min(Now,C->Mark+C->Tail));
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
        Probes.Flush(*this,TEXT("record_stop"));
        Manual->Press = Clock();
        Manual->MarkerSeq = Mark(TEXT("stop"));
        Snapshot(Blocker.Get(), TEXT("stop"),Manual->MarkerSeq);
        Snapshot(Player.Get(), TEXT("stop"),Manual->MarkerSeq);
        if (Mode == EHistory::Off) Hooks(false);
        else Drain();
        const double Now = Clock();
        Seal(Now);
        Complete(Manual,Now);
        Manual.Reset();
        if (Mode == EHistory::Off) Clear();
    }
    else if (Pending < 4)
    {
        if (Current) { Probes.Flush(*this,TEXT("boundary")); Seal(Clock()); }
        Manual = NewClip(Clock());
        Manual->Mode = TEXT("Manual");
        Manual->Detail = TEXT("Full");
        ++CaptureEpoch;
        TagSamples.Reset();
        ReportSeats.Reset();
        // Never carry a pre-record position into the first movement interval.
        for (auto& T:Probes.Travel) T.Time=-1;
        if (!Current)
        {
            Writer.BeginSession();
            Begin = Manual->Start;
            Seal(Begin);
            Hooks(true);
        }
        Probes.Baseline = 0;
        Probes.Visuals.Reset();
        Mark(TEXT("record"));
    }
}

void FRecorder::Save()
{
    PW_SPAN(SavePrep);
    PW_RECORDER_MEMORY();
    if (!CanSave()) return;
    const double Press = Ended ? Ended : Clock();
    int64 Marker = 0;
    if (InPlay())
    {
        Drain();
        Probes.Flush(*this,TEXT("save"));
        Marker = Mark(TEXT("save"));
        if (!Marker)
        {
            Message=TEXT("Clip not saved. Marker capacity exhausted.");
            return;
        }
        Snapshot(Blocker.Get(),TEXT("save"),Marker);
        Snapshot(Player.Get(),TEXT("save"),Marker);
    }
    const double Now = Ended ? Ended : Clock();
    Seal(Now);
    if (bSealRejected || History.IsEmpty()) { LastId.Reset(); return; }
    auto C = NewClip(FMath::Max(Begin,Press-30));
    C->Press = Press;
    C->MarkerSeq = Marker;
    C->Mark = Press;
    C->Tail = bTail && !Ended ? 3 : 0;
    if (!Writer.WriteHistory(C,History,Now))
    {
        --Pending;
        LastId.Reset();
        Message=TEXT("Clip not saved. Save queue full. Wait for pending saves and try again.");
        return;
    }
    if (C->Tail) Saving.Add(C);
    else Complete(C,Now);
}

FString FRecorder::Summary() const
{
    if (!Enabled()) return Pending ? TEXT("Off | saving") : TEXT("Off");
    int64 Bytes = Writer.Queued();
    for (const auto& B : History) Bytes += B->Bytes + B->Rows.GetAllocatedSize();
    if (Current) Bytes += Current->Bytes + Current->Rows.GetAllocatedSize();
    const double Seconds = Begin ? FMath::Clamp((Ended ? Ended : Clock()) - FMath::Max(Begin,LastLoss),0.,30.) : 0;
    double Total = 0;
    const int32 N = int32(FMath::Min<int64>(Samples,256));
    for (int I=0; I<N; ++I) Total += Cost[I];
    return FString::Printf(TEXT("%s%s %.1fs | %.1f MiB | %.3f ms | %lld drops%s"),
        Manual ? TEXT("REC ") : TEXT(""), *ModeName(FullCapture() ? EHistory::Full : Mode), Manual ? Clock()-Manual->Start : Seconds,
        double(Bytes)/MiB, N ? Total/N/1000 : 0, Drops, Pending > int32(Manual.IsValid()) ? TEXT(" saving") : TEXT(""));
}

void FRecorder::RemoveClips(const TSet<FString>& Ids)
{
    if (!Removing.IsEmpty()) return;
    for (const auto& Item : Library) if (Ids.Contains(Item.Id)) Removing.Add(Item.Id);
    if (!Removing.IsEmpty()) Writer.Remove(Removing.Array());
}

void FRecorder::Update()
{
    PW_RECORDER_MEMORY();
    TArray<FString> Done;
    if (Writer.ReceiveRemoved(Done))
    {
        Library.RemoveAll([&](const FReceipt& Item){return Done.Contains(Item.Id);});
        Message = FString::Printf(TEXT("Removed %d of %d clips"),Done.Num(),Removing.Num());
        if (Done.Num()!=Removing.Num()) Message += TEXT(". Some files could not be removed.");
        Removing.Reset();
    }
    FReceipt R;
    while (Writer.Receive(R))
    {
        --Pending;
        Message = R.Error.IsEmpty() ? TEXT("Saved ") + FText::AsDateTime(R.SavedUtc,TEXT("HH:mm:ss")).ToString() + TEXT("  ") + R.Id : R.Error;
        if (R.Error.IsEmpty())
        {
            Library.RemoveAll([&](const FReceipt& Item){return Item.Id == R.Id;});
            Library.Insert(R,0);
        }
    }
    const double Now = Clock();
    if (Ended && Now-Ended > 60) Clear();
    if (!Current || Ended) return;
    FrameBudget = 0;
    Drain();
    if (World.IsValid() && World->IsPaused() != bPaused)
    {
        bPaused = World->IsPaused();
        ReportSeats.Reset();
        Mark(bPaused ? TEXT("pause") : TEXT("resume"));
    }
    if (Now-Current->Start >= 2) Seal(Now);
    for (int32 I = Saving.Num()-1; I>=0; --I)
    {
        auto C = Saving[I];
        if (Now >= C->Mark+C->Tail)
        {
            Seal(Now);
            Complete(C,C->Mark+C->Tail);
            Saving.RemoveAt(I);
        }
    }
}

void FRecorder::Shutdown()
{
    Leave();
    Hooks(false);
    Writer.Shutdown();
}

void FRecorder::Unbind()
{
    Probes.Stop(*this);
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
    return FJsonValue::CompareEqual(*A,*B);
}

static bool SameFields(const FData& A,const FData& B)
{
    if (!A || !B) return A==B;
    if (A->Values.Num()!=B->Values.Num()) return false;
    auto It=B->Values.CreateConstIterator();
    for (const auto& Pair:A->Values)
    {
        if (It.Key()!=Pair.Key || !SameValue(It.Value(),Pair.Value)) return false;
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
    TickReports=Enable;
    ResetReportSession();
    if (!Enable) { SparseNames.Reset(); SparseSeats.Reset(); }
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
    if (!FullCapture() || !InPlay() || CaptureReports().IsEmpty() || (!ReportActive && !ReportGap)) return TEXT(" [Tick: armed]");
    return ReportGap ? TEXT(" [Tick: gaps]") : TEXT(" [Tick: active]");
}

void FRecorder::ObserveReports(APawn& Pawn,const FString& Id,const FString& Seat,int64 TickNumber,bool Blocked)
{
    PW_SPAN(Reports);
    const auto& Sources=CaptureReports();
    if (!Current || Ended || !FullCapture() || Sources.IsEmpty()) return;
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
        Drop(TEXT("adapters"));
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
    if (!FullCapture() || FAdapters::Capabilities().IsEmpty()) return;
    for (const auto& Pair:FAdapters::Capabilities())
    {
        const auto& C=Pair.Value;
        const bool Poll=C.bRecordLocal && C.Query && C.Kind==TEXT("fact") && C.Args.IsEmpty() &&
            (Seat==TEXT("standalone") || C.bMultiplayer);
        if ((!Poll && C.CaptureTags.IsEmpty()) || C.CaptureTags.Num()>7 || FAdapters::ResolveCapability(C.Name)!=&C) continue;
        auto E=Make(TEXT("adapters"),TEXT("fact"),TEXT("adapter"));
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
                Drop(TEXT("adapters"));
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
    if (FullCapture() && !CaptureReports().IsEmpty())
        ObserveReports(Body,Generation,TEXT("standalone"),Tick,Probes.bPrivate);
    SampleLocalFacts(Body,Generation,TEXT("standalone"),Tick);
    if (Pawn && Now - LastBind > .25)
    {
        LastBind = Now;
        Probes.Components(*this);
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
        TInlineComponentArray<UFXSystemComponent*> Components;
        Pawn->GetComponents(Components);
        for (const auto& T : Probes.Actors)
        {
            if (!T.Actor.IsValid()) continue;
            TInlineComponentArray<UFXSystemComponent*> Extra;
            T.Actor->GetComponents(Extra);
            Components.Append(Extra);
        }
        TArray<UFXSystemComponent*> WorldFX;
        Probes.Presentation(*this,WorldFX);
        Components.Append(WorldFX);
        for (auto* FX : Components)
        {
            if (Systems.Num() == 16) break;
            if (!FX || Systems.Contains(FX)) continue;
            Systems.Add(FX);
            CompletionHook(FX,Listener.Get(),true);
            FX->OnComponentActivated.AddUniqueDynamic(Listener.Get(),&UCaptureListener::ActivateFX);
            FX->OnComponentDeactivated.AddUniqueDynamic(Listener.Get(),&UCaptureListener::DeactivateFX);
            Effect(FX,FX->IsActive() ? TEXT("already_active") : TEXT("bound"));
        }
    }
    if (PC->PlayerInput!=Catalog.Owner.Get() && (Catalog.Owner.IsValid() || !Held.IsEmpty()))
    {
        Held.Reset();
        Add(Make(TEXT("actions"),TEXT("reset"),TEXT("owner_changed")));
        Drop(TEXT("actions"));
    }
    else if (!Probes.bPrivate && Catalog.Owner.IsValid())
    {
        const auto& Duplicates=Catalog.AmbiguousNames;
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
        if (!Duplicates.IsEmpty()) Drop(TEXT("actions"));
        for (const auto& B : Catalog.Actions)
        {
            if (!B.Asset.IsValid()) continue;
            const FName Name = B.Asset->GetFName();
            if (Duplicates.Contains(Name) || !Catalog.Owner->FindActionInstanceData(B.Asset.Get())) continue;
            const FVector Value = Catalog.Owner->GetActionValue(B.Asset.Get()).Get<FVector>();
            if (Held.FindRef(Name).Equals(Value, .0001)) continue;
            if (Held.Num() >= 64 && !Held.Contains(Name)) { Drop(TEXT("actions")); continue; }
            if (Held.FindRef(Name).IsNearlyZero() != Value.IsNearlyZero() && B.Type == EInputActionValueType::Boolean)
                Probes.bEdge = true;
            Held.Add(Name, Value);
            auto E = Make(TEXT("actions"),TEXT("value"),TEXT("tick_end"));
            E.Action = Name;
            E.Position = Value;
            Add(MoveTemp(E));
        }
    }
    FVector Eye;
    FRotator Rotation;
    PC->GetPlayerViewPoint(Eye, Rotation);
    const FVector Pos = Body.GetActorLocation(), Look = Rotation.Vector();
    if (FullCapture() || !LastSample || Now - LastSample >= .2 || !Pos.Equals(LastPos,.5) || !Look.Equals(LastLook,.002))
    {
        auto E = Make(TEXT("motion"), TEXT("sample"), TEXT("tick_end"));
        E.Position = LastPos = Pos;
        E.Look = LastLook = Look;
        E.Eye = Eye;
        E.Fov = PC->PlayerCameraManager ? PC->PlayerCameraManager->GetFOVAngle() : 0;
        E.HasVelocity=ReadPawnVelocity(Body,E.Velocity);
        E.HasGround=Pawn!=nullptr;
        if (Pawn) E.Grounded = Pawn->GetCharacterMovement()->IsMovingOnGround();
        Add(MoveTemp(E));
        LastSample = Now;
    }
    const double Time = (Clock()-Now)*1e6;
    Peak = FMath::Max(Peak,Time);
    Cost[Samples++ % 256] = Time;
}

void FRecorder::Snapshot(UObject* O, FName Reason, int64 Related)
{
    if (!IsValid(O)) return;
    auto E = Make(TEXT("objects"), Reason, TEXT("game_thread"));
    auto D = E.Detail = InspectObject(O);
    if (Related) D->SetNumberField(TEXT("related"), Related);
    auto* C = Cast<UPrimitiveComponent>(O);
    Add(MoveTemp(E));
    if (C && C->GetOwner()) Snapshot(C->GetOwner(), Reason, Related);
}

void FRecorder::Contact(AActor* Other, const FHitResult& Hit)
{
    auto* Part = Hit.GetComponent();
    if (!Current || !Part || !Other || !Hit.bBlockingHit) return;
    const double Now = Clock();
    // Keep the most recent contact per surface, including individual mesh instances.
    // The cache contains only indices in the current unsealed chunk.
    auto* Recent = RecentContacts.FindByPredicate([&](const FRecentContact& Entry){
        return Entry.Part.Get() == Part && Entry.Item == Hit.Item && Entry.Normal.Equals(Hit.ImpactNormal, .05);
    });
    AActor* Owner = Part->GetOwner();
    FData ComponentState, OwnerState;
    if (Recent && Now - Current->Rows[Recent->Index].Last < .08)
    {
        const int32 Index = Recent->Index;
        auto& Prev = Current->Rows[Index];
        auto Same = [&](UObject* Object, int32 Offset, FData& State){
            State = InspectObject(Object);
            State->SetNumberField(TEXT("related"), Prev.Seq);
            return FJsonValueObject(State) == FJsonValueObject(Current->Rows[Index + Offset].Detail);
        };
        if (Owner && Current->Rows.IsValidIndex(Index+2) &&
            Same(Part, 1, ComponentState) && Same(Owner, 2, OwnerState))
        {
            ++Prev.Count;
            Prev.Last = Now;
            Blocker = Part;
            return;
        }
    }
    if (++FrameBudget > 6) { Drop(TEXT("contacts"), 1, TEXT("frame_limit")); return; }

    // Admit the contact and both linked snapshots together. Allow at most
    // 80% of the detail budget for incidents, even with moving surfaces.
    const int32 Needed = Owner ? 3 : 2;
    if ((Current->IncidentRows + Needed)*DetailBytes > DetailBudget*4/5)
    {
        Drop(TEXT("contacts"), 1, TEXT("incident_limit"));
        return;
    }
    if (Current->Bytes + Needed*DetailBytes > DetailBudget || Current->Rows.Num()+Needed > 3968)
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
    E.Last = E.Time;
    const int32 Index = Add(MoveTemp(E));
    if (Index == INDEX_NONE) return;
    const int64 Related = Current->Rows[Index].Seq;
    auto Incident = [&](UObject* Object, FData State){
        auto Row = Make(TEXT("objects"), TEXT("incident"), TEXT("game_thread"));
        Row.Detail = State ? State : InspectObject(Object);
        Row.Detail->SetNumberField(TEXT("related"), Related);
        Add(MoveTemp(Row));
    };
    Incident(Part, ComponentState);
    if (Owner) Incident(Owner, OwnerState);
    Current->IncidentRows += Needed;
    if (!Owner) return;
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
    R.Current->IncidentRows = 240;
    Hit.Item = 1;
    R.Contact(Owner, Hit);
    TestEqual(TEXT("No partial group"), Rows.Num(), 9);
    TestTrue(TEXT("Incident limit identified"), R.Current->LossWindows.FindRef(TEXT("contacts")).Reason == TEXT("incident_limit"));
    auto Aim = R.Make(TEXT("aim"), TEXT("camera_candidate"), TEXT("edge"));
    Aim.Detail = Identity(Wall);
    TestTrue(TEXT("Aim still admitted"), R.Add(MoveTemp(Aim)) != INDEX_NONE);
    return true;
}
#endif

void FRecorder::Effect(UActorComponent* C, FName Kind)
{
    if (!IsInGameThread() || !IsValid(C)) return;
    if (++FrameBudget > 24) { Drop(TEXT("fx")); return; }
    auto* FX = Cast<UFXSystemComponent>(C);
    if (!FX) return;
    auto E = Make(TEXT("fx"),Kind,Kind == TEXT("bound") || Kind == TEXT("already_active") ? TEXT("first_observed") : TEXT("callback"));
    E.Detail = Identity(C);
    if (auto* Asset = FX->GetFXSystemAsset()) E.Detail->SetStringField(TEXT("system"),Asset->GetPathName().Left(256));
    E.Detail->SetStringField(TEXT("owner"),GetNameSafe(FX->GetOwner()));
    FSample::Vector(E.Detail,TEXT("pos"),FX->GetComponentLocation());
    E.Detail->SetStringField(TEXT("parent"), GetNameSafe(FX->GetAttachParent()));
    E.Detail->SetStringField(TEXT("socket"), FX->GetAttachSocketName().ToString());
    FSample::Vector(E.Detail,TEXT("scale"),FX->GetComponentScale());
    Add(MoveTemp(E));
}

void FRecorder::Montage(UAnimMontage* M, FName Kind)
{
    if (!IsInGameThread() || !IsValid(M)) return;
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
    if (Verbosity != ELogVerbosity::Warning && Verbosity != ELogVerbosity::Error) return;
    if (!Mutex.TryLock()) { ++Overflow; return; }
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

void FRecorder::Ensure(const ANSICHAR*,const ANSICHAR*,int32,const TCHAR*,const TCHAR*) { ++Ensures; }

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

void FRecorder::LoadLibrary()
{
    Library.Reset();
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
        if (ReadJson(Text,Data) && Field(Data,TEXT("project")) == FApp::GetProjectName() &&
            Field(Data,TEXT("id"))==Id && Data->HasTypedField<EJson::Array>(TEXT("blocks")) &&
            Data->HasTypedField<EJson::Number>(TEXT("schema")) &&
            (Data->GetNumberField(TEXT("schema"))==1 || Data->GetNumberField(TEXT("schema"))==2) &&
            Data->TryGetNumberField(TEXT("duration"),Seconds) && Data->TryGetNumberField(TEXT("drops"),Loss))
        {
            FDateTime Saved;
            if (!FDateTime::ParseIso8601(*Field(Data,TEXT("saved_utc")),Saved))
                Saved = IFileManager::Get().GetTimeStamp(*Path);
            FReceipt Item{Id, {}, {}, Saved, Data->HasTypedField<EJson::Object>(TEXT("network"))};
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
            Library.Add(MoveTemp(Item));
        }
    }
    Library.Sort([](const FReceipt& A, const FReceipt& B){
        return A.SavedUtc == B.SavedUtc ? A.Id < B.Id : A.SavedUtc > B.SavedUtc;
    });
}

bool FRecorder::Share(const FString& Id, bool Grant, const FString& Note, const FString& Exclude)
{
    auto* Item = Library.FindByPredicate([&](const FReceipt& R){return R.Id == Id;});
    if (Removing.Contains(Id) || !Item) return false;
    const FString Dir = FClipWriter::Directory()/Id;
    const FString Path = Dir/TEXT("shared.json");
    const FString Withdrawn = Dir/TEXT("withdrawn.json");
    auto& Files = IFileManager::Get();
    if (!Grant)
    {
        // Only shared.json authorizes reads. Keep the policy locally for explicit restoration.
        if (!Files.Move(*Withdrawn, *Path, true)) return false;
        Item->Access = EClipAccess::Withdrawn;
        return true;
    }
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
    Item->Access = EClipAccess::Shared;
    Item->Note = Note;
    Item->Exclusions = Exclude;
    Item->bPolicyReadable = true;
    return true;
}

#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
#include "RecorderSmoke.inl"
#endif
}
