// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireObservation.h"
#include "Engine/GameViewportClient.h"
#include "Engine/Console.h"
#include "Framework/Application/SlateApplication.h"
#include "Components/PrimitiveComponent.h"

void UPawnWireListener::Hit(AActor* Self,AActor* Other,FVector,const FHitResult& Info)
{
    if (IsInGameThread() && Forward) Forward(Self,Other,Info);
}
void UPawnWireListener::MotionOverlap(AActor* Self,AActor* Other)
{
    if (MotionEvent) MotionEvent(Self,Other,TEXT("overlap"),nullptr);
}
void UPawnWireListener::MotionBounce(const FHitResult& Impact,const FVector&)
{
    if (MotionEvent) MotionEvent(nullptr,Impact.GetActor(),TEXT("bounce"),&Impact);
}
void UPawnWireListener::MotionStop(const FHitResult& Impact)
{
    if (MotionEvent) MotionEvent(nullptr,Impact.GetActor(),TEXT("projectile_stop"),&Impact);
}


namespace PawnWire
{
bool PrivateInput(UWorld* World)
{
    if (FSlateApplication::IsInitialized() && !FSlateApplication::Get().IsActive() && !FApp::IsUnattended()) return true;
    return PrivateField(World);
}

bool PrivateField(UWorld* World)
{
    auto* View = World != nullptr ? World->GetGameViewport() : nullptr;
    if (View && View->ViewportConsole && View->ViewportConsole->ConsoleActive()) return true;
    if (!FSlateApplication::IsInitialized()) return false;
    auto& Slate = FSlateApplication::Get();
    auto Focus = Slate.GetKeyboardFocusedWidget();
    if (!Focus) return false;
    const FName Type = Focus->GetType();
    return Type == TEXT("SEditableText") || Type == TEXT("SMultiLineEditableText") ||
        Type == TEXT("SEditableTextBox") || Type == TEXT("SMultiLineEditableTextBox");
}

void FActorHooks::Start(UWorld* W)
{
    if (World.Get()==W) return;
    check(!World.IsValid());
    World=W;
    Listener.Reset(NewObject<UPawnWireListener>());
    Listener->Forward=[this](AActor* A,AActor* B,const FHitResult& H)
    {
        for (auto* C:{&History,&Motion,&Manual})
            if (C->Hit && C->Interests.Contains(A)) C->Hit(A,B,H);
    };
    Added=W->AddOnActorSpawnedHandler(FOnActorSpawned::FDelegate::CreateLambda([this](AActor* A){
        if (Motion.Spawn) Motion.Spawn(A);
        if (History.Spawn) History.Spawn(A);
        if (Manual.Spawn) Manual.Spawn(A);
    }));
    Removed=W->AddOnActorDestroyedHandler(FOnActorDestroyed::FDelegate::CreateLambda([this](AActor* A){
        if (Motion.Destroy) Motion.Destroy(A);
        if (History.Destroy) History.Destroy(A);
        if (Manual.Destroy) Manual.Destroy(A);
        Watch(Manual,A,false);
        Watch(Motion,A,false);
        Watch(History,A,false);
    }));
}

void FActorHooks::Watch(FConsumer& C,AActor* A,bool Enable)
{
    if (Enable)
    {
        C.Interests.Add(A);
        A->OnActorHit.AddUniqueDynamic(Listener.Get(), &UPawnWireListener::Hit);
    }
    else if (C.Interests.Remove(A) && !History.Interests.Contains(A) && !Motion.Interests.Contains(A) && !Manual.Interests.Contains(A))
        A->OnActorHit.RemoveAll(Listener.Get());
}

void FActorHooks::Stop(FConsumer& C)
{
    if (UObjectInitialized() && IsValid(Listener.Get()))
        for (auto A:C.Interests.Array()) if (A.IsValid()) Watch(C,A.Get(),false);
    C={};
    if (History.Spawn || Motion.Spawn || Manual.Spawn) return;
    if (UObjectInitialized() && IsValid(Listener.Get())) Listener->Forward=nullptr;
    if (UObjectInitialized() && World.IsValid())
    {
        World->RemoveOnActorSpawnedHandler(Added);
        World->RemoveOnActorDestroyedHandler(Removed);
    }
    Listener.Reset();
    World.Reset();
}

FData Identity(const UObject* O)
{
    auto D = MakeShared<FJsonObject>();
    D->SetStringField(TEXT("object"), O->GetName().Left(128));
    D->SetStringField(TEXT("class"), O->GetClass()->GetName().Left(128));
    D->SetStringField(TEXT("asset"), O->GetClass()->GetPathName().Left(256));
    D->SetNumberField(TEXT("uid"), O->GetUniqueID());
    D->SetNumberField(TEXT("lifetime"),GetTypeHash(FWeakObjectPtr(O)));
    D->SetBoolField(TEXT("package_dirty"), O->GetOutermost()->IsDirty());
    D->SetBoolField(TEXT("class_dirty"), O->GetClass()->GetOutermost()->IsDirty());
    return D;
}

FData InspectObject(UObject* O)
{
    auto D = Identity(O);
    auto* C = Cast<UPrimitiveComponent>(O);
    if (C)
    {
        if (C->GetOwner()) D->SetStringField(TEXT("owner"), C->GetOwner()->GetName().Left(128));
        D->SetNumberField(TEXT("collisionEnabled"), int32(C->GetCollisionEnabled()));
        D->SetStringField(TEXT("Pawn"), UEnum::GetValueAsString(C->GetCollisionResponseToChannel(ECC_Pawn)));
        D->SetBoolField(TEXT("visible"), C->IsVisible());
        FSample::Vector(D,TEXT("pos"), C->GetComponentLocation());
    }
    if (auto* A = Cast<AActor>(O))
    {
        FSample::Vector(D,TEXT("pos"), A->GetActorLocation());
        D->SetBoolField(TEXT("hidden"), A->IsHidden());
        D->SetBoolField(TEXT("collision"), A->GetActorEnableCollision());
    }
    // Exact scalar allowlist. Re-resolve only on incidents, never cache raw
    // FProperty pointers across Blueprint class reinstancing.
    for (FName Key : {FName("bOpen"), FName("bIsOpen"), FName("bLocked"), FName("bIsLocked"), FName("bEnabled")})
    {
        if (auto* B = FindFProperty<FBoolProperty>(O->GetClass(), Key))
            D->SetBoolField(Key.ToString(), B->GetPropertyValue_InContainer(O));
    }
    for (FName Key : {FName("Health"), FName("OpenAmount"), FName("Progress")})
    {
        auto* N = FindFProperty<FNumericProperty>(O->GetClass(), Key);
        if (!N || N->ArrayDim != 1) continue;
        const void* Address = N->ContainerPtrToValuePtr<void>(O);
        const double V = N->IsFloatingPoint() ? N->GetFloatingPointPropertyValue(Address)
                                             : double(N->GetSignedIntPropertyValue(Address));
        if (FMath::IsFinite(V)) D->SetNumberField(Key.ToString(),V);
    }
    return D;
}

}
