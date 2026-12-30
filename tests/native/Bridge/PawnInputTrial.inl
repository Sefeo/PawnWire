// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Independent viewport probe for unattended single-player hosts only.
#include "UObject/StructOnScope.h"
#include "InputModifiers.h"
namespace
{
struct FPawnInputTrial
{
    TWeakObjectPtr<APlayerController> Player;
    TWeakObjectPtr<APawn> Body;
    TWeakObjectPtr<UGameViewportClient> Route;
    FDelegateHandle Before,After,Axis,Block,KeyCallback;
    FOverrideInputKeyHandler PriorKey;
    FInputDeviceId Device=INPUTDEVICEID_NONE;
    TWeakObjectPtr<UPlayerInput> InputOwner;
    int32 Controller=INDEX_NONE;
    bool WrongRoute=false;
    bool OwnsRoute(APlayerController* PC,UGameViewportClient* V) const
    {
        return V && V->Viewport && GEngine && PC && PC->GetLocalPlayer() && Device.IsValid() &&
            PC->GetWorld()->GetGameViewport()==V && PC->GetWorld()->GetNetMode()==NM_Standalone &&
            PC->GetWorld()->GetGameInstance()->GetNumLocalPlayers()==1 &&
            GEngine->GetLocalPlayerFromInputDevice(V,Device)==PC->GetLocalPlayer() &&
            PC->GetLocalPlayer()->PlayerController==PC && PC->GetLocalPlayer()->GetControllerId()==Controller &&
            InputOwner.IsValid() && PC->PlayerInput==InputOwner.Get();
    }
    int32 Step=0, End=0, Seen=0, Consumed=0;
    float Look=0, Torque=0, PeakDrive=0, PeakThrottle=0;
    bool Monitor=false, Loaded=false;
    TWeakObjectPtr<UActorComponent> Car;
    FString Result=TEXT("running");
    bool Cancel=false, Fault=false, Button=false, Left=false, Right=false;

    bool Wheels(UActorComponent* Part,FString& Values)
    {
        int32 Count=0;
        Part->ProcessEvent(Part->FindFunctionChecked(TEXT("GetNumWheels")),&Count);
        UFunction* Get=Part->FindFunctionChecked(TEXT("GetWheelState"));
        auto* Wheel=CastFieldChecked<FStructProperty>(Get->GetReturnProperty());
        auto* Drive=FindFProperty<FFloatProperty>(Wheel->Struct,TEXT("DriveTorque"));
        auto* Force=FindFProperty<FFloatProperty>(Wheel->Struct,TEXT("SpringForce"));
        if (!Drive || !Force || !FindFProperty<FIntProperty>(Get,TEXT("WheelIndex"))) return false;
        float Peak=0,Load=0;
        for(int32 I=0; I<Count; ++I)
        {
            FStructOnScope Params(Get);
            auto* Memory=Params.GetStructMemory();
            FindFProperty<FIntProperty>(Get,TEXT("WheelIndex"))->SetPropertyValue_InContainer(Memory,I);
            Part->ProcessEvent(Get,Memory);
            auto* State=Wheel->ContainerPtrToValuePtr<uint8>(Memory);
            Peak=FMath::Max(Peak,FMath::Abs(Drive->GetPropertyValue_InContainer(State)));
            Load+=FMath::Abs(Force->GetPropertyValue_InContainer(State));
        }
        PeakDrive=FMath::Max(PeakDrive,Peak);
        Loaded|=Load>0;
        Values+=FString::Printf(TEXT(" torque=%.3f load=%.3f"),Peak,Load);
        return Load>0;
    }
    void Neutral(UGameViewportClient* V,float Dt)
    {
        if (Button) V->InputKey(FInputKeyEventArgs(V->Viewport,Device,Pad?EKeys::Gamepad_FaceButton_Bottom:EKeys::W,IE_Released,0.f,false,FPlatformTime::Cycles64()));
        for (auto Key:{EKeys::Gamepad_LeftY,EKeys::Gamepad_RightX})
            if (Key==EKeys::Gamepad_LeftY?Left:Right)
                V->InputAxis(FInputKeyEventArgs(V->Viewport,Device,Key,0.f,Dt,1,FPlatformTime::Cycles64()));
        Button=Left=Right=false;
    }
    bool Pad=false;

