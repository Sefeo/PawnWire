// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
class UPrimitiveComponent;

namespace PawnWire
{
struct FLiveReads;

// The size of a component's own shape, at its scale and without where it is or which way it faces.
FVector LocalExtent(const UPrimitiveComponent* Component);

// Scoped to one batch or named scene mark. Weak identities distinguish new allocations from pooled components.
struct FLiveDelta
{
    struct FVisual
    {
        TWeakObjectPtr<AActor> Owner;
        FString Name, Material;
        FVector Center=FVector::ZeroVector, Extent=FVector::ZeroVector;
        TOptional<uint32> Geometry;
        bool InFrame=false;
        bool Visible=false, Active=false, Near=false, PlayerMesh=false;
        bool Deformable=false;      // A procedural or dynamic mesh, whose vertices the game can move.
        FVector Local=FVector::ZeroVector;
    };
    // A mesh whose own size changed: the first size seen and the latest.
    struct FDeform { FVector Start=FVector::ZeroVector, End=FVector::ZeroVector; bool New=false; };
    using FDeforms=TMap<TWeakObjectPtr<USceneComponent>,FDeform>;
    TMap<TWeakObjectPtr<USceneComponent>,FVisual> Visuals;
    TMap<TWeakObjectPtr<AActor>,FString> Actors;
    TArray<FString> Text;
    FVector Position=FVector::ZeroVector, Velocity=FVector::ZeroVector;
    FRotator View=FRotator::ZeroRotator;
    FString Montage;
    bool Ground=false, Cursor=false, Partial=false, HasVelocity=false;
    int32 Visited=0, Eligible=0, Comparable=0, Sampled=0, SampleLimit=0;
    FString ScanLimit;
    void Report(const FObject& Row) const;
    void Sample(APawn* Pawn,APlayerController* PC,UGameViewportClient* V,bool Scene=false,const FLiveDelta* Baseline=nullptr);
    bool Compare(const FLiveDelta& Before,FLiveReads* Reads,const FObject& Row,int Limit,FDeforms* Deformed=nullptr) const;
};
}
