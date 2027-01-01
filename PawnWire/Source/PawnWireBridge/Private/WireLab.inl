// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside FPawnWireBridgeModule. No pending setup survives a batch.
TUniquePtr<FLabRun> Lab;
TOptional<double> QuarantinedPlay;
bool LabCallback=false;

void StopLab(const FString& Code,int32 Step=0)
{
    if (Lab->Stop.IsEmpty())
    {
        Lab->Stop=Code;
        if (Code!=TEXT("completed")) Lab->FailedPhase=Lab->Phase;
        Lab->Until=FPlatformTime::Seconds()+2.;
        Lab->FailedStep=Step ? Step : FMath::Min(Batch.Rows.Num()+1,Batch.Steps.Num());
    }
    if (Code==TEXT("lab_disabled") || Code==TEXT("private_input") || Code==TEXT("world_ended") ||
        Code==TEXT("target_changed") ||
        Code==TEXT("shutdown") || Code==TEXT("access_changed") || Code==TEXT("access_off"))
        Lab->BlockCleanup(Code);
    else if (!Lab->GuardOnly && !LabEnabled()) Lab->BlockCleanup(TEXT("lab_disabled"));
}

bool LabSafe(bool Cleanup=false)
{
    if (!Lab->UnsafeReason.IsEmpty())
    {
        if (Cleanup && Lab->CleanupError.IsEmpty()) Lab->CleanupError=Lab->UnsafeReason;
        return false;
    }
    const TCHAR* Unsafe=nullptr;
    if (Lab->GuardOnly && (!bDrive || bModified || Unconfirmed || !InPlay)) Unsafe=TEXT("unclean_start");
    else if (!Lab->GuardOnly && !LabEnabled()) Unsafe=TEXT("lab_disabled");
    else if (!Live || !World.IsValid() || Lab->Origin!=World || World->bIsTearingDown ||
        !GEditor || GEditor->ShouldEndPlayMap() || GEditor->PlayWorld!=World.Get() ||
        LastPlay!=Lab->Play || WorldId!=Lab->WorldToken)
        Unsafe=TEXT("world_ended");
    else if (PrivateField(World.Get())) Unsafe=TEXT("private_input");
    else if (!Lab->GuardOnly && Lab->Registry!=FLabRun::Revision()) Unsafe=TEXT("lab_registry_changed");
    else if (Batch.AdapterRevision!=FAdapters::CurrentRevision()) Unsafe=TEXT("adapter_changed");
    // Project hooks may read the currently possessed pawn. Never run them
    // after losing the pinned player, even if the same pawn is later restored.
    else if (Target!=Lab->Subject || !Problem.IsEmpty() || !Player.IsValid() ||
        !Body.IsValid() || Player->GetPawn()!=Body.Get()) Unsafe=TEXT("target_changed");
    else if (Lab->GuardOnly && !Lab->ExpectedPackage.Equals(SuitePackage(World.Get()),ESearchCase::CaseSensitive))
        Unsafe=TEXT("case_host_mismatch");
    else Unsafe=ValueConflict(TEXT("prepare"),false,Lab->GuardOnly);
    if (Unsafe)
    {
        Lab->BlockCleanup(Unsafe);
        if (!Cleanup) StopLab(Unsafe);
        else if (Lab->CleanupError.IsEmpty()) Lab->CleanupError=Unsafe;
        return false;
    }
    if (Cleanup)
    {
        if (FPlatformTime::Seconds()<Lab->Until) return true;
        if (Lab->CleanupError.IsEmpty()) Lab->CleanupError=TEXT("cleanup_timeout");
        return false;
    }
    if (!Lab->Stop.IsEmpty()) return false;
    // Before may notice a broken foreground pipe before the next Poll.
    // Latch the deciding cause here, including callbacks inside a step.
    if (!Pipe->Connected()) StopLab(TEXT("disconnected"));
    else if (FPlatformTime::Seconds()>=Batch.Deadline || World->GetTimeSeconds()>=Batch.SimDeadline)
        StopLab(TEXT("plan_timeout"));
    else if (Lab->Created && !Lab->Intact(*World.Get(),!Lab->CheckedInput)) StopLab(TEXT("lab_actor_lost"));
    return Lab->Stop.IsEmpty();
}

