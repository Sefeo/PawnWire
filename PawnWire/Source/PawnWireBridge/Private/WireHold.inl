// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included in FPawnWireBridgeModule. PIE has one shared debug bit, no owner token.
// Keep observing through preflight, the synchronous notifications and queued input.
struct FHold
{
    uint64 Generation=0;
    double Play=0;
    TWeakObjectPtr<UWorld> Origin;
    FString WorldKey, Subject, Expected, Lost;
    bool Held=false;
};
FHold Hold;
uint64 NextHold=0;

bool AtBreakpoint() const
{
    return (FSlateApplication::IsInitialized() && FSlateApplication::Get().InKismetDebuggingMode()) ||
        FKismetDebugUtilities::GetCurrentDebuggingWorld();
}

const TCHAR* PauseCode() const
{
    return AtBreakpoint() ? TEXT("breakpoint") : TEXT("paused");
}

FString PauseConflict(bool ReadOnlyGuard=false) const
{
    UWorld* W=World.Get();
    if (!ReadOnlyGuard && !LabEnabled()) return TEXT("lab_disabled");
    if (!W || !GEditor || !InPlay || Preparing || GEditor->PlayWorld!=W ||
        !GEditor->IsPlayingSessionInEditor() || GEditor->IsPlaySessionRequestQueued() ||
        GEditor->IsSimulatingInEditor() || GEditor->ShouldEndPlayMap() ||
        W->WorldType!=EWorldType::PIE || W->GetNetMode()!=NM_Standalone ||
        W->bStartup || W->bIsTearingDown || !W->HasBegunPlay() || W->IsInSeamlessTravel() ||
        !W->ShouldTick() || !FSlateApplication::IsInitialized() || !Viewport.IsValid() ||
        W->GetGameViewport()!=Viewport.Get() || !Viewport->Viewport || !Viewport->GetGameViewportWidget() ||
        !Player.IsValid() || W->GetFirstPlayerController()!=Player.Get() ||
        !Player->IsLocalController() || !Body.IsValid() || Player->GetPawn()!=Body.Get() ||
        !Problem.IsEmpty() || GEngine->ShouldCommitPendingMapChange(W)) return TEXT("session");
    int32 Games=0;
    for (const FWorldContext& C:GEditor->GetWorldContexts())
        if (C.World() && C.World()->IsGameWorld())
        {
            if (C.World()!=W || C.PIEFixedTickSeconds>0) return TEXT("session");
            ++Games;
        }
    if (Games!=1) return TEXT("session");
    if (W->GetWorldSettings()->GetPauserPlayerState() ||
        (W->GetAuthGameMode() && W->GetAuthGameMode()->IsPaused())) return TEXT("game");
    if (W->bDebugFrameStepExecution || W->bDebugFrameStepExecutedThisFrame ||
        FKismetDebugUtilities::IsSingleStepping()) return TEXT("step");
    if (AtBreakpoint()) return TEXT("breakpoint");
    if (PrivateField(W)) return TEXT("private_input");
    return {};
}

void LoseHold(const FString& Reason)
{
    if (Hold.Generation && Hold.Lost.IsEmpty()) Hold.Lost=Reason;
}

void ObserveHold()
{
    if (!Hold.Generation || !Hold.Lost.IsEmpty()) return;
    if (Hold.Origin.Get()!=World.Get() || Hold.WorldKey!=WorldId || Hold.Play!=LastPlay ||
        Hold.Subject!=Target) return LoseHold(TEXT("session"));
    const FString Conflict=PauseConflict();
    if (!Conflict.IsEmpty()) return LoseHold(Conflict);
    if (Hold.Held && !World->bDebugPauseExecution) LoseHold(TEXT("clear"));
    if (!Hold.Held && World->IsPaused()) LoseHold(TEXT("paused"));
}

