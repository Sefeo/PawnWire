// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LabOwnership.h"
#include "TestHost.h"
#include "Engine/World.h"
#include "Engine/StaticMeshActor.h"
#include "EngineUtils.h"
#include "Editor.h"
#include "WireLabActor.h"
#include "PawnWireLab.h"
#include "Dom/JsonObject.h"

#if WITH_DEV_AUTOMATION_TESTS
namespace
{
using FProbeActor=APawnWireOwnershipProbe;
struct FLifetime
{
    TSharedPtr<PawnWire::FLabActor> Slot;
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<FProbeActor> Owned;
    FString Events;
    double SampleTime=0, Released=0;
    FDelegateHandle Removal;
    TWeakObjectPtr<FProbeActor> Sentinel;
    bool Dirty=false;
    int32 Before=0, EditorBefore=0;
    TSharedPtr<FJsonObject> Report;
    void Note(const TCHAR* Event)
    {
        if (!Events.IsEmpty()) Events+=TEXT(",");
        Events+=Event;
    }
};
TSharedPtr<FLifetime> Last;

int32 CountProbes(UWorld& W)
{
    int32 N=0;
    for (TActorIterator<FProbeActor> It(&W);It;++It) ++N;
    return N;
}
bool PackageDirty()
{
    return GEditor->GetEditorWorldContext().World()->GetOutermost()->IsDirty();
}
}

TSharedPtr<FJsonObject> PawnWireOwnershipRead(UWorld& W)
{
    if (!Last || Last->World.Get()!=&W) return {};
    auto R=Last->Report;
    if (!Last->Slot) return R->HasField(TEXT("gone")) ? R : nullptr;
    if (Last->Removal.IsValid() && W.GetTimeSeconds()>Last->SampleTime)
    {
        auto* Actor=Last->Slot->Current(W);
        R->SetBoolField(TEXT("ready"),Actor && Actor->HasActorBegunPlay() &&
            Actor->GetWorld()==&W && CountProbes(W)==Last->Before+2);
        Last->Note(TEXT("ready"));
        Last->SampleTime=W.GetTimeSeconds();
        Last->Released=FPlatformTime::Seconds();
        if (Actor)
        {
            Last->Note(TEXT("release"));
            Actor->Destroy(false,false);
        }
        R->SetBoolField(TEXT("intact"),Last->Sentinel.IsValid());
        if (auto* Other=Last->Sentinel.Get()) Other->Destroy(false,false);
        W.RemoveOnActorRemovedFromWorldHandler(Last->Removal);
        Last->Removal.Reset();
    }
    R->SetBoolField(TEXT("allocated"),Last->Slot->WasAllocated());
    R->SetBoolField(TEXT("observed"),Last->Slot->ConfirmedGone());
    R->SetStringField(TEXT("events"),Last->Events);
    R->SetBoolField(TEXT("later"),W.GetTimeSeconds()>Last->SampleTime);
    R->SetNumberField(TEXT("elapsed_ms"),(FPlatformTime::Seconds()-Last->Released)*1000);
    R->SetBoolField(TEXT("gone"),!Last->Owned.IsValid() && CountProbes(W)==Last->Before);
    R->SetBoolField(TEXT("editor_clean"),CountProbes(*GEditor->GetEditorWorldContext().World())==Last->EditorBefore);
    R->SetBoolField(TEXT("dirty_changed"),PackageDirty()!=Last->Dirty);
    if (W.GetTimeSeconds()>Last->SampleTime) Last->Slot.Reset();
    return R;
}

