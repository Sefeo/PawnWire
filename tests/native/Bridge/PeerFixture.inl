// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in the unattended PlayTwice harness. Existing replicated
// movement is the request channel and PlayerState score is the reply channel.
namespace
{
    PawnWire::FRegistrations PeerProbes;
    FDelegateHandle GameTick;
    TMap<FString,TMap<UWorld*,PawnWire::FPublish>> Subscribers;
    int32 Round=0;
    FString RoundMode;
    TSharedPtr<FJsonObject> Witness;
    TMap<UWorld*,int32> LocalScore;
    bool Race=false, Guard=false, Decided=false;
    TSet<UWorld*> Started, Applied;
    int32 PeerErrors=0;    // 1 waits for still pawns, 2 for the run that moves them.

    struct FObservedInput
    {
        TMap<FString,double> Counts;
        FRotator Initial;
        double Start=0;
        bool HaveRotation=false;
        void Poll(UWorld* W)
        {
            auto* PC=W->GetFirstPlayerController();
            auto* V=W->GetGameViewport();
            if(!PC || !PC->IsLocalController() || !V || !V->Viewport) return;
            auto Add=[&](FString K,double Value=1.){ Counts.FindOrAdd(K)+=Value; };
            const bool Focused=V->Viewport->HasFocus();
            Add(Focused?TEXT("focused"):TEXT("background"));
            for(FKey K:{EKeys::Z,EKeys::Q,EKeys::F,EKeys::LeftMouseButton,EKeys::RightMouseButton,EKeys::MiddleMouseButton,
                       EKeys::MouseScrollUp,EKeys::MouseScrollDown})
            {
                FString Name=K.ToString();
                if(PC->WasInputKeyJustPressed(K))
                {
                    Add(Name+TEXT("_press"));
                    if(K==EKeys::Q) Start=FPlatformTime::Seconds();
                }
                if(PC->IsInputKeyDown(K)) Add(Name+TEXT("_held"));
                if(PC->WasInputKeyJustReleased(K))
                {
                    Add(Name+TEXT("_release"));
                    if(K==EKeys::Q) Add(TEXT("Q_ms"),(FPlatformTime::Seconds()-Start)*1000.);
                }
            }
            const auto Wheel=PC->GetInputAnalogKeyState(EKeys::MouseWheelAxis);
            if(Wheel) Add(Wheel>0?TEXT("wheel_up"):TEXT("wheel_down"));
            float X,Y;
            PC->GetInputMouseDelta(X,Y);
            Add(TEXT("dx"),FMath::Abs(X));
            Add(TEXT("dy"),FMath::Abs(Y));
            Add(TEXT("axis_x"),FMath::Abs(PC->GetInputAnalogKeyState(EKeys::MouseX)));
            Add(TEXT("axis_y"),FMath::Abs(PC->GetInputAnalogKeyState(EKeys::MouseY)));
            auto Rot=PC->GetControlRotation();
            if(HaveRotation)
            {
                auto Delta=(Rot-Initial).GetNormalized();
                Add(TEXT("yaw"),FMath::Abs(Delta.Yaw));
                Add(TEXT("pitch"),FMath::Abs(Delta.Pitch));
            }
            Initial=Rot;
            HaveRotation=true;
        }
    };
    TMap<UWorld*,FObservedInput> ObservedInput;
    DEFINE_LOG_CATEGORY_STATIC(LogPawnWirePeerFault,Log,All);
    // Eight distinct long errors fill a run's list, one of them five times, and a ninth overflows it.
    void LogPeerErrors()
    {
        for(int32 I=0; I<9; ++I)
            for(int32 Again=0; Again<(I ? 1 : 5); ++Again)
                UE_LOG(LogPawnWirePeerFault,Error,TEXT("PawnWire expected: peer fault %d %s"),I,
                    *FString::ChrN(400,TCHAR(TEXT('a')+I)));
    }
    void PeerGame(UWorld* World,ELevelTick,float)
    {
        if(PeerErrors && World && World->WorldType==EWorldType::PIE && World->GetNetMode()!=NM_Client &&
           World->GetGameState())
        {
            double Fastest=0;
            for(const auto& PS:World->GetGameState()->PlayerArray)
                if(PS && PS->GetPawn()) Fastest=FMath::Max(Fastest,FMath::Abs(PS->GetPawn()->GetVelocity().X));
            if(PeerErrors==1 && Fastest<1) PeerErrors=2;
            else if(PeerErrors==2 && Fastest>20) { PeerErrors=0; LogPeerErrors(); }
        }
        if(auto* Probe=ObservedInput.Find(World)) Probe->Poll(World);
        if(!Round || !World || World->WorldType!=EWorldType::PIE || !World->GetGameState()) return;
        const auto& Players=World->GetGameState()->PlayerArray;
        if(Players.Num()!=2 || !Players[0] || !Players[1]) return;
        auto Emit=[&](const FString& Name,APlayerState* Actor,const FString& Outcome)
        {
            auto* Fn=Subscribers.FindOrAdd(Name).Find(World);
            if(!Fn) return;
            auto Data=MakeShared<FJsonObject>();
            Data->SetNumberField(TEXT("actor"),Actor->GetPlayerId());
            Data->SetNumberField(TEXT("target"),Players[Players[0]==Actor ? 1 : 0]->GetPlayerId());
            Data->SetNumberField(TEXT("attempt_id"),Round);
            Data->SetStringField(TEXT("result"),Outcome);
            (*Fn)(Data);
        };
        for(const auto& PS:Players)
        {
            APawn* Pawn=PS->GetPawn();
            if(!Pawn) continue;
            const double X=Pawn->GetVelocity().X;
            if(!Race && Pawn->IsLocallyControlled() && X>20 && !Started.Contains(World))
            {
                Started.Add(World);
                Witness->SetNumberField(TEXT("predicted_by"),PS->GetPlayerId());
                if(RoundMode==TEXT("reject"))
                {
                    LocalScore.Add(World,Round*10+2);
                    Witness->SetNumberField(TEXT("predicted_score"),LocalScore[World]);
                }
                Emit(TEXT("demo.throw_started"),PS,RoundMode==TEXT("reject") ? TEXT("predicted_hit") : TEXT("started"));
            }
            if(World->GetNetMode()!=NM_Client && !Decided)
            {
                if(!Race && X< -20 && !Guard)
                {
                    Guard=true;
                    Emit(TEXT("demo.guard_active"),PS,TEXT("guard"));
                }
                if(Race ? FMath::Abs(X)>20 : X>20)
                {
                    Decided=true;
                    const bool Reject=RoundMode==TEXT("reject");
                    PS->SetScore(Round*10+(Reject ? 4 : Race ? 3 : Guard ? 1 : 2));
                    Witness->SetNumberField(TEXT("authority_score"),PS->GetScore());
                    Witness->SetNumberField(TEXT("actor_id"),PS->GetPlayerId());
                    PS->ForceNetUpdate();
                    Emit(TEXT("demo.resolved"),PS,Reject ? TEXT("rejected") : Race ? TEXT("claimed") : Guard ? TEXT("blocked") : TEXT("hit"));
                }
            }
            if(World->GetNetMode()==NM_Client && PS->GetScore()>Round*10 && !Applied.Contains(World))
            {
                Applied.Add(World);
                const int32 Code=int32(PS->GetScore())-Round*10;
                const bool Owner=Pawn->IsLocallyControlled();
                Witness->SetNumberField(Owner ? TEXT("owner_score") : TEXT("observer_score"),PS->GetScore());
                // Lose the gameplay application on the remote observer, after replication.
                const bool Omit=!Owner && RoundMode==TEXT("omit");
                if(!Omit) LocalScore.Add(World,int32(PS->GetScore()));
                Witness->SetNumberField(Owner ? TEXT("owner_display") : TEXT("observer_display"),LocalScore.FindRef(World));
                Witness->SetBoolField(Owner ? TEXT("owner_applied") : TEXT("observer_applied"),!Omit);
                if(!Omit) Emit(TEXT("demo.result_applied"),PS,Code==4 ? TEXT("rejected") :
                    Code==3 ? TEXT("claimed") : Code==1 ? TEXT("blocked") : TEXT("hit"));
            }
        }
    }

