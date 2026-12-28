// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in the test host. The seeded state bugs of a multiplayer game, each beside a healthy twin,
// authored as a Blueprint project would: replicated variables, components and a server event, built in the
// editor and spawned by the server. Push Model needs a C++ class, so it has a small one.
#if UE_WITH_IRIS
#include "Iris/ReplicationSystem/ObjectReplicationBridge.h"
#include "Iris/ReplicationSystem/ReplicationSystem.h"
#endif

APawnWirePushProbe::APawnWirePushProbe()
{
    bReplicates=true;
    bAlwaysRelevant=true;
}

void APawnWirePushProbe::GetLifetimeReplicatedProps(TArray<FLifetimeProperty>& OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    FDoRepLifetimeParams Params;
    Params.bIsPushBased=true;
    DOREPLIFETIME_WITH_PARAMS_FAST(APawnWirePushProbe,Marked,Params);
    DOREPLIFETIME_WITH_PARAMS_FAST(APawnWirePushProbe,Unmarked,Params);
    DOREPLIFETIME_CONDITION(APawnWirePushProbe,Gated,COND_Custom);
}

void APawnWirePushProbe::PreReplication(IRepChangedPropertyTracker& Tracker)
{
    Super::PreReplication(Tracker);
    DOREPLIFETIME_ACTIVE_OVERRIDE_FAST(APawnWirePushProbe,Gated,bOpen);
}

