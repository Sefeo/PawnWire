// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireProbes.h"
#include "WireRecorder.h"
#include "PlayState.h"
#include "Engine/GameViewportClient.h"
#include "Engine/Console.h"
#include "GameFramework/HUD.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/PlayerState.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/PhysicsVolume.h"
#include "GameFramework/PlayerState.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include "WireFX.h"
#include "GameplayTagAssetInterface.h"
#include "Components/PrimitiveComponent.h"
#include "Components/MeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "GameFramework/MovementComponent.h"
#include "Widgets/SWidget.h"

namespace PawnWire
{
void FRecorder::SetKeys(bool Enable)
{
    if (bKeys == Enable) return;
    if (Copies())
    {
        if (Current && InPlay()) Seal(FPlatformTime::Seconds());
        ResetProtection();
        if (Current) { Current->Keys.Reset(); Current->Pad.Reset(); }
    }
    bKeys = Enable;
    ++InputEpoch;
    Probes.Previous.Reset();
    Probes.Held.Reset();
    Probes.Axes.Reset();
    if (FullProbes) FullProbes->Axes.Reset();
    if (Current && InPlay())
        Add(Make(TEXT("keys"),Enable ? TEXT("resume") : TEXT("reset"),TEXT("settings")));
}

void FRecorder::InputFocus(bool Private)
{
    if (!Current || Probes.bPrivate == Private) return;
    Probes.bPrivate = Private;
    if (FullProbes) FullProbes->bPrivate=Private;
    Probes.Held.Reset();
    Probes.Axes.Reset();
    if (FullProbes) FullProbes->Axes.Reset();
    Probes.Previous.Reset();
    Held.Reset();
    if (bKeys) Add(Make(TEXT("keys"),Private ? TEXT("reset") : TEXT("resume"),TEXT("focus")));
    // Before the first pawn there are no actions to reset, and the Reader refuses such a row without an owner.
    if (Possession) Add(Make(TEXT("actions"),TEXT("reset"),TEXT("focus")));
}

void FRecorder::Button(FKey Key,bool Down,FName Source)
{
    if (!Current || !Key.IsValid() || Probes.bPrivate) return;
    Probes.bEdge = true;
    if (FullProbes) FullProbes->bEdge=true;
    if (!bKeys) return;
    auto E = Make(TEXT("keys"),Down ? TEXT("down") : TEXT("up"),Source);
    E.Action = Key.GetFName();
    if (Down) Probes.Held.Add(E.Action);
    else Probes.Held.Remove(E.Action);
    Add(MoveTemp(E));
}

void FRecorder::Axis(FKey Key,float Delta)
{
    if (!bKeys || !Current || !FMath::IsFinite(Delta)) return;
    InputFocus(PrivateInput());
    if (Probes.bPrivate) return;
    if (Probes.Axes.Num() >= 32 && !Probes.Axes.Contains(Key.GetFName())) { Drop(TEXT("keys")); return; }
    if (!Key.IsGamepadKey())
    {
        Probes.Axes.FindOrAdd(Key.GetFName())+=Delta;
        if (FullProbes) FullProbes->Axes.FindOrAdd(Key.GetFName())+=Delta;
        return;
    }
    // A stick reports an absolute state. Never strand a neutral edge in the mouse accumulator.
    const FName Name=Key.GetFName();
    if (Probes.Previous.Num()>=32 && !Probes.Previous.Contains(Name)) { Drop(TEXT("keys")); return; }
    if (const auto* Last=Probes.Previous.Find(Name))
    {
        if (*Last==Delta || (*Last!=0 && Delta!=0 && FMath::IsNearlyEqual(*Last,Delta,.0001f))) return;
    }
    else if (Delta==0) return;
    auto E=Make(TEXT("keys"),TEXT("axis"),TEXT("viewport"));
    E.PadAxis=true;
    E.Action=Name;
    E.Position.X=Delta;
    if (Add(MoveTemp(E))!=INDEX_NONE) Probes.Previous.Add(Name,Delta);
}

ECaptureView FProbes::View(const FRecorder& R) const
{
    return Manual ? ECaptureView::Manual : R.FullProbes ? ECaptureView::Rolling : ECaptureView::Both;
}

bool FProbes::Detailed(const FRecorder& R,FName Track) const
{
    return Manual || (!R.FullProbes && R.Detailed(Track));
}

int32 FProbes::EmitRow(FRecorder& R,FObservation E) const
{
    E.View=View(R);
    return R.Add(MoveTemp(E));
}

void FProbes::Lost(FRecorder& R,FName Track) const
{
    R.Drop(Track,1,TEXT("track_limit"),View(R));
}

FActorHooks::FConsumer& FProbes::Consumer(FRecorder& R) const
{
    return Manual ? R.HooksLive.Manual : R.HooksLive.History;
}

void FProbes::Start(FRecorder& R)
{
    if (!R.Retains(TEXT("actors"))) return;
    R.HooksLive.Start(R.World.Get());
    auto& Sink=Consumer(R);
    Sink.Hit=[this,&R](AActor* A,AActor* B,const FHitResult& H){
        if (++(Manual ? R.ManualFrameBudget : R.FrameBudget)>20) { Lost(R,TEXT("actors")); return; }
        auto E=R.Make(TEXT("actors"),TEXT("hit"),TEXT("callback"));
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("object"),GetNameSafe(A));
        E.Detail->SetStringField(TEXT("other"),GetNameSafe(B));
        FSample::Vector(E.Detail,TEXT("impact"),H.ImpactPoint);
        EmitRow(R,MoveTemp(E));
    };
    Sink.Spawn=[this,&R](AActor* A){
        if (!R.Player.IsValid() || !IsValid(A) || A == R.Player.Get()) return;
        const bool Owned = A->IsOwnedBy(R.Player.Get()) || A->GetInstigator() == R.Player.Get();
        const FVector Delta = A->GetActorLocation()-R.Player->GetActorLocation();
        const bool NearAim = FPlatformTime::Seconds()<AimUntil && FVector::DistSquared(A->GetActorLocation(),Impact)<800.*800.;
        const bool Forward = Delta.SizeSquared()<7500.*7500. && FVector::DotProduct(Delta.GetSafeNormal(),R.Player->GetControlRotation().Vector())>.90;
        if (Owned || NearAim || Forward || (Actors.Num()<5 && Delta.SizeSquared()<1500.*1500.))
            Track(R,A,Owned ? TEXT("spawn_owned") : NearAim ? TEXT("spawn_aim") : Forward ? TEXT("spawn_forward") : TEXT("spawn_near"));
    };
    Sink.Destroy=[this,&R](AActor* A){
        Measure(R,A);
        for (int I=Actors.Num()-1; I>=0; --I)
        {
            if (Actors[I].Actor.Get(true) != A) continue;
            auto E = R.Make(TEXT("actors"),TEXT("destroy"),TEXT("callback"));
            E.Detail = MakeShared<FJsonObject>();
            E.Detail->SetStringField(TEXT("object"),Actors[I].Name);
            FSample::Vector(E.Detail,TEXT("pos"),A->GetActorLocation());
            EmitRow(R,MoveTemp(E));
            Actors.RemoveAtSwap(I);
        }
    };
}

