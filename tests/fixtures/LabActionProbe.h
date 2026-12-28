// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Staged only in the disposable editor host's runtime example module.
#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "Components/SceneComponent.h"
#include "Engine/World.h"
#include "TimerManager.h"
#include "Blueprint/BlueprintExceptionInfo.h"
#include "UObject/Stack.h"
#include "LabActionProbe.generated.h"

UCLASS(Blueprintable)
class ALabActionProbe : public AActor
{
    GENERATED_BODY()
public:
    ALabActionProbe() { SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Root"))); }

    UPROPERTY(BlueprintReadOnly,Category="Probe") int32 NativeCalls=0;
    UPROPERTY(BlueprintReadOnly,Category="Probe") int32 EventCalls=0;
    UPROPERTY(BlueprintReadOnly,Category="Probe") int32 DelayedCalls=0;
    UPROPERTY(BlueprintReadWrite,Category="Probe") int32 Charge=4;

    UFUNCTION(BlueprintImplementableEvent,Category="Probe") void PawnWireLab_Event();
    UFUNCTION(BlueprintCallable,Category="Probe") void CountEvent() { ++EventCalls; }
    UFUNCTION() void PawnWireLab_Add(int32 Amount,bool Enabled,float Scale)
    {
        if (Enabled && Scale==1.5f) { ++NativeCalls; Charge+=Amount; }
    }
    UFUNCTION() void PawnWireLab_Later()
    {
        FTimerHandle Timer;
        GetWorldTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(this,[this]{ ++DelayedCalls; }),.2f,false);
    }
    UFUNCTION() void PawnWireLab_Noop() {}
    UFUNCTION() void PawnWireLab_Destroy() { Destroy(); }
    UFUNCTION() void PawnWireLab_Replace()
    {
        FActorSpawnParameters Params;
        Params.ObjectFlags|=RF_Transient;
        GetWorld()->SpawnActor<AActor>(GetClass(),GetActorTransform(),Params);
        Destroy();
    }
    UFUNCTION() void PawnWireLab_Error()
    {
        FFrame Stack(this,FindFunctionChecked(TEXT("PawnWireLab_Error")),nullptr);
        FBlueprintCoreDelegates::ThrowScriptException(this,Stack,FBlueprintExceptionInfo(
            EBlueprintExceptionType::NonFatalError,FText::FromString(TEXT("Expected action fault"))));
    }

    UFUNCTION(Exec) void PawnWireLab_Console() { ++NativeCalls; }
    UFUNCTION() static void PawnWireLab_Static() {}
    UFUNCTION() int32 PawnWireLab_Return() { return ++NativeCalls; }
    UFUNCTION() void PawnWireLab_Ref(UPARAM(ref) int32& Amount) { ++NativeCalls; }
    UFUNCTION() void PawnWireLab_Out(int32& Amount) { Amount=++NativeCalls; }
    UFUNCTION() void PawnWireLab_Text(FString Message) { ++NativeCalls; }
    UFUNCTION(meta=(WorldContext="Context")) void PawnWireLab_Context(UObject* Context) { ++NativeCalls; }
    UFUNCTION() void PawnWireLab_Nine(int32 A,int32 B,int32 C,int32 D,int32 E,int32 F,int32 G,int32 H,int32 I) { ++NativeCalls; }
    UFUNCTION() void PawnWireLab_Eight(int32 A,int32 B,int32 C,int32 D,int32 E,int32 F,int32 G,int32 H)
    {
        if (A==1 && B==2 && C==3 && D==4 && E==5 && F==6 && G==7 && H==8) ++NativeCalls;
    }
private:
    UFUNCTION() void PawnWireLab_Closed() { ++NativeCalls; }
};
