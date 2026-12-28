// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Linked only into disposable builds. Exercise the real shortcut handler in a
// focused client viewport. No pipe, game fixture, or synthetic gameplay input.
#include "Editor.h"
#include "Engine/Console.h"
#include "RenderTimer.h"
#include "Camera/CameraActor.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerState.h"
#include "EngineUtils.h"
#include "Misc/FileHelper.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "PawnWireAdapter.h"
#include "LevelEditor.h"
#include "Settings/LevelEditorPlaySettings.h"
#include "PlayInEditorDataTypes.h"
#include "Misc/AutomationTest.h"
#include "Tests/AutomationCommon.h"
#include "Tests/AutomationEditorCommon.h"

namespace RecorderPIE
{
static bool Running=false;
static int32 Stage=0;
static double Since=0;
static bool Paused=false;    // Read by the module: history is kept while nothing is sampled.
static bool Blocks=false;

#include "PeerTrial.inl"

#include "RecorderStress.inl"

#include "BlockTrial.inl"

static void Observe(FRoster& Peers,FRecorder& Recorder,ITestRecorder& Module)
{
    if(Blocks) { TickBlocks(Recorder); return; }
    if(StressCycles) { StressTick(Peers,Recorder); return; }
    if(Trial) { TickTrial(Recorder); return; }
    static FRegistrations Fixtures;
    static TSharedPtr<SEditableTextBox> PrivateBox;
    static int32 Reads=0;
    static bool Protected=false;
    const double Now=FPlatformTime::Seconds();
    auto* Seat=Peers.Find(TEXT("@c1"));
    auto* View=Seat && Seat->World.IsValid() ? Seat->World->GetGameViewport() : nullptr;
    if(!View || !View->GetGameViewportWidget() || !Recorder.CanSave() || Peers.Nodes.Num()!=3) return;
    if(Stage==0)
    {
        Reads=0;
        Fixtures.AddCaptureReport(TEXT("test.seat"),[](const AActor& Actor){
            ++Reads;
            auto D=MakeShared<FJsonObject>();
            D->SetStringField(TEXT("map"),Actor.GetWorld()->GetMapName());
            return D;
        },TEXT("PlayerController"),[](const UWorld& W,bool&)->const AActor* { return W.GetFirstPlayerController(); });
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
    else if(Stage==4 && Now-Since>2 && Recorder.Recording())
    {
        Recorder.Toggle();
        Stage=5;
    }
    else if(Stage==5 && !Recorder.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PEER_MANUAL %s"),*Recorder.LastId);
        Fixtures.Reset();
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
    Settings->SetPlayNumberOfClients(2);
    Settings->SetPlayNetMode(Trial && ReplicatedTrial() ? PIE_ListenServer : PIE_Client);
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
    if(Running && GetCurrentRunTime()<(Trial?5400:45+StressSeconds*3)) return false;
    Test->TestFalse(TEXT("Both peer saves completed"),Running);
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
    Trial=Blocks || FParse::Param(FCommandLine::Get(),TEXT("PawnWirePeerTrial"));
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
