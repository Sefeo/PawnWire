// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// The Recorder's frame cost, measured in one two-client session by switching its work off and on in short
// blocks. The method and the pass rule are in docs/validation.md. tests/recorder_blocks.py
// judges the CSV this writes. With -PawnWireSingle the session has one standalone player instead. In
// multiplayer, players are sampled as in Lite, so only this session shows what Full adds: lights with a cube
// move, switch and hide around the player, and a mapped button is pressed once a second.
// With -PawnWireSafety the recording never stops, and what goes off and on is the copy of recent history on disk.
// Its blocks are longer, because the copy gets one part every two seconds. -PawnWirePilot tries that for a minute.
static bool Single=false;
static void TickBlocks(FRecorder& Recorder)
{
    static const bool Safety=FParse::Param(FCommandLine::Get(),TEXT("PawnWireSafety"));
    static const bool Pilot=Safety && FParse::Param(FCommandLine::Get(),TEXT("PawnWirePilot"));
    constexpr int32 Hz=30, WarmFrames=10*Hz;
    const int32 BlockFrames=(Safety ? 6 : 3)*Hz, Settle=(Safety ? 2 : 1)*Hz, MemoryFrames=(Pilot ? 16 : Safety ? 125 : 45)*Hz;
    const int32 ControlPairs=Pilot ? 1 : 30, MinPairs=ControlPairs, MaxPairs=Pilot ? 1 : 200;
    auto Hold=[&](bool Value){ (Safety ? Recorder.ProbeHold : Paused)=Value; };
    constexpr double HalfRange=0.06;
    enum EPhase { Warm, Memory, Control, Measure, Done };
    struct FSeat { APlayerController* PC; ACameraActor* Camera; ACharacter* Pawn; double Time=-1; };
    static TArray<FSeat> Seats;
    static TArray<ACharacter*> Pawns;
    static TArray<APointLight*> Lights;
    static TArray<UStaticMeshComponent*> Cubes;
    static EPhase Phase=Warm;
    static double PilotStart=0;
    static int32 Frame=0, Step=0, Pair=0, Half=0, Pairs=0;
    static bool OnFirst=false;
    static double Sum=0, Means[2]={}, Last=0;
    static TArray<double> Differences;
    static FRandomStream Random;
    static FString Csv;
    static std::atomic<bool> SawGC{false};
    static FDelegateHandle GC;
    static int64 Peak=0;

    if(!Stage)
    {
        TArray<APlayerController*> Controllers;
        Pawns.Reset();
        for(const auto& C:GEngine->GetWorldContexts())
        {
            UWorld* W=C.World();
            if(!W || C.WorldType!=EWorldType::PIE || W->bIsTearingDown) continue;
            if(W->GetNetMode()==(Single ? NM_Standalone : NM_Client))
            {
                auto* PC=W->GetFirstPlayerController();
                if(!PC || !PC->GetCharacter() || !PC->GetCharacter()->GetPlayerState() || !PC->PlayerCameraManager) return;
                Controllers.Add(PC);
            }
            for(TActorIterator<ACharacter> It(W); It; ++It) if(It->GetPlayerState()) Pawns.Add(*It);
        }
        if(Controllers.Num()!=(Single ? 1 : 2) || Pawns.Num()!=(Single ? 1 : 6)) return;
        Controllers.Sort([](const APlayerController& A,const APlayerController& B){
            return A.GetCharacter()->GetPlayerState()->GetPlayerId()<B.GetCharacter()->GetPlayerState()->GetPlayerId();
        });
        for(auto* PC:Controllers)
        {
            auto* Camera=PC->GetWorld()->SpawnActor<ACameraActor>();
            PC->bAutoManageActiveCameraTarget=false;
            PC->SetViewTarget(Camera);
            Seats.Add({PC,Camera,PC->GetCharacter()});
        }
        for(auto* P:Pawns)
        {
            if(P->HasAuthority()) P->SetReplicateMovement(false);
            P->GetCharacterMovement()->DisableMovement();
            P->GetCharacterMovement()->SetComponentTickEnabled(false);
        }
        if(Single)
        {
            auto* PC=Seats[0].PC;
            auto* Subsystem=ULocalPlayer::GetSubsystem<UEnhancedInputLocalPlayerSubsystem>(PC->GetLocalPlayer());
            if(!Subsystem) { UE_LOG(LogTemp,Error,TEXT("PW_BLOCKS no input subsystem")); Running=false; return; }
            auto* Context=NewObject<UInputMappingContext>();
            Context->MapKey(NewObject<UInputAction>(Context,TEXT("IA_BlockTap")),EKeys::U);
            Subsystem->AddMappingContext(Context,101);
        }
        int32 Seed=0;
        if(!FParse::Value(FCommandLine::Get(),TEXT("PawnWireSeed="),Seed)) Seed=int32(FPlatformTime::Cycles());
        Random.Initialize(Seed);
        UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS seed=%d"),Seed);
        UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS players=%d"),Seats.Num());
        Csv=TEXT("phase,pair,half,on,step,game_ms,wall_ms,gc,world_ms,sampling_ms,reports_ms,save_ms,worker_ms,serialization_ms,llm_bytes");
        if(Safety) Csv+=TEXT(",jobs,now_us,through_us,queued,drops,skipped,written,retired,conflicts,write_ms,retire_ms,stored,failed");
        Csv+=TEXT("\n");
        if(Safety)
        {
            if(Pilot) Recorder.SetSeconds(6);   // So that parts already leave the window.
            if(!Recorder.SetProtection(true)) { UE_LOG(LogTemp,Error,TEXT("PW_BLOCKS no copy on disk")); Running=false; return; }
            if(Pilot) PilotStart=FPlatformTime::Seconds();
            UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS safety=1 pilot=%d window=%d"),int32(Pilot),Recorder.Seconds());
        }
        GC=FCoreUObjectDelegates::GetPreGarbageCollectDelegate().AddLambda([]{ SawGC=true; });
        Stage=1;
    }
    // A stale clock or camera means PIE did not advance. The script waits with it.
    for(const auto& S:Seats) if(S.PC->GetWorld()->GetTimeSeconds()==S.Time) return;
    for(auto& S:Seats) S.Time=S.PC->GetWorld()->GetTimeSeconds();

    const double Now=FPlatformTime::Seconds();
    int64 Bytes=0;
#if ENABLE_LOW_LEVEL_MEM_TRACKER
    if(FLowLevelMemTracker::IsEnabled())
    {
        static const FName Tag(TEXT("PawnWireCapture"));
        auto& Tracker=FLowLevelMemTracker::Get();
        Bytes=Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None);
        Peak=FMath::Max3(Peak,Bytes,
            Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None,UE::LLM::ESizeParams::ReportPeak));
    }
