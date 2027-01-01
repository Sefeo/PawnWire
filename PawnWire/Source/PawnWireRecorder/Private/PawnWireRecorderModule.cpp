// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRecorder.h"
#include "WireRecovery.h"
#include "WireSource.h"
#include "WireToolbar.h"
#include "GenericPlatform/GenericPlatformCrashContext.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/FileHelper.h"

using namespace PawnWire;

#if PW_TEST_HOST && WITH_DEV_AUTOMATION_TESTS
#include "TestRecorder.inl"
#include "RecorderPIE.inl"
#include "CopyCommand.inl"
#include "ExitTrial.inl"
using FRecorderBase=ITestRecorder;
#else
using FRecorderBase=IRecorderModule;
#endif

#if PW_TEST_HOST
// Says whether this editor may send anything to Epic: what the config holds, and the copy which the crash reporter
// reads, also for an editor which is killed. The trials count a run only when all four are false.
static void LogReportSettings()
{
    auto Config=[](const TCHAR* Section,const TCHAR* Key) -> const TCHAR*
    {
        bool Value=false;
        if (!GConfig || !GConfig->GetBool(Section,Key,Value,GEditorSettingsIni)) return TEXT("unset");
        return Value ? TEXT("true") : TEXT("false");
    };
    FString Context;
    FFileHelper::LoadFileToString(Context,
        *FGenericCrashContext::GetTempSessionContextFilePath(FPlatformProcess::GetCurrentProcessId()));
    auto Reporter=[&Context](const TCHAR* Key) -> const TCHAR*
    {
        if (Context.Contains(FString::Printf(TEXT("<%s>false</%s>"),Key,Key))) return TEXT("false");
        return Context.Contains(FString::Printf(TEXT("<%s>true</%s>"),Key,Key)) ? TEXT("true") : TEXT("unset");
    };
    UE_LOG(LogTemp,Display,TEXT("PW_REPORTS reports=%s usage=%s reporter_reports=%s reporter_usage=%s"),
        Config(TEXT("/Script/UnrealEd.CrashReportsPrivacySettings"),TEXT("bSendUnattendedBugReports")),
        Config(TEXT("/Script/UnrealEd.AnalyticsPrivacySettings"),TEXT("bSendUsageData")),
        Reporter(TEXT("SendUnattendedBugReports")),Reporter(TEXT("SendUsageData")));
}
#endif

class FPawnWireRecorderModule final : public FRecorderBase, private TPlaySource<FRoster>
{
    FRecorder Recorder;
    TSharedPtr<PawnWire::FToolbar> Toolbar;
    FTSTicker::FDelegateHandle Ticker;
    bool Smoke=false, Started=false, Stopping=false;
#if PW_TEST_HOST
    bool ScanLogged=false;
#endif

