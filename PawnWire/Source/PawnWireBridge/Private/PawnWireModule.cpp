// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireSource.h"
#include "Components/SkeletalMeshComponent.h"
#include "LiveAdapters.h"
#include "WireFixtures.h"
#include "WireLab.h"
#include "Widgets/SViewport.h"
#include "Engine/Console.h"
#include "WirePeers.h"
#include "Framework/Application/SlateApplication.h"
#include "LocalPipe.h"
#include "WireVersions.h"
#include "WireJson.h"
#include "Containers/Ticker.h"
#include "Engine/Engine.h"
#include "Editor.h"
#include "Engine/GameInstance.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "EnhancedActionKeyMapping.h"
#include "EnhancedPlayerInput.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputAction.h"
#include "InputKeyEventArgs.h"
#include "Misc/CommandLine.h"
#include "Serialization/JsonSerializer.h"

#include "PlayState.h"
#include "Kismet2/KismetDebugUtilities.h"
#include "WireScriptException.h"
#include "UObject/Stack.h"
#include "GameFramework/GameModeBase.h"
#if PW_TEST_HOST
#include "TestHost.h"
#include "Kismet/GameplayStatics.h"
#include "TestRecorder.inl"
#endif
#include "Traversal.h"
#include "LiveUI.h"
#include "Components/MeshComponent.h"
#include "WireBatch.h"
#include "Components/CapsuleComponent.h"
#include "Interfaces/IPluginManager.h"
#include "WireMotion.h"
#include "WireNeeds.h"
#include "GameplayInputs.h"
#include "WireSetupValues.h"
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
void PawnWireValueFault(UWorld* World,const TCHAR* Phase,ENetMode& Mode,int32& Games);
bool PawnWireRevokeOnDestroy(UWorld* W,FSimpleDelegate Revoke);
#endif
#include "LiveCapture.h"
#include "UnrealClient.h"
#include "Misc/Paths.h"
#include "Misc/EngineVersionComparison.h"
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 9, 0)
#include "Editor/EditorEngineDelegates.h"
#endif
#include "Engine/Blueprint.h"
#include "Framework/Notifications/NotificationManager.h"
#include "IAssetViewport.h"
#include "LevelEditor.h"
#include "PlayInEditorDataTypes.h"
#include "Settings/LevelEditorPlaySettings.h"
#include "ToolMenus.h"
#include "UObject/UObjectIterator.h"
#include "Widgets/Notifications/SNotificationList.h"

using namespace PawnWire;

class FPawnWireBridgeModule final : public IBridgeModule, private TPlaySource<FPeers,FLiveAdapters>
{
    TUniquePtr<FLocalPipe> Pipe=MakeUnique<FLocalPipe>();   // Replaced at each opening.
    TFuture<FObject> CaptureJob;
    bool AwaitingCapture = false;
    FString CaptureId;
    FTSTicker::FDelegateHandle Ticker;
    bool bDrive = false, bSetup = false, bModified = false;
    double IdleUntil = 0;
    FLiveReads Reads;
    TMap<FString,FLiveDelta> SceneMarks;
    TMap<FString,FRotator> ViewMarks;
    FString FrameBookmark;
    FRotator FrameRotation=FRotator::ZeroRotator;
    FLiveUI UI;
    // A UI action answers after the game had time to react, so that a new menu or level is seen.
    struct FMenuReply
    {
        FObject Reply;
        FString Before, World;
        TWeakPtr<SWidget> Acted;
        double At=0;
        int32 Polls=0;
        FObject Then;    // A click still to be made, once its list has scrolled the entry into view.
    };
    TOptional<FMenuReply> Menu;
    bool PeerCollect=false, Live=false;
    TArray<FObservation> Recent;
    FObservationSink Empty;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    ITestRecorder* TestRecorder=nullptr;
#endif
    FWireBatch Batch;
    FWireMotion Motion;
    FErrorHistory Errors;       // Errors since Play started, while live access is on.
    TArray<uint64> TestHelpers;
    TArray<FObject> Rebound;   // Receipts that a new target is ending.
#include "WireHold.inl"
#include "WireScenario.inl"
#include "WireAccess.inl"
#include "WireSuite.inl"
#include "WireLab.inl"
#include "WireSeats.inl"
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
#include "AccessFixture.inl"
#endif
    bool PendingCollect = false;

    struct FRun
    {
        FString Id;
        FObject Receipt;
        FCondition Until;
        TSharedPtr<FStateCondition> State;    // A path condition, in place of Until.
        bool StateLost = false;
        TOptional<FTraversal> Plan;
        TOptional<FGameplayInputs> Inputs;
        TWeakObjectPtr<const UInputAction> Action;
        FVector Value = FVector::ZeroVector;
        int32 Remaining = 0;
        double HoldSeconds = 0, ReleaseAt = 0;
        double Deadline = 0;
        double SimDeadline = 0;
        bool Active = false;
        FString Click, Guard;
        bool Key = false;
        bool Jump = false;
        bool Wait = false;
        bool Started = false;
        bool Held = false;
        bool Airborne = false;
        double StartZ = 0;
        double MaxRise = 0;
    } Run;
    struct FRecord
    {
        FObject Submission;
        FObject Result;
    };
    TArray<FString> History;
    TMap<FString, FRecord> Receipts;
    FRetired Retired;

public:
    void Initialize(FObservationSink* In) override
    {
        Connect(In ? *In : Empty);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if(In) TestRecorder=FModuleManager::GetModulePtr<ITestRecorder>(TEXT("PawnWireRecorder"));
#endif
        // Play that the editor was told to run as several processes cannot be matched across them.
        Peers.SeparateProcess=[]{
            if(!GIsEditor || !GEditor) return false;
            const auto Info=GEditor->GetPlayInEditorSessionInfo();
            if(!Info || !Info->OriginalRequestParams.EditorPlaySettings) return false;
            const ULevelEditorPlaySettings* Settings=Info->OriginalRequestParams.EditorPlaySettings;
            bool One=true;
            EPlayNetMode Mode=PIE_Standalone;
            int32 Players=1;
            Settings->GetRunUnderOneProcess(One);
            Settings->GetPlayNetMode(Mode);
            Settings->GetPlayNumberOfClients(Players);
            return !One && (Mode!=PIE_Standalone || Players>1 || Settings->bLaunchSeparateServer);
        };
#if DO_ENABLE_NET_TEST
        Peers.IsFixture=[this](UNetDriver* Driver){
            return Peers.Restore.ContainsByPredicate([&](const FPeers::FRestore& S){return S.Driver==Driver;});
        };
#endif
        // The launch flags set the starting state. The editor menu can change it later.
        FLiveCapture::bAllowed=FParse::Param(FCommandLine::Get(), TEXT("PawnWireScreenshots"));
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")) && FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
           FApp::IsUnattended() && FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
        {
            TArray<FString> Helpers={TEXT("motion_fixture"),TEXT("gesture_fixture"),TEXT("clear_motion")};
            if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")))
                Helpers.Append({TEXT("script_error"),TEXT("script_trace"),TEXT("ensure_fault"),TEXT("remap"),TEXT("replace"),
                    TEXT("error_table"),TEXT("error_other"),TEXT("error_private"),TEXT("error_many"),
                    TEXT("error_thread"),TEXT("error_threads"),TEXT("error_ensure"),TEXT("error_ensure_echo"),
                    TEXT("error_ensure_category"),TEXT("error_after_ensure"),TEXT("error_key")});
            for(const FString& Name : Helpers)
            {
                FFixture Helper;
                Helper.Name=TEXT("test.")+Name;
                Helper.Fields=TEXT("ready:bool");
                Helper.Execute=[Name](UWorld& W,const FFields&)->FFields{
                    if(PawnWireFixture(&W,Name)!=TEXT("ok"))return {};
                    auto R=MakeShared<FJsonObject>();
                    R->SetBoolField(TEXT("ready"),true);
                    return R;
                };
                TestHelpers.Add(RegisterFixture(MoveTemp(Helper)));
            }
        }
#endif
        Ticker = FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateRaw(this, &FPawnWireBridgeModule::Poll));
        FWorldDelegates::OnWorldTickStart.AddRaw(this, &FPawnWireBridgeModule::Before);
        if (GIsEditor) FEditorDelegates::PrePIEEnded.AddRaw(this,&FPawnWireBridgeModule::BeforePIEEnd);
        // Before the world exists, so errors from BeginPlay are kept.
        if (GIsEditor) FEditorDelegates::PreBeginPIE.AddRaw(this,&FPawnWireBridgeModule::BeforePIEStart);
        FWorldDelegates::OnWorldBeginTearDown.AddRaw(this, &FPawnWireBridgeModule::TearDown);
        FWorldDelegates::OnWorldTickEnd.AddRaw(this, &FPawnWireBridgeModule::After);
        if (GIsEditor)
        {
            FEditorDelegates::PausePIE.AddRaw(this,&FPawnWireBridgeModule::OnPause);
            FEditorDelegates::ResumePIE.AddRaw(this,&FPawnWireBridgeModule::OnResume);
            FEditorDelegates::SingleStepPIE.AddRaw(this,&FPawnWireBridgeModule::OnStep);
            FBlueprintCoreDelegates::OnScriptException.AddRaw(this,&FPawnWireBridgeModule::OnScript);
        }
        BindEditor();
        InitSuite();
        if (GIsEditor && GEditor && GEditor->PlayWorld) Unconfirmed=true;
        if (FParse::Param(FCommandLine::Get(), TEXT("PawnWire")))
            OpenAccess(FParse::Param(FCommandLine::Get(), TEXT("PawnWireDrive")) ? EAccess::Drive : EAccess::Read);
    }

    bool Stopping=false;

    void ShutdownModule() override
    {
#if PW_TEST_HOST
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireExitTrial")))
            UE_LOG(LogTemp,Display,TEXT("PW_EXIT Bridge unload stopped=%d objects=%d"),int32(Stopping),int32(UObjectInitialized()));
#endif
        StopBeforeExit();
    }

    void StopBeforeExit() override
    {
        if (!Consumer || Stopping) return;
#if PW_TEST_HOST
        // The exit trial's late case. See ExitTrial.inl in the Recorder.
        FString ExitCase;
        if (UObjectInitialized() && FParse::Value(FCommandLine::Get(),TEXT("PawnWireExitCase="),ExitCase) &&
            ExitCase==TEXT("late")) return;
#endif
        Stopping=true;
        FTSTicker::GetCoreTicker().RemoveTicker(Ticker);
        FWorldDelegates::OnWorldTickStart.RemoveAll(this);
        if (GIsEditor) FEditorDelegates::PrePIEEnded.RemoveAll(this);
        if (GIsEditor) FEditorDelegates::PreBeginPIE.RemoveAll(this);
        FWorldDelegates::OnWorldBeginTearDown.RemoveAll(this);
        FWorldDelegates::OnWorldTickEnd.RemoveAll(this);
        FEditorDelegates::PausePIE.RemoveAll(this);
        FEditorDelegates::ResumePIE.RemoveAll(this);
        FEditorDelegates::SingleStepPIE.RemoveAll(this);
        FBlueprintCoreDelegates::OnScriptException.RemoveAll(this);
        UnbindEditor();
        if (!UObjectInitialized())
        {
            // Object purge already ran. Never synthesize input or call project code here.
            Errors.Close();
            Batch.Diagnostics.Reset();
            if (CaptureJob.IsValid()) CaptureJob.Wait();
            Pipe->Stop();
            Disconnect();
#if PW_TEST_HOST
            if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireExitTrial")))
                UE_LOG(LogTemp,Display,TEXT("PW_EXIT Bridge stopped objects=0"));
#endif
            return;
        }
        CloseAccess(TEXT("shutdown"));
        // Access may already be off with an axis still awaiting player evaluation.
        // No further world tick can drain it or detach the possession listener.
        if (Run.Active && Run.Inputs)
        {
            EndBatch(TEXT("shutdown"));
            Finish(TEXT("shutdown"));
        }
        PumpLab(true);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        LabObservers.Reset();
        if (LabProbeToken) UnregisterLabDefinition(LabProbeToken);
#endif
        for(auto Id:TestHelpers)UnregisterFixture(Id);
        Peers.Stop(TEXT("shutdown"));
        if (Motion.Active()) Motion.Stop();
        Disconnect();
#if PW_TEST_HOST
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireExitTrial")))
            UE_LOG(LogTemp,Display,TEXT("PW_EXIT Bridge stopped objects=%d"),int32(UObjectInitialized()));
#endif
    }

