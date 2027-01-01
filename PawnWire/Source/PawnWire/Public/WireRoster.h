// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "Engine/NetDriver.h"
#include "WireObservation.h"

namespace PawnWire
{
PAWNWIRE_API const TArray<FKey>& PeerButtons();

// All state lives on the game thread. A listen host has two addresses but one node.
struct PAWNWIRE_API FRoster
{
    static double HostMs() { return FPlatformTime::Seconds()*1000.; }
    static FString Role(const AActor* P);
    // The network identity both ends share, or empty. Under Iris it reads "iris:N".
    static FString GuidOf(UNetDriver* Driver,const UObject* Obj);
    // The object with the same identity in another machine's world, or null.
    static UObject* SameObject(UNetDriver* From,const UObject* Object,UNetDriver* To,UWorld* World);
    struct FNode
    {
        FString Id=LiveId(TEXT("w")), Seat;
        int32 Instance=0;
        int64 Tick=0;
        double Last=0, Gap=0, Sample=0;
        TWeakObjectPtr<UWorld> World;
        TWeakObjectPtr<UNetDriver> Driver;
        TWeakObjectPtr<APlayerController> Controller;
        TWeakObjectPtr<APawn> Pawn;
        // The seat belongs to the player, so this stays while there is no pawn.
        TWeakObjectPtr<APlayerState> State;
        int32 Bound=0;      // The revision at which the controller, pawn, driver or input last changed.
        TWeakObjectPtr<UPlayerInput> Raw;
        uint64 CaptureEpoch=0, InputEpoch=0;
        TSet<FKey> Recorded;
        TMap<FName,FVector> Held;
        FCatalog Inputs;
        bool Server=false;
        bool CleanupFailed=false;
    };

    TArray<FNode> Nodes;
    FString Target;
    int32 Serial=0;
    TMap<int32,FString> Seats;
    FObservationSink* Capture=nullptr;
    int32 Revision=0;
    TArray<TPair<FString,int32>> Targets;    // Recent target tokens and the revision each one described.
    TFunction<bool(UNetDriver*)> IsFixture;
    bool Sync(FObservationSink& Recorder);
    FNode* Find(const FString& Alias);
    APawn* Resolve(FNode& View,FNode& Owner);
    // The pawn the player has as one machine knows it now. It may be the old one for a moment after a respawn.
    APawn* Replica(FNode& View,FNode& Owner);
    FObject Network();
    void Observe(UWorld* W,FObservationSink& Recorder);
};
}
