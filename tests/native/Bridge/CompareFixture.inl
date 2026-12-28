// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// What the Stage F probes ask about and the other fixtures lack. Used by tests/stock_probe_live.py.
static FString CompareSpawnAmmo(UWorld* World,const TCHAR* Name,const FVector& At,int32 Count,int32 Clip,int32 Reserve)
{
    FActorSpawnParameters Spawn;
    Spawn.Name=Name;
    Spawn.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Required_ErrorAndReturnNull;
    Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    auto* Actor=World->SpawnActor<APawnWireCrateProbe>(At,FRotator::ZeroRotator,Spawn);
    if (!Actor) return TEXT("fixture_unavailable");
    Actor->AmmoCount=Count;
    if (Clip>0)
    {
        auto* Part=NewObject<UPawnWireMagazine>(Actor,TEXT("Magazine"));
        Part->AmmoInClip=Clip;
        Part->AmmoReserve=Reserve;
        Actor->AddInstanceComponent(Part);
        Part->RegisterComponent();
    }
    return TEXT("ok");
}

// Ammunition: two actors near the player, one of them with a component, one far away, and the player's own.
// Once per Play session: the names are taken after that.
static FString CompareAmmo(UWorld* World,APawn* Pawn)
{
    const FVector At=Pawn->GetActorLocation();
    const FVector Ahead=Pawn->GetActorForwardVector(), Right=Pawn->GetActorRightVector();
    if (CompareSpawnAmmo(World,TEXT("SupplyCrate"),At+Ahead*300+Right*200,24,0,0)!=TEXT("ok") ||
        CompareSpawnAmmo(World,TEXT("WeaponRack"),At-Ahead*400,5,7,90)!=TEXT("ok") ||
        CompareSpawnAmmo(World,TEXT("FarCrate"),At+Ahead*6000,99,0,0)!=TEXT("ok")) return TEXT("fixture_unavailable");
    auto* Own=NewObject<UPawnWireMagazine>(Pawn,TEXT("Weapon"));
    Own->AmmoInClip=12;
    Own->AmmoReserve=48;
    Pawn->AddInstanceComponent(Own);
    Own->RegisterComponent();
    return TEXT("ok");
}

// One actor with 120 mesh components and its ammunition on the last one. Its own command, because the
// Stage F probe asks for every ammunition value near the player.
static FString CompareLarge(UWorld* World,APawn* Pawn)
{
    if (CompareSpawnAmmo(World,TEXT("Warehouse"),Pawn->GetActorLocation()-Pawn->GetActorForwardVector()*800,1,0,0)!=TEXT("ok"))
        return TEXT("fixture_unavailable");
    for (TActorIterator<APawnWireCrateProbe> It(World); It; ++It)
    {
        if (It->GetFName()!=TEXT("Warehouse")) continue;
        for (int32 I=0; I<120; ++I)
        {
            auto* Wall=NewObject<UStaticMeshComponent>(*It,*FString::Printf(TEXT("Wall_%d"),I));
            Wall->SetupAttachment(It->GetRootComponent());
            It->AddInstanceComponent(Wall);
            Wall->RegisterComponent();
        }
        auto* Last=NewObject<UPawnWireMagazine>(*It,TEXT("LastShelf"));
        Last->AmmoInClip=77;
        It->AddInstanceComponent(Last);
        Last->RegisterComponent();
        return TEXT("ok");
    }
    return TEXT("fixture_unavailable");
}

static TWeakObjectPtr<AActor> GCompareEnemy;

