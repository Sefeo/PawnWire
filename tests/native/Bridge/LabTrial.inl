// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Disposable PIE experiment. Only the test host's core-ticker fixture can start it.
#include "Kismet2/KismetDebugUtilities.h"
#include "Misc/ConfigCacheIni.h"

namespace LabTrial
{
static PawnWire::FRegistrations TrialEvent;
struct FTrial
{
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<UGameViewportClient> View;
    TWeakObjectPtr<APlayerController> Player;
    TWeakObjectPtr<APawnWireTestAnchor> Anchor;
    FTSTicker::FDelegateHandle PollHandle;
    int64 Tick=0, Completed=0, DownTick=0, UpTick=0;
    int32 Downs=0, Ups=0, Sent=0, Pauses=0, Resumes=0, Steps=0;
    double Sim=0, Started=0, Released=0, Expired=-1;
    bool Held=false, QueueKey=false, Nest=false, Repause=false, SilentChanged=false;
    FString Expected, Lost;
    bool Product=false;
    int64 SpawnTick=0;
    PawnWire::FPublish Publish;

    bool Eligible(UWorld* W) const
    {
        if (!W || !GEditor || GEditor->PlayWorld!=W || !GEditor->IsPlayingSessionInEditor() ||
            GEditor->IsPlaySessionRequestQueued() || GEditor->IsSimulatingInEditor() ||
            GEditor->ShouldEndPlayMap() || W->WorldType!=EWorldType::PIE || W->GetNetMode()!=NM_Standalone ||
            W->bStartup || W->bIsTearingDown || !W->HasBegunPlay() || W->IsInSeamlessTravel() ||
            !W->ShouldTick() || !FSlateApplication::IsInitialized() || !View.IsValid() ||
            W->GetGameViewport()!=View.Get() || !View->Viewport || !View->GetGameViewportWidget() ||
            !Player.IsValid() || W->GetFirstPlayerController()!=Player.Get() ||
            !Player->IsLocalController() || !Player->GetPawn()) return false;
        int32 Games=0;
        for (const FWorldContext& C:GEditor->GetWorldContexts())
            if (C.World() && C.World()->IsGameWorld())
            {
                if (C.World()!=W || C.PIEFixedTickSeconds>0) return false;
                ++Games;
            }
        return Games==1;
    }

    FString Conflict(UWorld* W) const
    {
        if (!Eligible(W)) return TEXT("session");
        if (W->GetWorldSettings()->GetPauserPlayerState() ||
            (W->GetAuthGameMode() && W->GetAuthGameMode()->IsPaused())) return TEXT("game");
        if (W->bDebugFrameStepExecution || W->bDebugFrameStepExecutedThisFrame ||
            FKismetDebugUtilities::IsSingleStepping()) return TEXT("step");
        if (FSlateApplication::Get().InKismetDebuggingMode() ||
            FKismetDebugUtilities::GetCurrentDebuggingWorld()) return TEXT("breakpoint");
        if (GEngine->ShouldCommitPendingMapChange(W)) return TEXT("travel");
        return {};
    }

    void Cancel(const FString& Why)
    {
        if ((Held || QueueKey) && Lost.IsEmpty()) Lost=Why;
        QueueKey=false;
    }

    void Observe()
    {
        if ((!Held && !QueueKey) || !Lost.IsEmpty()) return;
        UWorld* W=World.Get();
        const FString Why=Conflict(W);
        if (!Why.IsEmpty()) Cancel(Why);
        else if (Held && !W->bDebugPauseExecution) Cancel(TEXT("clear"));
        else if (!Held && W->IsPaused()) Cancel(TEXT("paused"));
    }

    void Event(const FString& Name)
    {
        // A nested broadcast in either listener order consumes the allowance
        // at most once. Two notifications always invalidate the attempt.
        if (Expected==Name) Expected.Reset();
        else Cancel(Name);
        Observe();
    }

    void Pause(bool)
    {
        ++Pauses;
        if (Nest)
        {
            Nest=false;
            GEditor->PlaySessionPaused();
        }
        Event(TEXT("pause"));
    }
    void Resume(bool)
    {
        ++Resumes;
        if (Product) Released=FPlatformTime::Seconds();
        if (Repause)
        {
            Repause=false;
            GEditor->SetPIEWorldsPaused(true);
            GEditor->PlaySessionPaused();
        }
        Event(TEXT("resume"));
    }
    void Step(bool) { ++Steps; Event(TEXT("step")); }
    void Break(const FBlueprintExceptionInfo& Info)
    {
        if (Info.GetType()==EBlueprintExceptionType::Breakpoint) Cancel(TEXT("breakpoint"));
    }
    void Script(const UObject*,const FFrame&,const FBlueprintExceptionInfo& Info)
    {
        if (IsInGameThread()) Break(Info);
    }
    bool Poll(float) { Observe(); return true; }