    void InstallPeerGame()
    {
        for(FString Name:{TEXT("demo.throw_started"),TEXT("demo.guard_active"),TEXT("demo.resolved"),TEXT("demo.result_applied")})
        {
            PawnWire::FCapability C;
            C.Name=Name;
            C.Kind=TEXT("event");
            if(Name==TEXT("demo.throw_started")) C.Meaning=TEXT("Throw started on the owning client (started).");
            else if(Name==TEXT("demo.guard_active")) C.Meaning=TEXT("Guard active on @s (guard).");
            else if(Name==TEXT("demo.resolved")) C.Meaning=TEXT("Decision on @s (blocked, hit or claimed).");
            else C.Meaning=TEXT("Replicated decision on each remote client (blocked, hit or claimed).");
            C.Fields=TEXT("actor:number,target:number,attempt_id:number,result:string");
            C.bMultiplayer=true;
            C.Subscribe=[Name](UWorld& W,PawnWire::FPublish Fn)->PawnWire::FDetach{
                auto& ByWorld=Subscribers.FindOrAdd(Name);
                if(ByWorld.Contains(&W)) return {};
                ByWorld.Add(&W,MoveTemp(Fn));
                return [Name,Key=&W]{Subscribers.FindOrAdd(Name).Remove(Key);};
            };
            PeerProbes.Add(MoveTemp(C));
        }
        GameTick=FWorldDelegates::OnWorldTickEnd.AddStatic(&PeerGame);
    }

    void ClosePeerGame()
    {
        Round=0;
        PeerErrors=0;
        if(GameTick.IsValid()) FWorldDelegates::OnWorldTickEnd.Remove(GameTick);
        GameTick.Reset();
        PeerProbes.Reset();
        Subscribers.Reset();
        ObservedInput.Reset();
        Witness.Reset();
        LocalScore.Reset();
    }
}

TSharedPtr<FJsonObject> PawnWireObserveInput(UWorld* W,bool Reset)
{
    auto R=MakeShared<FJsonObject>();
    if(!GameTick.IsValid() || !W) return R;
    if(Reset) ObservedInput.Add(W,FObservedInput{});
    for(auto& Pair:ObservedInput.FindOrAdd(W).Counts) R->SetNumberField(Pair.Key,Pair.Value);
    return R;
}
