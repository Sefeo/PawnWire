// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "WireErrors.h"
#include "WireScriptException.h"
#include "UObject/Stack.h"

namespace PawnWire
{
// Error lines a case expects. Only its own text can excuse one.
struct FAllowedError
{
    static constexpr int32 Most=8, Shortest=8, Longest=256;
    FName Category;
    FString Contains;
};

// The "allow_errors" list of a request, as a case wrote it.
inline bool ReadAllowedErrors(const FObject& Q,TArray<FAllowedError>& Out)
{
    if (!Q->HasField(TEXT("allow_errors"))) return true;
    const FValues* List=nullptr;
    if (!Q->TryGetArrayField(TEXT("allow_errors"),List) || List->Num()>FAllowedError::Most) return false;
    for (const auto& V:*List)
    {
        if (V->Type!=EJson::Object) return false;
        const auto Entry=V->AsObject();
        const FString Category=Field(Entry,TEXT("category")), Contains=Field(Entry,TEXT("contains"));
        if (Category.IsEmpty() || Category.Len()>=NAME_SIZE || Contains.Len()<FAllowedError::Shortest ||
            Contains.Len()>FAllowedError::Longest) return false;
        Out.Add({FName(*Category),Contains});
    }
    return true;
}

// Run-scoped evidence independent of history settings. A process error and ensure may
// describe one incident, so report presence, never sum callback counts or attribute an
// unscoped error to a player.
class FRunDiagnostics final : public FOutputDevice
{
    TSet<TWeakObjectPtr<UWorld>> Worlds;
    std::atomic<bool> Unscoped{false}, Ensured{false}, Warning{false};
    FString ScriptError;
    FObject ScriptDetail;
    TErrorList<8> Errors{false};
    TErrorList<8> Calls{false};
    const FName Net{TEXT("LogNet")};
    FEnsureDump Dump;
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    FLegacyEnsure Legacy;
#endif
    // Read by Serialize on any thread, so fixed once the device is attached.
    TArray<FAllowedError> Allow;
    std::atomic<int32> Matches[FAllowedError::Most]={};
    TArray<FErrorKey> Before;   // What the history held before the run.
    const double Start=FPlatformTime::Seconds();

