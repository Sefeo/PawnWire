// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Test-host only. Drive real two-client PIE and check teardown before requesting the next world.
static int32 Cycle=0, StressCycles=0, StressSeconds=0, Second=0, StressReads=0;
static FRecorder* Active=nullptr;
static FRegistrations StressReports;

static void StressSave(FRecorder& R,bool Manual)
{
    const FString Previous=R.LastId;
    if(Manual) R.Toggle(); else R.Save();
    if(R.LastId.IsEmpty() || R.LastId==Previous || (Manual && !R.Recording()))
    {
        UE_LOG(LogTemp,Error,TEXT("Stress request refused cycle=%d"),Cycle);
        return;
    }
    UE_LOG(LogTemp,Display,TEXT("PW_REQUEST cycle=%d id=%s manual=%d second=%d"),Cycle,*R.LastId,Manual,Second);
}

// What Unreal's memory tracking holds under the capture tag. -1 when the editor runs without it.
static int64 StressTagged()
{
#if ENABLE_LOW_LEVEL_MEM_TRACKER
    if(FLowLevelMemTracker::IsEnabled())
        return FLowLevelMemTracker::Get().GetTagAmountForTracker(ELLMTracker::Default,
            FName(TEXT("PawnWireCapture")),ELLMTagSet::None);
#endif
    return -1;
}

static void StressTick(FRoster& Peers,FRecorder& R)
{
    Active=&R;
    auto* Seat=Peers.Find(TEXT("@c1"));
    if(!Seat || !Seat->World.IsValid() || Peers.Nodes.Num()!=3 || !R.CanSave()) return;
    auto* W=Seat->World.Get();
    const double Now=FPlatformTime::Seconds();
    if(!Stage)
    {
        if(!W->GetFirstPlayerController() || !W->GetFirstPlayerController()->GetCharacter()) return;
        StressReads=0;
        StressReports.AddCaptureReport(TEXT("test.stress"),[Session=Cycle](const AActor&){
            if(Session!=Cycle) { UE_LOG(LogTemp,Error,TEXT("Stale PIE callback")); }
            auto Data=MakeShared<FJsonObject>();
            Data->SetNumberField(TEXT("cycle"),Session);
            Data->SetNumberField(TEXT("step"),++StressReads);
            return Data;
        },TEXT("Character"),[](const UWorld& World,bool&)->const AActor*{
            auto* PC=World.GetFirstPlayerController();
            return PC ? PC->GetCharacter() : nullptr;
        });
        // The long session keeps the longest history, so that ever longer windows are saved until its first change of
        // mode. The restart sessions keep the usual 30 s.
        if(StressSeconds) R.SetSeconds(600);
        R.EveryTick(true);
        R.bTail=!StressSeconds && Cycle%3==1 && Cycle<StressCycles;
        Since=Now;
        Second=-1;
        Stage=1;
    }
    const double Elapsed=Now-Since;
    for(auto& Node:Peers.Nodes)
    {
        UWorld* World=Node.World.Get();
        if(!World) continue;
        auto* PC=World->GetFirstPlayerController();
        if(!PC || !PC->GetCharacter()) continue;
        PC->SetControlRotation(FRotator(-15,Elapsed*60,0));
        PC->GetCharacter()->AddMovementInput(FVector::ForwardVector,FMath::Sin(Elapsed*3));
    }
    if(Second>=int32(Elapsed)) return;
    ++Second;
    if(!StressSeconds)
    {
        if(Second==1 && Cycle%3==2 && Cycle<StressCycles) StressSave(R,true);
        if(Second==4)
        {
            if(!R.Recording()) StressSave(R,false);
            Running=false;
        }
        return;
    }
    const int Stop=FMath::Min(660,StressSeconds/2);
    if(Second==2) StressSave(R,true);
    if(Second==Stop && R.Recording()) R.Toggle();
    if(Second>=Stop && Second<StressSeconds)
    {
        const int Offset=Second-Stop;
        if(Offset%20==0)
        {
            R.SetMode(Offset%60==0 ? EHistory::Lite : EHistory::Full);
            R.EveryTick(Offset%60==40);
        }
        if(Offset%20==15) StressSave(R,false);
    }
    else if(Second<Stop && Second%60==15) StressSave(R,false);
    if(Second<StressSeconds)
    {
        if(auto* Actor=W->SpawnActor<AActor>()) Actor->Destroy();
        else { UE_LOG(LogTemp,Error,TEXT("Stress spawn failed")); }
        if(Second%15==0)
            for(int I=0;I<3;++I) { UE_LOG(LogTemp,Warning,TEXT("PW_CHURN %d %d"),Second,I); }
    }
    if(Second%15==0)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_SAMPLE second=%d used=%lld queue=%lld reads=%d tagged=%lld %s"),
            Second,R.TrialUsed(),R.TrialQueue(),StressReads,StressTagged(),*R.Summary());
    }
    if(Second==StressSeconds)
    {
        R.SetMode(EHistory::Off);
        R.EveryTick(false);
        R.SetMode(EHistory::Full);
    }
    if(Second==StressSeconds+5) StressSave(R,false);
    if(Second>StressSeconds+5 && !R.Pending) Running=false;
}

static double Cleared=0;
DEFINE_LATENT_AUTOMATION_COMMAND_ONE_PARAMETER(FDrainCycle,FAutomationTestBase*,Test);
bool FDrainCycle::Update()
{
    if(!Active) return true;
    auto& R=*Active;
    if(!Cleared)
    {
        if((GEditor->PlayWorld || R.Pending || R.TrialQueue() || R.TrialPacking()) && GetCurrentRunTime()<30) return false;
        StressReports.Reset();
        Test->TestTrue(TEXT("PIE and writer stopped"),!GEditor->PlayWorld && !R.Pending && !R.TrialQueue() && !R.InPlay() && !R.Recording());
        Test->TestEqual(TEXT("PIE retained last sampling choice"),R.EveryTick(),StressSeconds==0);
        R.EveryTick(false);
        R.SetMode(EHistory::Off);
        Cleared=FPlatformTime::Seconds();
        return false;
    }
    // The memory tracker adds up what its threads report once a frame, so the freed history leaves its total later.
    if(FPlatformTime::Seconds()-Cleared<2) return false;
    Test->TestTrue(TEXT("Cleared session"),R.TrialClean() && R.TrialUsed()==FCaptureBudget::Headroom && StressReads>0);
    UE_LOG(LogTemp,Display,TEXT("PW_DRAIN cycle=%d used=%lld peak=%lld reads=%d tagged=%lld"),
        Cycle,R.TrialUsed(),R.TrialPeak(),StressReads,StressTagged());
    R.SetMode(EHistory::Full);
    Cleared=0;
    Active=nullptr;
    return true;
}