void PauseNotice(const FString& Kind)
{
    // A nested broadcast consumes at most one allowance, in either listener order.
    if (Hold.Expected==Kind) Hold.Expected.Reset();
    else LoseHold(Kind);
    ObserveHold();
}
void OnPause(bool) { PauseNotice(TEXT("pause")); }
void OnResume(bool) { PauseNotice(TEXT("resume")); }
void OnStep(bool) { PauseNotice(TEXT("step")); }
void ObserveException(const FBlueprintExceptionInfo& Info)
{
    if (Info.GetType()==EBlueprintExceptionType::Breakpoint) LoseHold(TEXT("breakpoint"));
}
void OnScript(const UObject*,const FFrame&,const FBlueprintExceptionInfo& Info)
{
    if (!IsInGameThread()) return;
    ObserveException(Info);
    if (Lab && PawnWireScriptFault(Info.GetType()))
    {
        if (Lab->Draining) Lab->BlockCleanup(TEXT("script_error"));
        StopLab(TEXT("script_error"));
    }
}

bool HeldHere() const
{
    return Hold.Held && Hold.Origin.IsValid() && Hold.Origin.Get()==World.Get() && World->IsPaused();
}

void PauseState(const FObject& R) const
{
    R->SetBoolField(TEXT("held"),HeldHere() && Hold.Lost.IsEmpty());
    if (World.IsValid()) R->SetBoolField(TEXT("paused"),World->IsPaused());
    if (!Hold.Lost.IsEmpty()) R->SetStringField(TEXT("interruption"),Hold.Lost);
    if (HeldHere() || !Hold.Lost.IsEmpty())
        R->SetStringField(TEXT("recovery"),TEXT("If still paused, use Resume in the editor or stop Play."));
}

FObject PauseRefusal(const FString& Code) const
{
    auto R=Status(Code);
    PauseState(R);
    return R;
}

bool HoldIntact()
{
    ObserveHold();
    return Hold.Generation && Batch.HoldGeneration==Hold.Generation && Hold.Lost.IsEmpty();
}

FObject PauseStep(const FString& Op,bool Dry)
{
    const bool Acquire=Op==TEXT("hold");
    if (!LabEnabled()) return SetupDisabled();
    ObserveHold();
    if (Dry)
    {
        if (!Acquire)
        {
            if (!Hold.Lost.IsEmpty()) return PauseRefusal(TEXT("manual_recovery"));
            if (!HeldHere()) return PauseRefusal(TEXT("not_held"));
            Batch.HoldGeneration=Hold.Generation;
        }
        else if (!Batch.Resumes)
        {
            const auto Conflict=PauseConflict();
            if (!Conflict.IsEmpty()) return PauseRefusal(Conflict);
            if (World->IsPaused()) return PauseRefusal(TEXT("paused"));
        }
        return Status(TEXT("ok"));
    }
    if (!HoldIntact() || Hold.Held==Acquire) return PauseRefusal(TEXT("manual_recovery"));
    if (!Pipe->Connected()) return PauseRefusal(TEXT("disconnected"));
    if (Run.Active || Motion.Pending) return PauseRefusal(TEXT("busy"));
    if (Acquire) Batch.HoldGeneration=Hold.Generation=++NextHold;
    Hold.Held=Acquire;
    if (!GEditor->SetPIEWorldsPaused(Acquire))
    {
        LoseHold(TEXT("unchanged"));
        return PauseRefusal(TEXT("manual_recovery"));
    }
    MarkIntervention(Op,true);
    Hold.Expected=Acquire ? TEXT("pause") : TEXT("resume");
    if (Acquire) GEditor->PlaySessionPaused();
    else GEditor->PlaySessionResumed();
    if (!Hold.Expected.IsEmpty()) LoseHold(TEXT("notification"));
    Hold.Expected.Reset();
    auto R=PauseRefusal(HoldIntact() ? TEXT("ok") : TEXT("manual_recovery"));
    if (Acquire)
    {
        R->SetStringField(TEXT("warning"),TEXT("Real time and pause ticks continue. Resume may release an unobservable debugger pause request."));
        Notify(TEXT("PawnWire requested a PIE pause. Use the editor's Resume or Stop for manual recovery."));
    }
    return R;
}

void ArmHold()
{
    Hold={};
    Batch.HoldGeneration=Hold.Generation=++NextHold;
    Hold.Origin=World;
    Hold.Subject=Target;
    Hold.WorldKey=WorldId;
    Hold.Play=LastPlay;
}

void FinishHoldPlan()
{
    if (!Batch.HasControl()) return;
    ObserveHold();
    PauseState(Batch.Result);
    if (!Hold.Held && Hold.Lost.IsEmpty()) Hold={};
}
