// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnWireLab.h"
#include "PawnWireAdapter.h"
#include "Workshop.h"
#include "EngineUtils.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"

using namespace PawnWire;

static AWorkshop* Shop(UWorld& W)
{
    AWorkshop* Found=nullptr;
    for (TActorIterator<AWorkshop> It(&W); It; ++It)
    {
        if (Found) return nullptr;
        Found=*It;
    }
    return Found;
}

static FFields Inventory(UWorld& W,const FFields&)
{
    auto* Game=Shop(W);
    if (!Game || Game->GetResources().IsEmpty()) return {};
    const auto& Objects=Game->GetObjects();
    auto R=MakeShared<FJsonObject>();
    R->SetNumberField(TEXT("count"),Objects.Num());
    R->SetNumberField(TEXT("steam"),Game->GetResources()[0].Amount);
    R->SetNumberField(TEXT("health"),Objects.Num()==3 ? Objects[2].Health : -1);
    R->SetBoolField(TEXT("selected"),Objects.Num()==3 && Game->GetSelected()==Objects[2].Id);
    R->SetBoolField(TEXT("clear"),Game->GetSelected().IsEmpty() && Game->GetHovered().IsEmpty());
    R->SetBoolField(TEXT("originals"),Objects.Num()>=2 && Objects[0].Health==100 &&
        Objects[1].Health==60 && Objects[0].Actor.IsValid() && Objects[1].Actor.IsValid());
    return R;
}

class FLabWorkshop final : public IModuleInterface
{
    struct FLease
    {
        TWeakObjectPtr<AWorkshop> Owner;
        TWeakObjectPtr<AActor> Actor;
        TWeakObjectPtr<AActor> Original[2];
    };
    TMap<FGuid,FLease> Leases;
    uint64 Token=0;
    FRegistrations Facts;
    void StartupModule() override
    {
        FLabDefinition Crate;
        Crate.Name=TEXT("workshop.crate");
        Crate.Class=AStaticMeshActor::StaticClass();
        Crate.Placement=[](UWorld& W,const FJsonObject&,FTransform& At)
        {
            auto* Game=Shop(W);
            if (!Game || Game->GetObjects().Num()!=2) return false;
            At=FTransform(FRotator::ZeroRotator,Game->GetObjects()[0].Home+FVector(0,300,0),FVector(.6));
            return true;
        };
        Crate.Initialize=[this](AActor& Actor,const FJsonObject&,FGuid Id)
        {
            auto& Mesh=*CastChecked<AStaticMeshActor>(&Actor);
            Mesh.SetMobility(EComponentMobility::Movable);
            auto* Component=Mesh.GetStaticMeshComponent();
            Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            auto* Asset=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
            if (!Asset || !Component->SetStaticMesh(Asset)) return false;
            auto* Game=Shop(*Actor.GetWorld());
            if (!Game || Game->GetObjects().Num()!=2 || !Game->AttachCrate(Actor,Id)) return false;
            auto& Lease=Leases.Add(Id);
            Lease.Owner=Game;
            Lease.Actor=&Actor;
            for (int I=0;I<2;++I) Lease.Original[I]=Game->GetObjects()[I].Actor;
            return true;
        };
        Crate.Ready=[](AActor& Actor,FGuid Id)
        {
            auto* Game=Shop(*Actor.GetWorld());
            return Game && Game->GetObjects().ContainsByPredicate([&](const FWorkshopObject& O){
                return O.Id==Id.ToString() && O.Actor.Get()==&Actor && O.Health==100;
            });
        };
        Crate.Release=[this](UWorld& W,AActor* Actor,FGuid Id)
        {
            FLease Lease;
            if (!Leases.RemoveAndCopyValue(Id,Lease)) return true; // Never attached.
            auto* Game=Lease.Owner.Get();
            if (!Game || Game->GetWorld()!=&W || Lease.Actor.Get()!=Actor ||
                !Game->DetachCrate(Actor,Id) || Game->GetObjects().Num()!=2) return false;
            for (int I=0;I<2;++I)
                if (!Lease.Original[I].IsValid() || Game->GetObjects()[I].Actor!=Lease.Original[I]) return false;
            return true;
        };
        FWorldDelegates::OnWorldCleanup.AddRaw(this,&FLabWorkshop::WorldEnded);
        Token=RegisterLabDefinition(MoveTemp(Crate));
        FCapability State;
        State.Name=TEXT("workshop.inventory");
        State.Kind=TEXT("fact");
        State.Fields=TEXT("count:number,steam:number,health:number,selected:bool,originals:bool,clear:bool");
        State.Meaning=TEXT("Object count, steam, third object HP (-1 if absent), selection and original health.");
        State.Query=Inventory;
        Facts.Add(MoveTemp(State));
    }
    void WorldEnded(UWorld* W,bool,bool)
    {
        for (auto It=Leases.CreateIterator();It;++It)
            if (!It.Value().Owner.IsValid() || It.Value().Owner->GetWorld()==W) It.RemoveCurrent();
    }
    void ShutdownModule() override
    {
        UnregisterLabDefinition(Token);
        FWorldDelegates::OnWorldCleanup.RemoveAll(this);
        for (const auto& Lease:Leases)
            if (auto* Game=Lease.Value.Owner.Get()) Game->DetachCrate(Lease.Value.Actor.Get(),Lease.Key);
        Leases.Reset();
        Facts.Reset();
    }
};
IMPLEMENT_MODULE(FLabWorkshop,LabWorkshop)
