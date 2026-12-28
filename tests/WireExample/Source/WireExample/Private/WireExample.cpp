// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnWireAdapter.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Components/MeshComponent.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "Modules/ModuleManager.h"

using namespace PawnWire;

// A disposable fixture treats each anchor spawn as a turn with two order attempts.
class FWireExample final : public IModuleInterface
{
    TArray<uint64> Tokens;
    FRegistrations Reports;
    static UMeshComponent* Panel(UWorld& W)
    {
        UMeshComponent* Found=nullptr;
        for (TActorIterator<AActor> It(&W); It; ++It)
        {
            auto* M=Cast<UMeshComponent>(It->GetRootComponent());
            if (!M || M->GetFName()!=TEXT("WireGesturePanel")) continue;
            if (Found) return nullptr;
            Found=M;
        }
        return Found;
    }
public:
    void StartupModule() override
    {
        FCapability Decision;
        Decision.Name=TEXT("board.order");
        Decision.Kind=TEXT("event");
        Decision.Meaning=TEXT("Synthetic order decisions, attempt scoped to piece");
        Decision.Fields=TEXT("piece:string,attempt:number,result:string");
        Decision.Subscribe=[](UWorld& W,FPublish Send)->FDetach {
            auto Handle=W.AddOnActorSpawnedHandler(FOnActorSpawned::FDelegate::CreateLambda([Send](AActor* A){
                if (A->GetClass()->GetName()!=TEXT("PawnWireTestAnchor")) return;
                for (int Attempt=1;Attempt<=2;++Attempt)
                {
                    auto D=MakeShared<FJsonObject>();
                    D->SetStringField(TEXT("piece"),A->GetName());
                    D->SetNumberField(TEXT("attempt"),Attempt);
                    D->SetStringField(TEXT("result"),Attempt==1?TEXT("occupied"):TEXT("accepted"));
                    Send(D);
                }
            }));
            return [Weak=TWeakObjectPtr<UWorld>(&W),Handle]{
                if (Weak.IsValid()) Weak->RemoveOnActorSpawnedHandler(Handle);
            };
        };
        Tokens.Add(RegisterCapability(MoveTemp(Decision)));
        FCapability Preview;
        Preview.Name=TEXT("board.preview");
        Preview.Kind=TEXT("fact");
        Preview.Meaning=TEXT("Even cells of this fixture are free");
        Preview.Args=TEXT("cell:number");
        Preview.Fields=TEXT("free:bool");
        Preview.Query=[](UWorld&,const FFields& Args){
            auto Result=MakeShared<FJsonObject>();
            Result->SetBoolField(TEXT("free"),FMath::Fmod(Args->GetNumberField(TEXT("cell")),2.0)==0);
            return Result;
        };
        Tokens.Add(RegisterCapability(MoveTemp(Preview)));
        FCapability Selection;
        Selection.Name=TEXT("board.panel");
        Selection.Kind=TEXT("fact");
        Selection.Meaning=TEXT("Unique gesture fixture panel in this disposable world");
        Selection.Fields=TEXT("present:bool");
        Selection.Query=[](UWorld& W,const FFields&){
            auto Data=MakeShared<FJsonObject>();
            Data->SetBoolField(TEXT("present"),Panel(W)!=nullptr);
            return Data;
        };
        Selection.ResolveSubject=[](UWorld& W,const FJsonObject& Sample){
            FSubject Result;
            if (Sample.GetBoolField(TEXT("present"))) Result.Mesh=Panel(W);
            return Result;
        };
        Tokens.Add(RegisterCapability(MoveTemp(Selection)));
        // Actor reports: read-only, a few bounded values, null for an actor they do not apply to.
        Reports.AddReport(TEXT("board.walker"),[](const AActor& A)->FFields {
            const auto* C=Cast<ACharacter>(&A);
            if (!C || !C->GetCharacterMovement()) return {};
            auto Data=MakeShared<FJsonObject>();
            Data->SetBoolField(TEXT("crouched"),C->IsCrouched());
            Data->SetNumberField(TEXT("jump_max"),C->JumpMaxCount);
            Data->SetNumberField(TEXT("max_walk_speed"),C->GetCharacterMovement()->MaxWalkSpeed);
            return Data;
        },TEXT("Character"));
        // No actor class: any actor whose root is a mesh.
        Reports.AddReport(TEXT("board.prop"),[](const AActor& A)->FFields {
            const auto* M=Cast<UMeshComponent>(A.GetRootComponent());
            if (!M) return {};
            auto Data=MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("root"),M->GetName().Left(64));
            Data->SetNumberField(TEXT("materials"),M->GetNumMaterials());
            Data->SetBoolField(TEXT("visible"),M->IsVisible());
            return Data;
        });
    }
    void ShutdownModule() override
    {
        Reports.Reset();
        for (auto Token:Tokens) UnregisterCapability(Token);
    }
};
IMPLEMENT_MODULE(FWireExample,WireExample)
