// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "UObject/UObjectArray.h"
#include <atomic>
#include "LiveArt.generated.h"

class FJsonObject;
class UAnimMontage;
class UAnimInstance;
class UFXSystemComponent;
class ACharacter;

// What one bound effect looked like when armed. Activations report only differences.
struct FPawnWireFXState
{
    FVector Scale=FVector::OneVector;
    double Offset=0;
    FName Socket;
    TWeakObjectPtr<USceneComponent> Parent;
    TWeakObjectPtr<UObject> Asset;
    int32 Count=0;
    // One row per stop: later calls only count on it until the effect activates again.
    bool Stopped=false;
    int32 Repeats=0;
    TSharedPtr<FJsonObject> StopRow;   // Null when the event list was already full.
    bool Spawned=false;    // Became active during the plan, so its end is not a lost binding.
    bool Done=false;
    FString Name;
    static FPawnWireFXState Read(UFXSystemComponent* FX);
};

// One montage instance, so that an ending is credited to the play that ended.
struct FPawnWireMontagePlay
{
    TWeakObjectPtr<UAnimMontage> Montage;
    int32 Id=INDEX_NONE;
    int32 N=0;            // 0 means it was already playing when the plan started.
    bool Ended=false;
};

// An activation or montage start that a plan step can wait for.
struct FPawnWireArtHit
{
    bool Montage=false;
    FString Source, Asset;
    double Time=0;        // Simulation time.
    int32 N=0;
    bool Used=false;
};

// Collects effect components as they are created, on any thread, while one plan runs.
// Walking the world every tick instead would cost more in every larger scene.
struct FPawnWireFXBirths final : public FUObjectArray::FUObjectCreateListener
{
    FPawnWireFXBirths();
    virtual ~FPawnWireFXBirths() override;
    virtual void NotifyUObjectCreated(const UObjectBase* Object,int32 Index) override;
    virtual void OnUObjectArrayShutdown() override;
    void Take(TArray<int32>& Out);
private:
    FCriticalSection Lock;
    TArray<int32> Fresh;
    std::atomic<bool> Any{false};
    bool Listening=true;
};

// One pre-armed plan. Never retain a game object through the listener.
UCLASS(Transient)
class UPawnWireArtListener final : public UObject
{
    GENERATED_BODY()
public:
    void Arm(ACharacter* Pawn,AActor* Owner,const FString& Filter);
    void Close(const TSharedPtr<FJsonObject>& Receipt);
    // Once per tick. Finds effects that a game spawns, or takes from a pool, after arming.
    void Watch();
    // Waits see only what happened since the latest input, and use each event once.
    void MarkInput() { Mark=Hits.Num(); }
    bool Take(bool Montage,const FString& Name,FPawnWireArtHit& Out);
    FString WhyMissing(bool Montage,const FString& Name) const;
    // Where the player and each active bound effect are on screen, for cropping a shot.
    void FrameBounds(const TSharedPtr<FJsonObject>& Row) const;
    UFUNCTION() void Started(UAnimMontage* Montage);
    UFUNCTION() void Ended(UAnimMontage* Montage, bool Interrupted);
    UFUNCTION() void Activated(UActorComponent* Component, bool Reset);
    UFUNCTION() void Deactivated(UActorComponent* Component);
    UFUNCTION() void Finished(UObject* Component);
private:
    TSharedPtr<FJsonObject> Event(const TCHAR* Kind, UObject* Source);
    TSharedPtr<FJsonObject> Event(const TCHAR* Kind, const FString& Source);
    void Bind(UFXSystemComponent* FX);
    void Sighted(UFXSystemComponent* FX, int32 WithinMs);
    bool Named(UFXSystemComponent* FX) const;
    bool Related(UFXSystemComponent* FX) const;    // On the observed actor or something attached to it.
    // Only what could still appear: new, pooled or on the observed actor. Scenery is left out at arm.
    struct FCandidate { TWeakObjectPtr<UFXSystemComponent> FX; bool Active=false; };
    TArray<FCandidate> Candidates;
    TUniquePtr<FPawnWireFXBirths> Births;
    TArray<int32> Loading;    // Created by the async loader and not finished yet.
    TMap<FString,int32> Casts;        // Sightings per asset, so that a doubled effect shows.
    int32 Followed[2]={0,0};          // Elsewhere, related. Neither can crowd out the other.
    bool Watching=false;
    double LastWatch=0;
    void CompletionHook(UFXSystemComponent* FX, bool Add);
    void Hit(bool Montage,const FString& Source,const FString& Asset,int32 N);
    TArray<FPawnWireArtHit> Hits;     // Separate from Events, which stop at 64.
    int32 Mark=0;
    TArray<FPawnWireFXState> Armed;   // Shares its index with Systems.
    TArray<FPawnWireMontagePlay> Plays;
    int32 Starts=0;
    TWeakObjectPtr<ACharacter> Subject;
    TWeakObjectPtr<AActor> FXOwner;
    FString FXFilter;
    bool Matches(UFXSystemComponent* FX) const;
    TSet<TWeakObjectPtr<UFXSystemComponent>> Initial;
    TWeakObjectPtr<UAnimInstance> Anim;
    TArray<TWeakObjectPtr<UFXSystemComponent>> Systems;
    TSharedPtr<FJsonObject> Summary;
    TArray<TSharedPtr<FJsonValue>> Events;
    double Start=0;
};
