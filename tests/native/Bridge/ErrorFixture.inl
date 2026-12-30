// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Errors on purpose, for tests/scenario_live.py. The automation test that hosts Play ignores
// this category.
DEFINE_LOG_CATEGORY_STATIC(LogPawnWireFault,Log,All);

bool UPawnWireBeginError::ShouldCreateSubsystem(UObject* Outer) const
{
    const UWorld* World=Cast<UWorld>(Outer);
    return World && World->WorldType==EWorldType::PIE &&
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")) &&
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireFaultTests"));
}

void UPawnWireBeginError::OnWorldBeginPlay(UWorld& World)
{
    Super::OnWorldBeginPlay(World);
    UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: error as Play began"));
}

static TWeakObjectPtr<UGameViewportClient> ErrorViewport;
static FDelegateHandle ErrorKey;

static void RemoveErrorKey()
{
    if(ErrorViewport.IsValid()) ErrorViewport->OnInputKey().Remove(ErrorKey);
    ErrorViewport.Reset();
}

static FString ErrorFixture(UWorld* World,const FString& Command)
{
    if(Command==TEXT("error_table"))
    {
        UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: missing optional table DT_Loot"));
    }
    else if(Command==TEXT("error_other"))
    {
        UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: unrelated save failure"));
    }
    else if(Command==TEXT("error_private"))
    {
        UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: login password=hunter2"));
        UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: mail sent to someone@example.com"));
        UE_LOG(LogPawnWireFault,Error,
            TEXT("PawnWire expected: cannot open C:\\Users\\Jane Doe\\O'Brien Files\\missing.ini for reading"));
    }
    else if(Command==TEXT("error_many"))
    {
        // Twenty new texts on each call, so that two calls exceed the history.
        static int32 ManyCalls=0;
        ++ManyCalls;
        for(int32 I=0; I<20; ++I)
        {
            UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: distinct %d of round %d"),I,ManyCalls);
        }
    }
    else if(Command==TEXT("error_thread"))
    {
        // Both threads log at once. A device that waited for the game thread would hang here.
        auto Work=Async(EAsyncExecution::Thread,[]{
            for(int32 I=0; I<10000; ++I) UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: worker thread error"));
        });
        for(int32 I=0; I<100; ++I) UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: game thread beside it"));
        Work.Wait();
    }
    else if(Command==TEXT("error_threads"))
    {
        // No game thread line, so the verdict can only come from the workers.
        TArray<TFuture<void>> Work;
        for(int32 Thread=0; Thread<4; ++Thread)
            Work.Add(Async(EAsyncExecution::Thread,[]{
                for(int32 I=0; I<5000; ++I) UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: several threads"));
            }));
        for(auto& Each:Work) Each.Wait();
    }
    else if(Command==TEXT("error_ensure"))
    {
        // The test editor logs ensures as warnings. An ordinary editor logs the whole dump as errors.
        auto* Severity=IConsoleManager::Get().FindConsoleVariable(TEXT("core.EnsuresAreErrors"));
        if(!Severity) return TEXT("no_severity");
        const int32 Previous=Severity->GetInt();
        Severity->Set(1,ECVF_SetByConsole);
        ensureAlwaysMsgf(false,TEXT("PawnWire expected: ensure logged as an error"));
        Severity->Set(Previous,ECVF_SetByConsole);
    }
    else if(Command==TEXT("error_ensure_echo"))
    {
        GLog->Serialize(TEXT("Ensure condition failed: false"),ELogVerbosity::Error,TEXT("EnsureFailed"));
    }
    else if(Command==TEXT("error_ensure_category"))
    {
        GLog->Serialize(TEXT("PawnWire expected: independent error"),ELogVerbosity::Error,TEXT("EnsureFailed"));
    }
    else if(Command==TEXT("error_after_ensure"))
    {
        // A delayed echo is not another incident. A later independent error is.
        auto Work=Async(EAsyncExecution::Thread,[]{
            GLog->Serialize(TEXT("PawnWire expected: unrelated worker"),ELogVerbosity::Error,TEXT("LogOutputDevice"));
        });
        Work.Wait();
        GLog->Serialize(TEXT("Ensure condition failed: false"),ELogVerbosity::Error,TEXT("EnsureFailed"));
        GLog->Serialize(TEXT("PawnWire expected: unrelated later error"),ELogVerbosity::Error,TEXT("LogOutputDevice"));
    }
    else if(Command==TEXT("error_key"))
    {
        auto* View=World->GetGameViewport();
        if(!View) return TEXT("no_viewport");
        RemoveErrorKey();
        ErrorViewport=View;
        ErrorKey=View->OnInputKey().AddLambda([](const FInputKeyEventArgs& Args){
            if(Args.Key==EKeys::P && Args.Event==IE_Pressed)
                UE_LOG(LogPawnWireFault,Error,TEXT("PawnWire expected: the action failed"));
        });
    }
    else return TEXT("unknown_fixture_command");
    return TEXT("ok");
}
