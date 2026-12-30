// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnTrial.inl"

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
                Add(MoveTemp(E));
            }
            Seal(Clock());
            ++Ticks;
            if(bSealRejected || Ticks>=36)
            {
                Hit &= bSealRejected && Ticks>10 && Writer.Queued()>0;
                Toggle();
                ++Stage;
            }
        }
        else if (Stage==3 && !Pending)
        {
            Hit &= Message==TEXT("capture_budget") && !Writer.Queued();
            SetMode(EHistory::Off);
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
            Hit &= Message.StartsWith(TEXT("Saved ")) && TrialPeak()<=FCaptureBudget::Limit;
            UE_LOG(LogTemp,Display,TEXT("PW_PRESSURE %s ticks=%d peak=%lld queued=%lld"),
                Hit ? TEXT("PASS") : TEXT("FAIL"),Ticks,TrialPeak(),Writer.Queued());
            ++Stage;
            FPlatformMisc::RequestExit(false);
        }
        return;
    }
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireInterruption")))
    {
        if (!Stage) { Start=Clock(); ++Stage; }
        if (Stage==1 && Clock()-Start>3.)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_ROLLING_READY"));
            if (!FParse::Param(FCommandLine::Get(),TEXT("PawnWireUnsaved")))
            {
                bTail=FParse::Param(FCommandLine::Get(),TEXT("PawnWireDuringTail"));
                Save();
            }
            ++Stage;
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
            Toggle();
            ++Stage;
        }
        else if (Stage==3 && !Pending)
        {
            // Exhaust ordinary detail in a fresh manual block. Both critical markers
            // and exact loss accounting must survive admission pressure.
            Toggle();
            for(int32 I=0; I<320; ++I)
            {
                auto Row=Make(TEXT("actors"),TEXT("pressure"),TEXT("fixture"));
                Row.Detail=MakeShared<FJsonObject>();
                Row.Detail->SetNumberField(TEXT("ordinal"),I);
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
    else if (Command == TEXT("keys_off")) SetKeys(false);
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
