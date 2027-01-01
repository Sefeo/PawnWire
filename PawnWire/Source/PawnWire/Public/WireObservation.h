// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "WireListener.h"
#include "UObject/StrongObjectPtr.h"

namespace PawnWire
{
using FData = TSharedPtr<FJsonObject>;

enum class ECaptureView : uint8 { Both, Rolling, Manual };

struct FObservation
{
    double Time = 0, Sim = 0, Last = 0;
    int64 Tick = 0, Seq = 0;
    int32 Count = 1;
    FName Track, Kind, Source, Action, PeerWorld, Role;
    FString ReplicaGuid;
    FVector Position = FVector::ZeroVector, Velocity = FVector::ZeroVector;
    FVector Eye = FVector::ZeroVector, Look = FVector::ZeroVector;
    float Fov = 0;
    bool Grounded = false, HasGround = true, HasVelocity = true, PadAxis = false;
    ECaptureView View=ECaptureView::Both;
    FData Detail;
};

// Single world subscription. Each consumer owns its own set of hit interests.
struct PAWNWIRE_API FActorHooks
{
    struct FConsumer
    {
        TFunction<void(AActor*)> Spawn, Destroy;
        TFunction<void(AActor*,AActor*,const FHitResult&)> Hit;
        TSet<TWeakObjectPtr<AActor>> Interests;
    } History, Motion, Manual;
    TWeakObjectPtr<UWorld> World;
    TStrongObjectPtr<UPawnWireListener> Listener;
    FDelegateHandle Added, Removed;
    void Start(UWorld* W);
    void Watch(FConsumer& C,AActor* A,bool Enable=true);
    void Stop(FConsumer& C);
};

PAWNWIRE_API FData InspectObject(UObject* O);
PAWNWIRE_API FData Identity(const UObject* O);
// A console, or a focused text or password field: whatever is typed there is not the game's.
PAWNWIRE_API bool PrivateField(UWorld* World);
// That, or an editor that is not the active application. The Recorder reads keys under this rule.
PAWNWIRE_API bool PrivateInput(UWorld* World);

// Optional game-thread consumer. The default sink owns no recording resources.
struct FObservationSink
{
    virtual ~FObservationSink() = default;
    FActorHooks HooksLive;
    TFunction<void(const FObservation&)> OnEvidence;
    TFunction<FData()> Network;
    TFunction<FString(UWorld*)> PeerId;
    TFunction<bool()> GameFocused;
    TFunction<void(FKey, TArray<FString>&)> Mapped;
    TFunction<void()> BeginPlay;
    bool bKeys=false;
    int64 Sequence=0;
    int64 NextSeq() { return ++Sequence; }
    uint64 CaptureEpoch=0, InputEpoch=0;

    virtual bool Enabled() const { return false; }
    virtual bool Retains(FName) const { return Enabled(); }
    virtual void ObserveReports(APawn&,const FString&,const FString&,int64,bool) {}
    virtual void SampleLocalFacts(APawn&,const FString&,const FString&,int64) {}
    virtual void Enter(UWorld*,const FString&,ACharacter*,int64) {}
    virtual void Leave() {}
    virtual void Frame(ACharacter*,APlayerController*,const FCatalog&,int64) {}
    virtual void OtherPawn(APawn&,int64) {}
    virtual void BeginInputTick(int64) {}
    virtual void EnterBody(UWorld* W,const FString& Id,APawn* Body,int64 Tick,bool)
    {
        Enter(W,Id,Cast<ACharacter>(Body),Tick);
    }
    virtual void BodyFrame(APawn& Body,APlayerController* PC,const FCatalog& Catalog,int64 Tick)
    {
        auto* Walker=Cast<ACharacter>(&Body);
        if (Walker && Walker->GetCharacterMovement()) Frame(Walker,PC,Catalog,Tick);
        else OtherPawn(Body,Tick);
    }
    virtual void PrepareEvidence() {}
    // The same target got new input mappings. Keys and surviving actions carry on.
    virtual void Remapped() {}
    virtual void PeerCost(double) {}
    virtual void InputFocus(bool) {}
    virtual void Button(FKey,bool,FName) {}
    virtual void Axis(FKey,float) {}
    virtual void Signal(FName,FName,FName,int64,int64) {}
    virtual FObservation Make(FName,FName,FName) const { return {}; }
    virtual int32 Add(FObservation) { return INDEX_NONE; }
    virtual void Drop(FName,int32=1) {}
    void PeerEvent(FData Row)
    {
        auto E=Make(TEXT("adapters"),TEXT("event"),TEXT("peer"));
        E.Detail=Row;
        Add(MoveTemp(E));
    }
    void PeerAction(const FString& Id,const FString& Seat,FName Action,int64 Frame,FVector Value,double Sim)
    {
        auto E=Make(TEXT("peer_input"),TEXT("value"),FName(*Seat));
        E.PeerWorld=FName(*Id);
        E.Tick=Frame;
        E.Sim=Sim;
        E.Action=Action;
        E.Position=Value;
        Add(MoveTemp(E));
    }
    void PeerSample(const FString& Id,const FString& View,const FString& Owner,const FString& Role,int64 Frame,FVector Position,double Sim,FString Guid,FVector Aim)
    {
        auto E=Make(TEXT("peers"),TEXT("sample"),FName(*View));
        E.Tick=Frame;
        E.Sim=Sim;
        E.Action=FName(*Owner);
        E.Position=Position;
        E.PeerWorld=FName(*Id);
        E.Role=FName(*Role);
        E.Look=Aim;
        E.ReplicaGuid=MoveTemp(Guid);
        Add(MoveTemp(E));
    }
    void RecordFixture(const TSharedPtr<FJsonObject>& Row)
    {
        auto E=Make(TEXT("markers"),TEXT("fixture"),TEXT("setup"));
        if (Retains(TEXT("peers"))) E.Detail=Row;
        Add(MoveTemp(E));
    }

};

struct IRecorderModule : IModuleInterface
{
    virtual FObservationSink& Initialize(bool WithBridge) = 0;
    virtual void StopBeforeExit() = 0;
};
struct IBridgeModule : IModuleInterface
{
    virtual void Initialize(FObservationSink* Sink) = 0;
    virtual void StopBeforeExit() = 0;
};
}