private:

    FObject SubjectRow() const
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("kind"),Pawn.IsValid() ? TEXT("character") : Body.IsValid() ? TEXT("pawn") : TEXT("none"));
        if (Body.IsValid()) Row->SetStringField(TEXT("class"),Body->GetClass()->GetName().Left(128));
        return Row;
    }

    // A live handle from nearby or find, else a subject of the world.
    FStateSubject StateSubject(const FString& Name) const
    {
        FStateSubject Out;
        if (!World.IsValid() || !Player.IsValid()) { Out.Reason=Problem; return Out; }
        return StateSubject(Name,*World.Get(),Player.Get(),Reads);
    }

    static FStateSubject StateSubject(const FString& Name,UWorld& Current,APlayerController* PC,const FLiveReads& Known)
    {
        FStateSubject Out;
        if (ResolveWorldSubject(Current,PC,Name,Out)) return Out;
        const auto Take=[&Out](AActor* A)
        {
            if (A && !A->IsActorBeingDestroyed()) Out.Object=A;
            else { Out.Gone=true; Out.Reason=TEXT("stale_actor"); }
            return Out;
        };
        for (const auto& Ref:Known.Actors) if (Ref.Id==Name) return Take(Ref.Actor.Get());
        // A mesh handle or watch ID selects its owner.
        if (Name==Known.Watch.Id) return Take(Known.Watch.Owner.Get());
        for (const auto& Ref:Known.Meshes) if (Ref.Id==Name) return Take(Ref.Owner.Get());
        Out.Reason=Name.Contains(TEXT("-")) ? Field(MissingInspectionActor(Name),TEXT("status")) : FString(TEXT("unknown_subject"));
        return Out;
    }

    FSubjectResolver Subjects() const
    {
        return [this](const FString& Name){ return StateSubject(Name); };
    }

    // Help explains the refusal: similar names, a count of actors or the components there are.
    static FObject Refusal(const FString& Reason,const FObject& Help)
    {
        Help->SetStringField(TEXT("status"),Reason);
        return Help;
    }

    // Null when the condition compiled, else the reply that refuses it.
    FObject CompileCondition(const FObject& Q,TSharedPtr<FStateCondition>& Out) const
    {
        const FObject* Condition=nullptr;
        if (!Q->TryGetObjectField(TEXT("state"),Condition) || !Condition || !*Condition) return Status(TEXT("invalid_condition"));
        if (PrivateField(World.Get())) return Status(TEXT("private_input"));
        const auto Help=MakeShared<FJsonObject>();
        const auto Compiled=MakeShared<FStateCondition>();
        const FString Reason=Compiled->Compile(*Condition,Subjects(),Help);
        if (!Reason.IsEmpty()) return Refusal(Reason,Help);
        Out=Compiled;
        return {};
    }

    static void NoteValue(const FObject& R,const FStateValue& Value)
    {
        R->SetField(TEXT("value"),Value.Json());
        if (Value.Available()) R->RemoveField(TEXT("unavailable"));
        else R->SetStringField(TEXT("unavailable"),Value.Reason);
    }

    // A wait that was true before the input proves nothing about it.
    static void NoteBefore(const FObject& R,const FStateCondition& Condition,const FStateValue& Before)
    {
        R->SetStringField(TEXT("path"),Condition.Path.Text());
        R->SetStringField(TEXT("class"),Condition.Path.Class());
        R->SetStringField(TEXT("check"),Condition.Describe());
        R->SetField(TEXT("before"),Before.Json());
        if (!Before.Available()) R->SetStringField(TEXT("before_unavailable"),Before.Reason);
        else if (Condition.Match(Before)) R->SetBoolField(TEXT("already_true"),true);
    }

    void NoteMet(const FObject& R,double Input) const
    {
        const double Now=World->GetTimeSeconds();
        R->SetNumberField(TEXT("met_sim_s"),Now);
        if (Input>=0) R->SetNumberField(TEXT("since_input_s"),FMath::RoundToDouble((Now-Input)*1000)/1000);
    }

    FStateValue ReadState(FStatePath& Path)
    {
        const double Start=FPlatformTime::Seconds();
        FStateValue Value;
        if (PrivateField(World.Get())) Value.Reason=TEXT("private_input");
        else Value=Path.Read();
        if (Batch.Profile) Batch.StateMs.Add((FPlatformTime::Seconds()-Start)*1000);
        return Value;
    }

    static FObject StateRow(FStatePath& Path,const FStateValue& Value)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("path"),Path.Text());
        Row->SetStringField(TEXT("class"),Path.Class());
        if (Value.Available()) Row->SetField(TEXT("value"),Value.Json());
        else Row->SetStringField(TEXT("unavailable"),Value.Reason);
        return Row;
    }

    // The standalone read. Every path answers or says why it cannot.
    FObject StateQuery(const FObject& Q)
    {
        const FValues* Paths=nullptr;
        if (!Q->TryGetArrayField(TEXT("paths"),Paths) || Paths->IsEmpty() || Paths->Num()>16)
            return Status(TEXT("invalid_paths"));
        if (PrivateField(World.Get())) return Status(TEXT("private_input"));
        auto R=Status(TEXT("ok"));
        FValues Rows;
        for (const auto& Item:*Paths)
        {
            if (Item->Type!=EJson::String) return Status(TEXT("invalid_paths"));
            const auto Help=MakeShared<FJsonObject>();
            FStatePath Path;
            const FString Reason=Path.Compile(Item->AsString(),Subjects(),Help);
            FObject Row;
            if (Reason.IsEmpty()) Row=StateRow(Path,Path.Read());
            else
            {
                Help->SetStringField(TEXT("unavailable"),Reason);
                Row=Help;
                if (Field(R,TEXT("status"))==TEXT("ok")) R->SetStringField(TEXT("status"),Reason);
            }
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        R->SetArrayField(TEXT("values"),Rows);
        return R;
    }

    FObject InspectSubject(const FObject& Q,UWorld& Current,APlayerController* PC,FLiveReads& Known,bool Private)
    {
        const FString Subject=Field(Q,TEXT("subject")), Match=Field(Q,TEXT("match"));
        if (Subject.IsEmpty() || Subject.Len()>192 || Match.Len()>64) return Status(TEXT("invalid_search"));
        if (Private) return Status(TEXT("private_input"));
        if (!Match.IsEmpty() && PrivateName(Match)) return Status(TEXT("filtered_name"));
        bool All=false;
        Q->TryGetBoolField(TEXT("all"),All);
        if (Subject==TEXT("near"))    // Many actors, so there is no one path to resolve.
            return Match.IsEmpty() ? Status(TEXT("invalid_search")) : Known.Near(Q,PC,Match,All);
        const auto Help=MakeShared<FJsonObject>();
        FStatePath Path;
        const FString Reason=Path.Compile(Subject+TEXT("#exists"),
            [&](const FString& Name){ return StateSubject(Name,Current,PC,Known); },Help);
        if (!Reason.IsEmpty()) return Refusal(Reason,Help);
        UObject* Object=Path.Object();
        if (!Object) return Status(TEXT("stale_actor"));
        if (!Match.IsEmpty()) return ListState(*Object,Subject,Match,All);
        auto R=InspectValues(*Object);
        R->SetStringField(TEXT("subject"),Subject);
        return R;
    }

    // Before an input, read what every later wait compares with. It runs up to the next input.
    void NoteInput()
    {
        for (int32 I=Batch.Rows.Num()+1; I<Batch.Steps.Num(); ++I)
            if (auto* Condition=Batch.Conditions.Find(I)) Batch.StateBefore.Add(I,(*Condition)->Path.Read());
        Batch.InputSim=World->GetTimeSeconds();
    }

    void ExpectStep(const FObject& Q)
    {
        const int32 Index=Batch.Rows.Num();
        FStateCondition& Condition=*Batch.Conditions.FindChecked(Index);
        const double Sim=World->GetTimeSeconds();
        const FStateValue Value=ReadState(Condition.Path);
        if (Batch.PredicateStart<0)
        {
            Batch.PredicateStart=Sim;
            if (!Batch.StateBefore.Contains(Index)) Batch.StateBefore.Add(Index,Value);
        }
        const bool Met=Value.Available() && Condition.Match(Value);
        if (!Met)
        {
            if (!Value.Available()) Batch.StateLost=true;
            // A destroyed subject does not come back, so there is nothing to wait for.
            if (!Condition.Path.Destroyed() && Sim-Batch.PredicateStart<Q->GetNumberField(TEXT("within"))) return;
        }
        auto R=Status(Met ? TEXT("ok") : Batch.StateLost ? TEXT("state_unavailable") : TEXT("condition_failed"));
        NoteBefore(R,Condition,Batch.StateBefore.FindChecked(Index));
        NoteValue(R,Value);
        if (Met) NoteMet(R,Batch.InputSim);
        Stamp(R,TEXT("game_thread"),TEXT("observed"));
        StampSetup(R);
        Batch.Append(R);
    }

    // A state step lists values. A bind step keeps one for the case to check, so it must be readable.
    void PathStep(const FString& Cmd,const FObject& Q)
    {
        auto R=Status(TEXT("ok"));
        if (Cmd==TEXT("sample"))
        {
            Batch.Stream=Q;
            Batch.StreamStep=Batch.Rows.Num();
        }
        else
        {
            FValues Rows;
            for (auto& Path:Batch.Paths.FindChecked(Batch.Rows.Num()))
            {
                const FStateValue Value=ReadState(Path);
                if (Cmd==TEXT("bind"))
                {
                    R->SetStringField(TEXT("path"),Path.Text());
                    R->SetStringField(TEXT("class"),Path.Class());
                    NoteValue(R,Value);
                    if (!Value.Available()) R->SetStringField(TEXT("status"),TEXT("state_unavailable"));
                }
                Rows.Add(MakeShared<FJsonValueObject>(StateRow(Path,Value)));
            }
            if (Cmd==TEXT("state")) R->SetArrayField(TEXT("values"),Rows);
        }
        Stamp(R,TEXT("game_thread"),TEXT("observed"));
        StampSetup(R);
        Batch.Append(R);
    }

    // Why a condition or read field cannot be measured now. Empty when it can.
    FString Unmeasured(const FString& Name,const FSample* CurrentSample=nullptr) const
    {
        const ENeed Need=FieldNeed(Name);
        const FString Reason=Missing(Need);
        if (Need==ENeed::Character && Reason==TEXT("requires_character") && Body.IsValid()) return TEXT("unsupported_field");
        if (Reason.IsEmpty() && FSample::NeedsVelocity(Name) &&
            !(CurrentSample ? CurrentSample->HasVelocity : FSample(Body.Get()).HasVelocity)) return TEXT("velocity_unavailable");
        return Reason;
    }

    // Why a whole plan cannot run. Checked before its first input, so that nothing is left half done.
    FString PlanLacks(const FObject& Q) const
    {
        bool Character=Batch.Probe || !Batch.Watch.IsEmpty();
        for (const TCHAR* Option:{TEXT("surface"),TEXT("art"),TEXT("art_owner"),TEXT("art_fx"),TEXT("pose"),
            TEXT("attachment"),TEXT("pose_space")}) Character |= Q->HasField(Option);
        if (Character) if (const FString Reason=Missing(ENeed::Character); !Reason.IsEmpty()) return Reason;
        for (const auto& Value:Batch.Steps)
        {
            const auto Step=Value->AsObject();
            const FString Cmd=Field(Step,TEXT("cmd")), Query=Field(Step,TEXT("query"));
            FString Reason=Missing(Cmd==TEXT("setup") ? SetupNeed(Field(Step,TEXT("operation"))) :
                CommandNeed(Query.IsEmpty() ? Cmd : Query));
            TArray<FString> Names;
            if (Cmd==TEXT("observe"))
            {
                Field(Step,TEXT("include")).ParseIntoArray(Names,TEXT(","));
                if (Reason.IsEmpty() && Names.Contains(TEXT("pawn"))) Reason=Missing(ENeed::Pawn);
            }
            else if (Cmd==TEXT("until")) Names={Field(Step,TEXT("field"))};
            else if (Cmd==TEXT("read") && Query.IsEmpty())
                (Step->HasField(TEXT("fields")) ? Field(Step,TEXT("fields")) : FString(TEXT("x,y,z,vz,events")))
                    .ParseIntoArray(Names,TEXT(","),false);
            if (Cmd!=TEXT("observe"))
                for (const auto& Name:Names) if (Reason.IsEmpty()) Reason=Unmeasured(Name);
            if (!Reason.IsEmpty()) return Reason;
        }
        return {};
    }

    void Rebinding() override
    {
        if (Motion.Active() && Batch.Result) Rebound.Add(Batch.Result);
        if (Run.Active) Rebound.Add(Run.Receipt);
        if (Lab || Motion.Active()) EndBatch(TEXT("target_changed"));
        Finish(TEXT("target_changed"));
    }
    // New mappings do not end a run. Only a step which holds a removed action ends, by name.
    void Remapped() override
    {
        if (Batch.Result) Batch.Result->SetBoolField(TEXT("mapping_changed"),true);
        auto Unmapped=[this](const TWeakObjectPtr<const UInputAction>& Action)
        {
            return Action.IsValid() &&
                !Catalog.Actions.ContainsByPredicate([&](const FBinding& B){ return B.Asset==Action; });
        };
        // Aim following injects a look action of its own. Once the mappings lose it, the view must stop.
        if (Motion.Pending && Unmapped(Motion.Input.Look))
        {
            Motion.Receipt->SetStringField(TEXT("action"),Motion.Input.Look->GetName());
            EndBatch(TEXT("stale_or_missing_action"));
            return;
        }
        if (!Run.Active) return;
        Run.Receipt->SetBoolField(TEXT("mapping_changed"),true);
        TArray<TWeakObjectPtr<const UInputAction>> Used={Run.Action};
        if (Run.Plan)
        {
            Used.Append({Run.Plan->Move,Run.Plan->Look,Run.Plan->Jump,Run.Plan->Use});
            for (const auto& Item:Run.Plan->Overlays) Used.Add(Item.Action);
        }
        for (const auto& Action:Used)
        {
            if (!Unmapped(Action)) continue;
            Run.Receipt->SetStringField(TEXT("action"),Action->GetName());
            Finish(TEXT("stale_or_missing_action"));
            return;
        }
    }
    void ResetReads() override
    {
        UI.Widgets.Reset();
        Reads = {};
        SceneMarks.Reset();
        ViewMarks.Reset();
        FrameBookmark.Reset();

        Recent.Reset();
        for (const auto& Receipt:Rebound) Receipt->SetObjectField(TEXT("subject"),SubjectRow());
        Rebound.Reset();
    }
    bool WantsAdapters() override { return Batch.Result && Batch.Adapter; }
    bool FollowsBody() const override { return true; }
    void CheckBinding() override
    {
        if (Batch.Result && Batch.Adapter && Batch.AdapterRevision!=Adapters.Revision)
            EndBatch(TEXT("adapter_changed"));
        if (Run.Active && !Problem.IsEmpty()) Finish(TEXT("interrupted"));
        if (Run.Active && World->IsPaused()) Finish(TEXT("paused"));
    }


    void AxisObserved(FKey Key) override
    {
        if (Run.Active && Run.Plan && (Key==EKeys::MouseX || Key==EKeys::MouseY)) ++Run.Plan->AxisEvents;

    }
    void ScalarObserved(FViewport* Port,int32 Id,FKey Key,float Value) override
    {
        if (Run.Inputs && (Run.Active || Run.Inputs->Expected.IsValid()))
            Run.Inputs->Observe(Port,Id,Key,IE_Axis,Value,Tick);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (RevokeDuringAxis && Run.Active && Run.Inputs && Run.Inputs->Expected==Key && Value!=0)
        {
            RevokeDuringAxis=false;
            SetAccess(EAccess::Off);
            AccessStep({EAccess::Drive},0,1.f);
        }
#endif
    }
    void KeyObserved(const FInputKeyEventArgs& Args) override
    {
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        // Drop just the first key's callback evidence. Unreal still receives the release.
        if (Run.Inputs && Args.Key==EKeys::W && Args.Event==IE_Released &&
            Body.IsValid() && Body->ActorHasTag(TEXT("PawnWireTrialMissRelease"))) return;
#endif
        if (Run.Inputs && (Run.Active || Run.Inputs->Expected.IsValid()))
            Run.Inputs->Observe(Args.Viewport,Args.InputDevice==Run.Inputs->Device ? Args.ControllerId : INDEX_NONE,
                Args.Key,Args.Event,0,Tick);
        if (Motion.Pending)
        {
            auto& M=Motion.Input;
            if (Args.Key==M.Button) (Args.Event==IE_Released ? M.Released : M.Received)=true;
            if (Args.Key==M.JumpButton) (Args.Event==IE_Released ? M.JumpReleased : M.JumpReceived)=true;
        }
        if(Run.Plan) for(auto& O:Run.Plan->Overlays)
            if(O.Key==Args.Key && Args.Event==(O.Down?IE_Pressed:IE_Released)) O.Observed=true;
        if (Run.Plan && Args.Key==Run.Plan->JumpButton)
        {
            if (Args.Event==IE_Pressed) Run.Plan->JumpReceived=true;
            if (Args.Event==IE_Released) Run.Plan->JumpReleased=true;
        }
        if (Run.Plan && Args.Key==Run.Plan->Button)
        {
            if (Lab && (!Run.Plan->Sending || !Run.Plan->Route.IsValid() ||
                Run.Plan->Route->Viewport!=Args.Viewport || Run.Plan->Held!=(Args.Event==IE_Pressed))) return;
            if (Args.Event==IE_Pressed) Run.Plan->Received=true;
            if (Args.Event==IE_Released) Run.Plan->Released=true;
        }

    }
    void BeforePIEEnd(bool)
    {
        LoseHold(TEXT("world_ended"));
        if (!Live) return;
        Peers.Stop(TEXT("world_ended"));
        // World teardown can run after the viewport has already disappeared.
        EndBatch(TEXT("world_ended"));
        Finish(TEXT("world_ended"));
    }

    void TearDown(UWorld* Current)
    {
        if (Current==Hold.Origin.Get()) LoseHold(TEXT("world_ended"));
        // A player who leaves takes only its own world with it. The server's world ends the run.
        if(NetworkPlay && Current->WorldType==EWorldType::PIE)
            if(const auto* Server=Peers.Find(TEXT("@s")); !Server || Server->World.Get()==Current) Peers.Stop(TEXT("world_ended"));
        if (Current == World.Get()) { Adapters.Reset(); EndBatch(TEXT("world_ended")); Finish(TEXT("world_ended")); Sink().Leave(); }
    }

    void Stamp(const FObject& E, const TCHAR* Source, const TCHAR* Quality)
    {
        E->SetStringField(TEXT("world"), WorldId);
        E->SetNumberField(TEXT("seq"), Sink().NextSeq());
        E->SetNumberField(TEXT("tick"), Tick);
        E->SetNumberField(TEXT("ms"), FPlatformTime::Seconds() * 1000);
        if (World.IsValid()) E->SetNumberField(TEXT("sim_s"), World->GetTimeSeconds());
        E->SetStringField(TEXT("source"), Source);
        E->SetStringField(TEXT("quality"), Quality);
    }

    void Event(const TCHAR* Name,const TCHAR* Source,const TCHAR* Quality,const FString& Action={}) override
    {
        const int64 Seq=Sink().NextSeq();
        if(Live)
        {
            if(Recent.Num()==16) Recent.RemoveAt(0,1,EAllowShrinking::No);
            auto& E=Recent.AddDefaulted_GetRef();
            E.Kind=Name;
            E.Action=FName(*Action);
            E.Source=Source;
            E.Tick=Tick;
            E.Seq=Seq;
            E.Time=FPlatformTime::Seconds();
            E.Sim=World.IsValid()?World->GetTimeSeconds():0;
        }
        Sink().Signal(Name,Source,FName(*Action),Tick,Seq);
    }

    void RecentEvents(const FData& R) const
    {
        FValues Out;
        for (const auto& E : Recent)
        {
            auto Row = MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("event"), E.Kind.ToString().ToLower());
            Row->SetStringField(TEXT("world"), WorldId);
            Row->SetStringField(TEXT("source"), E.Source.ToString().ToLower());
            Row->SetStringField(TEXT("quality"), E.Source == TEXT("tick_end") ? TEXT("first_observed") : TEXT("callback"));
            Row->SetNumberField(TEXT("tick"), E.Tick);
            Row->SetNumberField(TEXT("seq"), E.Seq);
            Row->SetNumberField(TEXT("ms"), E.Time*1000);
            Row->SetNumberField(TEXT("sim_s"), E.Sim);
            if (!E.Action.IsNone()) Row->SetStringField(TEXT("action"), E.Action.ToString());
            Out.Add(MakeShared<FJsonValueObject>(Row));
        }
        R->SetArrayField(TEXT("events"), Out);
    }

    bool Send(EInputEvent Type)
    {
        if (!Player.IsValid() || !Viewport.IsValid() || !Viewport->Viewport) return false;
        const auto Device = IPlatformInputDeviceMapper::Get().GetDefaultInputDevice();
        Sink().Button(EKeys::SpaceBar, Type == IE_Pressed, TEXT("driver"));
        if (Type==IE_Pressed) Batch.Dispatch(Tick);
        return Player->InputKey(FInputKeyEventArgs(Viewport->Viewport, Device, EKeys::SpaceBar, Type,
            Type == IE_Pressed ? 1.f : 0.f, false, FPlatformTime::Cycles64()));
    }

    void Release()
    {
        if (Run.Plan) Run.Plan->ReleaseOverlays();
        if (Run.Plan && Run.Plan->JumpHeld) Run.Plan->Send(false,true);
        if (Run.Plan && Run.Plan->Held)
        {
            Run.Plan->Send(false);
            Run.Receipt->SetNumberField(TEXT("release_tick"),Tick);
        }
        if (!Run.Held) return;
        Run.Held = false;
        // Direct Enhanced Input samples last one evaluation only. Stopping
        // injection lets UE end the action without flushing anyone else's input.
        if (Run.Key)
        {
            if (!Player.IsValid() || !Viewport.IsValid() || !Viewport->Viewport)
            {
                Run.Receipt->SetBoolField(TEXT("release_unavailable"), true);
                return;
            }
            Send(IE_Released);
        }
        Run.Receipt->SetNumberField(TEXT("release_tick"), Tick);
        Event(TEXT("up"), TEXT("driver"), TEXT("callback"), Field(Run.Receipt, TEXT("action")));
    }

    void Finish(const FString& Reason)
    {
        if (!Run.Active) return;
        if (Lab && LabCallback) return StopLab(Reason);
        TGuardValue<bool> GuardLab(LabCallback,Lab.IsValid());
        if (Run.Inputs && Run.Inputs->RequestStop(Reason)) return;
        Run.Active = false;
        if (Run.Inputs) Run.Inputs->Close(Run.Receipt,Tick);

        Sink().OnEvidence=nullptr;
        Release();
        if (Run.Plan) Run.Plan->Finalize();
        auto& R = Run.Receipt;
        R->SetStringField(TEXT("status"), Run.Inputs ? Run.Inputs->StopReason :
            Reason==TEXT("matched") && Run.Plan && Run.Plan->Button.IsValid() &&
            !Run.Plan->Released ? TEXT("release_unobserved") : Reason);
        if (Run.Jump) R->SetNumberField(TEXT("rise_cm"), FMath::RoundToInt(Run.MaxRise));
        R->SetNumberField(TEXT("end_tick"), Tick);
        Stamp(R, TEXT("runner"), TEXT("first_observed"));
        if (Batch.Profile) Batch.Mark(R, TEXT("completion_ms"));
    }

    // A guarded or managed case is checked immediately before its first input, in the same frame.
    bool LabInputReady()
    {
        if (!LabSafe()) { StopLab(TEXT("lab_interrupted")); return false; }
        if (Lab->CheckedInput) return true;
        Lab->Phase=TEXT("input_check");
        if (!Lab->Prepared(*World.Get(),Adapters,[this]{ return LabSafe(); })) { StopLab(Lab->Problem); return false; }
        Lab->CheckedInput=true;
        Batch.Result->SetNumberField(Lab->GuardOnly ? TEXT("guard_input_tick") : TEXT("lab_input_check_tick"),Tick);
        return true;
    }

    // A wait that could not read its value all the time did not see it stay unmet.
    FString TimeoutCode() const { return Run.StateLost ? TEXT("state_unavailable") : TEXT("timeout"); }

    bool Expired() const
    {
        return FPlatformTime::Seconds() >= Run.Deadline || World->GetTimeSeconds() >= Run.SimDeadline;
    }

    void Before(UWorld* Current, ELevelTick, float Delta)
    {
        // Revocation can run inside a viewport callback. Keep only the release
        // path alive until the original player has processed the queued sample.
        if (!Live && Run.Active && Run.Inputs && !Run.Inputs->StopReason.IsEmpty())
        {
            if (Current==Run.Inputs->World.Get() && !Run.Inputs->AwaitingEvaluation())
                Run.Inputs->Drain(++Tick,Delta);
            return;
        }
        if ((!Live && !Sink().Enabled()) || !Current->IsGameWorld()) return;
        const double BeforeStart=FPlatformTime::Seconds();
        Refresh();
        ObserveHold();
        if (Batch.Result && Batch.HasControl() && (!HoldIntact() || !Pipe->Connected()))
            return EndBatch(Pipe->Connected() ? TEXT("manual_recovery") : TEXT("disconnected"));
        if(NetworkPlay)
        {
            Peers.Before(Current,Pipe->Connected() && !PrivateField(World.Get()));
            return MeasurePeers(BeforeStart);
        }
        if (World.Get() != Current || Current->IsPaused()) return;
        ++Tick;
        Sink().BeginInputTick(Tick);
        Adapters.Tick=Tick;
        if (Motion.Active())
        {
            Motion.Tick=Tick;
            if (!Pipe->Connected() || Target!=Batch.Target || !Problem.IsEmpty() || PrivateField(World.Get()))
                return EndBatch(TEXT("interrupted"));
        }
        if ((Batch.Art.IsValid() || Batch.Surface || Batch.Pose) && (PrivateField(World.Get()) || Target!=Batch.Target || !Problem.IsEmpty()))
            return EndBatch(TEXT("interrupted"));
        if (Batch.Result && Batch.Probe && (Target!=Batch.Target || !Problem.IsEmpty()))
            return EndBatch(TEXT("target_changed"));
        if (Batch.Result && (FPlatformTime::Seconds()>=Batch.Deadline || Current->GetTimeSeconds()>=Batch.SimDeadline))
            return EndBatch(TEXT("plan_timeout"));
        if (Motion.Pending)
        {
            if (!Batch.Watch.IsEmpty() && (Reads.Watch.Id!=Batch.Watch || !Reads.Watch.Mesh.IsValid()))
                return EndBatch(TEXT("stale_watch"));
            Motion.Input.OnInput=[this]{ Batch.Dispatch(Tick); };
            Motion.Drive(Player.Get(),Catalog.Owner.Get());
        }
        if (!Run.Active) return;
        if (Run.Inputs && !Run.Inputs->StopReason.IsEmpty())
        {
            if (!Run.Inputs->AwaitingEvaluation()) Run.Inputs->Drain(Tick,Delta);
            return;
        }
        if (Expired()) { Finish(TimeoutCode()); return; }
        if (!Run.Guard.IsEmpty())
        {
            Reads.Watch.Update();
            if (Run.Guard!=Reads.Watch.Id) { Finish(TEXT("stale_watch")); return; }
            if (!Reads.Watch.Lost.IsEmpty()) { Finish(Reads.Watch.Lost); return; }
        }
        if (!Run.Click.IsEmpty())
        {
            if (PrivateField(World.Get())) { Finish(TEXT("private_input")); return; }
            auto R=UI.Click(Viewport.Get(),Player.Get(),Run.Click);
            if (R->HasField(TEXT("down_handled"))) Batch.Dispatch(Tick);
            Run.Receipt->SetObjectField(TEXT("pointer"),R);
            Finish(Field(R,TEXT("status")));
            return;
        }
        if (Run.Inputs)
        {
            if (!bDrive) return Finish(TEXT("interrupted"));
            if (!Pipe->Connected()) return Finish(TEXT("disconnected"));
            if (SuiteChild && (SuiteLevel.IsEmpty() || !SuiteLevel.Equals(SuitePackage(World.Get()),ESearchCase::CaseSensitive)))
                return Finish(TEXT("case_host_mismatch"));
            // Defer the whole snapshot, never reuse a partial one across frames.
            if (Lab && Lab->GuardOnly && !Lab->CheckedInput && Run.Inputs->WillPress() &&
                (GFrameCounter==Lab->GuardFrame || !Adapters.CanReadFacts(Lab->GuardQueries))) return;
            Run.Started=true;
            if (PrivateField(World.Get()))
            {
                if (Lab) StopLab(TEXT("private_input"));
                return Finish(TEXT("private_input"));
            }
            FString Why;
            {
                TGuardValue<bool> Busy(LabCallback,Lab.IsValid());
                if (Lab)
                {
                    if (!LabSafe()) return StopLab(TEXT("lab_interrupted"));
                    if (Run.Inputs->WillPress() && !LabInputReady()) return;
                }
                Why=Run.Inputs->Step(Tick,Delta,[this]{ Batch.Dispatch(Tick); });
            }
            if (Lab && !Lab->Stop.IsEmpty()) return EndBatch(Lab->Stop);
            // Never add zero to an axis sample that has not been evaluated yet.
            if (!Why.IsEmpty()) Run.Inputs->RequestStop(Why);
            return;
        }
        if (Run.Plan)
        {
            // FreshFact shares a per-engine-frame limit with ordinary queries.
            if (SuiteChild && (SuiteLevel.IsEmpty() || !SuiteLevel.Equals(SuitePackage(World.Get()),ESearchCase::CaseSensitive)))
                return Finish(TEXT("case_host_mismatch"));
            // Defer the whole snapshot, never reuse a partial one across frames.
            if (Lab && Lab->GuardOnly && !Lab->CheckedInput &&
                (GFrameCounter==Lab->GuardFrame || !Adapters.CanReadFacts(Lab->GuardQueries))) return;
            Run.Started=true;
            if (PrivateField(World.Get()))
            {
                if (Lab) StopLab(TEXT("private_input"));
                return Finish(TEXT("private_input"));
            }
            const double Start=FPlatformTime::Seconds();
            FString Reason;
            {
                TGuardValue<bool> Busy(LabCallback,Lab.IsValid());
                if (Lab && !LabInputReady()) return;
                Reason=Run.Plan->Step(Pawn.Get(),Player.Get(),Catalog.Owner.Get(),Tick);
            }
            if (Lab && !Lab->Stop.IsEmpty()) return EndBatch(Lab->Stop);
            Run.Plan->Cost(Start);
            if (!Reason.IsEmpty()) Finish(Reason);
            return;
        }
        if (Run.Wait) { Run.Started = true; return; }
        if (Run.HoldSeconds > 0 && Run.Started && Current->GetTimeSeconds() >= Run.ReleaseAt) Run.Remaining = 0;
        if (!Run.Remaining)
        {
            Release();
            if (!Run.Jump && Run.Until.Key.IsEmpty() && !Run.State) Finish(TEXT("completed"));
            return;
        }
        if (!Run.Action.IsValid() || !Catalog.Owner.IsValid()) { Finish(TEXT("stale_action")); return; }
        if (!Run.Started)
        {
            if ((Run.Jump && (!Pawn.IsValid() || !Pawn->GetCharacterMovement()->IsMovingOnGround())) ||
                (Run.Key && Player->IsInputKeyDown(EKeys::SpaceBar)))
            {
                Finish(TEXT("precondition_changed"));
                return;
            }
            if (Run.Jump) Run.StartZ = Pawn->GetActorLocation().Z;
            Run.Started = Run.Held = true;
            Run.ReleaseAt = Current->GetTimeSeconds() + Run.HoldSeconds;
            Run.Receipt->SetNumberField(TEXT("press_tick"), Tick);
            // A row's sim_s is stamped when the step ends, after whatever the press caused.
            if (!Run.Plan) Run.Receipt->SetNumberField(TEXT("press_sim_s"), Current->GetTimeSeconds());
            if (Run.Key) Run.Receipt->SetBoolField(TEXT("input_handled"), Send(IE_Pressed));
            Event(TEXT("down"), TEXT("driver"), TEXT("callback"), Run.Action->GetName());
        }
        if (!Run.Key)
        {
            Batch.Dispatch(Tick);
            Catalog.Owner->InjectInputForAction(Run.Action.Get(), FInputActionValue(Run.Action->ValueType, Run.Value));
        }
        if (!Run.HoldSeconds) --Run.Remaining;
    }

    void After(UWorld* Current, ELevelTick Kind, float Delta)
    {
        if (!Live && Run.Active && Run.Inputs && Current==Run.Inputs->World.Get() && Run.Inputs->Draining)
        {
            Run.Inputs->After();
            Finish(Run.Inputs->StopReason);
            if (Batch.Child) EndBatch(Run.Inputs->StopReason);
        }
        ObserveHold();
        if (PendingValue && Current==World.Get() && Kind==LEVELTICK_All && Delta>0 &&
            Tick>ValueTick && !Current->IsPaused()) VerifyValue();
        if(NetworkPlay)
        {
            const double Begin=FPlatformTime::Seconds();
            Peers.After(Current,Sink());
            return MeasurePeers(Begin);
        }
        if ((Batch.Pose || Batch.Surface || Batch.Art.IsValid()) &&
            Current == World.Get() && !Current->IsPaused() && !PrivateField(Current))
        {
            if (Batch.Pose) Batch.Pose->Sample(Tick, Player.IsValid() && Pawn.IsValid() && Player->GetPawn() == Pawn.Get());
            const double Begin=FPlatformTime::Seconds();
            if (Batch.Surface) Batch.Surface->Watch();
            const double Middle=FPlatformTime::Seconds();
            if (Batch.Art.IsValid()) Batch.Art->Watch();
            if (Batch.Profile)
            {
                if (Batch.Surface) Batch.SurfaceMs.Add((Middle-Begin)*1000);
                if (Batch.Art.IsValid()) Batch.ArtMs.Add((FPlatformTime::Seconds()-Middle)*1000);
            }
        }
        if (Current != World.Get() || Current->IsPaused() || !Player.IsValid() || Body.IsStale() ||
            Player->GetPawn() != Body.Get()) return;
        if (!Reads.Watch.Id.IsEmpty())
        {
            Reads.Watch.Update();
            if (Run.Active && !Run.Guard.IsEmpty() && !Reads.Watch.Lost.IsEmpty()) Finish(Reads.Watch.Lost);
        }
        if (Motion.Active() && (Motion.Pending || !Motion.Receipt || Batch.Rows.Num()+1<Batch.Steps.Num())) Motion.Frame();
        CaptureSeries();
        ObservePlayer();
        const FSample State(Body.Get());
        if (!Run.Active || !Run.Started) return;
        if (Run.Inputs)
        {
            if (!Run.Inputs->StopReason.IsEmpty() && !Run.Inputs->Draining) return;
            const FString Why=Run.Inputs->After();
            if (Run.Inputs->Draining) return Finish(Run.Inputs->StopReason);
            if (!Why.IsEmpty()) Finish(Why);
            else if (Expired()) Finish(TimeoutCode());
            return;
        }
        if (Expired()) { Finish(TimeoutCode()); return; }
        if (Run.Plan)
        {
            if (Run.Plan->Use.IsValid() && Run.Receipt->HasField(TEXT("press_tick")) &&
                !Run.Receipt->HasField(TEXT("action_tick")) && Catalog.Owner.IsValid() &&
                Catalog.Owner->GetActionValue(Run.Plan->Use.Get()).IsNonZero())
                Run.Receipt->SetNumberField(TEXT("action_tick"),Tick);
            FString Reason=Run.Plan->Observe(Pawn.Get(),Tick);
            if (!Reason.IsEmpty()) Finish(Reason);
            return;
        }
        if (!Run.Wait && Catalog.Owner.IsValid() && Run.Action.IsValid() &&
            !Run.Receipt->HasField(TEXT("action_tick")) && Catalog.Owner->GetActionValue(Run.Action.Get()).IsNonZero())
        {
            Run.Receipt->SetNumberField(TEXT("action_tick"), Tick);
        }
        if (Run.Jump)
        {
            Run.MaxRise = FMath::Max(Run.MaxRise, State.Pos.Z - Run.StartZ);
            if (!Run.Airborne && State.Falling && State.Velocity.Z > 0)
            {
                Run.Airborne = true;
                Run.Receipt->SetNumberField(TEXT("air_tick"), Tick);
            }
            if (Run.Airborne && State.Grounded && Run.MaxRise > 0) Finish(TEXT("landed"));
            return;
        }
        if (Run.State)
        {
            const FStateValue Read=ReadState(Run.State->Path);
            NoteValue(Run.Receipt,Read);
            if (Read.Available() && Run.State->Match(Read))
            {
                double Input=Batch.Child ? Batch.InputSim : -1;
                Run.Receipt->TryGetNumberField(TEXT("press_sim_s"),Input);
                NoteMet(Run.Receipt,Input);
                Finish(TEXT("matched"));
            }
            else if (!Read.Available())
            {
                Run.StateLost=true;
                if (Run.State->Path.Destroyed()) Finish(TEXT("state_unavailable"));
            }
            return;
        }
        double Value;
        if (!State.HasVelocity && FSample::NeedsVelocity(Run.Until.Key)) return Finish(TEXT("velocity_unavailable"));
        if (Run.Until.Match(State, Value))
        {
            Run.Receipt->SetStringField(TEXT("field"), Run.Until.Key);
            Run.Receipt->SetNumberField(TEXT("observed"), Value);
            Finish(TEXT("matched"));
        }
    }

    void StampSetup(const FObject& R) const
    {
        if (Unconfirmed || (GIsEditor && World.IsValid() && World->WorldType==EWorldType::PIE && !InPlay))
            R->SetBoolField(TEXT("history_unknown"),true);
        if (!bModified) return;
        R->SetBoolField(TEXT("modified"),true);
        R->SetStringField(TEXT("setup"),FixtureModified?TEXT("fixture"):TEXT("teleport"));
    }

    FObject Observe(const FObject& Q)
    {
        if (!FWireBatch::ValidObservation(Q)) return Status(TEXT("invalid_observation"));
        auto R=Status(TEXT("ok"));
        auto Data=MakeShared<FJsonObject>();
        R->SetObjectField(TEXT("values"),Data);
        R->SetStringField(TEXT("target"),Target);
        R->SetStringField(TEXT("world"),WorldId);
        R->SetNumberField(TEXT("tick"),Tick);
        TArray<FString> Keys;
        Field(Q,TEXT("include")).ParseIntoArray(Keys,TEXT(","));
        FVector Eye;
        FRotator View;
        Player->GetPlayerViewPoint(Eye,View);
        for (const auto& K:Keys)
        {
            FObject Part=MakeShared<FJsonObject>();
            if (K==TEXT("pawn"))
            {
                if (!Body.IsValid()) return Status(TEXT("requires_pawn"));
                const FSample Sample(Body.Get());
                for (const auto* Name:{TEXT("pos"),TEXT("velocity"),TEXT("grounded")}) Sample.Write(Part,Name);
                if (!Sample.HasVelocity) Part->SetStringField(TEXT("velocity_unavailable"),TEXT("missing_or_invalid_source"));
            }
            else if (K==TEXT("camera"))
            {
                FSample::Vector(Part,TEXT("eye"),Eye);
                FSample::Vector(Part,TEXT("look"),View.Vector());
            }
            else if (K==TEXT("focus"))
            {
                FHitResult Hit;
                FCollisionQueryParams Params;
                Params.AddIgnoredActor(Body.Get());
                const bool Found=World->LineTraceSingleByChannel(Hit,Eye,Eye+View.Vector()*10000,ECC_Visibility,Params);
                Part->SetBoolField(TEXT("hit"),Found);
                if (Found)
                {
                    Part->SetStringField(TEXT("name"),GetNameSafe(Hit.GetActor()));
                    Part->SetNumberField(TEXT("cm"),FMath::RoundToInt(Hit.Distance));
                }
            }
            else if (K==TEXT("inputs"))
            {
                FValues Actions;
                for (const auto& Binding:Catalog.Actions)
                {
                    if (Actions.Num()==64) break;
                    Actions.Add(MakeShared<FJsonValueObject>(Binding.Describe()));
                }
                Part->SetArrayField(TEXT("actions"),Actions);
                Part->SetBoolField(TEXT("truncated"),Actions.Num()<Catalog.Actions.Num());
            }
            else
            {
                if (K==TEXT("hud"))
                {
                    if (PrivateField(World.Get())) return Status(TEXT("private_input"));
                    Part=FLiveUI::Labels(Viewport.Get());
                }
                else if (K==TEXT("properties") || K==TEXT("report"))
                {
                    if (PrivateField(World.Get())) return Status(TEXT("private_input"));
                    const FString Handle=Field(Q,TEXT("actor"));
                    auto* Actor=Reads.Resolve(Handle);
                    if (!Handle.IsEmpty() && Handle==Reads.Watch.Id)
                    {
                        Reads.Watch.Update();
                        if (!Reads.Watch.Lost.IsEmpty()) return Status(Reads.Watch.Lost);
                        Actor=Reads.Watch.Owner.Get();
                    }
                    if (!Actor || Actor->GetWorld()!=World.Get()) return MissingInspectionActor(Handle);
                    Part=InspectActor(*Actor,K==TEXT("report") ? Field(Q,TEXT("report")) : FString());
                }
                else if (K==TEXT("actor")) Part=Reads.Object(Field(Q,TEXT("actor")));
                else Part=Reads.Nearby(Q,Player.Get());
                if (Field(Part,TEXT("status"))!=TEXT("ok")) return Part;
            }
            Data->SetObjectField(K,Part);
        }
        R->SetArrayField(TEXT("reports"),ReportNames());
        return R;
    }

    FObject Inspect(const FObject& Q, bool Describe, bool Child=false)
    {
        auto R = Status(Problem.IsEmpty() ? TEXT("ok") : Problem);
        R->SetStringField(TEXT("project"), FApp::GetProjectName());
        R->SetBoolField(TEXT("drive"), bDrive);
        StampSetup(R);
        R->SetNumberField(TEXT("protocol"), Protocol);
        if (Describe)
        {
            R->SetStringField(TEXT("version"), PluginVersion());
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
            if (PawnWireBenchmarkRemaining()>=0)
                R->SetNumberField(TEXT("benchmark_remaining_s"),PawnWireBenchmarkRemaining());
#endif
            R->SetBoolField(TEXT("recorder"),Consumer!=&Empty);
            R->SetBoolField(TEXT("history"),Sink().Enabled());
            R->SetBoolField(TEXT("pixels"),FLiveCapture::Permitted());
            if (FLiveCapture::Minimized(Viewport.Get())) R->SetBoolField(TEXT("window_minimized"),true);
            auto Caps = MakeShared<FJsonObject>();
            Caps->SetBoolField(TEXT("discovery"),true);
            Caps->SetBoolField(TEXT("setup"),SetupEnabled());
            DescribeGrants(Caps);
            Caps->SetBoolField(TEXT("hold"),LabEnabled());
            Caps->SetBoolField(TEXT("set"),LabEnabled());
            Caps->SetBoolField(TEXT("prepare"),LabEnabled() && !NetworkPlay);
            Caps->SetBoolField(TEXT("start_guard"),bDrive && !NetworkPlay && GIsEditor);
            if (LabEnabled() && !NetworkPlay) R->SetObjectField(TEXT("lab_types"),FLabRun::Describe());
            Caps->SetBoolField(TEXT("invoke"),LabEnabled());
            Caps->SetBoolField(TEXT("resume"),LabEnabled());
            if (Hold.Generation) PauseState(R);
            Caps->SetBoolField(TEXT("scenario"),true);
            R->SetStringField(TEXT("mode"),World.IsValid() && World->WorldType==EWorldType::PIE?
                TEXT("pie"):GIsEditor?TEXT("editor"):TEXT("editor_game"));
            R->SetBoolField(TEXT("nullrhi"),FParse::Param(FCommandLine::Get(),TEXT("nullrhi")));
            R->SetObjectField(TEXT("fixtures"),FFixtures::Fixtures());
            auto Modules=MakeShared<FJsonObject>();
            for(const auto& Plugin:IPluginManager::Get().GetEnabledPlugins())
            {
                if(Plugin->GetLoadedFrom()!=EPluginLoadedFrom::Project) continue;
                for(const auto& Dependency:Plugin->GetDescriptor().Plugins)
                    if(Dependency.Name==TEXT("PawnWire"))
                        for(const auto& Module:Plugin->GetDescriptor().Modules)
                            Modules->SetBoolField(Module.Name.ToString(),FModuleManager::Get().IsModuleLoaded(Module.Name));
            }
            R->SetObjectField(TEXT("companions"),Modules);
            Caps->SetBoolField(TEXT("find"),true);
            Caps->SetBoolField(TEXT("fx_discovery"),true);
            Caps->SetBoolField(TEXT("pawn_art"),bDrive);
            Caps->SetBoolField(TEXT("art_events"),bDrive);
            Caps->SetBoolField(TEXT("art_spawned"),bDrive);
            Caps->SetBoolField(TEXT("pose_samples"),bDrive);
            Caps->SetBoolField(TEXT("art_owner"),bDrive);
            Caps->SetBoolField(TEXT("surface_parameters"),bDrive);
            Caps->SetBoolField(TEXT("batch"),bDrive);
            Caps->SetBoolField(TEXT("state"),true);
            Caps->SetBoolField(TEXT("ui_actions"),bDrive);
            Caps->SetBoolField(TEXT("play"),bDrive && GIsEditor);
            Caps->SetBoolField(TEXT("observe"),true);
            Caps->SetBoolField(TEXT("properties"),true);
            R->SetArrayField(TEXT("reports"),ReportNames());
            R->SetArrayField(TEXT("report_descriptors"),ReportDescriptors());
            Caps->SetBoolField(TEXT("motion"),true);
            Caps->SetBoolField(TEXT("enhanced_input"), Catalog.Owner.IsValid());
            Caps->SetBoolField(TEXT("viewport_observer"), Viewport.IsValid());
            Caps->SetBoolField(TEXT("viewport_key"),Viewport.IsValid() && bDrive);
            Caps->SetBoolField(TEXT("inputs"),bDrive && Missing(ENeed::Pawn).IsEmpty());
            Caps->SetBoolField(TEXT("traverse"),Catalog.Owner.IsValid() && bDrive && Missing(ENeed::Character).IsEmpty());
            Caps->SetBoolField(TEXT("cursor_visible"),Player.IsValid() && Player->bShowMouseCursor);
            Caps->SetBoolField(TEXT("movement"), Missing(ENeed::Character).IsEmpty());
            for (const TCHAR* Key : {TEXT("montage_events"), TEXT("sockets"), TEXT("niagara"),
                TEXT("rendered_measurements")})
            {
                Caps->SetBoolField(Key, false);
            }
            Caps->SetBoolField(TEXT("frame_capture"),Missing(ENeed::Player).IsEmpty() && FLiveCapture::Available(Viewport.Get()));
            auto Suppression=MakeShared<FJsonObject>();
            Suppression->SetBoolField(TEXT("slate"),Caps->GetBoolField(TEXT("frame_capture")) && Viewport->GetGameLayerManager().IsValid());
            Suppression->SetBoolField(TEXT("canvas"),false);
            R->SetObjectField(TEXT("hud_suppression"),Suppression);
            Caps->SetBoolField(TEXT("batch_shot"),FLiveCapture::Permitted());
            Caps->SetBoolField(TEXT("delta"),true);
            Caps->SetBoolField(TEXT("probe"),bDrive);
            Caps->SetBoolField(TEXT("experiments"),bDrive);
            Caps->SetBoolField(TEXT("reference_shape"),bDrive);
            Caps->SetBoolField(TEXT("timed_input"),bDrive);
            Caps->SetBoolField(TEXT("aim_point"),bDrive);
            Caps->SetBoolField(TEXT("guard_aim"),bDrive);
            Caps->SetBoolField(TEXT("chords"),bDrive);
            Caps->SetBoolField(TEXT("hud_text"),Viewport.IsValid() && Viewport->GetGameLayerManager().IsValid());
            Caps->SetBoolField(TEXT("montage_sample"),true);
            R->SetObjectField(TEXT("capabilities"), Caps);
            Adapters.Describe(R,Catalog,false);
            if (Field(Q,TEXT("include"))==TEXT("hud") && !PrivateField(World.Get()))
                R->SetObjectField(TEXT("hud"),FLiveUI::Labels(Viewport.Get()));
        }
        if (!World.IsValid()) return R;
        R->SetStringField(TEXT("world"), WorldId);
        R->SetStringField(TEXT("map"), World->GetMapName());
        R->SetBoolField(TEXT("paused"), World->IsPaused());
        if (!Problem.IsEmpty()) return R;
        if (Q->HasField(TEXT("target")) && Field(Q, TEXT("target")) != Target) return Status(TEXT("stale_target"));
        if (!Describe && Q->HasField(TEXT("query")))
        {
            auto Query=Field(Q,TEXT("query"));
            if (const FString Reason=Missing(CommandNeed(Query)); !Reason.IsEmpty()) return Status(Reason);
            if (Query==TEXT("observe")) return Observe(Q);
            if (Query==TEXT("state") || Query==TEXT("inspect"))
            {
                R=Query==TEXT("state") ? StateQuery(Q) : InspectSubject(Q,*World.Get(),Player.Get(),Reads,PrivateField(World.Get()));
                StampSetup(R);
                Stamp(R,TEXT("game_thread"),World->IsPaused()?TEXT("stale"):TEXT("sample"));
                return R;
            }
            if (Query==TEXT("scene_mark") || Query==TEXT("scene_diff") || Query==TEXT("view_mark"))
            {
                if (PrivateField(World.Get())) return Status(TEXT("private_input"));
                if (Run.Active || Batch.Result) return Status(TEXT("busy"));
                const FString Name=Field(Q,TEXT("name"));
                if (Name.IsEmpty() || Name.Len()>48) return Status(TEXT("invalid_mark"));
                R=Status(TEXT("ok"));
                R->SetStringField(TEXT("name"),Name);
                if (Query==TEXT("view_mark"))
                {
                    if (ViewMarks.Num()>=16 && !ViewMarks.Contains(Name)) return Status(TEXT("mark_limit"));
                    FVector Eye;
                    FRotator View;
                    Player->GetPlayerViewPoint(Eye,View);
                    ViewMarks.Add(Name,View);
                    FSample::Vector(R,TEXT("look"),View.Vector());
                }
                else
                {
                    const bool Diff=Query==TEXT("scene_diff");
                    const auto* Previous=SceneMarks.Find(Name);
                    if (Diff && !Previous) return Status(TEXT("unknown_mark"));
                    if (!Diff && !Previous && SceneMarks.Num()>=4) return Status(TEXT("mark_limit"));
                    FLiveDelta Now;
                    Now.Sample(Body.Get(),Player.Get(),Viewport.Get(),true,Diff ? Previous : nullptr);
                    Now.Report(R);
                    if (Diff)
                    {
                        R->SetBoolField(TEXT("baseline_partial"),Previous->Partial);
                        R->SetBoolField(TEXT("baseline_geometry_partial"),Previous->Sampled<Previous->Eligible);
                        Reads.VisualObserved=true;
                        Reads.VisualPartial |= Now.Partial || Previous->Partial;
                        Now.Compare(*Previous,&Reads,R,64);
                    }
                    else SceneMarks.Add(Name,MoveTemp(Now));
                }
            }
            else if (Query==TEXT("find"))
            {
                const FObject* Filter;
                if (!Q->TryGetObjectField(TEXT("find"),Filter)) return Status(TEXT("invalid_search"));
                R=Reads.Find(*Filter,Player.Get());
            }
            else if (Query==TEXT("visuals"))
            {
                FValues Found;
                TSet<FString> Seen;
                bool NewOnly=false;
                Q->TryGetBoolField(TEXT("new"),NewOnly);
                for (int I=Reads.RecentVisuals.Num()-1; I>=0 && Found.Num()<64; --I)
                {
                    const auto Item=Reads.RecentVisuals[I]->AsObject();
                    if (NewOnly && !Item->GetBoolField(TEXT("appeared"))) continue;
                    UMeshComponent* Mesh=nullptr;
                    auto Select=MakeShared<FJsonObject>();
                    Select->SetStringField(TEXT("mesh"),Field(Item,TEXT("handle")));
                    Reads.SelectMesh(Select,Player.Get(),Mesh);
                    const FString Handle=Field(Item,TEXT("handle"));
                    if (Mesh && !Seen.Contains(Handle))
                    {
                        Seen.Add(Handle);
                        Found.Add(Reads.RecentVisuals[I]);
                    }
                }
                R=Status(TEXT("ok"));
                const TCHAR* Coverage = !Reads.VisualObserved ? TEXT("no_observation") :
                    Reads.VisualPartial ? TEXT("partial_observation") : Found.Num() ? TEXT("matches") :
                    Reads.RecentVisuals.IsEmpty() ? TEXT("no_recorded_changes") : TEXT("no_live_matches");
                R->SetStringField(TEXT("observation"),Coverage);
                R->SetArrayField(TEXT("visuals"),Found);
            }
            else if (Query==TEXT("hud")) R=PrivateField(World.Get()) ? Status(TEXT("private_input")) : FLiveUI::Labels(Viewport.Get());
            else if (Query==TEXT("ui")) R=UI.List(Viewport.Get(),PrivateField(World.Get()));
            else if (Query==TEXT("shape") && Q->HasTypedField<EJson::Boolean>(TEXT("guard_only")) &&
                     Q->GetBoolField(TEXT("guard_only")))
            {
                if (Reads.Watch.Id.IsEmpty() || Field(Q,TEXT("watch"))!=Reads.Watch.Id) return Status(TEXT("stale_watch"));
                Reads.Watch.Update();
                return Status(Reads.Watch.Lost.IsEmpty() ? FString(TEXT("ok")) : Reads.Watch.Lost);
            }
            else if (Query==TEXT("shape"))
            {
                bool Silhouette=false;
                Q->TryGetBoolField(TEXT("silhouette"),Silhouette);
                bool Fine=false;
                Q->TryGetBoolField(TEXT("fine"),Fine);
                const FString Mesh=Field(Q,TEXT("mesh"));
                if (!Mesh.IsEmpty())
                {
                    if (auto Refused=Reads.WatchHandle(Mesh,Player.Get())) return Refused;
                }
                R=Reads.Shape(Mesh.IsEmpty() ? Field(Q,TEXT("watch")) : Reads.Watch.Id,Player.Get(),Silhouette,Fine,
                    Field(Q,TEXT("reference")));
            }
            else if (Query==TEXT("track") && (Run.Active || (Batch.Result && !Child))) return Status(TEXT("busy"));
            else if (Query==TEXT("track") && Field(Q,TEXT("mesh"))==TEXT("@last"))
            {
                if (Reads.LastAppearance.IsEmpty())
                {
                    auto Missing=Status(TEXT("mesh_unavailable"));
                    Missing->SetStringField(TEXT("observation"),Reads.VisualObserved ? TEXT("no_appearance") : TEXT("no_observation"));
                    return Missing;
                }
                Q->SetStringField(TEXT("mesh"),Reads.LastAppearance);
                R=Reads.Surfaces(Q,Pawn.Get(),Player.Get());
            }
            else if (Query==TEXT("track") || Query==TEXT("surfaces")) R=Reads.Surfaces(Q,Pawn.Get(),Player.Get());
            else if (Query==TEXT("nearby")) R=Reads.Nearby(Q,Player.Get());
            else if (Query==TEXT("instances")) R=Reads.Instances(Q,Player.Get());
            else if (Query==TEXT("object")) R=Reads.Object(Field(Q,TEXT("actor")));
            else return Status(TEXT("unknown_query"));
            StampSetup(R);
            Stamp(R,TEXT("game_thread"),World->IsPaused()?TEXT("stale"):TEXT("sample"));
            return R;
        }
        const FSample State(Body.Get());
        R->SetStringField(TEXT("target"), Target);
        if (Body.IsValid()) R->SetStringField(TEXT("pawn"), Body->GetName());
        if (State.Walks) R->SetBoolField(TEXT("grounded"), State.Grounded);
        if (Describe)
        {
            R->SetObjectField(TEXT("subject"),SubjectRow());
            FVector Eye;
            FRotator View;
            Player->GetPlayerViewPoint(Eye,View);
            FSample::Vector(R,TEXT("eye"),Eye);
            FSample::Vector(R,TEXT("look"),View.Vector());
            FValues Rows;
            for (const auto& Binding : Catalog.Actions)
            {
                if (Rows.Num() == 64) break;
                Rows.Add(MakeShared<FJsonValueObject>(Binding.Describe()));
            }
            R->SetArrayField(TEXT("actions"), Rows);
            if (Rows.Num() < Catalog.Actions.Num()) R->SetBoolField(TEXT("truncated"), true);
            R->SetNumberField(TEXT("tick"), Tick);
            return R;
        }
        if (Q->HasField(TEXT("fields")))
        {
            R = Status(TEXT("ok"));
            R->SetStringField(TEXT("target"), Target);
        }
        StampSetup(R);
        Stamp(R, TEXT("game_thread"), World->IsPaused() ? TEXT("stale") : TEXT("sample"));
        TArray<FString> Fields;
        const FString Names = Q->HasField(TEXT("fields")) ? Field(Q, TEXT("fields")) : TEXT("x,y,z,vz,events");
        Names.ParseIntoArray(Fields, TEXT(","), false);
        if (Fields.IsEmpty() || Fields.Num() > 16) return Status(TEXT("invalid_fields"));
        for (const auto& Name : Fields)
        {
            if (Name == TEXT("events")) RecentEvents(R);
            else if (Name == TEXT("camera"))
            {
                FVector Eye;
                FRotator Rotation;
                Player->GetPlayerViewPoint(Eye, Rotation);
                FSample::Vector(R, TEXT("eye"), Eye);
                FSample::Vector(R, TEXT("look"), Rotation.Vector());
            }
            else if (const FString Reason=Unmeasured(Name,&State); !Reason.IsEmpty()) return Status(Reason);
            else if (!State.Write(R, Name)) return Status(TEXT("unknown_field"));
        }
        Reads.Delta(Q,R,Names);
        return R;
    }

    FObject Submit(const FObject& Q, const FString& Id, bool Child=false, bool Validate=false, bool PendingWatch=false,
        TSharedPtr<FStateCondition> Compiled={}, const FStateValue* Before=nullptr)
    {
        if (Run.Active) return Status(TEXT("busy"));
        if (!Problem.IsEmpty()) return Status(Problem);
        if (Field(Q, TEXT("target")) != Target) return Status(TEXT("stale_target"));
        if (World->IsPaused() && !(Validate && Child && Batch.Resumes && HoldIntact())) return Status(TEXT("paused"));
        const FString Test = Field(Q, TEXT("test"));
        FRun Next;
        if (Q->HasField(TEXT("watch")))
        {
            Next.Guard=Field(Q,TEXT("watch"));
            if (Next.Guard.IsEmpty() || Next.Guard!=Reads.Watch.Id) return Status(TEXT("stale_watch"));
            Reads.Watch.Update();
            if (!Reads.Watch.Lost.IsEmpty()) return Status(Reads.Watch.Lost);
        }
        Next.Jump = Test == TEXT("jump");
        Next.Wait = Test == TEXT("until");
        if (Test==TEXT("inputs")) Next.Inputs.Emplace();
        if ((Q->HasField(TEXT("controls")) && !Next.Inputs) ||
            (Q->HasField(TEXT("cmd")) && (Field(Q,TEXT("cmd"))==TEXT("inputs"))!=bool(Next.Inputs)))
            return Status(TEXT("invalid_inputs"));
        if (Test==TEXT("key") || Test==TEXT("traverse")) Next.Plan.Emplace();
        if (Test==TEXT("click")) Next.Click=Field(Q,TEXT("button"));
        if (Next.Click.IsEmpty() && !Next.Plan && !Next.Inputs && !Next.Jump && !Next.Wait && Test != TEXT("action")) return Status(TEXT("unsupported_test"));
        if (!Next.Wait && !bDrive) return Status(TEXT("read_only"));
        if (const FString Reason=Missing(CommandNeed(Test)); !Reason.IsEmpty()) return Status(Reason);
        const FCatalog::FRemoved* Removed=nullptr;
        for (const TCHAR* Role : {TEXT("action"),TEXT("move"),TEXT("look"),TEXT("jump"),TEXT("use")})
            if ((Removed=Catalog.Gone.Find(Field(Q,Role)))) break;
        const FValues* Overlay=nullptr;
        if (!Removed && Q->TryGetArrayField(TEXT("overlay"),Overlay) && Overlay->Num()<=16)
            for (const auto& Item:*Overlay)
                if (Item->Type==EJson::Object && (Removed=Catalog.Gone.Find(Field(Item->AsObject(),TEXT("action"))))) break;
        if (Removed)
        {
            auto Refused=Status(TEXT("stale_or_missing_action"));
            Refused->SetStringField(TEXT("action"),Removed->Name.ToString());
            return Refused;
        }
        const FSample State(Body.Get());
        double Timeout = 5;
        if (Q->HasField(TEXT("timeout")) && (!Q->HasTypedField<EJson::Number>(TEXT("timeout")) ||
            !Q->TryGetNumberField(TEXT("timeout"), Timeout) || !(Timeout >= 0.05 && Timeout <= 30)))
            return Status(TEXT("invalid_timeout"));
        const bool Movement=Q->HasField(TEXT("field")) || Q->HasField(TEXT("cmp")) || Q->HasField(TEXT("threshold"));
        if (Q->HasField(TEXT("state")))
        {
            if (!Next.Click.IsEmpty() || Next.Plan || Next.Jump || Movement) return Status(TEXT("invalid_condition"));
            Next.State=Compiled;
            if (!Next.State) if (const auto Refused=CompileCondition(Q,Next.State)) return Refused;
        }
        else if (Next.Wait || Movement)
        {
            if (!Next.Click.IsEmpty() || Next.Plan || Next.Jump) return Status(TEXT("invalid_condition"));
            if (const FString Reason=Unmeasured(Field(Q,TEXT("field")),&State); !Reason.IsEmpty()) return Status(Reason);
            if (!Next.Until.Parse(Q, State)) return Status(TEXT("invalid_condition"));
        }
        Next.Id = Id;
        Next.Receipt = Status(TEXT("running"));
        auto R = Next.Receipt;
        if (Next.Inputs)
        {
            if (PrivateField(World.Get())) return Status(TEXT("private_input"));
            const FString Why=Next.Inputs->Prepare(Q,Player.Get(),Viewport.Get());
            if (!Why.IsEmpty()) return Status(Why);
            R->SetStringField(TEXT("route"),TEXT("gameplay_viewport"));
        }
        else if (!Next.Click.IsEmpty()) R->SetStringField(TEXT("route"),TEXT("pointer"));
        else if (Next.Plan)
        {
            auto Reason=Next.Plan->Prepare(Q,Reads,Catalog,Validate && PendingWatch,Pawn.Get());
            if (!Reason.IsEmpty()) return Status(Reason);
            Next.Plan->Observer=&Reads;
            if (!Validate && Child && Next.Plan->Fill>0)
            {
                FVector Eye;
                Player->GetPlayerViewPoint(Eye,FrameRotation);
                FrameBookmark=TEXT("@frame_")+Batch.Id;
                R->SetStringField(TEXT("frame_bookmark"),FrameBookmark);
            }
            if (!Validate && Next.Plan->AvoidHud && !PrivateField(World.Get()))
            {
                const auto Hud=FLiveUI::Labels(Viewport.Get());
                const FValues* Labels;
                if (Hud->TryGetArrayField(TEXT("labels"),Labels))
                    for (const auto& L:*Labels)
                        Next.Plan->Labels.Add(FVector2D(L->AsObject()->GetNumberField(TEXT("x")),L->AsObject()->GetNumberField(TEXT("y"))));
                R->SetNumberField(TEXT("hud_points"),Next.Plan->Labels.Num());
            }
            if (Field(Q,TEXT("actor"))==TEXT("@view") && Q->HasField(TEXT("bookmark")))
            {
                const FString Bookmark=Field(Q,TEXT("bookmark"));
                const auto* Saved=!FrameBookmark.IsEmpty() && Bookmark==FrameBookmark ? &FrameRotation : ViewMarks.Find(Bookmark);
                if (!Saved) return Status(TEXT("view_unavailable"));
                Next.Plan->Restore=*Saved;
            }
            else if ((Field(Q,TEXT("actor"))==TEXT("@watch") || Field(Q,TEXT("actor"))==TEXT("@view")) &&
                Field(Q,TEXT("view"))==TEXT("restore") && !Validate)
            {
                if (!Child || !Batch.SavedView.IsSet()) return Status(TEXT("view_unavailable"));
                Next.Plan->Restore=Batch.SavedView;
            }
            Next.Plan->Result=R;
            Next.Plan->Route=Viewport;
            R->SetStringField(TEXT("route"),Test==TEXT("key") ? TEXT("viewport") :
                (Next.Plan->Button.IsValid() || Next.Plan->JumpButton.IsValid()) ? TEXT("enhanced+viewport") : TEXT("enhanced_action"));
        }
        else if (!Next.Wait)
        {
            const FBinding* Chosen = nullptr;
            int32 SpaceCount = 0;
            const auto Handle = Field(Q, TEXT("action"));
            for (const auto& Binding : Catalog.Actions)
            {
                if (Binding.Keys.Contains(EKeys::SpaceBar)) ++SpaceCount;
                if (Next.Jump ? Binding.Asset->GetFName() == TEXT("IA_Jump") : Binding.Handle == Handle)
                {
                    if (Chosen) return Status(TEXT("ambiguous_action"));
                    Chosen = &Binding;
                }
            }
            if (!Chosen) return Status(Next.Jump ? TEXT("jump_action_unavailable") : TEXT("stale_or_missing_action"));
            if (Next.Jump && Chosen->Type != EInputActionValueType::Boolean) return Status(TEXT("jump_type_unsupported"));
            if (Next.Jump && !State.Grounded) return Status(TEXT("not_grounded"));
            Next.Action = Chosen->Asset;
            Next.Key = Next.Jump && SpaceCount == 1 && Chosen->Keys.Contains(EKeys::SpaceBar);
            Next.Value.X = 1;
            Next.Remaining = 1;
            if (Q->HasField(TEXT("hold_s")) &&
                (!Q->HasTypedField<EJson::Number>(TEXT("hold_s")) || !Q->TryGetNumberField(TEXT("hold_s"),Next.HoldSeconds) ||
                 !(Next.HoldSeconds>=.01 && Next.HoldSeconds<=5))) return Status(TEXT("invalid_hold"));
            if (!Next.Jump || Q->HasField(TEXT("ticks")))
            {
                double Count;
                if (!Q->HasTypedField<EJson::Number>(TEXT("ticks")) || !Q->TryGetNumberField(TEXT("ticks"), Count) ||
                    !(Count >= 1 && Count <= 1800) || Count != int32(Count)) return Status(TEXT("invalid_ticks"));
                Next.Remaining = int32(Count);
            }
            if (!Next.Jump)
            {
                const FValues* Values;
                if (!Q->TryGetArrayField(TEXT("value"), Values) || Values->Num() != Chosen->Components())
                    return Status(TEXT("wrong_dimension"));
                for (int32 I = 0; I < Values->Num(); ++I)
                {
                    const auto& V = (*Values)[I];
                    if (V->Type != EJson::Number || !(V->AsNumber() >= -1 && V->AsNumber() <= 1) ||
                        (Chosen->Type == EInputActionValueType::Boolean && V->AsNumber() != 1))
                        return Status(TEXT("invalid_value"));
                    Next.Value[I] = V->AsNumber();
                }
            }
            R->SetStringField(TEXT("route"), Next.Key ? TEXT("controller_space") : TEXT("enhanced_action"));
            R->SetStringField(TEXT("action"), Next.Action->GetName());
        }
        R->SetStringField(TEXT("id"), Id);
        R->SetStringField(TEXT("world"), WorldId);
        R->SetNumberField(TEXT("scheduled_tick"), Tick + 1);
        if (Next.State && !Validate) NoteBefore(R,*Next.State,Before ? *Before : Next.State->Path.Read());
        StampSetup(R);
        Next.Deadline = FPlatformTime::Seconds() + Timeout;
        Next.SimDeadline = World->GetTimeSeconds() + Timeout;
        Next.Active = true;
        if (Validate) return Status(TEXT("ok"));
        Run = MoveTemp(Next);
        if (Run.Inputs)
        {
            // Stock Possess broadcasts unpossession before installing the new pawn.
            // Stop here while the original player's viewport can still take releases.
            Run.Inputs->PawnChange=Player->GetOnNewPawnNotifier().AddLambda([this](APawn* NewPawn)
            {
                if (!Run.Active || !Run.Inputs || NewPawn) return;
                Run.Inputs->RequestStop(TEXT("target_changed"));
                if (!Run.Inputs->Dispatching && !Run.Inputs->Closing) Run.Inputs->ReleaseOwned(Tick);
            });
        }
        if (Run.Plan && Run.Plan->Goal.IsValid() && !Sink().Enabled())
            Run.Plan->Result->SetStringField(TEXT("callback_evidence"),TEXT("unavailable"));
        if (Run.Plan && Run.Plan->Goal.IsValid() && Sink().Enabled())
        {
            Sink().OnEvidence=[this,Owner=GetNameSafe(Body.Get())](const FObservation& E){ Run.Plan->Sample(E,Owner); };
            Sink().PrepareEvidence();
        }
        if (Child && Run.Plan) Run.Plan->OnInput=[this]{ Batch.Dispatch(Tick); };
        if (!Child) Remember(Q,Id,R);
        return R;
    }

    void Remember(const FObject& Q,const FString& Id,const FObject& R)
    {
        if (History.Num() == 64)
        {
            Receipts.Remove(History[0]);
            Retired.Add(History[0]);
            History.RemoveAt(0);
        }
        History.Add(Id);
        Q->RemoveField(TEXT("ticket"));
        Receipts.Add(Id, FRecord{Q, R});
    }

    void EndBatch(const FString& Code)
    {
        if (!Batch.Result) return;
        if (Lab)
        {
            StopLab(Code);
            if (!LabCallback) Finish(Lab->Stop);
            return;
        }
        if (Batch.Child && Run.Inputs && (Run.Inputs->Dispatching || Run.Inputs->Closing ||
            (Code!=TEXT("world_ended") && Code!=TEXT("shutdown") && Run.Inputs->AwaitingEvaluation())))
        {
            Run.Inputs->RequestStop(Code);
            return;
        }
        // A new target says what the player holds now. Appending the last row can close the plan, so say it first.
        if (Batch.Target!=Target) Batch.Result->SetObjectField(TEXT("subject"),SubjectRow());
        if (Motion.Pending) Motion.Done(Code);
        if (Motion.Active() && Motion.Receipt && !Batch.Child) Batch.Append(Motion.Receipt);
        Motion.Stop();
        Finish(Code);
        if (Batch.Child) Batch.Append(Run.Receipt);
        Batch.Close(Code);
    }

    // Scope focus to this plan. Never substitute debris for a lost or ambiguous watch.
    void FocusForm()
    {
        if (!Batch.DeltaLimit || Batch.Watch.IsEmpty() || Batch.Watch!=Reads.Watch.Id) return;
        auto* Mesh=Reads.Watch.Mesh.Get();
        if (!Mesh || (!Batch.FormFocus.IsExplicitlyNull() && Batch.FormFocus.Get()!=Mesh))
        {
            Batch.AmbiguousForm=true;
            return;
        }
        if (!Batch.FormFocus.IsExplicitlyNull()) return;
        Batch.FormFocus=Mesh;
        if (!Batch.Acted)
            if (const auto* Prior=Reads.Forms.Find(Mesh)) Batch.BeforeForm=*Prior;
    }

    // Only a focused deformable mesh needs per-step topology sampling.
    void SampleFocus(FLiveDelta& Sample)
    {
        auto* Mesh=Batch.FormFocus.Get();
        if (!Mesh || Batch.AmbiguousForm) return;
        if (auto* Item=Sample.Visuals.Find(Mesh); Item && Item->Deformable && Item->Visible)
            Item->Geometry=FLiveReads::GeometrySignature(Mesh,4096);
    }

    // Without focus keep the largest deformation, preferring meshes that existed before input.
    void AddForm()
    {
        if (!Batch.Result || !Player.IsValid() || !World.IsValid() || PrivateField(World.Get())) return;
        if (Batch.AmbiguousForm) return;
        if (!Batch.FormFocus.IsExplicitlyNull())
        {
            auto* Mesh=Batch.FormFocus.Get();
            if (!Mesh || !Mesh->IsRegistered() || !Mesh->IsVisible() || Mesh->bHiddenInGame ||
                !IsValid(Mesh->GetOwner()) || Mesh->GetOwner()->IsHidden()) return;
            const auto* D=Batch.Deformed.Find(Mesh);
            if (!D) return;
            Reads.Forms.Add(Mesh,Batch.BeforeForm);
            Batch.Result->SetObjectField(TEXT("form"),Reads.Form(Mesh,Player.Get(),D->New ? nullptr : &D->Start,D->End));
            return;
        }
        UMeshComponent* Best=nullptr;
        FLiveDelta::FDeform Found;
        double Most=0;
        for (const auto& Pair:Batch.Deformed)
        {
            auto* Mesh=Cast<UMeshComponent>(Pair.Key.Get());
            if (!IsValid(Mesh) || !Mesh->IsRegistered() || !Mesh->IsVisible() || Mesh->bHiddenInGame) continue;
            const auto& D=Pair.Value;
            const double Much=2.*(D.New ? D.End : D.End-D.Start).GetAbsMax();
            if (Much<2 || (Best && D.New && !Found.New) || (Best && D.New==Found.New && Much<=Most)) continue;
            Best=Mesh;
            Found=D;
            Most=Much;
        }
        if (Best) Batch.Result->SetObjectField(TEXT("form"),
            Reads.Form(Best,Player.Get(),Found.New ? nullptr : &Found.Start,Found.End));
    }

    // What a later picture is to show: the actor, mesh or place of this aim.
    void RememberTarget(const FObject& Q)
    {
        const FString Actor=Field(Q,TEXT("actor"));
        if (Actor==TEXT("@view")) return;
        Batch.SeenActor.Reset();
        Batch.SeenMesh.Reset();
        Batch.SeenPoint.Reset();
        Batch.SeenInstance=INDEX_NONE;
        const FValues* XYZ=nullptr;
        if (Actor==TEXT("@point"))
        {
            if (Q->TryGetArrayField(TEXT("at"),XYZ) && XYZ->Num()==3)
                Batch.SeenPoint=FVector((*XYZ)[0]->AsNumber(),(*XYZ)[1]->AsNumber(),(*XYZ)[2]->AsNumber());
            return;
        }
        if (Actor==TEXT("@watch"))
        {
            Batch.SeenMesh=Reads.Watch.Mesh;
            Batch.SeenActor=Reads.Watch.Owner;
        }
        else
        {
            for (const auto& Ref:Reads.Meshes)
                if (Ref.Id==Actor) { Batch.SeenMesh=Ref.Mesh; Batch.SeenActor=Ref.Owner; }
            if (!Batch.SeenMesh.IsValid()) Batch.SeenActor=Reads.Resolve(Actor);
        }
        Q->TryGetNumberField(TEXT("instance"),Batch.SeenInstance);
    }

    // Keep short-lived probe effects even when the final pose returns to baseline.
    bool ObserveStep(const FObject& Row,bool Interim=false)
    {
        if (!Batch.DeltaLimit || PrivateField(World.Get()) || !Body.IsValid()) return false;
        const double Start=FPlatformTime::Seconds();
        FLiveDelta Next;
        Next.Sample(Body.Get(),Player.Get(),Viewport.Get());
        SampleFocus(Next);
        Reads.VisualObserved=true;
        Reads.VisualPartial |= Next.Partial || Batch.Previous.Partial;
        const bool Changed=Next.Compare(Batch.Previous,&Reads,Row,Batch.DeltaLimit,Batch.Acted ? &Batch.Deformed : nullptr);
        if (Batch.Probe)
        {
            for (const auto& Value:Row->GetArrayField(TEXT("delta")))
            {
                // Collapse continuous movement, keeping discrete events such as landing.
                const FString Text=Value->AsString();
                for (const TCHAR* Prefix:{TEXT("velocity "),TEXT("view "),TEXT("move_cm ")})
                    if (Text.StartsWith(Prefix))
                        Batch.During.RemoveAll([Prefix](const auto& Old){return Old->AsString().StartsWith(Prefix);});
                if (Batch.During.Num()<Batch.DeltaLimit) Batch.During.Add(Value);
                else ++Batch.Suppressed;
            }
            int32 More=0;
            Row->TryGetNumberField(TEXT("suppressed"),More);
            Batch.Suppressed+=More;
            if (!Interim)
            {
                Row->SetArrayField(TEXT("delta"),Batch.During);
                if (Batch.Suppressed) Row->SetNumberField(TEXT("suppressed"),Batch.Suppressed);
            }
        }
        Batch.Previous=MoveTemp(Next);
        if (Batch.Profile) Batch.ObserveMs+=(FPlatformTime::Seconds()-Start)*1000;
        return Changed;
    }

    void AdvanceBatch(double Now)
    {
        if (!Batch.Result || PendingAction || (Lab && !Lab->Stop.IsEmpty())) return;
        if (!Pipe->Connected()) return EndBatch(TEXT("disconnected"));
        if (!Problem.IsEmpty() || Batch.Target!=Target || !World.IsValid()) return EndBatch(TEXT("target_changed"));
        if (Batch.HasControl() && !HoldIntact()) return EndBatch(TEXT("manual_recovery"));
        if (World->IsPaused() && !(Batch.Resumes && Batch.Rows.IsEmpty())) return EndBatch(PauseCode());
        if (Now>=Batch.Deadline || World->GetTimeSeconds()>=Batch.SimDeadline) return EndBatch(TEXT("plan_timeout"));
        if (Lab && !LabSafe()) return EndBatch(TEXT("lab_interrupted"));
        if (PendingValue) return;
        if (Batch.Probe)
        {
            if (PrivateField(World.Get())) return EndBatch(TEXT("private_input"));
            if (!Body.IsValid()) return EndBatch(TEXT("target_changed"));
            const auto Pos=Body->GetActorLocation();
            const double Jump=FVector::Dist(Pos,Batch.LastPosition);
            Batch.LastPosition=Pos;
            if (Jump>500 || (!Batch.InitialCursor && Player->bShowMouseCursor))
            {
                Batch.Result->SetNumberField(TEXT("jump_cm"),Jump);
                const FString Reason=Jump>500 ? TEXT("sudden_displacement") : TEXT("cursor_opened");
                if (Batch.Child && !Run.Active) Run.Receipt->SetStringField(TEXT("status"),Reason);
                return EndBatch(Reason);
            }
        }
        if (Run.Active)
        {
            if (Batch.Probe && Batch.DeltaLimit && Now>=Batch.NextSample)
            {
                ObserveStep(Status(TEXT("sample")),true);
                Batch.NextSample=Now+.1;
            }
            return;
        }
        if (Batch.Child)
        {
            ObserveStep(Run.Receipt);
            if (!Batch.Append(Run.Receipt)) return;
        }
        if (!Batch.Result) return;
        if (!Batch.Watch.IsEmpty())
        {
            if (Reads.Watch.Id!=Batch.Watch) return EndBatch(TEXT("stale_watch"));
            Reads.Watch.Update();
            if (!Reads.Watch.Lost.IsEmpty()) return EndBatch(Reads.Watch.Lost);
        }
        auto Q=Batch.Step();
        const auto Cmd=Field(Q,TEXT("cmd"));
        if (Cmd==TEXT("if") || Cmd==TEXT("else") || Cmd==TEXT("end"))
        {
            auto Decision=Status(TEXT("ok"));
            if (Cmd==TEXT("if"))
            {
                if (Q->HasField(TEXT("changed")))
                {
                    if (!Batch.Changed.IsSet()) return EndBatch(TEXT("condition_unavailable"));
                    Batch.Branch=Batch.Changed.GetValue();
                    Batch.Changed.Reset();
                    Decision->SetBoolField(TEXT("taken"),Batch.Branch);
                    Batch.Append(Decision);
                    return;
                }
                if(Q->HasField(TEXT("fact_condition")))
                {
                    auto Data=Adapters.Read(Q);
                    if(!Data || !Data->HasField(TEXT("fields")))return EndBatch(TEXT("condition_unavailable"));
                    Batch.Branch=true;
                    for(const auto& Pair:Q->GetObjectField(TEXT("expect"))->Values)
                    {
                        auto V=Data->GetObjectField(TEXT("fields"))->TryGetField(Pair.Key);
                        if(!V || !FJsonValue::CompareEqual(*Pair.Value,*V))Batch.Branch=false;
                    }
                    Data->SetBoolField(TEXT("taken"),Batch.Branch);
                    Batch.Append(Data);
                    return;
                }
                if (!Batch.LastShape) return EndBatch(TEXT("missing_measurement"));
                Decision->Values=Batch.LastShape->Values;
                FWireBatch::Check(Q,Decision);
                if (Field(Decision,TEXT("status"))==TEXT("unavailable_measure")) return EndBatch(TEXT("unavailable_measure"));
                Batch.Branch=Field(Decision,TEXT("status"))==TEXT("ok");
            }
            else Batch.Branch=Cmd==TEXT("end") || !Batch.Branch;
            auto Row=Status(TEXT("ok"));
            Row->SetBoolField(TEXT("taken"),Batch.Branch);
            Batch.Append(Row);
            return;
        }
        if (!Batch.Branch)
        {
            auto Row=Status(TEXT("ok"));
            Row->SetBoolField(TEXT("skipped"),true);
            if (Cmd==TEXT("setup"))
            {
                Row->SetStringField(TEXT("operation"),Field(Q,TEXT("operation")));
                Row->SetNumberField(TEXT("tick"),Tick);
            }
            Batch.Append(Row);
            return;
        }
        if (Cmd==TEXT("adapter"))
        {
            if (Lab || SuiteChild)
            {
                TGuardValue<bool> Busy(LabCallback,true);
                const auto Name=Field(Q,TEXT("name"));
                const auto Pending=Batch.Result;
                const auto Origin=World;
                auto Data=Adapters.FreshFact(Name);
                if (!Batch.Result || Batch.Result!=Pending) return;
                if (Lab && !LabSafe()) return StopLab(TEXT("lab_interrupted"));
                if (SuiteChild && (!Live || !bDrive || !Pipe->Connected() || World!=Origin ||
                    !World.IsValid() || Target!=Batch.Target || Batch.AdapterRevision!=FAdapters::CurrentRevision() ||
                    !SuiteLevel.Equals(SuitePackage(World.Get()),ESearchCase::CaseSensitive) ||
                    ValueConflict(TEXT("prepare"),false,true) || FPlatformTime::Seconds()>=Batch.Deadline))
                    return EndBatch(TEXT("interrupted"));
                auto Row=Status(Data ? TEXT("ok") : TEXT("probe_unavailable"));
                Row->SetStringField(TEXT("name"),Name);
                Stamp(Row,TEXT("adapter"),TEXT("observed"));
                StampSetup(Row);
                if (Data) Row->SetObjectField(TEXT("fields"),Data);
                Batch.Append(Row);
                return;
            }
            AdapterStep(Q);
            return;
        }
        if (Cmd==TEXT("expect"))
        {
            ExpectStep(Q);
            return;
        }
        if (Cmd==TEXT("state") || Cmd==TEXT("bind") || Cmd==TEXT("sample"))
        {
            PathStep(Cmd,Q);
            return;
        }
        if (Cmd==TEXT("guard")) return PrepareLab();
        if(Cmd==TEXT("setup"))
        {
            if (Lab) return PrepareLab();
            const auto Receipt=Batch.Result;
            auto Row=RunSetup(Q);
            if (Receipt==Batch.Result && !PendingValue) Batch.Append(Row);
            return;
        }
        if(Cmd==TEXT("finish_series"))
        {
            if(!Batch.Stream) return EndBatch(TEXT("missing_series"));
            WritePathSamples();
            auto R=Status(TEXT("ok"));
            R->SetNumberField(TEXT("count"),Batch.Series.Num());
            R->SetNumberField(TEXT("dropped"),Batch.Dropped);
            R->SetStringField(TEXT("name"),Field(Batch.Stream,TEXT("name")));
            R->SetStringField(TEXT("world"),WorldId);
            if(HistoryOrder.Num()>=4) { Histories.Remove(HistoryOrder[0]); HistoryOrder.RemoveAt(0); }
            HistoryOrder.Add(Batch.Id);
            Histories.Add(Batch.Id,MoveTemp(Batch.Series));
            Batch.Stream.Reset();
            Batch.Append(R);
            return;
        }
        if (Cmd==TEXT("motion"))
        {
            if (PrivateField(World.Get())) return EndBatch(TEXT("private_input"));
            auto Row=Motion.Step(Q,Batch.Id,Pawn.Get(),Reads,Sink().HooksLive,Catalog,Viewport.Get(),Tick);
            if (Row) Batch.Append(Row);
            return;
        }
        if (Cmd==TEXT("await_event"))
        {
            if (!Batch.Art.IsValid()) return EndBatch(TEXT("art_unavailable"));
            const bool Montage=Field(Q,TEXT("kind"))==TEXT("montage");
            const FString Name=Field(Q,TEXT("name"));
            FPawnWireArtHit Hit;
            if (Batch.Art->Take(Montage,Name,Hit))
            {
                auto Row=Status(TEXT("ok"));
                Row->SetStringField(TEXT("source"),Hit.Source);
                Row->SetNumberField(TEXT("n"),Hit.N);
                Row->SetNumberField(TEXT("late_ms"),FMath::RoundToInt((World->GetTimeSeconds()-Hit.Time)*1000));
                Batch.HitTime=Hit.Time;
                Batch.Append(Row);      // Append can close the plan. Touch nothing afterwards.
            }
            else if (Now>=Batch.StartStep+Q->GetNumberField(TEXT("timeout")))
            {
                auto Row=Status(TEXT("event_timeout"));
                Row->SetStringField(TEXT("note"),Batch.Art->WhyMissing(Montage,Name));
                Batch.Append(Row);
            }
            return;
        }
        if (Cmd!=TEXT("wait") && Cmd!=TEXT("stable"))
        {
            const auto Original=Q;
            Q=MakeShared<FJsonObject>();
            Q->Values=Original->Values;
            Q->SetStringField(TEXT("target"),Target);
            if (!Batch.Watch.IsEmpty()) Q->SetStringField(TEXT("watch"),Batch.Watch);
        }
        const double Start=FPlatformTime::Seconds();
        FObject R;
        if (Cmd==TEXT("wait") || Cmd==TEXT("stable"))
        {
            if (Cmd==TEXT("stable"))
            {
                if (Batch.Watch.IsEmpty()) return EndBatch(TEXT("stale_watch"));
                if (Now>=Batch.StartStep+Q->GetNumberField(TEXT("timeout"))) { Batch.Append(Status(TEXT("unstable"))); return; }
                const auto& Bounds=Reads.Watch.Mesh->Bounds;
                if (!Batch.Sampled || !Bounds.Origin.Equals(Batch.Center,0.5) || !Bounds.BoxExtent.Equals(Batch.Extent,0.5))
                {
                    Batch.Center=Bounds.Origin;
                    Batch.Extent=Bounds.BoxExtent;
                    Batch.Sampled=true;
                    Batch.QuietSince=Now;
                }
            }
            const double Elapsed=Now-Batch.StartStep;
            const double Minimum=Q->GetNumberField(TEXT("seconds"));
            if (Cmd==TEXT("wait") && Batch.Probe && Batch.DeltaLimit)
            {
                double Max=Minimum;
                Q->TryGetNumberField(TEXT("settle"),Max);
                if (Elapsed<Max && Now>=Batch.NextSample)
                {
                    if (ObserveStep(Status(TEXT("sample")),true)) Batch.QuietSince=Now;
                    Batch.NextSample=Now+.1;
                }
                if (Elapsed<Minimum || (Elapsed<Max && Now-Batch.QuietSince<.15)) return;
            }
            else if (Now-Batch.QuietSince<Minimum) return;
            R=Status(TEXT("completed"));
            if (SuiteChild || (Lab && Lab->GuardOnly)) Stamp(R,TEXT("wait"),TEXT("observed"));
        }
        else if (Cmd==TEXT("shot"))
        {
            R=PrivateField(World.Get()) ? Status(TEXT("private_input")) : FLiveCapture::Capture(Viewport.Get(),Q);
            Stamp(R,TEXT("viewport"),TEXT("sample"));
            StampSetup(R);
            if (Field(R,TEXT("status"))==TEXT("ok"))
            {
                AActor* Shown=Batch.SeenActor.Get();
                UMeshComponent* Mesh=Batch.SeenMesh.Get();
                // Without an aim the watched mesh is what the plan is about.
                if (!Shown && !Mesh && !Batch.SeenPoint && !Batch.Watch.IsEmpty() && Reads.Watch.Id==Batch.Watch)
                    Mesh=Reads.Watch.Mesh.Get();
                const FString Seen=Reads.SightView(Player.Get(),Shown,Mesh,Batch.SeenPoint,Batch.SeenInstance);
                if (!Seen.IsEmpty()) R->SetStringField(TEXT("target_view"),Seen);
            }
            if (Batch.Art.IsValid() && Field(R,TEXT("status"))==TEXT("ok")) Batch.Art->FrameBounds(R);
            if (Batch.HitTime>=0)
                R->SetNumberField(TEXT("since_event_ms"),FMath::RoundToInt((World->GetTimeSeconds()-Batch.HitTime)*1000));
            if(Batch.Rows.Num())
            {
                auto Prev=Batch.Rows.Last()->AsObject();
                const FObject* Trigger=nullptr;
                if(Prev->TryGetObjectField(TEXT("adapter"),Trigger) && Trigger && *Trigger)
                    R->SetObjectField(TEXT("trigger"),*Trigger);
            }
        }
        else if (Cmd==TEXT("observe"))
        {
            Batch.Changed.Reset();
            R=Observe(Q);
            if (Field(R,TEXT("status"))==TEXT("ok"))
            {
                const auto& Data=R->GetObjectField(TEXT("values"));
                const FString Mark=Field(Q,TEXT("mark")), Compare=Field(Q,TEXT("compare"));
                if (!Compare.IsEmpty())
                {
                    auto Previous=Batch.Observations.FindRef(Compare);
                    if (!Previous) return EndBatch(TEXT("missing_observation"));
                    FValues Changes;
                    for (const auto& Pair:Data->Values)
                    {
                        auto Old=Previous->TryGetField(Pair.Key);
                        if (!Old) return EndBatch(TEXT("condition_unavailable"));
                        if (FJsonValue::CompareEqual(*Pair.Value,*Old)) continue;
                        if (Pair.Key==TEXT("properties") || Pair.Key==TEXT("report"))
                        {
                            const auto& Before=Old->AsObject()->GetObjectField(TEXT("fields"));
                            const auto& After=Pair.Value->AsObject()->GetObjectField(TEXT("fields"));
                            const FString Prefix=FString(Pair.Key)+TEXT(".");
                            for (const auto& Item:After->Values)
                            {
                                auto Prior=Before->TryGetField(Item.Key);
                                if (!Prior || !FJsonValue::CompareEqual(*Prior,*Item.Value))
                                    Changes.Add(MakeShared<FJsonValueString>(Prefix+FString(Item.Key)));
                            }
                            for (const auto& Item:Before->Values)
                                if (!After->HasField(Item.Key))
                                    Changes.Add(MakeShared<FJsonValueString>(Prefix+FString(Item.Key)));
                            if (Old->AsObject()->GetBoolField(TEXT("truncated"))!=Pair.Value->AsObject()->GetBoolField(TEXT("truncated")))
                                Changes.Add(MakeShared<FJsonValueString>(Prefix+TEXT("$truncated")));
                        }
                        else Changes.Add(MakeShared<FJsonValueString>(FString(Pair.Key)));
                    }
                    Batch.Changed=!Changes.IsEmpty();
                    R->SetBoolField(TEXT("changed"),Batch.Changed.GetValue());
                    R->SetArrayField(TEXT("changes"),Changes);
                }
                if (!Mark.IsEmpty()) Batch.Observations.Add(Mark,Data);
            }
        }
        else if (Cmd==TEXT("read") || Cmd==TEXT("shape") || Cmd==TEXT("track"))
        {
            if (Cmd==TEXT("track") && Batch.NextSearch>0)
            {
                if (Now>=Batch.StartStep+Q->GetNumberField(TEXT("await_s"))) { Batch.Append(Status(TEXT("mesh_unavailable"))); return; }
                if (Now<Batch.NextSearch) return;
            }
            Reads.ProjectionMs=Batch.Profile ? &Batch.ProjectionMs : nullptr;
            TArray<FVector> Samples;
            if (Q->HasField(TEXT("mark")) || Q->HasField(TEXT("compare"))) Reads.WorldSamples=&Samples;
            R=Inspect(Q,false,true);
            Reads.WorldSamples=nullptr;
            Reads.ProjectionMs=nullptr;
            if (Batch.Profile) Batch.ObserveMs+=(FPlatformTime::Seconds()-Start)*1000;
            if (Cmd==TEXT("track") && Field(R,TEXT("status"))==TEXT("mesh_unavailable") && Q->HasField(TEXT("await_s")))
            {
                Batch.NextSearch=Now+0.1;
                return;
            }
            if (Cmd==TEXT("track") && Field(R,TEXT("status"))==TEXT("ok")) Batch.Watch=Field(R,TEXT("watch"));
            if (Cmd==TEXT("shape"))
            {
                if (Q->HasField(TEXT("mesh")) && Field(R,TEXT("status"))==TEXT("ok")) Batch.Watch=Field(R,TEXT("watch"));
                Batch.Measure(Q,R,Samples);
            }
            if ((Cmd==TEXT("track") || Cmd==TEXT("shape")) && Field(R,TEXT("status"))==TEXT("ok"))
                FocusForm();
        }
        else
        {
            // Plain mouse movement can correct the aim. A drag presses its button before moving.
            const bool MouseInput=Cmd==TEXT("mouse") && (Q->HasField(TEXT("key")) ||
                Q->HasField(TEXT("overlay")) || Q->HasField(TEXT("modifiers")) || Q->HasField(TEXT("stroke")));
            if (Batch.AimBlocked && (Cmd==TEXT("key") || Cmd==TEXT("inputs") || Cmd==TEXT("do") || Cmd==TEXT("stroke") || MouseInput))
            {
                Batch.Append(Status(TEXT("aim_blocked")));
                return;
            }
            if (Cmd==TEXT("stroke"))
            {
                FVector Eye;
                FRotator View;
                Player->GetPlayerViewPoint(Eye,View);
                Batch.SavedView=View;
            }
            // until sends no input, so it must not hide the event it follows.
            if (Cmd==TEXT("traverse")) RememberTarget(Q);
            if (Cmd==TEXT("key") || Cmd==TEXT("inputs") || Cmd==TEXT("do") || Cmd==TEXT("mouse") || Cmd==TEXT("stroke") || Cmd==TEXT("click"))
                Batch.Acted=true;
            if (Cmd!=TEXT("until"))
            {
                Batch.HitTime=-1;
                if (Batch.Art.IsValid()) Batch.Art->MarkInput();
                NoteInput();
            }
            // until compares with the value before the input ahead of it. do reads its own.
            R=Submit(Q,Batch.Id,true,false,false,Batch.Conditions.FindRef(Batch.Rows.Num()),
                Cmd==TEXT("until") ? Batch.StateBefore.Find(Batch.Rows.Num()) : nullptr);
            if (Batch.Profile) Batch.SubmitMs+=(FPlatformTime::Seconds()-Start)*1000;
            if (Run.Active) { Batch.Child=true; return; }
        }
        ObserveStep(R);
        Batch.Append(R);
    }

    // Legacy bookmark RPC remains idle-only.
    FObject Teleport(const FObject& Q)
    {
        if (!SetupEnabled()) return SetupDisabled();
        if (Run.Active || Batch.Result) return Status(TEXT("busy"));
        if (const FString Reason=Missing(ENeed::Character); !Reason.IsEmpty()) return Status(Reason);
        if (World->IsPaused()) return Status(TEXT("paused"));
        if (World->GetNetMode()!=NM_Standalone) return Status(TEXT("requires_standalone"));
        if (Field(Q,TEXT("target"))!=Target) return Status(TEXT("stale_target"));
        if (Field(Q,TEXT("project"))!=FApp::GetProjectName() || Field(Q,TEXT("map"))!=World->GetMapName())
            return Status(TEXT("bookmark_mismatch"));
        auto R=Status(TEXT("ok"));
        FVector To, Aim=FVector::ZeroVector;
        const bool Stand=Q->HasField(TEXT("mesh")) || Q->HasField(TEXT("find"));
        bool Face=Stand;
        if (Stand)
        {
            double Offset=100;
            if (Q->HasField(TEXT("pos")) ||
                (Q->HasField(TEXT("offset")) && (!Q->HasTypedField<EJson::Number>(TEXT("offset")) ||
                    !Q->TryGetNumberField(TEXT("offset"),Offset) || !(Offset>=1 && Offset<=2000))) ||
                (Q->HasField(TEXT("face")) && (!Q->HasTypedField<EJson::Boolean>(TEXT("face")) ||
                    !Q->TryGetBoolField(TEXT("face"),Face)))) return Status(TEXT("invalid_stand"));
            UMeshComponent* Mesh=nullptr;
            auto Selected=Reads.SelectMesh(Q,Player.Get(),Mesh);
            if (!Mesh) return Selected;
            if (!FLiveReads::Stand(Pawn.Get(),Mesh,Offset,To,Aim)) return Status(TEXT("no_stand_point"));
            R->SetObjectField(TEXT("selected"),Selected);
            FSample::Vector(R,TEXT("aim"),Aim);
        }
        else
        {
            const FValues* Values;
            if (Q->HasField(TEXT("offset")) || Q->HasField(TEXT("face")) ||
                !Q->TryGetArrayField(TEXT("pos"),Values) || Values->Num()!=3) return Status(TEXT("invalid_position"));
            for (int I=0; I<3; ++I)
            {
                auto V=(*Values)[I];
                if (V->Type!=EJson::Number || !V->TryGetNumber(To[I]) || !(FMath::Abs(To[I])<HALF_WORLD_MAX))
                    return Status(TEXT("invalid_position"));
            }
        }
        FSample::Vector(R,TEXT("before"),Pawn->GetActorLocation());
        MarkIntervention(TEXT("teleport"),false);
        R->SetStringField(TEXT("operation"),TEXT("teleport"));
        StampSetup(R);
        Stamp(R,TEXT("fixture"),TEXT("observed"));
        if (!Pawn->TeleportTo(To,Pawn->GetActorRotation(),false,false))
        {
            R->SetStringField(TEXT("status"),TEXT("teleport_blocked"));
            RecordSetup(R);
            return R;
        }
        // Reset spatial observations and watches, retain only the same live objects.
        auto References=MoveTemp(Reads.Meshes);
        Reads={};
        References.RemoveAll([this](const FLiveReads::FFoundMesh& Ref){
            return !Ref.Mesh.IsValid() || !Ref.Owner.IsValid() || Ref.Mesh->GetOwner()!=Ref.Owner.Get()
                || !Ref.Mesh->IsRegistered() || Ref.Mesh->GetWorld()!=World.Get();
        });
        Reads.Meshes=MoveTemp(References);
        if (Stand)
        {
            const auto Handle=Field(R->GetObjectField(TEXT("selected")),TEXT("handle"));
            R->SetBoolField(TEXT("identity_verified"),Reads.Meshes.ContainsByPredicate(
                [&](const FLiveReads::FFoundMesh& Ref){ return Ref.Id==Handle; }));
        }
        UI.Widgets.Reset();
        Target=Token();
        R->SetStringField(TEXT("target"),Target);
        StampSetup(R);
        FSample::Vector(R,TEXT("requested"),To);
        if (Pawn.IsValid() && Player.IsValid() && Player->GetPawn()==Pawn.Get())
        {
            const FVector Actual=Pawn->GetActorLocation();
            FSample::Vector(R,TEXT("actual"),Actual);
            if (Stand)
            {
                if (auto* Movement=Pawn->GetCharacterMovement()) Movement->StopMovementImmediately();
                if (!Actual.Equals(To,.1)) R->SetStringField(TEXT("status"),TEXT("stand_adjusted"));
                if (Face)
                {
                    const auto View=(Aim-Pawn->GetPawnViewLocation()).Rotation();
                    Player->SetControlRotation(View);
                    FSample::Vector(R,TEXT("requested_look"),View.Vector());
                }
            }
        }
        else R->SetStringField(TEXT("status"),TEXT("target_changed"));
        RecordSetup(R);
        return R;
    }

    // click, type, scroll or key. These run here and not in the world tick, which stops while the game is paused.
    // Why no menu can be acted on now. Empty when one can.
    FString MenuBlocked(const FObject& Q) const
    {
        if (NetworkPlay) return TEXT("single_player_only");
        if (!Problem.IsEmpty()) return Problem;
        if (!bDrive) return TEXT("read_only");
        if (Run.Active || Batch.Result) return TEXT("busy");
        if (Q->HasField(TEXT("target")) && Field(Q,TEXT("target"))!=Target) return TEXT("stale_target");
        return {};
    }

    FObject MenuAction(const FObject& Q)
    {
        if (const FString Reason=MenuBlocked(Q); !Reason.IsEmpty()) return Status(Reason);
        const FString Before=FLiveUI::Signature(Viewport.Get());
        TWeakPtr<SWidget> Acted;
        auto R=UI.Act(Viewport.Get(),Player.Get(),Q,Acted);
        const FString Code=Field(R,TEXT("status"));
        if (Code==TEXT("delivered") || Code==TEXT("pointer_unhandled") || Code==TEXT("scrolling"))
        {
            Menu=FMenuReply{R,Before,WorldId,Acted,FPlatformTime::Seconds()};
            if (Code==TEXT("scrolling")) Menu->Then=Q;
        }
        else
        {
            R->SetStringField(TEXT("world"),WorldId);
            R->SetBoolField(TEXT("paused"),World->IsPaused());
        }
        return R;
    }

    bool Travelling() const
    {
        if (!World.IsValid()) return true;
        const FWorldContext* Context=GEngine->GetWorldContextFromWorld(World.Get());
        return World->IsInSeamlessTravel() || (Context && (!Context->TravelURL.IsEmpty() || Context->PendingNetGame));
    }

    // The second half of a click on an entry that had to be scrolled into view. Everything is checked again.
    void ClickScrolled(double Now)
    {
        const FObject Q=Menu->Then;
        const TSharedPtr<SWidget> Entry=Menu->Acted.Pin();
        FString Blocked=MenuBlocked(Q);
        if (Blocked.IsEmpty() && (WorldId!=Menu->World || Travelling())) Blocked=TEXT("session_changed");
        if (Blocked.IsEmpty() && !Entry) Blocked=TEXT("stale_widget");
        // "changed" speaks of the click alone, not of the scrolling before it.
        const FString Before=FLiveUI::Signature(Viewport.Get());
        TWeakPtr<SWidget> Acted;
        auto R=Blocked.IsEmpty() ? UI.Act(Viewport.Get(),Player.Get(),Q,Acted,Entry) : Status(Blocked);
        R->SetBoolField(TEXT("scrolled"),true);
        const FString Code=Field(R,TEXT("status"));
        if (Code==TEXT("delivered") || Code==TEXT("pointer_unhandled"))
        {
            Menu=FMenuReply{R,Before,WorldId,Acted,Now};
            return;
        }
        R->SetStringField(TEXT("world"),WorldId);
        if (World.IsValid()) R->SetBoolField(TEXT("paused"),World->IsPaused());
        Menu.Reset();
        Reply(R);
    }

    // A few frames after the action, or once a level it asked for has loaded.
    void FinishMenu(double Now)
    {
        if (++Menu->Polls<3 || Now-Menu->At<.2) return;
        if (Menu->Then) { ClickScrolled(Now); return; }
        const bool Settled=Problem.IsEmpty() && !Travelling();
        if (!Settled && Now-Menu->At<3) return;
        auto R=Menu->Reply;
        if (Settled)
        {
            const bool Moved=WorldId!=Menu->World;
            R->SetStringField(TEXT("world"),WorldId);
            if (Moved) R->SetStringField(TEXT("previous_world"),Menu->World);
            R->SetBoolField(TEXT("paused"),World->IsPaused());
            R->SetBoolField(TEXT("changed"),Moved || FLiveUI::Signature(Viewport.Get())!=Menu->Before);
            if (!Moved)
                if (const auto Row=FLiveUI::Row(Viewport.Get(),Menu->Acted,PrivateField(World.Get())))
                    R->SetObjectField(TEXT("widget"),Row);
            StampSetup(R);
        }
        else R->SetStringField(TEXT("unsettled"),Problem.IsEmpty() ? FString(TEXT("travelling")) : Problem);
        Menu.Reset();
        Reply(R);
    }

    FObject Request(const FObject& Q)
    {
        if (Field(Q, TEXT("ticket")) != Pipe->Ticket) return Status(TEXT("denied"));
        // A CLI that compares the protocol itself never gets here with another one. An older CLI does.
        double Theirs=0;
        if (!Q->TryGetNumberField(TEXT("protocol"),Theirs) || Theirs!=Protocol)
        {
            auto R=Status(TEXT("version_mismatch"));
            R->SetNumberField(TEXT("protocol"),Protocol);
            R->SetStringField(TEXT("version"),PluginVersion());
            const FString Cli=InstalledCli();
            R->SetStringField(TEXT("reason"),FString::Printf(TEXT("This CLI sends %s, but PawnWire %s in Unreal has protocol %d. Nothing was done."),
                Theirs ? *FString::Printf(TEXT("protocol %g"),Theirs) : TEXT("no protocol number"),*PluginVersion(),Protocol));
            R->SetStringField(TEXT("fix"),Cli.IsEmpty() ? FString(TEXT("Use the CLI from the same version as the plugin.")) :
                TEXT("Use this project's own CLI, from the project's folder: ")+Cli);
            return R;
        }
        Q->RemoveField(TEXT("protocol"));
        const FString Op = Field(Q, TEXT("op"));
        if (SuiteChild)
        {
            if (SuiteClosing || SuiteOwner.IsEmpty() ||
                !SuiteOwner.Equals(Field(Q,TEXT("suite_owner")),ESearchCase::CaseSensitive))
                return Status(TEXT("denied"));
            Q->RemoveField(TEXT("suite_owner"));
        }
        if (Op==TEXT("suite_status") || Op==TEXT("suite_close")) return SuiteCommand(Op);
        if (Op==TEXT("play")) return PlayCommand(Q);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (Op==TEXT("fixture") && Field(Q,TEXT("command")).StartsWith(TEXT("access_")))
            return AccessFixture(Field(Q,TEXT("command")));
#endif
        if (Q->HasField(TEXT("expected_world")) &&
            (!World.IsValid() || Field(Q,TEXT("expected_world"))!=WorldId || NetworkPlay))
        {
            auto Changed = Status(TEXT("session_changed"));
            if (NetworkPlay) Changed->SetStringField(TEXT("reason"),TEXT("multiplayer"));
            Changed->SetStringField(TEXT("world"),WorldId);
            Changed->SetStringField(TEXT("previous_world"),Field(Q,TEXT("expected_world")));
            Changed->SetBoolField(TEXT("rebind_required"),true);
            return Changed;
        }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (Op==TEXT("finish_benchmark"))
        {
            if (!World.IsValid() || !Q->HasField(TEXT("expected_world")) || PawnWireBenchmarkRemaining()<0)
                return Status(TEXT("denied"));
            return Status(PawnWireFixture(World.Get(),TEXT("done")));
        }
#endif
        // The log of this process, with or without a Play world.
        if (Op==TEXT("errors"))
        {
            auto R=Status(TEXT("ok"));
            Errors.Read(R);
            return R;
        }
        if (Op==TEXT("adapter_docs"))
        {
            auto R=Status(TEXT("ok"));
            R->SetStringField(TEXT("project"),FApp::GetProjectName());
            R->SetStringField(TEXT("project_file"),FPaths::ConvertRelativePathToFull(FPaths::GetProjectFilePath()));
            return R;
        }
        if (SeatOp(Q,Op)) return NetworkPlay ? SeatTool(Q,Op) : Status(TEXT("requires_multiplayer"));
        if (Op==TEXT("ui")) return HeldHere() ? PauseRefusal(TEXT("paused")) : MenuAction(Q);
        // With separate processes there may be no server here at all, and that must still be named.
        if(NetworkPlay || Peers.SeparateProcess())
        {
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
            auto CanActivateFixture=[this]{
                return bSetup && bDrive && !PrivateField(World.Get()) && !Peers.Active && Peers.Ready() &&
                    Peers.Find(TEXT("@c1")) && Peers.Find(TEXT("@c2")) && !Peers.Find(TEXT("@c3"));
            };
            if(Op==TEXT("fixture") && GEditor && GEditor->PlayWorld)
            {
                const FString Command=Field(Q,TEXT("command"));
                if(Command==TEXT("done")) return Status(PawnWireFixture(GEditor->PlayWorld.Get(),Command));
                if(Command!=TEXT("duel") && Command!=TEXT("race") && Command!=TEXT("reject") &&
                   Command!=TEXT("omit") && Command!=TEXT("errors")) return Status(TEXT("denied"));
                if(Field(Q,TEXT("target"))!=Peers.Target) return Status(TEXT("stale_target"));
                if(Peers.Active) return Status(TEXT("busy"));
                if(!CanActivateFixture())
                    return Status(TEXT("denied"));
                auto Reply=Status(PawnWireFixture(GEditor->PlayWorld.Get(),Command));
                Reply->SetObjectField(TEXT("fixtures"),PawnWirePeerFixtures(true));
                Reply->SetStringField(TEXT("target"),Peers.Target);
                return Reply;
            }
            if(Op==TEXT("match_probe") && bDrive && bSetup && FApp::IsUnattended() &&
                FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
            {
                auto WorldOf=[this](const FString& Alias){ auto* N=Peers.Find(Alias); return N ? N->World.Get() : nullptr; };
                return PawnWireMatchProbe(WorldOf(TEXT("@s")),WorldOf(Field(Q,TEXT("peer"))),WorldOf(Field(Q,TEXT("by"))),Q);
            }
            if(Op==TEXT("input_probe") && bDrive && bSetup && FApp::IsUnattended() &&
                FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
            {
                auto R=Status(TEXT("ok"));
                const FString ProbeCommand=Field(Q,TEXT("command"));
                if(ProbeCommand==TEXT("edit_lag") || ProbeCommand==TEXT("reset_lag"))
                    return Peers.TestLagConflict(ProbeCommand==TEXT("edit_lag"));
                if(Peers.Active && ProbeCommand!=TEXT("flush")) return Status(TEXT("busy"));
                bool Reset=ProbeCommand==TEXT("start");
                for(auto& N:Peers.Nodes) if(!N.Seat.IsEmpty() && N.World.IsValid())
                {
                    auto* V=N.World->GetGameViewport();
                    if(N.Seat==TEXT("@c2") && N.Raw.IsValid())
                    {
                        if(ProbeCommand==TEXT("flush")) N.Raw->FlushPressedKeys();
                        if(ProbeCommand==TEXT("private") || ProbeCommand==TEXT("resume"))
                        {
                            if(!V || !V->ViewportConsole) return Status(TEXT("missing_console"));
                            const bool Hide=ProbeCommand==TEXT("private");
                            V->ViewportConsole->FakeGotoState(Hide?FName(TEXT("Typing")):NAME_None);
                            if(V->ViewportConsole->ConsoleActive()!=Hide) return Status(TEXT("console_failed"));
                            N.Raw->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::Z,Hide?IE_Pressed:IE_Released,Hide?1.f:0.f,1));
                        }
                    }
                    if(Reset && N.Seat==TEXT("@c1") && V && V->GetGameViewportWidget())
                        FSlateApplication::Get().SetUserFocus(0,V->GetGameViewportWidget(),EFocusCause::SetDirectly);
                    R->SetObjectField(N.Seat,PawnWireObserveInput(N.World.Get(),Reset));
                }
                return R;
            }
            if(Op==TEXT("recorder_test") && Field(Q,TEXT("command"))==TEXT("f9") && TestRecorder &&
                FApp::IsUnattended() && FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
            {
                // Hidden offscreen editors have no OS focus. Emulate the human playing client 1.
                auto* Seat=Peers.Find(TEXT("@c1"));
                auto* View=Seat && Seat->World.IsValid() ? Seat->World->GetGameViewport() : nullptr;
                if(View && View->GetGameViewportWidget())
                    FSlateApplication::Get().SetUserFocus(0,View->GetGameViewportWidget(),EFocusCause::SetDirectly);
                return TestRecorder->TestRequest(TEXT("f9"));
            }
            if(Op==TEXT("recorder_test") && FApp::IsUnattended() && FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost"))) return TestRecorder ? TestRecorder->TestRequest(Field(Q,TEXT("command"))) : Status(TEXT("unavailable"));
#endif
            // A picture's receipt is kept here and not with the plans.
            if(Op==TEXT("collect"))
                if(const auto* Record=Receipts.Find(Field(Q,TEXT("id")).ToLower());
                    Record && Field(Record->Submission,TEXT("op"))==TEXT("shot")) return Record->Result;
            const bool CanDrive=bDrive && !PrivateField(World.Get());
            auto ReplyData=Op==TEXT("adapters") ? Status(TEXT("ok")) : Peers.Request(Q,CanDrive,SetupEnabled());
            if(Op==TEXT("describe") || Op==TEXT("adapters"))
            {
                DescribeGrants(ReplyData);
                ReplyData->SetBoolField(TEXT("recorder"),Consumer!=&Empty);
                ReplyData->SetNumberField(TEXT("protocol"),Protocol);
                ReplyData->SetStringField(TEXT("version"),PluginVersion());
                FLiveAdapters::DescribePeers(ReplyData,Adapters.Errors);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
                ReplyData->SetObjectField(TEXT("fixtures"),PawnWirePeerFixtures(CanActivateFixture()));
#endif
            }
            bool Wait=false;
            PeerCollect=Op==TEXT("collect") && Field(ReplyData,TEXT("status"))==TEXT("running") &&
                Q->TryGetBoolField(TEXT("block"),Wait) && Wait;
            return ReplyData;
        }
        if (Op==TEXT("adapters")) { auto R=Status(TEXT("ok")); Adapters.Describe(R,Catalog,true); return R; }
        if (Op==TEXT("adapter") && Field(Q,TEXT("mode"))==TEXT("read"))
        {
            const double Start=FPlatformTime::Seconds();
            auto R=Adapters.Read(Q,[this](UWorld* W,const FSubject& Ref){return Reads.Subject(W,Ref);});
            R->SetNumberField(TEXT("probe_ms"),(FPlatformTime::Seconds()-Start)*1000);
            return R;
        }
        if (Op==TEXT("series_page")) return SeriesPage(Q);
        if (Op==TEXT("motion_show")) return Motion.Page(Q);
        if (Op==TEXT("shot") && PrivateField(World.Get())) return Status(TEXT("private_input"));
        if (Op==TEXT("shot")) return Problem.IsEmpty() ? Shot(Q,Viewport.Get(),World.Get()) : Status(Problem);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (Op == TEXT("exit_test_host") && FParse::Param(FCommandLine::Get(), TEXT("PawnWireTestHost")) && !GIsEditor)
        {
            FPlatformMisc::RequestExit(false);
            return Status(TEXT("closing"));
        }
#endif
        if (Op == TEXT("teleport")) return Teleport(Q);
        if (Op == TEXT("describe") || Op == TEXT("read")) return Inspect(Q, Op == TEXT("describe"));
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (Op == TEXT("recorder_test") && FApp::IsUnattended() && FParse::Param(FCommandLine::Get(), TEXT("PawnWireTestHost"))) return TestRecorder ? TestRecorder->TestRequest(Field(Q,TEXT("command"))) : Status(TEXT("unavailable"));
        if (Op == TEXT("fixture") && !Q->HasField(TEXT("target")) && World.IsValid())
        {
            if (Field(Q,TEXT("command"))==TEXT("action_revoke") && LabEnabled() && bSetup &&
                FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
                return Status(PawnWireRevokeOnDestroy(World.Get(),FSimpleDelegate::CreateLambda([this]
                    { if (LabEnabled()) ToggleLab(); })) ? TEXT("ok") : TEXT("denied"));
            return Status(PawnWireFixture(World.Get(), Field(Q, TEXT("command"))));
        }
#endif
        if (Op != TEXT("submit") && Op != TEXT("collect") && Op != TEXT("control")) return Status(TEXT("unknown_op"));
        const FString Id = Field(Q, TEXT("id")).ToLower();
        FGuid Guid;
        if (Id.Len() != 32 || !FGuid::ParseExact(Id, EGuidFormats::Digits, Guid)) return Status(TEXT("invalid_id"));
        if (Op == TEXT("control"))
        {
            if (Field(Q, TEXT("command")) != TEXT("cancel")) return Status(TEXT("unknown_control"));
            if (Batch.Result && Id==Batch.Id) EndBatch(TEXT("cancelled"));
            else if (Run.Active && Id == Run.Id) Finish(TEXT("cancelled"));
        }
        if (auto* Record = Receipts.Find(Id))
        {
            Q->RemoveField(TEXT("ticket"));
            if (Op == TEXT("submit"))
            {
                const bool Same=(Record->Result->HasField(TEXT("lab_managed")) || Record->Result->HasField(TEXT("start_guard"))) ?
                    FLabRun::SameSubmission(Q,Record->Submission) :
                    FJsonValue::CompareEqual(FJsonValueObject(Q),FJsonValueObject(Record->Submission));
                if (!Same) return Status(TEXT("id_conflict"));
            }
            if (Lab && Id==Batch.Id)
            {
                bool Block=false;
                if (Op==TEXT("collect") && Q->TryGetBoolField(TEXT("block"),Block) && Block) PendingCollect=true;
                auto Pending=Status(TEXT("running"));
                Pending->SetStringField(TEXT("id"),Id);
                return Pending;
            }
            if (Op==TEXT("collect") && Batch.Result && Id==Batch.Id)
            {
                bool Wait=false;
                if (Q->TryGetBoolField(TEXT("block"),Wait) && Wait) PendingCollect=true;
                if (Op==TEXT("collect") && Q->HasField(TEXT("row")))
            {
                double Index;
                const FValues* Rows;
                if (!Record->Result->TryGetArrayField(TEXT("rows"),Rows) ||
                    !Q->TryGetNumberField(TEXT("row"),Index) || !(Index>=0 && Index<Rows->Num()) ||
                    Index!=int32(Index)) return Status(TEXT("invalid_row"));
                return (*Rows)[int32(Index)]->AsObject();
            }
            return Record->Result;
            }
            if (Op==TEXT("collect") && Run.Active && Run.Id==Id && Run.Plan)
            {
                auto Pending=Status(TEXT("running"));
                Pending->SetStringField(TEXT("id"),Id);
                return Pending;
            }
            if (Op==TEXT("collect") && Q->HasField(TEXT("row")))
            {
                double Index;
                const FValues* Rows;
                if (!Record->Result->TryGetArrayField(TEXT("rows"),Rows) ||
                    !Q->TryGetNumberField(TEXT("row"),Index) || !(Index>=0 && Index<Rows->Num()) ||
                    Index!=int32(Index)) return Status(TEXT("invalid_row"));
                return (*Rows)[int32(Index)]->AsObject();
            }
            return Record->Result;
        }
        if (Retired.Contains(Id)) return Status(TEXT("expired_id"));
        if (Op != TEXT("submit")) return Status(TEXT("unknown_run"));
        if (Batch.Result || Run.Active) return Status(TEXT("busy"));
        if (Field(Q,TEXT("test"))==TEXT("batch"))
        {
            if (!Problem.IsEmpty()) return Status(Problem);
            const FValues* Program=nullptr;
            const bool Scan=Q->TryGetArrayField(TEXT("steps"),Program) && Program->Num()==1 &&
                (*Program)[0]->Type==EJson::Object && Field((*Program)[0]->AsObject(),TEXT("cmd"))==TEXT("motion") &&
                Field((*Program)[0]->AsObject(),TEXT("op"))==TEXT("scan");
            if (!bDrive && !Scan) return Status(TEXT("read_only"));
            if (Field(Q,TEXT("target"))!=Target) return Status(TEXT("stale_target"));
            if (!Batch.Begin(Q,Id,World->GetTimeSeconds())) return Status(TEXT("invalid_batch"));
            if (SuiteChild) Batch.Result->SetBoolField(TEXT("suite_case"),true);
            if (World->IsPaused() && !Batch.Resumes) { Batch={}; return PauseRefusal(PauseCode()); }
            if (Batch.HasControl() && !LabEnabled()) { Batch={}; return SetupDisabled(); }
            // Reject a conditional write before any adapter or branch runs.
            // Legacy setup and pause controls keep their own grammar.
            bool InBranch=false,ElseSeen=false,BadBranch=false,HasMutation=false;
            for (const auto& Item:Batch.Steps)
            {
                auto Step=Item->AsObject();
                const auto Verb=Field(Step,TEXT("cmd"));
                if (Verb==TEXT("if")) { BadBranch|=InBranch; InBranch=true; ElseSeen=false; }
                else if (Verb==TEXT("else")) { BadBranch|=!InBranch || ElseSeen; ElseSeen=true; }
                else if (Verb==TEXT("end")) { BadBranch|=!InBranch; InBranch=false; }
                else if (Verb==TEXT("setup") && (Field(Step,TEXT("operation"))==TEXT("set") ||
                         Field(Step,TEXT("operation"))==TEXT("invoke")))
                {
                    HasMutation=true;
                    BadBranch|=InBranch;
                }
            }
            if (HasMutation && (BadBranch || InBranch)) { Batch={}; return Status(TEXT("invalid_batch")); }
            TUniquePtr<FLabRun> Candidate;
            for (const auto& V:Batch.Steps)
            {
                auto S=V->AsObject();
                const bool Guard=Field(S,TEXT("cmd"))==TEXT("guard");
                if (!Guard && (Field(S,TEXT("cmd"))!=TEXT("setup") || Field(S,TEXT("operation"))!=TEXT("prepare"))) continue;
                if (!Guard && !LabEnabled()) { Batch={}; return SetupDisabled(); }
                if (Guard && (!GIsEditor || !GEditor || !InPlay || bModified || Unconfirmed))
                { Batch={}; return Status(TEXT("unclean_start")); }
                if (QuarantinedPlay.IsSet() && QuarantinedPlay.GetValue()==LastPlay)
                { Batch={}; return Status(TEXT("fresh_play_required")); }
                if (const auto* Why=ValueConflict(TEXT("prepare"),true,Guard)) { Batch={}; return Status(Why); }
                const FObject* Args=nullptr;
                if (!FLabRun::Program(Q,Batch.Steps,Guard) || Field(Q,TEXT("expected_world"))!=WorldId ||
                    !Q->HasTypedField<EJson::Number>(TEXT("adapter_revision")) || !S->TryGetObjectField(TEXT("args"),Args))
                { Batch={}; return Status(TEXT("invalid_prepare")); }
                Candidate=MakeUnique<FLabRun>();
                Candidate->Play=LastPlay;
                Candidate->Subject=Target;
                const FString Why=Guard ? Candidate->ParseStart(*Args,Batch.Steps,*World.Get(),WorldId,SuitePackage(World.Get())) :
                    Candidate->Parse(*Args,*World.Get(),WorldId);
                if (!Why.IsEmpty()) { Batch={}; return Status(Why); }
                Batch.Adapter=false;
            }
            ValuePins.Reset();
            ActionPins.Reset();
            Batch.OnClose=[this]{ CloseValues(); FinishHoldPlan(); AddForm(); };
            FocusForm();
            if (!ReadAllowedErrors(Q,Batch.Allow)) { Batch={}; return Status(TEXT("invalid_allow_errors")); }
            if (const FString Reason=PlanLacks(Q); !Reason.IsEmpty()) { Batch={}; return Status(Reason); }
            if (Batch.Adapter || Q->HasField(TEXT("adapter_revision")))
            {
                if (!Q->TryGetNumberField(TEXT("adapter_revision"),Batch.AdapterRevision) ||
                    Batch.AdapterRevision!=Adapters.Revision)
                { Batch={}; return Status(TEXT("adapter_changed")); }
                if (Batch.Adapter)
                {
                    Adapters.Arm(Batch.Steps);
                    Adapters.Sync(World.Get(),WorldId,Target,Sink(),true);
                }
            }
            FString Binding;
            TSet<FString> SavedPoses, BoundFacts, ShapeMarks;
            bool SavedView=false;
            bool PendingWatch=false, Sampling=false, SampledOnce=false;
            if(Batch.Setup && (Batch.Probe || !Batch.Watch.IsEmpty())) {Batch={};return Status(TEXT("setup_conflict"));}
            for (int32 Index=0; Index<Batch.Steps.Num(); ++Index)
            {
                const auto S=Batch.Steps[Index]->AsObject();
                if (Batch.Resumes)
                {
                    // Only earlier rows can supply a plan-local dependency. Check
                    // their existence now, then check live values at execution.
                    const FString Cmd=Field(S,TEXT("cmd"));
                    if (Cmd==TEXT("track")) ShapeMarks.Reset();
                    if (Cmd==TEXT("shape"))
                    {
                        // Measure reads the baseline before saving this row's mark.
                        // Watch identity, basis and sample counts still need live data.
                        const auto Compare=Field(S,TEXT("compare"));
                        if (!Compare.IsEmpty() && !ShapeMarks.Contains(Compare))
                        { Batch={}; return Status(TEXT("incompatible_baseline")); }
                        const auto Mark=Field(S,TEXT("mark"));
                        if (!Mark.IsEmpty()) ShapeMarks.Add(Mark);
                    }
                    if (Cmd==TEXT("stroke")) SavedView=true;
                    if (Cmd==TEXT("adapter") && Field(S,TEXT("mode"))==TEXT("read") &&
                        !S->HasField(TEXT("sample")) && S->HasField(TEXT("bind")))
                        BoundFacts.Add(Field(S,TEXT("bind")));
                    if (Cmd==TEXT("traverse") && Field(S,TEXT("view"))==TEXT("restore") &&
                        !S->HasField(TEXT("bookmark")) && !SavedView)
                    { Batch={}; return Status(TEXT("view_unavailable")); }
                }
                if (S->HasField(TEXT("state")))
                {
                    TSharedPtr<FStateCondition> Condition;
                    if (auto Refused=CompileCondition(S,Condition))
                    { Refused->SetNumberField(TEXT("step"),Index+1); Batch={}; return Refused; }
                    Batch.Conditions.Add(Index,Condition);
                }
                const FValues* List=nullptr;
                if (S->TryGetArrayField(TEXT("paths"),List))
                {
                    if (PrivateField(World.Get())) { Batch={}; return Status(TEXT("private_input")); }
                    auto& Compiled=Batch.Paths.Add(Index);
                    for (const auto& Item:*List)
                    {
                        const auto Help=MakeShared<FJsonObject>();
                        const FString Reason=Compiled.AddDefaulted_GetRef().Compile(Item->AsString(),Subjects(),Help);
                        if (Reason.IsEmpty()) continue;
                        auto Refused=Refusal(Reason,Help);
                        Refused->SetNumberField(TEXT("step"),Index+1);
                        Batch={};
                        return Refused;
                    }
                }
                if(Field(S,TEXT("cmd"))==TEXT("sample"))
                {
                    if(SampledOnce){Batch={};return Status(TEXT("invalid_series"));}
                    Sampling=SampledOnce=true;
                }
                if(Field(S,TEXT("cmd"))==TEXT("setup"))
                {
                    if (Candidate) continue;
                    auto Check=SetupStep(S,true);
                    if(Field(Check,TEXT("status"))!=TEXT("ok")) { Batch={}; return Check; }
                    const auto Operation=Field(S,TEXT("operation"));
                    if (Sampling || (!PauseControl(Operation) && (PendingWatch || !Binding.IsEmpty())))
                    { Batch={}; return Status(TEXT("setup_conflict")); }
                    if (Batch.Resumes)
                    {
                        const auto Name=Field(S,TEXT("name"));
                        // Match the shape history resets in SetupStep and RefreshAfterSetup.
                        if (!PauseControl(Operation) && Operation!=TEXT("inspect") && Operation!=TEXT("save"))
                            ShapeMarks.Reset();
                        if (Operation==TEXT("save")) SavedPoses.Add(Name);
                        if (Operation==TEXT("restore") && !SavedPoses.Contains(Name))
                        { Batch={}; return Status(TEXT("unknown_pose")); }
                        const auto Args=S->GetObjectField(TEXT("args"));
                        if (Operation==TEXT("place") && Args->HasField(TEXT("relative")) &&
                            !BoundFacts.Contains(Field(Args,TEXT("relative"))))
                        { Batch={}; return Status(TEXT("missing_anchor")); }
                    }
                }
                if(Field(S,TEXT("cmd"))==TEXT("finish_series"))
                {
                    if(!Sampling){Batch={};return Status(TEXT("missing_series"));}
                    Sampling=false;
                }
                if (Field(S,TEXT("cmd"))==TEXT("adapter") || S->HasField(TEXT("fact_condition")))
                {
                    auto Error=Adapters.Validate(S);
                    if (Error==TEXT("wrong_surface_kind")) { Batch={}; return ReportRouteError(Field(S,TEXT("name"))); }
                    if(S->HasField(TEXT("sample")))
                    {
                        if(SampledOnce || Field(S,TEXT("mode"))!=TEXT("read")) Error=TEXT("invalid_series");
                        Sampling=SampledOnce=true;
                    }
                    if(S->HasField(TEXT("expect")))
                    {
                        const FObject* Expected=nullptr;
                        double Seconds;
                        if(Field(S,TEXT("mode"))!=TEXT("read") || !S->TryGetObjectField(TEXT("expect"),Expected)
                            || !Expected || !S->TryGetNumberField(TEXT("within"),Seconds) || !(Seconds>=0 && Seconds<=10)
                            || !Adapters.CheckFields(Field(S,TEXT("name")),*Expected).IsEmpty())
                            Error=TEXT("invalid_predicate");
                    }
                    if (!Error.IsEmpty()) { Batch={}; return Status(Error); }
                }
                if (Field(S,TEXT("cmd"))==TEXT("motion") && !FWireMotion::Valid(S,Binding,Catalog))
                { Batch={}; return Status(TEXT("invalid_motion")); }
                if (Field(S,TEXT("cmd"))==TEXT("track")) PendingWatch=true;
                if (Field(S,TEXT("cmd"))==TEXT("read") && S->HasField(TEXT("fields")))
                {
                    TArray<FString> Names;
                    Field(S,TEXT("fields")).ParseIntoArray(Names,TEXT(","),false);
                    if (Names.IsEmpty() || Names.Num()>16) { Batch={}; return Status(TEXT("invalid_fields")); }
                    const FSample Sample(Body.Get());
                    for (const auto& Name:Names)
                    {
                        if (Name!=TEXT("events") && Name!=TEXT("camera") && !Sample.Write(Status(TEXT("ok")),Name))
                        { Batch={}; return Status(TEXT("unknown_field")); }
                    }
                }
                if (Field(S,TEXT("cmd"))==TEXT("shot") &&
                    (!FLiveCapture::Available(Viewport.Get()) || FLiveCapture::Minimized(Viewport.Get())))
                {
                    Batch={};
                    return Status(!FLiveCapture::Permitted() ? TEXT("capture_disabled") :
                        FLiveCapture::Minimized(Viewport.Get()) ? TEXT("window_minimized") : TEXT("rendered_viewport_required"));
                }
                if (!S->HasField(TEXT("test"))) continue;
                auto Child=MakeShared<FJsonObject>();
                Child->Values=S->Values;
                Child->SetStringField(TEXT("target"),Target);
                if (!Batch.Watch.IsEmpty()) Child->SetStringField(TEXT("watch"),Batch.Watch);
                auto Check=Submit(Child,Id,true,true,PendingWatch,Batch.Conditions.FindRef(Index));
                if (Field(Check,TEXT("status"))!=TEXT("ok")) { Batch={}; return Check; }
            }
            if(Sampling){Batch={};return Status(TEXT("unclosed_series"));}
            Batch.InitialCursor=Player->bShowMouseCursor;
            if (Batch.Probe && Batch.InitialCursor) { Batch={}; return Status(TEXT("cursor_opened")); }
            if (Body.IsValid()) Batch.LastPosition=Body->GetActorLocation();
            if (PrivateField(World.Get()) && Batch.Probe) { Batch={}; return Status(TEXT("private_input")); }
            if (PrivateField(World.Get())) Batch.DeltaLimit=0;
            if (Batch.DeltaLimit && !Body.IsValid())
            {
                Batch.DeltaLimit=0;
                Batch.Result->SetStringField(TEXT("delta_unavailable"),TEXT("requires_pawn"));
            }
            if (Batch.DeltaLimit)
            {
                Batch.Previous.Sample(Body.Get(),Player.Get(),Viewport.Get());
                SampleFocus(Batch.Previous);
            }
            if (Q->HasField(TEXT("surface")))
            {
                if (!bDrive || PrivateField(World.Get())) { Batch={}; return Status(TEXT("surface_denied")); }
                UMeshComponent* Component=Pawn->GetMesh();
                const auto Handle=Field(Q,TEXT("surface"));
                if (Handle!=TEXT("player"))
                {
                    auto Selector=MakeShared<FJsonObject>();
                    Selector->SetStringField(TEXT("mesh"),Handle);
                    auto Selected=Reads.SelectMesh(Selector,Player.Get(),Component);
                    if (!Component) { Batch={}; return Selected; }
                }
                Batch.Surface=MakeUnique<FSurfaceRead>();
                auto Error=Batch.Surface->Arm(Component,Q);
                if (!Error.IsEmpty()) { Batch={}; return Status(Error); }
            }
            if (Q->HasField(TEXT("art")) || Q->HasField(TEXT("art_owner")) || Q->HasField(TEXT("art_fx")) ||
                Q->HasField(TEXT("pose")) || Q->HasField(TEXT("attachment")) || Q->HasField(TEXT("pose_space")))
            {
                bool Enabled=false;
                if (!Q->TryGetBoolField(TEXT("art"),Enabled) || !Enabled || !bDrive)
                { Batch={}; return Status(TEXT("invalid_art")); }
                if (PrivateField(World.Get())) { Batch={}; return Status(TEXT("private_input")); }
                AActor* Owner=Pawn.Get();
                const FString Filter=Field(Q,TEXT("art_fx"));
                if (Q->HasField(TEXT("art_fx")) && (Filter.IsEmpty() || Filter.Len()>128))
                { Batch={}; return Status(TEXT("invalid_art_filter")); }
                if (Q->HasField(TEXT("art_owner")))
                {
                    const FString Handle=Field(Q,TEXT("art_owner"));
                    Owner=Reads.Resolve(Handle);
                    if (!IsValid(Owner) || Owner->GetWorld()!=World.Get())
                    { Batch={}; return MissingInspectionActor(Handle); }
                }
                if (Q->HasField(TEXT("pose")) || Q->HasField(TEXT("attachment")) || Q->HasField(TEXT("pose_space")))
                {
                    Batch.Pose=MakeShared<FWirePose>();
                    auto Error=Batch.Pose->Arm(Pawn.Get(),Owner,Q);
                    if (!Error.IsEmpty()) { Batch={}; return Status(Error); }
                }
                Batch.Art.Reset(NewObject<UPawnWireArtListener>());
                const double Begin=FPlatformTime::Seconds();
                Batch.Art->Arm(Pawn.Get(),Owner,Filter);
                Batch.ArtArmMs=(FPlatformTime::Seconds()-Begin)*1000;
            }
            if (Batch.Resumes && !HoldIntact()) { Batch={}; return PauseRefusal(TEXT("manual_recovery")); }
            if (Batch.Holds && !Batch.Resumes) ArmHold();
            Batch.Diagnostics=MakeUnique<FRunDiagnostics>(TSet<TWeakObjectPtr<UWorld>>{World},&Errors,
                MoveTemp(Batch.Allow));
            Batch.Result->SetStringField(TEXT("world"),WorldId);
            Batch.Result->SetBoolField(TEXT("inherited_modified"),bModified);
            Batch.Result->SetBoolField(TEXT("after_input"),false);
            StampSetup(Batch.Result);
            if (Candidate)
            {
                Lab=MoveTemp(Candidate);
                Batch.Result->SetBoolField(Lab->GuardOnly ? TEXT("start_guard") : TEXT("lab_managed"),true);
                Batch.DeferClose=[this](const FString& Code,int32 Step){ StopLab(Code,Step); };
            }
            Remember(Q,Id,Batch.Result);
            return Batch.Result;
        }
        return Submit(Q, Id);
    }

    void Reply(const FObject& R)
    {
        const double Start=FPlatformTime::Seconds();
        FString Out;
        auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out);
        FJsonSerializer::Serialize(R.ToSharedRef(), Writer);
        if (R->HasField(TEXT("timing")))
        {
            Out.LeftChopInline(1);
            Out+=FString::Printf(TEXT(",\"serialize_ms\":%.4f}"),(FPlatformTime::Seconds()-Start)*1000);
        }
        if (Out.Len()>16384 && FTCHARToUTF8(*Out).Length()>65536)
        {
            const FValues* Rows;
            if (R->TryGetArrayField(TEXT("rows"),Rows) && R->HasField(TEXT("id")))
            {
                auto Header=MakeShared<FJsonObject>();
                Header->Values=R->Values;
                Header->RemoveField(TEXT("rows"));
                Header->SetNumberField(TEXT("row_count"),Rows->Num());
                return Reply(Header);
            }
            Out=TEXT("{\"status\":\"receipt_too_large\"}");
        }
        Pipe->Reply(Out);
    }

    bool Poll(float)
    {
        const double PollStart=FPlatformTime::Seconds();
        CheckPendingPlay();
        PumpLab();
        if (!Live && Run.Active && Run.Inputs && !Run.Inputs->StopReason.IsEmpty())
        {
            if (Run.Inputs->ReleaseRoute() && FPlatformTime::Seconds()<Run.Deadline) return true;
            Finish(TEXT("world_ended"));
            if (Batch.Child) EndBatch(Run.Inputs->StopReason);
        }
        if (Live || Sink().Enabled()) Refresh();
        else if(World.IsValid() || NetworkPlay)
        {
            NetworkPlay=false;
            Peers.Nodes.Reset();
            Peers.Seats.Reset();
            Peers.Serial=0;
            DetachViewport();
            Adapters.Reset();
            Viewport.Reset();
            World.Reset();
            Sink().Leave();
        }
        ObserveHold();
        MeasurePeers(PollStart);
        if (!Live) return true;
        const double Now = FPlatformTime::Seconds();
        if (Run.Active && Expired())
        {
            // If the player never processed the pending scalar, a second
            // sample would accumulate. End with explicitly unconfirmed cleanup.
            if (Run.Inputs && Run.Inputs->AwaitingEvaluation()) Run.Inputs->Draining=true;
            Finish(TimeoutCode());
        }
        const bool WasConnected = Pipe->Connected();
        FString Message;
        const bool Ready = Pipe->Poll(Message);
        if (SuiteClosing && !Pipe->Connected())
        {
            if (SuiteIdle()) FPlatformMisc::RequestExit(false);
            return true;
        }
        if (Ready || !WasConnected) IdleUntil = Now + 8;
        if (!Pipe->Connected() || (Ready && (PendingCollect || PeerCollect || AwaitingCapture || Menu.IsSet())))
        {
            AwaitingCapture=false;
            PeerCollect=false;
            if (Ready) Pipe->Disconnect(); // no pipelining on a blocked foreground pipe
            PendingCollect=false;
            Menu.Reset();
            EndBatch(TEXT("disconnected"));
        }
        else if (Ready)
        {
            FObject Q;
            const bool Parsed=ReadJson(Message,Q);
            const bool Unique=Parsed && (Field(Q,TEXT("op"))!=TEXT("submit") || FInputSchedule::UniqueFields(Message));
            FObject R = Unique ? Request(Q) : Status(TEXT("bad_json"));
            if (!PendingCollect && !PeerCollect && !AwaitingCapture && !Menu) Reply(R);
        }
        if (Batch.Result)
        {
            IdleUntil=Now+8;
            const bool ReleaseFirst=Batch.Resumes && Batch.Rows.IsEmpty();
            AdvanceBatch(Now);
            // Schedule resumed input before the next world tick. Consume a terminal
            // hold in the poll that completed its predecessor, even on reads.
            if (ReleaseFirst && Batch.Result && Batch.Rows.Num()==1) AdvanceBatch(FPlatformTime::Seconds());
            if (Batch.Result && Batch.Holds && Batch.Rows.Num()+1==Batch.Steps.Num() && !Batch.Child)
                AdvanceBatch(FPlatformTime::Seconds());
            if (!Batch.Result && Motion.Active()) Motion.Stop();
        }
        PumpLab();
        if (PendingCollect && !Batch.Result)
        {
            PendingCollect=false;
            Reply(Receipts.FindChecked(Batch.Id).Result);
        }
        if(Peers.Active)
        {
            IdleUntil=Now+8;
            if(!Pipe->Connected()) Peers.Stop(TEXT("disconnected"));
            else if(Now*1000>=Peers.Deadline) Peers.Stop(TEXT("timeout"));
        }
        if(PeerCollect && !Peers.Active)
        {
            PeerCollect=false;
            Reply(Peers.Result);
        }
        if (AwaitingCapture) IdleUntil = Now + 8;
        if (Menu) { IdleUntil = Now + 8; FinishMenu(Now); }
        if (CaptureJob.IsValid() && CaptureJob.IsReady())
        {
            auto Result = CaptureJob.Get();
            CaptureJob = TFuture<FObject>();
            if (!CaptureId.IsEmpty())
            {
                Result->SetStringField(TEXT("id"),CaptureId);
                if (auto* Record = Receipts.Find(CaptureId)) Record->Result = Result;
                CaptureId.Reset();
            }
            if (AwaitingCapture) Reply(Result);
            AwaitingCapture = false;
        }
        if (Now >= IdleUntil) Pipe->Disconnect();
        if (!Pipe->Connected()) Finish(TEXT("disconnected"));
        return true;
    }
};

IMPLEMENT_MODULE(FPawnWireBridgeModule, PawnWireBridge)
