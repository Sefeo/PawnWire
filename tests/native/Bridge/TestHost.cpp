// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "TestHost.h"
#include "WireRetired.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Engine/Texture2D.h"
#include "TimerManager.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "HAL/PlatformProcess.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

#if WITH_DEV_AUTOMATION_TESTS
#include "Editor.h"
#include "LevelEditorSubsystem.h"
#include "Editor/UnrealEdEngine.h"
#include "Containers/Ticker.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "K2Node_CallFunction.h"
#include "K2Node_CustomEvent.h"
#include "EdGraphSchema_K2.h"
#include "Kismet/KismetSystemLibrary.h"
#include "UObject/StrongObjectPtr.h"
#include "UnrealEdGlobals.h"
#include "Widgets/Input/SButton.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "Framework/Application/SlateApplication.h"
#include "Widgets/SBoxPanel.h"
#include "Widgets/Layout/SBox.h"
#include "Engine/LocalPlayer.h"
#include "PawnWireAdapter.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/PlayerState.h"
#include "Engine/GameViewportClient.h"
#include "UnrealClient.h"
#include "PeerFixture.inl"
#include "Engine/Console.h"
#include "EnhancedInputSubsystems.h"
#include "EnhancedPlayerInput.h"
#include "InputMappingContext.h"
#include "GameFramework/WorldSettings.h"
#include "MappingTrial.inl"
#include "MatchFixture.inl"
#include "Engine/PackageMapClient.h"
#include "EngineUtils.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "Net/NetPushModelHelpers.h"
#include "Net/UnrealNetwork.h"
#include "PeerStateTypes.h"
#include "PeerStateFixture.inl"
#include "LevelEditor.h"
#include "Settings/LevelEditorPlaySettings.h"
#include "PlayInEditorDataTypes.h"
#include "Animation/AnimInstance.h"
#include "Animation/AnimMontage.h"
#include "GameFramework/Character.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SplineMeshComponent.h"
#include "Components/DynamicMeshComponent.h"
#include "DynamicMesh/DynamicMesh3.h"
#include "Engine/StaticMesh.h"
#include "WireFX.h"
#include "Misc/AutomationTest.h"
#include "Tests/AutomationCommon.h"
#include "Tests/AutomationEditorCommon.h"

#include "Engine/GameViewportClient.h"
#include "Engine/Console.h"
#include "Components/SphereComponent.h"
#include "TestAnchor.h"
#include "CoverageTypes.h"
#include "ErrorTypes.h"
#include "Async/Async.h"
#include "NativeGameplayTags.h"
#include "GameplayTagContainer.h"
#include "EngineUtils.h"
// Tags that tests/coverage_live.py reads. Only the first is put on an actor.
UE_DEFINE_GAMEPLAY_TAG_STATIC(PawnWireStunned,"PawnWireTest.Stunned");
UE_DEFINE_GAMEPLAY_TAG_STATIC(PawnWireRooted,"PawnWireTest.Rooted");
#include "Components/SphereComponent.h"
#include "GameFramework/FloatingPawnMovement.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "UObject/ConstructorHelpers.h"
#include "WireSetupValues.h"
#include "Traversal.h"
#include "CoverageFixture.inl"
#include "ErrorFixture.inl"
#include "CompareFixture.inl"
#include "MenuTypes.h"
#include "Blueprint/WidgetTree.h"
#include "Components/Border.h"
#include "Components/Button.h"
#include "Components/CheckBox.h"
#include "Components/ComboBoxString.h"
#include "Components/EditableTextBox.h"
#include "Components/HorizontalBox.h"
#include "Components/InputComponent.h"
#include "Components/ListView.h"
#include "Components/MultiLineEditableTextBox.h"
#include "Components/Overlay.h"
#include "Components/OverlaySlot.h"
#include "Components/HorizontalBoxSlot.h"
#include "Components/ScrollBox.h"
#include "Components/SizeBox.h"
#include "Components/Slider.h"
#include "Components/Spacer.h"
#include "Components/TextBlock.h"
#include "Components/VerticalBox.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/SecureHash.h"
#include "Widgets/SViewport.h"
#include "Widgets/SWindow.h"
#include "MenuFixture.inl"
#include "ToolsFixture.inl"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerInput.h"
#include "Components/InputComponent.h"
#include "GameFramework/Pawn.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "Kismet/GameplayStatics.h"
#include "EnhancedInputSubsystems.h"
#include "InputMappingContext.h"
#include "InputAction.h"
#include "Blueprint/BlueprintExceptionInfo.h"
#include "UObject/Stack.h"
#include "LabTrial.inl"
#include "LabMesh.inl"

namespace PawnWire { bool CheckWireEnvelope(); }

namespace
{
    TWeakObjectPtr<AActor> ActionProbe;
    TWeakObjectPtr<UK2Node_Event> ActionOverride;

    FString SpawnActionProbe(UWorld* W,APawn* Body)
    {
        auto* Base=FindObject<UClass>(nullptr,TEXT("/Script/WireCombat.LabActionProbe"));
        if (!Base) return TEXT("probe_not_staged");
        if (ActionProbe.IsValid() && ActionProbe->GetWorld()==W) ActionProbe->Destroy();
        auto* BP=ValueBlueprint(Base,TEXT("BP_ActionTwin"));
        auto* Function=FBlueprintEditorUtils::CreateNewGraph(BP,TEXT("PawnWireLab_Function"),
            UEdGraph::StaticClass(),UEdGraphSchema_K2::StaticClass());
        FBlueprintEditorUtils::AddFunctionGraph<UClass>(BP,Function,true,nullptr);
        TArray<UK2Node_FunctionEntry*> Entries;
        Function->GetNodesOfClass(Entries);
        if (Entries.Num()!=1) return TEXT("function_entry");
        FGraphNodeCreator<UK2Node_CallFunction> FunctionCall(*Function);
        auto* Counter=FunctionCall.CreateNode();
        Counter->SetFromFunction(Base->FindFunctionByName(TEXT("CountEvent")));
        FunctionCall.Finalize();
        Entries[0]->FindPinChecked(UEdGraphSchema_K2::PN_Then)->MakeLinkTo(Counter->GetExecPin());
        auto* Graph=FBlueprintEditorUtils::FindEventGraph(BP);
        if (!Graph) return TEXT("no_graph");
        // The compiler inherits access flags from the public project declaration.
        FGraphNodeCreator<UK2Node_Event> Event(*Graph);
        auto* Node=Event.CreateNode();
        Node->EventReference.SetExternalMember(TEXT("PawnWireLab_Event"),Base);
        Node->bOverrideFunction=true;
        Event.Finalize();
        auto WireCounter=[Graph,Base](UK2Node_Event* Source)
        {
            FGraphNodeCreator<UK2Node_CallFunction> Call(*Graph);
            auto* Count=Call.CreateNode();
            Count->SetFromFunction(Base->FindFunctionByName(TEXT("CountEvent")));
            Call.Finalize();
            Source->FindPinChecked(UEdGraphSchema_K2::PN_Then)->MakeLinkTo(Count->GetExecPin());
        };
        WireCounter(Node);
        // Keep the public node's default access. Change only the private twin before compilation.
        auto Custom=[Graph,&WireCounter](const TCHAR* Name,bool Private)
        {
            FGraphNodeCreator<UK2Node_CustomEvent> Create(*Graph);
            auto* Entry=Create.CreateNode();
            Entry->CustomFunctionName=Name;
            if (Private) Entry->FunctionFlags=(Entry->FunctionFlags & ~FUNC_AccessSpecifiers)|FUNC_Private;
            Create.Finalize();
            WireCounter(Entry);
            return Entry;
        };
        auto* Ordinary=Custom(TEXT("PawnWireLab_Ordinary"),false);
        auto* Restricted=Custom(TEXT("PawnWireLab_Restricted"),true);
        // Plant ineligible declarations only on this transient class.
        for (const TCHAR* Name:{TEXT("PawnWireLab_Latent"),TEXT("PawnWireLab_Editor"),
            TEXT("PawnWireLab_Delegate"),TEXT("PawnWireLab_Hidden")})
        {
            FGraphNodeCreator<UK2Node_CustomEvent> Bad(*Graph);
            Bad.CreateNode()->CustomFunctionName=Name;
            Bad.Finalize();
        }
        StateVariable(BP,TEXT("RpcRan"),UEdGraphSchema_K2::PC_Boolean,TEXT("false"),false);
        StateServerEvent(BP,TEXT("PawnWireLab_Server"),TEXT("RpcRan"));
        FKismetEditorUtilities::CompileBlueprint(BP);
        if (BP->Status==BS_Error || !BP->GeneratedClass) return TEXT("action_compile");
        ActionOverride=Node;
        auto Find=[BP](const TCHAR* Name){return BP->GeneratedClass->FindFunctionByName(Name);};
        for (auto* Entry:{Ordinary,Restricted})
        {
            const bool Private=Entry==Restricted;
            auto* Stub=Find(Private ? TEXT("PawnWireLab_Restricted") : TEXT("PawnWireLab_Ordinary"));
            if (!IsValid(Entry) || Entry->GetOuter()!=Graph || Entry->bOverrideFunction ||
                (Entry->FunctionFlags & FUNC_AccessSpecifiers)!=(Private ? FUNC_Private : FUNC_Public) ||
                !Stub || Stub->GetOuterUClass()!=BP->GeneratedClass || Stub->GetFName()!=Entry->CustomFunctionName ||
                Stub->GetSuperFunction() || Stub->Script.IsEmpty() || Stub->NumParms ||
                !Stub->HasAllFunctionFlags(FUNC_BlueprintCallable|FUNC_BlueprintEvent) ||
                Stub->HasAnyFunctionFlags(FUNC_Native|FUNC_NetFuncFlags|FUNC_AccessSpecifiers))
                return FString::Printf(TEXT("custom_event private=%d node=%x stub=%x"),Private,
                    IsValid(Entry)?uint32(Entry->FunctionFlags):0u,Stub?uint32(Stub->FunctionFlags):0u);
        }
        auto* Actual=Find(TEXT("PawnWireLab_Event"));
        if (!Actual || Actual->GetOuterUClass()!=BP->GeneratedClass || !Actual->HasAnyFunctionFlags(FUNC_Public) ||
            Actual->Script.IsEmpty() || Actual->HasAnyFunctionFlags(FUNC_Native) ||
            !Find(TEXT("PawnWireLab_Server")) || !Find(TEXT("PawnWireLab_Server"))->HasAnyFunctionFlags(FUNC_Net) ||
            !Find(TEXT("PawnWireLab_Latent")) || !Find(TEXT("PawnWireLab_Editor")) ||
            !Find(TEXT("PawnWireLab_Delegate")) || !Find(TEXT("PawnWireLab_Hidden"))) return TEXT("action_flags");
        for (const TCHAR* Name:{TEXT("PawnWireLab_Latent"),TEXT("PawnWireLab_Editor"),TEXT("PawnWireLab_Delegate"),
            TEXT("PawnWireLab_Hidden"),TEXT("PawnWireLab_Server")})
            Find(Name)->FunctionFlags|=FUNC_Public;
        Find(TEXT("PawnWireLab_Latent"))->SetMetaData(TEXT("Latent"),TEXT("true"));
        Find(TEXT("PawnWireLab_Editor"))->FunctionFlags|=FUNC_EditorOnly;
        Find(TEXT("PawnWireLab_Delegate"))->FunctionFlags|=FUNC_Delegate;
        Find(TEXT("PawnWireLab_Hidden"))->SetMetaData(TEXT("HidePin"),TEXT("Context"));
        BP->GetPackage()->SetDirtyFlag(false);
        FActorSpawnParameters Params;
        Params.ObjectFlags|=RF_Transient;
        ActionProbe=W->SpawnActor<AActor>(BP->GeneratedClass,Body->GetActorLocation()+FVector(120,0,0),
            FRotator::ZeroRotator,Params);
        return ActionProbe.IsValid() ? TEXT("ok") : TEXT("action_spawn_failed");
    }
}


