// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "Misc/EngineVersionComparison.h"

namespace PawnWire
{
// One game-thread spawn attempt. Keep the evidence even when SpawnActor returns
// null after BeginPlay. The owner handles permission, project release and disposal.
// Dropping this record never runs game code or destroys an actor.
class FLabActor
{
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<AActor> Instance;
    FDelegateHandle Removal;
    bool Attempted=false, Pinned=false, Removed=false;

    explicit FLabActor(UWorld& W) : World(&W) {}
public:
    FLabActor(const FLabActor&)=delete;
    FLabActor& operator=(const FLabActor&)=delete;
    ~FLabActor()
    {
        check(IsInGameThread());
        if (UObjectInitialized() && World.IsValid()) World->RemoveOnActorRemovedFromWorldHandler(Removal);
    }

    // Reserve the slot before spawning. A caller may lose its owner inside
    // construction. The local reference keeps the observer alive until return.
    static TSharedRef<FLabActor> Reserve(UWorld& W)
    {
        check(IsInGameThread());
        TSharedRef<FLabActor> Slot=MakeShareable(new FLabActor(W));
        Slot->Removal=W.AddOnActorRemovedFromWorldHandler(FOnActorRemovedFromWorld::FDelegate::CreateLambda(
            [Weak=TWeakPtr<FLabActor>(Slot)](AActor* Actor)
            {
                if (auto Live=Weak.Pin(); Live && Actor && Live->Instance.Get(true)==Actor)
                    Live->Removed=true;
            }));
        return Slot;
    }

    // Internal observation only. Project initialization belongs after spawn.
    static AActor* Spawn(TSharedRef<FLabActor> Slot, UClass* Type, const FTransform& At,
                         TFunction<void(AActor&)> OnPin={})
    {
        check(IsInGameThread());
        auto* W=Slot->World.Get();
        if (Slot->Attempted || !W || W->WorldType!=EWorldType::PIE || W->bIsTearingDown ||
            W->GetNetMode()!=NM_Standalone || !IsValid(Type) || !Type->IsChildOf(AActor::StaticClass()) ||
            Type->HasAnyClassFlags(CLASS_Abstract | CLASS_Deprecated | CLASS_NewerVersionExists) ||
            !At.IsValid()) return nullptr;
        Slot->Attempted=true;
        FActorSpawnParameters Params;
        Params.ObjectFlags=RF_Transient;
        Params.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::DontSpawnIfColliding;
        // UE 5.7 spells the per-spawn callback differently. Both fire before
        // PostSpawnInitialize. Exercise self-destruction on every supported minor.
#if UE_VERSION_OLDER_THAN(5,8,0)
        Params.CustomPreSpawnInitalization=
#else
        Params.CustomPreSpawnInitialization=
#endif
            [Slot,OnPin=MoveTemp(OnPin)](AActor* Actor)
            {
                Slot->Pinned=true;
                Slot->Instance=Actor;
                if (OnPin) OnPin(*Actor);
            };
        auto* Created=W->SpawnActor<AActor>(Type,At,Params);
        return Created && Slot->Current(*W)==Created ? Created : nullptr;
    }

    AActor* Current(const UWorld& W) const
    {
        auto* Actor=Instance.Get();
        return !Removed && World.Get()==&W && Actor && Actor->GetWorld()==&W &&
            !Actor->IsActorBeingDestroyed() ? Actor : nullptr;
    }
    bool WasAllocated() const { return Pinned; }
    // Sample after a later world tick. Current() can be null during destruction.
    bool ConfirmedGone() const { return Pinned && Removed && !Instance.IsValid(); }
};
}
