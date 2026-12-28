// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Pawns that PawnWire was not written for, and game state to read. Used by tests/coverage_live.py.
namespace
{
    TWeakObjectPtr<APawnWireValueProbe> ValueProbe;
    TWeakObjectPtr<AActor> GameProbe;
    TWeakObjectPtr<UActorComponent> ValueComponent;
    FString ValueFault;

    FIntProperty* ProbeInt(UObject* O,const TCHAR* Key)
    {
        return FindFProperty<FIntProperty>(O->GetClass(),Key);
    }

    void AddValueComponent(UClass* Class)
    {
        auto* C=NewObject<UActorComponent>(ValueProbe.Get(),Class,TEXT("Gauge"),RF_Transient);
        ValueProbe->AddInstanceComponent(C);
        C->RegisterComponent();
        ValueComponent=C;
    }

    UBlueprint* ValueBlueprint(UClass* Base,const TCHAR* Name)
    {
        auto* Package=CreatePackage(*(TEXT("/Game/PWValue_")+FGuid::NewGuid().ToString()+TEXT("/")+Name));
        Package->SetFlags(RF_Transient);
        auto* BP=FKismetEditorUtilities::CreateBlueprint(Base,Package,Name,BPTYPE_Normal,
            UBlueprint::StaticClass(),UBlueprintGeneratedClass::StaticClass());
        BP->SetFlags(RF_Transient);
        return BP;
    }
}

APawnWireValueProbe::APawnWireValueProbe()
{
    PrimaryActorTick.bCanEverTick=true;
    SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Root")));
}

void APawnWireValueProbe::Tick(float Seconds)
{
    Super::Tick(Seconds);
    if (ValueProbe.Get()!=this) return;
    auto* PC=GetWorld()->GetFirstPlayerController();
    if (PC && PC->IsInputKeyDown(EKeys::K)) ++Presses;
    if (ValueFault==TEXT("reset")) ProbeInt(this,TEXT("SharedCount"))->SetPropertyValue_InContainer(this,4);
}

// Inject failures only. None of these can turn a denial into permission.
void PawnWireValueFault(UWorld* World,const TCHAR* Phase,ENetMode& Mode,int32& Games)
{
    if (!ValueProbe.IsValid() || ValueProbe->GetWorld()!=World) return;
    const FString At(Phase);
    if (ValueFault==At+TEXT("_client")) Mode=NM_Client;
    if (ValueFault==At+TEXT("_listen")) Mode=NM_ListenServer;
    if (ValueFault==At+TEXT("_dedicated")) Mode=NM_DedicatedServer;
    if (ValueFault==At+TEXT("_multi")) ++Games;
    if (At==TEXT("write") && ValueFault==TEXT("destroy")) ValueProbe->Destroy();
    if (At==TEXT("write") && ValueFault==TEXT("swap") && ValueComponent.IsValid())
    {
        auto* Old=ValueComponent.Get();
        auto* Class=Old->GetClass();
        Old->DestroyComponent();
        Old->Rename(nullptr,GetTransientPackage(),REN_DontCreateRedirectors|REN_NonTransactional);
        AddValueComponent(Class);
    }
    if (At==TEXT("verify") && ValueFault==TEXT("vanish")) ValueProbe->Destroy();
}