bool PawnWireOwnershipRun(UWorld& W,const FString& Mode,TFunctionRef<FString()> Close)
{
    if (!GEditor || GEditor->PlayWorld!=&W || W.GetNetMode()!=NM_Standalone ||
        W.bIsTearingDown || !W.HasBegunPlay()) return false;
    if (Last && Last->World.Get()==&W && Last->Removal.IsValid()) return false;
    auto Trace=MakeShared<FLifetime>();
    Last=Trace;
    Trace->World=&W;
    Trace->Before=CountProbes(W);
    Trace->EditorBefore=CountProbes(*GEditor->GetEditorWorldContext().World());
    Trace->Dirty=PackageDirty();
    Trace->SampleTime=W.GetTimeSeconds();
    auto R=MakeShared<FJsonObject>();
    Trace->Report=R;
    R->SetStringField(TEXT("status"),TEXT("ok"));
    const FVector Here(0,0,5000);
    FActorSpawnParameters Plain;
    Plain.ObjectFlags=RF_Transient;
    Plain.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    FProbeActor* Sentinel=W.SpawnActor<FProbeActor>(Here,FRotator::ZeroRotator,Plain);
    if (!IsValid(Sentinel)) return false;
    const auto Removed=W.AddOnActorRemovedFromWorldHandler(FOnActorRemovedFromWorld::FDelegate::CreateLambda(
        [Trace](AActor* Actor)
        {
            if (Trace->Owned.Get(true)==Actor) Trace->Note(TEXT("removed"));
        }));
    const bool Block=Mode==TEXT("block");
    const FVector Location=Block ? Here : Here+FVector(500,0,0);
    using PawnWire::FLabActor;
    Trace->Slot=FLabActor::Reserve(W);
    Trace->Note(TEXT("reserve"));
    auto* Spawned=FLabActor::Spawn(Trace->Slot.ToSharedRef(),FProbeActor::StaticClass(),FTransform(Location),
        [Trace,&Mode](AActor& A)
        {
            auto* Probe=CastChecked<FProbeActor>(&A);
            Trace->Owned=Probe;
            Trace->Note(TEXT("pin"));
            Probe->SelfDestruct=Mode==TEXT("self");
            Probe->Observe=[Weak=TWeakPtr<FLifetime>(Trace)](const TCHAR* Event)
            {
                if (auto Live=Weak.Pin()) Live->Note(Event);
            };
        });
    Trace->Note(TEXT("return"));
    R->SetBoolField(TEXT("single_use"),!FLabActor::Spawn(Trace->Slot.ToSharedRef(),
        FProbeActor::StaticClass(),FTransform(Here+FVector(1000,0,0))));
    R->SetBoolField(TEXT("returned"),IsValid(Spawned));
    R->SetBoolField(TEXT("matched"),IsValid(Spawned) && Trace->Owned.Get()==Spawned);
    FProbeActor* Replacement=nullptr;
    if (auto* A=Trace->Owned.Get())
    {
        Trace->Note(TEXT("init"));
        if (Mode==TEXT("replace"))
        {
            Plain.Name=A->GetFName();
            Plain.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Required_ReturnNull;
            const bool Renamed=A->Rename(nullptr,nullptr,REN_DontCreateRedirectors|REN_NonTransactional|REN_DoNotDirty)
                && A->GetFName()!=Plain.Name;
            A->Destroy(false,false);
            if (Renamed) Replacement=W.SpawnActor<FProbeActor>(Location,FRotator::ZeroRotator,Plain);
            R->SetBoolField(TEXT("new_identity"),IsValid(Replacement) && Replacement->GetFName()==Plain.Name &&
                Trace->Owned!=TWeakObjectPtr<FProbeActor>(Replacement));
        }
        if (Mode==TEXT("fail")) Trace->Note(TEXT("failed"));
    }
    Trace->Note(TEXT("callback"));
    R->SetStringField(TEXT("during"),Close());
    Trace->Note(TEXT("unwind"));
    Trace->Released=FPlatformTime::Seconds();
    if (Mode==TEXT("defer"))
    {
        Trace->Sentinel=Sentinel;
        Trace->Removal=Removed;
        return true;
    }
    if (auto* A=Trace->Slot->Current(W))
    {
        Trace->Note(TEXT("release"));
        A->Destroy(false,false);
    }
    R->SetBoolField(TEXT("intact"),IsValid(Sentinel) && (!Replacement || IsValid(Replacement)));
    if (IsValid(Replacement)) Replacement->Destroy(false,false);
    Sentinel->Destroy(false,false);
    W.RemoveOnActorRemovedFromWorldHandler(Removed);
    return Mode!=TEXT("fail");
}
// Independent of the Lab slots and the project's inventory. First query in
// each PIE world establishes the set of meshes that must survive every case.
TSharedPtr<FJsonObject> PawnWireLabMeshes(UWorld& W)
{
    static TWeakObjectPtr<UWorld> Origin;
    static TSet<TWeakObjectPtr<AStaticMeshActor>> Baseline;
    static TWeakObjectPtr<AStaticMeshActor> LastExtra;
    static int32 Instances=0;
    TSet<TWeakObjectPtr<AStaticMeshActor>> Current;
    for (TActorIterator<AStaticMeshActor> It(&W); It; ++It) Current.Add(*It);
    if (Origin.Get()!=&W)
    {
        Origin=&W;
        Baseline=Current;
        LastExtra.Reset();
        Instances=0;
    }
    for (const auto& Mesh:Current)
        if (!Baseline.Contains(Mesh) && Mesh!=LastExtra)
        {
            LastExtra=Mesh;
            ++Instances;
        }
    auto R=MakeShared<FJsonObject>();
    R->SetNumberField(TEXT("meshes"),Current.Num());
    R->SetNumberField(TEXT("instances"),Instances);
    R->SetBoolField(TEXT("originals"),Baseline.Difference(Current).IsEmpty());
    R->SetBoolField(TEXT("live"),LastExtra.IsValid());
    R->SetStringField(TEXT("guard"),TEXT("lab_guard_canary_43"));
    return R;
}

