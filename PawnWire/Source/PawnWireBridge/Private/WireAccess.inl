// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside FPawnWireBridgeModule. Turns live access on and off while the editor runs,
// and starts and stops Play for a connected client.
    enum class EAccess { Off, Read, Drive };

    EAccess Access() const { return !Live ? EAccess::Off : bDrive ? EAccess::Drive : EAccess::Read; }

    bool bLab=false;
    bool LabEnabled() const { return bDrive && bLab; }
    bool SetupEnabled() const { return bSetup || LabEnabled(); }

    void ToggleLab()
    {
        if (!bDrive) return;
        bLab=!bLab;
        if (!bLab)
        {
            LoseHold(TEXT("lab_disabled"));
            EndBatch(TEXT("lab_disabled"));
            Finish(TEXT("lab_disabled"));
            if (!bSetup) Peers.Stop(TEXT("lab_disabled"));
        }
        NotifyAccess();
    }

    FObject SetupDisabled() const
    {
        auto R=Status(TEXT("setup_disabled"));
        R->SetStringField(TEXT("fix"),TEXT("Ask the developer to enable Tools > PawnWire > Live access > Lab mode under Play and control."));
        return R;
    }

    void DescribeGrants(const FObject& R) const
    {
        R->SetBoolField(TEXT("lab"),LabEnabled());
        R->SetBoolField(TEXT("legacy_setup"),bSetup);
    }

    bool OpenAccess(EAccess Level)
    {
        // A stopped pipe cannot start again, so each opening has its own.
        auto Next=MakeUnique<FLocalPipe>();
        if (!Next->Start()) return false;
        Pipe=MoveTemp(Next);
        Live=true;
        bDrive=Level==EAccess::Drive;
        bSetup=bDrive && FParse::Param(FCommandLine::Get(), TEXT("PawnWireSetup"));
        Errors.Restart();
        Errors.Listen();
        Peers.ErrorHistory=&Errors;
        UE_LOG(LogTemp, Display, TEXT("PawnWire: local session ready (drive=%d setup=%d pixels=%d)"), bDrive,bSetup,FLiveCapture::Permitted());
        return true;
    }

    void CloseAccess(const TCHAR* Reason)
    {
        if (!Live) return;
        // The plan and the run end first, so that held input is let go before the client is dropped.
        LoseHold(Reason);
        EndBatch(Reason);
        Finish(Reason);
        Peers.Stop(Reason);
        Menu.Reset();
        PendingCollect=PeerCollect=AwaitingCapture=false;
        if (CaptureJob.IsValid())
        {
            CaptureJob.Wait();
            if (auto* Record=Receipts.Find(CaptureId))
            {
                FObject Result=CaptureJob.Get();
                Result->SetStringField(TEXT("id"),CaptureId);
                Record->Result=Result;
            }
            CaptureJob=TFuture<FObject>();
            CaptureId.Reset();
        }
        Pipe->Disconnect();
        Pipe->Stop();
        Live=bDrive=bSetup=bLab=false;
        Peers.ErrorHistory=nullptr;
        Errors.Close();
        UE_LOG(LogTemp, Display, TEXT("PawnWire: live access off (%s)"), Reason);
    }

    // What the editor menu calls. Nothing a client can send reaches it.
    void SetAccess(EAccess Level)
    {
        if (Level==Access()) return;
        CloseAccess(Level==EAccess::Off ? TEXT("access_off") : TEXT("access_changed"));
        if (Level!=EAccess::Off && !OpenAccess(Level))
            return Notify(TEXT("PawnWire could not open live access. Check the Output Log."));
        NotifyAccess();
    }

    void NotifyAccess() const
    {
        const FString Shots=FLiveCapture::Permitted() ? TEXT(" Screenshots of the game view are allowed.") :
            TEXT(" Screenshots are not allowed.");
        if (Access()==EAccess::Off) Notify(TEXT("PawnWire live access is off."));
        else if (Access()==EAccess::Read)
            Notify(TEXT("PawnWire live access: Read only. Local agents can read this Play session.")+Shots);
        else Notify(FString(TEXT("PawnWire live access: Play and control. Local agents can start Play, stop it and send input."))+
            (bLab ? TEXT(" Lab mode on.") : TEXT(" Lab mode off."))+
            (bSetup ? TEXT(" Launch setup enabled.") : TEXT(" Launch setup off."))+Shots);
    }

    static void Notify(const FString& Text)
    {
        if (!FSlateApplication::IsInitialized()) return;
        FNotificationInfo Info(FText::FromString(Text));
        Info.bFireAndForget=true;
        Info.bAllowThrottleWhenFrameRateIsLow=false;
        Info.ExpireDuration=5;
        FSlateNotificationManager::Get().AddNotification(Info);
    }

    FText AccessLabel() const
    {
        const bool Active=HeldHere() && Hold.Lost.IsEmpty() && Hold.WorldKey==WorldId &&
            Hold.Play==LastPlay && Hold.Subject==Target && World->bDebugPauseExecution &&
            InPlay && LabEnabled() && GEditor && GEditor->PlayWorld==World.Get() && !World->bIsTearingDown;
        return FText::FromString(Active ? TEXT("Live access (Lab hold - use Resume or Stop)") : TEXT("Live access"));
    }

    void RegisterAccessMenu()
    {
        FToolMenuOwnerScoped Owner(this);
        auto* Tools=UToolMenus::Get()->ExtendMenu(TEXT("LevelEditor.MainMenu.Tools"));
        auto& Section=Tools->FindOrAddSection(TEXT("PawnWire"),FText::FromString(TEXT("PawnWire")));
        Section.AddSubMenu(TEXT("PawnWireLiveAccess"),TAttribute<FText>::CreateRaw(this,&FPawnWireBridgeModule::AccessLabel),
            FText::FromString(TEXT("What local agents may do with Play. Off again when the editor closes.")),
            FNewToolMenuDelegate::CreateRaw(this,&FPawnWireBridgeModule::AccessMenu));
    }

    void AccessMenu(UToolMenu* Sub)
    {
        const struct { EAccess Level; const TCHAR* Name; const TCHAR* Label; const TCHAR* Tip; } Choices[]={
            {EAccess::Off,TEXT("Off"),TEXT("Off"),TEXT("No local agent can connect.")},
            {EAccess::Read,TEXT("Read"),TEXT("Read only"),TEXT("Local agents can read the Play session. No input, no Play or Stop.")},
            {EAccess::Drive,TEXT("Drive"),TEXT("Play and control"),TEXT("Local agents can also start and stop Play and send input.")}};
        auto& Levels=Sub->AddSection(TEXT("PawnWireLevels"));
        for (const auto& Choice:Choices)
        {
            const EAccess Level=Choice.Level;
            Levels.AddMenuEntry(Choice.Name,FText::FromString(Choice.Label),FText::FromString(Choice.Tip),FSlateIcon(),
                FUIAction(FExecuteAction::CreateLambda([this,Level]{ SetAccess(Level); }),FCanExecuteAction(),
                    FIsActionChecked::CreateLambda([this,Level]{ return Access()==Level; })),
                EUserInterfaceActionType::RadioButton);
        }
        if (bDrive)
        {
            auto& Setup=Sub->AddSection(TEXT("PawnWireSetup"),
                FText::FromString(bSetup ? TEXT("Launch setup enabled (-PawnWireSetup)") : TEXT("Launch setup off")));
            Setup.AddMenuEntry(TEXT("Lab"),FText::FromString(TEXT("Lab mode")),
                FText::FromString(TEXT("Allow local agents to change Play, run project fixtures and simulate network conditions. Game code can save changes.")),
                FSlateIcon(),FUIAction(FExecuteAction::CreateRaw(this,&FPawnWireBridgeModule::ToggleLab),
                    FCanExecuteAction(),FIsActionChecked::CreateRaw(this,&FPawnWireBridgeModule::LabEnabled)),
                EUserInterfaceActionType::ToggleButton);
        }
        Sub->AddSection(TEXT("PawnWireScreenshots")).AddMenuEntry(TEXT("Screenshots"),
            FText::FromString(TEXT("Allow screenshots")),
            FText::FromString(TEXT("Agents may save pictures of the game view. Never the desktop or the editor.")),FSlateIcon(),
            FUIAction(FExecuteAction::CreateLambda([this]{ FLiveCapture::bAllowed=!FLiveCapture::bAllowed; NotifyAccess(); }),
                FCanExecuteAction(),FIsActionChecked::CreateLambda([]{ return FLiveCapture::Permitted(); })),
            EUserInterfaceActionType::ToggleButton);
    }

    // An editor behind another window slows to a few frames a second. Not while a client is connected.
    bool ClientConnected() const { return Live && Pipe->Connected(); }

    FDelegateHandle ThrottleHandle, MenuHandle;

    void BindEditor()
    {
        if (!GIsEditor || !GEditor) return;
        FEditorDelegates::PostPIEStarted.AddRaw(this,&FPawnWireBridgeModule::PlayStarted);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 9, 0)
        UE::Editor::PIE::OnStartupFailed.AddRaw(this,&FPawnWireBridgeModule::PlayFailed);