void FProbes::Stop(FRecorder& R)
{
    R.HooksLive.Stop(Consumer(R));
    *this = FProbes();
}

void FProbes::Track(FRecorder& R,AActor* A,FName Event)
{
    if (!R.Retains(TEXT("actors")) || !IsValid(A) || A == R.Player.Get() || Actors.ContainsByPredicate([A](const FTracked& T){return T.Actor.Get()==A;})) return;
    if (A->IsA<APlayerCameraManager>() || A->IsA<AController>() || A->IsA<AHUD>() || A->IsA<APlayerState>() ||
        A->IsA<APhysicsVolume>() || (A->GetRootComponent() && A->GetRootComponent()->Mobility==EComponentMobility::Static)) return;
    if (++(Manual ? R.ManualFrameBudget : R.FrameBudget) > 24) { Lost(R,TEXT("actors")); return; }
    if (Actors.Num() >= (Detailed(R,TEXT("actors")) ? 12 : 6))
    {
        // Prefer a fresh owned actor over a stale, unrelated nearby observation.
        int Victim = INDEX_NONE;
        for (int I=0; I<Actors.Num(); ++I)
        {
            auto* Candidate = Actors[I].Actor.Get();
            if (!Candidate || (FPlatformTime::Seconds()-Actors[I].Updated>3 &&
                !Candidate->IsOwnedBy(R.Player.Get()) && Candidate->GetAttachParentActor()!=R.Player.Get()))
            { Victim=I; break; }
        }
        if (Victim==INDEX_NONE || (Manual ? R.ManualFrameBudget : R.FrameBudget)>24) { Lost(R,TEXT("actors")); return; }
        auto End = R.Make(TEXT("actors"),TEXT("watch_end"),TEXT("capacity"));
        End.Detail = MakeShared<FJsonObject>();
        End.Detail->SetStringField(TEXT("object"),Actors[Victim].Name);
        EmitRow(R,MoveTemp(End));
        if (Actors[Victim].Actor.IsValid()) R.HooksLive.Watch(Consumer(R),Actors[Victim].Actor.Get(),false);
        for (int I=Travel.Num()-1;I>=0;--I)
            if (Travel[I].Owner==Actors[Victim].Actor)
            {
                Emit(R,Travel[I],TEXT("evicted"));
                Travel.RemoveAtSwap(I);
            }
        Actors.RemoveAtSwap(Victim);
    }
    auto& T = Actors.AddDefaulted_GetRef();
    T.Actor = A;
    T.Updated = FPlatformTime::Seconds();
    T.Name = A->GetName().Left(128);
    T.Position = A->GetActorLocation();
    R.HooksLive.Watch(Consumer(R),A);
    Consider(R,A->GetRootComponent(),true);
    ConsiderChildren(R,A);
    auto E = R.Make(TEXT("actors"),Event,TEXT("observed"));
    E.Detail = MakeShared<FJsonObject>();
    E.Detail->SetStringField(TEXT("object"),T.Name);
    E.Detail->SetStringField(TEXT("class"),A->GetClass()->GetPathName().Left(256));
    E.Detail->SetNumberField(TEXT("uid"),A->GetUniqueID());
    FSample::Vector(E.Detail,TEXT("pos"),T.Position);
    EmitRow(R,MoveTemp(E));
}