    const FName Output{TEXT("LogOutputDevice")};
    void Ensure(const ANSICHAR*,const ANSICHAR*,int32,const TCHAR*,const TCHAR* Text)
    {
        Ensured=true;
        Dump.End();
        if(Text) Errors.AddEnsure(Output,Text,FPlatformTime::Seconds(),false);
    }
    void Script(const UObject* Context,const FFrame& Stack,const FBlueprintExceptionInfo& Info)
    {
        const TCHAR* Type=PawnWireScriptFault(Info.GetType());
        if(!Type) return;
        if(!IsInGameThread() || !IsValid(Context)) { Unscoped=true; return; }
        UWorld* Origin=Context->GetWorld();
        if(!Origin) Unscoped=true;
        else if(Worlds.Contains(Origin) && ScriptError.IsEmpty())
        {
            ScriptError=Type;
            ScriptDetail=MakeShared<FJsonObject>();
            ScriptDetail->SetStringField(TEXT("class"),Context->GetClass()->GetName().Left(128));
            ScriptDetail->SetStringField(TEXT("function"),GetNameSafe(Stack.Node).Left(128));
            ScriptDetail->SetStringField(TEXT("message"),SanitizedError(Info.GetDescription().ToString(),true));
        }
    }
public:
    explicit FRunDiagnostics(TSet<TWeakObjectPtr<UWorld>> InWorlds,const FErrorHistory* History=nullptr,
        TArray<FAllowedError> InAllow={}) : Worlds(MoveTemp(InWorlds)), Allow(MoveTemp(InAllow))
    {
        check(Allow.Num()<=FAllowedError::Most);
        if (History) Before=History->Keys();
        GLog->AddOutputDevice(this);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 8, 0)
        FCoreDelegates::OnEnsureFailed.AddRaw(this,&FRunDiagnostics::Ensure);
#endif
        FBlueprintCoreDelegates::OnScriptException.AddRaw(this,&FRunDiagnostics::Script);
    }
    virtual bool CanBeUsedOnAnyThread() const override { return true; }
    // Unbuffered, so another thread's error is in before the run ends.
    virtual bool CanBeUsedOnMultipleThreads() const override { return true; }
    virtual void Serialize(const TCHAR* Text,ELogVerbosity::Type Level,const FName& Category) override
    {
        if(Level==ELogVerbosity::Warning) Warning=true;
        if(Level==ELogVerbosity::Warning && DroppedCall(Category,Net,Text))
            Calls.Add(Category,Text,FPlatformTime::Seconds(),-1);
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        if ((Level==ELogVerbosity::Warning || Level==ELogVerbosity::Error) && Legacy.Consume(Errors,Category,Text)) return;
#endif
        if(Level!=ELogVerbosity::Error && Level!=ELogVerbosity::Fatal) { Dump.End(); return; }
        const auto Part=Dump.Take(Category,Text);
        int32 Allowed=-1;
        // An ensure or a fatal error is never excused.
        if(Level==ELogVerbosity::Error && Part==FEnsureDump::EPart::Line)
            for(int32 I=0; I<Allow.Num(); ++I)
                if(Category==Allow[I].Category && FCString::Strstr(Text,*Allow[I].Contains))
                {
                    ++Matches[I];
                    if(Allowed<0) Allowed=I;
                }
        if(Allowed<0) Unscoped=true;
        if(Part==FEnsureDump::EPart::Line) Errors.Add(Category,Text,FPlatformTime::Seconds(),Allowed);
        else if(Part==FEnsureDump::EPart::Echo) Errors.AddEnsure(Output,Text,FPlatformTime::Seconds(),true);
    }
    bool Attached=true;
    void Detach()
    {
        if(!Attached) return;
        Attached=false;
        FBlueprintCoreDelegates::OnScriptException.RemoveAll(this);
#if UE_VERSION_NEWER_THAN_OR_EQUAL(5, 8, 0)
        FCoreDelegates::OnEnsureFailed.RemoveAll(this);
#endif
        GLog->RemoveOutputDevice(this);
#if UE_VERSION_OLDER_THAN(5, 8, 0)
        if (Legacy.Observed()) Ensured=true;
        if (Legacy.Incomplete() || Errors.Dropped.load()) Unscoped=true;
#endif
    }
    ~FRunDiagnostics() override { Detach(); }
    void Finish(const FObject& Result)
    {
        Detach();
        auto D=MakeShared<FJsonObject>();
        D->SetBoolField(TEXT("warning"),Warning.load());
        // A run with more distinct errors than it can name is never excused.
        D->SetBoolField(TEXT("unscoped_error"),Unscoped.load() || Ensured.load() || Errors.Overflow.load());
        D->SetBoolField(TEXT("ensure"),Ensured.load());
        D->SetStringField(TEXT("script_error"),ScriptError);
        if(ScriptDetail) D->SetObjectField(TEXT("script"),ScriptDetail);
        FValues Rows;
        for(const auto& E:Errors.Copy())
        {
            const auto Row=TErrorList<8>::Row(E,Start);
            if(E.Allowed>=0) Row->SetBoolField(TEXT("allowed"),true);
            if(Before.Contains(FErrorKey(E.Category,E.Hash))) Row->SetBoolField(TEXT("seen_before"),true);
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        if(Rows.Num()) D->SetArrayField(TEXT("errors"),Rows);
        if(const auto Dropped=DroppedCallRows(Calls); Dropped.Num()) D->SetArrayField(TEXT("dropped_calls"),Dropped);
        if(Errors.Overflow.load()) D->SetBoolField(TEXT("overflow"),true);
        if(Errors.Dropped.load()) D->SetNumberField(TEXT("dropped"),Errors.Dropped.load());
        FValues Counts;
        for(int32 I=0; I<Allow.Num(); ++I)
        {
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("category"),Allow[I].Category.ToString());
            Row->SetStringField(TEXT("contains"),Allow[I].Contains);
            Row->SetNumberField(TEXT("matches"),Matches[I].load());
            Counts.Add(MakeShared<FJsonValueObject>(Row));
        }
        if(Counts.Num()) D->SetArrayField(TEXT("allowed"),Counts);
        Result->SetObjectField(TEXT("diagnostics"),D);
    }
};
}
