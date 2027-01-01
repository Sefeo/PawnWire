// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "InputSchedule.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/GameViewportClient.h"
#include "Engine/LocalPlayer.h"
#include "GameFramework/PlayerInput.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "KeyState.h"
#include "UnrealClient.h"

namespace PawnWire
{
struct FGameplayInputs
{
    FInputSchedule Schedule;
    struct FControl
    {
        FKey Key;
        bool Axis=false, Owned=false, External=false;
        int32 Sent=0, Seen=0, Releases=0, Ups=0;
        float Value=0;
    };
    TArray<FControl> Controls;
    TWeakObjectPtr<UGameViewportClient> View;
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<APawn> Body;
    TWeakObjectPtr<ULocalPlayer> Local;
    TWeakObjectPtr<APlayerController> Player;
    TWeakObjectPtr<UPlayerInput> Owner;
    FViewport* Port=nullptr;
    FInputDeviceId Device=INPUTDEVICEID_NONE;
    int32 Controller=INDEX_NONE, Offset=0;
    int64 LastTick=-1, PressTick=-1, ReleaseTick=-1;
    // Game time of both ends, so that a client can tell the rate at which the ticks ran.
    double PressSim=0, ReleaseSim=0;
    FDelegateHandle PawnChange;
    FKey Expected;
    bool Received=false, Down=false;
    float Amount=0;
    FString Failure, StopReason;
    bool Dispatching=false, Closing=false, Evaluated=false, Draining=false;

    double SimSeconds() const { return World.IsValid() ? World->GetTimeSeconds() : 0; }

    bool AwaitingEvaluation() const
    {
        if (!ReleaseRoute() || Draining) return false;
        for (const auto& C:Controls)
            if (C.Axis && C.Owned && !C.External)
                if (const auto* State=Owner->GetKeyState(C.Key); State && State->SampleCountAccumulator) return true;
        return false;
    }

    bool RequestStop(const FString& Reason)
    {
        if (Closing) return true;
        if (StopReason.IsEmpty()) StopReason=Reason;
        return Dispatching || (Reason!=TEXT("world_ended") && Reason!=TEXT("shutdown") && AwaitingEvaluation());
    }

    // A controller can retain pressed keys across possession. Only allow
    // neutral events in the gap before a replacement is attached.
    bool ReleaseRoute() const
    {
        auto* PC=Player.Get();
        auto* V=View.Get();
        auto* W=PC ? PC->GetWorld() : nullptr;
        return GEngine && W && World.Get()==W && !W->bIsTearingDown && W->GetNetMode()==NM_Standalone &&
            W->GetGameInstance() && W->GetGameInstance()->GetNumLocalPlayers()==1 &&
            V && Port && V->Viewport==Port && W->GetGameViewport()==V &&
#if WITH_EDITOR
            (!Port->IsPlayInEditorViewport() || !GEngine->GetNextPIEViewport(V)) &&
#endif
            (!PC->GetPawn() || PC->GetPawn()==Body.Get()) && Owner.IsValid() && PC->PlayerInput==Owner.Get() &&
            Local.IsValid() && Local->PlayerController==PC && PC->GetLocalPlayer()==Local.Get() &&
            Device.IsValid() && Local->GetControllerId()==Controller &&
            IPlatformInputDeviceMapper::Get().GetPrimaryInputDeviceForUser(Local->GetPlatformUserId())==Device &&
            GEngine->GetLocalPlayerFromInputDevice(V,Device)==Local.Get();
    }

    bool Valid() const
    {
        return ReleaseRoute() && Body.IsValid() && Player->GetPawn()==Body.Get();
    }

    // The next step holds a control. A case checks its start before the first one.
    bool WillPress() const
    {
        return Schedule.Intervals.ContainsByPredicate([this](const auto& I){ return I.First<=Offset && Offset<I.End; });
    }