void FProbes::ConsiderChildren(FRecorder& R,AActor* A)
{
    int Checked=0;
    for (auto* C:A->GetComponents())
    {
        if (++Checked>12) break;
        if (auto* Mesh=Cast<UMeshComponent>(C)) Consider(R,Mesh);
    }
}

void FProbes::Consider(FRecorder& R,USceneComponent* Part,bool Root)
{
    if (!R.Retains(TEXT("actors")) || !IsValid(Part) || !Part->IsRegistered() || Part->Mobility==EComponentMobility::Static ||
        !R.World.IsValid() || !R.Player.IsValid()) return;
    auto* A=Part->GetOwner();
    if (!IsValid(A) || A==R.Player.Get() || (!Root && A->GetRootComponent()==Part) ||
        Part->IsA<UInstancedStaticMeshComponent>()) return;
    const bool Bounds=!Root && Part->IsA<UMeshComponent>() && Part->Bounds.SphereRadius>0;
    const FVector Pos=Bounds ? Part->Bounds.Origin : Part->GetComponentLocation();
    if (!Root && (!Part->IsVisible() || Part->Bounds.SphereRadius>1500 ||
        FVector::DistSquared(Pos,R.Player->GetActorLocation())>FMath::Square(5000.))) return;
    const int Limit=Detailed(R,TEXT("actors")) ? 12 : 6;
    int Used=0;
    for (auto& T:Travel)
    {
        if (T.Part.Get()==Part) return;
        if (T.bRoot==Root) ++Used;
    }
    if (Used>=Limit) return;
    auto& T=Travel.AddDefaulted_GetRef();
    T.Part=Part;
    T.Owner=A;
    T.Parent=Part->GetAttachParent();
    T.bRoot=Root;
    T.bBounds=Bounds;
    T.Name=A->GetName().Left(128);
    T.Component=Part->GetName().Left(128);
    T.Last=Pos;
    T.Relative=Pos-R.Player->GetActorLocation();
    T.Time=R.World->GetTimeSeconds();
    T.Wall=FPlatformTime::Seconds();
}

