// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireMotion.h"
#include "Engine/World.h"
#include "Engine/Level.h"
#include "Engine/GameViewportClient.h"
#include "Components/MeshComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "GameFramework/ProjectileMovementComponent.h"

namespace PawnWire
{
static double Num(const FObject& Q,const TCHAR* Key,double Default=0)
{
    double N;
    return Q->TryGetNumberField(Key,N) ? N : Default;
}

static bool BindMotion(const FObject& Q,FTraversal& Input,const FCatalog& Catalog)
{
    for (auto& B:Catalog.Actions)
        if (B.Asset.IsValid() && B.Type==EInputActionValueType::Axis2D &&
            (B.Handle==Field(Q,TEXT("look")) || B.Asset->GetName()==Field(Q,TEXT("look"))))
        {
            if (Input.Look.IsValid()) return false;
            Input.Look=B.Asset;
        }
    if (!Input.Look.IsValid()) return false;
    for (auto Name:{TEXT("key"),TEXT("start_key")})
    {
        if (!Q->HasField(Name)) continue;
        auto K=Status(TEXT("ok"));
        K->SetStringField(TEXT("test"),TEXT("key"));
        K->SetStringField(TEXT("key"),Field(Q,Name));
        FTraversal Check;
        if (!Check.Prepare(K,FLiveReads(),Catalog,false).IsEmpty()) return false;
        if (FCString::Strcmp(Name,TEXT("key"))==0) Input.Button=Check.Button;
        else Input.JumpButton=Check.Button;
    }
    return !Input.JumpButton.IsValid() || Input.JumpButton!=Input.Button;
}

bool FWireMotion::Valid(const FObject& Q,FString& Binding,const FCatalog& Catalog)
{
    const auto Op=Field(Q,TEXT("op")), Name=Field(Q,TEXT("name"));
    auto Range=[&](const TCHAR* Key,double Min,double Max){
        double V;
        return Q->HasTypedField<EJson::Number>(Key) && Q->TryGetNumberField(Key,V) && V>=Min && V<=Max;
    };
    if (Name.IsEmpty() || Name.Len()>40 || !Range(TEXT("seconds"),.01,30)) return false;
    if (Op==TEXT("arm") || Op==TEXT("scan"))
    {
        if (!Binding.IsEmpty() || !Range(TEXT("cm"),1,1e7) || !Range(TEXT("radius"),0,1e6) ||
            !Range(TEXT("launch"),0,1e7) || !Range(TEXT("max_speed"),1,1e8)) return false;
        const auto Pick=Field(Q,TEXT("pick")), Point=Field(Q,TEXT("point"));
        if ((Pick!=TEXT("unique") && Pick!=TEXT("first")) ||
            (Point!=TEXT("root") && Point!=TEXT("updated") && Point!=TEXT("bounds"))) return false;
        if ((Q->HasField(TEXT("actor")) && Q->HasField(TEXT("mesh"))) ||
            (Q->HasField(TEXT("mesh")) && Q->HasField(TEXT("component")))) return false;
        const auto Include=Field(Q,TEXT("include"));
        if (Include!=TEXT("existing") && Include!=TEXT("spawned") && Include!=TEXT("existing,spawned")) return false;
        Binding=Name;
        return true;
    }
    if (Binding!=Name) return false;
    if (Op==TEXT("report")) return true;
    if (Op==TEXT("await"))
    {
        if (Q->HasField(TEXT("metric")))
        {
            static const TSet<FString> Metrics={TEXT("speed"),TEXT("closing"),TEXT("distance"),
                TEXT("closest"),TEXT("peak"),TEXT("path"),TEXT("age_ms")};
            auto Cmp=Field(Q,TEXT("compare"));
            return Metrics.Contains(Field(Q,TEXT("metric"))) && Range(TEXT("value"),-1.e9,1.e9) &&
                (Cmp==TEXT(">") || Cmp==TEXT("<") || Cmp==TEXT(">=") || Cmp==TEXT("<="));
        }
        static const TSet<FString> Allowed={TEXT("spawn"),TEXT("launch"),TEXT("contact"),TEXT("destroy"),
            TEXT("crossing"),TEXT("approach"),TEXT("stop"),TEXT("lost"),TEXT("overlap"),TEXT("bounce"),TEXT("projectile_stop")};
        return Allowed.Contains(Field(Q,TEXT("event")));
    }
    if (Op!=TEXT("follow") && Op!=TEXT("engage") && Op!=TEXT("predict")) return false;
    FTraversal Input;
    if (Op!=TEXT("predict") && !BindMotion(Q,Input,Catalog)) return false;
    if (Op==TEXT("engage") && !Input.Button.IsValid()) return false;
    if (Op!=TEXT("engage") && (Q->HasField(TEXT("key")) || Q->HasField(TEXT("start_key")))) return false;
    auto Mode=Field(Q,TEXT("mode"));
    return (Mode==TEXT("hitscan") || Mode==TEXT("melee") || (Mode==TEXT("projectile") && Range(TEXT("speed"),1,1e8))) &&
        Range(TEXT("height"),-10000,10000) && Range(TEXT("min_speed"),0,1e7) &&
        Range(TEXT("inherit"),0,1) && Range(TEXT("max_error"),0,10000) && Range(TEXT("grace_ms"),0,2000) &&
        Range(TEXT("degrees"),.01,90) && Range(TEXT("pitch"),-1,1) && FMath::Abs(Num(Q,TEXT("pitch")))==1 &&
        Range(TEXT("gain"),.001,10) && Range(TEXT("cap"),.01,5) && Range(TEXT("delay_ms"),0,3000) &&
        Range(TEXT("windup_ms"),0,3000) && Range(TEXT("active_ms"),1,3000) && Range(TEXT("reach"),1,1e5) &&
        Range(TEXT("facing"),1,180) && Range(TEXT("horizon"),.01,5) && Range(TEXT("start_ticks"),1,300);
}

void FWireMotion::Add(AActor* A,const FString& Event,USceneComponent* Part)
{
    if (!IsValid(A) || !Player.IsValid()) return;
    if (!Part)
    {
        if (A==Player.Get() && Field(Arm,TEXT("actor"))!=TEXT("p1")) return;
        if (!A->GetClass()->GetName().Contains(Field(Arm,TEXT("class"))) && !Field(Arm,TEXT("class")).IsEmpty()) return;
        if (Arm->HasField(TEXT("tag")) && !A->ActorHasTag(FName(*Field(Arm,TEXT("tag"))))) return;
        if (Field(Arm,TEXT("owner"))==TEXT("p1") && !A->IsOwnedBy(Player.Get()) && A->GetInstigator()!=Player.Get()) return;
        Part=A->GetRootComponent();
        if (Arm->HasField(TEXT("component")))
        {
            Part=nullptr;
            TInlineComponentArray<USceneComponent*> Parts(A);
            for (auto* C:Parts) if (C->GetName()==Field(Arm,TEXT("component"))) { Part=C; break; }
        }
        else if (Field(Arm,TEXT("point"))==TEXT("updated"))
        {
            auto* M=A->FindComponentByClass<UMovementComponent>();
            Part=M ? M->UpdatedComponent.Get() : nullptr;
        }
    }
    // Only retry missing children on selected owners. Bound both candidates and time.
    if (!Part && (Event==TEXT("spawn") || (Arm->HasField(TEXT("component")) &&
        (Arm->HasField(TEXT("tag")) || Arm->HasField(TEXT("actor")) || Arm->HasField(TEXT("class"))) &&
        Tick-DiscoveryTick<120)))
    {
        if (Deferred.Num()<32) Deferred.Add(A);
        else ++Drops;
        return;
    }
    if (!Part && Event==TEXT("late_binding")) ++Drops;
    if (Part && Arm->HasField(TEXT("socket")) && !Part->DoesSocketExist(FName(*Field(Arm,TEXT("socket"))))) return;
    if (!Part || (Field(Arm,TEXT("op"))==TEXT("scan") && Part->Mobility==EComponentMobility::Static) ||
        FVector::Dist(Part->GetComponentLocation(),Player->GetActorLocation())>Num(Arm,TEXT("cm"))) return;
    if (Tracks.Num()>=32) { ++Drops; return; }
    auto& T=Tracks.AddDefaulted_GetRef();
    T.Actor=A;
    T.Part=Part;
    T.Name=A->GetName().Left(96);
    T.Component=Part->GetName().Left(96);
    T.Parent=Part->GetAttachParent();
    T.Hidden=A->IsHidden();
    T.Collision=A->GetActorEnableCollision();
    T.Listener.Reset(NewObject<UPawnWireListener>());
    T.Listener->MotionEvent=[this,I=Tracks.Num()-1](AActor*,AActor* Other,const FString& E,const FHitResult* H)
    {
        if (IsInGameThread() && Active()) Sample(I,E,Other,H);
    };
    A->OnActorBeginOverlap.AddUniqueDynamic(T.Listener.Get(),&UPawnWireListener::MotionOverlap);
    if (auto* M=A->FindComponentByClass<UProjectileMovementComponent>())
    {
        T.Projectile=M;
        M->OnProjectileBounce.AddUniqueDynamic(T.Listener.Get(),&UPawnWireListener::MotionBounce);
        M->OnProjectileStop.AddUniqueDynamic(T.Listener.Get(),&UPawnWireListener::MotionStop);
    }
    Hooks->Watch(Hooks->Motion,A);
    Sample(Tracks.Num()-1,Event);
}

void FWireMotion::Sample(int I,const FString& Event,AActor* Other,const FHitResult* Hit)
{
    auto& T=Tracks[I];
    auto* A=T.Actor.Get(true);
    auto* C=T.Part.Get(true);
    if (T.Ended || !Player.IsValid()) return;
    FPoint P;
    P.Event=Event;
    P.Time=Player->GetWorld()->GetTimeSeconds();
    P.Tick=Tick;
    P.Wall=FPlatformTime::Seconds()-Start;
    P.Player=Player->GetActorLocation();
    if (Other) P.Other=GetNameSafe(Other).Left(96);
    if (Hit) { P.Normal=Hit->ImpactNormal; P.Impact=Hit->ImpactPoint; }
    if (auto* PC=Cast<APlayerController>(Player->GetController()))
    {
        FRotator View;
        PC->GetPlayerViewPoint(P.Camera,View);
        P.Forward=View.Vector();
    }
    if (!A || !C || Event==TEXT("lost") || Event==TEXT("destroy")) T.Ended=true;
    if (A && C && Event!=TEXT("lost"))
    {
        P.Root=A->GetActorLocation();
        P.Native=A->GetVelocity();
        P.Pos=Field(Arm,TEXT("point"))==TEXT("bounds") ? C->Bounds.Origin : C->GetComponentLocation();
        if (Arm->HasField(TEXT("socket"))) P.Pos=C->GetSocketLocation(FName(*Field(Arm,TEXT("socket"))));
        P.ComponentVelocity=C->GetComponentVelocity();
        P.Extent=C->Bounds.BoxExtent;
        P.Local=C->GetRelativeLocation();
        P.Rotation=C->GetComponentRotation();
        T.Apex=FMath::Max(T.Apex,P.Pos.Z);
        const bool Changed=T.Parent.Get()!=C->GetAttachParent() || T.Hidden!=A->IsHidden() ||
            T.Collision!=A->GetActorEnableCollision() || Event==TEXT("bounce");
        if (Changed)
        {
            T.Parent=C->GetAttachParent();
            T.Hidden=A->IsHidden();
            T.Collision=A->GetActorEnableCollision();
            T.Events.Add(TEXT("state_change"));
            if (T.Dormant && !T.Hidden) T.Reused=true;
            T.Dormant=T.Hidden && !T.Collision;
            ++T.Segment;
        }
        const auto& L=T.Last;
        const double Dt=P.Time-L.Time;
        const FVector D=P.Pos-L.Pos;
        if (Changed) P.Derived=TEXT("state_change");
        else if (T.Count && Dt>1e-6)
        {
            P.Velocity=D/Dt;
            double Speed=P.Velocity.Size();
            if (Dt>.15 || Speed>Num(Arm,TEXT("max_speed"))) { ++T.Segment; T.Events.Add(TEXT("gap")); }
            else
            {
                P.Valid=true;
                P.Residual=L.Valid ? (P.Pos-L.Pos-L.Velocity*Dt).Size() : 0;
                // Smooth only low jitter. Never smear a reversal or a launch into the next segment.
                P.Filtered=L.Valid && L.Velocity.Dot(P.Velocity)>0 && P.Residual<2
                    ? FMath::Lerp(L.Filtered,P.Velocity,.7) : P.Velocity;
                P.Angular=FMath::RadiansToDegrees(P.Rotation.Quaternion().AngularDistance(L.Rotation.Quaternion()))/Dt;
                P.ParentVelocity=(P.Local-L.Local)/Dt;
                if (L.Valid) P.Acceleration=(P.Velocity-L.Velocity)/Dt;
                T.Path+=D.Size();
                T.Peak=FMath::Max(T.Peak,Speed);
                if (Speed>=Num(Arm,TEXT("launch")) && T.Launch<0)
                {
                    P.Derived=TEXT("launch");
                    T.Launch=P.Time;
                    T.Speed=Speed;
                    T.Events.Add(TEXT("launch"));
                }
                if (L.Valid && L.Velocity.Size()>10 && Speed<1) T.Events.Add(TEXT("stop"));
                const FVector R=L.Pos-L.Player, Delta=P.Pos-P.Player-R;
                T.Closing=-R.GetSafeNormal().Dot(Delta)/Dt;
                const double U=FMath::Clamp(-R.Dot(Delta)/FMath::Max(1e-12,Delta.SizeSquared()),0.,1.);
                T.Closest=FMath::Min(T.Closest,(R+U*Delta).Size());
                if (T.Closing>0) T.Events.Add(TEXT("approach"));
                if (R.Size()>Num(Arm,TEXT("radius")) && (R+U*Delta).Size()<=Num(Arm,TEXT("radius")))
                {
                    T.Events.Add(TEXT("crossing"));
                    P.Derived+=TEXT(" crossing");
                    const double Half=FMath::Sqrt(FMath::Max(0.,FMath::Square(Num(Arm,TEXT("radius")))-(R+U*Delta).SizeSquared())/
                        FMath::Max(1e-12,Delta.SizeSquared()));
                    const double Center=-R.Dot(Delta)/FMath::Max(1e-12,Delta.SizeSquared());
                    const double Radial=FMath::Sqrt(FMath::Square(Half)+FMath::Square(Center-U));
                    T.Crossing=L.Time+FMath::Clamp(Center-Radial,0.,1.)*Dt;
                }
            }
        }
        else if (T.Count && D.IsNearlyZero()) { P.Valid=L.Valid; P.Velocity=L.Velocity; P.Filtered=L.Filtered; }
        if (!P.Valid) T.ValidCount=0;
        else if (Dt>1e-6) ++T.ValidCount;
        T.Last=P;
    }
    else P.Pos=T.Last.Pos;
    ++T.Count;
    T.Events.Add(Event);
    if (Rows.Num()<(Event==TEXT("sample") ? 11500 : 12000)) Rows.Add({I,MoveTemp(P)});
    else ++Drops;
}

void FWireMotion::Frame()
{
    auto Waiting=MoveTemp(Deferred);
    for (auto A:Waiting)
    {
        const int Before=Tracks.Num();
        if (A.IsValid()) Add(A.Get(),TEXT("late_binding"));
        if(Tracks.Num()!=Before) ++Late;
    }
    for (int I=0;I<Tracks.Num();++I)
        if (!Tracks[I].Ended) Sample(I,Tracks[I].Actor.IsValid() && Tracks[I].Part.IsValid() ? TEXT("sample") : TEXT("lost"));
}

FObject FWireMotion::Summary(int I) const
{
    auto R=MakeShared<FJsonObject>();
    auto& T=Tracks[I];
    R->SetNumberField(TEXT("index"),I);
    R->SetStringField(TEXT("object"),T.Name);
    R->SetStringField(TEXT("component"),T.Component);
    R->SetNumberField(TEXT("samples"),T.Count);
    R->SetNumberField(TEXT("last_sim_s"),T.Last.Time);
    R->SetNumberField(TEXT("distance_cm"),(T.Last.Pos-T.Last.Player).Size());
    if (T.Last.Valid) R->SetNumberField(TEXT("speed"),T.Last.Velocity.Size());
    R->SetNumberField(TEXT("peak"),T.Peak);
    R->SetNumberField(TEXT("apex_z"),T.Apex);
    R->SetNumberField(TEXT("closing_speed"),T.Closing);
    if (T.Crossing>=0) R->SetNumberField(TEXT("estimated_crossing_s"),T.Crossing);
    R->SetNumberField(TEXT("path_cm"),T.Path);
    R->SetNumberField(TEXT("segments"),T.Segment+1);
    R->SetBoolField(TEXT("ended"),T.Ended);
    if (T.Launch>=0) { R->SetNumberField(TEXT("launch_s"),T.Launch); R->SetNumberField(TEXT("launch_speed"),T.Speed); }
    if (T.Closest<BIG_NUMBER) R->SetNumberField(TEXT("closest_cm"),T.Closest);
    R->SetStringField(TEXT("events"),FString::Join(T.Events.Array(),TEXT(",")));
    return R;
}

FObject FWireMotion::Page(const FObject& Q) const
{
    if(RunId.IsEmpty())return Status(TEXT("expired_motion"));
    const auto* History=Field(Q,TEXT("id"))==RunId ? &Rows : Archived.Find(Field(Q,TEXT("id")));
    if(!History) return Status(TEXT("expired_motion"));
    auto R=Status(TEXT("ok"));
    FValues Out;
    int I=int(FMath::Clamp(Num(Q,TEXT("cursor")),0.,12000.));
    for (;I<History->Num() && Out.Num()<24;++I)
    {
        auto& E=(*History)[I];
        auto& P=E.Point;
        if (Q->HasField(TEXT("index")) && E.Index!=Num(Q,TEXT("index"))) continue;
        if (Q->HasField(TEXT("events")) && P.Event==TEXT("sample") && P.Derived.IsEmpty()) continue;
        auto V=MakeShared<FJsonObject>();
        V->SetNumberField(TEXT("seq"),I);
        V->SetNumberField(TEXT("index"),E.Index);
        V->SetNumberField(TEXT("tick"),P.Tick);
        V->SetNumberField(TEXT("sim_s"),P.Time);
        V->SetNumberField(TEXT("wall_s"),P.Wall);
        V->SetStringField(TEXT("event"),P.Event);
        if (!P.Other.IsEmpty()) { V->SetStringField(TEXT("other"),P.Other); FSample::Vector(V,TEXT("normal"),P.Normal); }
        if (!P.Derived.IsEmpty()) V->SetStringField(TEXT("derived"),P.Derived.TrimStartAndEnd());
        if (P.Event==TEXT("contact") || P.Event==TEXT("bounce")) FSample::Vector(V,TEXT("impact"),P.Impact);
        FSample::Vector(V,TEXT("camera"),P.Camera);
        FSample::Vector(V,TEXT("forward"),P.Forward);
        FSample::Vector(V,TEXT("relative"),P.Local);
        FSample::Vector(V,TEXT("relative_velocity"),P.ParentVelocity);
        V->SetNumberField(TEXT("angular_deg_s"),P.Angular);
        FSample::Vector(V,TEXT("pos"),P.Pos);
        FSample::Vector(V,TEXT("root"),P.Root);
        FSample::Vector(V,TEXT("component_velocity"),P.ComponentVelocity);
        FSample::Vector(V,TEXT("extent"),P.Extent);
        if (P.Valid)
        {
            FSample::Vector(V,TEXT("filtered"),P.Filtered);
            V->SetNumberField(TEXT("residual_cm"),P.Residual);
            V->SetNumberField(TEXT("native_error"),(P.Native-P.Velocity).Size());
        }
        FSample::Vector(V,TEXT("player"),P.Player);
        FSample::Vector(V,TEXT("native"),P.Native);
        if (P.Valid) { FSample::Vector(V,TEXT("velocity"),P.Velocity); FSample::Vector(V,TEXT("acceleration"),P.Acceleration); }
        Out.Add(MakeShared<FJsonValueObject>(V));
    }
    if (I<History->Num()) R->SetNumberField(TEXT("next"),I);
    R->SetArrayField(TEXT("samples"),Out);
    R->SetNumberField(TEXT("drops"),History==&Rows?Drops:PriorDrops);
    return R;
}

void FWireMotion::Release()
{
    if (Input.Held) Input.Send(false);
    if (Input.JumpHeld) Input.Send(false,true);
}

void FWireMotion::Unbind(FTrack& T)
{
    if (!UObjectInitialized() || !IsValid(T.Listener.Get())) { T.Listener.Reset(); return; }
    if (T.Actor.IsValid()) T.Actor->OnActorBeginOverlap.RemoveAll(T.Listener.Get());
    if (T.Projectile.IsValid())
    {
        T.Projectile->OnProjectileBounce.RemoveAll(T.Listener.Get());
        T.Projectile->OnProjectileStop.RemoveAll(T.Listener.Get());
    }
    T.Listener->MotionEvent=nullptr;
    T.Listener.Reset();
}

void FWireMotion::Stop()
{
    Release();
    for (auto& T:Tracks) Unbind(T);
    if (Hooks) Hooks->Stop(Hooks->Motion);
    Hooks=nullptr;
    Pending.Reset();
    Receipt.Reset();
}

void FWireMotion::Done(const FString& Code)
{
    Release();
    Receipt->SetStringField(TEXT("status"),Code);
    Receipt->SetNumberField(TEXT("drops"),Drops);
    Receipt->SetNumberField(TEXT("late_bindings"),Late);
    Receipt->SetNumberField(TEXT("frames"),Frames);
    if (LastLock>=0) Receipt->SetNumberField(TEXT("lock_ms"),LastLock*1000);
    if (BlockedFrames) Receipt->SetNumberField(TEXT("blocked_frames"),BlockedFrames);
    if (Frames)
    {
        Receipt->SetNumberField(TEXT("aligned_fraction"),double(Aligned)/Frames);
        Receipt->SetNumberField(TEXT("mean_error"),ErrorSum/Frames);
        Receipt->SetNumberField(TEXT("saturated"),Saturated);
        Errors.Sort();
        if (Errors.Num()) Receipt->SetNumberField(TEXT("p95_error"),Errors[int(.95*Errors.Num())]);
    }
    if (Locked>=0) Receipt->SetObjectField(TEXT("motion"),Summary(Locked));
    else
    {
        FValues Results;
        for (int I=0;I<Tracks.Num();++I) Results.Add(MakeShared<FJsonValueObject>(Summary(I)));
        Receipt->SetArrayField(TEXT("tracks"),Results);
    }
    Pending.Reset();
}

FObject FWireMotion::Step(const FObject& Q,const FString& Id,ACharacter* Pawn,FLiveReads& Reads,
    FActorHooks& Bus,const FCatalog& Catalog,UGameViewportClient* V,int64 FrameId)
{
    if (Receipt && !Pending)
    {
        auto R=Receipt;
        Receipt.Reset();
        return R;
    }
    if (Pending) return {};
    const auto Op=Field(Q,TEXT("op"));
    if (Op==TEXT("arm") || Op==TEXT("scan"))
    {
        // Retain one prior run of copied numeric samples, never listeners or actor references.
        auto Prior=MoveTemp(Rows);
        auto PreviousId=RunId;
        const int Lost=Drops;
        *this=FWireMotion();
        if(!PreviousId.IsEmpty() && PreviousId!=Id)
        {
            Archived.Add(PreviousId,MoveTemp(Prior));
            PriorDrops=Lost;
        }
        DiscoveryTick=FrameId;
        RunId=Id;
        Arm=Q;
        Hooks=&Bus;
        Player=Pawn;
        Tick=FrameId;
        Start=FPlatformTime::Seconds();
        Bus.Start(Pawn->GetWorld());
        Bus.Motion.Spawn=[this](AActor* A){
            if (!Arm->HasField(TEXT("actor")) && !Arm->HasField(TEXT("mesh")) &&
                Field(Arm,TEXT("include")).Contains(TEXT("spawned"))) Add(A,TEXT("spawn"));
        };
        Bus.Motion.Destroy=[this](AActor* A){
            for (int I=0;I<Tracks.Num();++I) if (Tracks[I].Actor.Get(true)==A) Sample(I,TEXT("destroy"));
        };
        Bus.Motion.Hit=[this](AActor* A,AActor* B,const FHitResult& H){
            for (int I=0;I<Tracks.Num();++I) if (Tracks[I].Actor.Get(true)==A) Sample(I,TEXT("contact"),B,&H);
        };
        if (Q->HasField(TEXT("actor")))
        {
            auto Name=Field(Q,TEXT("actor"));
            Add(Name==TEXT("p1") ? Pawn : Reads.Resolve(Name),TEXT("existing"));
            if (!Tracks.Num()) return Status(TEXT("missing_point"));
        }
        else if (Q->HasField(TEXT("mesh")))
        {
            for (auto& M:Reads.Meshes) if (M.Id==Field(Q,TEXT("mesh")) && M.Mesh.IsValid() && M.Owner.IsValid())
                Add(M.Owner.Get(),TEXT("existing"),M.Mesh.Get());
            if (!Tracks.Num()) return Status(TEXT("stale_mesh"));
        }
        else if (Field(Q,TEXT("include")).Contains(TEXT("existing")))
        {
            int Budget=8192;
            for (auto* L:Pawn->GetWorld()->GetLevels()) if (L && L->bIsVisible)
                for (AActor* A:L->Actors)
                {
                    if (--Budget<0) { ++Drops; break; }
                    Add(A,TEXT("existing"));
                }
        }
        if (Op==TEXT("arm")) return Status(TEXT("ok"));
    }
    if (!Active() || Field(Arm,TEXT("name"))!=Field(Q,TEXT("name"))) return Status(TEXT("missing_motion"));
    Input=FTraversal();
    if ((Op==TEXT("follow") || Op==TEXT("engage")) && !BindMotion(Q,Input,Catalog)) return Status(TEXT("stale_action"));
    Pending=Q;
    Receipt=Status(TEXT("running"));
    Input.Result=Receipt;
    Input.Route=V;
    Begin=Pawn->GetWorld()->GetTimeSeconds();
    Frames=Aligned=Saturated=BlockedFrames=0;
    LastLock=Occlusion=-1;
    Errors.Reset();
    ErrorSum=0;
    Press=Started=-1;
    return {};
}

// Intersection of a moving point with an expanding shot sphere, or a fixed reach sphere.
static bool Window(FVector R,FVector V,double Speed,double Radius,double& Enter,double& Exit)
{
    double A=V.SizeSquared()-Speed*Speed, B=2*R.Dot(V), C=R.SizeSquared()-Radius*Radius;
    Enter=0; Exit=BIG_NUMBER;
    if (FMath::Abs(A)<1e-7)
    {
        if (FMath::Abs(B)<1e-7) return C<=0;
        if (B<0) Enter=FMath::Max(0.,-C/B);
        else Exit=-C/B;
        return Exit>=Enter;
    }
    double D=B*B-4*A*C;
    if (D<0) return false;
    double X=(-B-FMath::Sqrt(D))/(2*A), Y=(-B+FMath::Sqrt(D))/(2*A);
    if (A<0) Enter=FMath::Max(0.,X);
    else { Enter=FMath::Max(0.,X); Exit=Y; }
    return Exit>=Enter;
}

void FWireMotion::Drive(APlayerController* PC,UEnhancedPlayerInput* Owner)
{
    if (!Pending) return;
    auto Q=Pending;
    const auto Op=Field(Q,TEXT("op")), Mode=Field(Q,TEXT("mode"));
    auto* Pawn=Player.Get();
    if (!Pawn || !PC) return Done(TEXT("target_changed"));
    const double Now=Pawn->GetWorld()->GetTimeSeconds(), Elapsed=Now-Begin;
    const bool Timeout=Elapsed>=Num(Q,TEXT("seconds"));
    if (Op==TEXT("report") || Op==TEXT("scan"))
    {
        if (Timeout) Done(TEXT("ok"));
        return;
    }
    if (Drops || Late) return Done(TEXT("incomplete_motion"));
    if (Op==TEXT("await"))
    {
        if (Tracks.Num()>1 && Field(Arm,TEXT("pick"))!=TEXT("first")) return Done(TEXT("ambiguous_motion"));
        if (Tracks.Num()) Locked=0;
        if (Locked>=0)
        {
            auto& T=Tracks[Locked];
            if (T.Events.Contains(Field(Q,TEXT("event")))) return Done(TEXT("matched"));
            if (Q->HasField(TEXT("metric")) && T.Last.Valid && !T.Ended)
            {
                const auto Key=Field(Q,TEXT("metric")), Cmp=Field(Q,TEXT("compare"));
                const double X=Key==TEXT("speed") ? T.Last.Velocity.Size() : Key==TEXT("closing") ? T.Closing :
                    Key==TEXT("distance") ? (T.Last.Pos-T.Last.Player).Size() : Key==TEXT("closest") ? T.Closest :
                    Key==TEXT("path") ? T.Path : Key==TEXT("peak") ? T.Peak : (Now-T.Last.Time)*1000;
                const double Y=Num(Q,TEXT("value"));
                Receipt->SetNumberField(Key,X);
                if (Cmp==TEXT(">") ? X>Y : Cmp==TEXT("<") ? X<Y : Cmp==TEXT(">=") ? X>=Y : X<=Y)
                    return Done(TEXT("matched"));
            }
        }
        if (Timeout) Done(TEXT("timeout"));
        return;
    }
    if (Press>=0)
    {
        Release();
        Receipt->SetNumberField(TEXT("release_tick"),Tick);
        return Done(Input.Received && Input.Released ? TEXT("delivered") : TEXT("route_unavailable"));
    }
    if (Timeout) return Done(Op==TEXT("follow") && Frames ? TEXT("completed") : TEXT("timeout"));
    const bool Preview=Op==TEXT("predict"), Follow=Op==TEXT("follow"), Melee=Mode==TEXT("melee");
    if (!Preview && (!Owner || !Input.Look.IsValid() || !Input.Route.IsValid() || !Input.Route->Viewport || PC->bShowMouseCursor))
        return Done(TEXT("route_unavailable"));
    if (Input.JumpButton.IsValid() && Started<0)
    {
        if (PC->IsInputKeyDown(Input.JumpButton)) return Done(TEXT("key_busy"));
        Started=Tick;
        Input.Send(true,true);
        return;
    }
    if (Input.JumpHeld && Tick-Started>=Num(Q,TEXT("start_ticks"))) Input.Send(false,true);
    if (Tracks.Num()>1 && Field(Arm,TEXT("pick"))!=TEXT("first")) return Done(TEXT("ambiguous_motion"));
    if (Locked<0)
    {
        if (!Tracks.Num()) return;
        Locked=0;
    }
    auto& T=Tracks[Locked];
    auto& P=T.Last;
    if (T.Ended || !T.Part.IsValid() || !T.Actor.IsValid()) return Done(TEXT("target_lost"));
    if (T.Dormant || T.Actor->IsHidden() || T.Part->GetAttachParent()!=T.Parent.Get()) return Done(TEXT("target_lost"));
    if (T.Reused) return Done(TEXT("activation_changed"));
    if (T.Segment && T.ValidCount<2 && !Follow) return;
    if (!P.Valid || Now-P.Time>.1 || Now<P.Time || P.Filtered.Size()<Num(Q,TEXT("min_speed"))) return;
    FVector FacingAxis=Pawn->GetActorForwardVector();
    const FName Socket(*Field(Q,Melee ? TEXT("weapon") : TEXT("muzzle")));
    auto* Mesh=Pawn->GetMesh();
    if (!Socket.IsNone() && (!Mesh || !Mesh->DoesSocketExist(Socket))) return Done(TEXT("missing_socket"));
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    FVector Origin=Melee ? Pawn->GetActorLocation() : Eye;
    if (!Socket.IsNone())
    {
        if (Melee) FacingAxis=Mesh->GetSocketRotation(Socket).Vector();
        else Origin=Mesh->GetSocketLocation(Socket);
    }
    double Delay=Num(Q,TEXT("delay_ms"))*.001;
    if (!Melee) Origin+=Pawn->GetVelocity()*Delay;
    FSample::Vector(Receipt,TEXT("origin"),Origin);
    FVector Aim=P.Pos+FVector(0,0,Num(Q,TEXT("height")))+P.Filtered*(Now-P.Time+Delay);
    Receipt->SetNumberField(TEXT("residual_cm"),P.Residual);
    Receipt->SetStringField(TEXT("model"),TEXT("measured_linear"));
    double Enter=0, Exit=0;
    bool Ready=true;
    if (Mode==TEXT("projectile") && !Follow)
    {
        const FVector Relative=P.Filtered-Pawn->GetVelocity()*Num(Q,TEXT("inherit"));
        if (!Window(Aim-Origin,Relative,Num(Q,TEXT("speed")),0,Enter,Exit) || Enter>Num(Q,TEXT("horizon")))
            return Done(TEXT("no_intercept"));
        Aim+=Relative*Enter;
        Receipt->SetNumberField(TEXT("flight_s"),Enter);
    }
    if (Melee)
    {
        double Windup=Num(Q,TEXT("windup_ms"))*.001, ActiveTime=Num(Q,TEXT("active_ms"))*.001;
        FVector Relative=P.Filtered-Pawn->GetVelocity();
        if (!Window(Aim-Origin-Pawn->GetVelocity()*Delay,Relative,0,Num(Q,TEXT("reach")),Enter,Exit) || Enter>Num(Q,TEXT("horizon"))) return;
        Receipt->SetNumberField(TEXT("earliest_ms"),(Enter-Windup-ActiveTime)*1000);
        if (Exit<BIG_NUMBER) Receipt->SetNumberField(TEXT("latest_ms"),(Exit-Windup)*1000);
        if (Exit<Windup) return Done(TEXT("too_late"));
        Ready=Enter<=Windup+ActiveTime;
        Aim+=Relative*FMath::Max(Enter,Windup)-Pawn->GetVelocity()*Delay;
        const double Facing=FMath::RadiansToDegrees(FMath::Acos(FMath::Clamp(FacingAxis.GetSafeNormal2D().Dot((Aim-Origin).GetSafeNormal2D()),-1.,1.)));
        Receipt->SetNumberField(TEXT("facing_deg"),Facing);
        Ready &= Facing<=Num(Q,TEXT("facing"));
    }
    FSample::Vector(Receipt,TEXT("aim"),Aim);
    const FVector Direction=(Aim-(Melee ? Eye : Origin)).GetSafeNormal();
    auto Delta=(Direction.Rotation()-View).GetNormalized();
    double Error=FMath::RadiansToDegrees(FMath::Acos(FMath::Clamp(View.Vector().Dot(Direction),-1.,1.)));
    Receipt->SetNumberField(TEXT("error_deg"),Error);
    Receipt->SetNumberField(TEXT("age_ms"),(Now-P.Time)*1000);
    ++Frames;
    ErrorSum+=Error;
    if (Errors.Num()<8192) Errors.Add(Error);
    const bool On=Error<=Num(Q,TEXT("degrees"));
    if (On) ++Aligned;
    FHitResult Hit;
    auto Obstructed=[&](FVector From,FVector To)
    {
        return Pawn->GetWorld()->LineTraceSingleByChannel(Hit,From,To,ECC_Visibility,
            FCollisionQueryParams(NAME_None,false,Pawn)) && (Hit.GetActor()!=T.Actor.Get() ||
            (T.Part.Get()!=T.Actor->GetRootComponent() && !T.Actor->IsA<ACharacter>() && Hit.GetComponent()!=T.Part.Get()));
    };
    const bool Blocked=Obstructed(Eye,P.Pos) || Obstructed(Origin,Aim);
    if (Blocked)
    {
        ++BlockedFrames;
        if (Occlusion<0) Occlusion=Now;
        Receipt->SetStringField(TEXT("blocker"),GetNameSafe(Hit.GetActor()));
        if (!Preview && (Now-Occlusion)*1000>=Num(Q,TEXT("grace_ms"))) return Done(TEXT("occluded"));
    }
    else
    {
        Occlusion=-1;
        if (On && LastLock<0) LastLock=Elapsed;
    }
    Ready &= P.Residual<=Num(Q,TEXT("max_error"));
    Receipt->SetBoolField(TEXT("blocked"),Blocked);
    Receipt->SetBoolField(TEXT("ready"),On && Ready && !Blocked);
    if (Preview) return Done(TEXT("ok"));
    if (!On && !Blocked)
    {
        double Gain=Num(Q,TEXT("gain")), Cap=Num(Q,TEXT("cap"));
        if (FMath::Max(FMath::Abs(Delta.Yaw),FMath::Abs(Delta.Pitch))*Gain>Cap) ++Saturated;
        if (Input.OnInput) Input.OnInput();
        Owner->InjectInputForAction(Input.Look.Get(),FInputActionValue(EInputActionValueType::Axis2D,
            FVector(FMath::Clamp(Delta.Yaw*Gain,-Cap,Cap),Num(Q,TEXT("pitch"))*FMath::Clamp(Delta.Pitch*Gain,-Cap,Cap),0)));
    }
    else if (On && !Follow && Ready && !Blocked)
    {
        if (PC->IsInputKeyDown(Input.Button)) return Done(TEXT("key_busy"));
        Press=Tick;
        Receipt->SetNumberField(TEXT("press_tick"),Press);
        Receipt->SetNumberField(TEXT("press_sim_s"),Now);
        Input.Send(true);
    }
}
}
