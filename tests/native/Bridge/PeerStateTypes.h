// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "PeerStateTypes.generated.h"

// Two push-based numbers. A game changes one and marks it dirty, and changes the other and does not. A third
// number is sent only while the game's own condition allows it.
UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWirePushProbe final : public AActor
{
    GENERATED_BODY()
public:
    APawnWirePushProbe();
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty>& Out) const override;
    virtual void PreReplication(IRepChangedPropertyTracker& Tracker) override;

    UPROPERTY(Replicated, VisibleAnywhere, Category="PawnWireTest") int32 Marked=100;
    UPROPERTY(Replicated, VisibleAnywhere, Category="PawnWireTest") int32 Unmarked=100;
    UPROPERTY(Replicated, VisibleAnywhere, Category="PawnWireTest") int32 Gated=100;
    UPROPERTY(VisibleAnywhere, Category="PawnWireTest") bool bOpen=false;
};