namespace
{
    TOptional<FVector> NextPlayLocation;
    FRotator NextView;
    int32 Clicks=0;
    bool bFixtureActive = false;
    bool bDone = false;
    double BenchmarkDeadline = 0;
    TWeakObjectPtr<AActor> Projectile;
    PawnWire::FRegistrations HoldProbe;
    int32 Generation=0, Presses=0, Releases=0;
    bool ChangedDuringHold=false;
    FDelegateHandle HoldKey;
    TWeakObjectPtr<UGameViewportClient> HoldViewport;
    void RegisterHoldProbe()
    {
        HoldProbe.Reset();
        ++Generation;
        PawnWire::FCapability C;
        C.Name=TEXT("test.hold");
        C.Kind=TEXT("fact");
        C.Fields=TEXT("generation:number,presses:number,releases:number,changed:bool,down:bool");
        C.Query=[](UWorld& W,const PawnWire::FFields&){
            auto Row=MakeShared<FJsonObject>();
            Row->SetNumberField(TEXT("generation"),Generation);
            Row->SetNumberField(TEXT("presses"),Presses);
            Row->SetNumberField(TEXT("releases"),Releases);
            Row->SetBoolField(TEXT("changed"),ChangedDuringHold);
            auto* PC=W.GetFirstPlayerController();
            Row->SetBoolField(TEXT("down"),PC && PC->IsInputKeyDown(EKeys::Q));
            return Row;
        };
        HoldProbe.Add(MoveTemp(C));
    }
    // Two facts for tests.versions_live: what a catalog says about them, and what a refused one is told.
    PawnWire::FRegistrations FlagProbe;
    void RegisterFlagProbe(bool Faulty)
    {
        FlagProbe.Reset();
        for (const TCHAR* Name : {TEXT("test.flagged"), TEXT("test.refused")})
        {
            PawnWire::FCapability C;
            C.Name=Name;
            C.Kind=TEXT("fact");
            C.Fields=TEXT("n:number");
            C.bMultiplayer=C.bRecordLocal=C.Name==TEXT("test.flagged");
            C.Query=[](UWorld&,const PawnWire::FFields&){
                auto Row=MakeShared<FJsonObject>();
                Row->SetNumberField(TEXT("n"),1);
                return Row;
            };
            // The planted fault: one character more than a meaning may have.
            if (Faulty && C.Name==TEXT("test.refused")) C.Meaning=FString::ChrN(257,TEXT('x'));
            FlagProbe.Add(MoveTemp(C));
        }
    }
    // A fact which counts the first player's jumps, and a switch which breaks jumping, for tests.inputs_draft_live.
    PawnWire::FRegistrations JumpProbe;
    int32 Jumps=0, JumpCount=0, JumpMax=-1;
    FDelegateHandle JumpTick;
    void RemoveJumpProbe()
    {
        FWorldDelegates::OnWorldPostActorTick.Remove(JumpTick);
        JumpTick.Reset();
        JumpProbe.Reset();
    }
    bool JumpFixture(APlayerController* PC,const FString& Change)
    {
        if (Change==TEXT("off")) { RemoveJumpProbe(); return true; }
        auto* Pawn=PC ? Cast<ACharacter>(PC->GetPawn()) : nullptr;
        if (!Pawn) return false;
        if (Change==TEXT("break")) { JumpMax=Pawn->JumpMaxCount; Pawn->JumpMaxCount=0; return true; }
        if (Change==TEXT("mend"))
        {
            if (JumpMax<0) return false;
            Pawn->JumpMaxCount=JumpMax;
            JumpMax=-1;
            return true;
        }
        if (Change!=TEXT("count")) return false;
        RemoveJumpProbe();
        Jumps=JumpCount=0;
        JumpTick=FWorldDelegates::OnWorldPostActorTick.AddLambda(
            [Body=TWeakObjectPtr<ACharacter>(Pawn)](UWorld*,ELevelTick,float)
        {
            if (!Body.IsValid()) return;
            if (Body->JumpCurrentCount>JumpCount) ++Jumps;
            JumpCount=Body->JumpCurrentCount;
        });
        PawnWire::FCapability C;
        C.Name=TEXT("test.jumps");
        C.Kind=TEXT("fact");
        C.Meaning=TEXT("How often the first player's character has jumped");
        C.Fields=TEXT("jumps:number");
        C.bRecordLocal=true;
        C.Query=[](UWorld&,const PawnWire::FFields&){
            auto Row=MakeShared<FJsonObject>();
            Row->SetNumberField(TEXT("jumps"),Jumps);
            return Row;
        };
        JumpProbe.Add(MoveTemp(C));
        return true;
    }
    void RemoveHoldListener()
    {
        if(HoldViewport.IsValid()) HoldViewport->OnInputKey().Remove(HoldKey);
        HoldViewport.Reset();
    }

    // Step 0 bench fixture state (unattended test-host only; truth written outside agent paths).
    FString BenchMode, BenchVariant;
    TWeakObjectPtr<UFXSystemComponent> BenchFX;
    TWeakObjectPtr<UAnimMontage> BenchMontage;
    TWeakObjectPtr<APawnWireTestAnchor> BenchOwner;
    TWeakObjectPtr<USkeletalMeshComponent> BenchLeader;
    TWeakObjectPtr<UMaterialInstanceDynamic> BenchMID;
    TWeakObjectPtr<UMaterialInterface> BenchOrigMat0;
    TWeakObjectPtr<UTexture> BenchOrigTex;
    float BenchOrigRough = 0.f;
    FLinearColor BenchOrigTint = FLinearColor::White;
    bool bBenchSavedSurface = false;
    FTimerHandle BenchTimer1, BenchTimer2;
    TWeakObjectPtr<UInputComponent> BenchInput;
    TWeakObjectPtr<UTexture2D> BenchMap;
    TWeakObjectPtr<UMaterialInterface> BenchOther;
    bool bBenchBlind = false;
    TSharedPtr<SEditableTextBox> BenchText;
    FTimerHandle BenchTextTimer;

    FString BenchTruthPath()
    {
        FString Path;
        if (!FParse::Value(FCommandLine::Get(), TEXT("PawnWireTruthFile="), Path) || Path.IsEmpty())
            Path = FPaths::Combine(FPlatformProcess::UserTempDir(), TEXT("pw-bench-truth.jsonl"));
        return Path;
    }

