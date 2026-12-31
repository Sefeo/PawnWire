// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included in FPawnWireModule. No fixture can be reached via a read operation.
bool FixtureModified=false;
TMap<FString,FValues> Histories;
TArray<FString> HistoryOrder;

void MarkIntervention(const FString& Operation,bool Fixture)
{
    ++Writes;
    bModified=true;
    FixtureModified|=Fixture;
    if (Batch.Result)
    {
        Batch.Intervene(Operation,Tick);
        StampSetup(Batch.Result);
    }
}

// Only public evidence. A fixture can return arbitrary game fields, and
// the wire row can carry a fresh target ticket.
void RecordSetup(const FObject& R)
{
    if (!Sink().Enabled()) return;
    auto Mark=MakeShared<FJsonObject>();
    for (const TCHAR* Key:{TEXT("operation"),TEXT("status"),TEXT("tick"),TEXT("modified"),TEXT("setup"),
        TEXT("before"),TEXT("requested"),TEXT("actual"),TEXT("look")})
        if (auto V=R->TryGetField(Key)) Mark->SetField(Key,V);
    Sink().RecordFixture(Mark);
}

FObject RunSetup(const FObject& Q)
{
    const auto Op=Field(Q,TEXT("operation"));
    auto R=SetupStep(Q,false);
    if (Op==TEXT("invoke") && R->HasField(TEXT("operation"))) return R;
    R->SetStringField(TEXT("operation"),Op);
    StampSetup(R);
    Stamp(R,TEXT("fixture"),TEXT("observed"));
    if (!PendingValue) RecordSetup(R);
    return R;
}

// A batch may contain several sets. The step objects stay alive until close.
TMap<const FJsonObject*,FSetupValue> ValuePins;
TMap<const FJsonObject*,FSetupAction> ActionPins;
FObject PendingAction;
FObject PendingValue;
int64 ValueTick=0;

void RefreshAfterSetup(const FObject& Row)
{
    Target=Token(); Batch.Target=Target;
    if (Batch.HasControl() && Hold.Generation==Batch.HoldGeneration) Hold.Subject=Target;
    Row->SetStringField(TEXT("target"),Target);
    // Retain only exact weak actor identities for follow-up reads. Never
    // resolve a handle by name, even after an actor has been replaced.
    auto Actors=MoveTemp(Reads.Actors);
    ResetReads();
    Reads.Actors=MoveTemp(Actors);
    Batch.LastShape.Reset(); Batch.Marks.Reset(); Batch.Samples.Reset();
    Batch.LastPosition=Body->GetActorLocation();
    if (Batch.DeltaLimit) Batch.Previous.Sample(Body.Get(),Player.Get(),Viewport.Get());
}

const TCHAR* ValueConflict(const TCHAR* Phase,bool Dry=false,bool ReadOnlyGuard=false)
{
    if (AtBreakpoint()) return TEXT("breakpoint");
    const FString Conflict=PauseConflict(ReadOnlyGuard);
    if (Conflict==TEXT("game") || Conflict==TEXT("step")) return TEXT("paused");
    if (Conflict==TEXT("private_input")) return TEXT("private_input");
    if (World.IsValid() && World->IsPaused() && !(Dry && Batch.Resumes && HoldIntact())) return TEXT("paused");
    const TCHAR* Standalone=TEXT("requires_standalone");
    if (NetworkPlay || !Conflict.IsEmpty() || World->GetNetDriver() ||
        !World->GetGameInstance() || World->GetGameInstance()->GetNumLocalPlayers()!=1) return Standalone;
    const auto Info=GEditor->GetPlayInEditorSessionInfo();
    if (!Info || !Info->OriginalRequestParams.EditorPlaySettings) return Standalone;
    const ULevelEditorPlaySettings* Settings=Info->OriginalRequestParams.EditorPlaySettings;
    EPlayNetMode Mode=PIE_Client;
    int32 Players=0;
    Settings->GetPlayNetMode(Mode);
    Settings->GetPlayNumberOfClients(Players);
    if (Mode!=PIE_Standalone || Players!=1 || Settings->bLaunchSeparateServer) return Standalone;
    ENetMode Net=World->GetNetMode();
    int32 Games=0;
    for (const auto& Context:GEngine->GetWorldContexts())
        if (Context.World() && Context.World()->IsGameWorld()) ++Games;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    PawnWireValueFault(World.Get(),Phase,Net,Games);
#endif
    return Net==NM_Standalone && Games==1 ? nullptr : Standalone;
}

