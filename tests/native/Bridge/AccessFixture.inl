// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside FPawnWireBridgeModule in the test host only. Changes live access the way the editor
// menu does, from a core ticker, so that a client can watch from outside. Used by tests/access_checks.py.
    TArray<TSharedPtr<FJsonValue>> AccessSeen;
    FRegistrations OptionalProbe;
    bool CaptureSuspended=false;
    bool RevokeDuringAxis=false, CheckAxisBeforeOpen=false;
    FDelegateHandle TrialEnd;
    bool TestedShutdown=false;

    void TrialShutdown(UWorld* Current,ELevelTick,float)
    {
        if (Live || !Run.Active || !Run.Inputs || Run.Inputs->World.Get()!=Current ||
            Run.Inputs->StopReason!=TEXT("access_off") || Run.Inputs->Dispatching ||
            Run.Inputs->AwaitingEvaluation() || !Run.Inputs->Valid()) return;
        FWorldDelegates::OnWorldTickEnd.Remove(TrialEnd);
        TrialEnd.Reset();
        // Exercise the same terminal path as shutdown without unloading a module in Play.
        TestedShutdown=Run.Inputs->Player->IsInputKeyDown(EKeys::W) &&
            Run.Inputs->Owner->GetRawKeyValue(EKeys::Gamepad_RightX)==.75f;
        for (int32 Attempt=0;Attempt<2;++Attempt)
        {
            EndBatch(TEXT("shutdown"));
            Finish(TEXT("shutdown"));
        }
        TestedShutdown &= !Run.Active;
    }
    bool CancelNextStart=false;
    int32 SavedPlayers=0;
    EPlayNetMode SavedNetMode=PIE_Standalone;

    void AccessStep(TArray<EAccess> Levels,int32 Index,float Gap)
    {
        FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateWeakLambda(GEditor,[this,Levels,Index,Gap](float)
        {
            // What the game held just before this step, then what the step left behind.
            const auto* PC=GEditor->PlayWorld ? GEditor->PlayWorld->GetFirstPlayerController() : nullptr;
            const bool Held=PC && PC->IsInputKeyDown(EKeys::W);
            const bool CheckAxis=CheckAxisBeforeOpen && PC && PC->PlayerInput;
            const float Axis=CheckAxis ? PC->PlayerInput->GetRawKeyValue(EKeys::Gamepad_RightX) : 0;
            CheckAxisBeforeOpen=false;
            SetAccess(Levels[Index]);
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("level"),Access()==EAccess::Off ? TEXT("off") : Access()==EAccess::Read ? TEXT("read") : TEXT("drive"));
            Row->SetBoolField(TEXT("held_before"),Held);
            if (CheckAxis) Row->SetNumberField(TEXT("axis_before"),Axis);
            Row->SetNumberField(TEXT("workers"),FLocalPipe::Workers.load());
            Row->SetBoolField(TEXT("manifest"),FPaths::FileExists(FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA")) /
                FString::Printf(TEXT("PawnWire/Sessions/%u.json"),FPlatformProcess::GetCurrentProcessId())));
            AccessSeen.Add(MakeShared<FJsonValueObject>(Row));
            if (Index+1<Levels.Num()) AccessStep(Levels,Index+1,Gap);
            return false;
        }),Gap);
    }

    // Stock 5.8 lacks PythonScriptingTools. Only these test conditions are configurable.
    TOptional<int32> PriorPush;
    TOptional<float> PriorCap;
    TMap<TWeakObjectPtr<UWorld>,float> PriorScales;

    FObject TrialSettings(const FString& Command)
    {
        if (!FApp::IsUnattended() || !FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) ||
            !bDrive || !bSetup) return Status(TEXT("denied"));
        auto R=Status(TEXT("ok"));
        if (Command==TEXT("access_push_0") || Command==TEXT("access_push_1") || Command==TEXT("access_push_restore"))
        {
            auto* Push=IConsoleManager::Get().FindConsoleVariable(TEXT("Net.IsPushModelEnabled"));
            if (!Push || GEditor->IsPlaySessionInProgress()) return Status(TEXT("denied"));
            if (!PriorPush.IsSet()) PriorPush=Push->GetInt();
            const bool Restore=Command==TEXT("access_push_restore");
            const int32 Value=Restore ? PriorPush.GetValue() : int32(Command.EndsWith(TEXT("_1")));
            Push->SetWithCurrentPriority(Value);
            if (Push->GetInt()!=Value) return Status(TEXT("setting_failed"));
            if (Restore) PriorPush.Reset();
            R->SetNumberField(TEXT("push"),Push->GetInt());
            return R;
        }

        auto* Cap=IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"));
        if (!Cap) return Status(TEXT("unavailable"));
        const bool Restore=Command==TEXT("access_timing_restore");
        const bool Half=Command==TEXT("access_timing_30_half") || Command==TEXT("access_timing_60_half");
        if (!Restore && !Half && Command!=TEXT("access_timing_30_normal") && Command!=TEXT("access_timing_60_normal"))
            return Status(TEXT("denied"));
        TArray<UWorld*> Levels;
        for (const FWorldContext& Context:GEditor->GetWorldContexts())
            if (Context.WorldType==EWorldType::PIE && Context.World()) Levels.Add(Context.World());
        if (!Restore && Levels.Num()<2) return Status(TEXT("denied"));
        if (!PriorCap.IsSet()) PriorCap=Cap->GetFloat();
        const float Rate=Restore ? PriorCap.GetValue() : (Command.Contains(TEXT("_30_")) ? 30.f : 60.f);
        Cap->SetWithCurrentPriority(Rate);
        bool Applied=Cap->GetFloat()==Rate;
        for (UWorld* Level:Levels)
        {
            if (Restore && !PriorScales.Contains(Level)) continue;
            if (!PriorScales.Contains(Level)) PriorScales.Add(Level,UGameplayStatics::GetGlobalTimeDilation(Level));
            const float Scale=Restore ? PriorScales.FindChecked(Level) : (Half ? .5f : 1.f);
            UGameplayStatics::SetGlobalTimeDilation(Level,Scale);
            Applied &= UGameplayStatics::GetGlobalTimeDilation(Level)==Scale;
        }
        if (Restore) { PriorScales.Reset(); PriorCap.Reset(); }
        if (!Applied) return Status(TEXT("setting_failed"));
        R->SetNumberField(TEXT("worlds"),Levels.Num());
        R->SetNumberField(TEXT("fps"),Cap->GetFloat());
        return R;
    }

    FRegistrations LabObservers;
    uint64 LabProbeToken=0;
    void RegisterLabProbe()
    {
        LabProbeToken=PawnWireLabProbe([this](int32 Slot)
        {
            if (!Lab || !LabCallback) return;
            if (Slot==7)
            {
                UnregisterLabDefinition(LabProbeToken);
                RegisterLabProbe(); // Same name, different provider generation.
            }
            // The access callback invalidates cleanup even if the grant looks valid again.
            if (Slot==10 && Lab->Draining) StopLab(TEXT("access_changed"));
            // Cross the real deadline inside Release without stalling the game thread.
            if (Slot==8 && Lab->Draining) Lab->Until=FPlatformTime::Seconds()-1.;
        });
    }
    bool OwnershipRegistered=false;
    FObject OwnershipControl(bool Read)
    {
        if (!FApp::IsUnattended() || !FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) ||
            !bDrive || !World.IsValid() || World.Get()!=GEditor->PlayWorld || Batch.Result)
            return Status(TEXT("denied"));
        if (Read)
        {
            auto Trace=PawnWireOwnershipRead(*World.Get());
            return Trace ? Trace : Status(TEXT("missing_trial"));
        }
        if (!LabEnabled()) return SetupDisabled();
        if (!OwnershipRegistered)
        {
            for (const TCHAR* Suffix:{TEXT("spawn"),TEXT("remove"),TEXT("reset")})
            {
                FFixture Helper;
                Helper.Name=FString(TEXT("trial."))+Suffix;
                Helper.Args=TEXT("mode:string");
                Helper.Fields=TEXT("ready:bool");
                Helper.Execute=[this](UWorld& W,const FFields& Args)->FFields
                {
                    if (!LabEnabled() || !Batch.Result || &W!=World.Get()) return {};
                    const FString Mode=Args->GetStringField(TEXT("mode"));
                    const auto Receipt=Batch.Result;
                    const bool Ok=PawnWireOwnershipRun(W,Mode,[&]{
                        if (Mode==TEXT("revoke")) ToggleLab();
                        return Field(Receipt,TEXT("status"))+
                            (PendingCollect && Pipe->Connected() ? TEXT("_blocked") : TEXT(""));
                    });
                    if (!Ok) return {};
                    auto Data=MakeShared<FJsonObject>();
                    Data->SetBoolField(TEXT("ready"),true);
                    return Data;
                };
                auto Id=RegisterFixture(MoveTemp(Helper));
                if (!Id) return Status(TEXT("registration_failed"));
                TestHelpers.Add(Id);
            }
            FCapability Observer;
            Observer.Name=TEXT("test.lab_meshes");
            Observer.Kind=TEXT("fact");
            Observer.Fields=TEXT("meshes:number,instances:number,originals:bool,live:bool,guard:string");
            Observer.Query=[](UWorld& W,const FFields&){ return PawnWireLabMeshes(W); };
            if (!LabObservers.Add(MoveTemp(Observer))) return Status(TEXT("registration_failed"));
            RegisterLabProbe();
            if (!LabProbeToken) return Status(TEXT("registration_failed"));
            OwnershipRegistered=true;
        }
        return Status(TEXT("ok"));
    }
    FObject AccessFixture(const FString& Command)
    {
        const TCHAR* Line=FCommandLine::Get();
        if ((!FApp::IsUnattended() && !FParse::Param(Line,TEXT("PawnWireAttended"))) ||
            !FParse::Param(Line,TEXT("PawnWireTestHost")) || !GEditor) return Status(TEXT("denied"));
        if (Command==TEXT("access_lab_shutdown") && Lab && !LabCallback && LabProbeToken &&
            FApp::IsUnattended() && FParse::Param(Line,TEXT("PawnWireFaultTests")))
        {
            // Run the terminal path twice without unloading code in the editor.
            for (int32 Attempt=0;Attempt<2;++Attempt)
            {
                EndBatch(TEXT("shutdown"));
                Finish(TEXT("shutdown"));
                PumpLab(true);
            }
            return Status(TEXT("ok"));
        }
        if (Command==TEXT("access_lab_counts") && LabProbeToken && FApp::IsUnattended())
            return PawnWireLabCounts();
        if (Command==TEXT("access_ownership")) return OwnershipControl(false);
        if (Command==TEXT("access_ownership_read")) return OwnershipControl(true);
        if (Command.StartsWith(TEXT("access_warm_")))
        {
            if (!bDrive || !FApp::IsUnattended() || FParse::Param(Line,TEXT("PawnWireAttended")) ||
                !FParse::Param(Line,TEXT("PawnWireFaultTests")) || !FParse::Param(Line,TEXT("PawnWireBenchmark")) ||
                !FParse::Param(Line,TEXT("PawnWireLocalReset"))) return Status(TEXT("denied"));
            return Status(PawnWireWarmControl(Command));
        }
        if (Command.StartsWith(TEXT("access_push_")) || Command.StartsWith(TEXT("access_timing_")))
            return TrialSettings(Command);
        const EAccess Launch=!FParse::Param(Line,TEXT("PawnWire")) ? EAccess::Off :
            FParse::Param(Line,TEXT("PawnWireDrive")) ? EAccess::Drive : EAccess::Read;
        if (Command==TEXT("access_bp_break") || Command==TEXT("access_bp_fix"))
            return Status(PawnWireBrokenBlueprint(Command==TEXT("access_bp_break")));
        auto* Settings=GetMutableDefault<ULevelEditorPlaySettings>();
        if (Command==TEXT("access_cancel_next"))
        {
            if (!FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests")) ||
                !bDrive || GEditor->IsPlaySessionInProgress()) return Status(TEXT("denied"));
            CancelNextStart=true;
        }
        else if (Command==TEXT("access_lab"))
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
        else if (Command==TEXT("access_semicolon") || Command==TEXT("access_restore_semicolon"))
        {
            if (!bDrive || !FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests")))
                return Status(TEXT("denied"));
            const auto* PC=GEditor->PlayWorld ? GEditor->PlayWorld->GetFirstPlayerController() : nullptr;
            if (!PC || !PC->PlayerInput) return Status(TEXT("no_player"));
            // Only mute this PIE player's stock debug camera binding for the key sweep.
            static TWeakObjectPtr<UPlayerInput> Muted;
            for (auto& Binding:PC->PlayerInput->DebugExecBindings)
                if (Binding.Key==EKeys::Semicolon && Binding.Command==TEXT("ToggleDebugCamera"))
                {
                    if (Command==TEXT("access_semicolon") && !Binding.bDisabled)
                    {
                        Muted=PC->PlayerInput;
                        Binding.bDisabled=true;
                    }
                    else if (Command==TEXT("access_restore_semicolon") && Muted.Get()==PC->PlayerInput)
                    {
                        Binding.bDisabled=false;
                        Muted.Reset();
                    }
                    break;
                }
            return Status(TEXT("ok"));
        }
        else if (Command==TEXT("access_input_names"))
        {
            // Every key name which `inputs` accepts, asked of the real schedule one name at a time.
            TArray<FKey> Keys;
            EKeys::GetAllKeys(Keys);
            FValues Buttons, Axes;
            for (const FKey& Key : Keys)
            {
                const FString Name=Key.GetFName().ToString();
                auto Accepts=[&Name](bool Axis)
                {
                    auto Control=MakeShared<FJsonObject>();
                    Control->SetStringField(TEXT("key"),Name);
                    Control->SetNumberField(TEXT("start"),0);
                    Control->SetNumberField(TEXT("ticks"),1);
                    if (Axis) Control->SetNumberField(TEXT("value"),0);
                    auto Request=MakeShared<FJsonObject>();
                    Request->SetNumberField(TEXT("ticks"),1);
                    FValues One;
                    One.Add(MakeShared<FJsonValueObject>(Control));
                    Request->SetArrayField(TEXT("controls"),One);
                    return FInputSchedule().Compile(Request).IsEmpty();
                };
                if (Accepts(false)) Buttons.Add(MakeShared<FJsonValueString>(Name));
                else if (Accepts(true)) Axes.Add(MakeShared<FJsonValueString>(Name));
            }
            auto Names=Status(TEXT("ok"));
            Names->SetArrayField(TEXT("buttons"),Buttons);
            Names->SetArrayField(TEXT("axes"),Axes);
            return Names;
        }
        else if (Command==TEXT("access_down_keys"))
        {
            TArray<FKey> Keys;
            EKeys::GetAllKeys(Keys);
            const auto* PC=GEditor->PlayWorld ? GEditor->PlayWorld->GetFirstPlayerController() : nullptr;
            if (!PC || !PC->PlayerInput) return Status(TEXT("no_player"));
            FValues Down;
            for (const FKey& Key : Keys)
                if (!Key.IsAnalog() && Key!=EKeys::AnyKey && PC->IsInputKeyDown(Key))
                    Down.Add(MakeShared<FJsonValueString>(Key.GetFName().ToString()));
            auto State=Status(TEXT("ok"));
            State->SetArrayField(TEXT("down"),Down);
            return State;
        }
        else if (Command==TEXT("access_input_state"))
        {
            if (!bDrive || !FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests")))
                return Status(TEXT("denied"));
            const auto* PC=GEditor->PlayWorld ? GEditor->PlayWorld->GetFirstPlayerController() : nullptr;
            if (!PC || !PC->PlayerInput) return Status(TEXT("no_player"));
            auto State=Status(TEXT("ok"));
            State->SetBoolField(TEXT("held"),PC->IsInputKeyDown(EKeys::W));
            State->SetNumberField(TEXT("axis"),PC->PlayerInput->GetRawKeyValue(EKeys::Gamepad_RightX));
            return State;
        }
        else if (Command==TEXT("access_wrong_device"))
        {
            if (!bDrive || !FApp::IsUnattended() || !FParse::Param(Line,TEXT("PawnWireFaultTests")) ||
                !Run.Active || !Run.Inputs || !Run.Inputs->Valid()) return Status(TEXT("denied"));
            // A copy keeps the real assignment and all original cleanup state intact.
            auto Probe=*Run.Inputs;
            Probe.Device=FInputDeviceId::CreateFromInternalId(Probe.Device.GetId()==0 ? 1 : 0);
            bool Sent=false;
            const FString Why=Probe.Step(Tick,.016f,[&Sent]{Sent=true;});
            return Status(!Sent && Why==TEXT("input_route_lost") ? TEXT("ok") : TEXT("unexpected_route"));
        }
        else if (Command==TEXT("access_axis_revoke") || Command==TEXT("access_axis_shutdown"))
        {
            if (!bDrive || Launch!=EAccess::Drive || !FApp::IsUnattended() ||
                !FParse::Param(Line,TEXT("PawnWireFaultTests"))) return Status(TEXT("denied"));
            AccessSeen.Reset();
            if (TrialEnd.IsValid()) return Status(TEXT("busy"));
            TestedShutdown=false;
            if (Command==TEXT("access_axis_shutdown"))
                TrialEnd=FWorldDelegates::OnWorldTickEnd.AddRaw(this,&FPawnWireBridgeModule::TrialShutdown);
            RevokeDuringAxis=CheckAxisBeforeOpen=true;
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
        R->SetBoolField(TEXT("shutdown_tested"),TestedShutdown);
        R->SetNumberField(TEXT("workers"),FLocalPipe::Workers.load());
        int32 Players=0; FString NetMode;
        ReadPlayers(*Settings,Players,NetMode);
        R->SetNumberField(TEXT("players"),Players);
        R->SetStringField(TEXT("net_mode"),NetMode);
        return R;
    }
