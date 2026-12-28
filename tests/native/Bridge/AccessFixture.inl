// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside FPawnWireBridgeModule in the test host only. Changes live access the way the editor
// menu does, from a core ticker, so that a client can watch from outside. Used by tests/access_checks.py.
    TArray<TSharedPtr<FJsonValue>> AccessSeen;
    FRegistrations OptionalProbe;
    bool CaptureSuspended=false;
    int32 SavedPlayers=0;
    EPlayNetMode SavedNetMode=PIE_Standalone;

    void AccessStep(TArray<EAccess> Levels,int32 Index,float Gap)
    {
        FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateWeakLambda(GEditor,[this,Levels,Index,Gap](float)
        {
            // What the game held just before this step, then what the step left behind.
            const auto* PC=GEditor->PlayWorld ? GEditor->PlayWorld->GetFirstPlayerController() : nullptr;
            const bool Held=PC && PC->IsInputKeyDown(EKeys::W);
            SetAccess(Levels[Index]);
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("level"),Access()==EAccess::Off ? TEXT("off") : Access()==EAccess::Read ? TEXT("read") : TEXT("drive"));
            Row->SetBoolField(TEXT("held_before"),Held);
            Row->SetNumberField(TEXT("workers"),FLocalPipe::Workers.load());
            Row->SetBoolField(TEXT("manifest"),FPaths::FileExists(FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA")) /
                FString::Printf(TEXT("PawnWire/Sessions/%u.json"),FPlatformProcess::GetCurrentProcessId())));
            AccessSeen.Add(MakeShared<FJsonValueObject>(Row));
            if (Index+1<Levels.Num()) AccessStep(Levels,Index+1,Gap);
            return false;
        }),Gap);
    }

    FObject AccessFixture(const FString& Command)
    {
        const TCHAR* Line=FCommandLine::Get();
        if ((!FApp::IsUnattended() && !FParse::Param(Line,TEXT("PawnWireAttended"))) ||
            !FParse::Param(Line,TEXT("PawnWireTestHost")) || !GEditor) return Status(TEXT("denied"));
        const EAccess Launch=!FParse::Param(Line,TEXT("PawnWire")) ? EAccess::Off :
            FParse::Param(Line,TEXT("PawnWireDrive")) ? EAccess::Drive : EAccess::Read;
        if (Command==TEXT("access_bp_break") || Command==TEXT("access_bp_fix"))
            return Status(PawnWireBrokenBlueprint(Command==TEXT("access_bp_break")));
        auto* Settings=GetMutableDefault<ULevelEditorPlaySettings>();
        if (Command==TEXT("access_lab"))
        {
            if (!FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests"))) return Status(TEXT("denied"));
            ToggleLab();
        }
        else if (Command==TEXT("access_capture_off") || Command==TEXT("access_capture_restore"))
        {
            if (!FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests")) ||
                !FParse::Param(Line,TEXT("PawnWireScreenshots"))) return Status(TEXT("denied"));
            const bool Suspend=Command==TEXT("access_capture_off");
            if (Suspend==CaptureSuspended || Suspend!=FLiveCapture::Permitted()) return Status(TEXT("denied"));
            CaptureSuspended=Suspend;
            FLiveCapture::bAllowed=!Suspend;
        }
        else if (Command==TEXT("access_break_signal") || Command==TEXT("access_lost_world"))
        {
            if (!LabEnabled() || !HeldHere() || !FApp::IsUnattended() ||
                !FParse::Param(Line,TEXT("PawnWireFaultTests"))) return Status(TEXT("denied"));
            if (Command==TEXT("access_break_signal"))
                ObserveException(FBlueprintExceptionInfo(EBlueprintExceptionType::Breakpoint));
            else
            {
                Hold.Origin.Reset();
                ObserveHold();
            }
        }
        else if (Command==TEXT("access_cancel"))
        {
            // Simulate the delegate sequence, without asking the editor to stop an active Play.
            BeforePIEStart(false);
            PlayCancelled();
        }
        else if (Command==TEXT("access_late")) PlayStarted(false);
        else if (Command==TEXT("access_optional"))
        {
            OptionalProbe.Reset();
            FCapability C;
            C.Name=TEXT("test.optional");
            C.Kind=TEXT("fact");
            C.Args=TEXT("available:bool");
            C.Fields=TEXT("n:number");
            C.Query=[](UWorld&,const FFields& Args)->FFields{
                if (!Args->GetBoolField(TEXT("available"))) return {};
                auto Data=MakeShared<FJsonObject>();
                Data->SetNumberField(TEXT("n"),1);
                return Data;
            };
            if (!OptionalProbe.Add(MoveTemp(C))) return Status(TEXT("fixture_failed"));
        }
        else if (Command==TEXT("access_optional_off")) OptionalProbe.Reset();
        else if (Command==TEXT("access_interrupt"))
        {
            if (!LabEnabled() || !FApp::IsUnattended()) return Status(TEXT("denied"));
            FFixture Helper;
            Helper.Name=TEXT("test.interrupt");
            Helper.Args=TEXT("secret:string");
            Helper.Fields=TEXT("ready:bool");
            Helper.Execute=[](UWorld& W,const FFields&)->FFields{
                PawnWireFixture(&W,TEXT("destroy"));
                return {};
            };
            TestHelpers.Add(RegisterFixture(MoveTemp(Helper)));
        }
        else if (Command==TEXT("access_respawn") || Command==TEXT("access_travel"))
        {
            if (!LabEnabled() || !FApp::IsUnattended() || !World.IsValid() || World->GetNetMode()!=NM_Standalone)
                return Status(TEXT("denied"));
            if (Command==TEXT("access_travel"))
                UGameplayStatics::OpenLevel(World.Get(),FName(*UWorld::RemovePIEPrefix(World->GetOutermost()->GetName())));
            else
            {
                auto* PC=World->GetFirstPlayerController();
                if (!PC || PC->GetPawn() || !World->GetAuthGameMode()) return Status(TEXT("cannot_respawn"));
                World->GetAuthGameMode()->RestartPlayer(PC);
                if (!PC->GetPawn()) return Status(TEXT("respawn_failed"));
            }
        }
        else if (Command==TEXT("access_two_players"))
        {
            // In memory only, as a user's own choice would be. Never saved.
            if (!SavedPlayers) { Settings->GetPlayNumberOfClients(SavedPlayers); Settings->GetPlayNetMode(SavedNetMode); }
            Settings->SetPlayNumberOfClients(2);
            Settings->SetPlayNetMode(PIE_ListenServer);
        }
        else if (Command==TEXT("access_settings_restore"))
        {
            if (SavedPlayers) { Settings->SetPlayNumberOfClients(SavedPlayers); Settings->SetPlayNetMode(SavedNetMode); }
            SavedPlayers=0;
        }
        else if (Command==TEXT("access_cycle")) { AccessSeen.Reset(); AccessStep({EAccess::Off,Launch},0,2.f); }
        else if (Command==TEXT("access_five"))
        {
            TArray<EAccess> Levels;
            for (int32 I=0; I<5; ++I) Levels.Append({EAccess::Off,EAccess::Read,EAccess::Drive});
            Levels.Append({EAccess::Off,Launch});
            AccessSeen.Reset();
            AccessStep(MoveTemp(Levels),0,.4f);
        }
        else if (Command==TEXT("access_read")) { AccessSeen.Reset(); AccessStep({EAccess::Read},0,.5f); }
        else if (Command==TEXT("access_restore")) AccessStep({Launch},0,.5f);
        else if (Command==TEXT("access_block"))
            // Holds the game thread as a dialog would, for longer than a client waits.
            FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateLambda(
                [](float){ FPlatformProcess::Sleep(26.f); return false; }),.3f);
        else if (Command!=TEXT("access_seen")) return Status(TEXT("unknown_fixture_command"));
        auto R=Status(TEXT("ok"));
        R->SetBoolField(TEXT("launch_setup"),FParse::Param(Line,TEXT("PawnWireSetup")));
        R->SetStringField(TEXT("label"),AccessLabel().ToString());
        R->SetBoolField(TEXT("lab"),LabEnabled());
        R->SetArrayField(TEXT("steps"),AccessSeen);
        R->SetNumberField(TEXT("workers"),FLocalPipe::Workers.load());
        int32 Players=0; FString NetMode;
        ReadPlayers(*Settings,Players,NetMode);
        R->SetNumberField(TEXT("players"),Players);
        R->SetStringField(TEXT("net_mode"),NetMode);
        return R;
    }