void FProbes::Emit(FRecorder& R,FTravel& T,FName Reason)
{
    // Ignore jitter and short idle animation. Limit extra detail allocations per chunk.
    if (T.Path>=10 && T.Peak>=100 && R.Current)
    {
        const int Max=Detailed(R,TEXT("actors")) ? 24 : 12;
        if (TravelRows>=Max || R.Current->Bytes>1600*1024) Lost(R,TEXT("actors"));
        else
        {
            ++TravelRows;
            auto E=R.Make(TEXT("actors"),TEXT("travel"),TEXT("derived"));
            auto D=E.Detail=MakeShared<FJsonObject>();
            E.Last=T.BeginWall;
            D->SetStringField(TEXT("object"),T.Name);
            D->SetStringField(TEXT("component"),T.Component);
            D->SetNumberField(TEXT("lifetime"),GetTypeHash(T.Part));
            D->SetStringField(TEXT("point"),T.bRoot ? TEXT("root") : T.bBounds ? TEXT("bounds") : TEXT("component"));
            D->SetStringField(TEXT("end"),Reason.ToString().ToLower());
            D->SetNumberField(TEXT("from_sim"),T.First);
            D->SetNumberField(TEXT("to_sim"),T.LastMove);
            D->SetNumberField(TEXT("intervals"),T.Steps);
            D->SetNumberField(TEXT("cm"),FMath::RoundToDouble(T.Path));
            D->SetNumberField(TEXT("first_cm_s"),FMath::RoundToDouble(T.Initial));
            D->SetNumberField(TEXT("peak_cm_s"),FMath::RoundToDouble(T.Peak));
            D->SetNumberField(TEXT("actor_peak_cm_s"),FMath::RoundToDouble(T.Native));
            D->SetNumberField(TEXT("near_cm"),FMath::RoundToDouble(T.Closest));
            FSample::Vector(D,TEXT("start"),T.Start);
            FSample::Vector(D,TEXT("finish"),T.End);
            EmitRow(R,MoveTemp(E));
        }
    }
    T.Path=T.Peak=T.Native=0;
    T.Closest=BIG_NUMBER;
    T.Steps=0;
}

void FProbes::Flush(FRecorder& R,FName Reason)
{
    for (auto& T:Travel) if (T.Steps) Emit(R,T,Reason);
}

void FProbes::Measure(FRecorder& R,AActor* Destroyed)
{
    if (!R.Player.IsValid() || !R.World.IsValid()) return;
    const double Wall=FPlatformTime::Seconds();
    const double Sim=R.World->GetTimeSeconds();
    const FVector PlayerPos=R.Player->GetActorLocation();
    for (int I=Travel.Num()-1;I>=0;--I)
    {
        auto& T=Travel[I];
        auto* A=T.Owner.Get(true);
        if (Destroyed && A!=Destroyed) continue;
        auto* C=T.Part.Get();
        if (!C || !IsValid(A) || !C->IsRegistered() || (T.bRoot && A->GetRootComponent()!=C) ||
            (!T.bRoot && !C->IsVisible()))
        {
            Emit(R,T,Destroyed ? TEXT("destroy") : TEXT("lost"));
            Travel.RemoveAtSwap(I);
            continue;
        }
        const auto Pos=T.bBounds ? C->Bounds.Origin : C->GetComponentLocation();
        const FVector Relative=Pos-PlayerPos;
        const double Dt=Sim-T.Time, Distance=(Pos-T.Last).Size();
        if (T.Time<0 || Dt<0 || Dt>.15 || T.Parent.Get()!=C->GetAttachParent() || Distance>100000.*Dt)
        {
            Emit(R,T,T.Parent.Get()!=C->GetAttachParent() ? TEXT("attachment") : TEXT("gap"));
            T.Parent=C->GetAttachParent();
        }
        else if (Dt>1.e-6)
        {
            const double Speed=Distance/Dt;
            if (Speed>=10)
            {
                if (!T.Steps)
                {
                    T.First=T.Time;
                    T.BeginWall=T.Wall;
                    T.Start=T.Last;
                    T.Initial=Speed;
                }
                ++T.Steps;
                T.Path+=Distance;
                T.End=Pos;
                T.LastMove=Sim;
                T.Peak=FMath::Max(T.Peak,Speed);
                T.Native=FMath::Max(T.Native,A->GetVelocity().Size());
                const auto Delta=Relative-T.Relative;
                const double U=FMath::Clamp(-T.Relative.Dot(Delta)/FMath::Max(1.e-12,Delta.SizeSquared()),0.,1.);
                T.Closest=FMath::Min(T.Closest,(T.Relative+U*Delta).Size());
            }
            if (T.Steps && Sim-T.LastMove>=.1) Emit(R,T,TEXT("rest"));
            else if (T.Steps && Sim-T.First>=2.) Emit(R,T,TEXT("continuing"));
        }
        T.Time=Sim;
        T.Wall=Wall;
        T.Last=Pos;
        T.Relative=Relative;
        if (Destroyed)
        {
            Emit(R,T,TEXT("destroy"));
            Travel.RemoveAtSwap(I);
        }
    }
}

