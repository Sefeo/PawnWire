// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Linked only into disposable builds. Exercise the real shortcut handler in a
// focused client viewport, then drive keys on the first local client.
#include "InputKeyEventArgs.h"
#include "EnhancedInputSubsystems.h"
#include "InputMappingContext.h"
#include "Editor.h"
#include "Engine/Console.h"
#include "RenderTimer.h"
#include "Camera/CameraActor.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerState.h"
#include "EngineUtils.h"
#include "Engine/PointLight.h"
#include "Engine/StaticMesh.h"
#include "Components/PointLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Misc/FileHelper.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "Widgets/Layout/SBox.h"
#include "PawnWireAdapter.h"
#include "KillTrial.h"
#include "LevelEditor.h"
#include "Settings/LevelEditorPlaySettings.h"
#include "PlayInEditorDataTypes.h"
#include "Misc/AutomationTest.h"
#include "Tests/AutomationCommon.h"
#include "Tests/AutomationEditorCommon.h"

namespace RecorderPIE
{
// A hands-on session has no automation test to start the observer, so its flag does.
static const bool Attended=FParse::Param(FCommandLine::Get(),TEXT("PawnWireAttended"));
static bool Running=Attended;
static int32 Stage=0;
static double Since=0;
static bool Paused=false;    // Read by the module: history is kept while nothing is sampled.
static bool Blocks=false;
static bool Recovery=false;
static bool Killing=false;     // Ended by tests/interruption_trial.py.

#include "PeerTrial.inl"

#include "RecorderStress.inl"

#include "BlockTrial.inl"

#include "Attended.inl"

static void Observe(FRoster& Peers,FRecorder& Recorder,ITestRecorder& Module)
{
    if(Attended) { TickAttended(Recorder); return; }
    if(Recovery) { Recorder.RecoveryTrial(); return; }
    if(Killing) { Recorder.KillRecord(); return; }
    if(LongSeconds) { TickLong(Recorder); return; }
    if(Blocks) { TickBlocks(Recorder); return; }
    if(StressCycles) { StressTick(Peers,Recorder); return; }
    if(Trial) { TickTrial(Recorder); return; }
    static FRegistrations Fixtures;
    static TSharedPtr<SEditableTextBox> PrivateBox;
    static int32 Reads=0;
    static bool Protected=false;
    static int64 KeyTick=0;
    static FString ManualKeys;
    static TWeakObjectPtr<UInputMappingContext> Mapping;
    const double Now=FPlatformTime::Seconds();
    auto* Seat=Peers.Find(TEXT("@c1"));
    auto* View=Seat && Seat->World.IsValid() ? Seat->World->GetGameViewport() : nullptr;
    if(!View || !View->GetGameViewportWidget() || !Recorder.CanSave() || Peers.Nodes.Num()!=3) return;
    auto* Local=Seat->Controller.IsValid() ? Seat->Controller->GetLocalPlayer() : nullptr;
    auto* Subsystem=ULocalPlayer::GetSubsystem<UEnhancedInputLocalPlayerSubsystem>(Local);
    if(Stage==0)
    {
        Reads=0;
        Fixtures.AddCaptureReport(TEXT("test.seat"),[](const AActor& Actor){
            ++Reads;
            auto D=MakeShared<FJsonObject>();
            D->SetStringField(TEXT("map"),Actor.GetWorld()->GetMapName());
            return D;
        },TEXT("PlayerController"),[](const UWorld& W,bool&)->const AActor* { return W.GetFirstPlayerController(); });
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWirePackTrial")))
        {
            // Keep the grouped seat report, plus a report that changes on every observed frame.
            Fixtures.AddCaptureReport(TEXT("test.stress"),[](const AActor& Actor){
                ++Reads;
                auto D=MakeShared<FJsonObject>();
                D->SetNumberField(TEXT("frame"),GFrameCounter);
                D->SetNumberField(TEXT("seconds"),Actor.GetWorld()->GetTimeSeconds());
                D->SetStringField(TEXT("label"),TEXT("測定"));
                return D;
            },TEXT("PlayerController"),[](const UWorld& W,bool&)->const AActor* { return W.GetFirstPlayerController(); });
        }
        Since=Now;
        Stage=1;
    }
    else if(Stage==1 && Now-Since>2)
    {
        FSlateApplication::Get().SetUserFocus(0,View->GetGameViewportWidget(),EFocusCause::SetDirectly);
        auto Reply=Module.TestRequest(TEXT("f9"));
        if(Field(Reply,TEXT("status"))!=TEXT("ok")) return;
        UE_LOG(LogTemp,Display,TEXT("PW_PEER_F9 %s"),*Recorder.LastId);
        Stage=2;
    }
    else if(Stage==2 && !Recorder.Pending)
    {
        PrivateBox=SNew(SEditableTextBox).IsPassword(true);
        View->AddViewportWidgetContent(PrivateBox.ToSharedRef());
        FSlateApplication::Get().SetKeyboardFocus(PrivateBox,EFocusCause::SetDirectly);
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWirePackTrial"))) Recorder.SetMode(EHistory::Full);
        Recorder.EveryTick(true);
        Recorder.Toggle();
        Since=Now;
        Stage=3;
    }
    else if(Stage==3 && Now-Since>.25)
    {
        Protected=PrivateInput(Seat->World.Get()) && Reads==0 &&
            Field(Module.TestRequest(TEXT("f9")),TEXT("status"))==TEXT("shortcut_unavailable");
        View->RemoveViewportWidgetContent(PrivateBox.ToSharedRef());
        PrivateBox.Reset();
        FSlateApplication::Get().SetUserFocus(0,View->GetGameViewportWidget(),EFocusCause::SetDirectly);
        PrivateBox=SNew(SEditableTextBox).IsPassword(false);
        View->AddViewportWidgetContent(PrivateBox.ToSharedRef());
        FSlateApplication::Get().SetKeyboardFocus(PrivateBox,EFocusCause::SetDirectly);
        Since=Now;
        Stage=30;
    }
    else if(Stage==30 && Now-Since>.25)
    {
        Protected &= PrivateInput(Seat->World.Get()) && Reads==0 &&
            Field(Module.TestRequest(TEXT("f9")),TEXT("status"))==TEXT("shortcut_unavailable");
        View->RemoveViewportWidgetContent(PrivateBox.ToSharedRef());
        PrivateBox.Reset();
        FSlateApplication::Get().SetUserFocus(0,View->GetGameViewportWidget(),EFocusCause::SetDirectly);
        if(View->ViewportConsole)
        {
            View->ViewportConsole->FakeGotoState(TEXT("Typing"));
            Protected &= PrivateInput(Seat->World.Get()) &&
                Field(Module.TestRequest(TEXT("f9")),TEXT("status"))==TEXT("shortcut_unavailable");
            View->ViewportConsole->FakeGotoState(TEXT("None"));
        }
        else Protected=false;
        if(Protected) { UE_LOG(LogTemp,Display,TEXT("PW_PEER_PRIVATE PASS")); }
        else { UE_LOG(LogTemp,Error,TEXT("PW_PEER_PRIVATE failed reads=%d"),Reads); }
        Since=Now;
        Stage=4;
    }
    else if(Stage==4 && Now-Since>(FParse::Param(FCommandLine::Get(),TEXT("PawnWirePackTrial")) ? 4.2 : 2.) && Recorder.Recording())
    {
        Recorder.Toggle();
        Stage=5;
    }
    else if(Stage==5 && !Recorder.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PEER_MANUAL %s"),*Recorder.LastId);
        Fixtures.Reset();
        Recorder.EveryTick(false);
        if (!Subsystem) return;
        auto* Context=NewObject<UInputMappingContext>();
        Mapping=Context;
        auto* Shared=NewObject<UInputAction>(Context,TEXT("IA_Shared"));
        Context->MapKey(Shared,EKeys::K);
        Context->MapKey(NewObject<UInputAction>(Shared,TEXT("IA_Shared")),EKeys::L);
        Context->MapKey(NewObject<UInputAction>(Context,TEXT("IA_Unique")),EKeys::U);
        Subsystem->AddMappingContext(Context,101);
        Stage=40;
    }
    else if(Stage>=40 && Stage<=44 && Subsystem && Seat->Raw.IsValid() &&
        Seat->Inputs.AmbiguousNames.Contains(TEXT("IA_Shared")) && (Stage==40 || Seat->Tick>KeyTick))
    {
        KeyTick=Seat->Tick;
        if (Stage==44)
        {
            Subsystem->RemoveMappingContext(Mapping.Get());
            Mapping.Reset();
            Recorder.SetKeys(true);
            Stage=6;
        }
        else
        {
            const bool Press=Stage%2==0;
            Seat->Raw->InputKey(FInputKeyEventArgs::CreateSimulated(Stage<42 ? EKeys::K : EKeys::U,
                Press ? IE_Pressed : IE_Released,Press ? 1.f : 0.f,1));
            ++Stage;
        }
    }
    else if(Stage>=6 && Stage<=10 && Seat->Raw.IsValid() && (Stage==6 || Seat->Tick>KeyTick))
    {
        // Allow an observation tick between each edge and the Record boundary.
        KeyTick=Seat->Tick;
        if (Stage==7) Recorder.Toggle();
        else
        {
            const bool Press=Stage==6 || Stage==9;
            Seat->Raw->InputKey(FInputKeyEventArgs::CreateSimulated(Stage<9 ? EKeys::Z : EKeys::Q,
                Press ? IE_Pressed : IE_Released,Press ? 1.f : 0.f,1));
        }
        ++Stage;
    }
    else if(Stage==11 && Seat->Tick>KeyTick && Recorder.Recording())
    {
        Recorder.Toggle();
        Stage=12;
    }
    else if(Stage==12 && !Recorder.Pending)
    {
        ManualKeys=Recorder.LastId;
        Recorder.Save();
        Stage=13;
    }
    else if(Stage==13 && !Recorder.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PEER_KEYS %s %s"),*ManualKeys,*Recorder.LastId);
        auto* Pawn=Cast<ACharacter>(Seat->Pawn.Get());
        const bool Disabled=FRecorder::FirstInputFX(Pawn,false);
        const bool Enabled=FRecorder::FirstInputFX(Pawn,true);
        if (!Disabled || !Enabled) { UE_LOG(LogTemp,Error,TEXT("PW_FIRST_FX failed")); }
        else { UE_LOG(LogTemp,Display,TEXT("PW_FIRST_FX PASS")); }
        Running=false;
    }
}

static void StartSession()
{
    Running=true;
    Stage=0;
    auto* Settings=DuplicateObject<ULevelEditorPlaySettings>(GetDefault<ULevelEditorPlaySettings>(),GetTransientPackage());
    Settings->SetRunUnderOneProcess(true);
    Settings->SetClientWindowSize(FIntPoint(480,270));
    Settings->SetPlayNumberOfClients(Single ? 1 : 2);
    Settings->SetPlayNetMode(Single ? PIE_Standalone : Trial && ReplicatedTrial() ? PIE_ListenServer : PIE_Client);
    FRequestPlaySessionParams Play;
    Play.EditorPlaySettings=Settings;
    Play.DestinationSlateViewport=FModuleManager::GetModuleChecked<FLevelEditorModule>(TEXT("LevelEditor")).GetFirstActiveViewport();
    GEditor->RequestPlaySession(Play);
}
DEFINE_LATENT_AUTOMATION_COMMAND(FStartCycle);
bool FStartCycle::Update() { ++Cycle; StartSession(); return true; }

DEFINE_LATENT_AUTOMATION_COMMAND_ONE_PARAMETER(FWaitRecorder, FAutomationTestBase*, Test);
bool FWaitRecorder::Update()
{
    if(Running && GetCurrentRunTime()<(Recovery || Killing ? 120 : Trial?5400:45+StressSeconds*3)) return false;
    Test->TestFalse(TEXT("Peer recording checks completed"),Running);
    Running=false;
    return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRecorderPeers,"PawnWire.TestHost.RecorderPeers",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)
bool FRecorderPeers::RunTest(const FString&)
{
    if(!FApp::IsUnattended() || GEditor->PlayWorld ||
       !FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost"))) return false;
    Blocks=FParse::Param(FCommandLine::Get(),TEXT("PawnWireBlocks"));
    Recovery=FParse::Param(FCommandLine::Get(),TEXT("PawnWireRecoveryTrial"));
    Killing=PawnWire::KillTrial::At(TEXT("Record"));
    Single=Recovery || Killing || (Blocks && FParse::Param(FCommandLine::Get(),TEXT("PawnWireSingle")));
    LongSeconds=0;
    FParse::Value(FCommandLine::Get(),TEXT("PawnWireLongRun="),LongSeconds);
    Trial=Blocks || LongSeconds || FParse::Param(FCommandLine::Get(),TEXT("PawnWirePeerTrial"));
    StressCycles=StressSeconds=Cycle=0;
    FParse::Value(FCommandLine::Get(),TEXT("PawnWireCycles="),StressCycles);
    FParse::Value(FCommandLine::Get(),TEXT("PawnWireChurn="),StressSeconds);
    if(StressCycles)
    {
        for(int I=0;I<StressCycles;++I)
        {
            ADD_LATENT_AUTOMATION_COMMAND(FStartCycle());
            ADD_LATENT_AUTOMATION_COMMAND(FWaitRecorder(this));
            ADD_LATENT_AUTOMATION_COMMAND(FEndPlayMapCommand());
            ADD_LATENT_AUTOMATION_COMMAND(FDrainCycle(this));
        }
        return true;
    }
    StartSession();
    ADD_LATENT_AUTOMATION_COMMAND(FWaitRecorder(this));
    ADD_LATENT_AUTOMATION_COMMAND(FEndPlayMapCommand());
    ADD_LATENT_AUTOMATION_COMMAND(FWaitLatentCommand(2.f));
    return true;
}
}
