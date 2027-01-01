// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Deterministic rendered workload for the disposable two-client host.
// Use the same world discovery in Off, where there is no recorder roster.
static bool Trial=false;
static bool ReplicatedTrial()
{
    static const bool Enabled=FParse::Param(FCommandLine::Get(),TEXT("PawnWireReplicatedTrial"));
    return Enabled;
}
static void TickTrial(FRecorder& Recorder)
{
    const bool Replicated=ReplicatedTrial();
    static TWeakObjectPtr<ACharacter> RemoteAuthority;
    static TWeakObjectPtr<ACharacter> RemoteClient;
    static FVector Start;
    static double MaxError=0, MaxZError=0, Travel=0;
    static int32 Samples=0;
    static FDelegateHandle GCHandle;
    static std::atomic<bool> SawGC{false};
    struct FSeat
    {
        APlayerController* PC;
        ACameraActor* Camera;
        ACharacter* Pawn;
        double ObservedTime=-1;
    };
    struct FPoint
    {
        double Game, Wait, Wall;
        double Ms[FTrialSpan::Count];
        bool GC;
        int64 Queue, Memory;
        FVector Pos[2], View[2];
        FRotator Rot[2];
    };
    static TArray<FSeat> Seats;
    static TArray<ACharacter*> Pawns;
    static TArray<FPoint> Points;
    static FRegistrations Reports;
    static int32 Frame=0, Hz=30, Seconds=60;
    static double Last=0, WarmStart=0;
    static int64 Peak=0, PeakQueue=0;
    static int32 Calls=0, Arm=0;
    static const bool Balanced=FParse::Param(FCommandLine::Get(),TEXT("PawnWireBalanced"));
    if(!Stage)
    {
        TArray<APlayerController*> Controllers;
        Pawns.Reset();
        for(const auto& C:GEngine->GetWorldContexts())
        {
            UWorld* W=C.World();
            if(!W || C.WorldType!=EWorldType::PIE || W->bIsTearingDown) continue;
            if(W->GetNetMode()==NM_Client || (Replicated && W->GetNetMode()==NM_ListenServer))
            {
                auto* PC=W->GetFirstPlayerController();
                if(!PC || !PC->GetCharacter() || !PC->GetCharacter()->GetPlayerState() || !PC->PlayerCameraManager) return;
                Controllers.Add(PC);
                if(Replicated && W->GetNetMode()==NM_Client) RemoteClient=PC->GetCharacter();
            }
            for(TActorIterator<ACharacter> It(W); It; ++It)
            {
                if(!It->GetPlayerState()) continue;
                Pawns.Add(*It);
            }
        }
        if(Controllers.Num()!=2 || Pawns.Num()!=(Replicated ? 4 : 6)) return;
        if(Replicated)
        {
            if(!RemoteClient.IsValid()) return;
            RemoteAuthority.Reset();
            for(auto* P:Pawns)
                if(P->HasAuthority() && !P->IsLocallyControlled() &&
                   P->GetPlayerState()->GetPlayerId()==RemoteClient->GetPlayerState()->GetPlayerId())
                    RemoteAuthority=P;
            if(!RemoteAuthority.IsValid()) return;
        }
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
        if(!Replicated)
        {
            for(auto* P:Pawns)
            {
                if(P->HasAuthority()) P->SetReplicateMovement(false);
                P->GetCharacterMovement()->DisableMovement();
                P->GetCharacterMovement()->SetComponentTickEnabled(false);
            }
        }
        FParse::Value(FCommandLine::Get(),TEXT("PawnWireTrialHz="),Hz);
        FParse::Value(FCommandLine::Get(),TEXT("PawnWireTrialSeconds="),Seconds);
        Hz=FMath::Clamp(Hz,30,120);
        Seconds=FMath::Clamp(Seconds,60,1200);
        Frame=-(Balanced?30:10)*Hz;
        Points.Reserve(Hz*Seconds);
        GCHandle=FCoreUObjectDelegates::GetPreGarbageCollectDelegate().AddLambda([]{ SawGC=true; });
        Recorder.EveryTick(FParse::Param(FCommandLine::Get(),TEXT("PawnWireTickSmoke")));
        Reports.AddCaptureReport(TEXT("test.phase"),[](const AActor&){
            ++Calls;
            auto Fields=MakeShared<FJsonObject>();
            Fields->SetNumberField(TEXT("phase"),Frame/(2*Hz));
            Fields->SetBoolField(TEXT("pulse"),Frame%Hz==0);
            return Fields;
        },TEXT("Character"),[](const UWorld& W,bool&)->const AActor*{
            auto* P=W.GetFirstPlayerController();
            return P ? P->GetCharacter() : nullptr;
        });
        Stage=1;
    }
    // The core ticker can run while PIE is suspended. Do not advance the
    // script or sample a stale draw counter. Charge the stall to the next frame.
    static int32 Suspended=0;
    if(Stage==1)
    {
        for(int32 I=0;I<Seats.Num();++I)
        {
            const auto& S=Seats[I];
            // A modal editor tick can also leave the camera cache stale.
            // Every consecutive scripted pose has a different location.
            if(S.PC->GetWorld()->GetTimeSeconds()==S.ObservedTime ||
               (!Replicated && !Points.IsEmpty() && S.PC->PlayerCameraManager->GetCameraLocation().Equals(
                   Points.Last().View[I],0.00001)))
            {
                if(Frame>0) ++Suspended;
                return;
            }
        }
        for(auto& S:Seats) S.ObservedTime=S.PC->GetWorld()->GetTimeSeconds();
    }
    double Now=FPlatformTime::Seconds();
    int64 Memory=0;
#if ENABLE_LOW_LEVEL_MEM_TRACKER
    if(FLowLevelMemTracker::IsEnabled())
    {
        static const FName Tag(TEXT("PawnWireCapture"));
        auto& Tracker=FLowLevelMemTracker::Get();
        Memory=Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None);
        Peak=FMath::Max(Peak,Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None,UE::LLM::ESizeParams::ReportPeak));
        Peak=FMath::Max(Peak,Memory);
    }