namespace
{
    // A class is found on a client by its path, which the server sends only for loaded objects.
    void StateStable(UBlueprint* Blueprint)
    {
        Blueprint->GetPackage()->SetFlags(RF_WasLoaded);
        Blueprint->SetFlags(RF_WasLoaded);
        if(Blueprint->GeneratedClass) Blueprint->GeneratedClass->SetFlags(RF_WasLoaded);
    }
    UBlueprint* StateBlueprint(UClass* Parent,const TCHAR* Name)
    {
        UPackage* Package=CreatePackage(*FString::Printf(TEXT("/Temp/PawnWireState%s/%s"),
            *FGuid::NewGuid().ToString(),Name));
        auto* Blueprint=FKismetEditorUtilities::CreateBlueprint(Parent,Package,Name,BPTYPE_Normal,
            UBlueprint::StaticClass(),UBlueprintGeneratedClass::StaticClass());
        if(Blueprint) Match.Kept.Emplace(Blueprint);
        return Blueprint;
    }
    void StateVariable(UBlueprint* Blueprint,const TCHAR* Name,const FName& Category,const TCHAR* Default,
        bool Replicated,const TCHAR* Notify=nullptr,ELifetimeCondition Condition=COND_None,UClass* Of=nullptr)
    {
        FEdGraphPinType Type;
        Type.PinCategory=Category;
        Type.PinSubCategoryObject=Of;
        if(!FBlueprintEditorUtils::AddMemberVariable(Blueprint,Name,Type,Default)) return;
        FBPVariableDescription& Variable=Blueprint->NewVariables.Last();
        if(Replicated) Variable.PropertyFlags|=CPF_Net;
        if(Notify)
        {
            Variable.PropertyFlags|=CPF_RepNotify;
            Variable.RepNotifyFunc=Notify;
        }
        Variable.ReplicationCondition=Condition;
    }
    // A RepNotify that copies Source into Shown, or does nothing when Shown is null.
    void StateNotify(UBlueprint* Blueprint,const TCHAR* Name,const TCHAR* Source,const TCHAR* Shown)
    {
        UEdGraph* Graph=FBlueprintEditorUtils::CreateNewGraph(Blueprint,Name,UEdGraph::StaticClass(),
            UEdGraphSchema_K2::StaticClass());
        FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint,Graph,true,nullptr);
        if(!Shown) return;
        TArray<UK2Node_FunctionEntry*> Entries;
        Graph->GetNodesOfClass(Entries);
        FGraphNodeCreator<UK2Node_VariableGet> Getter(*Graph);
        auto* Get=Getter.CreateNode();
        Get->VariableReference.SetSelfMember(Source);
        Getter.Finalize();
        FGraphNodeCreator<UK2Node_VariableSet> Setter(*Graph);
        auto* Set=Setter.CreateNode();
        Set->VariableReference.SetSelfMember(Shown);
        Setter.Finalize();
        if(Entries.Num()) Entries[0]->FindPinChecked(UEdGraphSchema_K2::PN_Then)->MakeLinkTo(Set->GetExecPin());
        Get->FindPinChecked(Source)->MakeLinkTo(Set->FindPinChecked(Shown));
    }
    // A reliable server event that sets a bool, as a Blueprint "Run on Server" event does.
    void StateServerEvent(UBlueprint* Blueprint,const TCHAR* Name,const TCHAR* Sets)
    {
        UEdGraph* Graph=FBlueprintEditorUtils::FindEventGraph(Blueprint);
        FGraphNodeCreator<UK2Node_CustomEvent> Event(*Graph);
        auto* Node=Event.CreateNode();
        Node->CustomFunctionName=Name;
        Node->FunctionFlags|=FUNC_Net|FUNC_NetServer|FUNC_NetReliable;
        Event.Finalize();
        FGraphNodeCreator<UK2Node_VariableSet> Setter(*Graph);
        auto* Set=Setter.CreateNode();
        Set->VariableReference.SetSelfMember(Sets);
        Setter.Finalize();
        Set->FindPinChecked(Sets)->DefaultValue=TEXT("true");
        Node->FindPinChecked(UEdGraphSchema_K2::PN_Then)->MakeLinkTo(Set->GetExecPin());
    }
    bool StateCompile(UBlueprint* Blueprint)
    {
        FKismetEditorUtilities::CompileBlueprint(Blueprint);
        StateStable(Blueprint);
        return Blueprint->Status!=BS_Error && Blueprint->GeneratedClass;
    }
    // Class defaults that spawned actors take up only after another compile.
    bool StateReplicates(UBlueprint* Blueprint,bool Always=true,bool OwnerOnly=false)
    {
        auto* Default=CastChecked<AActor>(Blueprint->GeneratedClass->GetDefaultObject());
        FindFProperty<FBoolProperty>(AActor::StaticClass(),TEXT("bReplicates"))->SetPropertyValue_InContainer(Default,true);
        Default->bAlwaysRelevant=Always;
        Default->bOnlyRelevantToOwner=OwnerOnly;
        return StateCompile(Blueprint);
    }
    AActor* StateActor(UWorld* World,const TCHAR* Name)
    {
        for(TActorIterator<AActor> It(World);It;++It) if(It->GetName()==Name) return *It;
        return nullptr;
    }
    // A client's copy of a server object, by the network ID the server gave it. Iris keeps ids of its own.
    UObject* StateCopy(UWorld* Server,UWorld* Client,UObject* Object)
    {
        if(!Object || !Client) return nullptr;
        if(Server==Client) return Object;
        auto* Sent=Server->GetNetDriver();
        auto* Received=Client->GetNetDriver();
        if(!Sent || !Received) return nullptr;
#if UE_WITH_IRIS
        if(Sent->IsUsingIrisReplication())
        {
            const auto Id=[](UNetDriver* Driver,const UObject* Of)->uint64 {
                auto* System=Driver->GetReplicationSystem();
                auto* Bridge=System ? System->GetReplicationBridge() : nullptr;
                if(!Bridge) return 0;
                const auto Handle=Bridge->GetReplicatedRefHandle(Of);
                return Handle.IsCompleteHandle() ? Handle.GetId() : 0;
            };
            // Only actors are asked for.
            if(const uint64 Wanted=Id(Sent,Object))
                for(TActorIterator<AActor> It(Client);It;++It) if(Id(Received,*It)==Wanted) return *It;
            return nullptr;
        }
#endif
        const auto Key=Sent->GetNetGuidCache()->GetNetGUID(Object);
        return Key.IsValid() ? Received->GetNetGuidCache()->GetObjectFromNetGUID(Key,false) : nullptr;
    }
    bool StateWrite(UObject* Object,const FString& Name,const TSharedPtr<FJsonValue>& Value,bool Dirty)
    {
        FProperty* Property=Object ? FindFProperty<FProperty>(Object->GetClass(),*Name) : nullptr;
        if(auto* Number=CastField<FIntProperty>(Property))
            Number->SetPropertyValue_InContainer(Object,int32(Value->AsNumber()));
        else if(auto* Flag=CastField<FBoolProperty>(Property)) Flag->SetPropertyValue_InContainer(Object,Value->AsBool());
        else return false;
        // The engine warns about a mark on a property that is not replicated.
        if(Dirty && Property->HasAnyPropertyFlags(CPF_Net))
            UNetPushModelHelpers::MarkPropertyDirty(Object,Property->GetFName());
        return true;
    }

    FString StateSetup(UWorld* Server,APlayerController* Owner)
    {
        auto* State=Server ? Server->GetGameState() : nullptr;
        if(!State || State->PlayerArray.IsEmpty()) return TEXT("no_players");
        if(StateActor(Server,TEXT("PWBoard"))) return TEXT("ok");
        UClass* Pawn=nullptr;
        for(const auto& PS:State->PlayerArray) if(PS && PS->GetPawn()) Pawn=PS->GetPawn()->GetClass();
        if(!Pawn) return TEXT("no_pawn");
        const FName Int=UEdGraphSchema_K2::PC_Int, Bool=UEdGraphSchema_K2::PC_Boolean, Object=UEdGraphSchema_K2::PC_Object;

        UBlueprint* Hero=StateBlueprint(Pawn,TEXT("BP_PWHero"));
        UBlueprint* Health=StateBlueprint(UActorComponent::StaticClass(),TEXT("BP_PWHealth"));
        UBlueprint* Board=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWBoard"));
        UBlueprint* Door=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWDoor"));
        UBlueprint* Ghost=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWGhost"));
        UBlueprint* Solid=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWSolid"));
        UBlueprint* Private=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWPrivate"));
        UBlueprint* Sleeper=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWSleeper"));
        UBlueprint* Far=StateBlueprint(AActor::StaticClass(),TEXT("BP_PWFar"));
        if(!Hero || !Health || !Board || !Door || !Ghost || !Solid || !Private || !Sleeper || !Far)
            return TEXT("blueprint_failed");
        // Health replicates and its RepNotify keeps the display. Armor's RepNotify forgets the display.
        StateVariable(Hero,TEXT("Health"),Int,TEXT("100"),true,TEXT("OnRep_Health"));
        StateVariable(Hero,TEXT("ShownHealth"),Int,TEXT("100"),false);
        StateVariable(Hero,TEXT("Armor"),Int,TEXT("100"),true,TEXT("OnRep_Armor"));
        StateVariable(Hero,TEXT("ShownArmor"),Int,TEXT("100"),false);
        StateVariable(Hero,TEXT("Shield"),Int,TEXT("100"),false);
        StateVariable(Hero,TEXT("Ammo"),Int,TEXT("30"),true,nullptr,COND_OwnerOnly);
        StateVariable(Hero,TEXT("Stamina"),Int,TEXT("100"),true);
        // One variable for each replication condition a Blueprint can choose.
        const TPair<const TCHAR*,ELifetimeCondition> Conditions[]={{TEXT("Others"),COND_SkipOwner},
            {TEXT("SimOnly"),COND_SimulatedOnly},{TEXT("AutoOnly"),COND_AutonomousOnly},
            {TEXT("Replayed"),COND_ReplayOnly}};
        for(const auto& C:Conditions) StateVariable(Hero,C.Key,Int,TEXT("100"),true,nullptr,C.Value);
        StateNotify(Hero,TEXT("OnRep_Health"),TEXT("Health"),TEXT("ShownHealth"));
        StateNotify(Hero,TEXT("OnRep_Armor"),TEXT("Armor"),nullptr);
        StateVariable(Health,TEXT("Current"),Int,TEXT("100"),true);
        if(!StateCompile(Hero) || !StateCompile(Health)) return TEXT("compile_failed");

        StateVariable(Board,TEXT("Watched"),Object,TEXT(""),true,nullptr,COND_None,AActor::StaticClass());
        for(const TCHAR* Name:{TEXT("LooseHealth"),TEXT("SyncedHealth")})
        {
            USCS_Node* Node=Board->SimpleConstructionScript->CreateNode(Health->GeneratedClass,Name);
            Board->SimpleConstructionScript->AddNode(Node);
            CastChecked<UActorComponent>(Node->ComponentTemplate)->SetIsReplicated(FString(Name)==TEXT("SyncedHealth"));
        }
        StateVariable(Board,TEXT("Born"),Int,TEXT("100"),true,nullptr,COND_InitialOnly);
        StateVariable(Door,TEXT("Opened"),Bool,TEXT("false"),true);
        StateServerEvent(Door,TEXT("Server_Open"),TEXT("Opened"));
        StateVariable(Ghost,TEXT("Charge"),Int,TEXT("100"),true);
        for(UBlueprint* Charged:{Solid,Private,Sleeper,Far}) StateVariable(Charged,TEXT("Charge"),Int,TEXT("100"),true);
        // Nobody owns PWFar, so no client is sent this even once it has the actor.
        StateVariable(Far,TEXT("OwnerCharge"),Int,TEXT("100"),true,nullptr,COND_OwnerOnly);
        // Only an actor with a root can be far from the players.
        Far->SimpleConstructionScript->AddNode(Far->SimpleConstructionScript->CreateNode(USceneComponent::StaticClass(),
            TEXT("Spot")));
        for(UBlueprint* Blueprint:{Board,Door,Ghost,Solid,Private,Sleeper,Far})
            if(!StateCompile(Blueprint)) return TEXT("compile_failed");
        for(UBlueprint* Replicated:{Board,Door,Solid,Sleeper})
            if(!StateReplicates(Replicated)) return TEXT("compile_failed");
        if(!StateReplicates(Private,false,true) || !StateReplicates(Far,false)) return TEXT("compile_failed");
        Match.Ghost=Ghost;

        FActorSpawnParameters Spawn;
        Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
        const auto Place=[&](UClass* Class,const TCHAR* Name,double X,AActor* Owner=nullptr){
            FActorSpawnParameters Named=Spawn;
            Named.Name=Name;
            Named.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Requested;
            Named.Owner=Owner;
            return Server->SpawnActor<AActor>(Class,FVector(X,0,2000),FRotator::ZeroRotator,Named);
        };
        // The owned door belongs to the player the command names.
        AActor* Placed=Place(Board->GeneratedClass,TEXT("PWBoard"),0);
        Place(Door->GeneratedClass,TEXT("PWOwnedDoor"),200,Owner);
        Place(Door->GeneratedClass,TEXT("PWLooseDoor"),400);
        AActor* Hidden=Place(Ghost->GeneratedClass,TEXT("PWGhost"),600);
        Place(Solid->GeneratedClass,TEXT("PWSolid"),800);
        Place(APawnWirePushProbe::StaticClass(),TEXT("PWPush"),1000);
        Place(Private->GeneratedClass,TEXT("PWPrivate"),1200,Owner);
        Place(Sleeper->GeneratedClass,TEXT("PWSleeper"),1400);
        // A kilometre away, so that no player is near enough to receive it.
        Place(Far->GeneratedClass,TEXT("PWFar"),100000);
        if(!Placed || !Hidden) return TEXT("spawn_failed");
        // Set before the first time it is sent, so this value arrives and a later one does not.
        if(!StateWrite(Placed,TEXT("Born"),MakeShared<FJsonValueNumber>(70),true)) return TEXT("fixture_unavailable");
        auto* Watched=FindFProperty<FObjectProperty>(Placed->GetClass(),TEXT("Watched"));
        if(!Watched) return TEXT("fixture_unavailable");
        Watched->SetObjectPropertyValue_InContainer(Placed,Hidden);
        UNetPushModelHelpers::MarkPropertyDirty(Placed,TEXT("Watched"));

        for(const auto& PS:State->PlayerArray)
        {
            auto* PC=PS ? PS->GetPlayerController() : nullptr;
            APawn* Old=PC ? PC->GetPawn() : nullptr;
            if(!Old) continue;
            APawn* New=Server->SpawnActor<APawn>(Hero->GeneratedClass,Old->GetActorLocation()+FVector(0,0,20),
                Old->GetActorRotation(),Spawn);
            if(!New) return TEXT("spawn_failed");
            PC->Possess(New);
            Old->Destroy();
        }
        // A player who respawns gets the fixture's pawn again, so its state can still be read and compared.
        if(auto* Mode=Server->GetAuthGameMode()) Mode->DefaultPawnClass=Hero->GeneratedClass;
        return TEXT("ok");
    }
}

