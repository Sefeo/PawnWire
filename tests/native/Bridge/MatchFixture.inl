// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in the test host. Does to a multiplayer match what a game does on its own: death,
// respawn, a player joining or leaving, a new input mapping, a pause and a console.
#include "PlayState.h"

namespace
{
    DEFINE_LOG_CATEGORY_STATIC(LogPawnWireMatch,Log,All);
    bool CheckResolvedMappings(APlayerController* PC)
    {
        const auto* Input=PC ? Cast<UEnhancedPlayerInput>(PC->PlayerInput) : nullptr;
        if (!Input || !IsInGameThread()) return false;
        const auto Actual=PawnWire::LegacyMappings(*Input);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 8, 0)
        const auto Expected=Input->GetEnhancedActionMappingsView();
        if (Actual.Num()!=Expected.Num()) return false;
        for (int32 I=0;I<Actual.Num();++I)
        {
            if (Actual[I].Action!=Expected[I].Action || Actual[I].Key!=Expected[I].Key ||
                (Actual[I].Action && Actual[I].Action->ValueType!=Expected[I].Action->ValueType)) return false;
        }
#endif
        return !Actual.IsEmpty();
    }

    struct FMatchFixture
    {
        TWeakObjectPtr<UWorld> Watched;     // The client whose K press kills.
        int32 Victim=INDEX_NONE;            // PlayerState ID.
        double RespawnAt=0, Delay=1;
        TWeakObjectPtr<UWorld> Server;
        TWeakObjectPtr<APlayerState> Hidden;
        TArray<TStrongObjectPtr<UObject>> Kept;
        TWeakObjectPtr<UInputMappingContext> PriorityContext;
        TWeakObjectPtr<UBlueprint> Ghost;   // The state fixture's Blueprint that a test recompiles.
        int32 Recompiles=0;
        FDelegateHandle Tick;
    } Match;

    APlayerController* MatchController(UWorld* Server,int32 Id)
    {
        if(!Server || !Server->GetGameState()) return nullptr;
        for(const auto& PS:Server->GetGameState()->PlayerArray)
            if(PS && PS->GetPlayerId()==Id) return PS->GetPlayerController();
        return nullptr;
    }
    bool MatchKill(UWorld* Server,int32 Id)
    {
        auto* PC=MatchController(Server,Id);
        if(!PC || !PC->GetPawn()) return false;
        PC->GetPawn()->Destroy();
        return true;
    }
    bool MatchRespawn(UWorld* Server,int32 Id)
    {
        auto* PC=MatchController(Server,Id);
        auto* Mode=Server ? Server->GetAuthGameMode() : nullptr;
        if(!PC || !Mode || PC->GetPawn()) return false;
        Mode->RestartPlayer(PC);
        return PC->GetPawn()!=nullptr;
    }
    void MatchTick(UWorld* World,ELevelTick,float)
    {
        if(World!=Match.Server.Get() && World!=Match.Watched.Get()) return;
        if(World==Match.Watched.Get() && Match.Victim!=INDEX_NONE)
        {
            auto* PC=World->GetFirstPlayerController();
            if(PC && PC->WasInputKeyJustPressed(EKeys::K) && MatchKill(Match.Server.Get(),Match.Victim))
            {
                Match.RespawnAt=FPlatformTime::Seconds()+Match.Delay;
                Match.Watched.Reset();
            }
        }
        if(World==Match.Server.Get() && Match.RespawnAt && FPlatformTime::Seconds()>=Match.RespawnAt)
        {
            Match.RespawnAt=0;
            MatchRespawn(World,Match.Victim);
        }
    }
    void CloseMatchFixture()
    {
        if(Match.Tick.IsValid()) FWorldDelegates::OnWorldTickEnd.Remove(Match.Tick);
        Match=FMatchFixture();
    }
}

TSharedPtr<FJsonObject> PawnWireStateCommand(UWorld* Server,UWorld* Seat,const TSharedPtr<FJsonObject>& Q,
    const FString& Command);    // PeerStateFixture.inl
TSharedPtr<FJsonObject> PawnWireToolsCommand(UWorld* Seat,const TSharedPtr<FJsonObject>& Q,
    const FString& Command);    // ToolsFixture.inl

