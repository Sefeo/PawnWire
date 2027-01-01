// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireCombat.h"
#include "EngineUtils.h"
#include "GameFramework/Pawn.h"
#include "Modules/ModuleManager.h"

using namespace PawnWire;

static bool IsPlayer(const AActor* Actor) { const auto* P=Cast<APawn>(Actor); return P && P->IsPlayerControlled(); }

void UWireCombat::Start()
{
    // Pawns of the level, pawns that spawn later and pawns of a streamed level.
    FWorldDelegates::OnWorldInitializedActors.AddWeakLambda(this,[this](const FActorsInitializedParams& Params) {
        if (!Params.World || !Params.World->IsGameWorld()) return;
        Current=Params.World;
        Enemy=nullptr; EnemyName.Reset(); Hits=EnemyHit=0;
        for (TActorIterator<APawn> It(Params.World); It; ++It) Watch(*It);
        Params.World->AddOnActorSpawnedHandler(FOnActorSpawned::FDelegate::CreateUObject(this,&UWireCombat::Watch));
    });
    FWorldDelegates::LevelAddedToWorld.AddWeakLambda(this,[this](ULevel* Level,UWorld* World) {
        if (Level && World && Current==World) for (AActor* Actor:Level->Actors) Watch(Actor); });

    FCapability Hit;
    Hit.Name=TEXT("combat.hit");
    Hit.Kind=TEXT("event");
    Hit.Meaning=TEXT("A pawn took engine damage. hit: counts from 1 in each world. attacker: name of the actor that "
        "caused it, empty if the game gave none. damage: in HP. Boxes and dummies take no engine damage.");
    Hit.Fields=TEXT("hit:number,attacker:string,victim:string,damage:number,by_player:bool,to_player:bool");
    Hit.Subscribe=[this](UWorld& World,FPublish To)->FDetach {
        if (Current==&World) Publish=MoveTemp(To);
        return Current==&World ? FDetach([this]{ Publish=nullptr; }) : FDetach();
    };
    Registered.Add(MoveTemp(Hit));

    FCapability Last;
    Last.Name=TEXT("combat.last_hit");
    Last.Kind=TEXT("fact");
    Last.Meaning=TEXT("The enemy hit last, by anyone. It is also the live subject. hit: the number of that combat.hit, "
        "0 before the first. exists: false when the actor is removed, some time after it dies.");
    Last.Fields=TEXT("hit:number,enemy:string,exists:bool");
    Last.Query=[this](UWorld& World,const FFields&)->FFields {
        if (Current!=&World) return {};
        auto Data=MakeShared<FJsonObject>();
        Data->SetNumberField(TEXT("hit"),EnemyHit);
        Data->SetStringField(TEXT("enemy"),EnemyName);
        Data->SetBoolField(TEXT("exists"),Enemy.IsValid());
        return Data;
    };
    Last.ResolveSubject=[this](UWorld&,const FJsonObject&) { return FSubject{Enemy}; };
    Registered.Add(MoveTemp(Last));
}

void UWireCombat::Watch(AActor* Actor)
{
    if (Cast<APawn>(Actor)) Actor->OnTakeAnyDamage.AddUniqueDynamic(this,&UWireCombat::Hurt);
}
void UWireCombat::Hurt(AActor* Victim,float Damage,const UDamageType*,AController*,AActor* Causer)
{
    if (!Victim || Current!=Victim->GetWorld()) return;
    ++Hits;
    if (!IsPlayer(Victim)) { Enemy=Victim; EnemyName=Victim->GetName(); EnemyHit=Hits; }
    if (!Publish) return;
    auto Data=MakeShared<FJsonObject>();
    Data->SetNumberField(TEXT("hit"),Hits);
    Data->SetStringField(TEXT("attacker"),Causer ? Causer->GetName() : FString());
    Data->SetStringField(TEXT("victim"),Victim->GetName());
    Data->SetNumberField(TEXT("damage"),Damage);
    Data->SetBoolField(TEXT("by_player"),IsPlayer(Causer));
    Data->SetBoolField(TEXT("to_player"),IsPlayer(Victim));
    Publish(Data);
}

class FWireCombatModule final : public IModuleInterface
{
    TStrongObjectPtr<UWireCombat> Listener;
    void StartupModule() override { Listener.Reset(NewObject<UWireCombat>()); Listener->Start(); }
    void ShutdownModule() override { if (UObjectInitialized() && Listener) Listener->Registered.Reset(); Listener.Reset(); }  // Engine exit destroys the listener first.
};
IMPLEMENT_MODULE(FWireCombatModule,WireCombat)
