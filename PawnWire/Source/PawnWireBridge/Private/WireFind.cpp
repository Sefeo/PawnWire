// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "Traversal.h"
#include "PawnWireAdapter.h"
#include "Camera/PlayerCameraManager.h"
#include "Components/CapsuleComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Components/SkinnedMeshComponent.h"
#include "FXSystemAsset.h"
#include "FXSystemComponent.h"
#include "Engine/Level.h"
#include "Engine/LocalPlayer.h"
#include "Engine/GameViewportClient.h"
#include "SceneView.h"
#include "Engine/StaticMesh.h"
#include "Engine/SkinnedAsset.h"
#include "Materials/Material.h"
#include "Materials/MaterialInterface.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include "PhysicsEngine/BodyInstance.h"

namespace PawnWire
{
namespace
{
bool Searchable(UMeshComponent* Mesh,AActor* Owner,UWorld* World)
{
    return IsValid(Owner) && !Owner->IsActorBeingDestroyed() && !Owner->IsHidden() &&
        Owner->GetWorld()==World && Owner->GetLevel() && Owner->GetLevel()->bIsVisible &&
        IsValid(Mesh) && Mesh->GetOwner()==Owner && Mesh->IsRegistered() && Mesh->IsVisible() &&
        !Mesh->bHiddenInGame && Mesh->Bounds.SphereRadius>0 && !Mesh->Bounds.ContainsNaN();
}

struct FMatch
{
    UMeshComponent* Mesh;
    FString Asset, Material, Physical;
    double Distance;
    double Rank=0;
    FBox2D Screen=FBox2D(ForceInit);
    bool Changed=false;
    int32 Slot=INDEX_NONE;     // Where --material matched.
};
}

FBox2D ProjectBounds(const FMatrix& Matrix,const FBoxSphereBounds& B)
{
    FBox2D Box(ForceInit);
    for (int Corner=0; Corner<8; ++Corner)
    {
        const FVector Sign((Corner&1)?1:-1,(Corner&2)?1:-1,(Corner&4)?1:-1);
        const FVector4 Clip=Matrix.TransformFVector4(FVector4(B.Origin+B.BoxExtent*Sign,1));
        if (Clip.W<=0.01) return FBox2D(ForceInit);
        Box+=FVector2D(.5+.5*Clip.X/Clip.W,.5-.5*Clip.Y/Clip.W);
    }
    return Box;
}

FString FLiveReads::RememberMesh(UMeshComponent* M)
{
    auto* Owner=M->GetOwner();
    int32 Index=Meshes.IndexOfByPredicate([&](const FFoundMesh& Ref){return Ref.Mesh.Get()==M && Ref.Owner.Get()==Owner;});
    FString Id=Index==INDEX_NONE ? LiveId(TEXT("f")) : Meshes[Index].Id;
    if (Index!=INDEX_NONE) Meshes.RemoveAt(Index);
    if (Meshes.Num()>=128) Meshes.RemoveAt(0);
    Meshes.Add({Id,M,Owner});
    return Id;
}

FString FLiveReads::RememberActor(AActor* A)
{
    const int32 Index=Actors.IndexOfByPredicate([A](const FRef& X){return X.Actor.Get()==A;});
    FString Id=Index==INDEX_NONE ? LiveId(TEXT("t")) : Actors[Index].Id;
    if (Index!=INDEX_NONE) Actors.RemoveAt(Index);
    if (Actors.Num()>=128) Actors.RemoveAt(0);
    Actors.Add({Id,A});
    return Id;
}

FObject FLiveReads::Subject(UWorld* World,const FSubject& Ref)
{
    auto* A=Ref.Actor.Get();
    auto* M=Ref.Mesh.Get();
    if (Ref.Actor.IsExplicitlyNull() && Ref.Mesh.IsExplicitlyNull()) return Status(TEXT("none"));
    if (!A && Ref.Actor.IsExplicitlyNull() && M) A=M->GetOwner();
    if (!World || !IsValid(A) || A->GetWorld()!=World || A->IsActorBeingDestroyed() ||
        !A->GetLevel() || !A->GetLevel()->bIsVisible || !A->GetRootComponent() ||
        A->IsA<AController>() || A->IsA<APlayerCameraManager>() ||
        (!Ref.Mesh.IsExplicitlyNull() && !Searchable(M,A,World)))
        return Status(TEXT("unavailable"));
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("actor"),RememberActor(A));
    if (M) R->SetStringField(TEXT("mesh"),RememberMesh(M));
    return R;
}

