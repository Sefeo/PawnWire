// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireProbes.h"
#include "WireRecorder.h"
#include "PlayState.h"
#include "WireFX.h"
#include "Engine/World.h"
#include "Components/DecalComponent.h"
#include "Components/LightComponent.h"
#include "Components/MeshComponent.h"
#include "Materials/MaterialInterface.h"
#include "Materials/Material.h"
#include "UObject/UObjectIterator.h"

namespace PawnWire
{
void FProbes::Presentation(FRecorder& R,TArray<UFXSystemComponent*>& Out)
{
    const double Now = FPlatformTime::Seconds();
    const FVector PlayerPos = R.Player->GetActorLocation();
    auto Near = [&](const FVector& Point,double Range){
        return FVector::DistSquared(Point,PlayerPos)<Range*Range ||
            (Now<AimUntil && FVector::DistSquared(Point,Impact)<Range*Range);
    };
    if ((R.Retains(TEXT("fx")) || R.OnEvidence) && Now >= NextWorldFX)
    {
        NextWorldFX = Now + (Detailed(R,TEXT("fx")) ? .5 : 1.);
        for (TObjectIterator<UFXSystemComponent> It; It && Out.Num()<32; ++It)
        {
            auto* C = *It;
            if (C->IsRegistered() && C->GetWorld()==R.World.Get() && Near(C->GetComponentLocation(),2000))
                Out.Add(C);
        }
    }
    if (!Detailed(R,TEXT("visuals")))
    {
        // Some games create child meshes on a persistent terrain/aim owner.
        // Only inspect these two owners. Do not enable Full material or FX evidence.
        auto* Floor=R.Player->GetCharacterMovement()->CurrentFloor.HitResult.GetActor();
        auto* Aimed=Now<AimUntil && Target.Get()!=Floor ? Target.Get() : nullptr;
        for (auto* A:{Floor,Aimed})
        {
            if (!IsValid(A) || A==R.Player.Get()) continue;
            int Slots=0;
            for (auto* Component:A->GetComponents())
            {
                if (++Slots>512) break;
                if (auto* M=Cast<UMeshComponent>(Component)) Consider(R,M);
            }
        }
        return;
    }
    // A long rolling session needs occasional fresh evidence for unchanged surfaces.
    if (Now>=NextVisualBaseline) { Visuals.Reset(); NextVisualBaseline=Now+15; }
    for (auto It=Visuals.CreateIterator();It;++It) if (!It.Key().IsValid()) It.RemoveCurrent();
    TArray<AActor*,TInlineAllocator<16>> Sources;
    Sources.Add(R.Player.Get());
    if (auto* Floor=R.Player->GetCharacterMovement()->CurrentFloor.HitResult.GetActor()) Sources.AddUnique(Floor);
    if (Target.IsValid() && Now<AimUntil) Sources.AddUnique(Target.Get());
    for (const auto& T: Actors) if (T.Actor.IsValid()) Sources.AddUnique(T.Actor.Get());
    int Scanned=0, Sent=0;
    for (auto* Owner: Sources)
    {
        for (auto* Component : Owner->GetComponents())
        {
            if (++Scanned>4096 || Sent>=12) return;
            auto* C=Cast<USceneComponent>(Component);
            if (!IsValid(C) || !C->IsRegistered()) continue;
            const auto Bounds=C->Bounds.GetBox();
            if (!Near(Bounds.GetClosestPointTo(PlayerPos),1500) &&
                !(Now<AimUntil && Near(Bounds.GetClosestPointTo(Impact),800))) continue;
            auto* Light=Cast<ULightComponent>(C);
            auto* Decal=Cast<UDecalComponent>(C);
            auto* Mesh=Cast<UMeshComponent>(C);
            // Reuse the existing relevance pass, including collision-enabled child meshes.
            if (Mesh && Owner!=R.Player.Get()) Consider(R,Mesh);
            if (!Light && !Decal && (!Mesh || Mesh->GetCollisionEnabled()!=ECollisionEnabled::NoCollision)) continue;
            const auto* Old = Visuals.Find(C);
            if (!Old && (!C->IsVisible() || Visuals.Num()>=128)) continue;
            FString Evidence;
            if (Light) Evidence=Light->Intensity>0 ? TEXT("light_on") : TEXT("light_off");
            else
            {
                for (int Slot=0; Slot<(Mesh ? FMath::Min(3,Mesh->GetNumMaterials()) : 1); ++Slot)
                {
                    auto* Material=Mesh ? Mesh->GetMaterial(Slot) : Decal->GetDecalMaterial();
                    if (Material && Material->GetMaterial())
                    {
                        const FString Path = Material->GetMaterial()->GetPathName();
                        if (!Evidence.Contains(Path)) Evidence+=Path+TEXT(" ");
                    }
                }
                if (Evidence.IsEmpty()) continue;
            }
            Evidence=Evidence.Left(384);
            const FString State=(C->IsVisible()?TEXT("shown "):TEXT("hidden "))+Evidence;
            if (Old && *Old==State) continue;
            auto E=R.Make(TEXT("visuals"),Old ? TEXT("change"):TEXT("first_seen"),TEXT("bounds"));
            auto D=E.Detail=MakeShared<FJsonObject>();
            D->SetStringField(TEXT("object"),C->GetName());
            D->SetStringField(TEXT("owner"),Owner->GetName());
            D->SetStringField(TEXT("class"),C->GetClass()->GetName());
            D->SetStringField(TEXT("evidence"),State);
            D->SetNumberField(TEXT("bounds_cm"),FMath::Sqrt(Bounds.ComputeSquaredDistanceToPoint(PlayerPos)));
            FSample::Vector(D,TEXT("center"),C->Bounds.Origin);
            if (EmitRow(R,MoveTemp(E))>=0) Visuals.Add(C,State);
            ++Sent;
        }
    }
}
}