#endif
    PeakQueue=FMath::Max(PeakQueue,Recorder.TrialQueue());
    if(Stage==1)
    {
        if(Balanced && Frame==-5*Hz) WarmStart=Now;
        if(Balanced && Frame==0 && FMath::Abs(Now-WarmStart-5.)>.05)
        {
            UE_LOG(LogTemp,Display,TEXT("Retrying unstable five-second warm-up"));
            Frame=-5*Hz;
            WarmStart=Now;
        }
        if(Frame==0)
        {
            for(auto& T:FTrialSpan::Cycles) T.exchange(0);
            SawGC=false;
        }
        if(Frame>0)
        {
            auto& P=Points.AddDefaulted_GetRef();
            for(int I=0;I<FTrialSpan::Count;++I)
                P.Ms[I]=FTrialSpan::Cycles[I].exchange(0)*FPlatformTime::GetSecondsPerCycle64()*1000.;
            P.GC=SawGC.exchange(false);
            P.Game=FPlatformTime::ToMilliseconds(GGameThreadTime);
            P.Wait=FPlatformTime::ToMilliseconds(GGameThreadWaitTime);
            P.Wall=(Now-Last)*1000;
            P.Queue=Recorder.TrialQueue();
            P.Memory=Memory;
            for(int I=0;I<2;++I)
            {
                P.Pos[I]=Seats[I].Pawn->GetActorLocation();
                P.View[I]=Seats[I].PC->PlayerCameraManager->GetCameraLocation();
                P.Rot[I]=Seats[I].PC->PlayerCameraManager->GetCameraRotation();
            }
        }
        Last=Now;
        if(Frame==Hz*Seconds) { Stage=2; return; }
        const double Phase=2*PI*(Frame%(10*Hz))/(10.*Hz);
        if(Replicated)
        {
            // Keep UE prediction, network corrections, gravity and collision active.
            for(auto& S:Seats)
                S.Pawn->AddMovementInput(FVector::ForwardVector,FMath::Sin(Phase*5),true);
            if(Frame>=0 && RemoteClient.IsValid() && RemoteAuthority.IsValid())
            {
                const FVector Pos=RemoteClient->GetActorLocation();
                const FVector Delta=Pos-RemoteAuthority->GetActorLocation();
                if(Samples==0) Start=Pos;
                ++Samples;
                Travel=FMath::Max(Travel,FVector::Dist2D(Start,Pos));
                MaxError=FMath::Max(MaxError,Delta.Size());
                MaxZError=FMath::Max(MaxZError,FMath::Abs(Delta.Z));
            }
        }
        else
        {
            const int32 FirstId=Seats[0].Pawn->GetPlayerState()->GetPlayerId();
            for(auto* P:Pawns)
            {
                const double Sign=P->GetPlayerState()->GetPlayerId()==FirstId ? 1. : -1.;
                const FVector Location(300*FMath::Sin(Phase),Sign*170,310+90*FMath::Max(0.,FMath::Sin(Phase*3)));
                P->SetActorLocationAndRotation(Location,FRotator(0,90*FMath::Sin(Phase),0),false,nullptr,ETeleportType::TeleportPhysics);
            }
        }
        for(auto& S:Seats)
        {
            const FRotator Rotation(-12+6*FMath::Sin(Phase*2),45*FMath::Cos(Phase),0);
            S.Camera->SetActorLocationAndRotation(S.Pawn->GetActorLocation()+FVector(0,0,60)-Rotation.Vector()*350,Rotation);
            S.PC->SetControlRotation(Rotation);
        }
        if(Frame>=0 && Frame%(60*Hz)==45*Hz && Recorder.CanSave())
        {
            Recorder.Save();
            PeakQueue=FMath::Max(PeakQueue,Recorder.TrialQueue());
        }
        ++Frame;
    }
    else if(!Recorder.Pending)
    {
        if(Replicated)
            UE_LOG(LogTemp,Display,TEXT("PW_REPLICATION samples=%d travel_cm=%.3f max_cm=%.3f max_z_cm=%.3f"),Samples,Travel,MaxError,MaxZError);
        FCoreUObjectDelegates::GetPreGarbageCollectDelegate().Remove(GCHandle);
        if(!Balanced || Arm==3) Reports.Reset();
        FString Csv=TEXT("frame,game_ms,wait_ms,wall_ms,queue_bytes,llm_bytes,px,py,pz,cx,cy,cz,pitch,yaw,roll,px2,py2,pz2,cx2,cy2,cz2,pitch2,yaw2,roll2,world_ms,sampling_ms,reports_ms,save_ms,worker_ms,serialization_ms,gc\n");
        int32 Index=0;
        for(const auto& P:Points)
        {
            Csv+=FString::Printf(TEXT("%d,%.6f,%.6f,%.6f,%lld,%lld"),Index++,P.Game,P.Wait,P.Wall,P.Queue,P.Memory);
            for(int I=0;I<2;++I)
                Csv+=FString::Printf(TEXT(",%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f"),
                    P.Pos[I].X,P.Pos[I].Y,P.Pos[I].Z,P.View[I].X,P.View[I].Y,P.View[I].Z,P.Rot[I].Pitch,P.Rot[I].Yaw,P.Rot[I].Roll);
            for(double Value:P.Ms) Csv+=FString::Printf(TEXT(",%.6f"),Value);
            Csv+=FString::Printf(TEXT(",%d\n"),int(P.GC));
        }
        if(FFileHelper::SaveStringToFile(Csv,*(FPaths::ProjectSavedDir()/(Balanced ? FString::Printf(TEXT("Balanced%d.csv"),Arm) : FString(TEXT("PeerTrial.csv")))),FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
        {
            UE_LOG(LogTemp,Display,TEXT("PW_PEER_TRIAL frames=%d peak=%lld queue=%lld calls=%d suspended=%d budget=%lld"),Points.Num(),Peak,PeakQueue,Calls,Suspended,Recorder.TrialPeak());
        }
        if(Balanced && ++Arm<4)
        {
            Recorder.SetMode(EHistory::Off);
            if(Arm!=3) Recorder.SetMode(EHistory::Lite);
            Points.Reset();
            Frame=-30*Hz;
            Suspended=Calls=0;
            Peak=PeakQueue=0;
            GCHandle=FCoreUObjectDelegates::GetPreGarbageCollectDelegate().AddLambda([]{ SawGC=true; });
            Stage=1;
        }
        else Running=false;
    }
}

// A long recording for tests/long_run.py: two players, and on every tick for each of them one row per load report
// and one from a mapped button which flips. It saves after the asked seconds of history and again five seconds later,
// with known marks between. The load is fixed: more reports than these four can pass the block's detail limit.
static int32 LongSeconds=0;
static void TickLong(FRecorder& Recorder)
{
    constexpr int32 Hz=30, WarmFrames=10*Hz;
    struct FSeat { APlayerController* PC; ACameraActor* Camera; ACharacter* Pawn; double Time=-1; };
    static TArray<FSeat> Seats;
    static TArray<ACharacter*> Pawns;
    static FRegistrations Reports;
    static int32 Frame=0, Marks=0, Saves=0, Saved=0;
    static double Start=0, Asked[2]={};
    static FString Ids[2];
    static int64 Peak=0;
    static bool Down=false;

    if(!Stage)
    {
        TArray<APlayerController*> Controllers;
        Pawns.Reset();
        for(const auto& C:GEngine->GetWorldContexts())
        {
            UWorld* W=C.World();
            if(!W || C.WorldType!=EWorldType::PIE || W->bIsTearingDown) continue;
            if(W->GetNetMode()==NM_Client)
            {
                auto* PC=W->GetFirstPlayerController();
                if(!PC || !PC->GetCharacter() || !PC->GetCharacter()->GetPlayerState() || !PC->PlayerCameraManager) return;
                Controllers.Add(PC);
            }
            for(TActorIterator<ACharacter> It(W); It; ++It) if(It->GetPlayerState()) Pawns.Add(*It);
        }
        if(Controllers.Num()!=2 || Pawns.Num()!=6) return;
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
        // The button of each player: its action changes, and with it one row, on every tick.
        for(const auto& S:Seats)
        {
            auto* Subsystem=ULocalPlayer::GetSubsystem<UEnhancedInputLocalPlayerSubsystem>(S.PC->GetLocalPlayer());
            if(!Subsystem) { UE_LOG(LogTemp,Error,TEXT("PW_LONG no input subsystem")); Running=false; return; }
            auto* Context=NewObject<UInputMappingContext>();
            Context->MapKey(NewObject<UInputAction>(Context,TEXT("IA_LongTap")),EKeys::U);
            Subsystem->AddMappingContext(Context,101);
        }
        int32 Loads=4;
        FParse::Value(FCommandLine::Get(),TEXT("PawnWireLongReports="),Loads);
        Loads=FMath::Clamp(Loads,1,16);
        Recorder.SetSeconds(600);
        Recorder.EveryTick(true);
        for(int32 I=0;I<Loads;++I)
            Reports.AddCaptureReport(FString::Printf(TEXT("test.load%d"),I),[](const AActor& Actor){
                auto D=MakeShared<FJsonObject>();
                D->SetNumberField(TEXT("frame"),GFrameCounter);
                D->SetNumberField(TEXT("seconds"),Actor.GetWorld()->GetTimeSeconds());
                D->SetStringField(TEXT("label"),TEXT("long"));
                return D;
            },TEXT("PlayerController"),[](const UWorld& W,bool&)->const AActor* { return W.GetFirstPlayerController(); });
        UE_LOG(LogTemp,Display,TEXT("PW_LONG start seconds=%d reports=%d"),LongSeconds,Loads);
        Stage=1;
    }
    // A stale clock means that PIE did not advance. The script waits with it.
    for(const auto& S:Seats) if(S.PC->GetWorld()->GetTimeSeconds()==S.Time) return;
    for(auto& S:Seats) S.Time=S.PC->GetWorld()->GetTimeSeconds();
#if ENABLE_LOW_LEVEL_MEM_TRACKER
    if(FLowLevelMemTracker::IsEnabled())
    {
        static const FName Tag(TEXT("PawnWireCapture"));
        auto& Tracker=FLowLevelMemTracker::Get();
        Peak=FMath::Max3(Peak,Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None),
            Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None,UE::LLM::ESizeParams::ReportPeak));
    }
