// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"

namespace PawnWire
{
struct FLiveReads;

struct FSetupSubject
{
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<APawn> Body;
    TWeakObjectPtr<AActor> Actor;
    TWeakObjectPtr<UClass> ActorClass, BodyClass;
    bool Resolve(const FString& Handle,UWorld* W,APawn* Pawn,const FLiveReads& Reads);
    bool Live(UWorld* W,APawn* Pawn) const;
};

struct FSetupAction : FSetupSubject
{
    TWeakObjectPtr<UFunction> Function;
    TWeakObjectPtr<UClass> Owner;
    int32 Revision=0, OwnerRevision=0;
    FString Subject, Action;
    FObject Inputs;

    bool Bind(const FObject& Args,UWorld* W,APawn* Pawn,const FLiveReads& Reads,FString& Reason);
    UFunction* Check(UWorld* W,APawn* Pawn,FString* Reason=nullptr) const;
    void Dispatch(UFunction* Fn) const;
};

// No field pointer is dereferenced until fresh lookup and serial checks succeed.
struct FSetupValue : FSetupSubject
{
    TWeakObjectPtr<UObject> Object;
    TWeakObjectPtr<UClass> Type, Owner;
    const FProperty* Identity=nullptr;
    int32 Revision=0, OwnerRevision=0;
    FString Path, Component, Member;
    TSharedPtr<FJsonValue> Requested;
    bool Net=false;
    double Storage=0;

    bool Bind(const FObject& Args,UWorld* W,APawn* Pawn,const FLiveReads& Reads,FString& Reason);
    FProperty* Check(UWorld* W,APawn* Pawn,FString* Reason=nullptr) const;
    void Write(FProperty* P,const FObject& Row) const;
    bool Observe(FProperty* P,const FObject& Row,const TCHAR* Key) const;
};
}
