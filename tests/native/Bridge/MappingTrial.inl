// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in the test host. Changes one player's input mappings as a picked-up item does.
#include "UObject/UObjectIterator.h"

namespace
{
    struct FMappingTrial
    {
        TWeakObjectPtr<UEnhancedInputLocalPlayerSubsystem> Owner;
        TStrongObjectPtr<const UInputMappingContext> Context;
        int32 Priority=0;
        bool Removed=false;
    };
    TArray<FMappingTrial> MappingTrials;

    // "extra" adds an unrelated action, "shadow" a second action with IA_Move's name. "drop" removes the
    // contexts which map IA_Move and "drop_look" those which map IA_MouseLook. "restore" undoes all of them
    // for this player.
    bool MappingTrial(APlayerController* PC,const FString& Change)
    {
        auto* Local=PC ? PC->GetLocalPlayer() : nullptr;
        auto* Subsystem=Local ? Local->GetSubsystem<UEnhancedInputLocalPlayerSubsystem>() : nullptr;
        if(!Subsystem) return false;
        if(Change==TEXT("restore"))
        {
            for(int32 I=MappingTrials.Num()-1;I>=0;--I)
            {
                if(MappingTrials[I].Owner.Get()!=Subsystem) continue;
                if(MappingTrials[I].Removed)
                    Subsystem->AddMappingContext(MappingTrials[I].Context.Get(),MappingTrials[I].Priority);
                else Subsystem->RemoveMappingContext(MappingTrials[I].Context.Get());
                MappingTrials.RemoveAt(I);
            }
            return true;
        }
        if(Change==TEXT("drop") || Change==TEXT("drop_look"))
        {
            const FString Wanted=Change==TEXT("drop") ? TEXT("IA_Move") : TEXT("IA_MouseLook");
            bool Found=false;
            for(TObjectIterator<UInputMappingContext> It;It;++It)
            {
                int32 Priority=0;
                if(!Subsystem->HasMappingContext(*It,Priority) || !It->GetMappings().ContainsByPredicate(
                    [&Wanted](const FEnhancedActionKeyMapping& M){ return M.Action && M.Action->GetName()==Wanted; }))
                    continue;
                MappingTrials.Add({Subsystem,TStrongObjectPtr<const UInputMappingContext>(*It),Priority,true});
                Subsystem->RemoveMappingContext(*It);
                Found=true;
            }
            return Found;
        }
        const bool Shadow=Change==TEXT("shadow");
        if(!Shadow && Change!=TEXT("extra")) return false;
        auto* Context=NewObject<UInputMappingContext>(GetTransientPackage());
        // The same name under another outer is what makes IA_Move ambiguous.
        auto* Outer=NewObject<UInputMappingContext>(GetTransientPackage());
        auto* Action=NewObject<UInputAction>(Outer,Shadow ? FName(TEXT("IA_Move")) :
            MakeUniqueObjectName(Outer,UInputAction::StaticClass(),TEXT("IA_Extra")));
        Context->MapKey(Action,EKeys::J);
        MappingTrials.Add({Subsystem,TStrongObjectPtr<const UInputMappingContext>(Context),1,false});
        Subsystem->AddMappingContext(Context,1);
        return true;
    }
}