    void Stop()
    {
        FWorldDelegates::OnWorldTickStart.Remove(Before);
        FWorldDelegates::OnWorldTickEnd.Remove(After);
        if (auto* V=Route.Get())
        {
            V->OnInputAxis().Remove(Axis);
            V->OnInputKey().Remove(KeyCallback);
            if (Block.IsValid() && V->OnOverrideInputAxis().GetHandle()==Block) V->OnOverrideInputAxis().Unbind();
        }
        if (Car.IsValid()) Car->ProcessEvent(Car->FindFunctionChecked(TEXT("SetMaxEngineTorque")),&Torque);
        if (Result==TEXT("running")) Result=TEXT("trial_interrupted");
        Block.Reset();
        Before.Reset();
    }
    void Send(UGameViewportClient* V,float Dt)
    {
        if (Cancel && Step==End) { Neutral(V,Dt); return; }
        if (Step==2 || (!Cancel && Step==(Pad ? 7 : End)))
        {
            const bool Down=Step==2;
            Button=Down;
            V->InputKey(FInputKeyEventArgs(V->Viewport,Device,Pad ? EKeys::Gamepad_FaceButton_Bottom : EKeys::W,
                Down ? IE_Pressed : IE_Released,Down ? 1.f : 0.f,false,FPlatformTime::Cycles64()));
        }
        if (!Pad || Step<2 || Step>End) return;
        auto Push=[&](FKey Key,float Value){
            V->InputAxis(FInputKeyEventArgs(V->Viewport,Device,Key,Value,Dt,1,FPlatformTime::Cycles64()));
        };
        Push(EKeys::Gamepad_LeftY,Step<End ? .85f : 0.f);
        Left=Step<End;
        if (Cancel || Step<=End-2)
        {
            Right=Cancel || Step<End-2;
            Push(EKeys::Gamepad_RightX,Right ? Look : 0.f);
        }
    }
    void StartTick(UWorld* W,ELevelTick,float Dt)
    {
        auto* PC=Player.Get();
        if (!PC) {Stop();return;}
        if (W!=PC->GetWorld()) return;
        auto* V=Route.Get();
        if (!OwnsRoute(PC,V)) {Result=TEXT("release_unavailable");Stop();return;}
        if (!Body.IsValid() || PC->GetPawn()!=Body.Get() || WrongRoute || (Pad && GEngine->GetNextPIEViewport(V)))
        {Result=TEXT("release_unavailable"); Stop();return;}
        if (W->GetNetMode()!=NM_Standalone || W->GetFirstPlayerController()!=PC || W->IsPaused())
        { Neutral(V,Dt); Stop(); return; }
        ++Step;
        if (!Monitor) Send(V,Dt);
    }
    void EndTick(UWorld* W,ELevelTick,float)
    {
        auto* PC=Player.Get();
        if (!Step || !PC || W!=PC->GetWorld() || !Body.IsValid() || PC->GetPawn()!=Body.Get() || !OwnsRoute(PC,Route.Get())) return;
        FString Values;
        if (auto* Input=Cast<UEnhancedPlayerInput>(PC->PlayerInput))
        {
            TSet<const UInputAction*> Done;
            for (const auto& Mapping:PawnWire::ResolvedMappings(Input))
            {
                const UInputAction* A=Mapping.Action;
                if (!A || Done.Contains(A)) continue;
                Done.Add(A);
                if (!Input->FindActionInstanceData(A)) {Values+=TEXT(" missing=")+A->GetName();continue;}
                const FVector Value=Input->GetActionValue(A).Get<FVector>();
                Values+=FString::Printf(TEXT(" %s=%s"),*A->GetName(),*Value.ToCompactString());
            }
        }
        TInlineComponentArray<UActorComponent*> Parts;
        Body->GetComponents(Parts);
        for (auto* Part:Parts)
        {
            for (auto* Class=Part->GetClass(); Class; Class=Class->GetSuperClass())
            {
                if (Class->GetPathName()==TEXT("/Script/ChaosVehicles.ChaosWheeledVehicleMovementComponent"))
                {
                    const bool Ready=Wheels(Part,Values);
                    if (Fault && Step==1)
                    {
                        if (!Ready) {Result=TEXT("wheels_unready"); Stop(); return;}
                        auto* Setup=FindFProperty<FStructProperty>(Class,TEXT("EngineSetup"));
                        if (!Setup) {Result=TEXT("no_setup"); Stop(); return;}
                        auto* Max=FindFProperty<FFloatProperty>(Setup->Struct,TEXT("MaxTorque"));
                        if (!Max) {Result=TEXT("no_torque"); Stop(); return;}
                        Torque=Max->GetPropertyValue_InContainer(Setup->ContainerPtrToValuePtr<uint8>(Part));
                        Car=Part;
                        float Zero=0;
                        Part->ProcessEvent(Part->FindFunctionChecked(TEXT("SetMaxEngineTorque")),&Zero);
                    }
                }
                if (Class->GetPathName()==TEXT("/Script/Mover.MoverComponent"))
                {
                    auto* Backend=FindFProperty<FClassProperty>(Class,TEXT("BackendClass"));
                    Values+=FString::Printf(TEXT(" active=%d backend=%s"),Part->IsActive(),*GetNameSafe(Backend?Backend->GetObjectPropertyValue_InContainer(Part):nullptr));
                    FVector Velocity=FVector::ZeroVector;
                    Part->ProcessEvent(Part->FindFunctionChecked(TEXT("GetVelocity")),&Velocity);
                    Values+=FString::Printf(TEXT(" mover=%s:%.3f"),*Part->GetName(),Velocity.Size());
                }
                if (Class->GetPathName()==TEXT("/Script/ChaosVehicles.ChaosVehicleMovementComponent"))
                {
                    float Throttle=0;
                    Part->ProcessEvent(Part->FindFunctionChecked(TEXT("GetThrottleInput")),&Throttle);
                    PeakThrottle=FMath::Max(PeakThrottle,Throttle);
                    Values+=FString::Printf(TEXT(" throttle=%.3f"),Throttle);
                }
            }
        }
        Values+=FString::Printf(TEXT(" W=%d rawX=%.3f"),PC->IsInputKeyDown(EKeys::W),PC->PlayerInput->GetRawKeyValue(EKeys::Gamepad_RightX));
        Values+=FString::Printf(TEXT(" device=%d controller=%d dt=%.6f rawY=%.3f"),Device.GetId(),Controller,W->GetDeltaSeconds(),PC->PlayerInput->GetRawKeyValue(EKeys::Gamepad_LeftY));
        UE_LOG(LogTemp,Display,TEXT("PW_TRIAL %d frame=%llu sim=%.5f pawn=%s pos=%s speed=%.3f yaw=%.3f left=%.3f right=%.3f button=%d seen=%d blocked=%d%s"),
            Step,GFrameCounter,W->GetTimeSeconds(),*Body->GetName(),*Body->GetActorLocation().ToCompactString(),
            Body->GetVelocity().Size(),PC->GetControlRotation().Yaw,PC->GetInputAnalogKeyState(EKeys::Gamepad_LeftY),
            PC->GetInputAnalogKeyState(EKeys::Gamepad_RightX),PC->IsInputKeyDown(EKeys::Gamepad_FaceButton_Bottom),
            Seen,Consumed,*Values);
        if (Step>=End+3) {Result=WrongRoute?TEXT("wrong_device"):Fault && !Car.IsValid()?TEXT("missing_vehicle"):TEXT("ok"); Stop();}
    }
};

static FString PawnInputTrial(APlayerController* PC,UGameViewportClient* V,const FString& Mode)
{
    static FPawnInputTrial Trial;
    if (Trial.Block.IsValid() && !Trial.Route.IsValid()) Trial.Block.Reset();
    if (Trial.Block.IsValid() && Mode!=TEXT("restore_up") && Mode!=TEXT("restore") && Mode!=TEXT("status"))
        return TEXT("override_busy");
    if (Mode==TEXT("drop_up"))
    {
        if (Trial.Before.IsValid()) return TEXT("trial_busy");
        if (!PC->GetLocalPlayer()) return TEXT("no_local_player");
        if (PC->IsInputKeyDown(EKeys::W)) return TEXT("key_busy");
        Trial={};
        Trial.Route=V;
        Trial.Player=PC;
        Trial.Body=PC->GetPawn();
        Trial.Controller=PC->GetLocalPlayer()->GetControllerId();
        Trial.Device=IPlatformInputDeviceMapper::Get().GetPrimaryInputDeviceForUser(PC->GetLocalPlayer()->GetPlatformUserId());
        Trial.InputOwner=PC->PlayerInput;
        if (!Trial.OwnsRoute(PC,V)) return TEXT("wrong_device");
        // Preserve the editor's existing override for every event except the planted loss.
        Trial.PriorKey=MoveTemp(V->OnOverrideInputKey());
        V->OnOverrideInputKey().BindLambda([](FInputKeyEventArgs& Args){
            if (Args.Key!=EKeys::W || Args.Event!=IE_Released || Trial.Consumed || Args.InputDevice!=Trial.Device)
                return Trial.PriorKey.IsBound() && Trial.PriorKey.Execute(Args);
            ++Trial.Consumed;
            return true;
        });
        Trial.Block=V->OnOverrideInputKey().GetHandle();
        return TEXT("ok");
    }
    if (Mode==TEXT("restore_up"))
    {
        if (Trial.Route.Get()!=V || !Trial.Block.IsValid() || V->OnOverrideInputKey().GetHandle()!=Trial.Block)
            return TEXT("not_installed");
        V->OnOverrideInputKey()=MoveTemp(Trial.PriorKey);
        Trial.Block.Reset();
        if (Trial.Player.Get()!=PC || Trial.Body.Get()!=PC->GetPawn() || !Trial.OwnsRoute(PC,V))
            return TEXT("wrong_device");
        if (Trial.Consumed!=1 || !PC->IsInputKeyDown(EKeys::W)) return TEXT("not_exercised");
        V->InputKey(FInputKeyEventArgs(V->Viewport,Trial.Device,EKeys::W,IE_Released,0.f,false,FPlatformTime::Cycles64()));
        return TEXT("ok");
    }
    if (Mode==TEXT("trigger_context"))
    {
        auto* Subsystem=ULocalPlayer::GetSubsystem<UEnhancedInputLocalPlayerSubsystem>(PC->GetLocalPlayer());
        if (!Subsystem) return TEXT("missing_subsystem");
        auto* Context=NewObject<UInputMappingContext>(PC);
        auto* Digital=NewObject<UInputAction>(Context,TEXT("PW_DigitalOnly"));
        auto* Scaled=NewObject<UInputAction>(Context,TEXT("PW_Scaled"));
        Scaled->ValueType=EInputActionValueType::Axis1D;
        Context->MapKey(Digital,EKeys::Gamepad_RightTrigger);
        Context->MapKey(Scaled,EKeys::Gamepad_LeftTriggerAxis).Modifiers.Add(NewObject<UInputModifierScaleByDeltaTime>(Context));
        Subsystem->AddMappingContext(Context,100);
        return TEXT("ok");
    }
    if (Mode==TEXT("trigger_sample"))
    {
        auto* Input=Cast<UEnhancedPlayerInput>(PC->PlayerInput);
        if (!Input) return TEXT("missing_input");
        bool Digital=false,Scaled=false;
        for (const auto& Mapping:PawnWire::ResolvedMappings(Input))
        {
            const UInputAction* Action=Mapping.Action;
            if (!Action) continue;
            if (Action->GetName()==TEXT("PW_DigitalOnly"))
                Digital=!Input->GetActionValue(Action).IsNonZero() && !PC->IsInputKeyDown(EKeys::Gamepad_RightTrigger);
            if (Action->GetName()==TEXT("PW_Scaled"))
                Scaled=FMath::IsNearlyEqual(Input->GetActionValue(Action).Get<float>(),.75f*PC->GetWorld()->GetDeltaSeconds(),.00001f);
        }
        return Digital && Scaled && Input->GetRawKeyValue(EKeys::Gamepad_LeftTriggerAxis)==.75f &&
            Input->GetRawKeyValue(EKeys::Gamepad_RightTriggerAxis)==.75f ? TEXT("ok") : TEXT("not_scaled");
    }
    if (Mode==TEXT("missing_velocity") || Mode==TEXT("restore_velocity"))
    {
        const FName Tag(TEXT("PawnWireTrialMissingVelocity"));
        if (Mode==TEXT("missing_velocity")) PC->GetPawn()->Tags.AddUnique(Tag);
        else PC->GetPawn()->Tags.Remove(Tag);
        return TEXT("ok");
    }
    if (Mode==TEXT("miss_release") || Mode==TEXT("restore_release"))
    {
        const FName Tag(TEXT("PawnWireTrialMissRelease"));
        if (Mode==TEXT("miss_release")) PC->GetPawn()->Tags.AddUnique(Tag);
        else PC->GetPawn()->Tags.Remove(Tag);
        return TEXT("ok");
    }
    if (Mode==TEXT("status")) return Trial.Result;
    if (Mode==TEXT("read_drive"))
    {
        if (!Trial.Monitor || !Trial.Before.IsValid() || Trial.Player.Get()!=PC) return TEXT("monitor_unavailable");
        const bool Good=Trial.Loaded && Trial.PeakThrottle>.9f &&
            (Trial.Fault ? Trial.Car.IsValid() && Trial.PeakDrive==0 : Trial.PeakDrive>0);
        Trial.Stop();
        return Good ? TEXT("ok") : TEXT("drivetrain_mismatch");
    }
    if (Mode==TEXT("restore"))
    {
        if (!Trial.Route.IsValid() || Trial.Route.Get()!=V || !Trial.Block.IsValid() ||
            V->OnOverrideInputAxis().GetHandle()!=Trial.Block || Trial.Before.IsValid()) return TEXT("not_installed");
        V->OnOverrideInputAxis().Unbind();
        Trial.Block.Reset();
        return Trial.Consumed>0 ? TEXT("ok") : TEXT("not_exercised");
    }
    if (Mode==TEXT("consume"))
    {
        if (Trial.Before.IsValid() || V->OnOverrideInputAxis().IsBound()) return TEXT("axis_busy");
        Trial={};
        Trial.Route=V;
        V->OnOverrideInputAxis().BindLambda([](FInputKeyEventArgs& Args,float& Value,float&,int32&){
            if (Args.Key!=EKeys::Gamepad_RightX || Value==0) return false;
            ++Trial.Consumed;
            return true;
        });
        Trial.Block=V->OnOverrideInputAxis().GetHandle();
        return TEXT("ok");
    }
    if (!PC->PlayerInput || PC->GetWorld()->GetNetMode()!=NM_Standalone) return TEXT("requires_single_player");
    if (Trial.Before.IsValid()) return TEXT("busy");
    const bool Monitor=Mode==TEXT("drive") || Mode==TEXT("no_torque");
    if (!Monitor && Mode!=TEXT("pad") && Mode!=TEXT("block") && Mode!=TEXT("dead") && Mode!=TEXT("cancel") && Mode!=TEXT("torque") && Mode!=TEXT("walk")) return TEXT("invalid_trial");
    if (V->OnOverrideInputAxis().IsBound()) return TEXT("axis_busy");
    Trial={};
    Trial.Player=PC;
    if (!PC->GetLocalPlayer()) return TEXT("no_local_player");
    Trial.InputOwner=PC->PlayerInput;
    Trial.Controller=PC->GetLocalPlayer()->GetControllerId();
    Trial.Device=IPlatformInputDeviceMapper::Get().GetPrimaryInputDeviceForUser(PC->GetLocalPlayer()->GetPlatformUserId());
    if (!Trial.OwnsRoute(PC,V)) return TEXT("wrong_device");
    Trial.Body=PC->GetPawn();
    Trial.Route=V;
    Trial.Monitor=Monitor;
    Trial.Fault=Mode==TEXT("torque") || Mode==TEXT("no_torque");
    Trial.Cancel=Mode==TEXT("cancel");
    Trial.Pad=!Monitor && Mode!=TEXT("walk") && !Trial.Fault;
    Trial.End=Monitor?1200:Mode==TEXT("cancel")?10:32;
    Trial.Look=Mode==TEXT("dead")?.01f:-.8f;
    Trial.KeyCallback=V->OnInputKey().AddLambda([](const FInputKeyEventArgs& Args){
        if (Args.Key==EKeys::Gamepad_FaceButton_Bottom || Args.Key==EKeys::W)
            Trial.WrongRoute |= Args.InputDevice!=Trial.Device || Args.ControllerId!=Trial.Controller;
    });
    Trial.Axis=V->OnInputAxis().AddLambda([](FViewport* Port,int32 Id,FKey K,float,float,int32,bool){
        if(K==EKeys::Gamepad_LeftY || K==EKeys::Gamepad_RightX)
            Trial.WrongRoute |= Id!=Trial.Controller || !Trial.Route.IsValid() || Port!=Trial.Route->Viewport;
        if(K==EKeys::Gamepad_RightX) ++Trial.Seen;
    });
    if (Mode==TEXT("block"))
    {
        V->OnOverrideInputAxis().BindLambda([](FInputKeyEventArgs& Args,float& Value,float&,int32&){
            if (Args.Key!=EKeys::Gamepad_RightX || Value==0) return false;
            ++Trial.Consumed;
            return true;
        });
        Trial.Block=V->OnOverrideInputAxis().GetHandle();
    }
    Trial.Before=FWorldDelegates::OnWorldTickStart.AddRaw(&Trial,&FPawnInputTrial::StartTick);
    Trial.After=FWorldDelegates::OnWorldTickEnd.AddRaw(&Trial,&FPawnInputTrial::EndTick);
    return TEXT("ok");
}
}
