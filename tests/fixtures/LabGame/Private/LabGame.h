// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Stage in Source/LabGame of a disposable test project only.
#pragma once

#include "CoreMinimal.h"
#include "Components/SceneComponent.h"
#include "GameFramework/Actor.h"
#include "LabGame.generated.h"

UCLASS()
class ALabGameProbe : public AActor
{
    GENERATED_BODY()
public:
    ALabGameProbe() { SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Root"))); }

    UPROPERTY(BlueprintReadWrite, Category="Probe") int32 PublicHP=10;

protected:
    UPROPERTY(BlueprintReadWrite, Category="Probe") int32 ProtectedHP=10;
};
