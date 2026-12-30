// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Components/BoxComponent.h"
#include "GameFramework/Actor.h"
#include "LabOwnership.generated.h"

UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireOwnershipProbe final : public AActor
{
    GENERATED_BODY()
public:
    APawnWireOwnershipProbe()
    {
        auto* Box=CreateDefaultSubobject<UBoxComponent>(TEXT("Box"));
        Box->SetCollisionProfileName(TEXT("BlockAll"));
        Box->SetGenerateOverlapEvents(false);
        SetRootComponent(Box);
    }
    TFunction<void(const TCHAR*)> Observe;
    bool SelfDestruct=false;
    int32 ReadyCount=0;
    virtual void OnConstruction(const FTransform& Transform) override
    {
        Super::OnConstruction(Transform);
        if (GetActorLocation().Z==6200)
            CastChecked<UBoxComponent>(GetRootComponent())->SetBoxExtent(FVector(700));
    }
    virtual void PostInitializeComponents() override
    {
        Super::PostInitializeComponents();
        if (Observe) Observe(TEXT("components"));
    }
    virtual void BeginPlay() override
    {
        Super::BeginPlay();
        if (Observe) Observe(TEXT("begin"));
        if (SelfDestruct || GetActorLocation().Z==6300) Destroy(false,false);
    }
    virtual void EndPlay(const EEndPlayReason::Type Reason) override
    {
        if (Observe) Observe(TEXT("end"));
        Super::EndPlay(Reason);
    }
};