    void Before(UWorld* W,ELevelTick,float)
    {
        if (W!=World.Get()) return;
        Observe();
        if (W->IsPaused()) return;
        ++Tick;
        if (!QueueKey) return;
        const bool Press=Sent==0;
        ++Sent;
        if (!Press) QueueKey=false;
        View->InputKey(FInputKeyEventArgs(View->Viewport,IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(),
            EKeys::Q,Press?IE_Pressed:IE_Released,Press?1.f:0.f,false,FPlatformTime::Cycles64()));
    }

    void After(UWorld* W,ELevelTick,float)
    {
        if (W!=World.Get()) return;
        Observe();
        if (SpawnTick && Tick>=SpawnTick && Publish)
        {
            SpawnTick=0;
            if (Spawn(W,false)==TEXT("ok"))
            {
                auto Data=MakeShared<FJsonObject>();
                Data->SetNumberField(TEXT("completed"),Completed);
                Publish(Data);
            }
        }
        if (Started && Expired<0 && !Anchor.IsValid()) Expired=W->GetTimeSeconds()-Sim;
    }

    void End(bool)
    {
        Cancel(TEXT("session")); // Never clear the editor flag on teardown.
        FEditorDelegates::PausePIE.RemoveAll(this);
        FEditorDelegates::ResumePIE.RemoveAll(this);
        FEditorDelegates::SingleStepPIE.RemoveAll(this);
        FEditorDelegates::PrePIEEnded.RemoveAll(this);
        FBlueprintCoreDelegates::OnScriptException.RemoveAll(this);
        FWorldDelegates::OnWorldTickStart.RemoveAll(this);
        FWorldDelegates::OnWorldTickEnd.RemoveAll(this);
        FTSTicker::RemoveTicker(PollHandle);
        TrialEvent.Reset();
        *this=FTrial();
    }

    FString Arm(UWorld* W)
    {
        if (PollHandle.IsValid()) return TEXT("already_armed");
        World=W;
        View=W->GetGameViewport();
        Player=W->GetFirstPlayerController();
        if (!Conflict(W).IsEmpty() || W->IsPaused() || Player->IsInputKeyDown(EKeys::Q)) return TEXT("not_ready");
        bool Keys=false;
        GConfig->GetBool(TEXT("PawnWire"),TEXT("CaptureKeys"),Keys,GEditorPerProjectIni);
        if (Keys) return TEXT("keys_enabled");
        // Observe gameplay bindings, independently of the viewport's return value.
        auto* Input=NewObject<UInputComponent>(Player.Get());
        Input->RegisterComponent();
        for (EInputEvent Edge:{IE_Pressed,IE_Released})
        {
            FInputKeyBinding Binding(FInputChord(EKeys::Q),Edge);
            Binding.bConsumeInput=false;
            Binding.KeyDelegate.GetDelegateForManualSet().BindLambda([this,Edge]{
                if (Edge==IE_Pressed) { ++Downs; DownTick=Tick; }
                else { ++Ups; UpTick=Tick; }
            });
            Input->KeyBindings.Add(Binding);
        }
        if (Product)
        {
            FInputKeyBinding Trigger(FInputChord(EKeys::E),IE_Pressed);
            Trigger.bConsumeInput=false;
            Trigger.KeyDelegate.GetDelegateForManualSet().BindLambda([this]{ SpawnTick=Tick+6; });
            Input->KeyBindings.Add(Trigger);
            PawnWire::FCapability EventSource;
            EventSource.Name=TEXT("test.fleeting");
            EventSource.Kind=TEXT("event");
            EventSource.Fields=TEXT("completed:number");
            EventSource.Subscribe=[this](UWorld& Current,PawnWire::FPublish To)->PawnWire::FDetach{
                if (&Current!=World.Get()) return {};
                Publish=MoveTemp(To);
                return [this]{ Publish=nullptr; };
            };
            if (!TrialEvent.Add(MoveTemp(EventSource))) return TEXT("adapter_failed");
        }
        Player->PushInputComponent(Input);
        FEditorDelegates::PausePIE.AddRaw(this,&FTrial::Pause);
        FEditorDelegates::ResumePIE.AddRaw(this,&FTrial::Resume);
        FEditorDelegates::SingleStepPIE.AddRaw(this,&FTrial::Step);
        FEditorDelegates::PrePIEEnded.AddRaw(this,&FTrial::End);
        FBlueprintCoreDelegates::OnScriptException.AddRaw(this,&FTrial::Script);
        FWorldDelegates::OnWorldTickStart.AddRaw(this,&FTrial::Before);
        FWorldDelegates::OnWorldTickEnd.AddRaw(this,&FTrial::After);
        PollHandle=FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateRaw(this,&FTrial::Poll));
        return TEXT("ok");
    }

