// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"

class UMeshComponent;
class UMaterialInterface;
class UTexture;
namespace PawnWire
{
struct FSurfaceValue
{
    TOptional<float> Scalar;
    TOptional<FLinearColor> Vector;
    TWeakObjectPtr<UTexture> Texture;
    // Like limits the lookup to the types that value has, since a parameter never changes its type.
    static FSurfaceValue Read(UMaterialInterface* Mat,const FName& Key,const FSurfaceValue* Like=nullptr);
    double Distance(const FSurfaceValue& Other) const;
    FObject Json() const;
};

// A single mesh slot. The receipt compares the two plan boundaries. Named parameters are also
// checked every tick, so that a flash which is over by the end still shows.
struct FSurfaceRead
{
    struct FTrack
    {
        FName Key;
        FSurfaceValue Base, Peak;
        double Most=0;
        int32 First=-1, Last=-1;
    };
    TArray<FTrack> Tracks;    // Shares its index with Names.
    FString Other;            // First different material seen in the slot.
    int32 OtherFirst=-1, OtherLast=-1;
    double Start=0;
    void Watch();
    TWeakObjectPtr<UMeshComponent> Mesh;
    TWeakObjectPtr<AActor> Owner;
    TWeakObjectPtr<UMaterialInterface> Material;
    int32 Slot=0;
    TArray<FString> Names;
    FObject Before;
    FString Arm(UMeshComponent* Component,const FObject& Query);
    FObject Sample(UMaterialInterface* Mat) const;
    FObject Finish() const;
};
}