    void AppendBenchTruth(UWorld* World, const TCHAR* Fixture, const FString& Variant,
                          const TCHAR* ExpectedCause, bool bRequiresVisual,
                          const TCHAR* Event, const FString& Detail = FString())
    {
        auto Row = MakeShared<FJsonObject>();
        Row->SetNumberField(TEXT("sim_s"), World ? World->GetTimeSeconds() : 0.0);
        Row->SetStringField(TEXT("fixture"), Fixture);
        Row->SetStringField(TEXT("variant"), Variant);
        Row->SetStringField(TEXT("expected_cause"), ExpectedCause);
        Row->SetBoolField(TEXT("requires_visual"), bRequiresVisual);
        Row->SetStringField(TEXT("event"), Event);
        if (!Detail.IsEmpty()) Row->SetStringField(TEXT("detail"), Detail);
        FString Line;
        auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Line);
        FJsonSerializer::Serialize(Row, Writer);
        Line.AppendChar(TEXT('\n'));
        const FString Path = BenchTruthPath();
        IFileManager::Get().MakeDirectory(*FPaths::GetPath(Path), true);
        FFileHelper::SaveStringToFile(Line, *Path, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM,
                                      &IFileManager::Get(), FILEWRITE_Append);
    }

    void ClearBenchTimers(UWorld* World)
    {
        if (!World) return;
        World->GetTimerManager().ClearTimer(BenchTimer1);
        World->GetTimerManager().ClearTimer(BenchTimer2);
    }

    // The bindings stay on the input component. Without a mode they do nothing.
    void RemoveBenchKey()
    {
        BenchMode.Reset();
        bBenchBlind = false;
    }

    // Stimuli for the private input rule: a focused text box, or an open console.
    void FocusBenchText(UGameViewportClient* View,bool Password=false)
    {
        if (!View || BenchText.IsValid()) return;
        BenchText=SNew(SEditableTextBox).IsPassword(Password);
        View->AddViewportWidgetContent(BenchText.ToSharedRef());
        FSlateApplication::Get().SetKeyboardFocus(BenchText,EFocusCause::SetDirectly);
    }

    void ClearBenchPrivate(UWorld* World)
    {
        if (World) World->GetTimerManager().ClearTimer(BenchTextTimer);
        auto* View=World ? World->GetGameViewport() : nullptr;
        if (View && View->ViewportConsole) View->ViewportConsole->FakeGotoState(TEXT("None"));
        if (!BenchText.IsValid()) return;
        if (View)
        {
            View->RemoveViewportWidgetContent(BenchText.ToSharedRef());
            if (View->GetGameViewportWidget())
                FSlateApplication::Get().SetUserFocus(0,View->GetGameViewportWidget(),EFocusCause::SetDirectly);
        }
        BenchText.Reset();
    }

    // Calls Niagara by name, so that this module does not need it.
    UFXSystemComponent* SpawnBenchFX(UWorld* World,USceneComponent* Parent,const FVector& At,bool Pooled)
    {
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraFunctionLibrary"));
        auto* System=LoadObject<UObject>(nullptr,TEXT("/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad.NS_JumpPad"));
        auto* Fn=Class ? Class->FindFunctionByName(Parent ? TEXT("SpawnSystemAttached") : TEXT("SpawnSystemAtLocation")) : nullptr;
        if (!Fn || !System) return nullptr;
        TArray<uint8,TAlignedHeapAllocator<16>> Data;
        Data.SetNumZeroed(Fn->ParmsSize);
        UFXSystemComponent* Result=nullptr;
        for (TFieldIterator<FProperty> It(Fn);It && It->HasAnyPropertyFlags(CPF_Parm);++It)
        {
            void* V=It->ContainerPtrToValuePtr<void>(Data.GetData());
            const FName Name=It->GetFName();
            if (Name==TEXT("WorldContextObject")) CastFieldChecked<FObjectPropertyBase>(*It)->SetObjectPropertyValue(V,World);
            else if (Name==TEXT("SystemTemplate")) CastFieldChecked<FObjectPropertyBase>(*It)->SetObjectPropertyValue(V,System);
            else if (Name==TEXT("AttachToComponent")) CastFieldChecked<FObjectPropertyBase>(*It)->SetObjectPropertyValue(V,Parent);
            else if (Name==TEXT("AttachPointName")) *static_cast<FName*>(V)=TEXT("hand_r");
            else if (Name==TEXT("Location")) *static_cast<FVector*>(V)=At;
            else if (Name==TEXT("Scale")) *static_cast<FVector*>(V)=FVector(.2);
            else if (Name==TEXT("bAutoActivate") || Name==TEXT("bAutoDestroy")) CastFieldChecked<FBoolProperty>(*It)->SetPropertyValue(V,true);
            else if (Name==TEXT("PoolingMethod")) *static_cast<uint8*>(V)=Pooled ? 1 : 0;    // AutoRelease
        }
        Class->GetDefaultObject()->ProcessEvent(Fn,Data.GetData());
        if (auto* Return=CastField<FObjectPropertyBase>(Fn->GetReturnProperty()))
            Result=Cast<UFXSystemComponent>(Return->GetObjectPropertyValue(Return->ContainerPtrToValuePtr<void>(Data.GetData())));
        return Result;
    }

    const TCHAR* ArtBenchCause(const FString& Variant)
    {
        if (Variant == TEXT("normal")) return TEXT("normal_cast_17ms");
        if (Variant == TEXT("delayed")) return TEXT("delayed_activation_183ms");
        if (Variant == TEXT("interrupted")) return TEXT("montage_interrupted_50ms_delayed_fx_183ms");
        if (Variant == TEXT("wrong_socket")) return TEXT("attachment_offset_27cm");
        if (Variant == TEXT("overlap_reuse")) return TEXT("pooled_reuse_double_activation");
        if (Variant == TEXT("no_change_control")) return TEXT("no_change");
        if (Variant == TEXT("visual_obscure")) return TEXT("visual_scale_2_obscures_pose");
        if (Variant == TEXT("hidden_fx")) return TEXT("effect_hidden");
        return nullptr;
    }

    const TCHAR* SurfaceBenchCause(const FString& Variant)
    {
        if (Variant == TEXT("unchanged")) return TEXT("no_change");
        if (Variant == TEXT("unrelated_field_only")) return TEXT("unrelated_actor_tag_only");
        if (Variant == TEXT("mid_edit")) return TEXT("same_mid_scalar_vector_edit");
        if (Variant == TEXT("texture_swap")) return TEXT("same_mid_texture_swap");
        if (Variant == TEXT("slot_swap")) return TEXT("slot_material_replaced");
        return nullptr;
    }

    void ResetBenchSurface(ACharacter* Pawn)
    {
        if (!Pawn || !Pawn->GetMesh()) return;
        Pawn->Tags.Remove(TEXT("SurfaceBenchDecoy"));
        if (bBenchSavedSurface && BenchMID.IsValid())
        {
            BenchMID->SetScalarParameterValue(TEXT("MetalPaintRoughness"), BenchOrigRough);
            BenchMID->SetVectorParameterValue(TEXT("Paint Tint"), BenchOrigTint);
            if (BenchOrigTex.IsValid()) BenchMID->SetTextureParameterValue(TEXT("Base Texture"), BenchOrigTex.Get());
            Pawn->GetMesh()->SetMaterial(0, BenchMID.Get());
        }
    }

    void ResetBenchArt(UWorld* World, ACharacter* Pawn)
    {
        ClearBenchTimers(World);
        if (BenchFX.IsValid())
        {
            BenchFX->Deactivate();
            BenchFX->SetVisibility(true);
            BenchFX->SetRelativeLocation(FVector::ZeroVector);
            BenchFX->SetRelativeScale3D(FVector(.2));
        }
        if (Pawn && Pawn->GetMesh() && BenchMontage.IsValid())
        {
            if (auto* Anim = Pawn->GetMesh()->GetAnimInstance())
                Anim->Montage_Stop(0.f, BenchMontage.Get());
        }
    }

    void BenchArtKey(UWorld* World, ACharacter* Pawn, const FKey& Key)
    {
        if (bBenchBlind && (Key==EKeys::One || Key==EKeys::Two || Key==EKeys::Three))
        {
            ResetBenchArt(World,Pawn);
            BenchVariant=Key==EKeys::One ? TEXT("interrupted") :
                Key==EKeys::Two ? TEXT("normal") : TEXT("visual_obscure");
            AppendBenchTruth(World, TEXT("art_bench"), BenchVariant, ArtBenchCause(BenchVariant),
                             BenchVariant==TEXT("visual_obscure"), TEXT("armed"));
            return;
        }
        if (Key==EKeys::G) { ResetBenchArt(World,Pawn); return; }
        if (Key!=EKeys::F || !BenchFX.IsValid() || !BenchMontage.IsValid() || !Pawn->GetMesh()) return;
        const FString V=BenchVariant;
        const TCHAR* C=ArtBenchCause(V);
        if (!C) return;
        const bool bNeedVis = V==TEXT("visual_obscure");
        ClearBenchTimers(World);
        if (V==TEXT("no_change_control"))
        {
            AppendBenchTruth(World, TEXT("art_bench"), V, C, bNeedVis, TEXT("triggered"), TEXT("no_action"));
            return;
        }
        auto* Anim=Pawn->GetMesh()->GetAnimInstance();
        if (!Anim) return;
        Anim->Montage_Play(BenchMontage.Get(), .5f);
        AppendBenchTruth(World, TEXT("art_bench"), V, C, bNeedVis, TEXT("montage_start"));
        const float Delay = (V==TEXT("delayed") || V==TEXT("interrupted")) ? 0.183f : 0.017f;
        const double Scale = V==TEXT("visual_obscure") ? 2.0 : 0.2;
        const FVector Offset = V==TEXT("wrong_socket") ? FVector(27.,0,0) : FVector::ZeroVector;
        if (V==TEXT("interrupted"))
        {
            World->GetTimerManager().SetTimer(BenchTimer2,FTimerDelegate::CreateWeakLambda(Pawn,[World,Pawn,V,C]()
            {
                if (Pawn->GetMesh() && BenchMontage.IsValid())
                    if (auto* A=Pawn->GetMesh()->GetAnimInstance())
                        A->Montage_Stop(0.f, BenchMontage.Get());
                AppendBenchTruth(World, TEXT("art_bench"), V, C, false, TEXT("montage_stop"));
            }), 0.050f, false);
        }
        World->GetTimerManager().SetTimer(BenchTimer1,FTimerDelegate::CreateWeakLambda(BenchFX.Get(),[World,V,C,bNeedVis,Scale,Offset]()
        {
            if (!BenchFX.IsValid()) return;
            BenchFX->SetRelativeLocation(Offset);
            BenchFX->SetRelativeScale3D(FVector(Scale));
            if (V==TEXT("hidden_fx")) BenchFX->SetVisibility(false);
            BenchFX->Activate(true);
            AppendBenchTruth(World, TEXT("art_bench"), V, C, bNeedVis,
                             V==TEXT("overlap_reuse") ? TEXT("fx_activate_1") : TEXT("fx_activate"),
                             FString::Printf(TEXT("scale=%.1f offset_x=%.0f"), Scale, Offset.X));
            if (V==TEXT("overlap_reuse"))
            {
                World->GetTimerManager().SetTimer(BenchTimer2,FTimerDelegate::CreateWeakLambda(BenchFX.Get(),[World,V,C]()
                {
                    if (!BenchFX.IsValid()) return;
                    BenchFX->Deactivate();
                    AppendBenchTruth(World, TEXT("art_bench"), V, C, false, TEXT("fx_deactivate"));
                    World->GetTimerManager().SetTimer(BenchTimer1,FTimerDelegate::CreateWeakLambda(BenchFX.Get(),[World,V,C]()
                    {
                        if (!BenchFX.IsValid()) return;
                        BenchFX->Activate(true);
                        AppendBenchTruth(World, TEXT("art_bench"), V, C, false, TEXT("fx_activate_2"));
                    }), 0.050f, false);
                }), 0.073f, false);
            }
        }), Delay, false);
    }

    void BenchSurfaceKey(UWorld* World, ACharacter* Pawn, const FKey& Key)
    {
        if (Key==EKeys::G) { ResetBenchSurface(Pawn); return; }
        auto* Mesh=Pawn->GetMesh();
        if (Key!=EKeys::F || !BenchMID.IsValid() || !IsValid(Mesh)) return;
        const FString V=BenchVariant;
        const TCHAR* C=SurfaceBenchCause(V);
        if (!C) return;
        if (V==TEXT("unrelated_field_only"))
        {
            Pawn->Tags.AddUnique(TEXT("SurfaceBenchDecoy"));
            AppendBenchTruth(World, TEXT("surface_bench"), V, C, false, TEXT("triggered"), TEXT("tag=SurfaceBenchDecoy"));
        }
        else if (V==TEXT("mid_edit"))
        {
            BenchMID->SetScalarParameterValue(TEXT("MetalPaintRoughness"), .123f);
            BenchMID->SetVectorParameterValue(TEXT("Paint Tint"), FLinearColor(.95f,.02f,.08f,1));
            AppendBenchTruth(World, TEXT("surface_bench"), V, C, false, TEXT("triggered"), TEXT("scalar+vector"));
        }
        else if (V==TEXT("texture_swap") && BenchMap.IsValid())
        {
            BenchMID->SetTextureParameterValue(TEXT("Base Texture"), BenchMap.Get());
            AppendBenchTruth(World, TEXT("surface_bench"), V, C, false, TEXT("triggered"), TEXT("T_Manny_01_D"));
        }
        else if (V==TEXT("slot_swap") && BenchOther.IsValid())
        {
            Mesh->SetMaterial(0, BenchOther.Get());
            AppendBenchTruth(World, TEXT("surface_bench"), V, C, false, TEXT("triggered"), BenchOther->GetName());
        }
        else
        {
            AppendBenchTruth(World, TEXT("surface_bench"), V, C, false, TEXT("triggered"), TEXT("no_action"));
        }
    }

    void BenchKey(const FKey& Key)
    {
        UWorld* World=bFixtureActive && GEditor ? GEditor->PlayWorld.Get() : nullptr;
        auto* PC=World ? World->GetFirstPlayerController() : nullptr;
        auto* Pawn=PC ? PC->GetCharacter() : nullptr;
        if (!Pawn) return;
        if (BenchMode==TEXT("art")) BenchArtKey(World,Pawn,Key);
        else if (BenchMode==TEXT("surface")) BenchSurfaceKey(World,Pawn,Key);
    }

    // Player input, not the viewport delegate, so that a key from any input route counts once.
    bool BindBenchKeys(APlayerController* PC)
    {
        if (!PC->InputComponent) return false;
        if (BenchInput.Get()==PC->InputComponent) return true;
        BenchInput=PC->InputComponent;
        for (const FKey& Key : {EKeys::F,EKeys::G,EKeys::One,EKeys::Two,EKeys::Three})
        {
            auto& B=PC->InputComponent->KeyBindings.Emplace_GetRef(FInputChord(Key),IE_Pressed);
            B.bConsumeInput=false;
            B.KeyDelegate.GetDelegateForManualSet().BindWeakLambda(PC,[Key]{ BenchKey(Key); });
        }
        return true;
    }

    // A level that binds keys itself and has no Enhanced Input, as an older project does. A Play restart undoes it.
    void UseDirectKeys(APlayerController* PC)
    {
        PC->PlayerInput=NewObject<UPlayerInput>(PC,UPlayerInput::StaticClass());
        auto* Input=NewObject<UInputComponent>(PC);
        Input->RegisterComponent();
        for (const bool Down : {true,false})
        {
            auto& B=Input->KeyBindings.Emplace_GetRef(FInputChord(EKeys::SpaceBar),Down ? IE_Pressed : IE_Released);
            B.KeyDelegate.GetDelegateForManualSet().BindWeakLambda(PC,[PC,Down]
            {
                if (auto* Character=PC->GetCharacter()) Down ? Character->Jump() : Character->StopJumping();
            });
        }
        Input->AxisKeyBindings.Emplace_GetRef(EKeys::MouseX).AxisDelegate.GetDelegateForManualSet().BindWeakLambda(PC,
            [PC](float Value){ PC->AddYawInput(Value); });
        PC->PushInputComponent(Input);
    }
}

TSharedPtr<FJsonObject> PawnWirePeerFixtures(bool Allowed)
{
    auto R=MakeShared<FJsonObject>();
    TArray<TSharedPtr<FJsonValue>> Names;
    if(bFixtureActive && GameTick.IsValid() && GEditor && GEditor->PlayWorld && !bDone)
    {
        if(Allowed)
        {
            Names.Add(MakeShared<FJsonValueString>(TEXT("duel")));
            Names.Add(MakeShared<FJsonValueString>(TEXT("race")));
        }
        R->SetStringField(TEXT("usage"),TEXT("pw.cmd fixture NAME --allow-setup"));
        R->SetStringField(TEXT("duel"),TEXT("Two stationary players. IA_Move 0,1 throws (X velocity >20), 0,-1 guards (X velocity < -20). Server resolves blocked if guard precedes throw, otherwise hit."));
        R->SetStringField(TEXT("race"),TEXT("Two stationary players. First server-observed absolute X velocity >20 claims the race."));
        if(Round)
        {
            R->SetStringField(TEXT("active"),RoundMode);
            R->SetObjectField(TEXT("witness"),Witness);
            R->SetNumberField(TEXT("attempt_id"),Round);
            R->SetBoolField(TEXT("decided"),Decided);
        }
    }
    if(!R->HasField(TEXT("active"))) R->SetField(TEXT("active"),MakeShared<FJsonValueNull>());
    R->SetArrayField(TEXT("available"),Names);
    R->SetBoolField(TEXT("requires_setup"),true);
    return R;
}

FString PawnWireBrokenBlueprint(bool Break)
{
    static TStrongObjectPtr<UBlueprint> Kept;
    static TWeakObjectPtr<UEdGraphNode> Bad;
    if (!Break)
    {
        if (!Kept.IsValid()) return TEXT("no_fixture");
        if (Bad.IsValid()) FBlueprintEditorUtils::RemoveNode(Kept.Get(),Bad.Get(),true);
        FKismetEditorUtilities::CompileBlueprint(Kept.Get());
        return Kept->Status==BS_Error ? TEXT("still_broken") : TEXT("ok");
    }
    UPackage* Package=CreatePackage(*(TEXT("/Temp/PawnWireBroken")+FGuid::NewGuid().ToString()));
    UBlueprint* Blueprint=FKismetEditorUtilities::CreateBlueprint(AActor::StaticClass(),Package,TEXT("PawnWireBroken"),
        BPTYPE_Normal,UBlueprint::StaticClass(),UBlueprintGeneratedClass::StaticClass());
    UEdGraph* Graph=Blueprint ? FBlueprintEditorUtils::FindEventGraph(Blueprint) : nullptr;
    if (!Graph) return TEXT("blueprint_failed");
    Kept.Reset(Blueprint);
    auto* Event=NewObject<UK2Node_CustomEvent>(Graph);
    Event->CustomFunctionName=TEXT("PawnWireBreak");
    Graph->AddNode(Event,false,false);
    Event->CreateNewGuid();
    Event->PostPlacedNewNode();
    Event->AllocateDefaultPins();
    // A call to a real function, pointed afterwards at one that does not exist.
    auto* Call=NewObject<UK2Node_CallFunction>(Graph);
    Call->SetFromFunction(UKismetSystemLibrary::StaticClass()->FindFunctionByName(TEXT("PrintString")));
    Graph->AddNode(Call,false,false);
    Call->CreateNewGuid();
    Call->PostPlacedNewNode();
    Call->AllocateDefaultPins();
    Event->FindPinChecked(UEdGraphSchema_K2::PN_Then)->MakeLinkTo(Call->GetExecPin());
    Call->FunctionReference.SetExternalMember(TEXT("PawnWireNoSuchFunction"),UKismetSystemLibrary::StaticClass());
    Bad=Call;
    FKismetEditorUtilities::CompileBlueprint(Blueprint);
    return Blueprint->Status==BS_Error ? TEXT("ok") : TEXT("not_broken");
}

