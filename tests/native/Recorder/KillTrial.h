// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "HAL/PlatformFileManager.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformProcess.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"

// Stops this process at a chosen point for tests/interruption_trial.py, which then kills it. The witness file lies
// outside the clip folder and is written apart from every clip file. Recovery never reads it.
namespace PawnWire::KillTrial
{
inline const FString& Phase()
{
    static const FString Value=[]{ FString Out; FParse::Value(FCommandLine::Get(),TEXT("PawnWireKill="),Out); return Out; }();
    return Value;
}
inline bool On() { return !Phase().IsEmpty(); }
inline bool At(const TCHAR* Name) { return Phase()==Name; }

// Game thread only.
inline void Note(const FString& Text)
{
    static TUniquePtr<IFileHandle> File(FPlatformFileManager::Get().GetPlatformFile().OpenWrite(
        *(FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"))/(TEXT("witness-")+Phase()+TEXT(".txt"))),false,true));
    const FString Row=Text+TEXT("\n");
    FTCHARToUTF8 Bytes(*Row);
    if (File) File->Write(reinterpret_cast<const uint8*>(Bytes.Get()),Bytes.Length());
}
inline void Beat()
{
    static int64 Count=0;
    Note(FString::Printf(TEXT("beat %lld"),++Count));
}

inline std::atomic<bool> Armed{false};   // The next write of the manual recording stops halfway.
inline std::atomic<bool> Halted{false};
// Any thread. Bounded, so that a missed kill ends by itself.
inline void Hold(const FString& Id)
{
    Halted=true;
    UE_LOG(LogTemp,Display,TEXT("PW_KILL hold %s %s"),*Phase(),*Id);
    FPlatformProcess::Sleep(20.f);
    UE_LOG(LogTemp,Error,TEXT("PW_KILL nobody came"));
}
}