// Once per Play session, after nothing else: it spawns the coverage_state fixture itself.
static FString CompareSetup(UWorld* World,APlayerController* PC)
{
    APawn* Pawn=PC->GetPawn();
    if (!Pawn) return TEXT("no_pawn");
    const FString State=StateFixture(World,PC);
    if (State!=TEXT("ok")) return State;
    const FVector At=Pawn->GetActorLocation();
    const FVector Ahead=Pawn->GetActorForwardVector(), Right=Pawn->GetActorRightVector();

    // A value that is true for three frames, and one more door that the flash key works.
    auto* Flash=SpawnStateProbe(World,TEXT("StateFlash"),EKeys::O,At+Ahead*200-Right*300);
    if (!Flash) return TEXT("fixture_unavailable");
    Flash->bFlashes=true;

    if (CompareAmmo(World,Pawn)!=TEXT("ok")) return TEXT("fixture_unavailable");

    // Epic's combat enemy, without its AI, so that it stays where it is.
    UClass* Class=LoadClass<APawn>(nullptr,
        TEXT("/Game/Variant_Combat/Blueprints/AI/BP_CombatEnemy.BP_CombatEnemy_C"));
    if (!Class) return TEXT("no_enemy_class");
    APawn* Enemy=World->SpawnActorDeferred<APawn>(Class,FTransform(At+Ahead*500),nullptr,nullptr,
        ESpawnActorCollisionHandlingMethod::AdjustIfPossibleButAlwaysSpawn);
    if (!Enemy) return TEXT("fixture_unavailable");
    Enemy->AutoPossessAI=EAutoPossessAI::Disabled;
    Enemy->FinishSpawning(FTransform(At+Ahead*500));
    GCompareEnemy=Enemy;
    auto* Health=FindFProperty<FNumericProperty>(Class,TEXT("Current HP"));
    if (!Health) return TEXT("no_enemy_health");
    void* Value=Health->ContainerPtrToValuePtr<void>(Enemy);
    if (Health->IsFloatingPoint()) Health->SetFloatingPointPropertyValue(Value,3.0);
    else Health->SetIntPropertyValue(Value,static_cast<int64>(3));

    auto* Player=PC->GetPlayerState<APlayerState>();
    if (!Player) return TEXT("no_player_state");
    Player->SetScore(1250);

    // Two actions that fail, one for each route, so that each route's first press is the first. Bound to
    // player input, which keys from either route reach.
    auto* Input=NewObject<UInputComponent>(PC);
    Input->RegisterComponent();
    const TPair<FKey,const TCHAR*> Failures[]={{EKeys::I,TEXT("save slot could not be written")},
        {EKeys::N,TEXT("inventory could not be loaded")}};
    for (const auto& Failure:Failures)
    {
        FInputKeyBinding Binding(FInputChord(Failure.Key),IE_Pressed);
        Binding.KeyDelegate.GetDelegateForManualSet().BindLambda([Said=Failure.Value]
            { UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: %s"),Said); });
        Input->KeyBindings.Add(Binding);
    }
    PC->PushInputComponent(Input);
    return TEXT("ok");
}

static FString CompareFixture(UWorld* World,APlayerController* PC,const FString& Command)
{
    if (!PC) return TEXT("no_player");
    if (Command==TEXT("compare_setup")) return CompareSetup(World,PC);
    if (Command==TEXT("compare_ammo")) return PC->GetPawn() ? CompareAmmo(World,PC->GetPawn()) : FString(TEXT("no_pawn"));
    if (Command==TEXT("compare_large")) return PC->GetPawn() ? CompareLarge(World,PC->GetPawn()) : FString(TEXT("no_pawn"));
    if (Command==TEXT("compare_reset"))
    {
        for (TActorIterator<APawnWireStateProbe> It(World); It; ++It) It->Reset();
        return TEXT("ok");
    }
    if (Command==TEXT("compare_truth"))
    {
        int32 Flashes=0;
        bool bDoor=false, bLocked=false;
        for (TActorIterator<APawnWireStateProbe> It(World); It; ++It)
        {
            if (It->GetFName()==TEXT("StateFlash")) Flashes=It->Flashes;
            if (It->GetFName()==TEXT("StateDoor")) bDoor=It->bOpen;
            if (It->GetFName()==TEXT("StateLocked")) bLocked=It->bOpen;
        }
        return FString::Printf(TEXT("flashes=%d door=%d locked=%d"),Flashes,bDoor,bLocked);
    }
    return TEXT("unknown_fixture_command");
}
