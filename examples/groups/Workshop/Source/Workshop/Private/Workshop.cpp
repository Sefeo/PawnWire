// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Keys: 1-5 pick a tool, T hover the next object, E select it, F use the tool, B build one more.
#include "Workshop.h"
#include "Components/InputComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/World.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl,Workshop)

AWorkshop::AWorkshop()
{
    PrimaryActorTick.bCanEverTick=true;
    SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Root")));
    // The game's data. A new tool, resource or object is one more row.
    Tools={
        {TEXT("press"),TEXT("steam"),TEXT("crushed"),10,25},
        {TEXT("torch"),TEXT("oil"),TEXT("burned"),5,40},
    };
    Resources={
        {TEXT("steam"),100,100},
        {TEXT("oil"),50,50},
    };
    Kinds={
        {TEXT("crate"),100,0},
        {TEXT("drone"),60,100},
    };
}

void AWorkshop::BeginPlay()
{
    Super::BeginPlay();
    APlayerController* Player=GetWorld()->GetFirstPlayerController();
    if (!Player) return;
    EnableInput(Player);
    const FKey Numbers[]={EKeys::One,EKeys::Two,EKeys::Three,EKeys::Four,EKeys::Five};
    for (int32 I=0; I<FMath::Min(Tools.Num(),int32(UE_ARRAY_COUNT(Numbers))); ++I) Bind(Numbers[I],[this,I]{ Active=I; });
    Bind(EKeys::T,[this]{ HoverNext(); });
    Bind(EKeys::E,[this]{ Selected=Hovered; });
    Bind(EKeys::F,[this]{ Use(); });
    Bind(EKeys::B,[this]{ Build(); });
    const APawn* Pawn=Player->GetPawn();
    Origin=(Pawn ? Pawn->GetActorLocation() : GetActorLocation())+FVector(400,0,0);
    for (const auto& Kind:Kinds) Spawn(Kind);
}

void AWorkshop::Bind(const FKey& Key,TFunction<void()> Do)
{
    FInputKeyBinding Row(FInputChord(Key),IE_Pressed);
    Row.KeyDelegate.GetDelegateForManualSet().BindWeakLambda(this,[Do]{ Do(); });
    InputComponent->KeyBindings.Add(MoveTemp(Row));
}

void AWorkshop::Tick(float Seconds)
{
    Super::Tick(Seconds);
    // Flying objects circle their home.
    for (auto& Thing:Objects) if (Thing.Speed>0 && Thing.Actor.IsValid())
    {
        const double Angle=GetWorld()->GetTimeSeconds()*Thing.Speed/50;
        const FVector To=Thing.Home+FVector(0,FMath::Cos(Angle),FMath::Sin(Angle))*50;
        Thing.Velocity=(To-Thing.Actor->GetActorLocation())/FMath::Max(Seconds,0.001f);
        Thing.Actor->SetActorLocation(To);
    }
}

void AWorkshop::Spawn(const FWorkshopKind& Kind)
{
    const FVector At=Origin+FVector(0,(Made%5)*150-300,(Made/5)*150);
    AStaticMeshActor* Actor=GetWorld()->SpawnActor<AStaticMeshActor>(At,FRotator::ZeroRotator);
    if (!Actor) return;
    Actor->SetMobility(EComponentMobility::Movable);
    Actor->GetStaticMeshComponent()->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
    Actor->GetStaticMeshComponent()->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Actor->SetActorScale3D(FVector(0.6));
    FWorkshopObject Thing;
    Thing.Id=FString::Printf(TEXT("%s-%d"),*Kind.Name.ToString(),++Made);
    Thing.Kind=Kind.Name;
    Thing.Health=Thing.MaxHealth=Kind.Health;
    Thing.Speed=Kind.Speed;
    Thing.Home=At;
    Thing.Actor=Actor;
    Objects.Add(Thing);
}

bool AWorkshop::AttachCrate(AActor& Crate,FGuid Token)
{
    const FString Id=Token.ToString();
    if (&Crate==this || Crate.GetWorld()!=GetWorld() || !Token.IsValid() || Object(Id)) return false;
    auto& Thing=Objects.AddDefaulted_GetRef();
    Thing.Id=Id;
    Thing.Kind=Kinds[0].Name;
    Thing.Health=Thing.MaxHealth=Kinds[0].Health;
    Thing.Actor=&Crate;
    Thing.Home=Crate.GetActorLocation();
    return true;
}

bool AWorkshop::DetachCrate(AActor* Crate,FGuid Token)
{
    const FString Id=Token.ToString();
    if (const auto* Thing=Object(Id))
    {
        if (Thing->Actor.Get()!=Crate) return false;
        Objects.RemoveAll([&](const FWorkshopObject& O){ return O.Id==Id; });
    }
    if (Selected==Id) Selected.Reset();
    if (Hovered==Id) Hovered.Reset();
    return true;
}

