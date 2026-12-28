// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PawnWireAdapter.h"
#include "WireCombat.generated.h"

// The engine tells an actor's listeners when it takes damage. That needs an object with a UFUNCTION.
UCLASS(Transient)
class UWireCombat final : public UObject
{
    GENERATED_BODY()
public:
    void Start();
    void Watch(AActor* Actor);
    UFUNCTION() void Hurt(AActor* Victim,float Damage,const UDamageType* Type,AController* By,AActor* Causer);
    PawnWire::FRegistrations Registered;
    PawnWire::FPublish Publish;    // Set only while a case waits for combat.hit or a clip records.
    TWeakObjectPtr<UWorld> Current;
    TWeakObjectPtr<AActor> Enemy;    // Null before the first hit, stale once that enemy is gone.
    FString EnemyName;
    int32 Hits=0, EnemyHit=0;
};