// Effects and the actor that owns each. Hidden ones are listed, since that may be the answer.
// Niagara bounds say little about visible particles, so there is no screen ranking.
FObject FLiveReads::FindFX(const FObject& Filter,APlayerController* PC)
{
    int32 Limit=5;
    FString Name;
    for (const auto& Pair:Filter->Values)
    {
        const auto& K=Pair.Key;
        if (K==TEXT("fx"))
        {
            bool On=false;
            if (!Pair.Value->TryGetBool(On) || !On) return Status(TEXT("invalid_search"));
        }
        else if (K==TEXT("limit"))
        {
            if (Pair.Value->Type!=EJson::Number) return Status(TEXT("invalid_search"));
            double N=Pair.Value->AsNumber();
            if (!(N>=1 && N<=32) || N!=int32(N)) return Status(TEXT("invalid_search"));
            Limit=int32(N);
        }
        else if (K==TEXT("name"))
        {
            if (Pair.Value->Type!=EJson::String || Pair.Value->AsString().TrimStartAndEnd().IsEmpty() ||
                Pair.Value->AsString().Len()>128) return Status(TEXT("invalid_filter"));
            Name=Pair.Value->AsString();
        }
        else return Status(TEXT("invalid_search"));
    }
    struct FHit { UFXSystemComponent* FX; bool Active; double Distance; };
    auto Before=[](const FHit& L,const FHit& R){ return L.Active!=R.Active ? L.Active : L.Distance<R.Distance; };
    bool FromCamera=false;
    const FVector Origin=SearchOrigin(PC,FromCamera);
    TArray<FHit> Best;
    int Budget=65536, Count=0;
    for (auto* Level:PC->GetWorld()->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A:Level->Actors)
        {
            if (--Budget<0) break;
            if (!IsValid(A) || A->IsActorBeingDestroyed()) continue;
            for (auto* C:A->GetComponents())
            {
                if (--Budget<0) break;
                auto* FX=Cast<UFXSystemComponent>(C);
                if (!IsValid(FX) || !FX->IsRegistered() || FX->GetOwner()!=A) continue;
                if (!Name.IsEmpty() && !FX->GetName().Contains(Name) && !A->GetName().Contains(Name) &&
                    !A->GetClass()->GetName().Contains(Name) && !GetNameSafe(FX->GetFXSystemAsset()).Contains(Name)) continue;
                FHit Hit{FX,FX->IsActive(),FVector::Distance(FX->GetComponentLocation(),Origin)};
                ++Count;
                int32 J=0;
                while (J<Best.Num() && !Before(Hit,Best[J])) ++J;
                if (J<Limit)
                {
                    Best.Insert(Hit,J);
                    if (Best.Num()>Limit) Best.Pop();
                }
            }
            if (Budget<0) break;
        }
        if (Budget<0) break;
    }
    FValues Rows;
    for (const auto& Hit:Best)
    {
        auto* FX=Hit.FX;
        auto* Owner=FX->GetOwner();
        auto Row=Status(TEXT("ok"));
        Row->SetStringField(TEXT("handle"),RememberActor(Owner));
        Row->SetStringField(TEXT("owner_class"),Owner->GetClass()->GetName().Left(128));
        Row->SetStringField(TEXT("component"),FX->GetName().Left(128));
        Row->SetStringField(TEXT("asset"),GetNameSafe(FX->GetFXSystemAsset()).Left(128));
        Row->SetStringField(TEXT("parent"),GetNameSafe(FX->GetAttachParent()).Left(128));
        Row->SetStringField(TEXT("socket"),FX->GetAttachSocketName().ToString().Left(128));
        Row->SetBoolField(TEXT("active"),Hit.Active);
        Row->SetBoolField(TEXT("visible"),FX->IsVisible() && !Owner->IsHidden());
        Row->SetNumberField(TEXT("cm"),FMath::RoundToDouble(Hit.Distance));
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    auto R=Status(TEXT("ok"));
    R->SetBoolField(TEXT("incomplete"),Budget<0);
    R->SetBoolField(TEXT("truncated"),Budget<0 || Count>Limit);
    R->SetNumberField(TEXT("matches"),Count);
    R->SetArrayField(TEXT("effects"),Rows);
    if (FromCamera) R->SetStringField(TEXT("origin"),TEXT("camera"));
    return R;
}

