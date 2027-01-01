// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRecorder.h"
#include "WireSource.h"
#include "WireToolbar.h"

using namespace PawnWire;

#if PW_TEST_HOST && WITH_DEV_AUTOMATION_TESTS
#include "TestRecorder.inl"
#include "RecorderPIE.inl"
#include "CopyCommand.inl"
using FRecorderBase=ITestRecorder;
#else
using FRecorderBase=IRecorderModule;
#endif

class FPawnWireRecorderModule final : public FRecorderBase, private TPlaySource<FRoster>
{
    FRecorder Recorder;
    TSharedPtr<PawnWire::FToolbar> Toolbar;
    FTSTicker::FDelegateHandle Ticker;
    bool Smoke=false;

    FObservationSink& Initialize(bool WithBridge) override
    {
        PW_RECORDER_MEMORY();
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
            Toolbar = MakeShared<PawnWire::FToolbar>(Recorder);
            Toolbar->GameFocused=[this]{ return Recorder.GameFocused && Recorder.GameFocused(); };
            Toolbar->Begin=[this]{ if(Recorder.BeginPlay) Recorder.BeginPlay(); };
            Toolbar->Start();
            FSlateApplication::Get().RegisterInputPreProcessor(Toolbar);
        }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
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
    }
};

IMPLEMENT_MODULE(FPawnWireRecorderModule,PawnWireRecorder)