// More requests than the list holds: the newest stay refused, only the oldest are forgotten, also in a second round.
static FString RetiredFixture()
{
    PawnWire::FRetired Ids;
    const int32 Limit=PawnWire::FRetired::Limit;
    for (int32 I=0; I<Limit; ++I) Ids.Add(FString::FromInt(I));
    Ids.Add(FString::FromInt(Limit-1));     // Known already, so it takes no place.
    if (!Ids.Contains(TEXT("0"))) return TEXT("forgot_too_early");
    for (int32 I=Limit; I<Limit*2+10; ++I)
    {
        Ids.Add(FString::FromInt(I));
        if (Ids.Contains(FString::FromInt(I-Limit))) return TEXT("kept_the_oldest");
        if (!Ids.Contains(FString::FromInt(I-Limit+1)) || !Ids.Contains(FString::FromInt(I))) return TEXT("forgot_a_newer_one");
    }
    return TEXT("ok");
}

// What tests.aim_live aims at: one cube with a name of its own, two that share one, a wall, ignored look input,
// and the numbers from which the test works out the angle for itself.
static FString AimFixture(UWorld* World,APlayerController* PC,const FString& Command)
{
    static TArray<TWeakObjectPtr<AActor>> Cubes;
    static TWeakObjectPtr<AActor> Target, Wall;
    static TWeakObjectPtr<UStaticMeshComponent> Part;
    static float PitchMax=89.9f;
    auto Spawn=[World](const TCHAR* Name,const FVector& At,const FRotator& Facing,const FVector& Scale)->AActor*
    {
        FActorSpawnParameters Params;
        Params.Name=Name;
        Params.NameMode=FActorSpawnParameters::ESpawnActorNameMode::Requested;
        auto* Actor=World->SpawnActor<AActor>(AActor::StaticClass(),FTransform::Identity,Params);
        if (!Actor) return nullptr;
        auto* Mesh=NewObject<UStaticMeshComponent>(Actor,Name);
        Actor->SetRootComponent(Mesh);
        Mesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
        Mesh->SetCollisionProfileName(TEXT("BlockAll"));
        Mesh->SetRelativeTransform(FTransform(Facing,At,Scale));
        Mesh->RegisterComponent();
        Cubes.Add(Actor);
        return Actor;
    };
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    const FVector Pawn=PC->GetPawn()->GetActorLocation();
    if (Command==TEXT("aim_fixture"))
    {
        for (const auto& Cube:Cubes) if (Cube.IsValid()) Cube->Destroy();
        Cubes.Reset();
        // Above head height, so the level's low geometry is not between the camera and a cube.
        auto Ahead=[&](double Yaw,double Aside){ return Pawn+FRotator(0,View.Yaw+Yaw,0).RotateVector(FVector(700,Aside,220)); };
        Target=Spawn(TEXT("WireAimTarget"),Ahead(70,0),FRotator::ZeroRotator,FVector(.6));
        Spawn(TEXT("WireAimTwinA"),Ahead(-70,-150),FRotator::ZeroRotator,FVector(.6));
        Spawn(TEXT("WireAimTwinB"),Ahead(-70,150),FRotator::ZeroRotator,FVector(.6));
        return Target.IsValid() ? TEXT("ok") : TEXT("spawn_failed");
    }
    if (!Target.IsValid()) return TEXT("no_aim_fixture");
    const FVector Point=Target->GetRootComponent()->GetComponentLocation();
    if (Command==TEXT("aim_measure"))
        return FString::Printf(TEXT("%.4f %.4f %.4f %.4f %.4f %.4f %.4f %.4f"),Eye.X,Eye.Y,Eye.Z,View.Pitch,View.Yaw,Point.X,Point.Y,Point.Z);
    if (Command==TEXT("aim_away")) PC->SetControlRotation(FRotator(0,(Point-Pawn).Rotation().Yaw+110,0));
    else if (Command==TEXT("aim_wall") || Command==TEXT("aim_foliage"))
    {
        // Where the camera looks now, most of the way to the target: behind the character, in front of the cube.
        Wall=Spawn(TEXT("WireAimWall"),FMath::Lerp(Eye,Point,.75),(Point-Eye).Rotation(),FVector(.2,3,3));
        // A visible obstruction like foliage that visibility traces pass through.
        if (Wall.IsValid() && Command==TEXT("aim_foliage")) Wall->SetActorEnableCollision(false);
        return Wall.IsValid() ? TEXT("ok") : TEXT("spawn_failed");
    }
    else if (Command==TEXT("aim_wall_off")) { if (Wall.IsValid()) Wall->Destroy(); }
    else if (Command==TEXT("aim_part"))
    {
        // The same wall as a second mesh of the target's own actor.
        Part=NewObject<UStaticMeshComponent>(Target.Get(),TEXT("WireAimPart"));
        Part->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
        Part->SetCollisionProfileName(TEXT("BlockAll"));
        Part->SetupAttachment(Target->GetRootComponent());
        Part->RegisterComponent();
        Part->SetWorldTransform(FTransform((Point-Eye).Rotation(),FMath::Lerp(Eye,Point,.75),FVector(.2,3,3)));
    }
    else if (Command==TEXT("aim_part_off")) { if (Part.IsValid()) Part->DestroyComponent(); }
    else if (Command==TEXT("aim_pitch_limit") && PC->PlayerCameraManager)
    {
        PitchMax=PC->PlayerCameraManager->ViewPitchMax;
        PC->PlayerCameraManager->ViewPitchMax=2;
    }
    else if (Command==TEXT("aim_pitch_free") && PC->PlayerCameraManager) PC->PlayerCameraManager->ViewPitchMax=PitchMax;
    else if (Command==TEXT("aim_ignore_look")) PC->SetIgnoreLookInput(true);
    else if (Command==TEXT("aim_look_again")) PC->ResetIgnoreLookInput();
    else return TEXT("unknown_fixture_command");
    return TEXT("ok");
}

// These fault injections are exclusive to the unattended automation fixture.
// An attended session asks for them with -PawnWireAttended, for the checks that need a person.
// Viewport input exercises the callback independently of the agent driver.
// A real menu revocation during ProcessEvent, scoped to this test actor.
bool PawnWireRevokeOnDestroy(UWorld* W,FSimpleDelegate Revoke)
{
    if (!bFixtureActive || !FApp::IsUnattended() || !FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) ||
        !ActionProbe.IsValid() || ActionProbe->GetWorld()!=W) return false;
    W->AddOnActorDestroyedHandler(FOnActorDestroyed::FDelegate::CreateLambda(
        [Weak=ActionProbe,Revoke](AActor* A)
        {
            if (Weak.Get(true)==A) Revoke.ExecuteIfBound();
        }));
    return true;
}

#include "PawnInputTrial.inl"

