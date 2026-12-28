// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include <atomic>

class USkeletalMeshComponent;
class USkeletalMesh;
class USceneComponent;

namespace PawnWire
{
// Owned by a single plan. Finalization marks the frame, world tick end reads attachments.
struct FWirePose : TSharedFromThis<FWirePose>
{
    ~FWirePose();
    FString Arm(ACharacter* Pawn,AActor* Owner,const FObject& Query);
    void Sample(int64 Tick,bool Possessed);
    FObject Result() const;
private:
    void Finalized();
    struct FPoint
    {
        FName Name;
        int32 Index=INDEX_NONE;
        bool Socket=false;
        FVector First{}, Last{}, Previous{}, Peak{};
        double Excursion=0, PeakMs=0, Step=0, StepMs=0, StepDtMs=0;
    };
    TArray<FPoint> Points;
    TWeakObjectPtr<ACharacter> Subject;
    TWeakObjectPtr<USkeletalMeshComponent> Mesh;
    TWeakObjectPtr<USkeletalMesh> Asset;
    TWeakObjectPtr<USceneComponent> Attachment;
    TWeakObjectPtr<AActor> AttachmentOwner;
    FDelegateHandle Hook;
    std::atomic<uint64> Frame{MAX_uint64};
    bool WorldSpace=false, Lost=false, HasAttachment=false;
    int32 Samples=0, Skipped=0;
    int64 FirstTick=0, LastTick=0;
    double Start=0, FirstMs=0, LastMs=0, MaxGap=0;
    double MinDistance=0, MaxDistance=0, MaxDistanceMs=0, LastDistance=0;
    FVector PeakOffset{}, Scale0{};
    FString SubjectName, MeshPath, AttachmentName;
};
}
