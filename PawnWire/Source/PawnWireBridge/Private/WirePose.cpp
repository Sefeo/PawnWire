// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WirePose.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/World.h"
#include "HAL/IConsoleManager.h"
#include "Misc/EngineVersionComparison.h"

namespace PawnWire
{
FWirePose::~FWirePose()
{
    if (UObjectInitialized() && Hook.IsValid() && Mesh.IsValid()) Mesh->UnregisterOnBoneTransformsFinalizedDelegate(Hook);
}

FString FWirePose::Arm(ACharacter* Pawn,AActor* Owner,const FObject& Q)
{
    if (!IsValid(Pawn) || !Pawn->GetWorld()) return TEXT("unsupported_pose");
    Subject=Pawn;
    SubjectName=Pawn->GetName();
    Mesh=Pawn->GetMesh();
    if (!Mesh.IsValid() || !Mesh->IsRegistered() || Mesh->LeaderPoseComponent.IsValid())
        return TEXT("unsupported_pose");
    Asset=Mesh->GetSkeletalMeshAsset();
    if (!Asset.IsValid()) return TEXT("missing_skeleton");
    MeshPath=Asset->GetPathName();
    Scale0=Mesh->GetComponentScale();
    const FValues* Names;
    if (!Q->TryGetArrayField(TEXT("pose"),Names) || Names->IsEmpty() || Names->Num()>4)
        return TEXT("invalid_pose");
    for (auto& V:*Names)
    {
        FString Name;
        if (V->Type!=EJson::String || !V->TryGetString(Name) || Name.TrimStartAndEnd().IsEmpty() || Name.Len()>128)
            return TEXT("invalid_pose");
        const FName Key(*Name,FNAME_Find);
        if (Key.IsNone() || !Mesh->DoesSocketExist(Key)) return TEXT("missing_pose_point");
        if (Points.ContainsByPredicate([Key](const FPoint& P){return P.Name==Key;}))
            return TEXT("invalid_pose");
        auto& Point=Points.AddDefaulted_GetRef();
        Point.Name=Key;
        FTransform Local;
        Point.Socket=Mesh->GetSocketInfoByName(Key,Local,Point.Index)!=nullptr;
        if (!Point.Socket) Point.Index=Mesh->GetBoneIndex(Key);
        if (Point.Index==INDEX_NONE) return TEXT("missing_pose_point");
    }
    if (Q->HasField(TEXT("pose_space")))
    {
        const auto Space=Field(Q,TEXT("pose_space"));
        if (Space!=TEXT("player") && Space!=TEXT("world")) return TEXT("invalid_pose_space");
        WorldSpace=Space==TEXT("world");
    }
    if (Q->HasField(TEXT("attachment")))
    {
        if (!IsValid(Owner)) return TEXT("missing_attachment");
        const FString Name=Field(Q,TEXT("attachment"));
        if (Name.TrimStartAndEnd().IsEmpty() || Name.Len()>128) return TEXT("invalid_attachment");
        int Visits=0;
        for (auto* C:Owner->GetComponents())
        {
            if (++Visits>8192) return TEXT("attachment_scan_limit");
            auto* Scene=Cast<USceneComponent>(C);
            if (!IsValid(Scene) || !Scene->IsRegistered() || !Scene->GetName().Equals(Name,ESearchCase::IgnoreCase)) continue;
            if (Attachment.IsValid()) return TEXT("ambiguous_attachment");
            Attachment=Scene;
        }
        if (!Attachment.IsValid()) return TEXT("missing_attachment");
        AttachmentName=Attachment->GetName();
        AttachmentOwner=Owner;
        HasAttachment=true;
    }
    Start=Pawn->GetWorld()->GetTimeSeconds();
    Hook=Mesh->RegisterOnBoneTransformsFinalizedDelegate(
        FOnBoneTransformsFinalizedMultiCast::FDelegate::CreateSP(AsShared(),&FWirePose::Finalized));
    return Hook.IsValid() ? FString() : FString(TEXT("unsupported_pose"));
}

void FWirePose::Finalized()
{
    Frame.store(GFrameCounter,std::memory_order_relaxed);
}

void FWirePose::Sample(int64 Tick,bool Possessed)
{
    if (Lost) return;
    if (!Possessed || !Subject.IsValid() || !Mesh.IsValid() || !Mesh->IsRegistered() ||
        Subject->GetMesh()!=Mesh.Get() || !Asset.IsValid() || Mesh->GetSkeletalMeshAsset()!=Asset.Get() ||
        Mesh->LeaderPoseComponent.IsValid() ||
        (HasAttachment && (!Attachment.IsValid() || !Attachment->IsRegistered() || !AttachmentOwner.IsValid() ||
         Attachment->GetOwner()!=AttachmentOwner.Get() || Attachment->GetWorld()!=Subject->GetWorld())))
    { Lost=true; return; }
    if (Frame.load(std::memory_order_relaxed)!=GFrameCounter) { ++Skipped; return; }
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    // 5.7 allocates space for bones that this LOD does not populate. Check
    // the exact index list supplied to FillComponentSpaceTransforms.
    const auto IsPopulated=[this](int32 Index)
    {
        return Mesh->FillComponentSpaceTransformsRequiredBones.ContainsByPredicate(
            [Index](FBoneIndexType Bone){ return int32(Bone)==Index; });
    };
#else
    static IConsoleVariable* const SafePoseVar=IConsoleManager::Get().FindConsoleVariable(TEXT("a.UseSafeMeshPoseIndices"));
    const bool CheckValid=SafePoseVar && SafePoseVar->GetBool();
    const auto& Valid=Mesh->GetValidMeshPoseTransforms();
    const auto IsPopulated=[&](int32 Index)
    {
        return !CheckValid || !Valid.Num() || (Index<Valid.Num() && Valid[Index]);
    };
#endif
    const auto Basis=WorldSpace ? FTransform::Identity : Subject->GetActorTransform();
    FVector Positions[4];
    for (int I=0;I<Points.Num();++I)
    {
        const auto& P=Points[I];
        if (!Mesh->GetComponentSpaceTransforms().IsValidIndex(P.Index) ||
            !IsPopulated(P.Index) || !Mesh->DoesSocketExist(P.Name))
        { ++Skipped; return; }
        Positions[I]=Basis.InverseTransformPositionNoScale(Mesh->GetSocketLocation(P.Name));
        if (Positions[I].ContainsNaN()) { ++Skipped; return; }
    }
    const double Ms=(Subject->GetWorld()->GetTimeSeconds()-Start)*1000.;
    if (HasAttachment)
    {
        const FVector Delta=Basis.InverseTransformPositionNoScale(Attachment->GetComponentLocation())-Positions[0];
        if (Delta.ContainsNaN()) { ++Skipped; return; }
        const double Distance=Delta.Size();
        if (!Samples || Distance<MinDistance) MinDistance=Distance;
        if (!Samples || Distance>MaxDistance) { MaxDistance=Distance; MaxDistanceMs=Ms; PeakOffset=Delta; }
        LastDistance=Distance;
    }
    if (!Samples) { FirstMs=Ms; FirstTick=Tick; }
    else MaxGap=FMath::Max(MaxGap,Ms-LastMs);
    for (int I=0;I<Points.Num();++I)
    {
        auto& P=Points[I];
        if (Samples)
        {
            const double Step=FVector::Dist(P.Previous,Positions[I]);
            if (Step>P.Step) { P.Step=Step; P.StepMs=Ms; P.StepDtMs=Ms-LastMs; }
        }
        P.Previous=P.Last=Positions[I];
        if (!Samples) P.First=P.Last;
        const double D=FVector::Dist(P.First,P.Last);
        if (!Samples || D>P.Excursion) { P.Peak=P.Last; P.Excursion=D; P.PeakMs=Ms; }
    }
    ++Samples;
    LastMs=Ms;
    LastTick=Tick;
}

FObject FWirePose::Result() const
{
    auto R=MakeShared<FJsonObject>();
    R->SetStringField(TEXT("space"),WorldSpace ? TEXT("world") : TEXT("player"));
    R->SetStringField(TEXT("clock"),TEXT("sim_ms"));
    R->SetStringField(TEXT("mesh"),MeshPath.Left(256));
    R->SetStringField(TEXT("subject"),SubjectName.Left(128));
    auto Vector=[&](FVector V)
    {
        FValues A;
        for (double X:{V.X,V.Y,V.Z}) A.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(X*100.)/100.));
        return A;
    };
    R->SetArrayField(TEXT("scale"),Vector(Scale0));
    R->SetNumberField(TEXT("samples"),Samples);
    R->SetNumberField(TEXT("skipped"),Skipped);
    if (Lost) R->SetBoolField(TEXT("binding_lost"),true);
    if (!Samples) { R->SetStringField(TEXT("status"),TEXT("no_fresh_pose")); return R; }
    R->SetStringField(TEXT("status"),Lost || Skipped ? TEXT("partial") : TEXT("observed"));
    R->SetNumberField(TEXT("first_tick"),FirstTick);
    R->SetNumberField(TEXT("last_tick"),LastTick);
    R->SetNumberField(TEXT("first_ms"),FMath::RoundToInt(FirstMs));
    R->SetNumberField(TEXT("last_ms"),FMath::RoundToInt(LastMs));
    R->SetNumberField(TEXT("max_gap_ms"),FMath::RoundToInt(MaxGap));
    FValues Rows;
    for (const auto& P:Points)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("name"),P.Name.ToString());
        Row->SetStringField(TEXT("kind"),P.Socket ? TEXT("socket") : TEXT("bone"));
        Row->SetArrayField(TEXT("first_cm"),Vector(P.First));
        Row->SetArrayField(TEXT("last_cm"),Vector(P.Last));
        Row->SetArrayField(TEXT("peak_cm"),Vector(P.Peak));
        Row->SetNumberField(TEXT("excursion_cm"),FMath::RoundToDouble(P.Excursion*100.)/100.);
        Row->SetNumberField(TEXT("peak_ms"),FMath::RoundToInt(P.PeakMs));
        Row->SetNumberField(TEXT("step_cm"),FMath::RoundToDouble(P.Step*100.)/100.);
        Row->SetNumberField(TEXT("step_ms"),FMath::RoundToInt(P.StepMs));
        // How long the largest step took, so a jump over a long gap is recognizable.
        Row->SetNumberField(TEXT("step_dt_ms"),FMath::RoundToInt(P.StepDtMs));
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("points"),Rows);
    if (HasAttachment)
    {
        auto A=MakeShared<FJsonObject>();
        A->SetStringField(TEXT("component"),AttachmentName.Left(128));
        A->SetStringField(TEXT("relative_to"),Points[0].Name.ToString());
        A->SetNumberField(TEXT("min_cm"),FMath::RoundToDouble(MinDistance*100.)/100.);
        A->SetNumberField(TEXT("max_cm"),FMath::RoundToDouble(MaxDistance*100.)/100.);
        A->SetNumberField(TEXT("end_cm"),FMath::RoundToDouble(LastDistance*100.)/100.);
        A->SetNumberField(TEXT("peak_ms"),FMath::RoundToInt(MaxDistanceMs));
        A->SetArrayField(TEXT("peak_offset_cm"),Vector(PeakOffset));
        R->SetObjectField(TEXT("attachment"),A);
    }
    return R;
}
}