    FObservationSink& Initialize(bool WithBridge) override
    {
        PW_RECORDER_MEMORY();
        Started=true;
#if PW_TEST_HOST
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost"))) LogReportSettings();
#endif
        if (!WithBridge)
        {
            Connect(Recorder);
            FWorldDelegates::OnWorldTickStart.AddRaw(this,&FPawnWireRecorderModule::Before);
            FWorldDelegates::OnWorldTickEnd.AddRaw(this,&FPawnWireRecorderModule::After);
            FWorldDelegates::OnWorldBeginTearDown.AddRaw(this,&FPawnWireRecorderModule::TearDown);
        }
        Ticker=FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateRaw(this,&FPawnWireRecorderModule::Poll));
        if (GIsEditor && !FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost"))) Recorder.LoadPreferences();
        FString Mode;
        if (FParse::Value(FCommandLine::Get(),TEXT("PawnWireHistory="),Mode))
            Recorder.SetMode(Mode == TEXT("Full") ? EHistory::Full : Mode == TEXT("Lite") ? EHistory::Lite : EHistory::Off);
        if (GIsEditor && FSlateApplication::IsInitialized())
        {
#if PW_TEST_HOST
            if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireLeaveEach")))
            {
                const auto* Dialog=IConsoleManager::Get().FindConsoleVariable(TEXT("WindowsPlatformCrashContext.ForceCrashReportDialogOff"));
                UE_LOG(LogTemp,Display,TEXT("PW_LEAVE done=%d crash_dialog_off=%d"),
                    int32(PawnWire::Journal::LeaveEach()),int32(Dialog && Dialog->GetBool()));
            }
#endif
            Recorder.FindInterrupted();
            Toolbar = MakeShared<PawnWire::FToolbar>(Recorder);
            Toolbar->GameFocused=[this]{ return Recorder.GameFocused && Recorder.GameFocused(); };
            Toolbar->Begin=[this]{ if(Recorder.BeginPlay) Recorder.BeginPlay(); };
            Toolbar->Start();
            FSlateApplication::Get().RegisterInputPreProcessor(Toolbar);
        }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (GIsEditor && FApp::IsUnattended() && FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
            FParse::Value(FCommandLine::Get(),TEXT("PawnWireExitCase="),ExitTrial::Case);
        Smoke = !GIsEditor && FApp::IsUnattended() &&
            FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")) &&
            ((!WithBridge && FParse::Param(FCommandLine::Get(),TEXT("PawnWireRecorderSmoke"))) ||
             FParse::Param(FCommandLine::Get(),TEXT("PawnWireSnapshotSmoke")));
#endif

#if PW_TEST_HOST && WITH_DEV_AUTOMATION_TESTS
        TestRequest=[this](const FString& Command){
            if(Command!=TEXT("f9") || !Toolbar) return Recorder.Test(Command);
            FKeyEvent SaveKey(EKeys::F9,FModifierKeysState(),0,false,0,0);
            auto Data=Status(Toolbar->HandleKeyDownEvent(FSlateApplication::Get(),SaveKey) ? TEXT("ok") : TEXT("shortcut_unavailable"));
            Data->SetStringField(TEXT("id"),Recorder.LastId);
            return Data;
        };
#endif
        return Recorder;
    }

    bool Poll(float)
    {
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (!ExitTrial::Case.IsEmpty()) ExitTrial::Tick(Recorder);
#endif
#if PW_TEST_HOST
        // The panel check reads this: the module started the header scan and its own ticker took the result.
        if (!ScanLogged && Recorder.Interrupted() && !Recorder.Interrupted()->Scanning())
        {
            ScanLogged=true;
            UE_LOG(LogTemp,Display,TEXT("PW_STARTUP interrupted=%d"),Recorder.Interrupted()->Items.Num());
        }
#endif
        if (!Consumer)
        {
            Recorder.Update();
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
            if (Smoke) Recorder.Smoke();
#endif
            return true;
        }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (!RecorderPIE::Paused)    // A cost trial's blocks in which the Recorder does nothing.
#endif
        {
        PW_SPAN(World);
        PW_RECORDER_MEMORY();
        const double PollStart=FPlatformTime::Seconds();
        if (Recorder.Enabled()) Refresh();
        else if (World.IsValid() || NetworkPlay)
        {
            NetworkPlay=false;
            Peers=FRoster();
            DetachViewport();
            Adapters.Reset();
            Viewport.Reset();
            World.Reset();
            Recorder.Leave();
        }
        Recorder.Update();
        MeasurePeers(PollStart);
        }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (Smoke) Recorder.Smoke();
        if (RecorderPIE::Running) RecorderPIE::Observe(Peers,Recorder,*this);
#endif

        return true;
    }

    void Before(UWorld* W,ELevelTick,float)
    {
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (RecorderPIE::Paused) return;
#endif
        PW_SPAN(World);
        PW_RECORDER_MEMORY();
        if (!Recorder.Enabled() || !W->IsGameWorld()) return;
        const double Start=FPlatformTime::Seconds();
        Refresh();
        if(NetworkPlay)
        {
            for(auto& N:Peers.Nodes) if(N.World.Get()==W) ++N.Tick;
            return MeasurePeers(Start);
        }
        if(World.Get()==W && !W->IsPaused())
        {
            Adapters.Tick=++Tick;
            Recorder.BeginInputTick(Tick);
        }
    }

    void After(UWorld* W,ELevelTick,float)
    {
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
        if (RecorderPIE::Paused) return;
#endif
        PW_SPAN(Sampling);
        PW_RECORDER_MEMORY();
        if(!Recorder.Enabled()) return;
        if(NetworkPlay)
        {
            const double Start=FPlatformTime::Seconds();
            Peers.Observe(W,Recorder);
            return MeasurePeers(Start);
        }
        if(W==World.Get() && !W->IsPaused() && Player.IsValid() && (!Pawn.IsValid() ||
           (Player->GetPawn()==Pawn.Get() && Pawn->GetCharacterMovement()))) ObservePlayer();
    }

    void TearDown(UWorld* W)
    {
        if(W==World.Get()) { Adapters.Reset(); Recorder.Leave(); }
    }

    void ShutdownModule() override
    {
#if PW_TEST_HOST
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireExitTrial")))
            UE_LOG(LogTemp,Display,TEXT("PW_EXIT Recorder unload stopped=%d objects=%d"),int32(Stopping),int32(UObjectInitialized()));
#endif
        StopBeforeExit();
    }

    void StopBeforeExit() override
    {
        if (!Started || Stopping) return;
#if PW_TEST_HOST && WITH_DEV_AUTOMATION_TESTS
        // Stands for a missed early stop, so that only the module's unload stops the capture.
        if (ExitTrial::Case==TEXT("late") && UObjectInitialized()) return;
#endif
        Stopping=true;
#if PW_TEST_HOST && WITH_DEV_AUTOMATION_TESTS
        TestRequest=nullptr;
#endif
        FTSTicker::GetCoreTicker().RemoveTicker(Ticker);
        FWorldDelegates::OnWorldTickStart.RemoveAll(this);
        FWorldDelegates::OnWorldTickEnd.RemoveAll(this);
        FWorldDelegates::OnWorldBeginTearDown.RemoveAll(this);
        if (Toolbar)
        {
            if (FSlateApplication::IsInitialized()) FSlateApplication::Get().UnregisterInputPreProcessor(Toolbar);
            Toolbar->Stop();
            Toolbar.Reset();
        }

        if(Consumer) Disconnect();
        Recorder.Shutdown();
#if PW_TEST_HOST
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireExitTrial")))
            UE_LOG(LogTemp,Display,TEXT("PW_EXIT Recorder stopped objects=%d"),int32(UObjectInitialized()));
#endif
    }
};

IMPLEMENT_MODULE(FPawnWireRecorderModule,PawnWireRecorder)
