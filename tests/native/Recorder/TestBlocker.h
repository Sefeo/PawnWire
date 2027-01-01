// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "Components/ActorComponent.h"
#include "Components/BoxComponent.h"
#include "GameFramework/Actor.h"
#include "TestBlocker.generated.h"

// Never registered for gameplay. Used only by the unattended recorder test.
UCLASS(Transient, NotBlueprintable)
class UPawnWireTestBlocker final : public UBoxComponent
{
    GENERATED_BODY()
public:
    UPROPERTY() bool bOpen = true;
};

// Two values named like data which must never be recorded, beside an ordinary one.
UCLASS(Transient, NotBlueprintable)
class UPawnWireTestPrivate final : public UActorComponent
{
    GENERATED_BODY()
public:
    UPROPERTY(BlueprintReadOnly, Category="PawnWireTest") int32 EmailCount = 1;
    UPROPERTY(BlueprintReadOnly, Category="PawnWireTest") int32 CredentialCount = 2;
    UPROPERTY(BlueprintReadOnly, Category="PawnWireTest") int32 PlainCount = 3;
};