// Search live components, never load an asset or stream a level for discovery.
FObject FLiveReads::Find(const FObject& Filter,APlayerController* PC,bool Select)
{
    // A nested @(find ...) selects a mesh, so an effect search cannot serve it.
    if (Filter->HasField(TEXT("fx"))) return Select ? Status(TEXT("invalid_selector")) : FindFX(Filter,PC);
    int32 Limit=5;
    bool Nearest=false;
    bool Filtered=false, ChangedOnly=false;
    const bool Spatial=Filter->HasField(TEXT("screen_x"));
    FVector2D Aim(.5,.5);
    double Radius=0;
    FSceneViewProjectionData Projection;
    FMatrix Matrix=FMatrix::Identity;
    if (Spatial)
    {
        if (!Filter->TryGetNumberField(TEXT("screen_x"),Aim.X) ||
            !Filter->TryGetNumberField(TEXT("screen_y"),Aim.Y) ||
            !Filter->TryGetNumberField(TEXT("radius"),Radius) ||
            !(Aim.X>=0 && Aim.X<=1 && Aim.Y>=0 && Aim.Y<=1 && Radius>=0 && Radius<=1))
            return Status(TEXT("invalid_search"));
        auto* Local=PC->GetLocalPlayer();
        auto* View=PC->GetWorld()->GetGameViewport();
        if (!Local || !View || !View->Viewport || !Local->GetProjectionData(View->Viewport,Projection))
            return Status(TEXT("no_viewport"));
        Matrix=Projection.ComputeViewProjectionMatrix();
        Filtered=true;
    }
    for (const auto& Pair:Filter->Values)
    {
        const auto& K=Pair.Key;
        if (Spatial && (K==TEXT("screen_x") || K==TEXT("screen_y") || K==TEXT("radius"))) continue;
        if (K==TEXT("changed"))
        {
            if (!Pair.Value->TryGetBool(ChangedOnly) || !ChangedOnly) return Status(TEXT("invalid_search"));
            Filtered=true;
        }
        else if (K==TEXT("nearest"))
        {
            if (Pair.Value->Type!=EJson::Boolean) return Status(TEXT("invalid_search"));
            Nearest=Pair.Value->AsBool();
        }
        else if (K==TEXT("limit"))
        {
            if (Pair.Value->Type!=EJson::Number) return Status(TEXT("invalid_search"));
            double N=Pair.Value->AsNumber();
            if (!(N>=1 && N<=32) || N!=int32(N)) return Status(TEXT("invalid_search"));
            Limit=int32(N);
        }
        else
        {
            if (K!=TEXT("name") && K!=TEXT("class") && K!=TEXT("material") &&
                K!=TEXT("physmat") && K!=TEXT("tag")) return Status(TEXT("invalid_search"));
            if (Pair.Value->Type!=EJson::String || Pair.Value->AsString().TrimStartAndEnd().IsEmpty() ||
                Pair.Value->AsString().Len()>128) return Status(TEXT("invalid_filter"));
            Filtered=true;
        }
    }
    if (!Filtered) return Status(TEXT("selector_required"));
    if (Spatial && Nearest) return Status(TEXT("invalid_search"));
    if (ChangedOnly && !VisualObserved) return Status(TEXT("no_observation"));
    TSet<UMeshComponent*> Changed;
    if (Spatial || ChangedOnly)
    {
        TSet<FString> Handles;
        for (const auto& V:RecentVisuals) Handles.Add(Field(V->AsObject(),TEXT("handle")));
        for (const auto& Ref:Meshes)
            if (Handles.Contains(Ref.Id) && Ref.Mesh.IsValid()) Changed.Add(Ref.Mesh.Get());
    }
    const auto Name=Field(Filter,TEXT("name")), Class=Field(Filter,TEXT("class")), Tag=Field(Filter,TEXT("tag"));
    const auto Material=Field(Filter,TEXT("material")), Phys=Field(Filter,TEXT("physmat"));
    // Nested selection must see the runner-up even with --limit 1.
    const int32 Keep=Select ? 2 : Limit;
    const FName TagId(*Tag,FNAME_Find);
    bool FromCamera=false;
    const FVector Origin=SearchOrigin(PC,FromCamera);
    const APawn* Possessed=PC->GetPawn();
    TArray<FMatch> Best;
    int Budget=65536, Slots=32768, Count=0;
    bool Partial=ChangedOnly && VisualPartial;
    for (auto* Level:PC->GetWorld()->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A:Level->Actors)
        {
            if (--Budget<0) break;
            if (!IsValid(A) || A->IsHidden() || A->IsActorBeingDestroyed()) continue;
            for (auto* C:A->GetComponents())
            {
                if (--Budget<0) break;
                auto* M=Cast<UMeshComponent>(C);
                if (!Searchable(M,A,PC->GetWorld())) continue;
                if (ChangedOnly && !Changed.Contains(M)) continue;
                if (!Tag.IsEmpty() && (TagId.IsNone() || (!A->ActorHasTag(TagId) && !M->ComponentHasTag(TagId)))) continue;
                if (!Class.IsEmpty() && !A->GetClass()->GetName().Contains(Class) && !M->GetClass()->GetName().Contains(Class)) continue;
                FString Asset;
                if (auto* Static=Cast<UStaticMeshComponent>(M)) Asset=GetNameSafe(Static->GetStaticMesh().Get());
                else if (auto* Skin=Cast<USkinnedMeshComponent>(M)) Asset=GetNameSafe(Skin->GetSkinnedAsset());
                if (!Name.IsEmpty() && !M->GetName().Contains(Name) && !A->GetName().Contains(Name) && !Asset.Contains(Name)) continue;
                FString Mat, Physical;
                if (!Phys.IsEmpty())
                {
                    if (auto* Body=M->GetBodyInstance())
                        if (auto* P=Body->GetSimplePhysicalMaterial(); P && P->GetName().Contains(Phys)) Physical=P->GetName();
                }
                const int32 Total=M->GetNumMaterials();
                int32 I=0, Slot=INDEX_NONE;
                for (; I<FMath::Min(32,Total); ++I)
                {
                    if (--Slots<0) break;
                    auto* MI=M->GetMaterial(I);
                    if (!MI) continue;
                    if (Mat.IsEmpty() || (!Material.IsEmpty() && !Mat.Contains(Material)))
                    {
                        Mat=MI->GetName();
                        if (!Material.IsEmpty() && !Mat.Contains(Material))
                            if (auto* Base=MI->GetMaterial()) Mat=Base->GetName();
                    }
                    if (!Material.IsEmpty() && Slot==INDEX_NONE && Mat.Contains(Material)) Slot=I;
                    if (!Phys.IsEmpty() && Physical.IsEmpty())
                        if (auto* P=MI->GetPhysicalMaterial(); P && P->GetName().Contains(Phys)) Physical=P->GetName();
                    if ((Material.IsEmpty() || Mat.Contains(Material)) && (Phys.IsEmpty() || !Physical.IsEmpty())) break;
                }
                if ((!Material.IsEmpty() && !Mat.Contains(Material)) || (!Phys.IsEmpty() && Physical.IsEmpty()))
                {
                    if (I<Total) Partial=true;
                    continue;
                }
                const double Distance=FMath::Sqrt(M->Bounds.GetBox().ComputeSquaredDistanceToPoint(Origin));
                FMatch Candidate{M,Asset,Mat,Physical,Distance};
                Candidate.Rank=Distance;
                Candidate.Changed=Changed.Contains(M);
                Candidate.Slot=Slot;
                if (Spatial)
                {
                    // Normalized viewport coordinates. Ignore boxes crossing the camera plane.
                    auto& Box=Candidate.Screen;
                    Box=ProjectBounds(Matrix,M->Bounds);
                    if (!Box.bIsValid || Box.Max.X<0 || Box.Max.Y<0 || Box.Min.X>1 || Box.Min.Y>1) continue;
                    const double Gap=FMath::Sqrt(Box.ComputeSquaredDistanceToPoint(Aim));
                    if (Gap>Radius) continue;
                    Candidate.Rank=Gap*4+(Box.GetCenter()-Aim).Size()+.05*Box.GetSize().Size()
                        -(Candidate.Changed ? .03 : 0.);
                }
                ++Count;
                int32 J=0;
                while (J<Best.Num() && Best[J].Rank<=Candidate.Rank) ++J;
                if (J<Keep)
                {
                    Best.Insert(MoveTemp(Candidate),J);
                    if (Best.Num()>Keep) Best.Pop();
                }
            }
            if (Budget<0) break;
        }
        if (Budget<0) break;
    }
    Partial |= Budget<0;
    auto R=Status(TEXT("ok"));
    R->SetBoolField(TEXT("incomplete"),Partial);
    R->SetBoolField(TEXT("truncated"),Partial || Count>Limit);
    R->SetNumberField(TEXT("matches"),Count);
    if (Select)
    {
        if (Partial) return Status(TEXT("incomplete_search"));
        if (!Count) return Status(TEXT("mesh_unavailable"));
        if (Count>1 && (!Nearest || Best[1].Distance-Best[0].Distance<=1.))
            return Status(TEXT("ambiguous_mesh"));
        Limit=1;
    }
    FValues Rows;
    for (const auto& Item:Best)
    {
        if (Rows.Num()==Limit) break;
        auto* M=Item.Mesh;
        auto* Owner=M->GetOwner();
        const FString Id=RememberMesh(M);
        auto Row=Status(TEXT("ok"));
        Row->SetStringField(TEXT("handle"),Id);
        Row->SetStringField(TEXT("actor"),Owner->GetName().Left(128));
        Row->SetStringField(TEXT("name"),M->GetName().Left(128));
        Row->SetStringField(TEXT("class"),M->GetClass()->GetName().Left(128));
        Row->SetStringField(TEXT("owner_class"),Owner->GetClass()->GetName().Left(128));
        Row->SetStringField(TEXT("parent"),GetNameSafe(M->GetAttachParent()).Left(128));
        Row->SetStringField(TEXT("socket"),M->GetAttachSocketName().ToString().Left(128));
        if (Item.Slot!=INDEX_NONE) Row->SetNumberField(TEXT("slot"),Item.Slot);
        if (!Item.Asset.IsEmpty()) Row->SetStringField(TEXT("asset"),Item.Asset.Left(128));
        if (!Item.Material.IsEmpty()) Row->SetStringField(TEXT("material"),Item.Material.Left(128));
        if (!Item.Physical.IsEmpty()) Row->SetStringField(TEXT("physmat"),Item.Physical.Left(128));
        if (Spatial)
        {
            FValues Bounds;
            for (double V:{Item.Screen.Min.X,Item.Screen.Min.Y,Item.Screen.Max.X,Item.Screen.Max.Y})
                Bounds.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V*1000)/1000));
            Row->SetArrayField(TEXT("screen_bounds"),Bounds);
            Row->SetBoolField(TEXT("changed"),Item.Changed);
            Row->SetBoolField(TEXT("pawn_owned"),Possessed && Owner==Possessed);
            Row->SetStringField(TEXT("evidence"),TEXT("projected_bounds"));
        }
        Row->SetNumberField(TEXT("cm"),FMath::RoundToDouble(Item.Distance));
        FSample::Vector(Row,TEXT("center"),M->Bounds.Origin);
        FSample::Vector(Row,TEXT("extent"),M->Bounds.BoxExtent);
        if (Select) return Row;
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("meshes"),Rows);
    if (FromCamera) R->SetStringField(TEXT("origin"),TEXT("camera"));
    return R;
}

