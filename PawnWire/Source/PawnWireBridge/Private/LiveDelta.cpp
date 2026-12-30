// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LiveDelta.h"
#include "LiveUI.h"
#include "Traversal.h"
#include "Components/MeshComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Animation/AnimInstance.h"
#include "Animation/AnimMontage.h"
#include "Materials/MaterialInterface.h"
#include "Engine/Level.h"
#include "Engine/LocalPlayer.h"
#include "Engine/GameViewportClient.h"
#include "SceneView.h"

namespace PawnWire
{
FVector LocalExtent(const UPrimitiveComponent* Component)
{
    return Component->CalcBounds(FTransform(FQuat::Identity,FVector::ZeroVector,Component->GetComponentScale())).BoxExtent;
}

void FLiveDelta::Sample(APawn* Pawn,APlayerController* PC,UGameViewportClient* V,bool Scene,const FLiveDelta* Baseline)
{
    Position=Pawn->GetActorLocation();
    HasVelocity=ReadPawnVelocity(*Pawn,Velocity);
    // Only a Character has a floor state and a known mesh.
    const auto* Character=Cast<ACharacter>(Pawn);
    const auto* Movement=Character ? Character->GetCharacterMovement() : nullptr;
    const USkeletalMeshComponent* Skel=Character ? Character->GetMesh() : nullptr;
    Ground=Movement && Movement->IsMovingOnGround();
    Cursor=PC->bShowMouseCursor;
    FVector Eye;
    PC->GetPlayerViewPoint(Eye,View);
    if (Skel)
        if (auto* Instance=Skel->GetAnimInstance()) Montage=GetNameSafe(Instance->GetCurrentActiveMontage());
    const auto Hud=Scene ? MakeShared<FJsonObject>() : FLiveUI::Labels(V);
    const FValues* Labels;
    if (Hud->TryGetArrayField(TEXT("labels"),Labels))
        for (const auto& Label:*Labels) Text.Add(Field(Label->AsObject(),TEXT("text")));
    constexpr int32 VisitLimit=32768, ComponentLimit=8192;
    // Preserve the original worst-case sample volume, shared across eligible meshes.
    constexpr int32 VertexBudget=64*4096, MeshLimit=1024;
    TArray<UMeshComponent*> Candidates;
    // Compute the projection once for all components in a scene snapshot.
    FMatrix Matrix=FMatrix::Identity;
    bool Project=false;
    if (Scene)
    {
        FSceneViewProjectionData Projection;
        auto* Local=PC->GetLocalPlayer();
        Project=Local && V && V->Viewport && Local->GetProjectionData(V->Viewport,Projection);
        if (Project) Matrix=Projection.ComputeViewProjectionMatrix();
    }
    for (auto* Level:Pawn->GetWorld()->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A:Level->Actors)
        {
            if (++Visited>VisitLimit) { ScanLimit=TEXT("visit_limit"); break; }
            if (!IsValid(A) || A->IsActorBeingDestroyed()) continue;
            Actors.Add(A,A->GetName().Left(64));
            for (auto* C:A->GetComponents())
            {
                if (++Visited>VisitLimit) { ScanLimit=TEXT("visit_limit"); break; }
                auto* P=Cast<UPrimitiveComponent>(C);
                if (!IsValid(P)) continue;
                auto* M=Cast<UMeshComponent>(P);
                if (!M && !P->GetClass()->GetName().Contains(TEXT("Niagara")) &&
                    !P->GetClass()->GetName().Contains(TEXT("ParticleSystem"))) continue;
                if (Visuals.Num()>=ComponentLimit) { ScanLimit=TEXT("component_limit"); break; }
                auto& Item=Visuals.Add(P);
                Item.Owner=A;
                Item.PlayerMesh=M && M==Skel;
                Item.Name=P->GetName().Left(64);
                Item.Visible=!A->IsHidden() && P->IsRegistered() && P->IsVisible() && !P->bHiddenInGame;
                Item.Active=P->IsActive();
                Item.Center=P->Bounds.Origin;
                Item.Extent=P->Bounds.BoxExtent;
                Item.Near=Item.Visible && !P->Bounds.ContainsNaN() &&
                    P->Bounds.GetBox().ComputeSquaredDistanceToPoint(Position)<=2500.*2500.;
                if (Project && Item.Visible && !P->Bounds.ContainsNaN())
                {
                    const FVector4 Clip=Matrix.TransformFVector4(FVector4(Item.Center,1));
                    Item.InFrame=Clip.W>.01 && FMath::Abs(Clip.X)<=Clip.W && FMath::Abs(Clip.Y)<=Clip.W;
                    Item.Near |= Item.InFrame;
                }
                if (M && Item.Near)
                    for (const UClass* Class=M->GetClass(); Class; Class=Class->GetSuperClass())
                        if (Class->GetName()==TEXT("ProceduralMeshComponent") || Class->GetName()==TEXT("DynamicMeshComponent"))
                        {
                            Item.Deformable=true;
                            Item.Local=LocalExtent(M);
                            break;
                        }
                if (Scene && Item.Near && M && (M->GetClass()->GetName()==TEXT("ProceduralMeshComponent") ||
                    M->GetClass()->GetName()==TEXT("DynamicMeshComponent")))
                {
                    ++Eligible;
                    // Newly visible components already have appearance evidence. Compare
                    // only existing signatures at exactly the baseline sampling density.
                    const auto* Old=Baseline ? Baseline->Visuals.Find(P) : nullptr;
                    if (!Baseline || (Old && Old->Near))
                    {
                        ++Comparable;
                        if (!Baseline || Old->Geometry.IsSet()) Candidates.Add(M);
                    }
                }
                if (Item.Near && M)
                    for (int I=0; I<FMath::Min(4,M->GetNumMaterials()); ++I)
                        Item.Material+=(I ? TEXT(",") : TEXT(""))+GetNameSafe(M->GetMaterial(I)).Left(48);
            }
            if (!ScanLimit.IsEmpty()) break;
        }
        if (!ScanLimit.IsEmpty()) break;
    }
    Partial=!ScanLimit.IsEmpty();
    if (!Scene) return;
    SampleLimit=Baseline ? Baseline->SampleLimit :
        FMath::Clamp(VertexBudget/FMath::Max(1,Eligible),VertexBudget/MeshLimit,4096);
    for (int32 I=0; I<FMath::Min(MeshLimit,Candidates.Num()); ++I)
    {
        auto* Mesh=Candidates[I];
        auto& Item=Visuals.FindChecked(Mesh);
        Item.Geometry=FLiveReads::GeometrySignature(Mesh,SampleLimit);
        if (Item.Geometry.IsSet()) ++Sampled;
    }
}

