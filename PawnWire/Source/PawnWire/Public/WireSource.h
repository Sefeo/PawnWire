// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireAdapters.h"
#include "UObject/UObjectBase.h"
#include "UnrealClient.h"
#include "Widgets/SViewport.h"
#include "Engine/Console.h"
#include "WireRoster.h"
#include "Framework/Application/SlateApplication.h"
#include "Containers/Ticker.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "EnhancedActionKeyMapping.h"
#include "EnhancedPlayerInput.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputAction.h"
#include "InputKeyEventArgs.h"
#include "Misc/CommandLine.h"
#include "Serialization/JsonSerializer.h"


namespace PawnWire
{
// What an operation needs from the game. See WireNeeds.h in the Bridge.
enum class ENeed { Player, Pawn, Character };

// One source owns viewport callbacks and adapter subscriptions for this session.
// Only Bridge supplies a roster with active scheduling.
template<class Roster,class AdapterType=FAdapters>
struct TPlaySource
{
    FObservationSink* Consumer=nullptr;
    FObservationSink& Sink() { return *Consumer; }
    Roster Peers;
    virtual ~TPlaySource() = default;
    virtual void Rebinding() {}
    virtual void Remapped() {}
    virtual void NewWorld() {}
    virtual void ResetReads() {}
    virtual void CheckBinding() {}
    virtual bool WantsAdapters() { return false; }
    virtual bool FollowsBody() const { return true; }
    virtual void KeyObserved(const FInputKeyEventArgs&) {}
    virtual void AxisObserved(FKey) {}
    virtual void ScalarObserved(FViewport*,int32,FKey,float) {}
    virtual void Event(const TCHAR* Name,const TCHAR* Source,const TCHAR*,const FString& Action={})
    {
        Sink().Signal(Name,Source,FName(*Action),Tick,Sink().NextSeq());
    }
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<APlayerController> Player;
    // Pawn is set only for a Character with a CharacterMovementComponent. Body is whatever is possessed.
    TWeakObjectPtr<ACharacter> Pawn;
    TWeakObjectPtr<APawn> Body;
    TWeakObjectPtr<UGameViewportClient> Viewport;
    FCatalog Catalog;
    FString Target;
    FString WorldId;
    FString Problem;
    int64 Tick = 0;
    bool NetworkPlay=false;
    uint64 CostFrame=0;
    double CaptureUs=0;
    void MeasurePeers(double Begin)
    {
        if(!NetworkPlay || !Sink().Enabled()) return;
        if(CostFrame!=GFrameCounter)
        {
            Sink().PeerCost(CaptureUs);
            CaptureUs=0;
            CostFrame=GFrameCounter;
        }
        CaptureUs+=(FPlatformTime::Seconds()-Begin)*1e6;
    }
    AdapterType Adapters;

    TOptional<bool> LastGround;

    // Why an operation cannot run now. Empty when it can.
    FString Missing(ENeed Need) const
    {
        if (!Problem.IsEmpty()) return Problem;
        if (Need==ENeed::Character && !Pawn.IsValid()) return TEXT("requires_character");
        if (Need==ENeed::Pawn && !Body.IsValid()) return TEXT("requires_pawn");
        return {};
    }

