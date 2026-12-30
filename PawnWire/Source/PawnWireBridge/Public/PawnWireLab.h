// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "UObject/WeakObjectPtr.h"

class AActor;
class UWorld;

#define PAWNWIRE_LAB_VERSION 1

namespace PawnWire
{
// Game thread, standalone PIE only. Register in an editor module. Unregister
// before unloading, never unload during a callback. Keep actors unreplicated,
// independent and free of construction side effects. Placement and Ready are
// pure. Release must handle failed initialization and an already gone actor.
// Release runs once per allocation while safe, including when SpawnActor
// returns null before Initialize. Release must tolerate an unknown ID.
// Use the instance ID for external resources and release them independently
// on world end or module unload if the Bridge can no longer call you.
struct FLabDefinition
{
    FString Name, Args;
    TWeakObjectPtr<UClass> Class;
    TFunction<bool(UWorld&, const FJsonObject&, FTransform&)> Placement;
    TFunction<bool(AActor&, const FJsonObject&, FGuid)> Initialize;
    TFunction<bool(AActor&, FGuid)> Ready;
    TFunction<bool(UWorld&, AActor*, FGuid)> Release;
};

PAWNWIREBRIDGE_API uint64 AddLabDefinition(int32 Version, FLabDefinition* Definition);
PAWNWIREBRIDGE_API void UnregisterLabDefinition(uint64 Token);
inline uint64 RegisterLabDefinition(FLabDefinition Definition)
{
    return AddLabDefinition(PAWNWIRE_LAB_VERSION,&Definition);
}
}
