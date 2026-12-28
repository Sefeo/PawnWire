// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/Actor.h"
#include "Components/ActorComponent.h"
#include "Components/SceneComponent.h"
#include "InputCoreTypes.h"
#include "CoverageTypes.generated.h"

// Transient project Blueprint parent. Its native fields belong to the test
// bridge, so even a visible public member here must remain off limits.
UCLASS(Blueprintable)
class APawnWireValueProbe : public AActor
{
    GENERATED_BODY()
public:
    APawnWireValueProbe();
    virtual void Tick(float Seconds) override;
    UPROPERTY(BlueprintReadWrite, Category="Test") int32 BridgeField=9;
    int32 Presses=0;
};

class UFloatingPawnMovement;
class USphereComponent;
class UStaticMeshComponent;
class USceneComponent;

// A custom pawn: no Character, no CharacterMovement. It moves while W is down.
UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireCoveragePawn final : public APawn
{
    GENERATED_BODY()
public:
    APawnWireCoveragePawn();
    virtual void Tick(float Seconds) override;
    UPROPERTY() TObjectPtr<USphereComponent> Body;
    UPROPERTY() TObjectPtr<UFloatingPawnMovement> Mover;
};

// A pawn that only the physics solver moves. W pushes it.
UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireCoveragePhysicsPawn final : public APawn
{
    GENERATED_BODY()
public:
    APawnWireCoveragePhysicsPawn();
    virtual void Tick(float Seconds) override;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> Body;
};

// Game state for path reads, in one actor. A key works it like a door, half a second after the press.
UENUM()
enum class EPawnWireDoorPhase : uint8 { Closed, Open };

USTRUCT(BlueprintType)
struct FPawnWireStateItem
{
    GENERATED_BODY()
    UPROPERTY(EditAnywhere, Category="PawnWireTest") int32 Count=3;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") FName Id=TEXT("brass");
};

UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireStateProbe final : public AActor
{
    GENERATED_BODY()
public:
    APawnWireStateProbe();
    virtual void Tick(float Seconds) override;

    UPROPERTY(EditAnywhere, Category="PawnWireTest") bool bOpen=false;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") float Health=100;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") int32 Uses=0;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") EPawnWireDoorPhase Phase=EPawnWireDoorPhase::Closed;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") FString Label=TEXT("Front door");
    UPROPERTY(EditAnywhere, Category="PawnWireTest") FName Kind=TEXT("Wood");
    UPROPERTY(EditAnywhere, Category="PawnWireTest") FPawnWireStateItem Item;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") TArray<FPawnWireStateItem> Items;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") TObjectPtr<APawnWireStateProbe> Link;
    UPROPERTY(VisibleAnywhere, Category="PawnWireTest") TObjectPtr<USceneComponent> Hinge;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") TObjectPtr<AActor> Other;     // Set by coverage_swap.
    UPROPERTY(EditAnywhere, Category="PawnWireTest") FString AuthToken=TEXT("not-for-reading");
    UPROPERTY() int32 Internal=5;

    // Reading either property must not run its getter.
    UPROPERTY(BlueprintReadOnly, BlueprintGetter=SpinValue, Category="PawnWireTest") int32 Spin=7;
    UPROPERTY(EditAnywhere, Getter, Category="PawnWireTest") int32 Turns=9;
    UFUNCTION(BlueprintPure, Category="PawnWireTest") int32 SpinValue() const { ++GetterCalls; return Spin; }
    int32 GetTurns() const { ++GetterCalls; return Turns; }

    UPROPERTY(EditAnywhere, Category="PawnWireTest") bool bFlash=false;

    // Back to the state it spawned in, so that two routes can ask about the same thing.
    void Reset()
    {
        bOpen=bFlash=false; Health=100; Uses=0; Phase=EPawnWireDoorPhase::Closed;
        PressedAt=-1; Presses=0; Flashes=0; FlashTicks=0;
    }

    FKey Key;
    bool bLocked=false;
    bool bFlashes=false;     // True for three frames instead of opening.
    int32 Flashes=0;
    int32 FlashTicks=0;
    bool bVanishes=false;
    mutable int32 GetterCalls=0;
    int32 Presses=0;
private:
    bool bDown=false;
    double PressedAt=-1;
};

// Ammunition around the player, for a question that searches by property name. The classes are named
// after crates, so that a search by class does not find them.
UCLASS(Transient, NotBlueprintable, NotPlaceable)
class APawnWireCrateProbe final : public AActor
{
    GENERATED_BODY()
public:
    APawnWireCrateProbe() { SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Root"))); }
    UPROPERTY(EditAnywhere, Category="PawnWireTest") int32 AmmoCount=0;
};

UCLASS(Transient)
class UPawnWireMagazine final : public UActorComponent
{
    GENERATED_BODY()
public:
    UPROPERTY(EditAnywhere, Category="PawnWireTest") int32 AmmoInClip=0;
    UPROPERTY(EditAnywhere, Category="PawnWireTest") int32 AmmoReserve=0;
};
