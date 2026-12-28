// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "GameFramework/Actor.h"
#include "WireListener.generated.h"


UCLASS(Transient)
class PAWNWIRE_API UPawnWireListener final : public UObject
{
    GENERATED_BODY()
public:
    TFunction<void(AActor*,AActor*,const FHitResult&)> Forward;
    TFunction<void(AActor*,AActor*,const FString&,const FHitResult*)> MotionEvent;
    UFUNCTION() void MotionOverlap(AActor* Self,AActor* Other);
    UFUNCTION() void MotionBounce(const FHitResult& Impact,const FVector& ImpactVelocity);
    UFUNCTION() void MotionStop(const FHitResult& Impact);
    UFUNCTION() void Hit(AActor* SelfActor, AActor* OtherActor, FVector NormalImpulse, const FHitResult& Hit);
};