#endif
    const double Now=FPlatformTime::Seconds();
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
    Down=!Down;
    for(auto& S:Seats)
        if(S.PC->PlayerInput) S.PC->PlayerInput->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::U,
            Down ? IE_Pressed : IE_Released,Down ? 1.f : 0.f,1));
    if(++Frame<WarmFrames) return;
    if(!Start) Start=Now;
    const double Kept=Recorder.Kept();

    // Known events: near the start, in the middle, just before the first save and between the two saves.
    const double At[]={FMath::Min(10.,LongSeconds*.4),LongSeconds*.5,LongSeconds-3.};
    const bool MarkDue=Saves==0 ? Marks<3 && Kept>=At[Marks] : Saves==1 && Marks==3 && Now-Asked[0]>=3;
    if(MarkDue && Recorder.Bookmark())
    {
        ++Marks;
        UE_LOG(LogTemp,Display,TEXT("PW_LONG mark n=%d kept=%.3f at=%.3f"),Marks,Kept,Now-Start);
    }
    // The first save waits for the history. A history which never gets that long is saved late, and the judge sees it.
    const bool SaveDue=Saves==0 ? Kept>=LongSeconds-.01 || Now-Start>LongSeconds+180 : Saves==1 && Now-Asked[0]>=5;
    if(SaveDue && Recorder.CanSave())
    {
        Recorder.Save();
        if(!Recorder.LastId.IsEmpty() && Recorder.LastId!=Ids[0])
        {
            Ids[Saves]=Recorder.LastId;
            Asked[Saves]=Now;
            ++Saves;
            UE_LOG(LogTemp,Display,TEXT("PW_LONG save n=%d id=%s kept=%.3f at=%.3f"),Saves,*Recorder.LastId,Kept,Now-Start);
        }
    }
    while(Saved<Saves-Recorder.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_LONG saved n=%d ms=%.1f"),Saved+1,1000*(Now-Asked[Saved]));
        ++Saved;
    }
    const bool Finished=Saves==2 && !Recorder.Pending;
    // A save which never goes through must not leave the editor waiting for the test's own limit.
    if(!Finished && Now-Start<=LongSeconds+600) return;
    if(Finished)
    {
        Recorder.LoadLibrary();
        for(const auto& Id:Ids)
        {
            const bool Shared=Recorder.Share(Id,true,TEXT("long run"),FString());
            UE_LOG(LogTemp,Display,TEXT("PW_LONG shared id=%s ok=%d"),*Id,int32(Shared));
        }
        UE_LOG(LogTemp,Display,TEXT("PW_LONG done saves=%d peak=%lld budget=%lld"),Saves,Peak,Recorder.TrialPeak());
    }
    else UE_LOG(LogTemp,Display,TEXT("PW_LONG gave up saves=%d pending=%d"),Saves,Recorder.Pending);
    Reports.Reset();
    Recorder.EveryTick(false);
    Running=false;
}
