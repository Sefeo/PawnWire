// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "Components/BoxComponent.h"
#include "GameFramework/Actor.h"
#include "TestAnchor.generated.h"

// Spawned only in the unattended fixture to test distant unowned discovery.
UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireTestAnchor final : public AActor
{
    GENERATED_BODY()
public:
    APawnWireTestAnchor()
    {
        SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Anchor")));
    }
};