    bool Busy(FKey Key) const
    {
        const auto* State=Owner->GetKeyState(Key);
        return State && (State->bDown || State->RawValue.X!=0 || State->RawValueAccumulator.X!=0 ||
            State->SampleCountAccumulator || State->EventAccumulator[IE_Pressed].Num());
    }

    FString Prepare(const FObject& Q,APlayerController* PC,UGameViewportClient* V)
    {
        if (auto Why=Schedule.Compile(Q); !Why.IsEmpty()) return Why;
        World=PC->GetWorld();
        Player=PC;
        Local=PC->GetLocalPlayer();
        Body=PC->GetPawn();
        Owner=PC->PlayerInput;
        View=V;
        Port=V->Viewport;
        if (!Local.IsValid()) return TEXT("input_route_unavailable");
        Device=IPlatformInputDeviceMapper::Get().GetPrimaryInputDeviceForUser(Local->GetPlatformUserId());
        Controller=Local->GetControllerId();
        if (!Valid()) return TEXT("input_route_unavailable");
        for (const auto& I:Schedule.Intervals)
        {
            if (Busy(I.Key)) return TEXT("input_already_held");
            if (!Controls.ContainsByPredicate([&](const FControl& C){return C.Key==I.Key;}))
                Controls.Add(FControl{I.Key,I.Axis});
        }
        return {};
    }

    void Observe(FViewport* Source,int32 Id,FKey Key,EInputEvent Phase,float Value,int64 Tick)
    {
        if (Expected.IsValid() && Key==Expected && Tick==LastTick && Source==Port && Id==Controller && !Received &&
            (Key.IsAnalog() ? Phase==IE_Axis && Value==Amount : Phase==(Down?IE_Pressed:IE_Released)))
        {
            Received=true;
            return;
        }
        for (auto& C:Controls) if (C.Key==Key)
        {
            C.External=true;
            Failure=TEXT("input_conflict");
        }
    }

    void Send(FControl& C,bool Active,float Value,float Delta)
    {
        if (C.External || !(Active ? Valid() : ReleaseRoute())) { Failure=TEXT("input_route_lost"); return; }
        TGuardValue<bool> Guard(Dispatching,true);
        Evaluated=false;
        C.Owned=Active;
        C.Value=Value;
        Expected=C.Key;
        Down=Active;
        Amount=Value;
        Received=false;
        if (Active)
        {
            ++C.Sent;
            if (PressTick<0) { PressTick=LastTick; PressSim=SimSeconds(); }
        }
        else
        {
            ++C.Releases;
            ReleaseTick=LastTick;
            ReleaseSim=SimSeconds();
        }
        if (C.Axis)
        {
            View->InputAxis(FInputKeyEventArgs(Port,Device,C.Key,Value,Delta,1,FPlatformTime::Cycles64()));
            const auto* State=ReleaseRoute() ? Owner->GetKeyState(C.Key) : nullptr;
            if (!State || State->SampleCountAccumulator!=1 || State->RawValueAccumulator.X!=Value)
                Failure=Active?TEXT("input_not_applied"):TEXT("release_unconfirmed");
        }
        else
        {
#if WITH_EDITOR
            // Prevent a gameplay chord from running an editor shortcut.
            auto Editor=View->OnGameViewportInputKey();
            View->OnGameViewportInputKey().Unbind();
#endif
            View->InputKey(FInputKeyEventArgs(Port,Device,C.Key,Active?IE_Pressed:IE_Released,Value,false,FPlatformTime::Cycles64()));
#if WITH_EDITOR
            if (View.IsValid() && !View->OnGameViewportInputKey().IsBound()) View->OnGameViewportInputKey()=Editor;
#endif
        }
        Expected=FKey();
        if (!Received) Failure=Active?TEXT("input_unobserved"):TEXT("release_unobserved");
        else if (Active) ++C.Seen;
        else ++C.Ups;
    }