void FProbes::Components(FRecorder& R)
{
    if (Detailed(R,TEXT("state")) && R.Blocker.IsValid())
    {
        auto* C = R.Blocker.Get();
        const FString Flags = FString::Printf(TEXT("%d/%d/%d"),int32(C->GetCollisionEnabled()),
            int32(C->GetCollisionResponseToChannel(ECC_Pawn)),C->IsVisible());
        Changed(R,TEXT("state"),C->GetName(),TEXT("collision/pawn/visible"),Flags,false);
        if (AActor* Owner = C->GetOwner())
        {
            for (auto Prop : {TEXT("bOpen"),TEXT("bIsOpen"),TEXT("bLocked"),TEXT("bIsLocked"),TEXT("bEnabled")})
                if (auto* B = FindFProperty<FBoolProperty>(Owner->GetClass(),Prop))
                    Changed(R,TEXT("state"),Owner->GetName(),Prop,B->GetPropertyValue_InContainer(Owner)?TEXT("true"):TEXT("false"),false);
        }
    }
    TArray<AActor*> Children;
    R.Player->GetAttachedActors(Children);
    for (int I=0; I<FMath::Min(12,Children.Num()); ++I) Track(R,Children[I],TEXT("attached_seen"));
    for (int I=Actors.Num()-1;I>=0;--I)
    {
        auto* A=Actors[I].Actor.Get();
        if (!A) { Actors.RemoveAtSwap(I); continue; }
        Consider(R,A->GetRootComponent(),true);
        if (auto* M=A->FindComponentByClass<UMovementComponent>()) Consider(R,M->UpdatedComponent.Get());
        // Construction scripts can install children after the spawn callback.
        ConsiderChildren(R,A);
    }
}

void FProbes::Aim(FRecorder& R,APlayerController* PC,double Now)
{
    if (bPrivate) { bEdge = false; Follow = 0; return; }
    if (Now < NextTrace || (!bEdge && (!Follow || Now < Follow))) return;
    const bool Edge = bEdge;
    bEdge = false;
    NextTrace = Now + .08;
    Follow = Edge && Detailed(R,TEXT("aim")) ? Now + .18 : 0;
    auto Trace = [&](FName Type,FVector Start,FVector Direction,float X,float Y)
    {
        FHitResult Hit;
        FCollisionQueryParams Query(SCENE_QUERY_STAT(PawnWireAim),false,R.Player.Get());
        Query.bReturnPhysicalMaterial = true;
        R.World->LineTraceSingleByChannel(Hit,Start,Start+Direction*20000,ECC_Visibility,Query);
        if (auto* A = Hit.GetActor())
        {
            Consider(R,Hit.GetComponent());
            Impact = Hit.ImpactPoint;
            AimUntil = Now + 2;
            if (A!=Target.Get())
            {
                Target = A;
                if (A!=R.Player->GetCharacterMovement()->CurrentFloor.HitResult.GetActor())
                    Track(R,A,TEXT("aim_seen"));
            }
        }
        auto E = R.Make(TEXT("aim"),Type,Edge ? TEXT("edge") : TEXT("follow"));
        auto D = E.Detail = MakeShared<FJsonObject>();
        D->SetBoolField(TEXT("hit"),Hit.bBlockingHit);
        FSample::Vector(D,TEXT("direction"),Direction);
        FSample::Vector(D,TEXT("origin"),Start);
        if (Type==TEXT("cursor_candidate")) { D->SetNumberField(TEXT("x"),X); D->SetNumberField(TEXT("y"),Y); }
        if (Hit.bBlockingHit)
        {
            D->SetStringField(TEXT("object"),GetNameSafe(Hit.GetActor()));
            D->SetStringField(TEXT("component"),GetNameSafe(Hit.GetComponent()));
            D->SetNumberField(TEXT("cm"),Hit.Distance);
            FSample::Vector(D,TEXT("impact"),Hit.ImpactPoint);
            if (Hit.PhysMaterial.IsValid()) D->SetStringField(TEXT("material"),Hit.PhysMaterial->GetName());
        }
        EmitRow(R,MoveTemp(E));
    };
    FVector Eye, Dir;
    FRotator Rotation;
    PC->GetPlayerViewPoint(Eye,Rotation);
    Trace(TEXT("camera_candidate"),Eye,Rotation.Vector(),0,0);
    float X,Y;
    if (R.bKeys && PC->bShowMouseCursor && PC->GetMousePosition(X,Y) && PC->DeprojectScreenPositionToWorld(X,Y,Eye,Dir))
        Trace(TEXT("cursor_candidate"),Eye,Dir,X,Y);
}