FObject ValueRefusal(const TCHAR* Code,const FString& Reason) const
{
    auto R=Status(Code);
    R->SetStringField(TEXT("reason"),Reason);
    return R;
}

FObject ValueStep(const FObject& Q,bool Dry)
{
    if (!LabEnabled()) return SetupDisabled();
    if (const auto* Code=ValueConflict(Dry ? TEXT("admit") : TEXT("write"),Dry)) return Status(Code);
    const FObject* Args=nullptr;
    if (Q->Values.Num()!=3 || !Q->TryGetObjectField(TEXT("args"),Args) || !Args || !*Args)
        return Status(TEXT("invalid_set"));
    if (Dry)
    {
        FSetupValue Pin;
        FString Reason;
        if (!Pin.Bind(*Args,World.Get(),Body.Get(),Reads,Reason)) return ValueRefusal(TEXT("set_refused"),Reason);
        ValuePins.Add(Q.Get(),MoveTemp(Pin));
        return Status(TEXT("ok"));
    }
    if (Motion.Active() || !Batch.Watch.IsEmpty() || Batch.Stream || Run.Active || PendingValue)
        return Status(TEXT("setup_busy"));
    auto* Pin=ValuePins.Find(Q.Get());
    auto* Property=Pin ? Pin->Check(World.Get(),Body.Get()) : nullptr;
    if (!Property) return Status(TEXT("target_changed"));
    auto Row=Status(TEXT("set_unverified"));
    MarkIntervention(TEXT("set"),true);
    Pin->Write(Property,Row);
    RefreshAfterSetup(Row);
    if (Pin->Observe(Property,Row,TEXT("immediate")))
    {
        PendingValue=Row;
        ValueTick=Tick;
    }
    return Row;
}

void VerifyValue()
{
    auto* Pin=ValuePins.Find(Batch.Step().Get());
    auto* Property=Pin && !ValueConflict(TEXT("verify")) && Batch.Target==Target ?
        Pin->Check(World.Get(),Body.Get()) : nullptr;
    auto Row=MoveTemp(PendingValue);
    if (Property)
    {
        const bool Kept=Pin->Observe(Property,Row,TEXT("next"));
        Row->SetNumberField(TEXT("next_tick"),Tick);
        Row->SetStringField(TEXT("status"),Kept ? TEXT("ok") : TEXT("set_not_kept"));
    }
    RecordSetup(Row);
    Batch.Append(Row);
}

void CloseValues()
{
    ValuePins.Reset();
    ActionPins.Reset();
    if (PendingAction)
    {
        // The callback closed its own batch. Keep the mark and step even
        // though there will be no normal Append after ProcessEvent.
        RecordSetup(PendingAction);
        Batch.Rows.Add(MakeShared<FJsonValueObject>(PendingAction));
        PendingAction.Reset();
    }
    if (!PendingValue) return;
    // A disconnect, timeout or rebind interrupted verification. Preserve the
    // original intervention and local-only warning without recursing into Close.
    PendingValue->SetStringField(TEXT("cmd"),TEXT("setup"));
    PendingValue->SetNumberField(TEXT("step"),Batch.Rows.Num()+1);
    RecordSetup(PendingValue);
    Batch.Rows.Add(MakeShared<FJsonValueObject>(PendingValue));
    PendingValue.Reset();
}

