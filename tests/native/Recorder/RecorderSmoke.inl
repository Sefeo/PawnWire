// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnTrial.inl"

// NullRHI can exercise the activation delegate, but cannot render the effect.
bool FRecorder::FirstInputFX(ACharacter* Pawn,bool Capture)
{
    auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
    if (!Pawn || !Class) return false;
    auto* View=Pawn->GetWorld()->GetGameViewport();
    if (!View || !View->Viewport) return false;
    auto Probe=MakeUnique<FRecorder>();
    FHistoryProfile Policy;
    Policy.Values.FindChecked(TEXT("fx"))=Capture ? TEXT("standard") : TEXT("off");
    Probe->ApplyProfile(Policy);
    Probe->Enter(Pawn->GetWorld(),TEXT("fx_test"),Pawn,0);
    auto* FX=NewObject<UFXSystemComponent>(Pawn,Class,NAME_None,RF_Transient);
    FX->SetAutoActivate(false);
    FX->SetupAttachment(Pawn->GetRootComponent());
    FX->RegisterComponent();
    int32 Live=0,Stored=0;
    auto Activated=[](const FObservation& E){
        return E.Track==TEXT("fx") && E.Kind==TEXT("activated") && E.Source==TEXT("callback");
    };
    Probe->OnEvidence=[&](const FObservation& E){ if (Activated(E)) ++Live; };
    const auto Handler=View->OnInputKey().AddLambda([FX](const FInputKeyEventArgs& Args){
        if (Args.Key==EKeys::J && Args.Event==IE_Pressed) FX->UActorComponent::Activate(true);
    });
    Probe->PrepareEvidence();
    for (auto Event:{IE_Pressed,IE_Released})
        View->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::J,Event,Event==IE_Pressed ? 1.f : 0.f,
            1,IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(),false,View->Viewport));
    View->OnInputKey().Remove(Handler);
    int32 Rows=0;
    for (const auto& E:Probe->Current->Rows)
    {
        if (E.Track==TEXT("fx")) ++Rows;
        if (Activated(E)) ++Stored;
    }
    const bool Passed=Live==1 && Stored==int32(Capture) && (Capture || !Rows) && !Probe->Drops;
    UE_LOG(LogTemp,Display,TEXT("PW_FIRST_FX capture=%d live=%d stored=%d rows=%d drops=%lld"),
        Capture,Live,Stored,Rows,Probe->Drops);
    Probe->OnEvidence=nullptr;
    Probe->Shutdown();
    FX->DestroyComponent();
    return Passed;
}