#endif
    double Spans[FTrialSpan::Count];
    for(int32 I=0;I<FTrialSpan::Count;++I)
        Spans[I]=FTrialSpan::Cycles[I].exchange(0)*FPlatformTime::GetSecondsPerCycle64()*1000.;
    const bool Collected=SawGC.exchange(false);
    const double Game=FPlatformTime::ToMilliseconds(GGameThreadTime);
    const bool On=!(Safety ? Recorder.ProbeHold : Paused);
    // Read before the counters. Encoding clears only after the commit or rejection is counted.
    const bool HistoryPending=Safety && Phase==Memory && Recorder.TrialHistoryPending();
    if(Phase!=Warm)
    {
        Csv+=FString::Printf(TEXT("%d,%d,%d,%d,%d,%.6f,%.6f,%d"),int32(Phase),Pair,Half,int32(On),Step,Game,
            (Now-Last)*1000,int32(Collected));
        for(double Value:Spans) Csv+=FString::Printf(TEXT(",%.6f"),Value);
        Csv+=FString::Printf(TEXT(",%lld"),Bytes);
        if(Safety) Csv+=Recorder.TrialSafety();
        Csv+=TEXT("\n");
    }
    Last=Now;

    // Both blocks of a pair play the same seconds of this path, so that both sides do the same work.
    const double Angle=2*PI*(Frame%(10*Hz))/(10.*Hz);
    const int32 FirstId=Seats[0].Pawn->GetPlayerState()->GetPlayerId();
    for(auto* P:Pawns)
    {
        const double Sign=P->GetPlayerState()->GetPlayerId()==FirstId ? 1. : -1.;
        P->SetActorLocationAndRotation(FVector(300*FMath::Sin(Angle),Sign*170,310+90*FMath::Max(0.,FMath::Sin(Angle*3))),
            FRotator(0,90*FMath::Sin(Angle),0),false,nullptr,ETeleportType::TeleportPhysics);
    }
    for(auto& S:Seats)
    {
        const FRotator Rotation(-12+6*FMath::Sin(Angle*2),45*FMath::Cos(Angle),0);
        S.Camera->SetActorLocationAndRotation(S.Pawn->GetActorLocation()+FVector(0,0,60)-Rotation.Vector()*350,Rotation);
        S.PC->SetControlRotation(Rotation);
    }
    if(Single)
    {
        // The lights join a second after the start, when the Recorder already watches for new actors. Owned by the
        // player's pawn, so that it follows all of them. The player walks past them on the same path as above.
        if(Phase==Warm && Step==Hz && !Lights.Num())
        {
            auto* W=Seats[0].PC->GetWorld();
            auto* Cube=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
            FActorSpawnParameters Owned;
            Owned.Owner=Seats[0].Pawn;
            for(int32 I=0;I<10;++I)
            {
                auto* Light=W->SpawnActor<APointLight>(FVector(-450+100*I,I%2 ? 420 : -80,330),FRotator::ZeroRotator,Owned);
                if(!Light || !Cube) { UE_LOG(LogTemp,Error,TEXT("PW_BLOCKS no light or cube")); Running=false; return; }
                Light->GetLightComponent()->SetMobility(EComponentMobility::Movable);
                Light->GetLightComponent()->SetCastShadows(false);
                auto* Part=NewObject<UStaticMeshComponent>(Light);
                Part->SetStaticMesh(Cube);
                Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
                Part->SetupAttachment(Light->GetRootComponent());
                Part->SetRelativeScale3D(FVector(.3));
                Part->RegisterComponent();
                Lights.Add(Light);
                Cubes.Add(Part);
            }
        }
        // All of it follows the frame number, so both blocks of a pair do the same work.
        for(int32 I=0;I<Lights.Num();++I)
        {
            Lights[I]->SetActorLocation(FVector(-450+100*I+60*FMath::Sin(Angle*2+I),(I%2 ? 420 : -80)+60*FMath::Cos(Angle*2+I),330));
            const bool Lit=(Frame/(2*Hz)+I)%2!=0;
            Lights[I]->GetLightComponent()->SetIntensity(Lit ? 2000.f : 0.f);
            Cubes[I]->SetVisibility(!Lit || I%3!=0);
        }
        const int32 Beat=Frame%Hz;
        if((Beat==0 || Beat==Hz/4) && Seats[0].PC->PlayerInput)
            Seats[0].PC->PlayerInput->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::U,
                Beat==0 ? IE_Pressed : IE_Released,Beat==0 ? 1.f : 0.f,1));
    }
    ++Frame;

    if(Phase==Warm)
    {
        if(++Step==WarmFrames) { Phase=Memory; Step=0; }
    }
    else if(Phase==Memory)
    {
        // Recording without a break, so that the full 30 s is kept while two clips are saved.
        ++Step;
        if(!Pilot && (Step==32*Hz || Step==40*Hz) && Recorder.CanSave()) Recorder.Save();
        if(Step>=MemoryFrames && !Recorder.Pending && !HistoryPending)
        {
            UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS memory peak=%lld budget=%lld"),Peak,Recorder.TrialPeak());
            Phase=Control;
            Step=0;
            Frame=0;
            Hold(true);
        }
    }
    else if(Phase==Control || Phase==Measure)
    {
        // A collection at each boundary, inside the part that is dropped.
        if(Step==2) GEngine->ForceGarbageCollection(true);
        if(Step>=Settle) Sum+=Game;
        if(++Step<BlockFrames) return;
        Means[Half]=Sum/(BlockFrames-Settle);
        Sum=0;
        Step=0;
        if(++Half==2)
        {
            Half=0;
            // Off and Off: the second minus the first. Off and on: the recording one minus the other.
            Differences.Add(Phase==Control ? Means[1]-Means[0] : (OnFirst ? Means[0]-Means[1] : Means[1]-Means[0]));
            ++Pair;
            if(Phase==Control && Pair==ControlPairs)
            {
                double Mean=0, Square=0;
                for(double D:Differences) Mean+=D/Differences.Num();
                for(double D:Differences) Square+=FMath::Square(D-Mean);
                const double Spread=FMath::Sqrt(Square/FMath::Max(1,Differences.Num()-1));
                const int32 Wanted=FMath::CeilToInt32(FMath::Square(1.96*Spread/HalfRange));
                Pairs=FMath::Clamp(Wanted,MinPairs,MaxPairs);
                UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS control mean=%.6f spread=%.6f wanted=%d pairs=%d"),
                    Mean,Spread,Wanted,Pairs);
                Phase=Measure;
                Pair=0;
                Differences.Reset();
            }
            if(Phase==Measure && Pair==Pairs) Phase=Done;
            if(Phase==Measure) OnFirst=Random.FRand()<.5f;
        }
        Frame=Pair*BlockFrames%(10*Hz);    // Pairs start at ten places, or five, which cover the path evenly.
        Hold(Phase==Control || (Phase==Measure && (Half==0)!=OnFirst));
    }
    else
    {
        Hold(false);
        FCoreUObjectDelegates::GetPreGarbageCollectDelegate().Remove(GC);
        if(FFileHelper::SaveStringToFile(Csv,*(FPaths::ProjectSavedDir()/TEXT("Blocks.csv")),
            FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
        {
            if(Pilot && FPlatformTime::Seconds()-PilotStart>60.)
            {
                UE_LOG(LogTemp,Error,TEXT("PW_BLOCKS pilot exceeded 60 seconds"));
                Running=false;
                return;
            }
            UE_LOG(LogTemp,Display,TEXT("PW_BLOCKS done pairs=%d peak=%lld budget=%lld"),Pairs,Peak,Recorder.TrialPeak());
        }
        Running=false;
    }
}