FObject ActionStep(const FObject& Q,bool Dry)
{
    if (!LabEnabled()) return SetupDisabled();
    if (const auto* Code=ValueConflict(Dry ? TEXT("admit") : TEXT("invoke"),Dry)) return Status(Code);
    const FObject* Args=nullptr;
    if (Q->Values.Num()!=3 || !Q->TryGetObjectField(TEXT("args"),Args) || !Args || !*Args)
        return Status(TEXT("invalid_invoke"));
    if (Dry)
    {
        FSetupAction Pin;
        FString Reason;
        if (!Pin.Bind(*Args,World.Get(),Body.Get(),Reads,Reason)) return ValueRefusal(TEXT("invoke_refused"),Reason);
        ActionPins.Add(Q.Get(),MoveTemp(Pin));
        return Status(TEXT("ok"));
    }
    if (Motion.Active() || !Batch.Watch.IsEmpty() || Batch.Stream || Run.Active || PendingValue || PendingAction)
        return Status(TEXT("setup_busy"));

    // Never hold a reference into the batch across game code.
    const auto Pin=ActionPins.FindRef(Q.Get());
    auto* Fn=Pin.Check(World.Get(),Body.Get());
    if (!Fn || Batch.Target!=Target) return Status(TEXT("target_changed"));
    const auto Receipt=Batch.Result;
    const auto Ticket=Target;
    const auto Origin=WorldId;
    const auto Play=LastPlay;
    auto Row=Status(TEXT("invoke_interrupted"));
    Row->SetStringField(TEXT("cmd"),TEXT("setup"));
    Row->SetNumberField(TEXT("step"),Batch.Rows.Num()+1);
    Row->SetStringField(TEXT("operation"),TEXT("invoke"));
    Row->SetStringField(TEXT("subject"),Pin.Subject);
    Row->SetStringField(TEXT("action"),Pin.Action);
    Row->SetObjectField(TEXT("inputs"),Pin.Inputs);
    MarkIntervention(TEXT("invoke"),true);
    StampSetup(Row);
    Stamp(Row,TEXT("fixture"),TEXT("observed"));
    PendingAction=Row;
    bool ScriptError=false;
    const auto Listener=FBlueprintCoreDelegates::OnScriptException.AddLambda(
        [&ScriptError](const UObject*,const FFrame&,const FBlueprintExceptionInfo& Info)
        {
            if (IsInGameThread() && PawnWireScriptFault(Info.GetType())) ScriptError=true;
        });
    Pin.Dispatch(Fn);
    FBlueprintCoreDelegates::OnScriptException.Remove(Listener);
    if (Batch.Result!=Receipt || PendingAction!=Row) return Row;
    PendingAction.Reset();
    Row->SetBoolField(TEXT("returned"),true);
    const bool Same=LabEnabled() && Origin==WorldId && Play==LastPlay && Ticket==Target &&
        Batch.Target==Ticket && !ValueConflict(TEXT("return")) && !World->IsPaused() &&
        Pin.Check(World.Get(),Body.Get()) && (!Batch.HasControl() || HoldIntact());
    if (Same) RefreshAfterSetup(Row);
    Row->SetStringField(TEXT("status"),ScriptError ? TEXT("script_error") : Same ? TEXT("ok") : TEXT("target_changed"));
    RecordSetup(Row);
    return Row;
}