void FLiveDelta::Report(const FObject& Row) const
{
    Row->SetNumberField(TEXT("components"),Visuals.Num());
    Row->SetNumberField(TEXT("visited"),Visited);
    Row->SetBoolField(TEXT("partial"),Partial);
    if (Partial) Row->SetStringField(TEXT("scan_limit"),ScanLimit);
    Row->SetNumberField(TEXT("geometry_eligible"),Eligible);
    Row->SetNumberField(TEXT("geometry_requested"),Comparable);
    Row->SetNumberField(TEXT("geometry_sampled"),Sampled);
    Row->SetNumberField(TEXT("geometry_sample_limit"),SampleLimit);
    Row->SetBoolField(TEXT("geometry_partial"),Sampled<Comparable);
}

bool FLiveDelta::Compare(const FLiveDelta& Before,FLiveReads* Reads,const FObject& Row,int Limit,FDeforms* Deformed) const
{
    if (Deformed)
        for (const auto& Pair:Visuals)
        {
            const auto& X=Pair.Value;
            if (!X.Deformable || !X.Visible) continue;
            const auto* Old=Before.Visuals.Find(Pair.Key);
            if (!Old || !Old->Deformable)
            {
                if (!Before.Partial && !Deformed->Contains(Pair.Key)) Deformed->Add(Pair.Key,{X.Local,X.Local,true});
            }
            else if (auto* Known=Deformed->Find(Pair.Key)) Known->End=X.Local;
            else if (!X.Local.Equals(Old->Local,2) ||
                     (X.Geometry.IsSet() && Old->Geometry.IsSet() && X.Geometry!=Old->Geometry))
                Deformed->Add(Pair.Key,{Old->Local,X.Local,false});
        }
    FValues Changes;
    int Count=0;
    auto Add=[&](const FString& S)
    {
        if (++Count<=Limit) Changes.Add(MakeShared<FJsonValueString>(S));
    };
    for (const auto& T:Text) if (!Before.Text.Contains(T)) Add(TEXT("hud+")+T);
    for (const auto& T:Before.Text) if (!Text.Contains(T)) Add(TEXT("hud-")+T);
    if (Cursor!=Before.Cursor) Add(Cursor ? TEXT("cursor shown") : TEXT("cursor hidden"));
    if (Montage!=Before.Montage) Add(TEXT("montage ")+Before.Montage+TEXT(" -> ")+Montage);
    if (!Position.Equals(Before.Position,2)) Add(TEXT("move_cm ")+(Position-Before.Position).ToCompactString());
    if (Ground!=Before.Ground) Add(Ground ? TEXT("grounded") : TEXT("airborne"));
    if (!View.Equals(Before.View,.3)) Add(TEXT("view ")+(View-Before.View).GetNormalized().ToCompactString());
    if (!HasVelocity || !Before.HasVelocity)
    {
        Row->SetBoolField(TEXT("velocity_unavailable"),true);
        Row->SetBoolField(TEXT("delta_incomplete"),true);
    }
    else if (!Velocity.Equals(Before.Velocity,10)) Add(TEXT("velocity ")+Velocity.ToCompactString());

    // Prioritize appearance and material changes over background motion.
    int Remembered=0;
    for (int Pass=0; Pass<2; ++Pass)
    for (const auto& Pair:Visuals)
    {
        const auto& X=Pair.Value;
        const auto* Old=Before.Visuals.Find(Pair.Key);
        if (!X.Near && !(Old && Old->Near)) continue;
        FString Event;
        if (Pass==0)
        {
            if (!Old) Event=Before.Partial ? TEXT("first_seen") : TEXT("component_new");
            else if (X.Visible!=Old->Visible) Event=X.Visible ? TEXT("shown") : TEXT("hidden");
            else if (X.Active!=Old->Active) Event=X.Active ? TEXT("activated") : TEXT("deactivated");
            else if (X.Geometry.IsSet() && Old->Geometry.IsSet() && X.Geometry!=Old->Geometry) Event=TEXT("geometry_changed");
            else if (X.InFrame!=Old->InFrame) Event=X.InFrame ? TEXT("entered_view") : TEXT("left_view");
            else if (X.Near && Old->Near && X.Material!=Old->Material) Event=TEXT("material_changed");
        }
        else if (Old && Old->Near && X.Near && Old->Material==X.Material && X.Active==Old->Active &&
                 Old->InFrame==X.InFrame && (!X.Geometry.IsSet() || !Old->Geometry.IsSet() || X.Geometry==Old->Geometry))
        {
            if (!X.Extent.Equals(Old->Extent,2)) Event=TEXT("bounds_changed");
            else if (!X.Center.Equals(Old->Center,5)) Event=TEXT("moved");
        }
        if (Event.IsEmpty()) continue;
        // Keep discovery independent of the response text budget.
        if (Remembered>=64)
        {
            if (Reads) Reads->VisualPartial=true;
            Row->SetBoolField(TEXT("delta_incomplete"),true);
            ++Count;
            continue;
        }
        auto* M=Cast<UMeshComponent>(Pair.Key.Get());
        const FString Handle=Reads && M && X.Visible && M->Bounds.SphereRadius>0 ? Reads->RememberMesh(M)+TEXT(" ") : FString();
        if (!Handle.IsEmpty())
        {
            const bool Appeared=!Old || !Old->Visible || (!Old->Active && X.Active);
            auto Info=MakeShared<FJsonObject>();
            Info->SetStringField(TEXT("handle"),Handle.TrimEnd());
            Info->SetStringField(TEXT("event"),Event);
            Info->SetBoolField(TEXT("appeared"),Appeared);
            Info->SetStringField(TEXT("actor"),Actors.FindRef(X.Owner));
            Info->SetStringField(TEXT("name"),X.Name);
            Info->SetStringField(TEXT("material"),X.Material);
            FSample::Vector(Info,TEXT("center"),X.Center);
            FSample::Vector(Info,TEXT("size_cm"),2.*X.Extent);
            ++Remembered;
            if (Reads->RecentVisuals.Num()>=96) Reads->RecentVisuals.RemoveAt(0);
            Reads->RecentVisuals.Add(MakeShared<FJsonValueObject>(Info));
            if (Appeared) Reads->LastAppearance=Handle.TrimEnd();
        }
        if (Pass==1 && X.PlayerMesh && Limit<32) continue;
        Add(Event+TEXT(" ")+Handle+X.Name+TEXT(" ")+X.Material.Left(96)+TEXT(" owner=")+Actors.FindRef(X.Owner)+
            (Before.Actors.Contains(X.Owner) ? TEXT("(existing)") : TEXT("(first_seen)"))+
            TEXT(" size_cm=")+(2.*X.Extent).ToCompactString());
    }
    if (!Partial)
    {
        for (const auto& Pair:Before.Visuals)
            if (Pair.Value.Near && !Visuals.Contains(Pair.Key))
            {
                FString Id;
                if (Reads)
                    for (const auto& Ref:Reads->Meshes)
                        if (Pair.Key.HasSameIndexAndSerialNumber(Ref.Mesh)) { Id=Ref.Id+TEXT(" "); break; }
                Add(TEXT("component_gone ")+Id+Pair.Value.Name);
            }
        for (const auto& Pair:Before.Actors)
            if (!Actors.Contains(Pair.Key)) Add(TEXT("actor_gone ")+Pair.Value);
    }
    if (!Before.Partial)
        for (const auto& Pair:Actors)
            if (!Before.Actors.Contains(Pair.Key)) Add(TEXT("actor_appeared ")+Pair.Value);
    if (Partial || Before.Partial) Row->SetBoolField(TEXT("delta_incomplete"),true);
    if (Count>Limit) Row->SetNumberField(TEXT("suppressed"),Count-Limit);
    Row->SetArrayField(TEXT("delta"),Changes);
    return Count>0;
}
}