static FString ValueFixture(UWorld* World,APlayerController* PC,const FString& Op)
{
    if (Op==TEXT("game_spawn"))
    {
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/LabGame.LabGameProbe"));
        if (!Class || !Class->HasAnyClassFlags(CLASS_Native)) return TEXT("game_probe_not_staged");
        if (GameProbe.IsValid() && GameProbe->GetWorld()==World) GameProbe->Destroy();
        FActorSpawnParameters Params;
        Params.ObjectFlags|=RF_Transient;
        GameProbe=World->SpawnActor<AActor>(Class,PC->GetPawn()->GetActorLocation()+FVector(120,0,0),
            FRotator::ZeroRotator,Params);
        if (!GameProbe.IsValid()) return TEXT("game_spawn_failed");
        auto* PublicHP=ProbeInt(GameProbe.Get(),TEXT("PublicHP"));
        auto* ProtectedHP=ProbeInt(GameProbe.Get(),TEXT("ProtectedHP"));
        if (!PublicHP || !ProtectedHP || PublicHP->GetOwnerClass()!=Class || ProtectedHP->GetOwnerClass()!=Class ||
            !PublicHP->HasAllPropertyFlags(CPF_BlueprintVisible|CPF_NativeAccessSpecifierPublic) ||
            !ProtectedHP->HasAllPropertyFlags(CPF_BlueprintVisible|CPF_NativeAccessSpecifierProtected) ||
            PublicHP->HasAnyPropertyFlags(CPF_BlueprintReadOnly) || ProtectedHP->HasAnyPropertyFlags(CPF_BlueprintReadOnly))
            return TEXT("game_access_flags");
        return TEXT("ok");
    }
    if (Op==TEXT("game_seen"))
    {
        auto* Game=GameProbe.Get();
        if (!Game || Game->GetWorld()!=World) return TEXT("gone");
        return FString::Printf(TEXT("%d %d"),ProbeInt(Game,TEXT("PublicHP"))->GetPropertyValue_InContainer(Game),
            ProbeInt(Game,TEXT("ProtectedHP"))->GetPropertyValue_InContainer(Game));
    }
    if (Op==TEXT("hp_flags"))
    {
        for (TActorIterator<AActor> It(World); It; ++It)
        {
            auto* A=*It;
            if (!A->GetClass()->GetName().StartsWith(TEXT("BP_CombatEnemy"))) continue;
            auto* P=FindFProperty<FProperty>(A->GetClass(),TEXT("Current HP"));
            if (!P) continue;
            FString Details=FString::Printf(TEXT("%s %s flags=%llx notify=%s accessor=%d begun=%d visible=%d"),
                *P->GetPathName(),*P->GetCPPType(),uint64(P->GetPropertyFlags()),*P->RepNotifyFunc.ToString(),
                P->HasSetterOrGetter(),A->HasActorBegunPlay(),A->GetLevel()->bIsVisible);
            for (const TCHAR* Key:{TEXT("BlueprintPrivate"),TEXT("BlueprintSetter"),TEXT("FieldNotify"),
                TEXT("PasswordField"),TEXT("ClampMin"),TEXT("ClampMax"),TEXT("UIMin"),TEXT("UIMax")})
                if (P->HasMetaData(Key)) Details+=FString::Printf(TEXT(" %s=[%s]"),Key,*P->GetMetaData(Key));
            return Details;
        }
        return TEXT("no_enemy");
    }
    if (Op==TEXT("spawn"))
    {
        ValueFault.Reset();
        if (ValueProbe.IsValid() && ValueProbe->GetWorld()==World) ValueProbe->Destroy();
        auto* BP=ValueBlueprint(APawnWireValueProbe::StaticClass(),TEXT("BP_ValueTwin"));
        const auto Int=UEdGraphSchema_K2::PC_Int;
        for (const TCHAR* Name:{TEXT("PlainCount"),TEXT("EditLocked"),TEXT("Configured"),TEXT("EditorValue"),
             TEXT("OldValue"),TEXT("HiddenValue"),TEXT("NoNetNotify"),TEXT("ReadOnlyCount"),
             TEXT("PrivateCount"),TEXT("SecretCount"),TEXT("SetterCount"),TEXT("NotifyField"),TEXT("ClampCount"),TEXT("BadBound")})
            StateVariable(BP,Name,Int,TEXT("4"),false);
        StateVariable(BP,TEXT("SharedCount"),Int,TEXT("4"),true);
        StateVariable(BP,TEXT("NotifyCount"),Int,TEXT("4"),true,TEXT("OnRep_NotifyCount"));
        StateVariable(BP,TEXT("Callbacks"),Int,TEXT("0"),false);
        StateVariable(BP,TEXT("EnabledTwin"),UEdGraphSchema_K2::PC_Boolean,TEXT("false"),false);
        StateNotify(BP,TEXT("OnRep_NotifyCount"),TEXT("NotifyCount"),TEXT("Callbacks"));
        FKismetEditorUtilities::CompileBlueprint(BP);
        if (BP->Status==BS_Error || !BP->GeneratedClass) return TEXT("actor_compile");
        auto* ComponentBP=ValueBlueprint(UActorComponent::StaticClass(),TEXT("BP_ValueGauge"));
        StateVariable(ComponentBP,TEXT("Charge"),Int,TEXT("4"),false);
        FKismetEditorUtilities::CompileBlueprint(ComponentBP);
        if (ComponentBP->Status==BS_Error || !ComponentBP->GeneratedClass) return TEXT("component_compile");
        FActorSpawnParameters Spawn;
        Spawn.ObjectFlags|=RF_Transient;
        ValueProbe=World->SpawnActor<APawnWireValueProbe>(BP->GeneratedClass,
            PC->GetPawn()->GetActorLocation()+FVector(120,0,0),FRotator::ZeroRotator,Spawn);
        if (!ValueProbe.IsValid()) return TEXT("spawn_failed");
        AddValueComponent(ComponentBP->GeneratedClass);
        auto* A=ValueProbe.Get();
        ProbeInt(A,TEXT("EditLocked"))->SetPropertyFlags(CPF_EditConst);
        ProbeInt(A,TEXT("Configured"))->SetPropertyFlags(CPF_Config);
        ProbeInt(A,TEXT("EditorValue"))->SetPropertyFlags(CPF_EditorOnly);
        ProbeInt(A,TEXT("OldValue"))->SetPropertyFlags(CPF_Deprecated);
        ProbeInt(A,TEXT("HiddenValue"))->ClearPropertyFlags(CPF_BlueprintVisible);
        ProbeInt(A,TEXT("NoNetNotify"))->RepNotifyFunc=TEXT("OnRep_NotifyCount");
        ProbeInt(A,TEXT("ReadOnlyCount"))->SetPropertyFlags(CPF_BlueprintReadOnly);
        ProbeInt(A,TEXT("PrivateCount"))->SetMetaData(TEXT("BlueprintPrivate"),TEXT("true"));
        ProbeInt(A,TEXT("SetterCount"))->SetMetaData(TEXT("BlueprintSetter"),TEXT("SetCount"));
        ProbeInt(A,TEXT("NotifyField"))->SetMetaData(TEXT("FieldNotify"),TEXT("true"));
        ProbeInt(A,TEXT("PlainCount"))->SetMetaData(TEXT("ClampMax"),TEXT(""));
        ProbeInt(A,TEXT("SharedCount"))->SetMetaData(TEXT("ClampMax"),TEXT(""));
        ProbeInt(A,TEXT("BadBound"))->SetMetaData(TEXT("ClampMax"),TEXT("oops"));
        ProbeInt(A,TEXT("ClampCount"))->SetMetaData(TEXT("ClampMax"),TEXT("5"));
        BP->GetPackage()->SetDirtyFlag(false);
        ComponentBP->GetPackage()->SetDirtyFlag(false);
        auto* Plain=ProbeInt(A,TEXT("PlainCount"));
        auto* Shared=ProbeInt(A,TEXT("SharedCount"));
        auto* Notify=ProbeInt(A,TEXT("NotifyCount"));
        if (!Plain->HasAllPropertyFlags(CPF_BlueprintVisible|CPF_DisableEditOnInstance) ||
            Plain->HasAnyPropertyFlags(CPF_Net|CPF_RepNotify) ||
            (Shared->GetPropertyFlags()^Plain->GetPropertyFlags())!=CPF_Net ||
            !Notify->HasAllPropertyFlags(CPF_Net|CPF_RepNotify) || Notify->RepNotifyFunc.IsNone() ||
            !A->FindFunction(Notify->RepNotifyFunc)) return FString::Printf(TEXT("wrong_flags %llx %llx %llx"),
                uint64(Plain->GetPropertyFlags()),uint64(Shared->GetPropertyFlags()),uint64(Notify->GetPropertyFlags()));
        return TEXT("ok");
    }
    auto* A=ValueProbe.Get();
    if (!A || A->GetWorld()!=World) return TEXT("gone");
    if (Op==TEXT("cross"))
    {
        PawnWire::FLiveReads Forged;
        Forged.Actors.Add({TEXT("tforged"),A});
        auto Args=MakeShared<FJsonObject>();
        Args->SetStringField(TEXT("path"),TEXT("tforged:PlainCount"));
        Args->SetNumberField(TEXT("value"),8);
        PawnWire::FSetupValue Pin;
        auto* Other=GEditor->GetEditorWorldContext().World();
        FString Reason;
        if (!Other || Other==World || !Pin.Bind(Args,World,PC->GetPawn(),Forged,Reason)) return TEXT("bad_control");
        PawnWire::FSetupValue Cross;
        return Cross.Bind(Args,Other,PC->GetPawn(),Forged,Reason) ? TEXT("accepted_cross_world") : TEXT("ok");
    }
    if (Op==TEXT("seen"))
    {
        auto* C=ValueComponent.Get();
        if (!C || A->GetClass()->GetPackage()->IsDirty() || C->GetClass()->GetPackage()->IsDirty()) return TEXT("dirty");
        for (const TCHAR* Name:{TEXT("EditLocked"),TEXT("Configured"),TEXT("EditorValue"),TEXT("OldValue"),
            TEXT("HiddenValue"),TEXT("NoNetNotify"),TEXT("ReadOnlyCount"),TEXT("PrivateCount"),TEXT("SecretCount"),TEXT("SetterCount"),
            TEXT("NotifyField"),TEXT("ClampCount"),TEXT("BadBound"),TEXT("NotifyCount")})
            if (ProbeInt(A,Name)->GetPropertyValue_InContainer(A)!=4) return TEXT("mutated");
        return FString::Printf(TEXT("%d %d %d %d %d %d"),A->Presses,ProbeInt(A,TEXT("Callbacks"))->GetPropertyValue_InContainer(A),
            ProbeInt(A,TEXT("PlainCount"))->GetPropertyValue_InContainer(A),
            ProbeInt(A,TEXT("SharedCount"))->GetPropertyValue_InContainer(A),
            ProbeInt(C,TEXT("Charge"))->GetPropertyValue_InContainer(C),A->BridgeField);
    }
    ValueFault=Op;
    return TEXT("ok");
}