FString PawnWireFixture(UWorld* World, const FString& Command)
{
    const bool Attended=FParse::Param(FCommandLine::Get(), TEXT("PawnWireAttended"));
    if ((!bFixtureActive && !Attended) || !GEditor || World != GEditor->PlayWorld || (!FApp::IsUnattended() && !Attended) ||
        !FParse::Param(FCommandLine::Get(), TEXT("PawnWireTestHost"))) return TEXT("denied");
    auto* PC = World->GetFirstPlayerController();
    auto* View = World->GetGameViewport();
    if (Command == TEXT("done")) {bDone = true; Round=0; PeerErrors=0; RemoveErrorKey(); ClearBenchTimers(World); ClearBenchPrivate(World); RemoveBenchKey(); RemoveJumpProbe();}
    else if (Command==TEXT("compare_mappings")) return CheckResolvedMappings(PC) ? TEXT("ok") : TEXT("failed");
    else if (Command.StartsWith(TEXT("mapping_"))) return MappingTrial(PC,Command.Mid(8)) ? TEXT("ok") : TEXT("failed");
    else if (Command.StartsWith(TEXT("jumps_"))) return JumpFixture(PC,Command.Mid(6)) ? TEXT("ok") : TEXT("failed");
    else if (Command.StartsWith(TEXT("maxfps_")))
    {
        // Frame rate checks hold the editor to a rate, and then give back what it had.
        static TOptional<float> Before;
        auto* Variable=IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"));
        if (!Variable) return TEXT("failed");
        if (Command!=TEXT("maxfps_off"))
        {
            if (!Before) Before=Variable->GetFloat();
            Variable->Set(FCString::Atof(*Command.Mid(7)),ECVF_SetByConsole);
        }
        else if (Before)
        {
            Variable->Set(*Before,ECVF_SetByConsole);
            Before.Reset();
        }
    }
    else if (Command.StartsWith(TEXT("pawn_trial_")) && !Attended && PC && PC->GetPawn() && View && View->Viewport &&
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")) &&
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireBenchmark")))
        return PawnInputTrial(PC,View,Command.Mid(11));
    else if (Command==TEXT("private_off")) ClearBenchPrivate(World);
    else if (Command==TEXT("flag_probe") || Command==TEXT("flag_probe_faulty")) RegisterFlagProbe(Command==TEXT("flag_probe_faulty"));
    else if (Command==TEXT("flag_probe_off")) FlagProbe.Reset();
    else if (Command==TEXT("hold_probe_off")) HoldProbe.Reset();
    else if (Command==TEXT("hold_probe_on") && FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests"))) RegisterHoldProbe();
    else if (Command==TEXT("retired_ids")) return RetiredFixture();
    else if (Command==TEXT("direct_keys") && PC && PC->GetCharacter()) UseDirectKeys(PC);
    else if (Command.StartsWith(TEXT("value_")) && PC && PC->GetPawn() && !Attended &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireBenchmark")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        if (Command==TEXT("value_action_spawn")) return SpawnActionProbe(World,PC->GetPawn());
        if (Command==TEXT("value_action_block") || Command==TEXT("value_action_missing"))
        {
            if (!ActionProbe.IsValid() || ActionProbe->GetWorld()!=World || !ActionOverride.IsValid() ||
                ActionOverride->GetOutermost()!=ActionProbe->GetClass()->GetOutermost() ||
                !ActionOverride->GetOutermost()->HasAnyFlags(RF_Transient)) return TEXT("missing_override");
            if (Command==TEXT("value_action_missing"))
            {
                auto* Graph=ActionOverride->GetGraph();
                return Graph && Graph->Nodes.Remove(ActionOverride.Get())==1 ? TEXT("ok") : TEXT("missing_node");
            }
            // Plant a conflict with the inherited public stub only on the disposable override node.
            ActionOverride->FunctionFlags=(ActionOverride->FunctionFlags & ~FUNC_AccessSpecifiers)|FUNC_Protected;
            return TEXT("ok");
        }
        return ValueFixture(World,PC,Command.RightChop(6));
    }
    else if (Command.StartsWith(TEXT("coverage_"))) return CoverageFixture(World,PC,Command);
    else if (Command.StartsWith(TEXT("compare_"))) return CompareFixture(World,PC,Command);
    else if (Command.StartsWith(TEXT("menu_"))) return MenuFixture(World,PC,Command);
    else if (Command.StartsWith(TEXT("lab_mesh_")) && PC && PC->GetCharacter() && !Attended &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireBenchmark")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
        return LabMesh::Run(World,PC,Command.RightChop(9));
    else if (Command.StartsWith(TEXT("lab_trial_")) && bFixtureActive && FApp::IsUnattended() && !Attended &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireBenchmark")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
        return LabTrial::Trial.Run(World,Command.RightChop(10));
    else if (Command.StartsWith(TEXT("aim_")) && PC && PC->GetPawn()) return AimFixture(World,PC,Command);
    else if (Command.StartsWith(TEXT("error_")) && FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive"))) return ErrorFixture(World,Command);
    else if (Command.StartsWith(TEXT("private_")) && View &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        ClearBenchPrivate(World);
        if (Command==TEXT("private_text")) FocusBenchText(View);
        else if (Command==TEXT("private_password")) FocusBenchText(View,true);
        else if (Command==TEXT("private_text_delayed"))
            World->GetTimerManager().SetTimer(BenchTextTimer,FTimerDelegate::CreateWeakLambda(View,
                [View]() { FocusBenchText(View); }),0.15f,false);
        else if (Command==TEXT("private_console") && View->ViewportConsole)
            View->ViewportConsole->FakeGotoState(TEXT("Typing"));
        else return TEXT("unknown_private_input");
    }
    else if (Command==TEXT("art_bench_reset") && PC && PC->GetCharacter())
    {
        ResetBenchArt(World, PC->GetCharacter());
    }
    else if (Command==TEXT("surface_bench_reset") && PC && PC->GetCharacter())
    {
        ResetBenchSurface(PC->GetCharacter());
    }
    else if (Command==TEXT("art_bench_owner") && PC && PC->GetCharacter() &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Pawn=PC->GetCharacter();
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
        auto* System=LoadObject<UObject>(nullptr,TEXT("/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad.NS_JumpPad"));
        if (!Class || !System || !Pawn->GetMesh()) return TEXT("missing_asset");
        if (BenchOwner.IsValid()) BenchOwner->Destroy();
        BenchOwner=World->SpawnActor<APawnWireTestAnchor>(Pawn->GetActorLocation(),FRotator::ZeroRotator);
        if (!BenchOwner.IsValid()) return TEXT("no_anchor");
        auto* Remote=NewObject<UFXSystemComponent>(BenchOwner.Get(),Class,TEXT("CastBurst"),RF_Transient);
        Remote->SetAutoActivate(false);
        Remote->SetupAttachment(Pawn->GetMesh(),TEXT("hand_r"));
        struct { UObject* Asset; bool Reset; } Params{System,true};
        Remote->ProcessEvent(Remote->FindFunctionChecked(TEXT("SetAsset")),&Params);
        Remote->RegisterComponent();
    }
    else if (Command==TEXT("art_bench_destroy_owner_delayed"))
    {
        if (!BenchOwner.IsValid()) return TEXT("no_owner");
        World->GetTimerManager().SetTimer(BenchTimer2,FTimerDelegate::CreateWeakLambda(BenchOwner.Get(),[]()
        {
            if (BenchOwner.IsValid()) BenchOwner->Destroy();
            BenchOwner.Reset();
        }),0.15f,false);
    }
    else if (Command==TEXT("leader_pose_on") && PC && PC->GetCharacter() &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Mesh=PC->GetCharacter()->GetMesh();
        if (!Mesh || !Mesh->GetSkeletalMeshAsset()) return TEXT("missing_mesh");
        if (!BenchLeader.IsValid())
        {
            BenchLeader=NewObject<USkeletalMeshComponent>(PC->GetCharacter(),TEXT("BenchLeaderMesh"),RF_Transient);
            BenchLeader->SetSkeletalMeshAsset(Mesh->GetSkeletalMeshAsset());
            BenchLeader->SetupAttachment(PC->GetCharacter()->GetRootComponent());
            BenchLeader->SetVisibility(false);
            BenchLeader->RegisterComponent();
        }
        Mesh->SetLeaderPoseComponent(BenchLeader.Get());
    }
    else if (Command==TEXT("leader_pose_off") && PC && PC->GetCharacter())
    {
        if (auto* Mesh=PC->GetCharacter()->GetMesh()) Mesh->SetLeaderPoseComponent(nullptr);
    }
    else if ((Command.StartsWith(TEXT("art_bench:")) || Command==TEXT("art_bench_blind")) && PC && PC->GetCharacter() &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        const bool bBlind = Command==TEXT("art_bench_blind");
        const FString Variant = bBlind ? FString(TEXT("normal")) : Command.Mid(10);
        const TCHAR* Cause = ArtBenchCause(Variant);
        if (!Cause) return TEXT("unknown_variant");
        auto* Pawn=PC->GetCharacter();
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
        auto* System=LoadObject<UObject>(nullptr,TEXT("/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad.NS_JumpPad"));
        auto* Montage=LoadObject<UAnimMontage>(nullptr,TEXT("/Game/Characters/Mannequins/Anims/Pistol/MM_Pistol_Fire_Montage.MM_Pistol_Fire_Montage"));
        if (!Class || !System || !Montage || !Pawn->GetMesh()) return TEXT("missing_asset");
        BenchMontage=Montage;
        if (!BenchFX.IsValid())
        {
            BenchFX=Cast<UFXSystemComponent>(FindObject<UActorComponent>(Pawn,TEXT("CastBurst")));
            if (!BenchFX.IsValid())
            {
                auto* FX=NewObject<UFXSystemComponent>(Pawn,Class,TEXT("CastBurst"),RF_Transient);
                FX->SetAutoActivate(false);
                FX->SetupAttachment(Pawn->GetMesh(),TEXT("hand_r"));
                struct { UObject* Asset; bool Reset; } Params{System,true};
                FX->ProcessEvent(FX->FindFunctionChecked(TEXT("SetAsset")),&Params);
                FX->RegisterComponent();
                BenchFX=FX;
            }
        }
        if (!BindBenchKeys(PC)) return TEXT("no_input");
        ResetBenchArt(World, Pawn);
        RemoveBenchKey();
        BenchMode=TEXT("art");
        BenchVariant=Variant;
        bBenchBlind=bBlind;
        const bool bVis = Variant == TEXT("visual_obscure");
        AppendBenchTruth(World, TEXT("art_bench"), Variant, Cause, bVis, TEXT("armed"));
    }
    else if (Command.StartsWith(TEXT("surface_bench:")) && PC && PC->GetCharacter() &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        const FString Variant = Command.Mid(14);
        const TCHAR* Cause = SurfaceBenchCause(Variant);
        if (!Cause) return TEXT("unknown_variant");
        auto* Pawn=PC->GetCharacter();
        auto* Mesh=Pawn->GetMesh();
        auto* Map=LoadObject<UTexture2D>(nullptr,TEXT("/Game/Characters/Mannequins/Textures/Manny/T_Manny_01_D.T_Manny_01_D"));
        if (!Mesh || !Map || !Mesh->GetNumMaterials()) return TEXT("missing_asset");
        if (!bBenchSavedSurface)
        {
            BenchOrigMat0=Mesh->GetMaterial(0);
            BenchMID=Mesh->CreateDynamicMaterialInstance(0);
            if (!BenchMID.IsValid()) return TEXT("missing_material");
            BenchOrigRough=BenchMID->K2_GetScalarParameterValue(TEXT("MetalPaintRoughness"));
            BenchOrigTint=BenchMID->K2_GetVectorParameterValue(TEXT("Paint Tint"));
            BenchOrigTex=BenchMID->K2_GetTextureParameterValue(TEXT("Base Texture"));
            bBenchSavedSurface=true;
        }
        if (!BindBenchKeys(PC)) return TEXT("no_input");
        ResetBenchSurface(Pawn);
        RemoveBenchKey();
        BenchMode=TEXT("surface");
        BenchVariant=Variant;
        BenchMap=Map;
        BenchOther=Mesh->GetMaterial(1);
        AppendBenchTruth(World, TEXT("surface_bench"), Variant, Cause, false, TEXT("armed"));
    }
    else if (Command==TEXT("fx_crowd") && PC && PC->GetPawn() &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")))
    {
        // A large scene: 5,000 effects on other actors, and 200 that belong to the world like pooled ones.
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
        if (!Class) return TEXT("missing_class");
        AActor* Holder=nullptr;
        for (int32 I=0;I<5200;++I)
        {
            if (I<5000 && I%100==0) Holder=World->SpawnActor<APawnWireTestAnchor>(FVector(0,0,-5000),FRotator::ZeroRotator);
            auto* FX=NewObject<UFXSystemComponent>(I<5000 ? (UObject*)Holder : World,Class,NAME_None,RF_Transient);
            FX->SetAutoActivate(false);
            FX->RegisterComponentWithWorld(World);
        }
    }
    else if (Command==TEXT("art_spawn") && PC && PC->GetCharacter() && View &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Pawn=PC->GetCharacter();
        if (!Pawn->GetMesh()) return TEXT("missing_mesh");
        // Z: 27 cm from the hand, destroyed after 0.25 s. X: at a location 2 m away. C: the same from the pool. V: end them.
        View->OnInputKey().AddWeakLambda(Pawn,[Pawn,World,Live=MakeShared<TArray<TWeakObjectPtr<UFXSystemComponent>>>()]
            (const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed || !Pawn->GetMesh()) return;
            if (Args.Key==EKeys::V)
            {
                for (auto& FX:*Live) if (FX.IsValid()) FX->DeactivateImmediate();
                Live->Reset();
                return;
            }
            const bool Attached=Args.Key==EKeys::Z;
            if (!Attached && Args.Key!=EKeys::X && Args.Key!=EKeys::C) return;
            // On a timer, so that the game spawns it during its own tick.
            FTimerHandle Timer;
            World->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(Pawn,[Pawn,World,Attached,Pooled=Args.Key==EKeys::C,Live]()
            {
                auto* FX=SpawnBenchFX(World,Attached ? Pawn->GetMesh() : nullptr,
                    Attached ? FVector(27,0,0) : Pawn->GetActorLocation()+FVector(200,0,0),Pooled);
                AppendBenchTruth(World,TEXT("art_spawn"),Attached ? TEXT("attached") : Pooled ? TEXT("pooled") : TEXT("location"),
                    TEXT("spawned"),false,FX ? TEXT("spawn") : TEXT("spawn_failed"),
                    FX ? FX->GetName()+TEXT(" owner=")+GetNameSafe(FX->GetOwner()) : FString());
                if (!FX) return;
                if (!Attached) { Live->Add(FX); return; }
                FTimerHandle End;
                World->GetTimerManager().SetTimer(End,FTimerDelegate::CreateWeakLambda(FX,[FX,World]()
                {
                    AppendBenchTruth(World,TEXT("art_spawn"),TEXT("attached"),TEXT("spawned"),false,TEXT("destroy"),FX->GetName());
                    FX->DestroyComponent();
                }),.25f,false);
            }),.1f,false);
        });
    }
    else if (Command==TEXT("surface_test") && PC && PC->GetCharacter() && View &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Mesh=PC->GetCharacter()->GetMesh();
        auto* Map=LoadObject<UTexture2D>(nullptr,TEXT("/Game/Characters/Mannequins/Textures/Manny/T_Manny_01_D.T_Manny_01_D"));
        if (!Mesh || !Map || !Mesh->GetNumMaterials()) return TEXT("missing_asset");
        auto* MID=Mesh->CreateDynamicMaterialInstance(0);
        if (!MID) return TEXT("missing_material");
        auto* Alternative=Mesh->GetMaterial(1);
        View->OnInputKey().AddWeakLambda(MID,[MID,Mesh,Other=TWeakObjectPtr<UMaterialInterface>(Alternative),
            Texture=TWeakObjectPtr<UTexture2D>(Map)](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed || !IsValid(Mesh)) return;
            if (Args.Key==EKeys::J && Texture.IsValid())
            {
                MID->SetScalarParameterValue(TEXT("MetalPaintRoughness"),.123f);
                MID->SetVectorParameterValue(TEXT("Paint Tint"),FLinearColor(.95f,.02f,.08f,1));
                MID->SetTextureParameterValue(TEXT("Base Texture"),Texture.Get());
            }
            if (Args.Key==EKeys::K && Other.IsValid()) Mesh->SetMaterial(0,Other.Get());
            // Flashes that are over before the plan ends.
            auto* W=Mesh->GetWorld();
            FTimerHandle Timer;
            if (Args.Key==EKeys::L)
            {
                const FLinearColor Old=MID->K2_GetVectorParameterValue(TEXT("Paint Tint"));
                MID->SetVectorParameterValue(TEXT("Paint Tint"),FLinearColor(5,0,0,1));
                W->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(MID,[MID,Old]()
                    { MID->SetVectorParameterValue(TEXT("Paint Tint"),Old); }),.12f,false);
            }
            if (Args.Key==EKeys::M && Other.IsValid())
            {
                Mesh->SetMaterial(0,Other.Get());
                W->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(MID,[MID,Mesh]()
                    { if (IsValid(Mesh)) Mesh->SetMaterial(0,MID); }),.12f,false);
            }
        });
    }
    else if (Command==TEXT("goal_fx") && PC && PC->GetCharacter() && View && !Attended &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireBenchmark")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Pawn=PC->GetCharacter();
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
        auto* System=LoadObject<UObject>(nullptr,TEXT("/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad.NS_JumpPad"));
        if (!Class || !System || !FApp::CanEverRender()) return TEXT("no_rendered_effect");
        if (FindObject<UFXSystemComponent>(Pawn,TEXT("FirstGoalFX"))) return TEXT("already_bound");
        auto* FX=NewObject<UFXSystemComponent>(Pawn,Class,TEXT("FirstGoalFX"),RF_Transient);
        FX->SetAutoActivate(false);
        FX->SetupAttachment(Pawn->GetMesh());
        struct { UObject* Asset; bool Reset; } Params{System,true};
        FX->ProcessEvent(FX->FindFunctionChecked(TEXT("SetAsset")),&Params);
        FX->RegisterComponent();
        View->OnInputKey().AddWeakLambda(FX,[FX](const FInputKeyEventArgs& Args){
            if (Args.Event==IE_Pressed && Args.Key==EKeys::J) FX->Activate(true);
        });
    }
    else if (Command==TEXT("art_cast") && PC && PC->GetCharacter() && View &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        auto* Pawn=PC->GetCharacter();
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent"));
        auto* System=LoadObject<UObject>(nullptr,TEXT("/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad.NS_JumpPad"));
        auto* Montage=LoadObject<UAnimMontage>(nullptr,TEXT("/Game/Characters/Mannequins/Anims/Pistol/MM_Pistol_Fire_Montage.MM_Pistol_Fire_Montage"));
        if (!Class || !System || !Montage || !Pawn->GetMesh()) return TEXT("missing_asset");
        if (FindObject<UActorComponent>(Pawn,TEXT("CastBurst"))) return TEXT("already_bound");
        auto* FX=NewObject<UFXSystemComponent>(Pawn,Class,TEXT("CastBurst"),RF_Transient);
        FX->SetAutoActivate(false);
        FX->SetupAttachment(Pawn->GetMesh(),TEXT("hand_r"));
        struct { UObject* Asset; bool Reset; } Params{System,true};
        FX->ProcessEvent(FX->FindFunctionChecked(TEXT("SetAsset")),&Params);
        FX->RegisterComponent();
        auto* Anchor=World->SpawnActor<APawnWireTestAnchor>(Pawn->GetActorLocation(),FRotator::ZeroRotator);
        if (!Anchor) return TEXT("no_anchor");
        auto* Remote=NewObject<UFXSystemComponent>(Anchor,Class,TEXT("CastBurst"),RF_Transient);
        Remote->SetAutoActivate(false);
        Remote->SetupAttachment(Pawn->GetMesh(),TEXT("hand_r"));
        Remote->ProcessEvent(Remote->FindFunctionChecked(TEXT("SetAsset")),&Params);
        Remote->RegisterComponent();
        View->OnInputKey().AddWeakLambda(Remote,[Remote](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed) return;
            if (Args.Key==EKeys::U)
            {
                Remote->SetRelativeScale3D(FVector(.2));
                Remote->Activate(true);
            }
            if (Args.Key==EKeys::G) Remote->Deactivate();
        });
        View->OnInputKey().AddWeakLambda(FX,[FX,Pawn,Clip=TWeakObjectPtr<UAnimMontage>(Montage)](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed || !Clip.IsValid() || !Pawn->GetMesh()) return;
            auto* Anim=Pawn->GetMesh()->GetAnimInstance();
            if (!Anim) return;
            if (Args.Key==EKeys::J) Anim->Montage_Play(Clip.Get(),.5f);
            if (Args.Key==EKeys::K) Anim->Montage_Stop(0,Clip.Get());
            if (Args.Key==EKeys::T || Args.Key==EKeys::Y)
            {
                FX->SetRelativeLocation(FVector(Args.Key==EKeys::T ? 2. : 27.,0,0));
                FX->SetRelativeScale3D(FVector(.2));
                FX->Activate(true);
            }
            if (Args.Key==EKeys::L || Args.Key==EKeys::H)
            {
                FX->SetRelativeLocation(FVector::ZeroVector);
                FX->SetRelativeScale3D(FVector(Args.Key==EKeys::H ? 2. : .2));
                FX->Activate(true);
            }
            if (Args.Key==EKeys::G) { FX->Deactivate(); FX->SetRelativeLocation(FVector::ZeroVector); }
        });
    }
    else if(GameTick.IsValid() && Command==TEXT("errors")) PeerErrors=1;
    else if(GameTick.IsValid() && (Command==TEXT("duel") || Command==TEXT("race") ||
                                  Command==TEXT("reject") || Command==TEXT("omit")))
    {
        // A previous replicated score must never satisfy the next attempt.
        ++Round;
        RoundMode=Command;
        LocalScore.Reset();
        Witness=MakeShared<FJsonObject>();
        Witness->SetNumberField(TEXT("attempt_id"),Round);
        Race=Command==TEXT("race");
        Guard=Decided=false;
        Started.Reset();
        Applied.Reset();
    }
    else if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) && PC && PC->GetPawn() && View &&
            (Command==TEXT("script_error") || Command==TEXT("script_trace") || Command==TEXT("ensure_fault") ||
             Command==TEXT("replace") || Command==TEXT("remap")))
    {
        if(!FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) ||
           !FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")) ||
           !FParse::Param(FCommandLine::Get(),TEXT("NoCrashReports"))) return TEXT("denied");
        if(Command==TEXT("script_error") || Command==TEXT("script_trace"))
        {
            APawn* P=PC->GetPawn();
            auto* Fn=P->FindFunction(TEXT("ReceiveBeginPlay"));
            if(!Fn) return TEXT("no_script");
            FFrame Stack(P,Fn,nullptr);
            FBlueprintCoreDelegates::ThrowScriptException(P,Stack,FBlueprintExceptionInfo(
                Command==TEXT("script_trace") ? EBlueprintExceptionType::Tracepoint : EBlueprintExceptionType::NonFatalError,
                FText::FromString(TEXT("PawnWire expected script fault"))));
        }
        else if(Command==TEXT("ensure_fault"))
        {
            ensureAlwaysMsgf(false,TEXT("PawnWire expected ensure fault"));
        }
        else
        {
            RemoveHoldListener();
            Presses=Releases=0;
            ChangedDuringHold=false;
            HoldViewport=View;
            HoldKey=View->OnInputKey().AddWeakLambda(PC,[PC,Command](const FInputKeyEventArgs& Args){
                if(Args.Key!=EKeys::Q) return;
                if(Args.Event==IE_Released) ++Releases;
                if(Args.Event!=IE_Pressed || ++Presses!=1) return;
                PC->GetWorldTimerManager().SetTimerForNextTick(FTimerDelegate::CreateWeakLambda(PC,[PC,Command]{
                    if(Releases || !PC->IsInputKeyDown(EKeys::Q)) return;
                    ChangedDuringHold=true;
                    if(Command==TEXT("replace")) { RegisterHoldProbe(); return; }
                    auto* Input=ULocalPlayer::GetSubsystem<UEnhancedInputLocalPlayerSubsystem>(PC->GetLocalPlayer());
                    if(!Input) return;
                    auto* Context=NewObject<UInputMappingContext>(PC);
                    Context->MapKey(NewObject<UInputAction>(Context),EKeys::Q);
                    Input->AddMappingContext(Context,100);
                }));
            });
        }
    }
    else if ((Command==TEXT("face_away") || Command==TEXT("face_toward")) && PC && PC->GetPawn())
    {
        FVector Eye;
        FRotator Facing;
        PC->GetPlayerViewPoint(Eye,Facing);
        Facing.Pitch=Facing.Roll=0;
        if (Command==TEXT("face_away")) Facing.Yaw+=180;
        PC->GetPawn()->SetActorRotation(Facing);
    }
    else if (Command==TEXT("clear_motion"))
    {
        TArray<AActor*> Targets;
        UGameplayStatics::GetAllActorsOfClassWithTag(World,APawnWireTestAnchor::StaticClass(),TEXT("MotionFixture"),Targets);
        for (auto* A:Targets) A->Destroy();
    }
    else if (Command==TEXT("motion_fixture") && PC && PC->GetPawn() && View)
    {
        FVector Eye;
        FRotator ViewRotation;
        PC->GetPlayerViewPoint(Eye,ViewRotation);
        auto* Anchor=World->SpawnActor<APawnWireTestAnchor>(Eye+ViewRotation.Vector()*700,FRotator::ZeroRotator);
        if (!Anchor) return TEXT("spawn_failed");
        auto* Child=NewObject<USceneComponent>(Anchor,TEXT("FlightPoint"));
        Child->SetupAttachment(Anchor->GetRootComponent());
        Child->RegisterComponent();
        Anchor->Tags.Add(TEXT("MotionFixture"));
        View->OnInputKey().AddWeakLambda(Anchor,[Anchor,Child,World](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed) return;
            if (Args.Key==EKeys::V || Args.Key==EKeys::N)
            {
                const bool Incoming=Args.Key==EKeys::N;
                auto* Local=World->GetFirstPlayerController();
                FVector StartEye;
                FRotator StartView;
                Local->GetPlayerViewPoint(StartEye,StartView);
                FVector Direction=Incoming ? (Local->GetPawn()->GetActorLocation()-Child->GetComponentLocation()).GetSafeNormal() :
                    StartView.RotateVector(FVector::RightVector);
                const FVector Velocity=Direction*(Incoming ? 700. : 300.);
                FTimerHandle Timer;
                const FVector Origin=Child->GetComponentLocation();
                World->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(Anchor,[Child,World,Origin,Velocity,Start=-1.]() mutable {
                    if (Start<0) Start=World->GetTimeSeconds();
                    Child->SetWorldLocation(Origin+Velocity*(World->GetTimeSeconds()-Start));
                }),.01f,true);
            }
            if (Args.Key==EKeys::B)
            {
                double Start=-1;
                FTimerHandle Timer;
                World->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(Anchor,[Child,World,Start]() mutable {
                    if (Start<0) Start=World->GetTimeSeconds();
                    const double Dt=World->GetTimeSeconds()-Start;
                    Child->SetRelativeLocation(FVector(0,120.*FMath::Sin(Dt*3),0));
                }),.01f,true);
            }
            if (Args.Key==EKeys::J)
            {
                double Start=-1;
                FTimerHandle Timer;
                World->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(Anchor,[Child,World,Start,Anchor]() mutable {
                    if (Start<0) Start=World->GetTimeSeconds();
                    const double Dt=World->GetTimeSeconds()-Start;
                    Child->SetRelativeLocation(FVector(0,FMath::Min(3000.,Dt*20000),0));
                    if (Dt>.16) Anchor->Destroy();
                }),.01f,true);
            }
            if (Args.Key==EKeys::K)
            {
                auto* Flash=World->SpawnActor<APawnWireTestAnchor>(Anchor->GetActorLocation(),FRotator::ZeroRotator);
                if (Flash) Flash->Destroy();
            }
        });
    }
    else if (Command==TEXT("probe_fixture") && PC && PC->GetPawn() && View)
    {
        // Only in this unattended PIE world. A held input must be released on a reset.
        View->OnInputKey().AddWeakLambda(PC,[PC](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed || !PC->GetPawn()) return;
            if (Args.Key==EKeys::J) PC->GetPawn()->AddActorWorldOffset(FVector(0,0,650),false);
            if (Args.Key==EKeys::K) PC->bShowMouseCursor=true;
            if (Args.Key==EKeys::H && PC->GetCharacter()) PC->GetCharacter()->GetMesh()->SetVisibility(false);
            if (Args.Key==EKeys::G && PC->GetCharacter()) PC->GetCharacter()->GetMesh()->SetVisibility(true);
        });
    }
    else if (Command==TEXT("discovery_fixture") && PC && View)
    {
        FVector Eye;
        FRotator Rotation;
        PC->GetPlayerViewPoint(Eye,Rotation);
        auto* Actor=World->SpawnActor<AActor>();
        auto* Cube=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
        for (int32 I=0; I<32; ++I)
        {
            auto* M=NewObject<UStaticMeshComponent>(Actor,*FString::Printf(TEXT("WireReveal%d"),I));
            M->SetStaticMesh(Cube);
            M->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            M->SetWorldLocation(Eye+Rotation.RotateVector(FVector(850,I*150,0)));
            M->SetVisibility(false);
            M->RegisterComponent();
            View->OnInputKey().AddWeakLambda(M,[M](const FInputKeyEventArgs& Args)
            {
                if (Args.Event==IE_Pressed && Args.Key==EKeys::G) M->SetVisibility(true);
            });
        }
    }
    else if (Command==TEXT("dense_geometry") && PC && View)
    {
        FVector Eye;
        FRotator Rotation;
        PC->GetPlayerViewPoint(Eye,Rotation);
        auto* Actor=World->SpawnActor<AActor>();
        for (int32 I=0; I<100; ++I)
        {
            auto* Part=NewObject<UDynamicMeshComponent>(Actor,*FString::Printf(TEXT("DensePanel%d"),I));
            auto SetTriangle=[Part](double Offset)
            {
                UE::Geometry::FDynamicMesh3 Triangle;
                Triangle.AppendVertex(FVector(0,-20,0));
                Triangle.AppendVertex(FVector(0,20,0));
                Triangle.AppendVertex(FVector(0,Offset,40));
                Triangle.AppendTriangle(0,1,2);
                Part->SetMesh(MoveTemp(Triangle));
            };
            Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            SetTriangle(0);
            Part->SetWorldLocation(Eye+Rotation.RotateVector(FVector(700,(I%10)*50,(I/10)*50)));
            Part->RegisterComponent();
            if (I==99) View->OnInputKey().AddWeakLambda(Part,[SetTriangle](const FInputKeyEventArgs& Args)
            {
                if (Args.Event==IE_Pressed && Args.Key==EKeys::G) SetTriangle(10);
            });
        }
    }
    else if (Command==TEXT("geometry_fixture") && PC)
    {
        FVector Eye;
        FRotator Rotation;
        PC->GetPlayerViewPoint(Eye,Rotation);
        auto* Actor=World->SpawnActor<AActor>();
        auto* Instances=NewObject<UInstancedStaticMeshComponent>(Actor,TEXT("WireInstances"));
        auto* Spline=NewObject<USplineMeshComponent>(Actor,TEXT("WireSpline"));
        auto* Dynamic=NewObject<UDynamicMeshComponent>(Actor,TEXT("WireDynamic"));
        auto* Cube=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
        Instances->SetStaticMesh(Cube);
        Instances->AddInstance(FTransform::Identity);
        Instances->AddInstance(FTransform(FVector(0,140,0)));
        Spline->SetStaticMesh(Cube);
        UE::Geometry::FDynamicMesh3 Triangle;
        Triangle.AppendVertex(FVector(0,-40,0));
        Triangle.AppendVertex(FVector(0,40,0));
        Triangle.AppendVertex(FVector(0,0,80));
        Triangle.AppendTriangle(0,1,2);
        Dynamic->SetMesh(MoveTemp(Triangle));
        UMeshComponent* Parts[]={Instances,Spline,Dynamic};
        for (auto* Part:Parts)
        {
            Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            Part->SetWorldLocation(Eye+Rotation.Vector()*850);
            Part->RegisterComponent();
        }
    }
    else if (Command==TEXT("gesture_fixture") && PC && View)
    {
        // Reversible viewport input for the unattended PIE test only.
        FVector Eye;
        FRotator Rotation;
        PC->GetPlayerViewPoint(Eye,Rotation);
        auto* Actor=World->SpawnActor<AActor>();
        auto* Panel=NewObject<UDynamicMeshComponent>(Actor,TEXT("WireGesturePanel"));
        Actor->SetRootComponent(Panel);
        Panel->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        struct FDragState
        {
            bool Held=false, Reverse=false;
            FTimerHandle Noise;
            double Offset=0;
            double X=0,Y=0,Anchor=0;
            FVector Shape=FVector::ZeroVector;
            TArray<FVector> Undo;
        };
        auto Drag=MakeShared<FDragState>();
        auto Update=[Panel,Drag](bool Hollow=false,bool Pointed=false)
        {
            UE::Geometry::FDynamicMesh3 Mesh;
            const auto S=Drag->Shape;
            const double W=FMath::Max(30.,100.+S.X);
            const double L=FMath::Max(5.,50.+S.Y), H=FMath::Max(5.,50.+S.Z);
            if (Hollow)
            {
                for (double Scale:{1.,.5})
                    for (FVector P:{FVector(0,-W,-L),FVector(0,W,-H),FVector(0,W,H),FVector(0,-W,L)})
                        Mesh.AppendVertex(P*Scale);
                for (int I=0; I<4; ++I)
                {
                    const int J=(I+1)%4;
                    Mesh.AppendTriangle(I,J,J+4);
                    Mesh.AppendTriangle(I,J+4,I+4);
                }
            }
            else
            {
                for (int I=0; I<=20; ++I)
                {
                    double V=FMath::Lerp(L,H,I/20.);
                    if (Pointed) V*=FMath::Min(1.,.02+.25*FMath::Min(I,20-I));
                    Mesh.AppendVertex(FVector(0,W*(I/10.-1),-V));
                    Mesh.AppendVertex(FVector(0,W*(I/10.-1),V+(I==10 ? Drag->Offset : 0)));
                    const int K=2*I;
                    if (!I) continue;
                    Mesh.AppendTriangle(K-2,K,K+1);
                    Mesh.AppendTriangle(K-2,K+1,K-1);
                }
            }
            Panel->SetMesh(MoveTemp(Mesh));
        };
        Update();
        Panel->RegisterComponent();
        Actor->SetActorLocationAndRotation(Eye+Rotation.Vector()*850,Rotation);
        View->OnInputAxis().AddWeakLambda(Panel,[Drag](FViewport*,int32,FKey Key,float Delta,float,int32,bool)
        {
            if (!Drag->Held) return;
            if (Key==EKeys::MouseX) Drag->X+=Delta;
            if (Key==EKeys::MouseY) Drag->Y+=Delta;
        });
        View->OnInputKey().AddWeakLambda(Panel,[Panel,PC,Drag,Update](const FInputKeyEventArgs& Args)
        {
            if (Args.Event==IE_Pressed)
            {
                if (Args.Key==EKeys::Z && !Drag->Undo.IsEmpty()) { Drag->Shape=Drag->Undo.Pop(); Update(); }
                if (Args.Key==EKeys::H) Update(true);
                if (Args.Key==EKeys::P) Update(false,true);
                if (Args.Key==EKeys::B) Update();
                if (Args.Key==EKeys::V)
                {
                    Panel->SetCollisionProfileName(TEXT("BlockAll"));
                    Panel->EnableComplexAsSimpleCollision();
                }
                if (Args.Key==EKeys::N)
                {
                    auto& Timers=Panel->GetWorld()->GetTimerManager();
                    if (Timers.IsTimerActive(Drag->Noise))
                    {
                        Timers.ClearTimer(Drag->Noise);
                        Drag->Offset=0;
                        Update();
                    }
                    else
                    {
                        Timers.SetTimer(Drag->Noise,FTimerDelegate::CreateWeakLambda(Panel,[Drag,Update]()
                        {
                            Drag->Offset=FMath::Fmod(Drag->Offset+.1,2.);
                            Update();
                        }),.05f,true);
                    }
                }
                if (Args.Key==EKeys::J) Drag->Reverse=!Drag->Reverse;
                if (Args.Key!=EKeys::LeftMouseButton) return;
                FVector Origin;
                FRotator Aim;
                PC->GetPlayerViewPoint(Origin,Aim);
                Drag->Anchor=Panel->GetComponentTransform().InverseTransformPosition(Origin+Aim.Vector()*850).Y;
                Drag->Held=true;
                Drag->X=Drag->Y=0;
            }
            if (Args.Key!=EKeys::LeftMouseButton || Args.Event!=IE_Released || !Drag->Held) return;
            Drag->Held=false;
            if (Drag->Reverse) Swap(Drag->X,Drag->Y);
            if (Drag->X==0 && Drag->Y==0) return;
            Drag->Undo.Add(Drag->Shape);
            Drag->Shape+=FVector(Drag->X,Drag->Anchor>35 ? 0 : Drag->Y,Drag->Anchor< -35 ? 0 : Drag->Y);
            Update();
        });
    }
    else if (Command == TEXT("buttons") && PC && View)
    {
        Clicks=0;
        PC->bShowMouseCursor=true;
        PC->SetInputMode(FInputModeUIOnly());
        View->AddViewportWidgetForPlayer(PC->GetLocalPlayer(),
            SNew(SBox).HAlign(HAlign_Center).VAlign(VAlign_Center)[
                SNew(SHorizontalBox)
                + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(FText::FromString(TEXT("First")))
                    .OnClicked_Lambda([]{ Clicks+=1; return FReply::Handled(); })]
                + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(FText::FromString(TEXT("Second")))
                    .OnClicked_Lambda([]{ Clicks+=10; return FReply::Handled(); })]
            ],100);
    }
    else if (Command==TEXT("clicked")) return FString::FromInt(Clicks);
    else if (Command == TEXT("alternate_start") && PC && PC->GetPawn())
    {
        // A temporary Play From Here start for the next world only.
        NextView = FRotator(0, PC->GetControlRotation().Yaw + 12, 0);
        NextPlayLocation = PC->GetPawn()->GetActorLocation() + NextView.RotateVector(FVector(0,120,20));
    }
    else if ((Command==TEXT("hide_player") || Command==TEXT("show_player")) && PC && PC->GetCharacter())
    {
        PC->GetCharacter()->GetMesh()->SetVisibility(Command==TEXT("show_player"));
    }
    else if (Command == TEXT("pause") || Command == TEXT("resume"))
    {
        if (!UGameplayStatics::SetGamePaused(World, Command == TEXT("pause"))) return TEXT("cannot_pause");
    }
    else if (Command == TEXT("montage") || Command == TEXT("interrupt"))
    {
        auto* Character = PC ? PC->GetCharacter() : nullptr;
        auto* Anim = Character && Character->GetMesh() ? Character->GetMesh()->GetAnimInstance() : nullptr;
        if (!Anim) return TEXT("no_anim");
        auto* M = LoadObject<UAnimMontage>(nullptr,TEXT("/Game/Characters/Mannequins/Anims/Pistol/MM_Pistol_Fire_Montage.MM_Pistol_Fire_Montage"));
        if (!M) return TEXT("no_montage");
        if (Command == TEXT("interrupt")) Anim->Montage_Stop(0,M);
        else if (!Anim->Montage_Play(M,.25f)) return TEXT("play_failed");
    }
    else if (Command == TEXT("fx") && PC && PC->GetPawn())
    {
        UClass* Class = FindObject<UClass>(nullptr, TEXT("/Script/Niagara.NiagaraComponent"));
        if (!Class) return TEXT("no_niagara");
        auto* FX = NewObject<UFXSystemComponent>(PC->GetPawn(),Class,TEXT("PawnWireTestFX"),RF_Transient);
        FX->SetAutoActivate(false);
        FX->SetupAttachment(PC->GetPawn()->GetRootComponent());
        FX->RegisterComponent();
    }
    else if (Command == TEXT("activate") && PC && PC->GetPawn())
    {
        auto* FX = FindObject<UFXSystemComponent>(PC->GetPawn(),TEXT("PawnWireTestFX"));
        if (!FX) return TEXT("no_fx");
        FX->OnComponentActivated.Broadcast(FX,true);
        FX->OnComponentDeactivated.Broadcast(FX);
    }
    else if (Command.StartsWith(TEXT("button_")) && View && View->Viewport)
    {
        if (!FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive"))) return TEXT("denied");
        FString Name=Command.Mid(7);
        const bool Press=Name.RemoveFromStart(TEXT("down_"));
        if (!Press && !Name.RemoveFromStart(TEXT("up_"))) return TEXT("bad_edge");
        const FKey Key{FName(*Name)};
        if (!Key.IsValid() || (!Key.IsMouseButton() && Name.Len()!=1 && !Key.IsGamepadKey() &&
            Key!=EKeys::One && Key!=EKeys::Two && Key!=EKeys::Three && Key!=EKeys::Four && Key!=EKeys::Zero))
            return TEXT("bad_button");
        View->InputKey(FInputKeyEventArgs(View->Viewport,IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(),
            Key,Press?IE_Pressed:IE_Released,Press?1.f:0.f,false,FPlatformTime::Cycles64()));
    }
    else if (Command == TEXT("probe") && PC && PC->GetPawn() && View)
    {
        const auto Device = IPlatformInputDeviceMapper::Get().GetDefaultInputDevice();
        if (View->ViewportConsole)
        {
            View->ViewportConsole->FakeGotoState(TEXT("Typing"));
            View->OnInputKey().Broadcast(FInputKeyEventArgs(View->Viewport,Device,EKeys::X,IE_Pressed,1.f,false,FPlatformTime::Cycles64()));
            View->ViewportConsole->FakeGotoState(NAME_None);
        }
        for (FKey Key : {EKeys::Zero,EKeys::F,EKeys::LeftMouseButton,EKeys::RightMouseButton})
            for (auto Type : {IE_Pressed,IE_Released})
                View->OnInputKey().Broadcast(FInputKeyEventArgs(View->Viewport,Device,Key,Type,1.f,false,FPlatformTime::Cycles64()));
        View->OnInputAxis().Broadcast(View->Viewport,0,EKeys::MouseX,3.f,.016f,1,false);
        FVector Eye;
        FRotator Facing;
        PC->GetPlayerViewPoint(Eye,Facing);
        auto* Distant = World->SpawnActor<APawnWireTestAnchor>(Eye+Facing.Vector()*3400,Facing);
        if (!Distant) return TEXT("missing_anchor");
        Distant->SetLifeSpan(1.5f);
        // A child moving under a stationary owner, without any live motion plan.
        auto* Moving=NewObject<UStaticMeshComponent>(Distant,TEXT("RecordedMover"));
        Moving->SetupAttachment(Distant->GetRootComponent());
        Moving->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Moving->RegisterComponent();
        FTimerHandle Timer;
        const double Born=World->GetTimeSeconds();
        World->GetTimerManager().SetTimer(Timer,FTimerDelegate::CreateWeakLambda(Distant,[World,Moving,Born]{
            double U=FMath::Clamp((World->GetTimeSeconds()-Born-.35)/.15,0.,1.);
            Moving->SetRelativeLocation(FVector(0,600*U,0));
        }),.01f,true);
        FActorSpawnParameters Params;
        Params.Owner = PC->GetPawn();
        Params.ObjectFlags |= RF_Transient;
        auto* A = World->SpawnActor<AActor>(Params);
        if (!A) return TEXT("spawn_failed");
        Projectile = A;
        auto* Root = NewObject<USphereComponent>(A);
        Root->SetCollisionResponseToAllChannels(ECR_Ignore);
        A->SetRootComponent(Root);
        Root->RegisterComponent();
        A->AttachToActor(PC->GetPawn(),FAttachmentTransformRules::SnapToTargetNotIncludingScale);
        if (auto* Class = FindObject<UClass>(nullptr,TEXT("/Script/Niagara.NiagaraComponent")))
        {
            auto* FX = NewObject<UFXSystemComponent>(A,Class,TEXT("PWWorldFX"),RF_Transient);
            FX->SetAutoActivate(false);
            FX->SetupAttachment(Root);
            FX->RegisterComponent();
        }
    }
    else if (Command == TEXT("launch") && Projectile.IsValid())
    {
        Projectile->DetachFromActor(FDetachmentTransformRules::KeepWorldTransform);
        auto* Root = CastChecked<USphereComponent>(Projectile->GetRootComponent());
        Root->SetSimulatePhysics(true);
        Root->SetPhysicsLinearVelocity(FVector(500,0,200));
    }
    else if (Command == TEXT("remove") && Projectile.IsValid()) Projectile->Destroy();
    else if (Command == TEXT("destroy") && PC && PC->GetPawn())
    {
        if (!PC->GetPawn()->Destroy()) return TEXT("cannot_destroy");
    }
    else if(Command==TEXT("respawn") && PC && !PC->GetPawn() && World->GetAuthGameMode() &&
            World->GetNetMode()==NM_Standalone && FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")) &&
            FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) && FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        World->GetAuthGameMode()->RestartPlayer(PC);
        if(!PC->GetPawn()) return TEXT("respawn_failed");
    }
    else if ((Command == TEXT("down") || Command == TEXT("up")) && View && View->Viewport)
    {
        const auto Device = IPlatformInputDeviceMapper::Get().GetDefaultInputDevice();
        const bool Press = Command == TEXT("down");
        View->InputKey(FInputKeyEventArgs(View->Viewport, Device, EKeys::SpaceBar, Press ? IE_Pressed : IE_Released,
            Press ? 1.f : 0.f, false, FPlatformTime::Cycles64()));
    }
    else return TEXT("unknown_fixture_command");
    return TEXT("ok");
}