void FProbes::Sample(FRecorder& R,APlayerController* PC,double Now)
{
    R.InputFocus(R.PrivateInput());
    const bool Full = Detailed(R,TEXT("state"));
    if (Now >= NextAxis && Axes.Num())
    {
        NextAxis = Now + (Full ? .016 : .05);
        for (const auto& Pair : Axes)
        {
            if (FMath::IsNearlyZero(Pair.Value,.0001f)) continue;
            auto E = R.Make(TEXT("keys"),TEXT("axis"),TEXT("viewport"));
            E.Action = Pair.Key;
            E.Position.X = Pair.Value;
            EmitRow(R,MoveTemp(E));
        }
        Axes.Reset();
    }
    if (!R.Player.IsValid()) return;
    if (bDiscover)
    {
        bDiscover = false;
        Discover(R,PC);
    }
    if (Now >= NextSample || (bEdge && Now >= NextTrace))
    {
        NextSample = Now + (Full ? .1 : .35);
        State(R,PC,Now >= Baseline);
        if (Now >= Baseline) Baseline = Now+5;
    }
    if (R.Retains(TEXT("aim"))) Aim(R,PC,Now);
    else {bEdge=false;Follow=AimUntil=0;Target.Reset();}
    if (R.Retains(TEXT("actors"))) Measure(R);
    for (auto& T : Actors)
    {
        AActor* A = T.Actor.Get();
        if (!A || Now-T.Last < (Detailed(R,TEXT("actors")) ? .12 : .4)) continue;
        T.Last = Now;
        auto* Root = Cast<UPrimitiveComponent>(A->GetRootComponent());
        const bool Physics = Root && Root->IsSimulatingPhysics();
        const bool Moving = !A->GetVelocity().IsNearlyZero(1);
        const FString Relation = FString::Printf(TEXT("%s/%s/%s/%d/%d/%d"),*GetNameSafe(A->GetAttachParentActor()),
            *GetNameSafe(A->GetOwner()),*GetNameSafe(A->GetInstigator()),Physics,A->IsHidden(),A->GetActorEnableCollision());
        if (Relation == T.Relation && Moving == T.bMoving && A->GetActorLocation().Equals(T.Position,5)) continue;
        T.Updated = Now;
        auto E = R.Make(TEXT("actors"),T.Relation!=Relation ? TEXT("lifecycle") : TEXT("sample"),TEXT("poll"));
        T.Relation = Relation;
        T.Position = A->GetActorLocation();
        T.bMoving = Moving;
        auto D = E.Detail = MakeShared<FJsonObject>();
        D->SetStringField(TEXT("object"),T.Name);
        D->SetStringField(TEXT("parent"),GetNameSafe(A->GetAttachParentActor()));
        D->SetStringField(TEXT("owner"),GetNameSafe(A->GetOwner()));
        D->SetStringField(TEXT("instigator"),GetNameSafe(A->GetInstigator()));
        D->SetBoolField(TEXT("physics"),Physics);
        D->SetBoolField(TEXT("hidden"),A->IsHidden());
        D->SetBoolField(TEXT("collision"),A->GetActorEnableCollision());
        FSample::Vector(D,TEXT("pos"),T.Position);
        FSample::Vector(D,TEXT("velocity"),A->GetVelocity());
        EmitRow(R,MoveTemp(E));
    }
}
}