APawnWireStateProbe::APawnWireStateProbe()
{
    PrimaryActorTick.bCanEverTick=true;
    Hinge=CreateDefaultSubobject<USceneComponent>(TEXT("Hinge"));
    SetRootComponent(Hinge);
    Items.SetNum(2);
    Items[1].Count=4;
}

void APawnWireStateProbe::Tick(float Seconds)
{
    Super::Tick(Seconds);
    const auto* PC=GetWorld()->GetFirstPlayerController();
    const bool Down=Key.IsValid() && PC && PC->IsInputKeyDown(Key);
    const double Now=GetWorld()->GetTimeSeconds();
    if (Down && !bDown) { ++Presses; if (PressedAt<0) PressedAt=Now; }
    bDown=Down;
    if (FlashTicks>0 && --FlashTicks==0) bFlash=false;
    if (PressedAt<0 || Now-PressedAt<.5) return;
    PressedAt=-1;
    if (bFlashes) { bFlash=true; FlashTicks=3; ++Flashes; }
    else if (bVanishes) Destroy();
    else if (!bLocked)
    {
        bOpen=true;
        Phase=EPawnWireDoorPhase::Open;
        Health-=60;
        ++Uses;
    }
}

static APawnWireStateProbe* SpawnStateProbe(UWorld* World,const TCHAR* Name,FKey Key,const FVector& At)
{
    FActorSpawnParameters Spawn;
    Spawn.Name=Name;
    Spawn.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Required_ErrorAndReturnNull;
    Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    auto* Probe=World->SpawnActor<APawnWireStateProbe>(At,FRotator::ZeroRotator,Spawn);
    if (Probe) Probe->Key=Key;
    return Probe;
}