void PrepareLab()
{
    TGuardValue<bool> Busy(LabCallback,true);
    auto Valid=[this]{ return LabSafe(); };
    if (!Valid()) return StopLab(TEXT("lab_interrupted"));
    if (Lab->GuardOnly)
    {
        // No actor preparation or setup marks. Recheck at dispatch after any wait.
        if (!Adapters.CanReadFacts(Lab->GuardQueries)) return;
        Lab->GuardFrame=GFrameCounter;
        Lab->Armed=Lab->Prepared(*World.Get(),Adapters,Valid);
        auto GuardRow=Status(!Lab->Stop.IsEmpty() ? Lab->Stop : Lab->Armed ? FString(TEXT("ok")) : Lab->Problem);
        Stamp(GuardRow,TEXT("guard"),TEXT("observed"));
        Batch.Append(GuardRow);
        return;
    }
    if (!Lab->Created)
    {
        Batch.Result->SetNumberField(TEXT("lab_start_tick"),Tick);
        if (Lab->Create(*World.Get(),Adapters,Valid,[this]{ MarkIntervention(TEXT("prepare"),true); })) return;
    }
    else
    {
        if (World->GetTimeSeconds()<=Lab->Sample) return;
        Lab->Armed=Lab->Prepared(*World.Get(),Adapters,Valid);
    }
    auto Row=Status(!Lab->Stop.IsEmpty() ? Lab->Stop : Lab->Armed ? FString(TEXT("ok")) : Lab->Problem);
    Row->SetStringField(TEXT("operation"),TEXT("prepare"));
    StampSetup(Row);
    Stamp(Row,TEXT("fixture"),TEXT("observed"));
    if (Lab->Changed()) RecordSetup(Row);
    Batch.Append(Row);
}

void PumpLab(bool Shutdown=false)
{
    if (!Lab || LabCallback || Lab->Stop.IsEmpty()) return;
    auto Valid=[this]{ return LabSafe(true); };
    if (Run.Active) Finish(Lab->Stop);
    if (Run.Active) return;    // Held input is still being released.
    if (Batch.Child) Batch.Append(Run.Receipt);
    if (Lab->Changed() && !Shutdown && Valid())
    {
        TGuardValue<bool> Busy(LabCallback,true);
        if (!Lab->Draining)
        {
            Lab->Draining=true;
            Lab->Phase=TEXT("dispose");
            MarkIntervention(TEXT("dispose"),true);
            // Disposal belongs to the run, not an extra step in the user's program.
            Batch.Result->GetObjectField(TEXT("last_intervention"))->RemoveField(TEXT("step"));
            auto Mark=Status(TEXT("started"));
            Mark->SetStringField(TEXT("operation"),TEXT("dispose"));
            StampSetup(Mark);
            Stamp(Mark,TEXT("fixture"),TEXT("observed"));
            RecordSetup(Mark);
            Lab->ReleaseOk=Lab->Dispose(*World.Get(),Valid);
            if (Valid())
            {
                if (!Lab->ReleaseOk) Lab->CleanupError=TEXT("release_failed");
                return;
            }
        }
        else
        {
            if (World->GetTimeSeconds()<=Lab->Sample) return;
            Batch.Result->SetNumberField(TEXT("lab_observation_tick"),Tick);
            Lab->Phase=TEXT("after");
            Lab->Problem.Reset();
            const bool Confirmed=Lab->Confirm(Adapters,Valid);
            if (Valid() && Confirmed && Lab->ReleaseOk)
                Batch.Result->SetNumberField(TEXT("lab_cleanup_tick"),Tick);
            else if (Lab->CleanupError.IsEmpty())
                Lab->CleanupError=Lab->Problem.IsEmpty() ? FString(TEXT("removal_unconfirmed")) : Lab->Problem;
        }
    }
    bool Clean=!Lab->Changed() || Batch.Result->HasField(TEXT("lab_cleanup_tick"));
    bool Prior=true;
    Batch.Result->TryGetBoolField(TEXT("cleanup"),Prior);
    Clean &= Prior;
    for (const auto& Value:Batch.Rows)
    {
        const auto Row=Value->AsObject();
        if (Field(Row,TEXT("cmd"))==TEXT("inputs") && Row->HasField(TEXT("controls")))
        {
            bool Released=false;
            Clean &= Row->TryGetBoolField(TEXT("cleanup"),Released) && Released;
        }
        if (Field(Row,TEXT("cmd"))==TEXT("key") && Row->HasField(TEXT("press_tick")))
        {
            bool Up=false, Down=false;
            Clean &= Row->TryGetBoolField(TEXT("viewport_down"),Down) && Down && Row->TryGetBoolField(TEXT("viewport_up"),Up) && Up && Row->HasField(TEXT("release_tick"));
        }
    }
    Batch.Result->SetBoolField(TEXT("cleanup"),Clean);
    if (!Clean)
    {
        QuarantinedPlay=Lab->Play;
        Batch.Result->SetStringField(TEXT("fix"),TEXT("Stop Play and verify the starting state in a fresh Play."));
        if (Lab->CleanupError.IsEmpty())
            Lab->CleanupError=Shutdown ? TEXT("shutdown") : TEXT("input_release_unconfirmed");
        if (Lab->Stop==TEXT("completed"))
        {
            Lab->Stop=TEXT("cleanup_unconfirmed");
            Lab->FailedPhase=Lab->CleanupError==TEXT("release_failed") ? TEXT("dispose") :
                Lab->CleanupError==TEXT("input_release_unconfirmed") ? TEXT("input_release") :
                Lab->Draining ? Lab->Phase : TEXT("dispose");
        }
    }
    Lab->Evidence(Batch.Result);
    auto Done=MoveTemp(Lab);
    Batch.DeferClose=nullptr;
    Batch.Close(Done->Stop,Done->FailedStep);
}
