// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "Components/BoxComponent.h"
#include "GameFramework/Actor.h"
#include "CaptureListener.generated.h"

namespace PawnWire { class FRecorder; }

UCLASS(Transient)
class UCaptureListener final : public UObject
{
    GENERATED_BODY()
public:
    PawnWire::FRecorder* Owner = nullptr;
    UFUNCTION() void Hit(AActor* SelfActor, AActor* OtherActor, FVector NormalImpulse, const FHitResult& Hit);
    UFUNCTION() void StartMontage(UAnimMontage* Montage);
    UFUNCTION() void EndMontage(UAnimMontage* Montage, bool bInterrupted);
    UFUNCTION() void FinishFX(UObject* Component);
    UFUNCTION() void ActivateFX(UActorComponent* Component, bool bReset);
    UFUNCTION() void DeactivateFX(UActorComponent* Component);
};