    FString Spawn(UWorld* W,bool Hold)
    {
        if (Started || !Conflict(W).IsEmpty() || W->IsPaused()) return TEXT("refused");
        FVector Eye;
        FRotator Facing;
        Player->GetPlayerViewPoint(Eye,Facing);
        auto* Cube=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
        if (!Cube) return TEXT("missing_cube");
        Anchor=W->SpawnActor<APawnWireTestAnchor>(Eye+Facing.Vector()*850,Facing);
        if (!Anchor.IsValid()) return TEXT("missing_anchor");
        auto* Mesh=NewObject<UStaticMeshComponent>(Anchor.Get(),TEXT("LabTrialCube"));
        Mesh->SetupAttachment(Anchor->GetRootComponent());
        Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Mesh->SetStaticMesh(Cube);
        Mesh->RegisterComponent();
        Anchor->SetLifeSpan(1.5f);
        if (!Mesh->IsRegistered() || !Conflict(W).IsEmpty() || W->IsPaused()) return TEXT("refused");
        // Successful fixture operation inside Poll. H must still prove batch close.
        Downs=Ups=0;
        DownTick=UpTick=0;
        Completed=Tick;
        Sim=W->GetTimeSeconds();
        Started=FPlatformTime::Seconds();
        if (!Hold) return TEXT("ok");
        Held=true;
        if (!GEditor->SetPIEWorldsPaused(true)) { Cancel(TEXT("unchanged")); return TEXT("refused"); }
        Expected=TEXT("pause");
        GEditor->PlaySessionPaused();
        if (!Expected.IsEmpty()) Cancel(TEXT("notification"));
        Expected.Reset();
        Observe();
        return Lost.IsEmpty()?TEXT("ok"):TEXT("manual_recovery");
    }

    FString Release(UWorld* W,bool Key)
    {
        Observe();
        if (World.Get()!=W || !Held || !Lost.IsEmpty()) return TEXT("manual_recovery");
        Held=false;
        QueueKey=true; // Guard even a keyless release through the notification.
        if (!GEditor->SetPIEWorldsPaused(false)) { Cancel(TEXT("clear")); return TEXT("manual_recovery"); }
        Released=FPlatformTime::Seconds();
        Expected=TEXT("resume");
        GEditor->PlaySessionResumed();
        if (!Expected.IsEmpty()) Cancel(TEXT("notification"));
        Expected.Reset();
        Observe();
        if (!Lost.IsEmpty()) return TEXT("manual_recovery");
        QueueKey=Key;
        return TEXT("ok");
    }