TSharedPtr<FJsonObject> PawnWireMatchProbe(UWorld* Server,UWorld* Seat,UWorld* By,const TSharedPtr<FJsonObject>& Q)
{
    auto R=MakeShared<FJsonObject>();
    const FString Command=Q->GetStringField(TEXT("command"));
    if(Command.StartsWith(TEXT("state_")) || Command.StartsWith(TEXT("peer_game")))
        return PawnWireStateCommand(Server,Seat,Q,Command);
    if(Command.StartsWith(TEXT("tools_"))) return PawnWireToolsCommand(Seat,Q,Command);
    auto Done=[&](bool Ok){ R->SetStringField(TEXT("status"),Ok ? TEXT("ok") : TEXT("failed")); return R; };
    if(!Match.Tick.IsValid()) Match.Tick=FWorldDelegates::OnWorldTickEnd.AddStatic(&MatchTick);
    Match.Server=Server;
    auto* PC=Seat ? Seat->GetFirstPlayerController() : nullptr;
    const int32 Id=PC && PC->PlayerState ? PC->PlayerState->GetPlayerId() : INDEX_NONE;
    double Delay=0;
    if(Command==TEXT("compare_mappings")) return Done(CheckResolvedMappings(PC));
    if(Command==TEXT("join")) { GEditor->RequestLateJoin(); return Done(true); }
    if(Command==TEXT("error"))
    {
        UE_LOG(LogPawnWireMatch,Error,TEXT("PawnWire expected: match error"));
        return Done(true);
    }
    if(Command==TEXT("pause") || Command==TEXT("unpause"))
    {
        // A dedicated server has no local player to pause through.
        if(!Server || !Server->GetGameState() || Server->GetGameState()->PlayerArray.IsEmpty()) return Done(false);
        Server->GetWorldSettings()->SetPauserPlayerState(
            Command==TEXT("pause") ? Server->GetGameState()->PlayerArray[0].Get() : nullptr);
        return Done(true);
    }
    if(!Seat) return Done(false);
    if(Command==TEXT("leave")) { GEngine->Exec(Seat,TEXT("disconnect")); return Done(true); }
    if(Command==TEXT("kill"))
    {
        if(!MatchKill(Server,Id)) return Done(false);
        if(Q->TryGetNumberField(TEXT("respawn_s"),Delay)) { Match.Victim=Id; Match.RespawnAt=FPlatformTime::Seconds()+Delay; }
        return Done(true);
    }
    if(Command==TEXT("respawn")) return Done(MatchRespawn(Server,Id));
    if(Command==TEXT("replace")) return Done(MatchKill(Server,Id) && MatchRespawn(Server,Id));
    // K pressed on "by" kills this seat's pawn, which comes back after respawn_s.
    if(Command==TEXT("arm_kill"))
    {
        Match.Victim=Id;
        Match.Delay=Q->TryGetNumberField(TEXT("respawn_s"),Delay) ? Delay : 1;
        Match.Watched=By;
        return Done(Id!=INDEX_NONE && By);
    }
    if(Command==TEXT("console") || Command==TEXT("console_close"))
    {
        auto* View=Seat->GetGameViewport();
        if(!View || !View->ViewportConsole) return Done(false);
        const bool Open=Command==TEXT("console");
        View->ViewportConsole->FakeGotoState(Open ? FName(TEXT("Typing")) : NAME_None);
        return Done(View->ViewportConsole->ConsoleActive()==Open);
    }
    if(!PC) return Done(false);
    // The client forgets whose pawn it has, so the server's copy cannot be matched to it.
    if(Command==TEXT("unidentify"))
    {
        if(!PC->GetPawn() || !PC->GetPawn()->GetPlayerState()) return Done(false);
        Match.Hidden=PC->GetPawn()->GetPlayerState();
        PC->GetPawn()->SetPlayerState(nullptr);
        return Done(true);
    }
    if(Command==TEXT("identify"))
    {
        if(!PC->GetPawn() || !Match.Hidden.IsValid()) return Done(false);
        PC->GetPawn()->SetPlayerState(Match.Hidden.Get());
        return Done(true);
    }
    // The lower-priority action starts with two keys. A second context
    // consumes one of them until it is removed during the hold.
    if(Command==TEXT("priority_add") || Command==TEXT("priority_remove"))
    {
        auto* Local=PC->GetLocalPlayer();
        auto* Subsystem=Local ? Local->GetSubsystem<UEnhancedInputLocalPlayerSubsystem>() : nullptr;
        if(!Subsystem) return Done(false);
        if(Command==TEXT("priority_remove"))
        {
            if(!Match.PriorityContext.IsValid()) return Done(false);
            Subsystem->RemoveMappingContext(Match.PriorityContext.Get());
            Match.PriorityContext.Reset();
            return Done(true);
        }
        auto* Low=NewObject<UInputMappingContext>(GetTransientPackage());
        auto* High=NewObject<UInputMappingContext>(GetTransientPackage());
        Match.Kept.Emplace(Low);
        Match.Kept.Emplace(High);
        auto* First=NewObject<UInputAction>(Low,TEXT("IA_WireLow"));
        auto* Second=NewObject<UInputAction>(High,TEXT("IA_WireHigh"));
        Low->MapKey(First,EKeys::J);
        Low->MapKey(First,EKeys::L);
        High->MapKey(Second,EKeys::J);
        Subsystem->AddMappingContext(Low,101);
        Subsystem->AddMappingContext(High,102);
        Match.PriorityContext=High;
        return Done(true);
    }
    if(Command==TEXT("shadow") || Command==TEXT("drop") || Command==TEXT("restore"))
        return Done(MappingTrial(PC,Command));
    // "extra" binds a new action, as a weapon does. "remap" adds a key to the named action.
    if(Command==TEXT("extra") || Command==TEXT("remap"))
    {
        auto* Local=PC->GetLocalPlayer();
        auto* Input=Cast<UEnhancedPlayerInput>(PC->PlayerInput);
        auto* Subsystem=Local ? Local->GetSubsystem<UEnhancedInputLocalPlayerSubsystem>() : nullptr;
        if(!Input || !Subsystem) return Done(false);
        const UInputAction* Action=nullptr;
        if(Command==TEXT("remap"))
        {
            const FString Name=Q->GetStringField(TEXT("action"));
            for(const auto& Mapping:PawnWire::ResolvedMappings(Input))
                if(Mapping.Action && Mapping.Action->GetName()==Name) Action=Mapping.Action;
        }
        else
        {
            auto* New=NewObject<UInputAction>(GetTransientPackage(),
                MakeUniqueObjectName(GetTransientPackage(),UInputAction::StaticClass(),TEXT("IA_Extra")));
            Match.Kept.Emplace(New);
            Action=New;
        }
        if(!Action) return Done(false);
        auto* Context=NewObject<UInputMappingContext>(GetTransientPackage());
        Match.Kept.Emplace(Context);
        Context->MapKey(Action,EKeys::J);
        Subsystem->AddMappingContext(Context,1);
        Subsystem->RequestRebuildControlMappings(FModifyContextOptions(),EInputMappingRebuildType::Rebuild);
        return Done(true);
    }
    return Done(false);
}
