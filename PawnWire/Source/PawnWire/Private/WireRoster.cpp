// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRoster.h"
#include "WireObservation.h"
#include "WireAdapters.h"
#include "Engine/Console.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/GameViewportClient.h"
#include "Engine/NetConnection.h"
#include "Engine/PackageMapClient.h"
#include "GameFramework/PlayerState.h"
#include "GameFramework/GameStateBase.h"
#include "Serialization/JsonSerializer.h"
#include "EngineUtils.h"
#include "UObject/UObjectHash.h"
#if UE_WITH_IRIS
#include "Iris/ReplicationSystem/ObjectReplicationBridge.h"
#include "Iris/ReplicationSystem/ReplicationSystem.h"
#endif
#include "UnrealClient.h"
#include "EngineUtils.h"

namespace PawnWire
{
FString FRoster::Role(const AActor* P)
{
    if (!P) return TEXT("unknown");
    switch(P->GetLocalRole())
    {
    case ROLE_Authority: return TEXT("Authority");
    case ROLE_AutonomousProxy: return TEXT("AutonomousProxy");
    case ROLE_SimulatedProxy: return TEXT("SimulatedProxy");
    default: return TEXT("None");
    }
}
// The server gives each replicated object an id which the clients keep. The rest of a handle differs per machine.
// Zero for an object which this machine does not have from, or for, the network.
static uint64 IrisId(UNetDriver* Driver,const UObject* Obj)
{
#if UE_WITH_IRIS
    auto* System=Driver->GetReplicationSystem();
    auto* Bridge=System ? System->GetReplicationBridge() : nullptr;
    if(!Bridge) return 0;
    const auto Handle=Bridge->GetReplicatedRefHandle(Obj);
    return Handle.IsCompleteHandle() ? Handle.GetId() : 0;
#else
    return 0;
#endif
}

FString FRoster::GuidOf(UNetDriver* Driver,const UObject* Obj)
{
    if(!Driver || !Obj) return {};
    if(Driver->IsUsingIrisReplication())
    {
        const uint64 Id=IrisId(Driver,Obj);
        return Id ? FString::Printf(TEXT("iris:%llu"),Id) : FString();
    }
    if(!Driver->GetNetGuidCache()) return {};
    const auto Key=Driver->GetNetGuidCache()->GetNetGUID(Obj);
    return Key.IsValid() && !Key.IsDefault() ? Key.ToString() : FString();
}

UObject* FRoster::SameObject(UNetDriver* From,const UObject* Object,UNetDriver* To,UWorld* World)
{
    if(!From || !To || !Object || !World) return nullptr;
    if(!From->IsUsingIrisReplication())
    {
        const auto Sent=From->GetNetGuidCache();
        const auto Received=To->GetNetGuidCache();
        if(!Sent || !Received) return nullptr;
        const FNetworkGUID Key=Sent->GetNetGUID(Object);
        if(!Key.IsValid() || Key.IsDefault()) return nullptr;
        UObject* Found=Received->GetObjectFromNetGUID(Key,false);
        return Found && Found->GetWorld()==World ? Found : nullptr;
    }
    const uint64 Id=IrisId(From,Object);
    if(!Id || !To->IsUsingIrisReplication()) return nullptr;
    // A handle cannot be built from an id, so the other world is searched for it.
    if(Object->IsA<AActor>())
    {
        for(TActorIterator<AActor> It(World);It;++It) if(IrisId(To,*It)==Id) return *It;
        return nullptr;
    }
    // A component or other part of an actor is looked for inside that actor's counterpart.
    UObject* Holder=SameObject(From,Object->GetTypedOuter<AActor>(),To,World);
    if(!Holder) return nullptr;
    TArray<UObject*> Inside;
    GetObjectsWithOuter(Holder,Inside);    // Nested objects too, which is the default.
    for(UObject* Part:Inside) if(IrisId(To,Part)==Id) return Part;
    return nullptr;
}

const TArray<FKey>& PeerButtons()
{
    static const TArray<FKey> Buttons=[]{
        TArray<FKey> Keys;
        EKeys::GetAllKeys(Keys);
        Keys.RemoveAll([](const FKey& K){
            if(K.IsMouseButton() || K==EKeys::MouseScrollUp || K==EKeys::MouseScrollDown) return false;
            if(K.IsAnalog() || K.IsGamepadKey() || K.IsTouch()) return true;
            const FString Name=K.ToString();
            if(Name.Len()==1 && FChar::IsAlpha(Name[0])) return false;
            static const FString Allowed=TEXT(" Zero One Two Three Four Five Six Seven Eight Nine Tab SpaceBar LeftShift RightShift LeftControl RightControl LeftAlt RightAlt Up Down Left Right Enter BackSpace Delete Equals Hyphen Comma Period Slash Semicolon Apostrophe LeftBracket RightBracket ");
            return !Allowed.Contains(FString(TEXT(" "))+Name+TEXT(" "));
        });
        return Keys;
    }();
    return Buttons;
}

FRoster::FNode* FRoster::Find(const FString& Alias)
{
    return Nodes.FindByPredicate([&](const FNode& N){return Alias==TEXT("@s") ? N.Server : !Alias.IsEmpty() && N.Seat==Alias;});
}

bool FRoster::Sync(FObservationSink& Recorder)
{
    TArray<UWorld*,TInlineAllocator<8>> Worlds;
    Capture=&Recorder;
    bool Changed=false;
    bool Listen=false;
    if(GEngine) for(const auto& C:GEngine->GetWorldContexts())
        if(C.WorldType==EWorldType::PIE && C.World() && C.World()->GetNetMode()==NM_ListenServer) Listen=true;
    if(GEngine) for(const auto& Context:GEngine->GetWorldContexts())
    {
        auto* W=Context.World();
        if(!W || Context.WorldType!=EWorldType::PIE || W->bIsTearingDown || W->GetNetMode()==NM_Standalone) continue;
        if(W->GetNetMode()==NM_Client && (!W->GetNetDriver() || !W->GetNetDriver()->ServerConnection)) continue;
        Worlds.Add(W);
        auto* Node=Nodes.FindByPredicate([&](const FNode& N){return N.World.Get()==W;});
        const bool IsServer=W->GetNetMode()!=NM_Client;
        if(!Node)
        {
            Node=&Nodes.AddDefaulted_GetRef();
            Node->World=W;
            Node->Instance=Context.PIEInstance;
            Node->Server=IsServer;
            Node->Inputs.Stable=true;
            if(W->GetNetMode()==NM_ListenServer) Node->Seat=TEXT("@c1");
            else if(!IsServer)
            {
                // A connecting client may have a transient entry world before map travel.
                if(Listen) Serial=FMath::Max(Serial,1);
                auto& Seat=Seats.FindOrAdd(Context.PIEInstance);
                if(Seat.IsEmpty()) Seat=FString::Printf(TEXT("@c%d"),++Serial);
                Node->Seat=Seat;
            }
            Changed=true;
        }
        auto* GI=W->GetGameInstance();
        auto* PC=GI && GI->GetNumLocalPlayers()==1 ? GI->GetFirstLocalPlayerController(W) : nullptr;
        APawn* P=PC ? PC->GetPawn() : nullptr;
        UPlayerInput* PlayerInput=PC ? PC->PlayerInput.Get() : nullptr;
        bool Rebind=Node->Raw.Get()!=PlayerInput || Node->Raw.IsStale() || Node->Controller.Get()!=PC || Node->Pawn.Get()!=P || Node->Pawn.IsStale() ||
            Node->Driver.Get()!=W->GetNetDriver() || Node->Driver.IsStale();
        // New mappings alone refresh the list. The target and the held keys stay.
        Node->Inputs.Sync(PC ? Cast<UEnhancedPlayerInput>(PC->PlayerInput) : nullptr,Rebind);
        if(Rebind) {Node->Held.Reset();Node->Recorded.Reset();Node->Bound=Revision+1;Changed=true;}
        if(PC && PC->PlayerState) Node->State=PC->PlayerState;
        Node->Raw=PlayerInput;
        Node->Controller=PC;
        Node->Pawn=P;
        Node->Driver=W->GetNetDriver();
    }
    if(Nodes.RemoveAll([&](const FNode& N){return !Worlds.Contains(N.World.Get());})) Changed=true;
    if(Changed)
    {
        ++Revision;
        Target=Token();
        if(Targets.Num()>=64) Targets.RemoveAt(0);
        Targets.Emplace(Target,Revision);
        if(Nodes.IsEmpty()) {Serial=0; Seats.Reset();}
    }
    auto* Server=Find(TEXT("@s"));
    if(!Server) return false;
    Recorder.Enter(Server->World.Get(),Server->Id,nullptr,Server->Tick);
    return true;
}

APawn* FRoster::Resolve(FNode& View,FNode& Owner)
{
    auto* Local=Owner.Pawn.Get();
    if(!Local || !View.World.IsValid()) return nullptr;
    if(&Owner==&View) return Local;
    auto* State=View.World->GetGameState();
    auto* PS=Local->GetPlayerState();
    if(!State || !PS || !Local->GetIsReplicated()) return nullptr;
    const FString Key=GuidOf(Owner.Driver.Get(),Local);
    APawn* Match=nullptr;
    for(const auto& Other:State->PlayerArray)
    {
        if(!Other || Other->GetPlayerId()!=PS->GetPlayerId()) continue;
        auto* P=Other->GetPawn();
        if(!IsValid(P) || P->GetWorld()!=View.World.Get() || !P->GetIsReplicated()) continue;
        if(Match || Key.IsEmpty() || GuidOf(View.Driver.Get(),P)!=Key) return nullptr;
        Match=P;
    }
    return Match;
}

APawn* FRoster::Replica(FNode& View,FNode& Owner)
{
    if(!View.World.IsValid()) return nullptr;
    if(&Owner==&View)
    {
        APawn* Own=Owner.Controller.IsValid() ? Owner.Controller->GetPawn() : nullptr;
        return IsValid(Own) ? Own : nullptr;
    }
    auto* State=View.World->GetGameState();
    auto* PS=Owner.State.Get();
    if(!State || !PS) return nullptr;
    APawn* Match=nullptr;
    for(const auto& Other:State->PlayerArray)
    {
        if(!Other || Other->GetPlayerId()!=PS->GetPlayerId()) continue;
        APawn* P=Other->GetPawn();
        if(!IsValid(P) || P->GetWorld()!=View.World.Get() || !P->GetIsReplicated()) continue;
        if(Match) return nullptr;
        Match=P;
    }
    return Match;
}

#if DO_ENABLE_NET_TEST
static FObject Profile(const FPacketSimulationSettings& P)
{
    auto R=MakeShared<FJsonObject>();
    R->SetNumberField(TEXT("NetPktLag"),P.PktLag);
    R->SetNumberField(TEXT("NetPktLoss"),P.PktLoss);
    R->SetNumberField(TEXT("NetPktDup"),P.PktDup);
    R->SetBoolField(TEXT("NetPktOrder"),P.PktOrder!=0);
    R->SetNumberField(TEXT("lag_min"),P.PktLagMin);
    R->SetNumberField(TEXT("lag_max"),P.PktLagMax);
    R->SetNumberField(TEXT("lag_variance"),P.PktLagVariance);
    R->SetNumberField(TEXT("jitter"),P.PktJitter);
    R->SetNumberField(TEXT("frame_delay"),P.PktFrameDelay);
    R->SetNumberField(TEXT("incoming_frame_delay"),P.PktIncomingFrameDelay);
    R->SetNumberField(TEXT("buffer_ms"),P.PktBufferBloatInMS);
    R->SetNumberField(TEXT("incoming_buffer_ms"),P.PktIncomingBufferBloatInMS);
    R->SetNumberField(TEXT("loss_min_size"),P.PktLossMinSize);
    R->SetNumberField(TEXT("loss_max_size"),P.PktLossMaxSize);
    R->SetNumberField(TEXT("incoming_loss"),P.PktIncomingLoss);
    R->SetNumberField(TEXT("incoming_min"),P.PktIncomingLagMin);
    R->SetNumberField(TEXT("incoming_max"),P.PktIncomingLagMax);
    return R;
}
#endif
FObject FRoster::Network()
{
    auto Net=MakeShared<FJsonObject>();
    for(auto& N:Nodes)
    {
        auto R=Status(TEXT("unsupported"));
#if DO_ENABLE_NET_TEST
        if(N.Driver.IsValid())
        {
            R=Profile(N.Driver->PacketSimulationSettings);
            R->SetStringField(TEXT("status"),TEXT("driver_readback"));
            R->SetStringField(TEXT("direction"),TEXT("outbound"));
            R->SetStringField(TEXT("source"),IsFixture && IsFixture(N.Driver.Get())?TEXT("fixture"):TEXT("inherited"));
        }
#endif
        R->SetStringField(TEXT("WorldId"),N.Id);
        R->SetNumberField(TEXT("PIEInstance"),N.Instance);
        R->SetStringField(TEXT("seat"),N.Seat);
        R->SetStringField(TEXT("transport"),N.Server ? (N.Seat.IsEmpty()?TEXT("server"):TEXT("local")):TEXT("UNetConnection"));
        Net->SetObjectField(N.Server ? TEXT("@s") : N.Seat,R);
    }
    return Net;
}

void FRoster::Observe(UWorld* W,FObservationSink& Recorder)
{
    auto* N=Nodes.FindByPredicate([&](auto& V){return V.World.Get()==W;});
    if(!N) return;
    const double Now=HostMs();
    if (N->CaptureEpoch!=Recorder.CaptureEpoch)
    {
        N->CaptureEpoch=Recorder.CaptureEpoch;
        N->Held.Reset();
    }
    // Manual Record refreshes action values without breaking a rolling key pair.
    if (N->InputEpoch!=Recorder.InputEpoch)
    {
        N->InputEpoch=Recorder.InputEpoch;
        N->Recorded.Reset();
    }
    if(!Recorder.Retains(TEXT("peer_input"))) N->Held.Reset();
    const bool Private=Recorder.Enabled() && PrivateInput(W);
    if(Private) N->Held.Reset();
    const bool Public=Recorder.Enabled() && N->Raw.IsValid() && !Private &&
        !(W->GetGameViewport() && W->GetGameViewport()->ViewportConsole && W->GetGameViewport()->ViewportConsole->ConsoleActive());
    if(!Public || !Recorder.bKeys) N->Recorded.Reset();
    else
    {
        auto Record=[&](FKey K,FName Kind,float Amount){
            auto E=Recorder.Make(TEXT("keys"),Kind,FName(*N->Seat));
            E.Action=K.GetFName();
            E.PeerWorld=FName(*N->Id);
            E.Tick=N->Tick;
            E.Sim=W->GetTimeSeconds();
            E.Position.X=Amount;
            Recorder.Add(MoveTemp(E));
        };
        auto* Input=N->Raw.Get();
        const bool Press=Input->WasJustPressed(EKeys::AnyKey);
        const bool Release=Input->WasJustReleased(EKeys::AnyKey);
        if(Press || Release)
        {
            for(const FKey& K:PeerButtons())
            {
                if(Press && Input->WasJustPressed(K)) {Record(K,TEXT("down"),1);N->Recorded.Add(K);}
                if(Release && Input->WasJustReleased(K) && N->Recorded.Remove(K)) Record(K,TEXT("up"),0);
            }
        }
        for(FKey K:{EKeys::MouseX,EKeys::MouseY,EKeys::MouseWheelAxis})
            if(float V=N->Raw->GetRawKeyValue(K)) Record(K,TEXT("axis"),V);
    }
    if(Public && Recorder.Retains(TEXT("peer_input")) && N->Inputs.Owner.IsValid())
    {
        const auto& Duplicates=N->Inputs.AmbiguousNames;
        // A held action which the mappings no longer have, or whose name is now shared, ends by name.
        for (auto It=N->Held.CreateIterator(); It; ++It)
        {
            const FName Name=It->Key;
            if (!Duplicates.Contains(Name) && N->Inputs.Actions.ContainsByPredicate([Name](const FBinding& B){
                return B.Asset.IsValid() && B.Asset->GetFName()==Name; })) continue;
            if (!It->Value.IsNearlyZero())
            {
                auto Gone=Recorder.Make(TEXT("peer_input"),TEXT("reset"),FName(*N->Seat));
                Gone.Action=Name;
                Gone.PeerWorld=FName(*N->Id);
                Gone.Tick=N->Tick;
                Gone.Sim=W->GetTimeSeconds();
                Recorder.Add(MoveTemp(Gone));
            }
            It.RemoveCurrent();
        }
        if (!Duplicates.IsEmpty())
        {
            for (FName Key:Duplicates)
            {
                auto Conflict=Recorder.Make(TEXT("peer_input"),TEXT("name_conflict"),TEXT("mapping"));
                Conflict.Action=Key;
                Recorder.Add(MoveTemp(Conflict));
            }
        }
        for(const auto& A:N->Inputs.Actions)
        {
            if(!A.Asset.IsValid()) continue;
            auto Key=A.Asset->GetFName();
            if (Duplicates.Contains(Key)) continue;
            auto Value=N->Inputs.Owner->GetActionValue(A.Asset.Get()).Get<FVector>();
            if(N->Held.FindRef(Key).Equals(Value,.001)) continue;
            if(N->Held.Num()>=64 && !N->Held.Contains(Key)) break;
            N->Held.Add(Key,Value);
            Recorder.PeerAction(N->Id,N->Seat,Key,N->Tick,Value,W->GetTimeSeconds());
        }
    }
    if (Recorder.Enabled() && !N->Seat.IsEmpty() && N->Pawn.IsValid())
        Recorder.ObserveReports(*N->Pawn.Get(),N->Id,N->Seat,N->Tick,Private || W->IsPaused());
    if(Recorder.Enabled() && Now-N->Sample>=50)
    {
        N->Sample=Now;
        if (!N->Seat.IsEmpty() && N->Pawn.IsValid())
            Recorder.SampleLocalFacts(*N->Pawn.Get(),N->Id,N->Seat,N->Tick);
        if (Recorder.Retains(TEXT("peers"))) for(auto& Owner:Nodes) if(!Owner.Seat.IsEmpty())
        {
            auto* P=Resolve(*N,Owner);
            if(P) Recorder.PeerSample(N->Id,N->Server?TEXT("@s"):N->Seat,Owner.Seat,Role(P),N->Tick,P->GetActorLocation(),W->GetTimeSeconds(),GuidOf(N->Driver.Get(),P),
                P==N->Pawn.Get() && N->Controller.IsValid() ? N->Controller->GetControlRotation().Vector() : FVector::ZeroVector);
        }
    }
}
}