FObject SetupStep(const FObject& Q,bool Dry)
{
    const auto Op=Field(Q,TEXT("operation"));
    if (Op==TEXT("set")) return ValueStep(Q,Dry);
    if (Op==TEXT("invoke")) return ActionStep(Q,Dry);
    if (PauseControl(Op)) return PauseStep(Op,Dry);
    if(!SetupEnabled()) return SetupDisabled();
    if(!World.IsValid() || World->GetNetMode()!=NM_Standalone) return Status(TEXT("requires_standalone"));
    if(PrivateField(World.Get())) return Status(TEXT("private_input"));
    auto R=Status(TEXT("ok"));
    const FObject* Args=nullptr;
    if(!Q->TryGetObjectField(TEXT("args"),Args) || !Args || !*Args) return Status(TEXT("invalid_fixture_args"));
    const auto A=*Args;
    const auto Name=Field(Q,TEXT("name"));
    const bool Custom=Op==TEXT("call");
    const bool Place=Op==TEXT("place"), Face=Op==TEXT("face");
    const bool InspectPose=Op==TEXT("inspect"), Save=Op==TEXT("save"), Restore=Op==TEXT("restore");
    if(!Custom && !Place && !Face && !InspectPose && !Save && !Restore) return Status(TEXT("unknown_fixture"));
    if((Save||Restore) && (Name.IsEmpty() || Name.Len()>48)) return Status(TEXT("invalid_fixture_name"));
    FVector To=Pawn->GetActorLocation();
    auto View=Player->GetControlRotation().GetNormalized();
    if(Custom)
    {
        R=FFixtures::Setup(*World.Get(),Q,true);
        if(Field(R,TEXT("status"))!=TEXT("ok")) return R;
    }
    else
    {
        for(auto& P:A->Values)
        {
            if(P.Key==TEXT("relative") && Place && P.Value->Type==EJson::String) continue;
            if(P.Key==TEXT("floor") && Place && P.Value->Type==EJson::Boolean) continue;
            if(!((Place && (P.Key==TEXT("x")||P.Key==TEXT("y")||P.Key==TEXT("z"))) ||
                ((Place||Face) && (P.Key==TEXT("yaw")||P.Key==TEXT("pitch")))) ||
                P.Value->Type!=EJson::Number || !(FMath::Abs(P.Value->AsNumber())<HALF_WORLD_MAX))
                return Status(TEXT("invalid_fixture_args"));
        }
        if(Place && (!A->TryGetNumberField(TEXT("x"),To.X)||!A->TryGetNumberField(TEXT("y"),To.Y)||
            !A->TryGetNumberField(TEXT("z"),To.Z))) return Status(TEXT("invalid_position"));
        if(Face && A->Values.IsEmpty()) return Status(TEXT("invalid_facing"));
        A->TryGetNumberField(TEXT("pitch"),View.Pitch);
        A->TryGetNumberField(TEXT("yaw"),View.Yaw);
        if(FMath::Abs(View.Pitch)>90 || FMath::Abs(View.Yaw)>360) return Status(TEXT("invalid_facing"));
    }
    if(Dry) return R;
    if(Motion.Active() || !Batch.Watch.IsEmpty() || Batch.Stream || Run.Active) return Status(TEXT("setup_busy"));
    FSample::Vector(R,TEXT("before"),Pawn->GetActorLocation());
    if(Place && A->HasField(TEXT("relative")))
    {
        auto Base=Batch.Bindings.FindRef(Field(A,TEXT("relative")));
        FVector Offset;
        if(!Base || !Base->TryGetNumberField(TEXT("x"),Offset.X) || !Base->TryGetNumberField(TEXT("y"),Offset.Y)
           || !Base->TryGetNumberField(TEXT("z"),Offset.Z)) return Status(TEXT("missing_anchor"));
        To+=Offset;
        if(To.ContainsNaN() || To.GetAbsMax()>=HALF_WORLD_MAX) return Status(TEXT("invalid_position"));
    }
    if(Restore)
    {
        auto Saved=Batch.Poses.Find(Name);
        if(!Saved) return Status(TEXT("unknown_pose"));
        To=Saved->Key; View=Saved->Value;
    }
    if(Save) Batch.Poses.Add(Name,TPair<FVector,FRotator>(To,View));
    if(!Save && !InspectPose)
    {
        bool Floor=false;
        if(Place && A->TryGetBoolField(TEXT("floor"),Floor) && Floor)
        {
            FHitResult Hit;
            FCollisionQueryParams Params; Params.AddIgnoredActor(Pawn.Get());
            if(!World->LineTraceSingleByChannel(Hit,To,To-FVector(0,0,2000),ECC_Visibility,Params) ||
               !Pawn->GetCharacterMovement()->IsWalkable(Hit)) return Status(TEXT("no_stand_point"));
            // The bottom hemisphere touches a slope off-axis. Its centre needs
            // a full radius of clearance along the normal, not just vertically.
            const auto* Capsule=Pawn->GetCapsuleComponent();
            const double Extra=Capsule->GetScaledCapsuleRadius()*(1.0/FMath::Max(0.5,Hit.ImpactNormal.Z)-1.0);
            To=Hit.ImpactPoint+FVector(0,0,Capsule->GetScaledCapsuleHalfHeight()+2+Extra);
        }
        MarkIntervention(Op,true);
        if((Place||Restore) && !Pawn->TeleportTo(To,Pawn->GetActorRotation(),false,false))
            return Status(TEXT("teleport_blocked"));
        if(Custom) R=FFixtures::Setup(*World.Get(),Q,false);
        Target=Token(); Batch.Target=Target;
        // Setup deliberately rotates the ticket. Keep the original Play,
        // pawn and world checks for any remaining pause control.
        if (Batch.HasControl() && Hold.Generation==Batch.HoldGeneration) Hold.Subject=Target;
        Reads={}; UI.Widgets.Reset();
        Batch.LastShape.Reset(); Batch.Marks.Reset(); Batch.Samples.Reset();
        if(!Pawn.IsValid() || !Player.IsValid() || Player->GetPawn()!=Pawn.Get()) return Status(TEXT("target_changed"));
        if(!Custom)
        {
            if(!Face) Pawn->GetCharacterMovement()->StopMovementImmediately();
            Player->SetControlRotation(View);
            FSample::Vector(R,TEXT("requested"),To);
            if(!Pawn->GetActorLocation().Equals(To,1.)) R->SetStringField(TEXT("status"),TEXT("placement_adjusted"));
        }
        Batch.LastPosition=Pawn->GetActorLocation();
        if(Batch.DeltaLimit) Batch.Previous.Sample(Body.Get(),Player.Get(),Viewport.Get());
    }
    R->SetStringField(TEXT("name"),Name);
    R->SetStringField(TEXT("target"),Target);
    FSample::Vector(R,TEXT("actual"),Pawn->GetActorLocation());
    FSample::Vector(R,TEXT("look"),Player->GetControlRotation().Vector());
    return R;
}