DEFINE_LATENT_AUTOMATION_COMMAND_ONE_PARAMETER(FWaitPawnWireClient, FAutomationTestBase*, Test);
bool FWaitPawnWireClient::Update()
{
    if (!bDone && GetCurrentRunTime() < 90) return false;
    Test->TestTrue(TEXT("External client completed checks"), bDone);
    bDone = false;
    Round = 0;
    return true;
}

DEFINE_LATENT_AUTOMATION_COMMAND(FNextPawnWireWorld);
bool FNextPawnWireWorld::Update()
{
    if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireMultiplayer")))
    {
        static int32 Attempt=0;
        auto* Settings=DuplicateObject<ULevelEditorPlaySettings>(GetDefault<ULevelEditorPlaySettings>(),GetTransientPackage());
        Settings->SetRunUnderOneProcess(true);
        Settings->SetClientWindowSize(FIntPoint(480,270));
        Settings->SetPlayNumberOfClients(Attempt<2 ? 2 : 3);
        Settings->SetPlayNetMode(Attempt++%2 ? PIE_ListenServer : PIE_Client);
        FRequestPlaySessionParams Play;
        Play.EditorPlaySettings=Settings;
        Play.DestinationSlateViewport=FModuleManager::GetModuleChecked<FLevelEditorModule>(TEXT("LevelEditor")).GetFirstActiveViewport();
        GEditor->RequestPlaySession(Play);
        return true;
    }
    // A previous editor session may have left PIE configured for a dedicated server.
    auto* Settings = DuplicateObject<ULevelEditorPlaySettings>(
        GetDefault<ULevelEditorPlaySettings>(), GetTransientPackage());
    Settings->SetPlayNetMode(PIE_Standalone);
    Settings->SetPlayNumberOfClients(1);
    Settings->bLaunchSeparateServer = false;
    auto& Level = FModuleManager::GetModuleChecked<FLevelEditorModule>(TEXT("LevelEditor"));
    FRequestPlaySessionParams Params;
    Params.EditorPlaySettings = Settings;
    Params.DestinationSlateViewport = Level.GetFirstActiveViewport();
    if (NextPlayLocation.IsSet())
    {
        Params.StartLocation = NextPlayLocation;
        Params.StartRotation = NextView;
        NextPlayLocation.Reset();
    }
    else if (!GUnrealEd->CheckForPlayerStart())
    {
        FAutomationEditorCommonUtils::SetPlaySessionStartToActiveViewport(Params);
    }
    GEditor->RequestPlaySession(Params);
    return true;
}

