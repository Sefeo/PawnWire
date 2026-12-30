// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// A very small workshop game: pick a tool, select an object, use the tool on it.
#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "Subsystems/WorldSubsystem.h"
#include "Workshop.generated.h"

// Tools, resources and kinds of object are rows of data. Effect names the decision that a use reports.
struct FWorkshopTool { FName Name, Resource, Effect; double Cost=0, Damage=0; };
struct FWorkshopResource
{
    FName Name;
    double Amount=0, Max=0;
    const TCHAR* State() const { return Amount<=0 ? TEXT("empty") : Amount<Max/4 ? TEXT("low") : TEXT("ok"); }
};
struct FWorkshopKind { FName Name; double Health=0, Speed=0; };
struct FWorkshopObject
{
    FString Id;
    FName Kind;
    double Health=0, MaxHealth=0, Speed=0;
    FVector Home=FVector::ZeroVector, Velocity=FVector::ZeroVector;
    TWeakObjectPtr<AActor> Actor;
    const TCHAR* State() const { return Health<MaxHealth ? TEXT("damaged") : TEXT("ok"); }
};
struct FWorkshopDecision { FName Kind, Tool; FString Target, Reason; double Amount=0; };
DECLARE_MULTICAST_DELEGATE_OneParam(FWorkshopDecided,const FWorkshopDecision&);

// Everything the game knows, in plain C++ that neither Blueprint nor a property path can see.
UCLASS()
class WORKSHOP_API AWorkshop : public AActor
{
    GENERATED_BODY()
public:
    AWorkshop();
    virtual void BeginPlay() override;
    virtual void Tick(float Seconds) override;

    const TArray<FWorkshopResource>& GetResources() const { return Resources; }
    const TArray<FWorkshopObject>& GetObjects() const { return Objects; }
    const FWorkshopObject* Nearest(const FString& Kind,double& Distance) const;
    const FString& GetSelected() const { return Selected; }
    const FString& GetHovered() const { return Hovered; }
    FName GetTool() const { return Tools[Active].Name; }
    int32 GetUses() const { return Uses; }
    const TCHAR* GetPhase() const;                // "ready", or "empty" when the tool lacks its resource.
    TArray<FString> Report() const;               // One line of text for each tool, resource and object.
    FWorkshopDecided OnDecision;
    // Temporary crates participate in selection and damage like built objects.
    // The caller owns their lifetime and may withdraw an already broken crate.
    bool AttachCrate(AActor& Crate,FGuid Token);
    bool DetachCrate(AActor* Crate,FGuid Token);

private:
    void Bind(const FKey& Key,TFunction<void()> Do);
    void Use();
    void HoverNext();
    void Build();                                 // One more object of the hovered kind.
    void Spawn(const FWorkshopKind& Kind);
    void Remove(const FString& Id);
    void Decide(FName Kind,FName Tool,const FString& Target,const FString& Reason,double Amount);
    FWorkshopResource* Stock(FName Name);
    FWorkshopObject* Object(const FString& Id);

    TArray<FWorkshopTool> Tools;
    TArray<FWorkshopResource> Resources;
    TArray<FWorkshopKind> Kinds;
    TArray<FWorkshopObject> Objects;
    FString Selected, Hovered;
    FVector Origin=FVector::ZeroVector;
    int32 Active=0, Uses=0, Made=0;
};

// Puts one workshop into each game world.
UCLASS()
class UWorkshopSpawner : public UWorldSubsystem
{
    GENERATED_BODY()
    virtual void OnWorldBeginPlay(UWorld& InWorld) override;
    virtual bool DoesSupportWorldType(const EWorldType::Type Type) const override;
};