    void Connect(FObservationSink& In)
    {
        Consumer=&In;
        Adapters.Load();
        Sink().PeerId=[this](UWorld* W){
            for(auto& N:Peers.Nodes) if(W && W==N.World.Get()) return N.Id;
            return FString();
        };
        Sink().Network=[this]{return NetworkPlay ? Peers.Network() : FObject();};
        Sink().GameFocused=[this]{
            if(PrivateInput(World.Get())) return false;
            auto Focused=[](UGameViewportClient* V){
                return V && V->Viewport && V->Viewport->HasFocus() &&
                    !(V->ViewportConsole && V->ViewportConsole->ConsoleActive());
            };
            if(!NetworkPlay) return Focused(Viewport.Get());
            for(auto& Node:Peers.Nodes)
            {
                if(Node.Seat.IsEmpty() || !Node.World.IsValid()) continue;
                if(Focused(Node.World->GetGameViewport())) return true;
            }
            return false;
        };
        Sink().Mapped = [this](FKey Key, TArray<FString>& Lines) {
            auto Collect = [&](const auto& Inputs) {
                for (const auto& Entry : Inputs.Entries)
                    if (Entry.Key == Key)
                        Lines.AddUnique(TEXT("Enhanced Input: ") + GetNameSafe(Entry.Asset.Get()));
            };
            for (const auto& N : Peers.Nodes) Collect(N.Inputs);
            Collect(Catalog);
        };
        Sink().BeginPlay = [this]{Refresh();};
    }
    // AddRaw binds the TPlaySource subobject. A module's this pointer may
    // have a different address under multiple inheritance.
    void DetachViewport()
    {
        if (Viewport.IsValid()) { Viewport->OnInputKey().RemoveAll(this); Viewport->OnInputAxis().RemoveAll(this); }
    }
    void Disconnect()
    {
        if (!Consumer) return;
        if (UObjectInitialized()) DetachViewport();
        Adapters.Stop();
        Adapters.Recorder=nullptr;
        Sink().OnEvidence=nullptr;
        Sink().PeerId=nullptr;
        Sink().Network=nullptr;
        Sink().GameFocused=nullptr;
        Sink().Mapped=nullptr;
        Sink().BeginPlay=nullptr;
        Consumer=nullptr;
    }
    void ObservePlayer()
    {
        if (!Player.IsValid() || !Body.IsValid() || Player->GetPawn()!=Body.Get()) return;
        Sink().BodyFrame(*Body.Get(), Player.Get(), Catalog, Tick);
        if (!Pawn.IsValid() || !Pawn->GetCharacterMovement()) return;
        const FSample State(Pawn.Get());
        if (!LastGround.IsSet() || *LastGround != State.Grounded)
        {
            Event(State.Grounded ? TEXT("grounded") : TEXT("off_ground"), TEXT("tick_end"), TEXT("first_observed"));
            LastGround = State.Grounded;
        }
    }
    void Refresh()
    {
        UWorld* Found = nullptr;
        Problem = TEXT("no_play_world");
        if (GEngine)
        {
            for (const auto& Context : GEngine->GetWorldContexts())
            {
                if (Context.WorldType != EWorldType::PIE && Context.WorldType != EWorldType::Game) continue;
                UWorld* Current = Context.World();
                if (!Current || Current->bIsTearingDown) continue;
                if (Found || Current->GetNetMode() != NM_Standalone)
                {
                    Problem = TEXT("requires_single_player");
                    Found = nullptr;
                    break;
                }
                Found = Current;
            }
        }
        auto* Instance = Found ? Found->GetGameInstance() : nullptr;
        auto* PC = Instance && Instance->GetNumLocalPlayers() == 1 ? Instance->GetFirstLocalPlayerController(Found) : nullptr;
        auto* Character = PC ? PC->GetCharacter() : nullptr;
        auto* Walker = Character && Character->GetCharacterMovement() ? Character : nullptr;
        APawn* Possessed = nullptr;
        if (PC && FollowsBody()) Possessed = PC->GetPawn();
        auto* View = Found ? Found->GetGameViewport() : nullptr;
        if (Found)
        {
            if (!PC) Problem = TEXT("requires_one_local_player");
            else if (!View || !View->Viewport) Problem = TEXT("no_viewport");
            else Problem.Reset();
        }
        const bool Rebind = World.Get() != Found || World.IsStale() || Player.Get() != PC ||
            Pawn.Get() != Walker || Pawn.IsStale() || Body.Get() != Possessed || Body.IsStale() ||
            Viewport.Get() != View;
        auto* Input=PC ? Cast<UEnhancedPlayerInput>(PC->PlayerInput) : nullptr;
        // A new world, controller, pawn, view or input object is a new target. New mappings alone are not.
        const bool Changed=Rebind || Catalog.Owner.Get()!=Input;
        const bool Mapped=Catalog.Sync(Input,Rebind) && !Changed;
        if (Changed)
        {
            Rebinding();
            if (World.Get() != Found || World.IsStale())
            {
                WorldId = Token();
                NewWorld();
                Tick = 0;
            }
            DetachViewport();
            Viewport = View;
            if (View)
            {
                View->OnInputKey().AddRaw(this, &TPlaySource::OnKey);
                View->OnInputAxis().AddRaw(this, &TPlaySource::OnAxis);
            }
            World = Found;
            Player = PC;
            Pawn = Walker;
            Body = Possessed;
            ResetReads();
            Target = Token();
            LastGround.Reset();
        }
        NetworkPlay=Peers.Sync(Sink());
        if(!NetworkPlay) Sink().EnterBody(Found,WorldId,Possessed,Tick,Changed);
        if(Mapped && !NetworkPlay)
        {
            Sink().Remapped();
            Remapped();
        }
        Adapters.Tick=Tick;
        Adapters.Sync(Found,WorldId,Target,Sink(),WantsAdapters());
        CheckBinding();
    }
    void OnAxis(FViewport* Port, int32 Id, FKey Key, float Delta, float, int32, bool)
    {
        ScalarObserved(Port,Id,Key,Delta);
        AxisObserved(Key);
        if (Sink().bKeys && Sink().Enabled()) Sink().Axis(Key,Delta);
    }

    void OnKey(const FInputKeyEventArgs& Args)
    {
        if (Args.Event != IE_Pressed && Args.Event != IE_Released && Args.Event != IE_DoubleClick) return;
        KeyObserved(Args);
        const bool Private = PrivateInput(World.Get());
        Sink().InputFocus(Private);
        if (Private) return;
        Sink().Button(Args.Key, Args.Event != IE_Released, TEXT("viewport"));
        for (const auto& Binding : Catalog.Actions)
        {
            if (Binding.Keys.Contains(Args.Key) && Binding.Asset.IsValid())
            {
                Event(Args.Event == IE_Pressed ? TEXT("down") : TEXT("up"), TEXT("viewport"),
                    TEXT("callback"), Binding.Asset->GetName());
            }
        }
    }


};
}