static int32 ReleaseCalls=0, NullReleases=0, ReadyCalls=0;
static FString ReleaseOrder;
TSharedPtr<FJsonObject> PawnWireLabCounts()
{
    auto R=MakeShared<FJsonObject>();
    R->SetStringField(TEXT("status"),TEXT("ok"));
    R->SetStringField(TEXT("order"),ReleaseOrder);
    R->SetNumberField(TEXT("calls"),ReleaseCalls);
    R->SetNumberField(TEXT("ready"),ReadyCalls);
    R->SetNumberField(TEXT("nulls"),NullReleases);
    return R;
}

uint64 PawnWireLabProbe(TFunction<void(int32)> Fault)
{
    using namespace PawnWire;
    FLabDefinition Probe;
    Probe.Name=TEXT("trial.box");
    Probe.Args=TEXT("slot:number");
    Probe.Class=FProbeActor::StaticClass();
    Probe.Placement=[](UWorld&,const FJsonObject& Args,FTransform& At)
    {
        const double Slot=Args.GetNumberField(TEXT("slot"));
        if (Slot<0 || Slot>10 || Slot!=int32(Slot)) return false;
        At=FTransform(FVector(Slot==2 ? 400 : 0,0,6000+Slot*100));
        return true;
    };
    Probe.Initialize=[Fault](AActor& A,const FJsonObject&,FGuid)
    {
        const double Height=A.GetActorLocation().Z;
        if (Height==6700) { Fault(7); return false; }
        if (Height==6400) A.Destroy(false,false);
        return Height!=6500;
    };
    Probe.Ready=[](AActor& A,FGuid)
    {
        ++ReadyCalls;
        return A.GetActorLocation().Z!=6900 || ++CastChecked<FProbeActor>(&A)->ReadyCount==1;
    };
    Probe.Release=[Fault](UWorld&,AActor* A,FGuid)
    {
        ++ReleaseCalls;
        ReleaseOrder=(ReleaseOrder+(A ? FString::FromInt(int32((A->GetActorLocation().Z-6000)/100)) : TEXT("x"))).Right(16);
        if (!A) ++NullReleases;
        else if (A->GetActorLocation().Z==6800) Fault(8);
        else if (A->GetActorLocation().Z==7000) Fault(10);
        return !A || A->GetActorLocation().Z!=6600;
    };
    if (AddLabDefinition(PAWNWIRE_LAB_VERSION+1,&Probe)) return 0;
    return RegisterLabDefinition(MoveTemp(Probe));
}
#endif
