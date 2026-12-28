// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "ErrorText.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Misc/CoreDelegates.h"
#include "Misc/Crc.h"
#include "Misc/OutputDeviceRedirector.h"
#include "Misc/ScopeLock.h"
#include <atomic>

namespace PawnWire
{
// Error lines arrive on any thread, sometimes in a failing process. Whatever Serialize
// reaches here does no logging, touches no UObject, allocates nothing and never waits.

// One ensure reaches the log up to twice: as a dump of Error lines, heading first, and as
// one long EnsureFailed line that the editor writes a frame later. It is listed once, from
// the engine's ensure notification, which carries the same text.
class FEnsureDump
{
    std::atomic<uint32> Thread{0};
    const FName Output{TEXT("LogOutputDevice")};     // Built here: a log call must not build names.
    const FName Editor{TEXT("EnsureFailed")};
public:
    enum class EPart { Line, Dump, Echo };
    EPart Take(const FName& Category,const TCHAR* Text)
    {
        if (Category==Editor) return EPart::Echo;
        const uint32 Current=FPlatformTLS::GetCurrentThreadId();
        if (Category!=Output) { End(); return EPart::Line; }
        if (!FCString::Strcmp(Text,TEXT("=== Handled ensure: ==="))) Thread=Current;
        return Thread.load()==Current ? EPart::Dump : EPart::Line;
    }
    // Lines from another thread are not part of the dump and leave it open.
    void End()
    {
        uint32 Current=FPlatformTLS::GetCurrentThreadId();
        Thread.compare_exchange_strong(Current,0);
    }
};

struct FErrorEntry
{
    static constexpr int32 Room=513;
    FName Category;
    TCHAR Text[Room];
    uint32 Hash=0;
    int32 Count=0;
    double First=0, Last=0;
    int32 Allowed=-1;       // The first allow entry that matched, else -1.
    bool Secret=false, Ensure=false;
};

// Distinct errors in fixed storage. The same category and text share an entry.
template<int32 Capacity>
class TErrorList
{
    FErrorEntry Entries[Capacity];
    int32 Used=0;
    const bool bForgets;            // A full list drops the oldest entry, not the new one.

    // Under the lock. Counts a repeat, else fills a free entry or says that none was left.
    void Put(const FName& Category,const TCHAR* Text,uint32 Hash,bool Secret,bool Ensure,double Now,
        int32 Allowed,bool bRepeats)
    {
        for (int32 I=0; I<Used; ++I)
        {
            auto& E=Entries[I];
            if (E.Hash!=Hash || E.Category!=Category || E.Allowed!=Allowed || E.Ensure!=Ensure) continue;
            if (bRepeats) { ++E.Count; E.Last=Now; }
            return;
        }
        int32 Slot=0;
        if (Used<Capacity) Slot=Used++;
        else if (bForgets)
        {
            for (int32 I=1; I<Used; ++I) if (Entries[I].Last<Entries[Slot].Last) Slot=I;
            ++Evicted;
        }
        else { Overflow=true; return; }
        auto& E=Entries[Slot];
        E.Category=Category;
        FCString::Strncpy(E.Text,Text,FErrorEntry::Room);
        E.Hash=Hash;
        E.Count=1;
        E.First=E.Last=Now;
        E.Allowed=Allowed;
        E.Secret=Secret;
        E.Ensure=Ensure;
    }
public:
    mutable FCriticalSection Mutex;
    std::atomic<int32> Dropped{0}, Evicted{0};
    std::atomic<bool> Overflow{false};
    explicit TErrorList(bool bInForgets) : bForgets(bInForgets) {}

    void Add(const FName& Category,const TCHAR* Text,double Now,int32 Allowed)
    {
        const uint32 Hash=FCrc::StrCrc32(Text);
        const bool Secret=HasSecret(Text);
        if (!Mutex.TryLock()) { ++Dropped; return; }
        Put(Category,Text,Hash,Secret,false,Now,Allowed,true);
        Mutex.Unlock();
    }

    // An ensure's text is its condition, its message and its stack, a line each. The first two
    // are kept, and the condition names the incident. An echo of a listed ensure adds nothing.
    void AddEnsure(const FName& Category,const TCHAR* Text,double Now,bool bEcho)
    {
        TCHAR Line[FErrorEntry::Room];
        int32 Length=0;
        uint32 Hash=0;
        for (int32 Part=0; Part<2 && *Text; ++Part)
        {
            while (*Text==TEXT('\r') || *Text==TEXT('\n')) ++Text;
            if (Part && !FCString::Strncmp(Text,TEXT("Stack:"),6)) break;
            if (Part && Length<FErrorEntry::Room-1) Line[Length++]=TEXT(' ');
            for (; *Text && *Text!=TEXT('\r') && *Text!=TEXT('\n'); ++Text)
                if (Length<FErrorEntry::Room-1) Line[Length++]=*Text;
            Line[Length]=0;
            if (!Part) Hash=FCrc::StrCrc32(Line);
        }
        if (!Length) return;
        const bool Secret=HasSecret(Line);
        if (!Mutex.TryLock()) { ++Dropped; return; }
        Put(Category,Line,Hash,Secret,true,Now,-1,!bEcho);
        Mutex.Unlock();
    }

    // For the game thread. Writers never wait, so a reader may.
    TArray<FErrorEntry> Copy() const
    {
        TArray<FErrorEntry> Out;
        Out.Reserve(Capacity);
        FScopeLock Lock(&Mutex);
        Out.Append(Entries,Used);
        return Out;
    }

