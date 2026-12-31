// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PawnWireLab.h"
#include "WireLabActor.h"
#include "LiveAdapters.h"

namespace PawnWire
{
struct FLabRun
{
    struct FItem
    {
        FString Name;
        FObject Args;
        FTransform Transform;
        FGuid Id;
        TSharedPtr<FLabActor> Slot;
        bool Entered=false, Attempted=false, Released=false;
    };
    struct FGuard
    {
        FString Name, Key;
        TSharedPtr<FJsonValue> Expected;
    };

    static FObject Describe();
    static uint64 Revision();
    static bool SameSubmission(const FObject& A,const FObject& B);
    static bool Program(const FObject& Submission,const FValues& Steps,bool Guard=false);
    FString ParseStart(const FObject& Args,const FValues& Steps,UWorld& W,const FString& WorldId,const FString& Package);
    bool GuardOnly=false;
    FString ExpectedPackage;
    uint64 GuardFrame=0;
    int32 GuardQueries=0;
    int32 GuardIndex=0;
    FString Parse(const FObject& Args,UWorld& W,const FString& WorldId);
    using FCheck=TFunctionRef<bool()>;
    bool Create(UWorld& W, FLiveAdapters& Source, FCheck Valid, TFunctionRef<void()> Mark);
    bool Prepared(UWorld& W, FLiveAdapters& Source, FCheck Valid);
    bool Dispose(UWorld& W,FCheck Valid);
    bool Confirm(FLiveAdapters& Source,FCheck Valid);
    void Evidence(FObject Result);

    uint64 Registry=0;
    TWeakObjectPtr<UWorld> Origin;
    double Play=0, Sample=0;
    FString WorldToken, Subject;
    TArray<FItem> Items;
    TArray<FGuard> Before, Ready, After;
    FString Problem, Stop, CleanupError, UnsafeReason;
    void BlockCleanup(const FString& Why)
    {
        if (UnsafeReason.IsEmpty()) UnsafeReason=Why;
    }
    const TCHAR* Phase=TEXT("before");
    const TCHAR* FailedPhase=nullptr;
    int32 FailedStep=0;
    double Until=0;
    bool Created=false, Armed=false, CheckedInput=false, Draining=false;
    bool Intact(const UWorld& W,bool CheckPlacement) const;
    bool ReleaseOk=false;
    bool Changed() const { return !Items.IsEmpty() && Items[0].Slot.IsValid(); }
private:
    bool Snapshot(FLiveAdapters& Source,const TArray<FGuard>& Guards,FCheck Valid);
    bool Fail(const TCHAR* Code) { Problem=Code; return false; }
};
}
