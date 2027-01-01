// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Called after Update in standalone editor PIE. No real exceptions or engine faults.
void FRecorder::RecoveryTrial()
{
    using SealProbe::Game;
    enum { Twin, Warning, Storm, Quiet2, Quiet1, Dense2, Dense1, Stall, Interrupted };
    static int32 Phase=Twin, Pulse=0;
    static bool Waiting=false, Released=false, Planted=false, Saved=false;
    static FRegistrations Reports;
    static FString Previous;
    if (!Player.IsValid() || !Current || !InPlay() || !CanSave()) return;
    static bool Verified=false;
    if (!Verified)
    {
        FString Token;
        FString Root=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"));
        FPaths::NormalizeDirectoryName(Root);
        if (!FParse::Value(FCommandLine::Get(),TEXT("PawnWireRun="),Token) || Token.Len()!=32 ||
            !Root.EndsWith(TEXT("/PW160/57-Recorder/Boundary-")+Token) ||
            World->WorldType!=EWorldType::PIE || World->GetNetMode()!=NM_Standalone) return;
        Verified=true;
        Game(TEXT("ready ")+Token);
    }
    if (Waiting)
    {
        if (Pending) return;
        if (!ReadLibrary().ContainsByPredicate([](const FReceipt& R){ return R.Id==Previous; })) return;
        if (Phase==Twin)
        {
            const FString Root=FClipWriter::Directory();
            const FString Copy=Root/TEXT("1111111111111111");
            auto& Files=IFileManager::Get();
            if (Files.DirectoryExists(*Copy) || !Files.MakeDirectory(*Copy) ||
                Files.Copy(*(Copy/TEXT("blocks.bin")),*(Root/Previous/TEXT("blocks.bin")),false)!=COPY_OK ||
                ReadLibrary().ContainsByPredicate([](const FReceipt& R){return R.Id==TEXT("1111111111111111");})) return;
            Game(TEXT("invisible 1111111111111111"));
        }
        Game(TEXT("done ")+Previous);
        Waiting=false;
        ++Phase;
    }
    const bool Dense=Phase==Dense2 || Phase==Dense1;
    if (!Manual)
    {
        if (Phase==Dense2)
            Reports.AddCaptureReport(TEXT("test.cadence"),[](const AActor&){
                auto Data=MakeShared<FJsonObject>();
                Data->SetNumberField(TEXT("frame"),GFrameCounter);
                return Data;
            },TEXT("Character"),[this](const UWorld&,bool&)->const AActor* { return Player.Get(); });
        if (Phase==Stall) Reports.Reset();
        EveryTick(Dense);
        Toggle();
        if (!Manual) return;
        ProbeInterval=Phase==Quiet1 || Phase==Dense1 || Phase==Stall ? 1 : 2;
        ProbeErrors=Phase==Warning || Phase==Storm || Phase==Interrupted;
        ProbeSeal=Pulse=0;
        Released=Planted=Saved=false;
        Previous=Manual->Id;
        Manual->ProbeSeals=true;
        Manual->ProbeStall=Phase==Stall;
        Game(FString::Printf(TEXT("begin %d %s %.9f"),Phase,*Previous,Manual->Start));
        SealProbe::Admission(Current->Rows.Last().Seq); // Toggle's record marker
        return;
    }
    const double Now=Clock(), Age=Now-Manual->Start;
    Game(FString::Printf(TEXT("live %.9f %lld %lld"),Now,Writer.Queued(),Writer.Budget->Used.load()));
    auto Action=[this](bool Down){
        auto E=Make(TEXT("actions"),TEXT("value"),TEXT("tick_end"));
        E.Action=TEXT("IA_Trial");
        E.Position=Down ? FVector::ForwardVector : FVector::ZeroVector;
        if (Add(MoveTemp(E))!=INDEX_NONE) ProbeHeld=Down;
    };
    auto Exception=[this](){
        auto* P=Player.Get();
        if (auto* Fn=P->FindFunction(TEXT("ReceiveBeginPlay")))
        {
            FFrame Stack(P,Fn,nullptr);
            Script(P,Stack,FBlueprintExceptionInfo(EBlueprintExceptionType::AccessViolation,
                FText::FromString(TEXT("PW160 Planted Accessed None"))));
        }
    };
    if (!Released && !ProbeHeld) Action(true);
    if ((Phase==Twin || Phase==Interrupted) && !Pulse && Age>.12)
    {
        // Hit the actual exception admission limit. A rejected row must not trigger a seal.
        TGuardValue<int32> Limit(FrameBudget,32);
        Exception();
        ++Pulse;
    }
    if ((Phase==Warning || Phase==Storm) && Pulse<7 && Age>.12+.29*Pulse)
    {
        Serialize(*FString::Printf(TEXT("Cadence pulse %d"),++Pulse),
            Phase==Warning ? ELogVerbosity::Warning : ELogVerbosity::Error,TEXT("Cadence"));
    }
    if (Dense && !Saved && Age>2.3)
    {
        Save();
        Game(TEXT("save ")+LastId);
        Saved=true;
    }
    if (Phase==Interrupted)
    {
        if (!Planted && Age>.65)
        {
            const int32 Before=Current->Rows.Num();
            Exception();
            if (Current->Rows.Num()==Before+1 && Current->Rows.Last().Kind==TEXT("blueprint"))
            {
                Planted=true;
                Game(FString::Printf(TEXT("plant %.9f %lld"),Clock(),Current->Rows.Last().Seq));
            }
            else Game(TEXT("rejected plant"));
        }
        return;
    }
    const double Duration=(Dense || Phase==Quiet2 || Phase==Quiet1) ? 4.6 : 2.6;
    if (Age>Duration-.2 && !Released) { Action(false); Released=true; }
    if (Age>Duration)
    {
        Toggle();
        Waiting=true;
    }
}