// Once per Play session. The names are the ones the test reads.
static FString StateFixture(UWorld* World,APlayerController* PC)
{
    if (!PC->GetPawn()) return TEXT("no_pawn");
    const FVector At=PC->GetPawn()->GetActorLocation()+PC->GetPawn()->GetActorForwardVector()*200;
    auto* Door=SpawnStateProbe(World,TEXT("StateDoor"),EKeys::K,At);
    auto* Locked=SpawnStateProbe(World,TEXT("StateLocked"),EKeys::K,At+FVector(0,150,0));
    auto* Doomed=SpawnStateProbe(World,TEXT("StateDoomed"),EKeys::J,At+FVector(0,300,0));
    auto* Vanish=SpawnStateProbe(World,TEXT("StateVanish"),EKeys::L,At+FVector(0,450,0));
    if (!Door || !Locked || !Doomed || !Vanish) return TEXT("fixture_unavailable");
    Locked->bLocked=true;
    Doomed->bVanishes=Vanish->bVanishes=true;
    Door->Link=Locked;

    // The engine's own test pawn has an ability system. The test host does not link against it.
    UClass* Class=LoadClass<APawn>(nullptr,TEXT("/Script/GameplayAbilities.AbilitySystemTestPawn"));
    FActorSpawnParameters Spawn;
    Spawn.Name=TEXT("StateAbility");
    Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    AActor* Ability=Class ? World->SpawnActor<APawn>(Class,At+FVector(0,-300,200),FRotator::ZeroRotator,Spawn) : nullptr;
    UClass* Library=FindObject<UClass>(nullptr,TEXT("/Script/GameplayAbilities.AbilitySystemBlueprintLibrary"));
    UFunction* Add=Library ? Library->FindFunctionByName(TEXT("AddLooseGameplayTags")) : nullptr;
    if (!Ability || !Add) return TEXT("abilities_unavailable");
    struct { AActor* Actor; FGameplayTagContainer Tags; bool bShouldReplicate; bool Result; } Params
        {Ability,FGameplayTagContainer(PawnWireStunned),false,false};
    Library->GetDefaultObject()->ProcessEvent(Add,&Params);
    return Params.Result ? TEXT("ok") : TEXT("tag_unavailable");
}