    void Clear()
    {
        FScopeLock Lock(&Mutex);
        Used=0;
        Dropped=Evicted=0;
        Overflow=false;
    }

    // The fields every reader shows. Times are seconds since Start.
    static TSharedRef<FJsonObject> Row(const FErrorEntry& E,double Start)
    {
        auto R=MakeShared<FJsonObject>();
        R->SetStringField(TEXT("category"),E.Category.ToString());
        R->SetStringField(TEXT("message"),E.Secret ? FString(TEXT("[redacted]")) : SanitizedError(E.Text,true));
        R->SetNumberField(TEXT("count"),E.Count);
        R->SetNumberField(TEXT("first_s"),FMath::RoundToDouble((E.First-Start)*1000)/1000);
        R->SetNumberField(TEXT("last_s"),FMath::RoundToDouble((E.Last-Start)*1000)/1000);
        if (E.Ensure) R->SetBoolField(TEXT("ensure"),true);
        return R;
    }
};

// A call a client makes on an actor it does not own is never sent, and the engine says so only in
// a warning. Its category name is built before the device is attached.
inline bool DroppedCall(const FName& Category,const FName& Net,const TCHAR* Text)
{
    return Category==Net && FCString::Strstr(Text,TEXT("No owning connection for actor "));
}

template<int32 Capacity>
TArray<TSharedPtr<FJsonValue>> DroppedCallRows(const TErrorList<Capacity>& Calls)
{
    TArray<TSharedPtr<FJsonValue>> Rows;
    for (const auto& E:Calls.Copy())
    {
        if (E.Secret) continue;
        FString Actor,Function;
        if (!FString(E.Text).Split(TEXT("No owning connection for actor "),nullptr,&Actor) ||
            !Actor.Split(TEXT(". Function "),&Actor,&Function)) continue;
        Function.Split(TEXT(" will not "),&Function,nullptr);
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("actor"),Actor.Left(128));
        Row->SetStringField(TEXT("function"),Function.Left(128));
        Row->SetNumberField(TEXT("count"),E.Count);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    return Rows;
}

// What names an error that was already there before a run.
using FErrorKey=TPair<FName,uint32>;

// The last 32 distinct errors since Play started, kept while live access is on.
class FErrorHistory final : public FOutputDevice
{
    TErrorList<32> Errors{true};
    TErrorList<8> Calls{true};
    const FName Net{TEXT("LogNet")};
    FEnsureDump Dump;
    double Start=FPlatformTime::Seconds();
    bool Attached=false;
    const FName Output{TEXT("LogOutputDevice")};
    void Ensure(const ANSICHAR*,const ANSICHAR*,int32,const TCHAR*,const TCHAR* Text)
    {
        Dump.End();
        if (Text) Errors.AddEnsure(Output,Text,FPlatformTime::Seconds(),false);
    }
public:
    void Listen()
    {
        if (Attached) return;
        Attached=true;
        Start=FPlatformTime::Seconds();
        GLog->AddOutputDevice(this);
        FCoreDelegates::OnEnsureFailed.AddRaw(this,&FErrorHistory::Ensure);
    }
    void Close()
    {
        if (!Attached) return;
        Attached=false;
        FCoreDelegates::OnEnsureFailed.RemoveAll(this);
        GLog->RemoveOutputDevice(this);
    }
    ~FErrorHistory() override { Close(); }
    void Restart()
    {
        Errors.Clear();
        Calls.Clear();
        Start=FPlatformTime::Seconds();
    }
    TArray<TSharedPtr<FJsonValue>> DroppedCalls() const { return DroppedCallRows(Calls); }
    virtual bool CanBeUsedOnAnyThread() const override { return true; }
    virtual bool CanBeUsedOnMultipleThreads() const override { return true; }
    virtual void Serialize(const TCHAR* Text,ELogVerbosity::Type Level,const FName& Category) override
    {
        if (Level==ELogVerbosity::Warning && DroppedCall(Category,Net,Text))
            Calls.Add(Category,Text,FPlatformTime::Seconds(),-1);
        if (Level!=ELogVerbosity::Error && Level!=ELogVerbosity::Fatal) { Dump.End(); return; }
        const auto Part=Dump.Take(Category,Text);
        if (Part==FEnsureDump::EPart::Line) Errors.Add(Category,Text,FPlatformTime::Seconds(),-1);
        else if (Part==FEnsureDump::EPart::Echo) Errors.AddEnsure(Output,Text,FPlatformTime::Seconds(),true);
    }
    TArray<FErrorKey> Keys() const
    {
        TArray<FErrorKey> Out;
        for (const auto& E:Errors.Copy()) Out.Emplace(E.Category,E.Hash);
        return Out;
    }
    void Read(const TSharedPtr<FJsonObject>& Out) const
    {
        auto Entries=Errors.Copy();
        Entries.Sort([](const FErrorEntry& A,const FErrorEntry& B){ return A.First<B.First; });
        TArray<TSharedPtr<FJsonValue>> Rows;
        for (const auto& E:Entries) Rows.Add(MakeShared<FJsonValueObject>(TErrorList<32>::Row(E,Start)));
        Out->SetArrayField(TEXT("errors"),Rows);
        Out->SetNumberField(TEXT("evicted"),Errors.Evicted.load());
        Out->SetNumberField(TEXT("dropped"),Errors.Dropped.load());
    }
};
}