TSharedPtr<FJsonObject> PawnWireStateCommand(UWorld* Server,UWorld* Seat,const TSharedPtr<FJsonObject>& Q,
    const FString& Command)
{
    auto R=MakeShared<FJsonObject>();
    auto Done=[&](const FString& Status){ R->SetStringField(TEXT("status"),Status); return R; };
    // The duel and race of peers_live, for an editor that was not started for them.
    if(Command==TEXT("peer_game"))
    {
        if(!GameTick.IsValid()) InstallPeerGame();
        Round=0;    // Nothing decided in an earlier match carries into this one.
        PeerErrors=0;
        return Done(TEXT("ok"));
    }
    if(Command==TEXT("peer_game_off"))
    {
        ClosePeerGame();
        return Done(TEXT("ok"));
    }
    if(!Server) return Done(TEXT("no_server"));
    auto* Local=Seat ? Seat->GetFirstPlayerController() : nullptr;
    const int32 Id=Local && Local->PlayerState ? Local->PlayerState->GetPlayerId() : INDEX_NONE;
    auto* Controller=MatchController(Server,Id);
    if(Command==TEXT("state_setup")) return Done(StateSetup(Server,Controller));
    if(Command==TEXT("state_ready"))
    {
        if(!Local || !Local->GetPawn() || !Local->GetPawn()->GetClass()->GetName().StartsWith(TEXT("BP_PWHero")))
            return Done(TEXT("waiting"));
        for(const TCHAR* Name:{TEXT("PWBoard"),TEXT("PWOwnedDoor"),TEXT("PWLooseDoor"),TEXT("PWSolid"),TEXT("PWPush"),
            TEXT("PWSleeper")})
            if(!StateCopy(Server,Seat,StateActor(Server,Name))) return Done(TEXT("waiting"));
        AActor* Private=StateActor(Server,TEXT("PWPrivate"));
        if(Private && Private->GetOwner()==Controller && !StateCopy(Server,Seat,Private)) return Done(TEXT("waiting"));
        return Done(TEXT("ok"));
    }
    if(Command==TEXT("state_recompile"))
    {
        UBlueprint* Ghost=Match.Ghost.Get();
        if(!Ghost) return Done(TEXT("no_fixture"));
        FEdGraphPinType Int;
        Int.PinCategory=UEdGraphSchema_K2::PC_Int;
        FBlueprintEditorUtils::AddMemberVariable(Ghost,*FString::Printf(TEXT("Extra%d"),++Match.Recompiles),Int,TEXT("0"));
        return Done(StateCompile(Ghost) ? TEXT("ok") : TEXT("compile_failed"));
    }
    // The object a command names: a player's pawn, or a spawned actor, and optionally a component of it.
    const FString Name=Q->HasField(TEXT("actor")) ? Q->GetStringField(TEXT("actor")) : FString();
    UObject* Object=Name.IsEmpty() ? static_cast<UObject*>(Controller ? Controller->GetPawn() : nullptr)
                                   : StateActor(Server,*Name);
    if(FString Part; Q->TryGetStringField(TEXT("component"),Part) && Object)
    {
        AActor* Actor=CastChecked<AActor>(Object);
        Object=nullptr;
        for(UActorComponent* C:Actor->GetComponents()) if(C->GetName()==Part) Object=C;
    }
    if(Command==TEXT("state_set"))
    {
        const FString Property=Q->GetStringField(TEXT("property"));
        if(!StateWrite(Object,Property,Q->TryGetField(TEXT("value")),!Q->HasField(TEXT("unmarked"))))
            return Done(TEXT("no_property"));
        // Setting a RepNotify variable in a Blueprint calls the notify on the server as well.
        if(UFunction* Notify=Object->FindFunction(*(TEXT("OnRep_")+Property))) Object->ProcessEvent(Notify,nullptr);
        AActor* Actor=Cast<AActor>(Object);
        if(!Actor) Actor=Object->GetTypedOuter<AActor>();
        // Forcing an update would wake a dormant actor.
        if(Actor && !Q->HasField(TEXT("quiet"))) Actor->ForceNetUpdate();
        return Done(TEXT("ok"));
    }
    if(Command==TEXT("state_dormancy"))
    {
        AActor* Actor=Cast<AActor>(Object);
        if(!Actor) return Done(TEXT("no_actor"));
        const bool Asleep=Q->GetBoolField(TEXT("asleep"));
        if(!Asleep) Actor->FlushNetDormancy();
        Actor->SetNetDormancy(Asleep ? DORM_DormantAll : DORM_Awake);
        return Done(TEXT("ok"));
    }
    // Brings an actor to the pawn of the seat which the command names, and so into range.
    if(Command==TEXT("state_near"))
    {
        AActor* Actor=Cast<AActor>(Object);
        APawn* Pawn=Controller ? Controller->GetPawn() : nullptr;
        if(!Actor || !Pawn) return Done(TEXT("no_actor"));
        Actor->SetActorLocation(Pawn->GetActorLocation()+FVector(200,0,0));
        Actor->ForceNetUpdate();
        return Done(TEXT("ok"));
    }
    // What a client does to its own copy, which the server never hears of. "everywhere" does it to the copy
    // of every client, where the seat's command names only whose pawn is meant.
    if(Command==TEXT("state_local"))
    {
        const FString Property=Q->GetStringField(TEXT("property"));
        const auto Value=Q->TryGetField(TEXT("value"));
        if(!Q->HasField(TEXT("everywhere")))
            return Done(StateWrite(StateCopy(Server,Seat,Object),Property,Value,false) ?
                TEXT("ok") : TEXT("no_property"));
        int32 Clients=0, Written=0;
        for(const FWorldContext& Context:GEngine->GetWorldContexts())
        {
            UWorld* World=Context.World();
            if(Context.WorldType!=EWorldType::PIE || !World || World->GetNetMode()!=NM_Client) continue;
            ++Clients;
            if(StateWrite(StateCopy(Server,World,Object),Property,Value,false)) ++Written;
        }
        return Done(Clients && Written==Clients ? TEXT("ok") : TEXT("no_property"));
    }
    // Destroys an actor and frees its name at once, so that another can take it before the first is collected.
    if(Command==TEXT("state_destroy"))
    {
        AActor* Actor=Cast<AActor>(Object);
        if(!Actor) return Done(TEXT("no_actor"));
        const FName Spare=MakeUniqueObjectName(Actor->GetOuter(),Actor->GetClass(),TEXT("PWGone"));
        if(!Actor->Rename(*Spare.ToString(),nullptr,REN_DontCreateRedirectors)) return Done(TEXT("rename_failed"));
        return Done(Actor->Destroy() ? TEXT("ok") : TEXT("destroy_failed"));
    }
    // A new actor of PWSolid's class under the name the command gives, beside the fixture's own.
    if(Command==TEXT("state_spawn"))
    {
        AActor* Like=StateActor(Server,TEXT("PWSolid"));
        if(!Like || Name.IsEmpty()) return Done(TEXT("no_fixture"));
        FActorSpawnParameters Named;
        Named.Name=*Name;
        Named.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Required_ReturnNull;
        Named.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
        return Done(Server->SpawnActor<AActor>(Like->GetClass(),FVector(1600,0,2000),FRotator::ZeroRotator,Named) ?
            TEXT("ok") : TEXT("spawn_failed"));
    }
    if(Command==TEXT("state_open"))
    {
        UObject* Copy=StateCopy(Server,Seat,Object);
        UFunction* Open=Copy ? Copy->FindFunction(TEXT("Server_Open")) : nullptr;
        if(!Open) return Done(TEXT("no_copy"));
        Copy->ProcessEvent(Open,nullptr);
        return Done(TEXT("ok"));
    }
    return Done(TEXT("unknown_command"));
}