APawnWireCoveragePawn::APawnWireCoveragePawn()
{
    PrimaryActorTick.bCanEverTick=true;
    Body=CreateDefaultSubobject<USphereComponent>(TEXT("Body"));
    Body->InitSphereRadius(40);
    Body->SetCollisionProfileName(TEXT("Pawn"));
    SetRootComponent(Body);
    Mover=CreateDefaultSubobject<UFloatingPawnMovement>(TEXT("Mover"));
}

void APawnWireCoveragePawn::Tick(float Seconds)
{
    Super::Tick(Seconds);
    const auto* PC=Cast<APlayerController>(GetController());
    if (PC && PC->IsInputKeyDown(EKeys::W)) AddMovementInput(FVector::ForwardVector);
}

APawnWireCoveragePhysicsPawn::APawnWireCoveragePhysicsPawn()
{
    PrimaryActorTick.bCanEverTick=true;
    Body=CreateDefaultSubobject<UStaticMeshComponent>(TEXT("Body"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> Cube(TEXT("/Engine/BasicShapes/Cube.Cube"));
    if (Cube.Succeeded()) Body->SetStaticMesh(Cube.Object);
    Body->SetCollisionProfileName(TEXT("PhysicsActor"));
    Body->SetSimulatePhysics(true);
    SetRootComponent(Body);
}

void APawnWireCoveragePhysicsPawn::Tick(float Seconds)
{
    Super::Tick(Seconds);
    const auto* PC=Cast<APlayerController>(GetController());
    if (PC && PC->IsInputKeyDown(EKeys::W)) Body->AddForce(FVector(2000,0,0),NAME_None,true);
}

// An actor of a Blueprint made here, held by the door. A second later the Blueprint is compiled again
// with a new first variable: its class object stays, its properties are destroyed and Charge moves.
static bool GSwapCompiled=false;
static FString SwapFixture(UWorld* World)
{
    APawnWireStateProbe* Door=nullptr;
    for (TActorIterator<APawnWireStateProbe> It(World); It; ++It)
        if (It->GetFName()==TEXT("StateDoor")) Door=*It;
    if (!Door) return TEXT("no_fixture");
    UPackage* Package=CreatePackage(*(TEXT("/Temp/PawnWireSwap")+FGuid::NewGuid().ToString()));
    UBlueprint* Blueprint=FKismetEditorUtilities::CreateBlueprint(AActor::StaticClass(),Package,TEXT("PawnWireSwap"),
        BPTYPE_Normal,UBlueprint::StaticClass(),UBlueprintGeneratedClass::StaticClass());
    FEdGraphPinType Int;
    Int.PinCategory=TEXT("int");
    if (!Blueprint || !FBlueprintEditorUtils::AddMemberVariable(Blueprint,TEXT("Charge"),Int,TEXT("7")))
        return TEXT("blueprint_failed");
    FKismetEditorUtilities::CompileBlueprint(Blueprint);
    Door->Other=World->SpawnActor<AActor>(Blueprint->GeneratedClass);
    if (!Door->Other) return TEXT("fixture_unavailable");
    GSwapCompiled=false;
    FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateLambda(
        [Kept=TStrongObjectPtr<UBlueprint>(Blueprint),Int](float)
        {
            UBlueprint* Again=Kept.Get();
            FBlueprintEditorUtils::AddMemberVariable(Again,TEXT("Filler"),Int,TEXT("1234"));
            const FBPVariableDescription Filler=Again->NewVariables.Pop();
            Again->NewVariables.Insert(Filler,0);
            FKismetEditorUtilities::CompileBlueprint(Again);
            GSwapCompiled=true;
            return false;
        }),1.f);
    return TEXT("ok");
}

// Each command possesses a new pawn and leaves the old one in the level.
static FString CoverageFixture(UWorld* World,APlayerController* PC,const FString& Command)
{
    static FVector Start;
    if (!PC) return TEXT("no_player");
    if (Command==TEXT("coverage_state")) return StateFixture(World,PC);
    if (Command==TEXT("coverage_swap")) return SwapFixture(World);
    if (Command==TEXT("coverage_swap_done")) return GSwapCompiled ? TEXT("ok") : TEXT("waiting");
    if (Command==TEXT("coverage_state_counts"))
    {
        for (TActorIterator<APawnWireStateProbe> It(World); It; ++It)
            if (It->GetFName()==TEXT("StateDoor"))
                return FString::Printf(TEXT("%d %d"),It->Presses,It->GetterCalls);
        return TEXT("no_fixture");
    }
    FActorSpawnParameters Spawn;
    Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    if (Command==TEXT("coverage_pawn"))
    {
        if (!PC->GetPawn()) return TEXT("no_pawn");
        Start=PC->GetPawn()->GetActorLocation();
        PC->Possess(World->SpawnActor<APawnWireCoveragePawn>(Start+FVector(0,0,400),FRotator::ZeroRotator,Spawn));
    }
    else if (Command==TEXT("coverage_stiff"))
    {
        // An ACharacter that another mover would drive. CharacterMovement is required at construction, so remove it.
        auto* Stiff=World->SpawnActor<ACharacter>(Start+FVector(0,-300,0),FRotator::ZeroRotator,Spawn);
        auto* Slot=FindFProperty<FObjectProperty>(ACharacter::StaticClass(),TEXT("CharacterMovement"));
        if (!Stiff || !Slot) return TEXT("fixture_unavailable");
        Stiff->GetCharacterMovement()->DestroyComponent();
        Slot->SetObjectPropertyValue_InContainer(Stiff,nullptr);
        PC->Possess(Stiff);
    }
    else if (Command==TEXT("coverage_physics"))
        PC->Possess(World->SpawnActor<APawnWireCoveragePhysicsPawn>(Start+FVector(0,300,0),FRotator::ZeroRotator,Spawn));
    else return TEXT("unknown_fixture_command");
    return TEXT("ok");
}
