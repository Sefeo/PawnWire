// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// A real editor exit just after Play ends, while the recording and two saves are still being written.
// tests/exit_trial.py starts a test host with -PawnWireExitCase and the module's ticker runs this. Exit with
// Play still active crashes Unreal 5.7 by itself, so Play ends first.
#include "WireJournal.h"
#include "Kismet/GameplayStatics.h"

namespace ExitTrial
{
static FString Case;
static int32 Stage=0;
static double Since=0;
static FString Copy;

static void StartPlay(FLevelEditorModule& Editor)
{
    auto* Settings=DuplicateObject<ULevelEditorPlaySettings>(GetDefault<ULevelEditorPlaySettings>(),GetTransientPackage());
    Settings->SetRunUnderOneProcess(true);
    Settings->SetPlayNumberOfClients(1);
    Settings->SetPlayNetMode(PIE_Standalone);
    FRequestPlaySessionParams Play;
    Play.EditorPlaySettings=Settings;
    Play.DestinationSlateViewport=Editor.GetFirstActiveViewport();
    GEditor->RequestPlaySession(Play);
}

// The copy of recent history on disk. The first Play ends and the copy must go, then a second one ends just before
// the editor closes, while its deletion is still to be decided.
static void TickCopy(FRecorder& Recorder,double Now)
{
    const bool Exists=!Copy.IsEmpty() && IFileManager::Get().DirectoryExists(*Copy);
    const FString Active=Recorder.TrialCopy();
    if (Stage==1 && Recorder.InPlay() && Recorder.CanSave())
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy default=%d"),int32(Recorder.Protecting()));
        Recorder.SetProtection(true);
        Since=Now;
        Stage=2;
    }
    else if ((Stage==2 || Stage==4) && !Active.IsEmpty() && Active!=Copy && Now-Since>5)
    {
        Copy=Active;
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy made=%d"),int32(IFileManager::Get().FileExists(*(Copy/TEXT("journal.bin")))));
        GEditor->RequestEndPlayMap();
        Since=Now;
        ++Stage;
    }
    else if (Stage==3 && !GEditor->PlayWorld && (!Exists || Now-Since>15))
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy ended left=%d protecting=%d"),int32(Exists),int32(Recorder.Protecting()));
        StartPlay(*FModuleManager::GetModulePtr<FLevelEditorModule>(TEXT("LevelEditor")));
        Since=Now;
        Stage=4;
    }
    else if (Stage==5 && !GEditor->PlayWorld)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy closing present=%d"),int32(Exists));
        Stage=9;
        FPlatformMisc::RequestExit(false);
    }
}

// A real map change with the copy on. The old map's copy grows old and goes while Play continues, the new one with Play.
static void TickTravel(FRecorder& Recorder,double Now)
{
    static FString Next;
    const bool Exists=!Copy.IsEmpty() && IFileManager::Get().DirectoryExists(*Copy);
    const FString Active=Recorder.TrialCopy();
    if (Stage==1 && Recorder.InPlay() && Recorder.CanSave())
    {
        Recorder.SetProtection(true);
        Since=Now;
        Stage=2;
    }
    else if (Stage==2 && !Active.IsEmpty() && Now-Since>5)
    {
        Copy=Active;
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy made=%d"),int32(Exists || IFileManager::Get().DirectoryExists(*Copy)));
        UWorld* Play=GEditor->PlayWorld;
        UGameplayStatics::OpenLevel(Play,FName(*UWorld::RemovePIEPrefix(Play->GetOutermost()->GetName())));
        Since=Now;
        Stage=3;
    }
    else if (Stage==3 && !Active.IsEmpty() && Active!=Copy)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy travelled old=%d protecting=%d"),int32(Exists),int32(Recorder.Protecting()));
        Next=Active;
        Stage=4;
    }
    else if (Stage==4 && (!Exists || Now-Since>45))
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy expired left=%d new=%d seconds=%.0f"),int32(Exists),
            int32(IFileManager::Get().DirectoryExists(*Next)),Now-Since);
        Copy=Next;
        GEditor->RequestEndPlayMap();
        Since=Now;
        Stage=5;
    }
    else if (Stage==5 && !GEditor->PlayWorld && (!Exists || Now-Since>15))
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT copy ended left=%d protecting=%d"),int32(Exists),int32(Recorder.Protecting()));
        Stage=9;
        FPlatformMisc::RequestExit(false);
    }
}