void CaptureSeries()
{
    if(!Batch.Result || !Batch.Stream || Batch.StreamTick==Tick) return;
    Batch.StreamTick=Tick;
    if(PrivateField(World.Get()) || Batch.Target!=Target || !Problem.IsEmpty()) { ++Batch.Dropped; return; }
    if(Batch.Series.Num()>=600) { ++Batch.Dropped; return; }
    if(auto* Paths=Batch.Paths.Find(Batch.StreamStep))
    {
        // A path that cannot be read drops the whole sample. The values become JSON when the series
        // ends, which keeps the work of each tick to the reads themselves.
        const double Start=FPlatformTime::Seconds();
        TArray<FStateValue> Values;
        Values.Reserve(Paths->Num());
        for(auto& Path:*Paths)
        {
            FStateValue Value=Path.Read();
            if(!Value.Available()) break;
            Values.Add(MoveTemp(Value));
        }
        if(Values.Num()!=Paths->Num()) ++Batch.Dropped;
        else Batch.PathSamples.Add({Batch.Series.Add(nullptr),Batch.StreamStep,Tick,World->GetTimeSeconds(),MoveTemp(Values)});
        if(Batch.Profile) Batch.StateMs.Add((FPlatformTime::Seconds()-Start)*1000);
        return;
    }
    auto R=Adapters.Read(Batch.Stream);
    if(!R || !R->HasField(TEXT("fields"))) { ++Batch.Dropped; return; }
    Batch.Series.Add(SeriesEntry(R->GetObjectField(TEXT("fields")),Tick,World->GetTimeSeconds()));
}