void AWorkshop::Build()
{
    const FWorkshopObject* Seen=Object(Hovered);
    const FName Wanted=Seen ? Seen->Kind : Kinds[0].Name;
    if (const auto* Kind=Kinds.FindByPredicate([&](const FWorkshopKind& K){ return K.Name==Wanted; })) Spawn(*Kind);
}

void AWorkshop::HoverNext()
{
    if (Objects.IsEmpty()) return;
    const int32 At=Objects.IndexOfByPredicate([&](const FWorkshopObject& Thing){ return Thing.Id==Hovered; });
    Hovered=Objects[(At+1)%Objects.Num()].Id;
}

const FWorkshopObject* AWorkshop::Nearest(const FString& Kind,double& Distance) const
{
    const auto* PC=GetWorld()->GetFirstPlayerController();
    const APawn* Pawn=PC ? PC->GetPawn() : nullptr;
    if (!Pawn) return nullptr;
    const FWorkshopObject* Best=nullptr;
    for (const auto& Thing:Objects)
    {
        if (!Thing.Actor.IsValid() || !Thing.Kind.ToString().Equals(Kind,ESearchCase::IgnoreCase)) continue;
        const double D=FVector::Dist(Pawn->GetActorLocation(),Thing.Actor->GetActorLocation());
        if (!Best || D<Distance) { Best=&Thing; Distance=D; }
    }
    return Best;
}

void AWorkshop::Use()
{
    const FWorkshopTool Tool=Tools[Active];
    FWorkshopObject* Target=Object(Selected);
    FWorkshopResource* Has=Stock(Tool.Resource);
    if (!Target) { Decide(TEXT("rejected"),Tool.Name,FString(),TEXT("no_target"),0); return; }
    const FString Id=Target->Id;
    if (!Has || Has->Amount<Tool.Cost)
    {
        Decide(TEXT("rejected"),Tool.Name,Id,FString::Printf(TEXT("no_%s"),*Tool.Resource.ToString()),0);
        return;
    }
    Has->Amount-=Tool.Cost;
    Target->Health-=Tool.Damage;
    const bool Broken=Target->Health<=0;
    ++Uses;
    Decide(Tool.Effect,Tool.Name,Id,FString(),Tool.Damage);
    if (Broken) Remove(Id);
}

void AWorkshop::Remove(const FString& Id)
{
    const int32 At=Objects.IndexOfByPredicate([&](const FWorkshopObject& Thing){ return Thing.Id==Id; });
    if (At==INDEX_NONE) return;
    if (AActor* Actor=Objects[At].Actor.Get()) Actor->Destroy();
    Objects.RemoveAt(At);
    if (Selected==Id) Selected.Reset();
    if (Hovered==Id) Hovered.Reset();
    Decide(TEXT("destroyed"),Tools[Active].Name,Id,FString(),0);
}

void AWorkshop::Decide(FName Kind,FName Tool,const FString& Target,const FString& Reason,double Amount)
{
    OnDecision.Broadcast({Kind,Tool,Target,Reason,Amount});
}

FWorkshopResource* AWorkshop::Stock(FName Name)
{
    return Resources.FindByPredicate([&](const FWorkshopResource& R){ return R.Name==Name; });
}

FWorkshopObject* AWorkshop::Object(const FString& Id)
{
    return Objects.FindByPredicate([&](const FWorkshopObject& Thing){ return Thing.Id==Id; });
}

const TCHAR* AWorkshop::GetPhase() const
{
    const FWorkshopTool& Tool=Tools[Active];
    const auto* Has=Resources.FindByPredicate([&](const FWorkshopResource& R){ return R.Name==Tool.Resource; });
    return Has && Has->Amount>=Tool.Cost ? TEXT("ready") : TEXT("empty");
}

TArray<FString> AWorkshop::Report() const
{
    TArray<FString> Lines;
    for (const auto& Tool:Tools) Lines.Add(FString::Printf(TEXT("%s spends %.0f %s"),*Tool.Name.ToString(),Tool.Cost,*Tool.Resource.ToString()));
    for (const auto& R:Resources) Lines.Add(FString::Printf(TEXT("%s %.0f of %.0f"),*R.Name.ToString(),R.Amount,R.Max));
    for (const auto& Thing:Objects) Lines.Add(FString::Printf(TEXT("%s health %.0f"),*Thing.Id,Thing.Health));
    return Lines;
}

void UWorkshopSpawner::OnWorldBeginPlay(UWorld& InWorld)
{
    Super::OnWorldBeginPlay(InWorld);
    InWorld.SpawnActor<AWorkshop>();
}

bool UWorkshopSpawner::DoesSupportWorldType(const EWorldType::Type Type) const
{
    return Type==EWorldType::Game || Type==EWorldType::PIE;
}