// Opens every journal which an earlier run left and says what it still holds.
static void Replay()
{
    TArray<FString> Folders;
    IFileManager::Get().FindFiles(Folders,*(FClipWriter::Directory()/TEXT("*")),false,true);
    for (const FString& Id:Folders)
    {
        const FString Root=FClipWriter::Directory()/Id;
        TUniquePtr<FArchive> Journal(IFileManager::Get().CreateFileReader(*(Root/TEXT("journal.bin"))));
        if (!Journal) continue;
        TUniquePtr<FArchive> Data(IFileManager::Get().CreateFileReader(*(Root/TEXT("blocks.bin.part"))));
        if (!Data) Data.Reset(IFileManager::Get().CreateFileReader(*(Root/TEXT("blocks.bin"))));
        if (!Data) { UE_LOG(LogTemp,Display,TEXT("PW_EXIT replay %s no_data"),*Id); continue; }
        const auto Result=Journal::Replay(*Journal,*Data,Id,Journal::ProjectIdentity());
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT replay %s playable=%d seals=%d records=%d bytes=%lld size=%lld press=%d"),
            *Id,int32(Result.Playable()),Result.Seals,Result.Index.Num(),Result.Bytes,Data->TotalSize(),int32(Result.Press));
    }
}

static void Tick(FRecorder& Recorder)
{
    const double Now=FPlatformTime::Seconds();
    if (Stage==0)
    {
        auto* Editor=FModuleManager::GetModulePtr<FLevelEditorModule>(TEXT("LevelEditor"));
        if (!GEditor || GEditor->PlayWorld || !Editor || !Editor->GetFirstActiveViewport()) return;
        if (!Since) Since=Now;
        if (Now-Since<3) return;
        if (Case==TEXT("verify"))
        {
            Replay();
            Stage=9;
            FPlatformMisc::RequestExit(false);
            return;
        }
        StartPlay(*Editor);
        Stage=1;
    }
    else if (Case==TEXT("copy")) TickCopy(Recorder,Now);
    else if (Case==TEXT("travel")) TickTravel(Recorder,Now);
    else if (Stage==1 && Recorder.InPlay() && Recorder.CanSave())
    {
        Recorder.Toggle();
        if (!Recorder.Recording()) return;
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT manual %s"),*Recorder.LastId);
        Since=Now;
        Stage=2;
    }
    else if (Stage==2 && Now-Since>5)    // The recording has two committed checkpoints by now.
    {
        Recorder.Bookmark();
        // 20 blocks a manifest's rename for as long as it is tried, 18 for about 2 s of attempts, and 19 until
        // Unreal has removed its objects, which only a late stop can outlast.
        const int32 Fault=Case==TEXT("early") ? 0 : Case==TEXT("stuck") ? 20 : Case==TEXT("late") ? 19 : 18;
        // Without its tail this save publishes at once, so it is waiting for a retry when the engine exits.
        Recorder.TrialWriteFault(Fault);
        Recorder.bTail=false;
        Recorder.Save();
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT pending %s"),*Recorder.LastId);
        Recorder.bTail=true;
        Recorder.Save();
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT tail %s"),*Recorder.LastId);
        // Ending Play closes the recording first and then the tail, so this blocks the recording.
        Recorder.TrialWriteFault(Fault);
        GEditor->RequestEndPlayMap();
        Stage=3;
    }
    else if (Stage==3 && !GEditor->PlayWorld)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_EXIT requesting case=%s play=%d recording=%d"),*Case,
            int32(GEditor->PlayWorld!=nullptr),int32(Recorder.Recording()));
        Stage=9;
        FPlatformMisc::RequestExit(false);
    }
}
}