// Standalone acceptance test, no IPC, gameplay profile or asset changes.
void FRecorder::Smoke()
{
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWirePawnTrial"))) return PawnTrial();
    static FRegistrations Fixtures;
    static int Calls=0;
    static double Start = 0;
    static int Stage = 0;
    static TWeakObjectPtr<UPawnWireTestBlocker> Gate;
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireCostTrial")))
    {
        // The control arm has no recorder world or active observation hooks.
        UWorld* W=GEngine && GEngine->GameViewport ? GEngine->GameViewport->GetWorld() : nullptr;
        auto* PC=W ? W->GetFirstPlayerController() : nullptr;
        auto* Character=PC ? PC->GetCharacter() : nullptr;
        if (!Character || Stage==3) return;
        static int32 Hz=60, Seconds=60, Frame=0;
        static bool LongRecord=false;
        struct FPoint { double Game,Wait,Wall; int64 Queue; FVector Pos; };
        static TArray<FPoint> Points;
        static double Last=0;
        if (!Stage)
        {
            FParse::Value(FCommandLine::Get(),TEXT("PawnWireTrialHz="),Hz);
            FParse::Value(FCommandLine::Get(),TEXT("PawnWireTrialSeconds="),Seconds);
            Hz=FMath::Clamp(Hz,30,120);
            Seconds=FMath::Clamp(Seconds,60,1200);
            Points.Reserve(Hz*Seconds);
            LongRecord=FParse::Param(FCommandLine::Get(),TEXT("PawnWireTrialManual"));
            EveryTick(FParse::Param(FCommandLine::Get(),TEXT("PawnWireTickSmoke")));
            Fixtures.AddCaptureReport(TEXT("test.pulse"),[this](const AActor&){
                auto Data=MakeShared<FJsonObject>();
                Data->SetBoolField(TEXT("pulse"),Tick%20==0);
                return Data;
            },TEXT("Character"),[this](const UWorld&,bool&)->const AActor* {return Player.Get();});
            Frame=-10*Hz;
            ++Stage;
        }
        const double Now=Clock();
        if(Stage==1)
        {
            if(Frame>0) Points.Add(FPoint{FPlatformTime::ToMilliseconds(GGameThreadTime),
                FPlatformTime::ToMilliseconds(GGameThreadWaitTime),1000*(Now-Last),Writer.Queued(),Character->GetActorLocation()});
            Last=Now;
            if(Frame==Hz*Seconds) { Stage=2; return; }
            if(Frame>=0)
            {
                const int32 Offset=Frame%(60*Hz);
                const int32 Phase=Offset/Hz;
                if(Phase%10<4) Character->AddMovementInput(FVector::ForwardVector,Phase%10<2 ? 1.f : -1.f);
                if(Offset==5*Hz && LongRecord)
                {
                    if(!InPlay()) Enter(W,TEXT("trial"),Character,Frame);
                    Toggle();
                }
                if(Offset==45*Hz && CanSave()) Save();
                if(Offset==55*Hz && Recording()) Toggle();
            }
            ++Frame;
        }
        else if(!Pending)
        {
            Fixtures.Reset();
            FString Csv=TEXT("frame,game_ms,wait_ms,wall_ms,queue_bytes,x,y,z\n");
            for(int32 I=0;I<Points.Num();++I)
            {
                const auto& P=Points[I];
                Csv+=FString::Printf(TEXT("%d,%.6f,%.6f,%.6f,%lld,%.2f,%.2f,%.2f\n"),
                    I,P.Game,P.Wait,P.Wall,P.Queue,P.Pos.X,P.Pos.Y,P.Pos.Z);
            }
            const FString Path=FPaths::ProjectSavedDir()/TEXT("PawnWireTrial.csv");
            if(FFileHelper::SaveStringToFile(Csv,*Path,FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
                UE_LOG(LogTemp,Display,TEXT("PW_TRIAL frames=%d queued=%lld"),Points.Num(),Writer.Queued());
            Stage=3;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (!Player.IsValid() || !Current) return;
    static int32 Requested=0;
    if (Requested || FParse::Value(FCommandLine::Get(),TEXT("PawnWireWindowTrial="),Requested))
    {
        if (!Stage)
        {
            FHistoryProfile Sparse;
            for (auto& Option:Sparse.Values) Option.Value=TEXT("off");
            Sparse.Values.FindChecked(TEXT("motion"))=TEXT("sampled");
            ApplyProfile(Sparse);
            SetSeconds(Requested);
            ++Stage;
            return;
        }
        if (Stage==1)
        {
            Start=Clock();
            if (Requested==1)
            {
                // Expire a real marker across a seal before taking the minimum window.
                Bookmark();
                Start+=2.5;
            }
            ++Stage;
        }
        const double Elapsed=Clock()-Start;
        if (Stage==2 && Elapsed>=(Requested==1 ? .25 : .5)) { Bookmark(); ++Stage; }
        if (Stage==3 && Elapsed>=Requested*.5) { Bookmark(); ++Stage; }
        if (Stage==4 && Elapsed>=Requested-.25) { Bookmark(); ++Stage; }
        if (Stage==5 && Elapsed>=Requested+.05)
        {
            Save();
            ++Stage;
        }
        else if (Stage==6 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_WINDOW_SAVE %s %s peak=%lld queued=%lld"),
                *LastId,*Message,TrialPeak(),Writer.Queued());
            ++Stage;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWirePressure")))
    {
        static int32 Ticks=0;
        static bool Hit=false;
        if (!Stage)
        {
            // Four pending rolling saves, followed by a separate pressure run.
            Writer.TrialStall();
            for(int I=0;I<4;++I) Save();
            const FString Fourth=LastId;
            Save();
            Hit=Pending==4 && !CanSave() && Fourth==LastId;
            SetKeys(true);
            Button(EKeys::Q,true,TEXT("viewport"));
            InputFocus(true);
            Hit &= Probes.Held.IsEmpty() && Held.IsEmpty();
            Button(EKeys::Z,true,TEXT("viewport"));
            InputFocus(false);
            SetKeys(false);
            Button(EKeys::V,true,TEXT("viewport"));
            Hit &= Probes.Held.IsEmpty();
            ++Stage;
        }
        else if (Stage==1 && !Pending)
        {
            Writer.TrialStall();
            Toggle();
            for(int I=0;I<3;++I) Save();
            Hit &= Pending==4 && !CanSave();
            // Hold the writer, so that no sealed block is written or packed while they pile up.
            Writer.TrialHold();
            ++Stage;
        }
        else if (Stage==2)
        {
            // Seal distinct blocks while the pipe pins them for manual recording.
            for(int I=0;I<300;++I)
            {
                auto E=Make(TEXT("actors"),TEXT("pressure"),TEXT("fixture"));
                E.Detail=MakeShared<FJsonObject>();
                E.Detail->SetNumberField(TEXT("ordinal"),I);
                // About 1.4 MiB of admitted detail a block, so that the pinned blocks fill the budget.
                E.Detail->SetStringField(TEXT("load"),FString::ChrN(2000,TEXT('x')));
                Add(MoveTemp(E));
            }
            Seal(Clock());
            ++Ticks;
            if(bSealRejected || Ticks>=36)
            {
                Hit &= bSealRejected && Ticks>10 && Writer.Queued()>0;
                Toggle();
                Writer.TrialRelease();
                ++Stage;
            }
        }
        else if (Stage==3 && !Pending)
        {
            // The manual recording keeps what was written before the budget ran out, and the panel says why.
            Hit &= Alerts.ContainsByPredicate([](const FString& Alert){
                return Alert.Contains(TEXT("Recording stopped early: the capture budget is full")); }) && !Writer.Queued();
            SetMode(EHistory::Off);
            Writer.Shutdown();    // The last sealed block is still being packed, and holds its credit until then.
            Hit &= Writer.Budget->Used.load()==FCaptureBudget::Headroom;
            SetMode(EHistory::Lite);
            ++Stage;
        }
        else if(Stage==4)
        {
            Save();
            ++Stage;
        }
        else if(Stage==5 && !Pending)
        {
            Hit &= Message.StartsWith(TEXT("Saved "));
            Seal(Clock());
            for (int I=0; I<300; ++I)
            {
                auto E=Make(TEXT("actors"),TEXT("fill_snapshot"),TEXT("fixture"));
                E.Detail=MakeShared<FJsonObject>();
                E.Detail->SetNumberField(TEXT("ordinal"),I);
                Add(MoveTemp(E));
            }
            Current->Bytes=DetailBudget;    // The block is full of detail.
            Save(); // Marker fits, player snapshot must produce an objects gap at press.
            ++Stage;
        }
        else if(Stage==6 && !Pending)
        {
            Hit &= Message.StartsWith(TEXT("Saved ")) && TrialPeak()<=FCaptureBudget::Limit;
            UE_LOG(LogTemp,Display,TEXT("PW_PRESSURE %s ticks=%d peak=%lld queued=%lld"),
                Hit ? TEXT("PASS") : TEXT("FAIL"),Ticks,TrialPeak(),Writer.Queued());
            ++Stage;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (KillTrial::On())
    {
        KillTrial::Beat();
        if (!Stage) { Start=Clock(); ++Stage; }
        if (Stage==1 && Clock()-Start>3.)
        {
            if (!KillTrial::At(TEXT("Unsaved")))
            {
                bTail=KillTrial::At(TEXT("DuringTail"));
                Save();
            }
            KillTrial::Note(TEXT("ready"));
            ++Stage;
        }
        // The press is on the disk and the tail is still being recorded. Stops the game thread, not the writer.
        if (Stage==2 && bTail && Saving.Num()==1 && !Writer.Queued() && Clock()>Saving[0]->Mark+.5)
        {
            const auto& C=*Saving[0];
            KillTrial::Note(FString::Printf(TEXT("expect f9 %s %lld %.6f %.6f"),*C.Id,Journal::Micros(C.CutAt-C.Start),C.CutAt,C.Start));
            ++Stage;
            KillTrial::Hold(C.Id);
        }
        if(Clock()-Start>30.) FPlatformMisc::RequestExit(false);
        return;
    }
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireQuotaSmoke")))
    {
        if(Stage==0)
        {
            Writer.TrialQuota(1); // The seeded clip already occupies more than one byte.
            Save();
            ++Stage;
        }
        else if(Stage==1 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_QUOTA %s %s queued=%lld"),*LastId,*Message,Writer.Queued());
            Writer.TrialQuota(16*1024*1024);
            bTail=true;
            Save();
            Start=Clock();
            ++Stage;
        }
        else if(Stage==2 && Clock()-Start>.35)
        {
            Save();
            ++Stage;
        }
        else if(Stage==3 && Clock()-Start>.85)
        {
            // Changing mode during a tail must be a no-op. Ending Play cuts both tails.
            SetMode(EHistory::Full);
            if (Mode!=EHistory::Lite || Saving.Num()!=2)
            {
                UE_LOG(LogTemp,Error,TEXT("PW_TAIL_LOCK failed"));
                FPlatformMisc::RequestExit(false);
                return;
            }
            Leave();
            SetMode(EHistory::Full);
            ++Stage;
        }
        else if(Stage==4 && !Pending)
        {
            Toggle();
            Bookmark();
            Save();
            Start=Clock();
            ++Stage;
        }
        else if(Stage==5 && Clock()-Start>.5)
        {
            Leave();
            ++Stage;
        }
        else if(Stage==6 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_INTERRUPTED queued=%lld"),Writer.Queued());
            ++Stage;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireWriterSmoke")))
    {
        if (!Stage)
        {
            const FString Boundary=FString(TEXT("secret-probe "))+FString::ChrN(250,TEXT('a'))+TEXT("token=");
            Serialize(*Boundary,ELogVerbosity::Warning,TEXT("Fixture"));
            Serialize(TEXT("drive-probe cannot open C:\\PawnWireProbe\\notes.txt"),ELogVerbosity::Warning,TEXT("Fixture"));
            SetKeys(true);
            Button(EKeys::Q,true,TEXT("viewport"));
            InputFocus(true);
            Button(EKeys::Z,true,TEXT("viewport"));
            InputFocus(false);
            Button(EKeys::X,true,TEXT("viewport"));
            Save();
            ++Stage;
        }
        else if (Stage==1 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_FAULT %s %s queued=%lld"),*LastId,*Message,Writer.Queued());
            Toggle();
            Bookmark();
            bTail=true;
            Save();
            Start=Clock();
            ++Stage;
        }
        else if (Stage==2 && Clock()-Start>1.)
        {
            // The same seal belongs to a Full manual recording and a Lite tail.
            if (!FullProbes) { FPlatformMisc::RequestExit(false); return; }
            for (auto* Observer:{&Probes,FullProbes.Get()})
            {
                auto E=Make(TEXT("state"),TEXT("view_test"),TEXT("fixture"));
                E.Action=Observer->Manual ? TEXT("manual_view") : TEXT("rolling_view");
                Observer->EmitRow(*this,MoveTemp(E));
            }
            Toggle();
            ++Stage;
        }
        else if (Stage==3 && !Pending)
        {
            // Exhaust ordinary detail in a fresh manual block. Both critical markers
            // and exact loss accounting must survive admission pressure.
            Toggle();
            Seal(Clock()); // Isolate the synthetic pressure from existing actor and FX baselines.
            auto Ordinal=[](int32 I){
                auto Detail=MakeShared<FJsonObject>();
                Detail->SetNumberField(TEXT("ordinal"),I);
                return Detail;
            };
            Current->Bytes=DetailBudget-300*int32(FChunk::DetailCost(Ordinal(0)));    // Room for 300 of these rows.
            for(int32 I=0; I<320; ++I)
            {
                auto Row=Make(TEXT("actors"),TEXT("pressure"),TEXT("fixture"));
                Row.Detail=Ordinal(I);
                Add(MoveTemp(Row));
            }
            Bookmark();
            Toggle();
            ++Stage;
        }
        else if (Stage==4 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_RECOVERED queued=%lld"),Writer.Queued());
            ++Stage;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireSnapshotSmoke")))
    {
        // Exercise both sinks without input or an agent. Only the host supplies game data.
        if (!Stage)
        {
            Start=Clock();
            if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireTickSmoke")))
            {
                EveryTick(true);
                Fixtures.AddCaptureReport(TEXT("test.pulse"),[this](const AActor&){
                    auto Data=MakeShared<FJsonObject>();
                    Data->SetBoolField(TEXT("pulse"),Tick%20==0 || Tick%20==5 || Tick%20==6);
                    return Data;
                },TEXT("Character"),[this](const UWorld&,bool&)->const AActor* { return Player.Get(); });
                // It has all that a capture needs except the approval, so no clip may hold it.
                FReport Unapproved{TEXT("test.unapproved"),[](const AActor&){ return MakeShared<FJsonObject>(); },TEXT("Character"),
                    false,MakeShared<FReportTarget>([this](const UWorld&,bool&)->const AActor* { return Player.Get(); })};
                UE_LOG(LogTemp,Display,TEXT("PW_TICK_UNAPPROVED registered=%d"),AddReport(PAWNWIRE_ADAPTER_VERSION,&Unapproved)!=0);
            }
            Toggle();
            ++Stage;
        }
        else if (Stage==1 && Clock()-Start>7.) { Toggle(); ++Stage; }
        else if (Stage==2 && !Pending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_SNAPSHOT_MANUAL %s %s"),*LastId,*Message);
            Save();
            ++Stage;
        }
        else if (Stage==3 && !Pending)
        {
            Fixtures.Reset();
            UE_LOG(LogTemp,Display,TEXT("PW_SNAPSHOT_ROLLING %s %s"),*LastId,*Message);
            FPlatformMisc::RequestExit(false);
            ++Stage;
        }
        return;
    }
    if (!Stage)
    {
        Start = Clock();
        auto* C = NewObject<UPawnWireTestBlocker>(Player.Get(),TEXT("PWBlocker"),RF_Transient);
        C->SetCollisionResponseToChannel(ECC_Pawn, ECR_Block);
        Player->AddInstanceComponent(C);
        Gate = C;
        Fixtures.AddCaptureReport(TEXT("test.resources"),[](const AActor&){
            ++Calls;
            auto D=MakeShared<FJsonObject>();
            D->SetBoolField(TEXT("open"),Gate.IsValid() && Gate->bOpen);
            return D;
        },TEXT("Character"),[](const UWorld&,bool&)->const AActor* { return Gate.IsValid()?Gate->GetOwner():nullptr; });
        Snapshot(C,TEXT("opened"));
        ++Stage;
    }
    const double Time = Clock()-Start;
    if (Stage == 1 && Time > 40 && Gate.IsValid())
    {
        FHitResult Hit(Player.Get(),Gate.Get(),FVector::ZeroVector,FVector::UpVector);
        Hit.bBlockingHit = true;
        for (int I=0; I<500; ++I) Contact(Player.Get(),Hit);
        Gate->bOpen = false;
        ++Stage;
    }
    if (Stage == 2 && Time > 45)
    {
        Blocker = Gate.Get();
        Save();
        ++Stage;
    }
    if (Stage == 3 && Pending == 0)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_RECORDER_SMOKE %s %s"),*LastId,*Message);
        UE_LOG(LogTemp,Display,TEXT("PW_LITE_READS %d"),Calls);
        Toggle();
        Start=Clock();
        ++Stage;
        return;
    }
    if (Stage==4 && Gate.IsValid()) Gate->bOpen=Time>.35 && Time<1.2;
    if (Stage==4 && Recording() && Time>1.85)
    {
        Toggle();
        ++Stage;
    }
    if (Stage==5 && Pending==0)
    {
        Fixtures.Reset();
        UE_LOG(LogTemp,Display,TEXT("PW_FULL_READS %d"),Calls);
        const bool Granted=Share(LastId,true,TEXT("fixture"),TEXT("keys,objects"));
        const bool Withdrawn=Granted && Share(LastId,false,TEXT(""),TEXT(""));
        UE_LOG(LogTemp,Display,TEXT("PW_MANUAL_SMOKE %s %s withdrawn=%d"),*LastId,*Message,Withdrawn);
        FPlatformMisc::RequestExit(false);
        ++Stage;
    }
}

FData FRecorder::Test(const FString& Command)
{
    if (Command == TEXT("keys")) SetKeys(true);
    // The write of the fourth block of the next clip fails, which for a recording is in its first seconds.
    else if (Command == TEXT("attend_fail")) Writer.TrialWriteFault(1,3);
    else if (Command == TEXT("keys_off")) SetKeys(false);
    else if (Command==TEXT("custom_live") || Command==TEXT("custom_muted"))
    {
        FHistoryProfile Policy(true);
        if (Command==TEXT("custom_muted"))
        {
            Policy.Values.FindChecked(TEXT("fx"))=TEXT("off");
            Policy.Values.FindChecked(TEXT("adapters"))=TEXT("off");
        }
        ApplyProfile(Policy);
    }
    else if (Command == TEXT("suppression"))
    {
        InputFocus(true);
        Button(EKeys::Z,true,TEXT("viewport"));
        InputFocus(false);
    }
    else if (Command == TEXT("save")) Save();
    else if (Command == TEXT("record")) Toggle();
    else if (Command == TEXT("bookmark")) Bookmark();
    else if (Command == TEXT("tail")) bTail = !bTail;
    else if (Command == TEXT("off")) SetMode(EHistory::Off);
    else if (Command == TEXT("full")) SetMode(EHistory::Full);
    else if (Command == TEXT("lite")) SetMode(EHistory::Lite);
    else if (Command == TEXT("share") || Command == TEXT("withdraw"))
    {
        if (!Share(LastId,Command == TEXT("share"),TEXT("fixture"),TEXT(""))) return Status(TEXT("failed"));
    }
    else if (Command == TEXT("noise"))
    {
        for (int I=0; I<200; ++I) Serialize(TEXT("PawnWire fixture warning"),ELogVerbosity::Warning,TEXT("Fixture"));
        Serialize(TEXT("token=private"),ELogVerbosity::Error,TEXT("Fixture"));
        ++Ensures;
        if (auto* P = Player.Get())
        {
            if (auto* Fn = P->FindFunction(TEXT("ReceiveBeginPlay")))
            {
                FFrame Stack(P,Fn,nullptr);
                Script(P,Stack,FBlueprintExceptionInfo(EBlueprintExceptionType::AccessViolation,FText::FromString(TEXT("Fixture Accessed None"))));
                Script(P,Stack,FBlueprintExceptionInfo(EBlueprintExceptionType::Breakpoint));
            }
        }
        Snapshot(Player.Get(),TEXT("incident"));
    }
    auto R = Status(TEXT("ok"));
    R->SetStringField(TEXT("id"),LastId);
    R->SetStringField(TEXT("message"),Message);
    R->SetStringField(TEXT("summary"),Summary());
    if (const auto* Item=Library.FindByPredicate([this](const FReceipt& Entry){return Entry.Id==LastId;}))
        R->SetStringField(TEXT("show_command"),Item->ShowCommand());
    R->SetNumberField(TEXT("pending"),Pending);
    return R;
}