    FString State(UWorld* W) const
    {
        auto R=MakeShared<FJsonObject>();
        R->SetStringField(TEXT("lost"),Lost);
        R->SetBoolField(TEXT("manual_recovery"),!Lost.IsEmpty());
        R->SetBoolField(TEXT("silent_debugger_request_may_be_released"),true);
        R->SetBoolField(TEXT("silent_changed"),SilentChanged);
        R->SetBoolField(TEXT("debug"),W->bDebugPauseExecution);
        R->SetBoolField(TEXT("game"),W->GetWorldSettings()->GetPauserPlayerState()!=nullptr);
        R->SetBoolField(TEXT("paused"),W->IsPaused());
        R->SetBoolField(TEXT("focus"),View.IsValid() && View->GetGameViewportWidget() &&
            View->GetGameViewportWidget()->HasKeyboardFocus());
        R->SetBoolField(TEXT("key_down"),Player.IsValid() && Player->IsInputKeyDown(EKeys::Q));
        R->SetStringField(TEXT("actor"),GetNameSafe(Anchor.Get()));
        if (Started && Player.IsValid() && Player->PlayerCameraManager)
        {
            FVector Eye;
            FRotator Facing;
            Player->GetPlayerViewPoint(Eye,Facing);
            PawnWire::FSample::Vector(R,TEXT("eye"),Eye);
            PawnWire::FSample::Vector(R,TEXT("look"),Facing.Vector());
            R->SetNumberField(TEXT("fov"),Player->PlayerCameraManager->GetFOVAngle());
        }
        R->SetNumberField(TEXT("completed"),Completed);
        R->SetNumberField(TEXT("tick"),Tick);
        R->SetNumberField(TEXT("sim"),Sim);
        R->SetNumberField(TEXT("now"),W->GetTimeSeconds());
        R->SetNumberField(TEXT("expired_s"),Expired);
        R->SetNumberField(TEXT("hold_s"),Started?(Released?Released:FPlatformTime::Seconds())-Started:0.);
        R->SetNumberField(TEXT("downs"),Downs);
        R->SetNumberField(TEXT("ups"),Ups);
        R->SetNumberField(TEXT("down_tick"),DownTick);
        R->SetNumberField(TEXT("up_tick"),UpTick);
        R->SetNumberField(TEXT("sent"),Sent);
        R->SetNumberField(TEXT("pauses"),Pauses);
        R->SetNumberField(TEXT("resumes"),Resumes);
        R->SetNumberField(TEXT("steps"),Steps);
        FString Json;
        FJsonSerializer::Serialize(R,TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Json));
        return Json;
    }

    FString Run(UWorld* W,const FString& Op)
    {
        if (Op==TEXT("product") && !PollHandle.IsValid()) { Product=true; return Arm(W); }
        if (Op==TEXT("arm")) return Arm(W);
        if (!PollHandle.IsValid() || World.Get()!=W) return TEXT("not_armed");
        Observe();
        if (Op==TEXT("state")) return State(W);
        if (Op==TEXT("private_console") && Product && Eligible(W) && W->bDebugPauseExecution && View->ViewportConsole)
        {
            View->ViewportConsole->FakeGotoState(TEXT("Typing"));
            return TEXT("ok");
        }
        if (Product && (Op==TEXT("nest_next") || Op==TEXT("repause_next")))
        {
            Nest=Op==TEXT("nest_next");
            Repause=!Nest;
            return TEXT("ok");
        }
        if (!Product && (Op==TEXT("resume") || Op==TEXT("key"))) return Release(W,Op==TEXT("key"));
        if (!Lost.IsEmpty() || QueueKey || !Eligible(W)) return TEXT("refused");
        if (!Product && (Op==TEXT("hold") || Op==TEXT("twin") || Op==TEXT("nested")))
        {
            Nest=Op==TEXT("nested");
            return Spawn(W,Op!=TEXT("twin"));
        }
        // Interventions are planted only in this disposable Play. A new Play
        // replaces each interrupted one, never a compensating unpause.
        if (Op==TEXT("game") || Op==TEXT("pending"))
        {
            if (Op==TEXT("pending")) W->PauseDelay=W->GetTimeSeconds()+60;
            return UGameplayStatics::SetGamePaused(W,true)?TEXT("ok"):TEXT("game_refused");
        }
        if (Op==TEXT("pause"))
        {
            GEditor->SetPIEWorldsPaused(true);
            GEditor->PlaySessionPaused();
        }
        else if (!Held && !(Product && W->bDebugPauseExecution)) return TEXT("not_held");
        else if (!Product && Op==TEXT("repause")) { Repause=true; return Release(W,true); }
        else if (Op==TEXT("silent")) SilentChanged=GEditor->SetPIEWorldsPaused(true);
        else if (Op==TEXT("break")) Break(FBlueprintExceptionInfo(EBlueprintExceptionType::Breakpoint));
        else if (Op==TEXT("session")) Cancel(TEXT("session"));
        else if (Op==TEXT("clear")) GEditor->SetPIEWorldsPaused(false);
        else if (Op==TEXT("step"))
        {
            W->bDebugFrameStepExecution=true;
            GEditor->SetPIEWorldsPaused(false);
            GEditor->PlaySessionSingleStepped();
        }
        else if (Op==TEXT("editor") || Op==TEXT("restore"))
        {
            GEditor->SetPIEWorldsPaused(false);
            GEditor->PlaySessionResumed();
            if (Op==TEXT("restore")) GEditor->SetPIEWorldsPaused(true);
        }
        else return TEXT("unknown_fixture_command");
        return TEXT("ok");
    }
};

static FTrial Trial;
}