DEFINE_LATENT_AUTOMATION_COMMAND(FClosePawnWireFixture);
bool FClosePawnWireFixture::Update()
{
    RemoveHoldListener();
    HoldProbe.Reset();
    FlagProbe.Reset();
    ClosePeerGame();
    CloseMatchFixture();
    BenchText.Reset();
    BenchmarkDeadline = 0;
    bFixtureActive = false;
    return true;
}
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FPawnWireHost, "PawnWire.TestHost.PlayTwice",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

DEFINE_LATENT_AUTOMATION_COMMAND_ONE_PARAMETER(FCheckPawnWireWorld, FAutomationTestBase*, Test);
bool FCheckPawnWireWorld::Update()
{
    Test->TestNotNull(TEXT("PIE world"), GEditor->PlayWorld.Get());
    return true;
}

double PawnWireBenchmarkRemaining()
{
    return BenchmarkDeadline > 0 ? FMath::Max(0., BenchmarkDeadline-FPlatformTime::Seconds()) : -1.;
}

// A warm reset must leave bDone alone. The held-input test still needs the
// original connection after EndPIE, and sends the start on a new connection.
static TOptional<FString> WarmLevel;
static FString WarmFailure;
FString PawnWireWarmControl(const FString& Command)
{
    if (!bFixtureActive || bDone || PawnWireBenchmarkRemaining()<=0) return TEXT("denied");
    if (Command==TEXT("access_warm_status"))
    {
        if (!WarmFailure.IsEmpty())
        {
            FString Failure=WarmFailure;
            WarmFailure.Reset();
            return Failure;
        }
        if (WarmLevel.IsSet() || GEditor->IsPlaySessionRequestQueued() || GEditor->ShouldEndPlayMap()) return TEXT("pending");
        return GEditor->IsPlaySessionInProgress() ? TEXT("playing") : TEXT("stopped");
    }
    if (WarmLevel.IsSet() || GEditor->IsPlaySessionRequestQueued() || GEditor->ShouldEndPlayMap()) return TEXT("busy");
    if (Command==TEXT("access_warm_stop"))
    {
        if (!GEditor->PlayWorld) return TEXT("not_playing");
        GEditor->RequestEndPlayMap();
        return TEXT("ok");
    }
    if (GEditor->IsPlaySessionInProgress()) return TEXT("already_playing");
    if (Command==TEXT("access_warm_start")) WarmLevel=FString();
    else if (Command==TEXT("access_warm_third")) WarmLevel=FString(TEXT("/Game/ThirdPerson/Lvl_ThirdPerson"));
    else if (Command==TEXT("access_warm_vehicle")) WarmLevel=FString(TEXT("/Game/VehicleTemplate/Maps/Lvl_VehicleBasic"));
    else if (Command==TEXT("access_warm_mover"))
    {
        const FString Map=TEXT("/MoverExamples/Maps/L_CharacterMovementBasics");
        if (!FPackageName::DoesPackageExist(Map)) return TEXT("missing_mover_map");
        WarmLevel=Map;
    }
    else if (Command==TEXT("access_warm_combat")) WarmLevel=FString(TEXT("/Game/Variant_Combat/Lvl_Combat"));
    else return TEXT("unknown_fixture_command");
    WarmFailure.Reset();
    return TEXT("ok");
}

