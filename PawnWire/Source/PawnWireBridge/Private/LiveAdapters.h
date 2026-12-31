// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireAdapters.h"

namespace PawnWire
{
struct FLiveAdapters : FAdapters
{
    FObject FreshFact(const FString& Name);
    bool CanReadFacts(int32 Count)
    {
        Limits();
        return Calls<=8-Count;
    }
    void Arm(const FValues& Steps);
    static void DescribePeers(FObject R,const TArray<FString>& FileErrors);
    static FObject ReadPeer(UWorld& W,const FObject& Q);
    void Describe(FObject,const FCatalog&,bool);
    FString Validate(FObject);
    FString CheckFields(const FString&, FObject);
    FObject Read(FObject,TFunction<FObject(UWorld*,const FSubject&)> Live={});
};
}