#endif
        FEditorDelegates::CancelPIE.AddRaw(this,&FPawnWireBridgeModule::PlayCancelled);
        FEditorDelegates::ShutdownPIE.AddRaw(this,&FPawnWireBridgeModule::PlayEnded);
        auto Throttle=UEditorEngine::FShouldDisableCPUThrottling::CreateRaw(this,&FPawnWireBridgeModule::ClientConnected);
        ThrottleHandle=Throttle.GetHandle();
        GEditor->ShouldDisableCPUThrottlingDelegates.Add(MoveTemp(Throttle));
        if (!IsRunningCommandlet())
            MenuHandle=UToolMenus::RegisterStartupCallback(FSimpleMulticastDelegate::FDelegate::CreateRaw(
                this,&FPawnWireBridgeModule::RegisterAccessMenu));
    }

    void UnbindEditor()
    {
        if (!GIsEditor) return;
        FEditorDelegates::PostPIEStarted.RemoveAll(this);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 9, 0)
        UE::Editor::PIE::OnStartupFailed.RemoveAll(this);
#endif
        FEditorDelegates::CancelPIE.RemoveAll(this);
        FEditorDelegates::ShutdownPIE.RemoveAll(this);
        if (UObjectInitialized() && IsValid(GEditor))
            GEditor->ShouldDisableCPUThrottlingDelegates.RemoveAll(
                [this](const UEditorEngine::FShouldDisableCPUThrottling& D){ return D.GetHandle()==ThrottleHandle; });
        if (MenuHandle.IsValid()) UToolMenus::UnRegisterStartupCallback(MenuHandle);
        if (UObjectInitialized()) UToolMenus::UnregisterOwner(this);
    }

    // Play. PawnWire stops only what it started, unless the caller asks for any.
    bool bPlayMine=false;       // PawnWire asked for the current or the queued Play.
    bool bPlayAsked=false;      // Asked for and not started yet.
    FString PlayFailure;        // Why the last Play that PawnWire asked for did not start.
    int32 PlayPlayers=1;
    FString PlayNetMode;
    FString PlayServer;         // listen or dedicated, when the caller chose a multiplayer session.

    // A pending start is not a new Play. A rebind, travel or access change
    // never advances the editor's session clock. Never erase an early write.
    bool Preparing=false, InPlay=false, Unconfirmed=false;
    double LastPlay=0;
    uint64 Writes=0, BeforeWrites=0;

    void BeforePIEStart(bool)
    {
        if (Live) Errors.Restart();
        if (InPlay || Preparing) return;
        Preparing=true;
        BeforeWrites=Writes;
    }

    void PlayStarted(const bool)
    {
        bPlayAsked=false;
        PlayFailure.Reset();
        const auto Info=GEditor->GetPlayInEditorSessionInfo();
        const double Start=Info ? Info->PlayRequestStartTime : 0;
        if (!InPlay)
        {
            Unconfirmed=!Preparing || Start<=LastPlay;
            if (!Unconfirmed && Writes==BeforeWrites) bModified=FixtureModified=false;
            LastPlay=FMath::Max(LastPlay,Start);
            InPlay=true;
        }
        Preparing=false;
    }
    void PlayFailed(const FText& Why)
    {
        Preparing=false;
        if (!bPlayAsked) return;
        PlayFailure=Why.ToString().Left(256);
        bPlayAsked=bPlayMine=false;
    }
    // Also sent at the end of every ordinary Stop, so it counts only while a start is pending.
    void PlayCancelled() { PlayFailed(FText::FromString(TEXT("The editor cancelled the Play request."))); }
    void PlayEnded(const bool)
    {
        Hold={};
        InPlay=false;
        PlayFailed(FText::FromString(TEXT("Play ended before it had started.")));
        bPlayMine=false;
    }

    const TCHAR* PlayState() const
    {
        if (GEditor && GEditor->PlayWorld)
            return GEditor->ShouldEndPlayMap() ? TEXT("stopping") : bPlayAsked ? TEXT("starting") : TEXT("playing");
        return GEditor && GEditor->IsPlaySessionInProgress() ? TEXT("starting") : TEXT("none");
    }

    static void ReadPlayers(const ULevelEditorPlaySettings& Settings,int32& Players,FString& NetMode)
    {
        Settings.GetPlayNumberOfClients(Players);
        EPlayNetMode Mode=PIE_Standalone;
        Settings.GetPlayNetMode(Mode);
        NetMode=Mode==PIE_ListenServer ? TEXT("listen_server") : Mode==PIE_Client ? TEXT("client") : TEXT("standalone");
    }

    FObject PlayRow(const FString& Code)
    {
        auto R=Status(Code);
        R->SetStringField(TEXT("state"),PlayState());
        R->SetBoolField(TEXT("mine"),bPlayMine);
        int32 Players=PlayPlayers;
        FString NetMode=PlayNetMode;
        if (!bPlayMine) ReadPlayers(*GetDefault<ULevelEditorPlaySettings>(),Players,NetMode);
        R->SetNumberField(TEXT("players"),Players);
        R->SetStringField(TEXT("net_mode"),NetMode);
        if (bPlayMine && !PlayServer.IsEmpty()) R->SetStringField(TEXT("server"),PlayServer);
        return R;
    }

    // UE 5.8 has no OnStartupFailed. Clear a vanished request even if nobody polls status,
    // before a later external Play can be mistaken for a session PawnWire started.
    void CheckPendingPlay()
    {
        if ((bPlayAsked || Preparing) && GIsEditor && GEditor && !GEditor->PlayWorld &&
            !GEditor->IsPlaySessionInProgress()) // Includes a queued start.
            PlayFailed(FText::FromString(TEXT("The Play request did not start.")));
    }

    FObject PlayCommand(const FObject& Q)
    {
        const FString Action=Field(Q,TEXT("action"));
        if (!GIsEditor || !GEditor) return Status(TEXT("editor_required"));
        CheckPendingPlay();
        if (Action==TEXT("status"))
        {
            auto R=PlayRow(TEXT("ok"));
            if (!PlayFailure.IsEmpty()) R->SetStringField(TEXT("failure"),PlayFailure);
            return R;
        }
        if (Action!=TEXT("start") && Action!=TEXT("stop")) return Status(TEXT("unsupported_action"));
        if (!bDrive) return Status(TEXT("read_only"));
        return Action==TEXT("start") ? PlayStart(Q) : PlayStop(Q);
    }

    FObject PlayStart(const FObject& Q)
    {
        if (GEditor->PlayWorld || GEditor->IsPlaySessionInProgress()) return PlayRow(TEXT("already_playing"));
        // The editor would stop on a dialog for these, and only the user may answer it.
        FValues Broken;
        int32 Count=0;
        for (TObjectIterator<UBlueprint> It; It; ++It)
        {
            const UBlueprint* Blueprint=*It;
            if (!IsValid(Blueprint) || Blueprint->HasAnyFlags(RF_ClassDefaultObject) || Blueprint->Status!=BS_Error ||
                Blueprint->GetOutermost()->HasAnyPackageFlags(PKG_ForDiffing)) continue;
            ++Count;
            if (Broken.Num()<8) Broken.Add(MakeShared<FJsonValueString>(Blueprint->GetName().Left(128)));
        }
        if (Count)
        {
            auto R=Status(TEXT("blueprint_errors"));
            R->SetArrayField(TEXT("blueprints"),Broken);
            R->SetNumberField(TEXT("count"),Count);
            return R;
        }
        bool Single=false;
        Q->TryGetBoolField(TEXT("single"),Single);
        // A multiplayer session needs both, so that neither is guessed from the user's settings.
        const bool Multiple=Q->HasField(TEXT("players")) || Q->HasField(TEXT("server"));
        const FString Server=Field(Q,TEXT("server"));
        double Count_=0;
        if (Multiple && (Single || !Q->TryGetNumberField(TEXT("players"),Count_) || Count_<1 || Count_>4 ||
            Count_!=int32(Count_) || (Server!=TEXT("listen") && Server!=TEXT("dedicated"))))
            return Status(TEXT("invalid_players"));
        FRequestPlaySessionParams Params;
        Params.DestinationSlateViewport=
            FModuleManager::LoadModuleChecked<FLevelEditorModule>(TEXT("LevelEditor")).GetFirstActiveViewport();
        const ULevelEditorPlaySettings* Settings=GetDefault<ULevelEditorPlaySettings>();
        if (Single || Multiple)
        {
            // A copy. The user's own settings stay as they are.
            auto* Copy=DuplicateObject<ULevelEditorPlaySettings>(Settings,GetTransientPackage());
            // A dedicated server starts by itself for PIE_Client, in the same process.
            Copy->SetPlayNetMode(Single ? PIE_Standalone : Server==TEXT("listen") ? PIE_ListenServer : PIE_Client);
            Copy->SetPlayNumberOfClients(Single ? 1 : int32(Count_));
            Copy->SetRunUnderOneProcess(true);
            Copy->bLaunchSeparateServer=false;
            Params.EditorPlaySettings=Copy;
            Settings=Copy;
        }
        PlayServer=Multiple ? Server : FString();
        ReadPlayers(*Settings,PlayPlayers,PlayNetMode);
        PlayFailure.Reset();
        GEditor->RequestPlaySession(Params);
        // The editor starts it on a later frame, so this is remembered until an event answers.
        bPlayMine=bPlayAsked=true;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (CancelNextStart)
        {
            CancelNextStart=false;
            GEditor->CancelRequestPlaySession();
        }
#endif
        return PlayRow(TEXT("requested"));
    }

    FObject PlayStop(const FObject& Q)
    {
        const bool Queued=GEditor->IsPlaySessionRequestQueued();
        if (!GEditor->PlayWorld && !Queued) return PlayRow(TEXT("not_playing"));
        bool Any=false;
        Q->TryGetBoolField(TEXT("any"),Any);
        if (!bPlayMine && !Any) return PlayRow(TEXT("started_elsewhere"));
        if (GEditor->PlayWorld) GEditor->RequestEndPlayMap();
        else
        {
            bPlayAsked=bPlayMine=false;
            GEditor->CancelRequestPlaySession();
        }
        return PlayRow(TEXT("requested"));
    }