DEFINE_LATENT_AUTOMATION_COMMAND(FWaitBenchmark);
bool FWaitBenchmark::Update()
{
    if (bDone || PawnWireBenchmarkRemaining()<=0) return true;
    if (!WarmLevel.IsSet()) return false;
    const FString Level=WarmLevel.GetValue();
    WarmLevel.Reset();
    if (GEditor->IsPlaySessionInProgress()) WarmFailure=TEXT("already_playing");
    else if (!Level.IsEmpty())
    {
        auto* Levels=GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
        if (!Levels || !Levels->LoadLevel(Level)) WarmFailure=TEXT("load_failed");
        UWorld* Loaded=GEditor->GetEditorWorldContext().World();
        if (WarmFailure.IsEmpty() && (!Loaded || Loaded->GetOutermost()->GetName()!=Level))
            WarmFailure=TEXT("wrong_level");
    }
    if (WarmFailure.IsEmpty()) FNextPawnWireWorld().Update();
    return false;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FPawnWireBenchmark, "PawnWire.TestHost.Benchmark",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FPawnWireBenchmark::RunTest(const FString&)
{
    if (!FParse::Param(FCommandLine::Get(), TEXT("PawnWireTestHost")) ||
        !FParse::Param(FCommandLine::Get(), TEXT("PawnWireBenchmark")) ||
        !FApp::IsUnattended() || GEditor->PlayWorld) return true;
    int32 Seconds = 1200;
    FParse::Value(FCommandLine::Get(), TEXT("PawnWireLifetime="), Seconds);
    BenchmarkDeadline = FPlatformTime::Seconds()+FMath::Clamp(Seconds, 10, 86400);
    if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")))
    {
        RegisterHoldProbe();
        // Keeps the deliberate errors out of this test's result and leaves the log as it is.
        // The first captured line loads the test's log settings, which would clear the list.
        UE_LOG(LogPawnWireFault,Display,TEXT("Fault errors are deliberate"));
        SuppressedLogCategories.Add(TEXT("LogPawnWireFault"));
        // peers_live installs its game in this editor too, and its errors are just as deliberate.
        UE_LOG(LogPawnWirePeerFault,Display,TEXT("Peer fault errors are deliberate"));
        SuppressedLogCategories.Add(TEXT("LogPawnWirePeerFault"));
    }
    bDone = false;
    bFixtureActive = true;
    WarmLevel.Reset();
    WarmFailure.Reset();
    NextPlayLocation.Reset();
    ADD_LATENT_AUTOMATION_COMMAND(FNextPawnWireWorld());
    ADD_LATENT_AUTOMATION_COMMAND(FWaitBenchmark());
    ADD_LATENT_AUTOMATION_COMMAND(FEndPlayMapCommand());
    ADD_LATENT_AUTOMATION_COMMAND(FClosePawnWireFixture());
    return true;
}

bool FPawnWireHost::RunTest(const FString&)
{
    if (!FParse::Param(FCommandLine::Get(), TEXT("PawnWireTestHost")) ||
        !FApp::IsUnattended() || GEditor->PlayWorld)
    {
        AddInfo(TEXT("Skipping external PawnWire fixture outside the unattended test host."));
        return true;
    }
    TestTrue(TEXT("projected shape measurements"),PawnWire::CheckWireEnvelope());
    if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests")))
    {
        RegisterHoldProbe();
        // Keeps the deliberate errors out of this test's result and leaves the log as it is.
        // The first captured line loads the test's log settings, which would clear the list.
        UE_LOG(LogPawnWireFault,Display,TEXT("Fault errors are deliberate"));
        SuppressedLogCategories.Add(TEXT("LogPawnWireFault"));
    }
    bDone = false;
    NextPlayLocation.Reset();
    bFixtureActive = true;
    if(FParse::Param(FCommandLine::Get(),TEXT("PawnWireMultiplayer")) &&
       FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) &&
       FParse::Param(FCommandLine::Get(),TEXT("PawnWireDrive")))
    {
        InstallPeerGame();
        // The peer errors are deliberate. The first captured line loads the test's log settings.
        UE_LOG(LogPawnWirePeerFault,Display,TEXT("Peer fault errors are deliberate"));
        SuppressedLogCategories.Add(TEXT("LogPawnWirePeerFault"));
    }
    const int32 Sessions=FParse::Param(FCommandLine::Get(),TEXT("PawnWireRollingTest")) ? 1 :
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireMultiplayer")) ? 4 : 2;
    for (int32 Attempt = 0; Attempt < Sessions; ++Attempt)
    {
        ADD_LATENT_AUTOMATION_COMMAND(FNextPawnWireWorld());
        ADD_LATENT_AUTOMATION_COMMAND(FWaitPawnWireClient(this));
        ADD_LATENT_AUTOMATION_COMMAND(FCheckPawnWireWorld(this));
        ADD_LATENT_AUTOMATION_COMMAND(FEndPlayMapCommand());
        ADD_LATENT_AUTOMATION_COMMAND(FWaitLatentCommand(2.f));
    }
    ADD_LATENT_AUTOMATION_COMMAND(FClosePawnWireFixture());
    return true;
}
#endif
