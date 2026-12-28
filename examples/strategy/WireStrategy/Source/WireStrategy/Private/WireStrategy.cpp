// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnWireAdapter.h"
#include "EngineUtils.h"
#include "GameFramework/Character.h"
#include "GameFramework/PlayerController.h"
#include "Modules/ModuleManager.h"
#include "UObject/UnrealType.h"

using namespace PawnWire;

// The HUD and a state path count the selected units. Neither can say which ones, or whether the player sees them.
// The selection is the player controller's own Blueprint array, read in place and never copied into a second list.
class FWireStrategy final : public IModuleInterface
{
    FRegistrations Registered;
    static constexpr int32 Listed=8;    // A report holds at most eight rows of a list.

    struct FUnit { AActor* Actor; bool Selected, InView; };

    static TArray<FUnit> Units(const UWorld& World)
    {
        TArray<FUnit> Found;
        const auto* Player=World.GetFirstPlayerController();
        const auto* List=Player ? FindFProperty<FArrayProperty>(Player->GetClass(),TEXT("Controlled Units")) : nullptr;
        const auto* Item=List ? CastField<FObjectProperty>(List->Inner) : nullptr;
        if (!Item) return Found;
        FScriptArrayHelper Rows(List,List->ContainerPtrToValuePtr<void>(Player));
        TSet<const UObject*> Chosen;
        for (int32 I=0; I<Rows.Num(); ++I) Chosen.Add(Item->GetObjectPropertyValue(Rows.GetRawPtr(I)));
        int32 Width=0, Height=0;
        Player->GetViewportSize(Width,Height);
        for (TActorIterator<ACharacter> It(&World); It; ++It)
        {
            if (!It->GetClass()->GetName().StartsWith(TEXT("BP_StrategyUnit"))) continue;
            FVector2D At;
            const bool InView=Player->ProjectWorldLocationToScreen(It->GetActorLocation(),At) &&
                At.X>=0 && At.Y>=0 && At.X<Width && At.Y<Height;
            Found.Add({*It,Chosen.Contains(*It),InView});
        }
        Found.Sort([](const FUnit& A,const FUnit& B){ return A.Actor->GetName()<B.Actor->GetName(); });
        return Found;
    }

public:
    void StartupModule() override
    {
        FCapability Selection;
        Selection.Name=TEXT("strategy.selection");
        Selection.Kind=TEXT("fact");
        Selection.Meaning=TEXT("The player's selected units. unit: the first by name, also the live subject. count: all "
            "selected. in_view: units whose centre is inside the player's view, walls ignored. in_view_selected: "
            "how many of those are selected.");
        Selection.Fields=TEXT("unit:string,count:number,in_view:number,in_view_selected:number");
        Selection.Query=[](UWorld& World,const FFields&)->FFields {
            const auto All=Units(World);
            if (All.IsEmpty()) return {};    // Not the strategy level: the fact is unavailable, not zero.
            FString First;
            int32 Count=0, InView=0, Both=0;
            for (const auto& Unit:All)
            {
                if (Unit.Selected && !Count++) First=Unit.Actor->GetName();
                InView+=Unit.InView;
                Both+=Unit.InView && Unit.Selected;
            }
            auto Data=MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("unit"),First);
            Data->SetNumberField(TEXT("count"),Count);
            Data->SetNumberField(TEXT("in_view"),InView);
            Data->SetNumberField(TEXT("in_view_selected"),Both);
            return Data;
        };
        Selection.ResolveSubject=[](UWorld& World,const FJsonObject& Sample) {
            FSubject Subject;
            for (const auto& Unit:Units(World)) if (Unit.Selected) { Subject.Actor=Unit.Actor; break; }
            return Subject;
        };
        Registered.Add(MoveTemp(Selection));

        // The whole list in one reply, asked of any unit: inspect HANDLE --report strategy.units
        Registered.AddReport(TEXT("strategy.units"),[](const AActor& Actor)->FFields {
            if (!Actor.GetClass()->GetName().StartsWith(TEXT("BP_StrategyUnit"))) return {};
            const auto All=Units(*Actor.GetWorld());
            TArray<TSharedPtr<FJsonValue>> Rows;
            for (int32 I=0; I<FMath::Min(All.Num(),Listed); ++I)
            {
                auto Row=MakeShared<FJsonObject>();
                Row->SetStringField(TEXT("unit"),All[I].Actor->GetName());
                Row->SetBoolField(TEXT("selected"),All[I].Selected);
                Row->SetBoolField(TEXT("in_view"),All[I].InView);
                Rows.Add(MakeShared<FJsonValueObject>(Row));
            }
            auto Data=MakeShared<FJsonObject>();
            Data->SetNumberField(TEXT("total"),All.Num());
            Data->SetArrayField(TEXT("units"),Rows);
            return Data;
        },TEXT("BP_StrategyUnit"));
    }
    void ShutdownModule() override { Registered.Reset(); }
};
IMPLEMENT_MODULE(FWireStrategy,WireStrategy)