FObject FLiveReads::SelectMesh(const FObject& Q,APlayerController* PC,UMeshComponent*& Mesh)
{
    Mesh=nullptr;
    FString Id=Field(Q,TEXT("mesh"));
    auto Selected=Status(TEXT("ok"));
    if (Q->HasField(TEXT("find")))
    {
        const FObject* Filter;
        if (Q->HasField(TEXT("mesh")) || !Q->TryGetObjectField(TEXT("find"),Filter)) return Status(TEXT("invalid_selector"));
        Selected=Find(*Filter,PC,true);
        if (Field(Selected,TEXT("status"))!=TEXT("ok")) return Selected;
        Id=Field(Selected,TEXT("handle"));
    }
    for (const auto& Ref:Meshes)
    {
        if (Ref.Id!=Id || !Searchable(Ref.Mesh.Get(),Ref.Owner.Get(),PC->GetWorld())) continue;
        Mesh=Ref.Mesh.Get();
        Selected->SetStringField(TEXT("handle"),Id);
        return Selected;
    }
    return Status(TEXT("stale_mesh"));
}

// Check each side nearest the player first, then side midpoints and corners.
// Use the character's own collision responses and floor slope policy.
bool FLiveReads::Stand(ACharacter* Pawn,UMeshComponent* Mesh,double Offset,FVector& To,FVector& Aim)
{
    auto* Capsule=Pawn->GetCapsuleComponent();
    auto* Movement=Pawn->GetCharacterMovement();
    if (Mesh->GetOwner()==Pawn || !Capsule || Capsule!=Pawn->GetRootComponent() ||
        !Capsule->IsQueryCollisionEnabled() || !Movement ||
        !Movement->GetGravityDirection().Equals(-FVector::UpVector) ||
        !Capsule->GetUpVector().Equals(FVector::UpVector)) return false;
    const double Radius=Capsule->GetScaledCapsuleRadius(), Half=Capsule->GetScaledCapsuleHalfHeight();
    if (!(Half>=Radius && Radius>0)) return false;
    const FBox Box=Mesh->Bounds.GetBox();
    const FVector Pos=Pawn->GetActorLocation(), Center=Box.GetCenter();
    auto* World=Pawn->GetWorld();
    const auto Channel=Capsule->GetCollisionObjectType();
    const FCollisionResponseParams Responses(Capsule->GetCollisionResponseToChannels());
    const FCollisionQueryParams Params(SCENE_QUERY_STAT(PawnWireStand),false,Pawn);
    const auto Shape=FCollisionShape::MakeCapsule(Radius,Half);
    TArray<FVector> Sites;
    for (int Axis=0; Axis<2; ++Axis)
    {
        const int Along=1-Axis;
        for (int Sign:{-1,1})
        {
            FVector Site=Center;
            Site[Axis]+=Sign*(Mesh->Bounds.BoxExtent[Axis]+Radius+Offset);
            for (double Coord:{FMath::Clamp(Pos[Along],Box.Min[Along],Box.Max[Along]),
                               Center[Along],Box.Min[Along],Box.Max[Along]})
            {
                Site[Along]=Coord;
                Sites.AddUnique(Site);
            }
        }
    }
    Sites.Sort([&](const FVector& L,const FVector& R){return FVector::DistSquared2D(L,Pos)<FVector::DistSquared2D(R,Pos);});
    for (auto Site:Sites)
    {
        Site.Z=FMath::Clamp(Pos.Z-Half,Box.Min.Z,Box.Max.Z);
        const FVector Up=FVector::UpVector;
        FHitResult Ground;
        if (!World->SweepSingleByChannel(Ground,Site+Up*(Half+300),Site+Up*(Half-500),
                FQuat::Identity,Channel,Shape,Params,Responses) || !Ground.IsValidBlockingHit() ||
            !Movement->IsWalkable(Ground) || !Ground.GetComponent() || Ground.GetComponent()==Mesh ||
            Ground.GetComponent()->IsSimulatingPhysics()) continue;
        const FVector Candidate=Ground.Location+Up*2.;
        if (Candidate.ContainsNaN() || Candidate.GetAbsMax()>=HALF_WORLD_MAX ||
            World->OverlapBlockingTestByChannel(Candidate,FQuat::Identity,Channel,Shape,Params,Responses)) continue;
        // A sweep grazing a ledge does not establish support below the center.
        FHitResult Floor;
        if (!World->LineTraceSingleByChannel(Floor,Candidate,Candidate-Up*(Half+Movement->MaxStepHeight+3),
                Channel,Params,Responses) || !Floor.IsValidBlockingHit() || !Movement->IsWalkable(Floor) ||
            Floor.GetComponent()!=Ground.GetComponent()) continue;
        To=Candidate;
        Aim=Box.GetClosestPointTo(To);
        return true;
    }
    return false;
}
}