static TSharedPtr<FJsonValue> SeriesEntry(const FObject& Row,int64 At,double Sim)
{
    auto Entry=MakeShared<FJsonObject>();
    Entry->SetObjectField(TEXT("fields"),Row);
    Entry->SetNumberField(TEXT("tick"),At);
    Entry->SetNumberField(TEXT("sim_s"),Sim);
    return MakeShared<FJsonValueObject>(Entry);
}

// Each path is a field of its sample.
void WritePathSamples()
{
    const double Start=FPlatformTime::Seconds();
    for(const auto& Sample:Batch.PathSamples)
    {
        const auto& Paths=Batch.Paths.FindChecked(Sample.Step);
        auto Row=MakeShared<FJsonObject>();
        for(int32 I=0; I<Sample.Values.Num(); ++I) Row->SetField(Paths[I].Text(),Sample.Values[I].Json());
        Batch.Series[Sample.Row]=SeriesEntry(Row,Sample.Tick,Sample.Sim);
    }
    if(Batch.Profile && !Batch.PathSamples.IsEmpty()) Batch.StateSeriesMs+=(FPlatformTime::Seconds()-Start)*1000;
    Batch.PathSamples.Reset();
}

FObject SeriesPage(const FObject& Q)
{
    auto Rows=Histories.Find(Field(Q,TEXT("id")));
    double Offset;
    if(!Rows || !Q->TryGetNumberField(TEXT("cursor"),Offset) || !(Offset>=0 && Offset<Rows->Num()) ||
       Offset!=int32(Offset)) return Status(TEXT("series_unavailable"));
    int32 I=int32(Offset);
    FValues Page;
    while(I<Rows->Num() && Page.Num()<32) Page.Add((*Rows)[I++]);
    auto R=Status(TEXT("ok"));
    R->SetArrayField(TEXT("samples"),Page);
    if(I<Rows->Num()) R->SetNumberField(TEXT("next"),I);
    return R;
}

void AdapterStep(const FObject& Q)
{
    if(Q->HasField(TEXT("sample")))
    {
        Batch.Stream=Q;
        auto R=Status(TEXT("ok"));
        R->SetStringField(TEXT("name"),Field(Q,TEXT("name")));
        Batch.Append(R);
        return;
    }
    auto R=Adapters.Read(Q,[this](UWorld* W,const FSubject& Ref){return Reads.Subject(W,Ref);});
    if(!R)
    {
        // A wait has a limit of its own, so that one event that never comes does not use up the plan's time.
        double Limit=0;
        if(!Q->TryGetNumberField(TEXT("timeout"),Limit) || FPlatformTime::Seconds()<Batch.StartStep+Limit) return;
        R=Status(TEXT("wait_timeout"));
        R->SetStringField(TEXT("name"),Field(Q,TEXT("name")));
    }
    R->SetStringField(TEXT("name"),Field(Q,TEXT("name")));
    if (Field(Q,TEXT("mode"))==TEXT("read"))
        R->SetObjectField(TEXT("args"),Q->GetObjectField(TEXT("args")));
    if(R->HasField(TEXT("fields")))
    {
        const auto Data=R->GetObjectField(TEXT("fields"));
        const FObject* Expected=nullptr;
        if(Q->TryGetObjectField(TEXT("expect"),Expected))
        {
            bool Match=true;
            for(const auto& P:(*Expected)->Values)
            {
                auto Value=Data->TryGetField(P.Key);
                if(!Value || !FJsonValue::CompareEqual(*P.Value,*Value)) Match=false;
            }
            if(!Match)
            {
                const double Sim=World->GetTimeSeconds();
                if(Batch.PredicateStart<0) Batch.PredicateStart=Sim;
                if(Sim-Batch.PredicateStart<Q->GetNumberField(TEXT("within"))) return;
                R->SetStringField(TEXT("status"),TEXT("condition_failed"));
            }
        }
        if(Q->HasField(TEXT("bind"))) Batch.Bindings.Add(Field(Q,TEXT("bind")),Data);
    }
    Stamp(R,TEXT("adapter"),TEXT("observed"));
    StampSetup(R);
    Batch.Append(R);
}
