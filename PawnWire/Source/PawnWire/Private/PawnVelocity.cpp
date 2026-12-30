// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PlayState.h"
#include "Components/SceneComponent.h"
#include "UObject/UnrealType.h"

namespace PawnWire
{
// UE 5.7 APawn stops at UPawnMovementComponent. From 5.8 it also asks
// IMovementInterface. Keep the optional Mover plugin out of module dependencies.
bool ReadPawnVelocity(const APawn& Pawn, FVector& Out)
{
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    if (Pawn.ActorHasTag(TEXT("PawnWireTrialMissingVelocity"))) return false;
#endif
    Out=Pawn.GetVelocity();
    if (Out.ContainsNaN()) return false;
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    if (!Out.IsZero() || Pawn.GetMovementComponent() ||
        (Pawn.GetRootComponent() && Pawn.GetRootComponent()->IsSimulatingPhysics())) return true;

    UClass* Type=FindObject<UClass>(nullptr,TEXT("/Script/Mover.MoverComponent"));
    if (!Type) return true;
    UActorComponent* Source=nullptr;
    for (UActorComponent* Part:Pawn.GetComponents())
    {
        if (!Part || !Part->IsA(Type)) continue;
        if (Source || !IsValid(Part) || !Part->IsRegistered() || !Part->IsActive() || Part->GetOwner()!=&Pawn)
            return false;
        Source=Part;
    }
    if (!Source) return true;

    // Only call the engine's native const getter on this exact component class.
    UFunction* Getter=Type->FindFunctionByName(TEXT("GetVelocity"));
    if (!Getter || Getter->GetOuter()!=Type || !Getter->HasAllFunctionFlags(FUNC_Native | FUNC_Const) ||
        Getter->NumParms!=1 || Getter->ParmsSize!=sizeof(FVector)) return false;
    const auto* Value=CastField<FStructProperty>(Getter->GetReturnProperty());
    if (!Value || Value->Struct!=TBaseStructure<FVector>::Get() || Value->GetOffset_ForInternal()!=0) return false;
    Source->ProcessEvent(Getter,&Out);
    return !Out.ContainsNaN();
#else
    return true;
#endif
}
}
