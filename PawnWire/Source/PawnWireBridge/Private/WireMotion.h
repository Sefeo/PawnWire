// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "Traversal.h"
#include "WireObservation.h"
#include "GameFramework/ProjectileMovementComponent.h"

namespace PawnWire
{
struct FWireMotion
{
    struct FPoint
    {
        double Time=0, Wall=0;
        int64 Tick=0;
        FVector Pos{}, Root{}, Native{}, Player{}, Velocity{}, Acceleration{}, Normal{}, Impact{}, Camera{}, Forward{}, Local{}, ParentVelocity{};
        FRotator Rotation{};
        double Angular=0, Residual=0;
        FVector ComponentVelocity{}, Filtered{}, Extent{};
        FString Derived;
        FString Event, Other;
        bool Valid=false;
    };
    struct FTrack
    {
        TWeakObjectPtr<AActor> Actor;
        TWeakObjectPtr<USceneComponent> Part;
        TWeakObjectPtr<UProjectileMovementComponent> Projectile;
        TStrongObjectPtr<UPawnWireListener> Listener;
        TWeakObjectPtr<USceneComponent> Parent;
        bool Hidden=false, Collision=false, Dormant=false;
        FString Name, Component;
        FPoint Last;
        TSet<FString> Events;
        double Crossing=-1, Apex=-BIG_NUMBER, Peak=0, Path=0, Closest=BIG_NUMBER, Launch=-1, Speed=0, Closing=0;
        int Count=0, Segment=0, ValidCount=0;
        bool Reused=false;
        bool Ended=false;
    };
    struct FRow { int Index; FPoint Point; };
    TArray<FTrack> Tracks;
    TArray<FRow> Rows;
    TMap<FString,TArray<FRow>> Archived;
    int PriorDrops=0;
    FActorHooks* Hooks=nullptr;
    TWeakObjectPtr<ACharacter> Player;
    FObject Arm, Pending, Receipt;
    TArray<TWeakObjectPtr<AActor>> Deferred;
    int Late=0;
    FTraversal Input;
    FString RunId;
    int Locked=-1, Drops=0, Frames=0, Aligned=0, Saturated=0;
    int64 DiscoveryTick=0,Tick=0, Press=-1, Started=-1;
    double Start=0, Begin=0, ErrorSum=0, Occlusion=-1, LastLock=-1;
    int BlockedFrames=0;
    TArray<double> Errors;
    bool Active() const { return Hooks!=nullptr; }
    static bool Valid(const FObject& Q,FString& Binding,const FCatalog& Catalog);
    void Add(AActor* A,const FString& Event,USceneComponent* Part=nullptr);
    void Sample(int I,const FString& Event,AActor* Other=nullptr,const FHitResult* Hit=nullptr);
    void Frame();
    void Unbind(FTrack& T);
    void Stop();
    void Release();
    FObject Summary(int I) const;
    FObject Page(const FObject& Q) const;
    FObject Step(const FObject& Q,const FString& Id,ACharacter* Pawn,FLiveReads& Reads,
        FActorHooks& Bus,const FCatalog& Catalog,UGameViewportClient* V,int64 FrameId);
    void Drive(APlayerController* PC,UEnhancedPlayerInput* Owner);
    void Done(const FString& Code);
};
}