    FString Step(int64 Tick,float Delta,TFunctionRef<void()> Dispatch)
    {
        if (!Valid()) return TEXT("input_route_lost");
        if (!Failure.IsEmpty()) return Failure;
        if (Offset<=Schedule.Length) LastTick=Tick;
        for (const auto& C:Controls) if (!C.Owned && Busy(C.Key)) return TEXT("input_already_held");
        // Release, press, sample. Adjacent axis intervals replace each other without a zero.
        for (int32 Pass=0; Pass<3; ++Pass)
            for (auto& C:Controls)
            {
                const auto* Active=Schedule.Intervals.FindByPredicate([&](const auto& I){
                    return I.Key==C.Key && I.First<=Offset && Offset<I.End;
                });
                if (Pass==0 && C.Owned && (!Active || (!C.Axis && Active->First==Offset)))
                    Send(C,false,0,Delta);
                if (Active && ((Pass==1 && !C.Axis && !C.Owned) || (Pass==2 && C.Axis)))
                {
                    Dispatch();
                    Send(C,true,Active->Value,Delta);
                }
                if (!StopReason.IsEmpty()) return StopReason;
                if (!Failure.IsEmpty()) return Failure;
            }
        ++Offset;
        return {};
    }

    void Drain(int64 Tick,float Delta)
    {
        Draining=true;
        LastTick=Tick;
        for (auto& C:Controls)
            if (C.Owned && !C.External && ReleaseRoute()) Send(C,false,0,Delta);
    }

    FString After()
    {
        if (!Valid()) return TEXT("input_route_lost");
        if (!Failure.IsEmpty()) return Failure;
        for (const auto& C:Controls)
        {
            if (const auto* State=Owner->GetKeyState(C.Key); State && State->SampleCountAccumulator)
                return TEXT("input_not_processed");
            if (C.Axis ? Owner->GetRawKeyValue(C.Key)!=C.Value : Player->IsInputKeyDown(C.Key)!=C.Owned)
                return C.Owned?TEXT("input_not_applied"):TEXT("release_unconfirmed");
        }
        Evaluated=true;
        return Offset>Schedule.Length+1 ? TEXT("delivered") : FString();
    }

    void ReleaseOwned(int64 Tick)
    {
        for (auto& C:Controls)
        {
            if (!C.Owned || C.External || !ReleaseRoute()) continue;
            const auto* State=Owner->GetKeyState(C.Key);
            if (C.Axis && State && State->SampleCountAccumulator) continue;
            LastTick=Tick;
            Send(C,false,0,Player->GetWorld()->GetDeltaSeconds());
        }
    }

    void Close(const FObject& Receipt,int64 Tick)
    {
        Closing=true;
        FValues Rows;
        if (Player.IsValid()) Player->GetOnNewPawnNotifier().Remove(PawnChange);
        ReleaseOwned(Tick);
        // Sending synchronously resets Evaluated. A callback alone cannot prove cleanup.
        bool Confirmed=Valid() && (Evaluated || LastTick<0);
        for (const auto& C:Controls)
        {
            Confirmed &= !C.Owned && !C.External && C.Ups==C.Releases;
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("key"),C.Key.ToString());
            Row->SetNumberField(TEXT("sent"),C.Sent);
            Row->SetNumberField(TEXT("observed"),C.Seen);
            Row->SetNumberField(TEXT("release_attempts"),C.Releases);
            Row->SetNumberField(TEXT("releases_observed"),C.Ups);
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        Receipt->SetArrayField(TEXT("controls"),Rows);
        Receipt->SetNumberField(TEXT("last_input_tick"),LastTick);
        if (PressTick>=0)
        {
            Receipt->SetNumberField(TEXT("press_tick"),PressTick);
            Receipt->SetNumberField(TEXT("press_sim_s"),PressSim);
        }
        if (ReleaseTick>=0)
        {
            Receipt->SetNumberField(TEXT("release_tick"),ReleaseTick);
            Receipt->SetNumberField(TEXT("release_sim_s"),ReleaseSim);
        }
        Receipt->SetBoolField(TEXT("cleanup"),Confirmed && Failure.IsEmpty());
        Closing=false;
    }
};
}
